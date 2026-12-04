"""Pure helpers for the native probes: statistics, log-event correlation, power state, HUD verdicts.

Nothing here imports AppKit, a speech engine or a model client, so the default test suite
can exercise every decision with fixtures. A probe's evidence is only as good as its labels:
each timing carries the kind of observation behind it (`direct`, `observed_at`, `proxy`).
"""
from dataclasses import dataclass, field
import re
import statistics
import subprocess

# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------


def percentile(values, q=95):
    """Nearest-rank percentile. The same definition as `app.main.get_barge_in_stats`."""
    ordered = sorted(values)
    if not ordered:
        return None
    return ordered[min(len(ordered) - 1, max(0, (q * len(ordered) + 99) // 100 - 1))]


def summarize(samples, total):
    """Summarize one endpoint. `samples` holds only successful observations; `total` is the denominator."""
    values = [float(v) for v in samples if v is not None]
    return {'observed': len(values), 'total': total, 'missing': max(0, total - len(values)),
            'p50_ms': statistics.median(values) if values else None,
            'p95_ms': percentile(values, 95), 'max_ms': max(values) if values else None,
            'mean_ms': statistics.fmean(values) if values else None}


# ---------------------------------------------------------------------------
# Ollama server log events (owned server only)
# ---------------------------------------------------------------------------

RUNNER_RELEASE = re.compile(rb'slot\s+release:\s+id\s+(\d+)\s*\|\s*task\s+(\d+)\s*\|\s*stop processing')
HANDLER_EXIT = re.compile(rb'\[GIN\][^\n]*?\|\s*(\d{3})\s*\|[^\n]*?"(/api/[A-Za-z_/]+)"')


@dataclass
class LogEvent:
    kind: str                # 'handler' | 'release'
    arrived_ns: int          # monotonic time the line was first read; an upper bound on when it was written
    status: int | None = None
    path: str | None = None
    slot: int | None = None
    task: int | None = None


@dataclass
class LogEvents:
    """Incremental parser. Only complete lines become events; no line text is retained."""
    events: list = field(default_factory=list)
    _tail: bytes = b''

    def feed(self, data, arrived_ns):
        data = self._tail + data
        *lines, self._tail = data.split(b'\n')
        self._tail = self._tail[-4096:]
        for line in lines:
            release = RUNNER_RELEASE.search(line)
            if release:
                self.events.append(LogEvent('release', arrived_ns, slot=int(release[1]), task=int(release[2])))
                continue
            handler = HANDLER_EXIT.search(line)
            if handler:
                self.events.append(LogEvent('handler', arrived_ns, status=int(handler[1]),
                                            path=handler[2].decode('ascii', 'replace')))
        return len(lines)


def correlate_trial(events, *, trial_start_ns, onset_ns, followup_first_token_ns=None):
    """Attribute server events to the cancelled request of one trial.

    Returns {'handler': (status, arrived_ns), 'release': (status, arrived_ns, task)} where status is
    'observed', 'missing' or 'ambiguous'. Events that arrived before the trial are ignored. With a
    follow-up request in the window its own handler/release lines can also be present: the cancelled
    request is the one that started first (lowest llama-server task id) and whose line arrived before
    the follow-up produced its first token. A line that could belong to either request is ambiguous
    and is never counted as an observation.
    """
    window = [e for e in events if e.arrived_ns >= trial_start_ns]
    chats = sorted((e for e in window if e.kind == 'handler' and e.path == '/api/chat'), key=lambda e: e.arrived_ns)
    releases = sorted((e for e in window if e.kind == 'release'), key=lambda e: e.task)
    after = lambda e: e.arrived_ns >= onset_ns
    handler = ('missing', None)
    candidates = [e for e in chats if after(e)]
    if candidates:
        first = candidates[0]
        if followup_first_token_ns is not None and first.arrived_ns > followup_first_token_ns:
            handler = ('ambiguous', None)
        else:
            handler = ('observed', first.arrived_ns)
    release = ('missing', None, None)
    cancelled = [e for e in releases if after(e)]
    if cancelled:
        first = cancelled[0]
        if followup_first_token_ns is not None and len(cancelled) == 1 and first.arrived_ns > followup_first_token_ns:
            release = ('ambiguous', None, first.task)
        else:
            release = ('observed', first.arrived_ns, first.task)
    return {'handler': handler, 'release': release}


# ---------------------------------------------------------------------------
# Power and memory state (read-only)
# ---------------------------------------------------------------------------


def parse_power(ps_output, settings_output=''):
    """Parse `pmset -g ps` and `pmset -g` text. Unknown fields stay None: nothing is guessed."""
    text = ps_output or ''
    source = None
    first = re.search(r"Now drawing from '([^']+)'", text)
    if first:
        label = first.group(1).casefold()
        source = 'ac' if label.startswith('ac') else 'battery' if label.startswith('battery') else 'ups' if 'ups' in label else None
    percent = re.search(r'(\d{1,3})%', text)
    low_power = re.search(r'^\s*lowpowermode\s+(\d)', settings_output or '', re.M | re.I)
    return {'source': source, 'battery_percent': int(percent[1]) if percent else None,
            'charging': None if not percent else ('discharging' not in text and 'AC attached' in text),
            'low_power_mode': None if low_power is None else low_power[1] == '1'}


def power_state(run=None):
    run = run or (lambda *argv: subprocess.run(argv, capture_output=True, text=True, timeout=5).stdout)
    try:
        return parse_power(run('pmset', '-g', 'ps'), run('pmset', '-g'))
    except (OSError, subprocess.SubprocessError):
        return {'source': None, 'battery_percent': None, 'charging': None, 'low_power_mode': None}


def memory_state(run=None):
    """Free-memory percentage the OS reports, plus swap use in MiB (None where unreadable)."""
    run = run or (lambda *argv: subprocess.run(argv, capture_output=True, text=True, timeout=5).stdout)
    try:
        level = int(run('sysctl', '-n', 'kern.memorystatus_level').strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        level = None
    swap = None
    try:
        match = re.search(r'used\s*=\s*([\d.]+)M', run('sysctl', '-n', 'vm.swapusage'))
        swap = float(match[1]) if match else None
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return {'free_percent': level, 'swap_used_mib': swap}


# ---------------------------------------------------------------------------
# Native HUD acceptance
# ---------------------------------------------------------------------------

#: Tolerances are fixed here, before any measurement is compared against them.
HUD_CRITERIA = {
    'target_fps': 60.0,
    'min_fps': 57.0,                 # 5 % below the target, for rendered and delivered cadence
    'max_p95_interval_ms': 20.0,     # 1.2 frame periods
    'long_gap_ms': 33.4,             # two frame periods
    'max_long_gap_fraction': 0.01,   # at most 1 % of draw intervals may be this long
    'max_interval_ms': 100.0,        # no single stall of six frame periods or more
    'min_draw_utilization': 0.95,    # draws / min(target, delivered callbacks)
    'idle_target_fps': 30.0,
    'idle_tolerance_fps': 3.0,
    'min_display_hz': 60,
}
ACTIVE_STAGES = ('listening', 'thinking', 'speaking', 'swarm_active', 'replay_active')
VERDICTS = ('verified_normal_power_pass', 'observed_performance_failure',
            'power_or_display_limited', 'unavailable')


def stage_failures(row, criteria=HUD_CRITERIA, *, cadence=None):
    """Return failure codes for one active-stage window.

    A row carries `callback_fps` (rAF opportunities delivered), `rendered_fps` (HUD draw submissions)
    and `intervals_ms` (spacing of consecutive draws). `cadence` is None for the nominal 60 FPS target.
    Under Low Power Mode or a slower display it is the cadence the platform delivered instead, so the
    check answers a different question: did the HUD use the opportunities it was given?
    """
    nominal = cadence is None
    target = criteria['target_fps'] if nominal else cadence
    period = 1000.0 / target
    floor = criteria['min_fps'] if nominal else target * criteria['min_draw_utilization']
    long_gap_ms = criteria['long_gap_ms'] if nominal else period * 2 + .4
    max_p95_ms = criteria['max_p95_interval_ms'] if nominal else period * 1.2
    max_gap_ms = criteria['max_interval_ms'] if nominal else period * 6
    callbacks, rendered = row.get('callback_fps') or 0.0, row.get('rendered_fps') or 0.0
    failures = []
    if nominal and callbacks < floor:
        failures.append('callbacks_below_target')
    if rendered < floor:
        failures.append('draws_below_target')
    # A healthy callback stream with a fraction of it drawn is a HUD problem, not a platform one.
    if callbacks and rendered < criteria['min_draw_utilization'] * min(target, callbacks):
        failures.append('draw_utilization_low')
    intervals = [float(v) for v in row.get('intervals_ms') or []]
    if not intervals:
        failures.append('no_draw_intervals')
        return failures
    if percentile(intervals, 95) > max_p95_ms:
        failures.append('p95_interval')
    if sum(1 for v in intervals if v > long_gap_ms) / len(intervals) > criteria['max_long_gap_fraction']:
        failures.append('long_gaps')
    if max(intervals) > max_gap_ms:
        failures.append('max_gap')
    return failures


def classify_hud(result, criteria=HUD_CRITERIA, *, source='native_wkwebview'):
    """Machine-readable verdict for a native probe result.

    verified_normal_power_pass    normal power, display capable of 60 Hz, every active stage within tolerance
    observed_performance_failure  normal power and capable display, but a stage missed a criterion
    power_or_display_limited      Low Power Mode or a sub-60 Hz display; delivered cadence is reported only
    unavailable                   hardware, GUI or state could not be measured, or conditions changed
    A synthetic or headless source can validate scheduling and never yields the native pass.
    """
    conditions = result.get('conditions') or {}
    stages = {row.get('stage'): row for row in result.get('stages') or [] if row.get('valid', True)}
    invalid = [row.get('stage') for row in result.get('stages') or [] if not row.get('valid', True)]
    out = {'source': source, 'verdict': 'unavailable', 'reason': None, 'failures': {}, 'investigate': []}
    if result.get('error'):
        out['reason'] = f"measurement_error: {result['error']}"
        return out
    if source != 'native_wkwebview':
        out['reason'] = 'not_native_hardware'
        out['verdict'] = 'unavailable'
        return out
    missing = [name for name in ACTIVE_STAGES if name not in stages]
    if invalid or missing:
        out['reason'] = 'conditions_changed_during_sampling' if invalid else 'stage_windows_missing'
        out['invalid_stages'] = invalid
        out['missing_stages'] = missing
        return out
    if conditions.get('low_power_mode') is None:
        out['reason'] = 'low_power_mode_unreadable'
        return out
    if not conditions.get('display_max_hz'):
        out['reason'] = 'display_capability_unreadable'
        return out
    limited = []
    if conditions['low_power_mode']:
        limited.append('low_power_mode')
    if conditions['display_max_hz'] < criteria['min_display_hz']:
        limited.append('display_below_60hz')
    if limited:
        out['verdict'], out['reason'] = 'power_or_display_limited', '+'.join(limited)
        out['delivered_hz'] = {name: stages[name].get('callback_fps') for name in ACTIVE_STAGES}
        for name in ACTIVE_STAGES:
            row = stages[name]
            cadence = row.get('callback_fps') or 0.0
            codes = stage_failures(row, criteria, cadence=cadence) if cadence else ['no_callbacks']
            if codes:
                out['failures'][name] = codes
                out['investigate'].append(name)  # delivered opportunities were not used
        return out
    for name in ACTIVE_STAGES:
        codes = stage_failures(stages[name], criteria)
        if codes:
            out['failures'][name] = codes
    if out['failures']:
        out['verdict'], out['reason'] = 'observed_performance_failure', ','.join(sorted(out['failures']))
    else:
        out['verdict'], out['reason'] = 'verified_normal_power_pass', 'all active stages within tolerance'
    idle = stages.get('idle')
    if idle is not None:
        out['idle_cadence_ok'] = abs((idle.get('rendered_fps') or 0.0) - criteria['idle_target_fps']) <= criteria['idle_tolerance_fps']
    return out


def window_validity(samples, start_ms, end_ms):
    """Check the condition samples inside [start_ms, end_ms]; list every field that changed."""
    inside = [s for s in samples if start_ms <= s['at_ms'] <= end_ms]
    if not inside:
        return {'valid': False, 'changed': ['no_samples'], 'samples': 0}
    changed = sorted({key for key in ('low_power_mode', 'power_source', 'display_max_hz', 'display_id', 'visible', 'hidden')
                      if len({s.get(key) for s in inside}) > 1})
    return {'valid': not changed, 'changed': changed, 'samples': len(inside)}
