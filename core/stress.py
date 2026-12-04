"""Multi-pack counterfactual stress testing: request validation, paired matrix maths, the immutable comparison document.

A comparison answers one question: how do the industry packs respond when a stated baseline is changed by a stated,
hypothetical shock? Everything here is pure data (no I/O): execution lives in ``core.pipeline`` and storage in
``core.swarm_jobs``. Nothing in this module can reach live credibility evidence, a saved chat, the live graph or a watch.

Contracts (all deterministic and unit tested):

* A shock is validated data: a named scenario of 1-4 numeric changes (``add``, ``set``, ``scale``, ``percent_change``) on
  metrics that exist in the baseline, in the metric's own declared unit. Shock labels never reach a prompt.
* A scenario is the baseline with its changes applied to the *latest observation only*; every other row is untouched.
* Within a pack every branch uses the same persona seeds (the random stream is ``STREAM_ID``, independent of the
  scenario), the same frozen credibility scores and reliability multipliers, and the same cutoff.
* Cell arithmetic always uses the fixed position ``support``: the percentage-point change is
  ``(scenario support share - baseline support share) * 100`` where a share is weighted support votes over the total
  weighted votes of that branch. A reversal cannot hide behind two different winners' shares.
"""

from dataclasses import dataclass
import math
import re

from core.ingestion import canonical, normalize_observations, timestamp
from core.live_replay import digest, persona_seed
from core.swarm_packs import PACK_NAMES

SCHEMA = 'maximus-stress-comparison'
VERSION = 1
STREAM_ID = 'stress-v1'
PACKS = tuple(sorted(PACK_NAMES))
MAX_SHOCKS = 4
MAX_CHANGES = 4
MAX_ROWS = 24
MAX_METRICS = 8
MAX_LABEL = 80
OPERATIONS = ('add', 'set', 'scale', 'percent_change')
REPLAY_MODES = ('live_seeded', 'recorded')
SOURCES = ('live_model', 'recorded', 'injected_worker', 'deterministic_reference')
MATERIAL_DELTA_PP = 10.0           # a spread this large between packs for one scenario is flagged as material
MAX_VALUE = 1e12
MAX_REQUEST_BYTES = 48 * 1024
DETAIL_LIMIT = 64                   # changed personas returned by one bounded cell-detail request
NOTICE = 'These are hypothetical scenario comparisons. Actual outcomes are unknown.'
POSITIONS = ('support', 'oppose', 'uncertain')

_ID = re.compile(r'[a-z][a-z0-9_-]{0,31}')
_METRIC = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,31}')
_UNIT = re.compile(r'[A-Za-z][A-Za-z0-9 /._-]{0,15}')
_RESERVED_ROW_FIELDS = {'timestamp', 'available_at', 'observed_at', 'actual', 'outcome', 'target', 'outcome_timestamp',
                        'private', 'personal', 'scope'}


