"""Point-in-time, idempotent evidence for deterministic replay personas.

Two kinds of evidence live here and never mix:

* ``agent_evidence`` holds baseline outcomes from backtests and held-out evaluations. It feeds the legacy
  *score* (0..1, neutral 0.5) through :func:`credibility`.
* ``live_resolutions`` / ``live_evidence`` hold explicitly resolved normal-mode live decisions. They feed the
  bounded reliability *multiplier* (0.5..1.5, neutral 1.0). A backtest or evaluation never writes to them and the
  multiplier never reads ``agent_evidence``.

Reads on a fresh installation must not create anything: use :meth:`CredibilityStore.open_readonly`.
"""

from contextlib import contextmanager
import math
import re
import sqlite3
from pathlib import Path

from core.ingestion import PROJECT_ROOT, canonical, project_path, timestamp
from core.live_replay import digest

CREDIBILITY_PATH = PROJECT_ROOT / 'data' / 'agent_credibility.db'

# ---- reliability multiplier contract (documented in README / PROJECT_STATE)
SCORE_NEUTRAL = .5               # legacy score scale: 0..1
MULTIPLIER_NEUTRAL = 1.0         # multiplier scale: FLOOR..CEILING
MULTIPLIER_FLOOR, MULTIPLIER_CEILING = .5, 1.5
HALF_LIFE_DAYS = 90
HALF_LIFE_US = HALF_LIFE_DAYS * 86400 * 1_000_000   # evidence ages on the outcome's observation time
PRIOR_STRENGTH = 10.0            # neutral pseudo-observations (hit rate 0.5) behind every persona estimate
REGIME_STRENGTH = 5.0            # pseudo-observations at the persona's global rate behind a regime estimate
WINDOW_HALF_LIVES = 8            # evidence older than 8 half-lives (<0.4% weight) is not read
MAX_EVIDENCE_ROWS = 100_000      # newest rows win if a pack ever exceeds this
MAX_FORECAST_DAYS = 366
MAX_WINDOW_SECONDS = 30 * 86400

REGIMES = ('unknown', 'flat-calm', 'rising-calm', 'rising-volatile', 'falling-calm', 'falling-volatile',
           'ranging-calm', 'ranging-volatile')
COMPARISONS = {'above': lambda value, bound: value > bound, 'at_or_above': lambda value, bound: value >= bound,
               'below': lambda value, bound: value < bound, 'at_or_below': lambda value, bound: value <= bound}
_METRIC = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,31}')
_HEX64 = re.compile(r'[0-9a-f]{64}')
_LEGACY_TABLES = {'agent_evidence', 'agent_credibility', 'pack_personas'}
_LIVE_TABLES = {'live_resolutions', 'live_evidence'}


