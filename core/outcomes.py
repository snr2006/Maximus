"""Explicit outcome resolution and read-only credibility diagnostics.

``resolve_outcome`` is the one supported way a live decision becomes learning evidence. Everything that can be
refused is refused before the credibility store is opened for writing, so a rejected request never creates it.
The diagnostics functions only ever use non-creating, read-only views: a fresh installation stays file-free.
"""

from datetime import datetime, timedelta, timezone
import json
import re
import time

from core.credibility import (HALF_LIFE_DAYS, MULTIPLIER_CEILING, MULTIPLIER_FLOOR, MULTIPLIER_NEUTRAL, PRIOR_STRENGTH,
                              REGIME_STRENGTH, REGIMES, SCORE_NEUTRAL, CREDIBILITY_PATH, CredibilityStore, ResolutionError,
                              eligibility, multiplier_for, prepare_resolution, reliability_table)
from core.ingestion import PROJECT_ROOT, timestamp
from core.live_replay import LiveReplayLedger
from core.swarm_packs import PACK_NAMES, load_pack

LEDGER_PATH = PROJECT_ROOT / 'data' / 'live_replay.db'   # must equal core.pipeline.LEDGER_PATH (tested)
OPERATIONS = ('credibility_personas', 'credibility_persona', 'credibility_replay')
PAGE_LIMIT = 100
SORTS = ('id', 'multiplier_desc', 'multiplier_asc', 'samples')
_HEX64 = re.compile(r'[0-9a-f]{64}')
_PERSONA = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}')
SCALES = {'multiplier': {'min': MULTIPLIER_FLOOR, 'max': MULTIPLIER_CEILING, 'neutral': MULTIPLIER_NEUTRAL},
          'hit_rate': {'min': 0.0, 'max': 1.0, 'neutral': SCORE_NEUTRAL}}
MODEL = {'half_life_days': HALF_LIFE_DAYS, 'prior_strength': PRIOR_STRENGTH, 'regime_strength': REGIME_STRENGTH,
         'formula': 'multiplier = clamp(0.5 + shrunk_hit_rate, 0.5, 1.5)'}


def _now_us():
    return time.time_ns() // 1000


def _iso(micros):
    if micros is None:
        return None
    moment = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=micros)
    return moment.isoformat(timespec='microseconds').replace('+00:00', 'Z')


# ------------------------------------------------------------------ resolution (the only write path)


def resolve_outcome(replay_id, outcome, *, ledger_path=LEDGER_PATH, credibility_path=CREDIBILITY_PATH, clock=_now_us):
    """Resolve one verified live decision with an explicit outcome and record the evidence it earns.

    ``clock`` returns the real acceptance time in integer microseconds and is injectable for tests. Raises
    :class:`ResolutionError` (or its :class:`ResolutionConflict` subclass) with a stable ``code``.
    """
    if not isinstance(replay_id, str) or not _HEX64.fullmatch(replay_id):
        raise ResolutionError('invalid_replay', 'replay_id must be 64 lowercase hex characters')
    accepted_us = clock()
    ledger = LiveReplayLedger.open_readonly(ledger_path)
    if ledger is None:
        raise ResolutionError('unknown_replay', 'No live replay ledger exists, so there is nothing to resolve')
    try:
        try:
            report = ledger.canonical_trace(replay_id)
        except LookupError:
            if ledger.is_comparison(replay_id):
                raise ResolutionError('ineligible', 'A comparison observation is not a decision and cannot be resolved') from None
            raise ResolutionError('unknown_replay', 'Unknown canonical live replay') from None
        except ValueError:
            raise ResolutionError('corrupt', 'The recorded replay failed its integrity check and cannot produce evidence') from None
    finally:
        ledger.close()
    resolution, evidence = prepare_resolution(report, outcome, accepted_us=accepted_us)
    store = CredibilityStore(credibility_path)   # first write-capable open; nothing above could have failed this far in
    try:
        status = store.record_resolution(resolution, evidence)   # ResolutionConflict propagates unchanged
        if status == 'duplicate':
            # An identical retry changes nothing, so it must also report nothing new: the stored resolution (and its
            # original acceptance time), not this attempt's clock reading, is what the evidence was recorded under.
            stored = store.resolution(replay_id)
            resolution = dict(resolution, **{key: stored[key] for key in
                                             ('resolution_id', 'regime', 'scored', 'skipped', 'truth', 'accepted_us')})
    finally:
        store.close()
    return {'status': status, 'replay_id': replay_id, 'resolution_id': resolution['resolution_id'],
            'regime': resolution['regime'], 'scored': resolution['scored'],
            'skipped': json.loads(resolution['skipped']), 'truth': bool(resolution['truth']),
            'accepted_at': _iso(resolution['accepted_us'])}


# ------------------------------------------------------------------ read-only diagnostics