class StressError(ValueError):
    """A request or document the comparison engine refuses, with a short stable ``code``."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _round(value):
    return float(f'{value:.12g}')


def _printable(text, limit, what):
    if (not isinstance(text, str) or not 1 <= len(text.strip()) <= limit
            or any(ord(character) < 32 or ord(character) == 127 for character in text)):
        raise StressError('invalid_request', f'{what} must be 1-{limit} printable characters')
    return ' '.join(text.split())


# ------------------------------------------------------------------ request


def normalize_request(raw, *, now_us):
    """Validate a raw request into its canonical, hashable form. Raises StressError; never executes anything.

    ``now_us`` is the injected real clock in integer microseconds: a cutoff after it is future evidence.
    """
    if not isinstance(raw, dict):
        raise StressError('invalid_request', 'A comparison request must be an object')
    unknown = set(raw) - {'version', 'cutoff', 'seed', 'packs', 'baseline', 'signal', 'shocks', 'replay_mode'}
    if unknown:
        raise StressError('invalid_request', 'Unknown request field')
    try:
        size = len(canonical(raw).encode())
    except (ValueError, TypeError, RecursionError):
        raise StressError('invalid_request', 'The request must be finite JSON data') from None
    if size > MAX_REQUEST_BYTES:
        raise StressError('too_large', 'The comparison request exceeds its size budget')
    if raw.get('version', VERSION) != VERSION or type(raw.get('version', VERSION)) is not int:
        raise StressError('invalid_request', f'Only comparison request version {VERSION} is supported')
    seed = raw.get('seed', 0)
    if type(seed) is not int or not 0 <= seed < 2 ** 63:
        raise StressError('invalid_request', 'seed must be an integer from 0 to 2**63 - 1')
    mode = raw.get('replay_mode', 'live_seeded')
    if mode not in REPLAY_MODES:
        raise StressError('invalid_request', 'replay_mode must be live_seeded or recorded')
    packs = raw.get('packs')
    if (not isinstance(packs, list) or not 1 <= len(packs) <= len(PACKS) or len(set(map(str, packs))) != len(packs)
            or any(pack not in PACKS for pack in packs)):
        raise StressError('invalid_request', 'Select 1-3 distinct packs: ' + ', '.join(PACKS))
    cutoff_text, cutoff_us = _cutoff(raw.get('cutoff'), now_us)
    rows, units, baseline_digest = _baseline(raw.get('baseline'), cutoff_text)
    metrics = sorted(units)
    signal = raw.get('signal')
    if signal is None:
        signal = next((name for name in ('value', 'price', 'demand', 'inventory') if name in units), metrics[0])
    if signal not in units:
        raise StressError('invalid_request', 'signal must be a metric present in the baseline')
    shocks = _shocks(raw.get('shocks'), rows, units)
    return {'version': VERSION, 'cutoff': cutoff_text, 'cutoff_us': cutoff_us, 'seed': seed, 'replay_mode': mode,
            'packs': sorted(packs), 'signal': signal, 'units': units,
            'baseline': {'rows': rows, 'digest': baseline_digest}, 'shocks': shocks}


def _cutoff(value, now_us):
    if value is None:
        text, micros = timestamp(_iso_from_us(now_us))
    else:
        try:
            text, micros = timestamp(value)
        except (ValueError, OverflowError, TypeError):
            raise StressError('invalid_request', 'cutoff must be an ISO-8601 timestamp with a timezone') from None
    if micros > now_us:
        raise StressError('future_evidence', 'The decision cutoff cannot be in the future')
    return text, micros


def _iso_from_us(micros):
    from datetime import datetime, timedelta, timezone
    return (datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=micros)).isoformat()


def _baseline(raw, cutoff_text):
    if not isinstance(raw, dict) or set(raw) - {'observations', 'units'}:
        raise StressError('invalid_request', 'baseline must contain observations and units only')
    observations, units = raw.get('observations'), raw.get('units')
    if not isinstance(observations, list) or not 1 <= len(observations) <= MAX_ROWS:
        raise StressError('invalid_request', f'baseline.observations needs 1-{MAX_ROWS} rows')
    if not isinstance(units, dict) or not 1 <= len(units) <= MAX_METRICS:
        raise StressError('invalid_request', f'baseline.units must name 1-{MAX_METRICS} metrics')
    for metric, unit in units.items():
        if not isinstance(metric, str) or not _METRIC.fullmatch(metric) or metric.casefold() in _RESERVED_ROW_FIELDS:
            raise StressError('unknown_metric', 'Invalid metric name')
        if not isinstance(unit, str) or not _UNIT.fullmatch(unit):
            raise StressError('invalid_unit', 'Units are 1-16 characters starting with a letter')
        if unit in ('ratio', 'percent'):
            raise StressError('ambiguous_percentage', '"ratio" and "percent" are reserved for scale and percent_change; '
                                                      'declare a concrete unit such as "pct_pts" or "fraction"')
    for observation in observations:
        if not isinstance(observation, dict):
            raise StressError('invalid_request', 'Each baseline observation must be an object')
        if any(isinstance(key, str) and key.casefold() in _RESERVED_ROW_FIELDS - {'timestamp', 'available_at'} for key in observation):
            raise StressError('unknown_metric', 'Baseline rows cannot carry targets, outcomes or private fields')
    try:
        # Rows must not carry targets, outcomes or private fields; later-than-cutoff rows are withheld by the adapter and
        # we refuse the request when that would silently change the baseline (future evidence is ineligible).
        clean, provenance = normalize_observations(observations, as_of=cutoff_text, received_at=cutoff_text)
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise StressError('invalid_request', 'baseline observations are invalid or none are available at the cutoff') from None
    if provenance['withheld_records']:
        raise StressError('future_evidence', 'Baseline observations after the cutoff are ineligible evidence')
    seen = set()
    rows = []
    for row in clean:
        values = {key: value for key, value in row.items() if key not in ('timestamp', 'available_at')}
        if not values or any(key not in units for key in values):
            raise StressError('unknown_metric', 'Every observed field needs a declared unit')
        if any(not _finite(value) or abs(value) >= MAX_VALUE for value in values.values()):
            raise StressError('invalid_request', 'Observation values must be finite numbers')
        seen.update(values)
        rows.append(dict({key: _round(float(value)) for key, value in values.items()},
                         timestamp=row['timestamp'], available_at=row['available_at']))
    if set(units) - seen:
        raise StressError('unknown_metric', 'A declared unit names a metric that is never observed')
    if len({row['timestamp'] for row in rows}) != len(rows):
        raise StressError('invalid_request', 'Observation timestamps must be distinct')
    return rows, {key: units[key] for key in sorted(units)}, digest([rows, sorted(units.items())])


def _shocks(raw, rows, units):
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_SHOCKS:
        raise StressError('invalid_request', f'Provide 1-{MAX_SHOCKS} shocks')
    latest, shocks, ids = rows[-1], [], set()
    for entry in raw:
        if not isinstance(entry, dict) or set(entry) - {'id', 'label', 'changes'}:
            raise StressError('invalid_request', 'A shock has an id, a label and changes only')
        name = entry.get('id')
        if not isinstance(name, str) or not _ID.fullmatch(name) or name == 'baseline':
            raise StressError('invalid_request', 'Shock ids are lowercase letters, digits, - or _, and not "baseline"')
        if name in ids:
            raise StressError('duplicate_id', 'Shock ids must be unique')
        ids.add(name)
        label = _printable(entry.get('label'), MAX_LABEL, 'A shock label')
        changes = entry.get('changes')
        if not isinstance(changes, list) or not 1 <= len(changes) <= MAX_CHANGES:
            raise StressError('invalid_request', f'A shock has 1-{MAX_CHANGES} changes')
        normalized, metrics = [], set()
        for change in changes:
            if not isinstance(change, dict) or set(change) != {'metric', 'operation', 'value', 'unit'}:
                raise StressError('invalid_request', 'A change needs exactly metric, operation, value and unit')
            metric, operation, value, unit = change['metric'], change['operation'], change['value'], change['unit']
            if not isinstance(metric, str) or metric not in units:
                raise StressError('unknown_metric', 'A shock may only change a metric present in the baseline')
            if metric in metrics:
                raise StressError('duplicate_id', 'A shock may change each metric once')
            metrics.add(metric)
            if operation not in OPERATIONS:
                raise StressError('invalid_operation', 'Operations are ' + ', '.join(OPERATIONS))
            if not _finite(value) or abs(value) > MAX_VALUE:
                raise StressError('invalid_request', 'A change value must be a finite number')
            if operation in ('add', 'set'):
                if unit != units[metric]:
                    raise StressError('incompatible_unit', f'{operation} on {metric} must use its unit, {units[metric]}')
            elif operation == 'scale':
                if unit != 'ratio' or value < 0 or value > 1000:
                    raise StressError('incompatible_unit', 'scale takes a ratio from 0 to 1000 (1.2 means 120% of the current value)')
            else:
                if unit != 'percent' or not -100 <= value <= 1000:
                    raise StressError('ambiguous_percentage',
                                      'percent_change takes unit "percent" and a value from -100 to 1000 '
                                      '(20 means +20% of the current value, not 20 percentage points)')
            normalized.append({'metric': metric, 'operation': operation, 'value': _round(float(value)), 'unit': unit})
        normalized.sort(key=lambda item: item['metric'])
        applied = apply_changes(latest, normalized)        # raises if a result is not finite or out of range
        shocks.append({'id': name, 'label': label, 'changes': normalized,
                       'changed_inputs': applied[1], 'digest': digest(normalized)})
    return sorted(shocks, key=lambda item: item['id'])


def apply_changes(row, changes):
    """(new row, changed inputs). Only the declared metrics change; every other field is copied unchanged."""
    result = dict(row)
    changed = []
    for change in changes:
        before = row[change['metric']]
        operation, value = change['operation'], change['value']
        after = (before + value if operation == 'add' else value if operation == 'set'
                 else before * value if operation == 'scale' else before * (1 + value / 100))
        if not math.isfinite(after) or abs(after) >= MAX_VALUE:
            raise StressError('invalid_request', 'A change moves a metric outside the supported range')
        after = _round(after)
        result[change['metric']] = after
        changed.append({'metric': change['metric'], 'from': before, 'to': after, 'unit': change['unit'],
                        'operation': operation, 'value': value})
    return result, changed


def scenario_rows(request, shock=None):
    """Rows of one branch: the baseline, or the baseline with a shock applied to its latest observation."""
    rows = [dict(row) for row in request['baseline']['rows']]
    if shock is not None and shock['changes']:
        rows[-1] = apply_changes(rows[-1], shock['changes'])[0]
    return rows


def comparison_identity(request):
    """The identity of what is asked: every material assumption and every label, independent of how it is answered."""
    material = {'schema': SCHEMA, 'version': VERSION, 'stream': STREAM_ID, 'cutoff': request['cutoff'], 'seed': request['seed'],
                'replay_mode': request['replay_mode'], 'packs': request['packs'], 'signal': request['signal'],
                'units': request['units'], 'baseline': request['baseline']['digest'],
                'shocks': [{'id': s['id'], 'label': s['label'], 'changes': s['changes']} for s in request['shocks']]}
    return digest(material)


# ------------------------------------------------------------------ briefs and per-branch provenance


def brief(request, rows, changed, *, budget=900):
    """The prompt a branch's personas see. It carries no shock id or label: a no-op shock yields the baseline brief."""
    signal, unit = request['signal'], request['units'][request['signal']]
    changed = [item for item in changed if item['from'] != item['to']]       # a change that moves nothing is no change
    lines = [f'Hypothetical stress test; the data are synthetic and actual outcomes are unknown. '
             f'Does the operating plan for {signal} ({unit}) remain sound under these conditions? '
             'Answer support for yes, oppose for no, uncertain to abstain.',
             'Units: ' + ', '.join(f'{metric} in {unit_}' for metric, unit_ in request['units'].items()) + '.',
             'Changed inputs relative to the baseline: ' + (
                 '; '.join(f"{item['metric']} {item['from']:.12g} to {item['to']:.12g} {request['units'][item['metric']]}"
                           for item in changed) if changed else 'none') + '.']
    shown, used = [], 0
    for row in reversed(rows):
        compact = canonical({key: value for key, value in row.items() if key != 'available_at'})
        if shown and used + len(compact) > budget:
            break
        shown.append(compact)
        used += len(compact)
    lines.append(f'Observations through {request["cutoff"]}, oldest first; the last is the current state '
                 f'({len(shown)} of {len(rows)} shown): ' + ' '.join(reversed(shown)))
    return '\n'.join(lines)