class ResolutionError(ValueError):
    """A safe, user-facing refusal with a stable machine-readable code."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class ResolutionConflict(ResolutionError):
    pass


def credibility(quality_sum=0, samples=0):
    # Two neutral pseudo-observations keep sparse evidence from dominating a vote. Scale: 0..1, neutral 0.5.
    return (1 + quality_sum) / (2 + samples)


# ------------------------------------------------------------------ multiplier maths (pure, deterministic)


def _clamp(value):
    return min(MULTIPLIER_CEILING, max(MULTIPLIER_FLOOR, value))


def decay_weight(age_us):
    if type(age_us) is not int:
        raise ValueError('Evidence age must be integer microseconds')
    return .5 ** (max(0, age_us) / HALF_LIFE_US)


def multiplier_from_rate(rate):
    """Reliability multiplier for a (shrunk) hit rate. rate .5 -> 1.0; 0 -> 0.5; 1 -> 1.5."""
    if type(rate) not in (int, float) or not math.isfinite(rate) or not 0 <= rate <= 1:
        raise ValueError('A hit rate must be a finite number between 0 and 1')
    return _clamp(SCORE_NEUTRAL + rate)


def shrunk_rate(weighted_hits, weighted_samples, prior_rate=SCORE_NEUTRAL, strength=PRIOR_STRENGTH):
    for value in (weighted_hits, weighted_samples, prior_rate, strength):
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError('Evidence totals must be finite and non-negative')
    return (weighted_hits + strength * prior_rate) / (weighted_samples + strength)


def _summary(rows, cutoff_us, prior_rate, strength):
    qualities = [row[2] for row in rows]
    weights = [decay_weight(cutoff_us - row[3]) for row in rows]
    effective = math.fsum(weights)
    hits = math.fsum(weight * quality for weight, quality in zip(weights, qualities))
    rate = shrunk_rate(hits, effective, prior_rate, strength)
    return {'samples': len(rows), 'effective_samples': effective, 'rate': rate, 'multiplier': multiplier_from_rate(rate),
            'score': credibility(math.fsum(qualities), len(rows)),
            'evidence': 'measured' if rows else 'none', 'latest_accepted_us': max((row[4] for row in rows), default=None)}


def reliability_table(rows, cutoff_us):
    """Per-persona global and per-regime estimates from rows already eligible at ``cutoff_us``.

    ``rows``: (persona_id, regime, quality, observed_us, accepted_us, sample_id). The regime estimate is partial
    pooling toward the persona's own global rate, never a sum of global and regime evidence, so the regime's
    samples are not counted twice. A regime with no evidence reports the global estimate and ``evidence: none``.
    """
    if type(cutoff_us) is not int:
        raise ValueError('Cutoff must be integer microseconds')
    grouped = {}
    for row in sorted(rows, key=lambda item: item[5]):
        grouped.setdefault(row[0], []).append(row)
    table = {}
    for persona, items in grouped.items():
        overall = _summary(items, cutoff_us, SCORE_NEUTRAL, PRIOR_STRENGTH)
        regimes = {}
        for regime in sorted({row[1] for row in items}):
            regimes[regime] = _summary([row for row in items if row[1] == regime], cutoff_us, overall['rate'], REGIME_STRENGTH)
        overall['regimes'] = regimes
        table[persona] = overall
    return table


def multiplier_for(entry, regime):
    """The multiplier a decision in ``regime`` uses for one persona's table entry (neutral when no evidence)."""
    if entry is None:
        return MULTIPLIER_NEUTRAL
    if regime in entry['regimes']:
        return entry['regimes'][regime]['multiplier']
    return entry['multiplier']


# ------------------------------------------------------------------ frozen forecast target, regime, outcome


def _number(value):
    return type(value) in (int, float) and math.isfinite(value) and abs(value) <= 1e15


def derive_regime(rows, metric=None):
    """A bounded label computed only from observations at or before the decision; 'unknown' when too few."""
    series = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        if metric is not None:
            value = row.get(metric)
        else:
            keys = sorted(key for key, item in row.items() if _number(item))
            preferred = next((key for key in ('value', 'price', 'demand', 'inventory') if key in keys), keys[0] if keys else None)
            value = row.get(preferred)
        if _number(value):
            series.append((str(row.get('timestamp', '')), float(value)))
    values = [value for _, value in sorted(series, key=lambda item: item[0])][-8:]
    if len(values) < 3:
        return 'unknown'
    steps = [after - before for before, after in zip(values, values[1:])]
    mean_step = math.fsum(steps) / len(steps)
    mean_abs = math.fsum(abs(step) for step in steps) / len(steps)
    scale = math.fsum(abs(value) for value in values) / len(values)
    if mean_abs == 0:
        return 'flat-calm'
    trend = 'rising' if mean_step > .25 * mean_abs else 'falling' if mean_step < -.25 * mean_abs else 'ranging'
    return f"{trend}-{'volatile' if scale > 0 and mean_abs / scale >= .02 else 'calm'}"