def _cutoff(value, now_us):
    if value is None:
        return now_us
    _, cutoff_us = timestamp(value)
    if cutoff_us > now_us:
        raise ValueError('cutoff must not be in the future')
    return cutoff_us


def _pack(name):
    if name not in PACK_NAMES:
        raise ValueError('Unknown pack')
    return load_pack(name)


def _view(path):
    """(read-only credibility view or None, state). Never creates anything."""
    try:
        return CredibilityStore.open_readonly(path), 'ok'
    except Exception:    # unreadable or foreign database: say so, never fall back to a writable open
        return None, 'unavailable'


def _entry(entry, regime):
    """One persona/regime reading. Zero evidence is reported as such, never as a measured neutral score."""
    if entry is None:
        return {'evidence': 'none', 'samples': 0, 'effective_samples': 0.0, 'multiplier': MULTIPLIER_NEUTRAL,
                'hit_rate': SCORE_NEUTRAL, 'latest_resolution_at': None}
    item = entry['regimes'].get(regime) if regime else entry
    if item is None:   # evidence exists for the persona but not in this regime: the global estimate is what is used
        return {'evidence': 'none', 'samples': 0, 'effective_samples': 0.0, 'multiplier': multiplier_for(entry, regime),
                'hit_rate': entry['rate'], 'latest_resolution_at': None, 'basis': 'global'}
    return {'evidence': item['evidence'], 'samples': item['samples'], 'effective_samples': round(item['effective_samples'], 6),
            'multiplier': item['multiplier'], 'hit_rate': item['rate'], 'latest_resolution_at': _iso(item['latest_accepted_us'])}


def personas(pack_name, *, cutoff=None, regime=None, sort='id', limit=50, offset=0,
             credibility_path=CREDIBILITY_PATH, clock=_now_us):
    """A bounded, stably sorted page of every persona in a pack at a point in time."""
    pack = _pack(pack_name)
    if regime is not None and regime not in REGIMES:
        raise ValueError('Unknown regime')
    if sort not in SORTS:
        raise ValueError('Unknown sort')
    if type(limit) is not int or not 1 <= limit <= PAGE_LIMIT or type(offset) is not int or not 0 <= offset <= len(pack.agents):
        raise ValueError('Invalid page')
    cutoff_us = _cutoff(cutoff, clock())
    store, state = _view(credibility_path)
    table, latest = {}, None
    try:
        if store is not None:
            table = store.live_table(pack.sha256, cutoff_us)
            latest = max((entry['latest_accepted_us'] for entry in table.values()), default=None)
    except Exception:
        table, state = {}, 'unavailable'
    finally:
        if store is not None:
            store.close()
    rows = [{'persona_id': agent.id, 'role': agent.role_label, **_entry(table.get(agent.id), regime)} for agent in pack.agents]
    keys = {'id': lambda row: row['persona_id'], 'samples': lambda row: (-row['samples'], row['persona_id']),
            'multiplier_desc': lambda row: (-row['multiplier'], row['persona_id']),
            'multiplier_asc': lambda row: (row['multiplier'], row['persona_id'])}
    rows.sort(key=keys[sort])
    page = rows[offset:offset + limit]
    return {'state': state, 'cutoff': _iso(cutoff_us), 'pack': {'id': pack.id, 'sha256': pack.sha256}, 'regime': regime,
            'scale': SCALES, 'model': MODEL, 'evidence': 'measured' if table else 'none',
            'eligible_samples': sum(entry['samples'] for entry in table.values()),
            'latest_resolution_at': _iso(latest), 'total': len(rows), 'offset': offset, 'limit': limit,
            'next_offset': offset + limit if offset + limit < len(rows) else None, 'personas': page}


def persona(pack_name, persona_id, *, cutoff=None, credibility_path=CREDIBILITY_PATH, clock=_now_us):
    """One persona's global reading and every regime, at a point in time."""
    pack = _pack(pack_name)
    if not isinstance(persona_id, str) or not _PERSONA.fullmatch(persona_id):
        raise ValueError('Invalid persona')
    agent = next((candidate for candidate in pack.agents if candidate.id == persona_id), None)
    if agent is None:
        raise LookupError('Unknown persona in this pack')
    cutoff_us = _cutoff(cutoff, clock())
    store, state = _view(credibility_path)
    entry = None
    try:
        if store is not None:
            entry = reliability_table(store.live_rows(pack.sha256, cutoff_us, persona_id), cutoff_us).get(persona_id)
    except Exception:
        entry, state = None, 'unavailable'
    finally:
        if store is not None:
            store.close()
    return {'state': state, 'cutoff': _iso(cutoff_us), 'pack': {'id': pack.id, 'sha256': pack.sha256},
            'persona_id': agent.id, 'role': agent.role_label, 'scale': SCALES, 'model': MODEL,
            'global': _entry(entry, None),
            'regimes': [{'regime': regime, **_entry(entry, regime)} for regime in REGIMES]}