def branch_provenance(request, rows, shock, *, regime, reliability=None):
    """Hash-protected provenance of one branch. ``hypothetical`` makes the replay ineligible for outcome learning."""
    provenance = {'hypothetical': True, 'kind': 'stress_branch', 'stream_id': STREAM_ID, 'cutoff': request['cutoff'],
                  'source': 'synthetic stress test', 'signal': request['signal'], 'units': request['units'],
                  'regime': regime, 'changes_digest': digest(shock['changes'] if shock else []),
                  'input_digest': digest(rows)}
    if reliability:
        provenance['reliability'] = reliability
    return provenance


def reference_seed(request):
    """One seed for every deterministic-reference branch of a comparison, so branches share their random draws."""
    return int(digest([request['seed'], STREAM_ID])[:8], 16)


def persona_seeds(request, persona_ids):
    return {persona: persona_seed(request['seed'], STREAM_ID, 0, persona) for persona in persona_ids}


# ------------------------------------------------------------------ branch vectors and cells


def branch_vector(report):
    """Compact per-persona ballots of one branch report: {persona: (position|None, weight, role, seed)}."""
    vector = {}
    for row in report.get('results', []):
        assessment = row.get('assessment')
        position = assessment.get('position') if isinstance(assessment, dict) else None
        weight = float(row.get('vote_weight') or 0.)
        vector[row['id']] = (position if position in POSITIONS else None, weight if position else 0.,
                             row.get('role', ''), row.get('seed'))
    return vector