def normalize_forecast(spec, decision_us):
    """Validate and canonicalise the target fixed at decision time."""
    allowed = {'kind', 'metric', 'comparison', 'threshold', 'evaluate_at', 'window_seconds', 'unit', 'regime', 'counterfactual'}
    if not isinstance(spec, dict) or set(spec) - allowed or not {'metric', 'comparison', 'threshold', 'evaluate_at'} <= set(spec):
        raise ValueError('A forecast needs metric, comparison, threshold and evaluate_at (and nothing unknown)')
    if spec.get('kind', 'threshold') != 'threshold':
        raise ValueError('Only threshold forecasts are supported')  # a normalised target normalises to itself
    metric, comparison, threshold = spec['metric'], spec['comparison'], spec['threshold']
    if not isinstance(metric, str) or not _METRIC.fullmatch(metric):
        raise ValueError('Forecast metric must be a name of up to 32 letters, digits or underscores')
    if comparison not in COMPARISONS:
        raise ValueError('Forecast comparison must be above, at_or_above, below or at_or_below')
    if not _number(threshold):
        raise ValueError('Forecast threshold must be a finite number')
    evaluate_at, evaluate_us = timestamp(spec['evaluate_at'])
    if not decision_us < evaluate_us <= decision_us + MAX_FORECAST_DAYS * 86400 * 1_000_000:
        raise ValueError('evaluate_at must be after the decision and within 366 days')
    window = spec.get('window_seconds', 3600)
    if type(window) is not int or not 0 <= window <= MAX_WINDOW_SECONDS:
        raise ValueError('window_seconds must be an integer from 0 to 2592000')
    unit = spec.get('unit') or ''
    if not isinstance(unit, str) or len(unit) > 16 or not unit.isprintable():
        raise ValueError('unit must be at most 16 printable characters')
    regime = spec.get('regime')
    if regime is not None and regime not in REGIMES:
        raise ValueError('regime must be one of: ' + ', '.join(REGIMES))
    counterfactual = spec.get('counterfactual', False)
    if type(counterfactual) is not bool:
        raise ValueError('counterfactual must be true or false')
    return {'kind': 'threshold', 'metric': metric, 'comparison': comparison, 'threshold': float(threshold),
            'unit': unit, 'evaluate_at': evaluate_at, 'window_seconds': window, 'regime': regime,
            'counterfactual': counterfactual}


def _bound(value):
    return str(int(value)) if float(value).is_integer() and abs(value) < 1e15 else f'{value:.12g}'


def forecast_line(target):
    words = {'above': 'above', 'at_or_above': 'at or above', 'below': 'below', 'at_or_below': 'at or below'}
    unit = f" {target['unit']}" if target.get('unit') else ''
    return (f"Forecast target (scored later against the observed outcome): will {target['metric']} be "
            f"{words[target['comparison']]} {_bound(target['threshold'])}{unit} when observed at or after "
            f"{target['evaluate_at']} (within {target['window_seconds']} s)? Answer support for yes, oppose for no, "
            "uncertain to abstain.")


def target_truth(target, value):
    return bool(COMPARISONS[target['comparison']](value, target['threshold']))


def normalize_outcome(raw, target):
    """Validate an explicit local outcome against the frozen target (never the other way round)."""
    allowed = {'value', 'metric', 'unit', 'observed_at', 'available_at', 'source', 'evidence_sha256'}
    required = {'value', 'metric', 'observed_at', 'available_at', 'source'}
    if not isinstance(raw, dict) or set(raw) - allowed or not required <= set(raw):
        raise ResolutionError('invalid_outcome', 'An outcome needs value, metric, observed_at, available_at and source')
    if not _number(raw['value']):
        raise ResolutionError('invalid_outcome', 'The outcome value must be a finite number')
    if raw['metric'] != target['metric']:
        raise ResolutionError('incompatible', 'The outcome metric does not match the forecast target')
    unit = raw.get('unit') or ''
    if not isinstance(unit, str) or (target['unit'] and unit != target['unit']):
        raise ResolutionError('incompatible', 'The outcome unit does not match the forecast target')
    source = raw['source']
    if (not isinstance(source, str) or not 1 <= len(source.strip()) <= 64 or not source.isprintable()
            or '://' in source or source.strip().startswith(('/', '~'))):
        raise ResolutionError('invalid_outcome', 'source must be a short label (not a path or URL) for where the outcome came from')
    sha = raw.get('evidence_sha256')
    if sha is not None and (not isinstance(sha, str) or not _HEX64.fullmatch(sha)):
        raise ResolutionError('invalid_outcome', 'evidence_sha256 must be 64 lowercase hex characters')
    try:
        observed_at, observed_us = timestamp(raw['observed_at'])
        available_at, available_us = timestamp(raw['available_at'])
    except (ValueError, OverflowError):
        raise ResolutionError('invalid_outcome', 'observed_at and available_at need an explicit timezone') from None
    return {'value': float(raw['value']), 'metric': raw['metric'], 'unit': unit, 'observed_at': observed_at,
            'observed_us': observed_us, 'available_at': available_at, 'available_us': available_us,
            'source': source.strip(), 'evidence_sha256': sha}


