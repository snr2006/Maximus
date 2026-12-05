"""Bounded input normalization shared by chat, voice, HTTP and Unix IPC."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
import re

from core.ingestion import canonical, normalize_observations, timestamp

_CSV_HEADER = re.compile(r'^[\w .-]{1,64}(?:\s*,\s*[\w .-]{1,64}){1,63}$')
_DATA_PATH = re.compile(r'''\b(?:from|using|file)\s+(?:"([^"\n]+\.(?:csv|json))"|'([^'\n]+\.(?:csv|json))'|((?:[\w./-]+)\.(?:csv|json)))\s*[?.!]?\s*$''', re.I)
_METRIC = re.compile(r'\b([A-Za-z][A-Za-z_]{0,31})\s*[=:]\s*(-?\d+(?:\.\d+)?)\b')


def _looks_tabular(text):
    header, newline, _ = text.partition('\n')
    return text.startswith(('{', '[')) or bool(newline and _CSV_HEADER.fullmatch(header.strip()))


@dataclass
class MaximusDataEnvelope:
    session_id: str
    incognito: bool
    modality: str
    raw_input: str
    structured_data: list | None = None
    graph_context: str = ''
    intent_mode: str = 'direct_task'
    pack: str | None = None
    execution_mode: str = 'inline'
    as_of: str = ''
    received_at: str = ''
    provenance: dict = field(default_factory=dict)
    question: str = ''
    forecast: dict | None = None  # Target fixed at decision time; lets a later explicit outcome score the ballots

    @classmethod
    def create(cls, text, session_id, *, incognito=False, modality='text', structured_data=None,
               source_path=None, provider=None, as_of=None, execution_mode='inline', forecast=None):
        from utils.ipc import select_pack
        if (not isinstance(text, str) or not 1 <= len(text.strip()) <= 16000
                or not isinstance(session_id, str) or not 1 <= len(session_id) <= 128
                or type(incognito) is not bool or modality not in ('text', 'voice')
                or execution_mode not in ('inline', 'background')):
            raise ValueError('Invalid input envelope')
        raw = text.lstrip()
        question, pasted = text.strip(), None
        if _looks_tabular(raw):
            question, pasted = 'Forecast the supplied observations.', raw
        elif '\n' in raw:
            first, rest = raw.split('\n', 1)
            if select_pack(first) and _looks_tabular(rest.lstrip()):
                question, pasted = first.strip(), rest.lstrip()
        pack = select_pack(question)
        if pack and source_path is None and (match := _DATA_PATH.search(question)):
            source_path = next(value for value in match.groups() if value is not None)
        inputs = sum(value is not None for value in (pasted, structured_data, source_path, provider))
        has_data = inputs > 0
        if inputs > 1:
            raise ValueError('Supply one dataset, file or provider at a time')
        now = datetime.now(timezone.utc).isoformat()
        cutoff, cutoff_us = timestamp(as_of or now)
        received, now_us = timestamp(now)
        if cutoff_us > now_us:
            raise ValueError('The evidence cutoff cannot be in the future')
        rows, provenance = None, {}
        if has_data:
            rows, provenance = normalize_observations(
                structured_data if structured_data is not None else pasted,
                source_path=source_path, provider=provider, as_of=cutoff, received_at=received)
            if provider is not None and as_of is None:
                cutoff = received = provenance['cutoff']
        elif pack or re.match(r'^(?:inventory|warehouse|shipment|market|operations)\s+(?:report|observation|update)\b', question, re.I):
            metrics = {key: float(value) for key, value in _METRIC.findall(question)[:16]}
            if metrics:
                rows, provenance = normalize_observations(metrics, as_of=cutoff, received_at=received)
        if has_data:
            pack = select_pack('Forecast ' + question + ' ' + canonical(rows)[:1500])
            if explicit := select_pack(question):
                # Honor explicit industry selection, while allowing generic briefs to use the row fields.
                from utils.ipc import PACK
                if PACK.search(question):
                    pack = explicit
        if pack and re.search(r'\bin (?:the )?background\b', question, re.I):
            execution_mode = 'background'
        if not pack:
            execution_mode = 'inline'
        if forecast is not None:
            from core.credibility import normalize_forecast
            if incognito:
                raise ValueError('Forecast targets are not available in Incognito Mode')
            if not pack:
                raise ValueError('A forecast target needs an industry pack prediction')
            forecast = normalize_forecast(forecast, max(cutoff_us, now_us))   # a target cannot predate the moment it was set
        return cls(session_id, incognito, modality, text.strip(), rows, '',
                   'hybrid' if has_data else 'predictive_swarm' if pack else 'direct_task',
                   pack, execution_mode, cutoff, received, provenance, question, forecast)

    def ingest(self, manager):
        """Async writes have an immediate overlay. Private callers pass no manager."""
        from core.live_replay import digest
        if manager is None or not self.structured_data:
            return
        dataset_id = digest([self.session_id, self.structured_data])
        for index, row in enumerate(self.structured_data):
            identity = 'observation:' + digest([dataset_id, index])[:32]
            manager.live_writer().upsert_node(identity, {'scope': 'swarm', **row},
                observed_at=row['timestamp'], available_at=max(row['available_at'], self.received_at))

    def snapshot(self, budget=2400):
        """Whole rows only; no truncated JSON masquerading as a complete dataset."""
        rows = []
        for row in self.structured_data or []:
            if len(canonical(rows + [row]).encode()) > budget:
                break
            rows.append(row)
        return canonical({'records': rows, 'total_records': len(self.structured_data or []),
                          'omitted_records': len(self.structured_data or []) - len(rows)})