def branch_summary(vector):
    """Votes, shares and counts of one branch, computed from the ballots alone (identical for every ballot source)."""
    votes = {position: math.fsum(weight for position_, weight, _, _ in vector.values() if position_ == position)
             for position in POSITIONS}
    total = math.fsum(votes.values())
    leaders = [position for position in POSITIONS if total and votes[position] == max(votes.values())]
    valid = sum(position is not None for position, _, _, _ in vector.values())
    return {'valid': valid, 'missing': len(vector) - valid, 'personas': len(vector),
            'participation': sum(position is not None and weight > 0 for position, weight, _, _ in vector.values()) / 256,
            'votes': votes, 'total_weight': total, 'tied': len(leaders) > 1,
            'position': (leaders[0] if len(leaders) == 1 else 'uncertain') if total else None,
            'support_share': votes['support'] / total if total else None}


def _pp(value):
    return None if value is None else _round(value * 100)


def _share(value):
    return 'n/a' if value is None else f'{value * 100:.1f}%'


def _signed(value):
    if value is None:
        return 'n/a'
    text = f'{value:+.1f}'
    return '0.0' if float(text) == 0 else text


def make_cell(pack, scenario, baseline, branch, *, problems=()):
    """One matrix cell from two branch records ``{summary, vector, source, replay_id}`` (or None when a branch failed).

    Status: ``failed`` (a branch is missing or carries no weight, so no number is claimed), ``incomparable`` (the two
    branches are not from the same pack version, source, units, signal, cutoff or random stream), ``partial`` (some
    personas lack a valid ballot; every number uses the personas present on both sides) or ``ok``.
    """
    cell = {'pack': pack, 'scenario': scenario, 'status': 'ok', 'reason': None, 'flipped': None, 'reversed': None,
            'baseline': None, 'scenario_result': None, 'delta_support_pp': None, 'matched_personas': 0,
            'changed_personas': None, 'changed_share': None, 'paired_seeds': None, 'replay_id': None,
            'baseline_replay_id': None}
    if baseline is None or branch is None:
        return _fail(cell, 'failed', 'a branch could not be run' if baseline and not branch else 'the baseline could not be run')
    cell['replay_id'], cell['baseline_replay_id'] = branch.get('replay_id'), baseline.get('replay_id')
    base, scen = baseline['summary'], branch['summary']
    cell['baseline'] = _result(base, baseline)
    cell['scenario_result'] = _result(scen, branch)
    if problems:
        return _fail(cell, 'incomparable', 'differs in ' + ', '.join(problems), keep=True)
    if not base['total_weight'] or not scen['total_weight']:
        return _fail(cell, 'failed', 'a branch has no weighted ballots', keep=True)
    both = [persona for persona, (position, _, _, _) in baseline['vector'].items()
            if position is not None and branch['vector'].get(persona, (None,))[0] is not None]
    changed = sum(baseline['vector'][persona][0] != branch['vector'][persona][0] for persona in both)
    cell['matched_personas'] = len(both)
    cell['changed_personas'] = changed
    cell['changed_share'] = changed / len(both) if both else None
    cell['delta_support_pp'] = _pp(scen['support_share'] - base['support_share'])
    cell['flipped'] = base['position'] != scen['position']
    cell['reversed'] = {base['position'], scen['position']} == {'support', 'oppose'}
    seeds = {persona: row[3] for persona, row in baseline['vector'].items()}
    cell['paired_seeds'] = seeds == {persona: row[3] for persona, row in branch['vector'].items()}
    if base['missing'] or scen['missing']:
        cell['status'], cell['reason'] = 'partial', 'some personas have no valid ballot on one side'
    cell['display'] = {'baseline_support': _share(base['support_share']), 'scenario_support': _share(scen['support_share']),
                       'delta_pp': _signed(cell['delta_support_pp']), 'changed': _count(changed, len(both)),
                       'baseline_participation': _share(base['participation']), 'scenario_participation': _share(scen['participation'])}
    return cell