def outcome_digest(outcome):
    return digest(['live-outcome-v1', outcome['value'], outcome['metric'], outcome['unit'], outcome['observed_us'],
                   outcome['available_us'], outcome['source'], outcome['evidence_sha256']])


def eligibility(report):
    """Return (forecast_block, decision_us) for a verified canonical live trace, or raise ResolutionError."""
    if not isinstance(report, dict) or report.get('kind') != 'swarm_simulation' or report.get('incognito') is not False:
        raise ResolutionError('ineligible', 'Only normal-mode live pack decisions can be resolved')
    if (report.get('provenance') or {}).get('hypothetical'):
        # Phase 30 stress-test branches are what-if runs, never decisions; no real outcome exists to score them against.
        raise ResolutionError('hypothetical', 'A hypothetical stress-test branch has no real outcome and cannot be resolved')
    if report.get('replay_source', 'live_seeded') != 'live_seeded' or str(report.get('model', '')).startswith('deterministic-reference'):
        raise ResolutionError('ineligible', 'A synthetic reference fallback never produces learning evidence')
    provenance = report.get('provenance') or {}
    forecast = provenance.get('forecast')
    if not isinstance(forecast, dict) or 'target' not in forecast:
        raise ResolutionError('unscorable', 'This decision did not fix a forecast target, so no outcome can score it')
    try:
        _, cutoff_us = timestamp(provenance.get('cutoff'))
        _, received_us = timestamp(forecast.get('decided_at'))
        decision_us = max(cutoff_us, received_us)   # the evidence cutoff and the real moment the decision was made
        target = normalize_forecast(forecast['target'], decision_us)
    except (ValueError, OverflowError, TypeError):
        raise ResolutionError('unscorable', 'The recorded forecast target is not valid') from None
    if target['counterfactual']:
        raise ResolutionError('ineligible', 'A counterfactual scenario has no real outcome to score')
    if forecast.get('regime') not in REGIMES:
        raise ResolutionError('unscorable', 'The recorded regime is not valid')
    return dict(forecast, target=target), decision_us


def score_ballots(report, truth):
    """Directional hit/miss per persona against the frozen target; abstentions are skipped with a reason."""
    replay_id = report['replay_id']
    evidence, skipped = [], {'abstained': 0, 'unavailable': 0, 'invalid': 0}
    for row in report['results']:
        assessment = row.get('assessment')
        if not assessment:
            skipped['invalid' if row.get('error') == 'invalid_ballot' else 'unavailable'] += 1
            continue
        position = assessment.get('position')
        if position not in ('support', 'oppose'):
            skipped['abstained'] += 1
            continue
        evidence.append((digest(['live-evidence-v1', replay_id, row['id']]), row['id'],
                         1.0 if (position == 'support') == truth else 0.0))
    return evidence, skipped


def prepare_resolution(report, raw_outcome, *, accepted_us):
    """All validation and scoring for one resolution, with no I/O. Returns (resolution, evidence rows)."""
    forecast, decision_us = eligibility(report)
    target = forecast['target']
    outcome = normalize_outcome(raw_outcome, target)
    evaluate_us = timestamp(target['evaluate_at'])[1]
    if type(accepted_us) is not int:
        raise ValueError('accepted_us must be integer microseconds')
    if decision_us > accepted_us:
        raise ResolutionError('order', 'The decision is in the future')
    if outcome['observed_us'] <= decision_us:
        raise ResolutionError('order', 'The outcome must be observed after the decision')
    if outcome['observed_us'] > outcome['available_us']:
        raise ResolutionError('order', 'observed_at must not be later than available_at')
    if outcome['available_us'] > accepted_us:
        raise ResolutionError('future_dated', 'The outcome is not available yet; a future-dated outcome is rejected')
    if not evaluate_us <= outcome['observed_us'] <= evaluate_us + target['window_seconds'] * 1_000_000:
        raise ResolutionError('order', 'The outcome was not observed inside the forecast window fixed at decision time')
    truth = target_truth(target, outcome['value'])
    evidence, skipped = score_ballots(report, truth)
    pack = report.get('pack') or {}
    resolution = {'resolution_id': digest(['live-resolution-v1', report['replay_id']]), 'replay_id': report['replay_id'],
                  'pack_digest': pack.get('sha256'), 'pack_id': pack.get('id'), 'regime': forecast['regime'],
                  'decision_us': decision_us, 'forecast': canonical(target), 'outcome_digest': outcome_digest(outcome),
                  'outcome_value': outcome['value'], 'truth': int(truth), 'observed_us': outcome['observed_us'],
                  'available_us': outcome['available_us'], 'accepted_us': accepted_us, 'source': outcome['source'],
                  'scored': len(evidence), 'skipped': canonical(skipped)}
    if not isinstance(resolution['pack_digest'], str) or not resolution['pack_digest'] or not isinstance(resolution['pack_id'], str):
        raise ResolutionError('ineligible', 'The recorded decision has no pack identity')
    return resolution, evidence