def replay_status(replay_id, *, ledger_path=LEDGER_PATH, credibility_path=CREDIBILITY_PATH):
    """Where one decision stands. Older replays with no frozen target are reported as unscorable, never invented."""
    if not isinstance(replay_id, str) or not _HEX64.fullmatch(replay_id):
        raise ValueError('Invalid replay')
    ledger = LiveReplayLedger.open_readonly(ledger_path)
    if ledger is None:
        raise LookupError('Unknown replay')
    try:
        try:
            report = ledger.canonical_trace(replay_id)
        except LookupError:
            if ledger.is_comparison(replay_id):
                return {'replay_id': replay_id, 'state': 'ineligible', 'reason': 'comparison observation, not a decision'}
            raise
        except ValueError:
            return {'replay_id': replay_id, 'state': 'corrupt', 'reason': 'integrity check failed'}
    finally:
        ledger.close()
    results = report.get('results', [])
    credibility_weights = [row['credibility_weight'] for row in results if 'credibility_weight' in row]
    multipliers = [row['reliability_multiplier'] for row in results if 'reliability_multiplier' in row]
    provenance = report.get('provenance') or {}
    weights = {'credibility': {'basis': 'history' if any(w != .5 for w in credibility_weights) else 'prior',
                               'min': min(credibility_weights, default=None), 'max': max(credibility_weights, default=None)},
               'reliability': {'basis': 'live_resolved' if multipliers else 'neutral',
                               'min': min(multipliers, default=MULTIPLIER_NEUTRAL),
                               'max': max(multipliers, default=MULTIPLIER_NEUTRAL),
                               'cutoff': (provenance.get('reliability') or {}).get('cutoff', provenance.get('cutoff'))}}
    base = {'replay_id': replay_id, 'pack': (report.get('pack') or {}).get('id'), 'cutoff': provenance.get('cutoff'),
            'source': report.get('replay_source', 'live_seeded'), 'weights': weights}
    try:
        forecast, _ = eligibility(report)
    except ResolutionError as error:
        return {**base, 'state': error.code, 'reason': str(error)}
    target = forecast['target']
    base.update(regime=forecast['regime'], evaluate_at=target['evaluate_at'], window_seconds=target['window_seconds'])
    store, state = _view(credibility_path)
    resolution = None
    try:
        if store is not None:
            resolution = store.resolution(replay_id)
    except Exception:
        state = 'unavailable'
    finally:
        if store is not None:
            store.close()
    if state == 'unavailable':
        return {**base, 'state': 'unavailable', 'reason': 'credibility store could not be read'}
    if resolution is None:
        return {**base, 'state': 'unresolved'}
    return {**base, 'state': 'resolved', 'resolved_at': _iso(resolution['accepted_us']), 'scored': resolution['scored'],
            'skipped': json.loads(resolution['skipped']), 'truth': bool(resolution['truth'])}


# ------------------------------------------------------------------ daemon boundary


def handle_credibility(payload, *, session_exists=None, is_private=None, **paths):
    """IPC boundary. Incognito is answered before any store, ledger or pack is touched."""
    operation, session_id = payload.get('operation'), payload.get('session_id')
    if operation not in OPERATIONS:
        raise ValueError('Unknown credibility operation')
    if not isinstance(session_id, str) or not 1 <= len(session_id) <= 128:
        raise ValueError('Invalid session')
    if is_private is None:
        from utils.memory import is_incognito_session as is_private
    if payload.get('incognito') is True or is_private(session_id):
        return {'private': True, 'state': 'private', 'personas': [], 'regimes': []}
    if payload.get('incognito') not in (None, False):
        raise ValueError('Invalid privacy flag')
    if session_exists is None:
        from utils.memory import get_session
        session_exists = lambda sid: get_session(sid) is not None
    if not session_exists(session_id):
        raise LookupError('Chat session does not exist')
    allowed = {'operation', 'session_id', 'incognito', 'pack', 'persona_id', 'replay_id', 'cutoff', 'regime', 'sort',
               'limit', 'offset'}
    if set(payload) - allowed:
        raise ValueError('Unknown credibility field')
    ledger = {'ledger_path': paths['ledger_path']} if 'ledger_path' in paths else {}
    store = {'credibility_path': paths['credibility_path']} if 'credibility_path' in paths else {}
    clock = {'clock': paths['clock']} if 'clock' in paths else {}
    if operation == 'credibility_replay':
        return replay_status(payload.get('replay_id'), **ledger, **store)
    if operation == 'credibility_persona':
        return persona(payload.get('pack'), payload.get('persona_id'), cutoff=payload.get('cutoff'), **store, **clock)
    return personas(payload.get('pack'), cutoff=payload.get('cutoff'), regime=payload.get('regime'),
                    sort=payload.get('sort', 'id'), limit=payload.get('limit', 50), offset=payload.get('offset', 0),
                    **store, **clock)