def _count(changed, matched):
    return 'n/a' if not matched else f'{changed} of {matched}'


def _result(summary, record):
    return {'position': summary['position'], 'tied': summary['tied'], 'support_share': None if summary['support_share'] is None
            else _round(summary['support_share']), 'participation': _round(summary['participation']),
            'valid_ballots': summary['valid'], 'missing_ballots': summary['missing'], 'source': record.get('source'),
            'weighted_votes': {key: _round(value) for key, value in summary['votes'].items()},
            'display': {'support': _share(summary['support_share']), 'participation': _share(summary['participation'])}}


def _fail(cell, status, reason, keep=False):
    cell['status'], cell['reason'] = status, reason
    cell['display'] = {'baseline_support': _share(cell['baseline']['support_share'] if keep and cell['baseline'] else None),
                       'scenario_support': _share(cell['scenario_result']['support_share'] if keep and cell['scenario_result'] else None),
                       'delta_pp': 'n/a', 'changed': 'n/a', 'baseline_participation': 'n/a', 'scenario_participation': 'n/a'}
    return cell


def incompatibilities(baseline, branch):
    """What differs between two branches that must match for a paired comparison (empty when they are comparable)."""
    problems = []
    for field, label in (('source', 'ballot source'), ('pack_sha', 'pack version'), ('units', 'units'), ('signal', 'signal'),
                         ('cutoff', 'cutoff'), ('stream_id', 'random stream')):
        if baseline.get(field) != branch.get(field):
            problems.append(label)
    return problems