# ------------------------------------------------------------------ storage

_LIVE_SCHEMA = '''
CREATE TABLE IF NOT EXISTS live_resolutions (
    resolution_id TEXT PRIMARY KEY, replay_id TEXT NOT NULL UNIQUE, pack_digest TEXT NOT NULL, pack_id TEXT NOT NULL,
    regime TEXT NOT NULL, decision_us INTEGER NOT NULL, forecast TEXT NOT NULL, outcome_digest TEXT NOT NULL,
    outcome_value REAL NOT NULL, truth INTEGER NOT NULL CHECK(truth IN (0,1)), observed_us INTEGER NOT NULL,
    available_us INTEGER NOT NULL, accepted_us INTEGER NOT NULL, source TEXT NOT NULL, scored INTEGER NOT NULL,
    skipped TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS live_evidence (
    sample_id TEXT PRIMARY KEY, resolution_id TEXT NOT NULL, replay_id TEXT NOT NULL, pack_digest TEXT NOT NULL,
    persona_id TEXT NOT NULL, regime TEXT NOT NULL,
    quality REAL NOT NULL CHECK(quality >= 0 AND quality <= 1), observed_us INTEGER NOT NULL,
    accepted_us INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS live_evidence_cutoff ON live_evidence(pack_digest, accepted_us);
CREATE INDEX IF NOT EXISTS live_evidence_resolution ON live_evidence(resolution_id);
CREATE INDEX IF NOT EXISTS live_evidence_persona ON live_evidence(pack_digest, persona_id, accepted_us);
CREATE INDEX IF NOT EXISTS live_resolutions_pack ON live_resolutions(pack_digest, accepted_us);
'''


class _Reader:
    """Queries shared by the writable store and the non-creating read-only view."""

    def close(self):
        self.connection.close()

    def snapshot(self, personas, cutoff):
        """Never use a global aggregate to weight an earlier historical decision."""
        result = {}
        for persona in sorted(set(personas)):
            values = [row[0] for row in self.connection.execute('''
                SELECT quality FROM agent_evidence WHERE persona_id=? AND available_us<=?
                ORDER BY sample_id''', (persona, cutoff))]
            total = math.fsum(values)
            result[persona] = {'samples': len(values), 'quality_sum': total,
                              'agent_credibility_score': credibility(total, len(values))}
        return result

    def pack_weights(self, pack_digest, cutoff):
        rows = self.connection.execute("""SELECT p.name,e.quality FROM pack_personas p JOIN agent_evidence e
            ON e.persona_id=p.persona_id WHERE p.pack_digest=? AND e.available_us<=? ORDER BY p.name,e.sample_id""",
            (pack_digest, cutoff))
        scores = {}
        for name, quality in rows:
            total, count = scores.get(name, (0., 0))
            scores[name] = (total + quality, count + 1)
        return {name: credibility(total,count) for name,(total,count) in scores.items()}

    # -- live resolved evidence (point in time: a row counts once the system had accepted it)
    def _has_live(self):
        return bool(self.connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='live_evidence'").fetchone())

    def live_rows(self, pack_digest, cutoff_us, persona=None):
        """Eligible evidence at the cutoff: accepted_us <= cutoff (inclusive), newest first, bounded."""
        if type(cutoff_us) is not int:
            raise ValueError('Cutoff must be integer microseconds')
        if not self._has_live():
            return []
        lower = cutoff_us - WINDOW_HALF_LIVES * HALF_LIFE_US
        query = ('SELECT persona_id, regime, quality, observed_us, accepted_us, sample_id FROM live_evidence '
                 'WHERE pack_digest=? AND accepted_us<=? AND observed_us>=?')
        args = [pack_digest, cutoff_us, lower]
        if persona is not None:
            query += ' AND persona_id=?'
            args.append(persona)
        query += ' ORDER BY observed_us DESC, sample_id LIMIT ?'
        return self.connection.execute(query, (*args, MAX_EVIDENCE_ROWS)).fetchall()

    def live_table(self, pack_digest, cutoff_us, persona=None):
        return reliability_table(self.live_rows(pack_digest, cutoff_us, persona), cutoff_us)

    def live_multipliers(self, pack_digest, persona_ids, cutoff_us, regime):
        """({persona: multiplier}, info). Empty mapping and neutral info when nothing is eligible."""
        if regime not in REGIMES:
            raise ValueError('Unknown regime')
        table = self.live_table(pack_digest, cutoff_us)
        info = {'basis': 'neutral', 'regime': regime, 'cutoff_us': cutoff_us, 'personas_with_evidence': 0, 'samples': 0}
        if not table:
            return {}, info
        multipliers = {persona: multiplier_for(table.get(persona), regime) for persona in persona_ids}
        info.update(basis='live_resolved', personas_with_evidence=sum(persona in table for persona in persona_ids),
                    samples=sum(table[persona]['samples'] for persona in persona_ids if persona in table),
                    min=min(multipliers.values(), default=MULTIPLIER_NEUTRAL),
                    max=max(multipliers.values(), default=MULTIPLIER_NEUTRAL))
        return multipliers, info

    def resolution(self, replay_id):
        if not self._has_live():
            return None
        row = self.connection.execute('''SELECT resolution_id, replay_id, pack_digest, pack_id, regime, decision_us, forecast,
            outcome_digest, truth, observed_us, available_us, accepted_us, scored, skipped FROM live_resolutions
            WHERE replay_id=?''', (replay_id,)).fetchone()
        if row is None:
            return None
        keys = ('resolution_id', 'replay_id', 'pack_digest', 'pack_id', 'regime', 'decision_us', 'forecast',
                'outcome_digest', 'truth', 'observed_us', 'available_us', 'accepted_us', 'scored', 'skipped')
        return dict(zip(keys, row))

    def verify_integrity(self, limit=10000):
        """Resolutions whose evidence rows do not match what they recorded (empty list when consistent)."""
        if not self._has_live():
            return []
        problems = []
        for rid, replay, scored, found in self.connection.execute('''SELECT r.resolution_id, r.replay_id, r.scored,
                (SELECT COUNT(*) FROM live_evidence e WHERE e.resolution_id=r.resolution_id)
                FROM live_resolutions r ORDER BY r.resolution_id LIMIT ?''', (limit,)):
            if scored != found:
                problems.append({'replay_id': replay, 'recorded': scored, 'found': found})
        orphans = self.connection.execute('''SELECT COUNT(*) FROM live_evidence e
            WHERE NOT EXISTS (SELECT 1 FROM live_resolutions r WHERE r.resolution_id=e.resolution_id)''').fetchone()[0]
        if orphans:
            problems.append({'replay_id': None, 'recorded': 0, 'found': orphans})
        return problems


class ReadOnlyCredibility(_Reader):
    """A strictly read-only view; it can never create a file, a table or a row."""

    def __init__(self, path):
        uri = Path(path).as_uri() + '?mode=ro'
        self.connection = sqlite3.connect(uri, uri=True, timeout=2)
        try:
            self.connection.execute('PRAGMA query_only=ON')
            tables = {row[0] for row in self.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            if tables - _LEGACY_TABLES - _LIVE_TABLES:
                raise ValueError('Refusing to read a non-credibility database')
            if tables and not tables & _LEGACY_TABLES:
                raise ValueError('Refusing to read a non-credibility database')
        except BaseException:
            self.close()
            raise


class CredibilityStore(_Reader):
    def __init__(self, path=CREDIBILITY_PATH):
        path = project_path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path, timeout=2, isolation_level=None)
        try:
            tables = {row[0] for row in self.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            if tables - _LEGACY_TABLES - _LIVE_TABLES:
                raise ValueError('Refusing to alter a non-credibility database')
            self.connection.executescript('''
                PRAGMA temp_store=MEMORY;
                CREATE TABLE IF NOT EXISTS agent_evidence (
                    sample_id TEXT PRIMARY KEY,
                    persona_id TEXT NOT NULL,
                    available_us INTEGER NOT NULL,
                    quality REAL NOT NULL CHECK(quality >= 0 AND quality <= 1)
                );
                CREATE TABLE IF NOT EXISTS pack_personas (
                    persona_id TEXT NOT NULL, pack_digest TEXT NOT NULL, name TEXT NOT NULL,
                    PRIMARY KEY(persona_id,pack_digest,name));
                CREATE INDEX IF NOT EXISTS evidence_cutoff
                    ON agent_evidence(persona_id, available_us);
                CREATE TABLE IF NOT EXISTS agent_credibility (
                    persona_id TEXT PRIMARY KEY,
                    samples INTEGER NOT NULL,
                    quality_sum REAL NOT NULL,
                    agent_credibility_score REAL NOT NULL
                );
            ''' + _LIVE_SCHEMA)  # Opening a pre-Phase-29 database adds the live tables; nothing else changes.
        except BaseException:
            self.close()
            raise

    @classmethod
    def open_readonly(cls, path=CREDIBILITY_PATH):
        """A non-creating view, or None when the store does not exist yet (a fresh installation)."""
        path = project_path(path)
        if not path.is_file():
            return None
        return ReadOnlyCredibility(path)

    @contextmanager
    def record(self, evidence, *, pack_members=()):
        """Commit successful baseline evidence once, together with report publication.

        Call only after inference; no SQLite write lock spans an awaited operation.
        Hypothetical branches must never be passed to this method. Baseline evidence never reaches the live
        multiplier tables.
        """
        self.connection.execute('BEGIN IMMEDIATE')
        try:
            self.connection.executemany('INSERT OR IGNORE INTO pack_personas VALUES(?,?,?)', pack_members)
            self.connection.executemany('INSERT OR IGNORE INTO agent_evidence VALUES(?,?,?,?)', evidence)
            for persona in sorted({row[1] for row in evidence}):
                values = [row[0] for row in self.connection.execute(
                    'SELECT quality FROM agent_evidence WHERE persona_id=? ORDER BY sample_id', (persona,))]
                total = math.fsum(values)
                self.connection.execute('INSERT OR REPLACE INTO agent_credibility VALUES(?,?,?,?)',
                    (persona, len(values), total, credibility(total, len(values))))
            yield
            self.connection.execute('COMMIT')
        except BaseException:
            self.connection.execute('ROLLBACK')
            raise

    def record_resolution(self, resolution, evidence):
        """Append one resolution and its persona evidence in a single short transaction.

        Returns 'recorded' or 'duplicate' (an identical outcome for the same replay). A different outcome for an
        already-resolved replay raises ResolutionConflict and changes nothing. Everything was computed before this
        call, so the write lock is held only for the inserts.
        """
        columns = ('resolution_id', 'replay_id', 'pack_digest', 'pack_id', 'regime', 'decision_us', 'forecast',
                   'outcome_digest', 'outcome_value', 'truth', 'observed_us', 'available_us', 'accepted_us', 'source',
                   'scored', 'skipped')
        self.connection.execute('BEGIN IMMEDIATE')
        try:
            existing = self.connection.execute('SELECT outcome_digest FROM live_resolutions WHERE replay_id=?',
                                               (resolution['replay_id'],)).fetchone()
            if existing is not None:
                self.connection.execute('ROLLBACK')
                if existing[0] == resolution['outcome_digest']:
                    return 'duplicate'
                raise ResolutionConflict('conflict', 'This decision was already resolved with a different outcome')
            self.connection.execute(f"INSERT INTO live_resolutions({','.join(columns)}) VALUES({','.join('?' * len(columns))})",
                                    [resolution[name] for name in columns])
            self.connection.executemany('INSERT INTO live_evidence VALUES(?,?,?,?,?,?,?,?,?)', [
                (sample, resolution['resolution_id'], resolution['replay_id'], resolution['pack_digest'], persona,
                 resolution['regime'], quality, resolution['observed_us'], resolution['accepted_us'])
                for sample, persona, quality in evidence])
            self.connection.execute('COMMIT')
            return 'recorded'
        except ResolutionConflict:
            raise
        except BaseException:
            if self.connection.in_transaction:
                self.connection.execute('ROLLBACK')
            raise