def disagreement(cells, scenario_ids):
    """Per scenario: do the packs agree on the response? Only cells that carry numbers take part."""
    rows = []
    for scenario in scenario_ids:
        usable = [cell for cell in cells if cell['scenario'] == scenario and cell['delta_support_pp'] is not None]
        flipped = sorted(cell['pack'] for cell in usable if cell['flipped'])
        deltas = [cell['delta_support_pp'] for cell in usable]
        spread = _round(max(deltas) - min(deltas)) if len(deltas) > 1 else 0.0
        rows.append({'scenario': scenario, 'packs_compared': sorted(cell['pack'] for cell in usable), 'packs_flipped': flipped,
                     'packs_reversed': sorted(cell['pack'] for cell in usable if cell['reversed']),
                     'spread_pp': spread, 'material': bool(len(usable) > 1 and (0 < len(flipped) < len(usable)
                                                                               or spread >= MATERIAL_DELTA_PP)),
                     'display': {'spread_pp': f'{spread:.1f}'}})
    return rows


# ------------------------------------------------------------------ the immutable document


@dataclass
class Branch:
    """One executed branch of one pack, ready to be turned into a cell."""
    summary: dict
    vector: dict
    source: str
    replay_id: str | None
    pack_sha: str
    units: dict
    signal: str
    cutoff: str
    stream_id: str

    def meta(self):
        return {'summary': self.summary, 'vector': self.vector, 'source': self.source, 'replay_id': self.replay_id,
                'pack_sha': self.pack_sha, 'units': self.units, 'signal': self.signal, 'cutoff': self.cutoff,
                'stream_id': self.stream_id}


def build_comparison(request, packs, execution):
    """The canonical comparison document and the per-cell vectors kept behind bounded detail requests.

    ``packs`` maps a pack id to ``{'sha256', 'name', 'regime', 'frozen': {...}, 'branches': {scenario_id: Branch|None,
    'baseline': Branch|None}, 'source', 'downgraded'}``. ``execution`` carries the run facts. Timings, job ids and paths
    are excluded so independent runs from the same inputs produce the same bytes.
    """
    scenario_ids = [shock['id'] for shock in request['shocks']]
    cells, pack_rows, vectors, missing = [], [], {}, []
    for pack in request['packs']:
        entry = packs[pack]
        branches = entry['branches']
        base = branches.get('baseline')
        base_meta = base.meta() if base else None
        if base is not None:
            vectors[(pack, 'baseline')] = base.vector
        pack_rows.append({'id': pack, 'name': entry['name'], 'sha256': entry['sha256'], 'regime': entry['regime'],
                          'ballot_source': entry['source'], 'downgraded': entry.get('downgraded'),
                          'frozen': entry['frozen'],
                          'baseline': None if base is None else dict(_result(base.summary, base_meta),
                                                                     replay_id=base.replay_id),
                          'paired_seed_digest': None if base is None else digest(sorted(
                              (persona, row[3]) for persona, row in base.vector.items()))})
        for scenario in scenario_ids:
            branch = branches.get(scenario)
            if branch is not None:
                vectors[(pack, scenario)] = branch.vector
            problems = [] if not (base and branch) else incompatibilities(base_meta, branch.meta())
            cell = make_cell(pack, scenario, base_meta, None if branch is None else branch.meta(), problems=problems)
            cells.append(cell)
            if cell['status'] != 'ok':
                missing.append({'pack': pack, 'scenario': scenario, 'status': cell['status'], 'reason': cell['reason']})
    sources = sorted({entry['source'] for entry in packs.values()})
    document = {
        'schema': SCHEMA, 'version': VERSION, 'kind': 'stress_comparison', 'comparison_id': comparison_identity(request),
        'notice': NOTICE,
        'request': {'cutoff': request['cutoff'], 'seed': request['seed'], 'replay_mode': request['replay_mode'],
                    'signal': request['signal'], 'units': request['units'], 'packs': request['packs'],
                    'baseline': {'rows': request['baseline']['rows'], 'digest': request['baseline']['digest']},
                    'question_template': 'Does the operating plan for the signal remain sound under these conditions?'},
        'scenarios': [{'id': shock['id'], 'label': shock['label'], 'changes': shock['changes'],
                       'changed_inputs': shock['changed_inputs'], 'noop': all(item['from'] == item['to'] for item in shock['changed_inputs'])}
                      for shock in request['shocks']],
        'execution': {'ballot_source': sources[0] if len(sources) == 1 else 'mixed', 'ballot_sources': sources,
                      'seed': request['seed'], 'stream_id': STREAM_ID, 'personas_per_pack': 256,
                      'baseline_runs': len(request['packs']), 'scenario_runs': len(request['packs']) * len(scenario_ids),
                      'persona_matching': 'within each pack only, by persona id',
                      'models': execution.get('models', []), 'downgrades': execution.get('downgrades', [])},
        'packs': pack_rows, 'matrix': cells, 'material_disagreement': disagreement(cells, scenario_ids),
        'missing': missing,
        'definitions': {
            'support_share': 'weighted support votes / total weighted votes of the branch (support + oppose + uncertain)',
            'delta_support_pp': '(scenario support share - baseline support share) x 100, a fixed-position change',
            'personas_changed': 'personas with a valid ballot on both sides whose position differs / personas with a valid ballot on both sides',
            'participation': 'personas with a valid, positively weighted ballot / 256',
            'flipped': 'the consensus position differs; a tie reports uncertain',
            'material': f'packs disagree on whether the consensus flipped, or the change differs between packs by at least {MATERIAL_DELTA_PP:g} percentage points',
            'failed_or_incomparable': 'no number is claimed; the cell shows n/a and the reason'}}
    if 'deterministic_reference' in sources:
        document['definitions']['reference_ballots'] = (
            'The deterministic reference forecasts the signal metric from its own observation history only, so a scenario that '
            'changes other metrics cannot move it; live-model and injected-worker ballots see every changed input.')
    document['result_digest'] = digest([document['matrix'], document['packs'], document['material_disagreement']])
    try:
        encoded = canonical(document)
    except (ValueError, TypeError, RecursionError):
        raise StressError('invalid_request', 'The comparison is not finite JSON data') from None
    if len(encoded.encode()) > 512 * 1024:
        raise StressError('too_large', 'The comparison exceeds its result budget')
    return document, vectors


def cell_detail(vectors, pack, scenario, *, limit=DETAIL_LIMIT):
    """What changed inside one pack for one scenario. Bounded: at most ``limit`` personas, never a 256-row trace."""
    base, branch = vectors.get((pack, 'baseline')), vectors.get((pack, scenario))
    if base is None or branch is None:
        raise LookupError('No result for that pack and scenario')
    changed, transitions, roles, matched = [], {}, {}, 0
    for persona in sorted(base):
        before, after = base[persona], branch.get(persona)
        if before[0] is None or after is None or after[0] is None:
            continue
        matched += 1
        if before[0] != after[0]:
            key = f'{before[0]}>{after[0]}'
            transitions[key] = transitions.get(key, 0) + 1
            roles[before[2]] = roles.get(before[2], 0) + 1
            changed.append({'persona_id': persona, 'role': before[2], 'baseline': before[0], 'scenario': after[0],
                            'baseline_weight': _round(before[1]), 'scenario_weight': _round(after[1])})
    changed.sort(key=lambda item: (-abs(item['scenario_weight'] - item['baseline_weight']), item['persona_id']))
    return {'pack': pack, 'scenario': scenario, 'matched_personas': matched, 'changed_personas': len(changed),
            'transitions': dict(sorted(transitions.items())), 'roles_changed': dict(sorted(roles.items())),
            'changed': changed[:limit], 'truncated': len(changed) > limit, 'limit': limit}
