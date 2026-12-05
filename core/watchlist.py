"""Provenance-aware watchlists: approved local feeds that trigger bounded 256-persona briefings.

A *watch* binds one session, one exact approved local CSV/JSON file, one numeric metric, a
pack, an explicit integer seed and a rule. The daemon-owned engine polls on a bounded
scheduler tick, ingests only new eligible observations, detects rule crossings, and submits
at most a few admitted background simulations whose replay-linked results become briefings.

Contracts (documented in README "Phase 28"):

* Every accepted observation needs timezone-aware `observed_at` and `available_at`
  (`observed_at <= available_at`) and a finite numeric metric. A row is visible only when
  `available_at <= as_of` (injected UTC clock); future rows stay eligible for a later poll.
* Registration *adopts* the rows visible at approval as history: no ingestion, no rule
  evaluation, no backlog. The newest adopted row is the baseline. An empty feed's first
  eligible row becomes the baseline. Nothing is triggered by a baseline.
* Evaluation order is ascending `observed_at`; one observed instant is one observation.
  Exact duplicate rows collapse, conflicting duplicates make the poll invalid, and a row that
  becomes visible *after* a later observation was evaluated is a "late arrival": it is
  ingested as evidence but never evaluated, so issued briefings are never rewritten.
* Trigger identity is a hash of watch, rule and the observation pair, so retries, duplicate
  polls, reconnects and restarts converge on one briefing. The durable cursor advances only in
  the same transaction that records the triggers, after the graph write was confirmed.
* Incognito sessions never reach the store, a feed or the graph.
"""
import csv
from datetime import datetime, timedelta, timezone
import errno
import hashlib
import io
import json
import math
import os
from pathlib import Path
import queue
import re
import sqlite3
import stat
import threading
import time
import uuid

from core.ingestion import PROJECT_ROOT, _unique_object, canonical, timestamp
from core.swarm_packs import PACK_NAMES

WATCHLIST_PATH = PROJECT_ROOT / 'data' / 'watchlist.db'
MAX_FEED_BYTES = 1024 * 1024
MAX_ROWS = 5000                # Rows in one feed file.
MAX_NEW_PER_TICK = 256         # New observations consumed per watch per tick.
MAX_WATCHES = 16               # Across all sessions.
MAX_WATCHES_PER_SESSION = 8
MAX_OUTSTANDING = 2            # Simultaneous submitted simulations.
MAX_PENDING_TRIGGERS = 8       # Pending + submitted per watch; more crossings wait in the file.
MAX_ATTEMPTS = 3
MAX_BRIEFINGS_KEPT = 200
WINDOW_ROWS = 8                # Observations passed to the simulation brief.
MIN_INTERVAL = 5.0
DEFAULT_INTERVAL = 30.0
EVENT_BUDGET = 3400            # Bytes of an SSE snapshot; the telemetry reader allows 4096.
_METRIC = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,31}')
_RULES = ('cross_up', 'cross_down', 'delta')
HORIZON_MIN, HORIZON_MAX = 60, 30 * 86400   # seconds a crossing is forecast to persist (optional, scorable later)
PACK_WORDS = {'finance': 'finance', 'defense': 'defense', 'supply_chain': 'supply chain'}


class WatchError(ValueError):
    """A user-correctable problem with a safe, actionable message."""


class FeedError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def _us(moment):
    delta = moment.astimezone(timezone.utc) - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds


def _iso(micros):
    moment = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=micros)
    return moment.isoformat(timespec='microseconds').replace('+00:00', 'Z')


def utc_now():
    return datetime.now(timezone.utc)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def number_text(value):
    return format(value, '.12g')


def rule_text(metric, kind, value):
    if kind == 'cross_up':
        return f'{metric} rises to or above {number_text(value)}'
    if kind == 'cross_down':
        return f'{metric} falls to or below {number_text(value)}'
    return f'{metric} changes by at least {number_text(value)} between consecutive observations'


# ------------------------------------------------------------------ validation


def _finite(value, name, *, positive=False):
    if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 1e15:
        raise WatchError(f'{name} must be a finite number')
    if positive and value <= 0:
        raise WatchError(f'{name} must be positive')
    return float(value)


def validate_spec(*, path, metric, pack, seed, rule, label, approved):
    if approved is not True:
        raise WatchError('Explicit approval is required: approve the exact file and rule shown before creating a watch')
    if not isinstance(metric, str) or not _METRIC.fullmatch(metric):
        raise WatchError('metric must be a column name of letters, digits and underscores (at most 32, starting with a letter)')
    if pack not in PACK_NAMES:
        raise WatchError('pack must be one of: ' + ', '.join(PACK_NAMES))
    if type(seed) is not int or not 0 <= seed < 2**63:
        raise WatchError('seed must be an explicit integer from 0 to 2**63 - 1')
    if not isinstance(rule, dict) or set(rule) != {'kind', 'value'} or rule['kind'] not in _RULES:
        raise WatchError('rule needs a kind (cross_up, cross_down or delta) and a numeric value')
    value = _finite(rule['value'], 'rule value', positive=rule['kind'] == 'delta')
    if label is None:
        label = metric
    if (not isinstance(label, str) or not 1 <= len(label.strip()) <= 64
            or any(ord(character) < 32 or ord(character) == 127 for character in label)):
        raise WatchError('label must be 1-64 printable characters')
    return metric, pack, seed, {'kind': rule['kind'], 'value': value}, label.strip()


def validate_horizon(rule, horizon_seconds):
    """Optional forecast horizon. Only a persistence forecast ('still at or beyond the level') is scorable."""
    if horizon_seconds is None:
        return None
    if type(horizon_seconds) is not int or not HORIZON_MIN <= horizon_seconds <= HORIZON_MAX:
        raise WatchError(f'horizon_seconds must be an integer from {HORIZON_MIN} to {HORIZON_MAX}')
    if rule['kind'] not in ('cross_up', 'cross_down'):
        raise WatchError('A forecast horizon needs a cross_up or cross_down rule')
    return horizon_seconds


def forecast_for(watch, cutoff_us):
    """The target a watch's decision freezes: does the crossing still hold when observed at the horizon?"""
    horizon = watch.get('horizon_seconds')
    if not horizon:
        return None
    return {'metric': watch['metric'], 'comparison': 'at_or_above' if watch['rule_kind'] == 'cross_up' else 'at_or_below',
            'threshold': watch['rule_value'], 'evaluate_at': _iso(cutoff_us + horizon * 1_000_000),
            'window_seconds': min(3600, max(300, horizon // 4))}


def approve_path(raw):
    """The canonical path a user approves: absolute, local, a regular .csv/.json, never a symlink."""
    if (not isinstance(raw, str) or not 1 <= len(raw) <= 1024 or '\x00' in raw or '://' in raw
            or not raw.startswith('/')):
        raise WatchError('path must be an absolute path to a local .csv or .json file')
    candidate = Path(raw)
    if candidate.suffix.lower() not in ('.csv', '.json'):
        raise WatchError('Only .csv and .json feeds are supported')
    try:
        if candidate.is_symlink():
            raise WatchError('The approved path must not be a symbolic link')
        info = os.lstat(candidate)
    except OSError:
        raise WatchError('The feed file does not exist or cannot be read') from None
    if not stat.S_ISREG(info.st_mode):
        raise WatchError('The approved path must be a regular file')
    return str(Path(os.path.realpath(candidate.parent)) / candidate.name)


# ------------------------------------------------------------------ feed reading


class Observation:
    __slots__ = ('observed_us', 'available_us', 'value')

    def __init__(self, observed_us, available_us, value):
        self.observed_us, self.available_us, self.value = observed_us, available_us, value


def read_feed_bytes(canonical_path):
    """Read exactly the approved regular file; never follow a redirect, never block."""
    path = Path(canonical_path)
    try:
        if Path(os.path.realpath(path.parent)) != path.parent:
            raise FeedError('feed_redirected', 'The feed directory no longer resolves to the approved location')
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FeedError:
        raise
    except OSError as error:
        if error.errno == errno.ELOOP:  # The final component became a symbolic link.
            raise FeedError('feed_redirected', 'The approved feed is now a symbolic link and was not read') from None
        raise FeedError('feed_unavailable', 'The feed file cannot be read right now') from None
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise FeedError('feed_redirected', 'The approved feed is no longer a regular file')
        if info.st_size > MAX_FEED_BYTES:
            raise FeedError('feed_invalid', 'The feed exceeds the 1 MiB limit')
        chunks, size = [], 0
        while size <= MAX_FEED_BYTES:
            chunk = os.read(descriptor, min(65536, MAX_FEED_BYTES + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
    except OSError:
        raise FeedError('feed_unavailable', 'The feed file cannot be read right now') from None
    finally:
        os.close(descriptor)
    content = b''.join(chunks)
    if len(content) > MAX_FEED_BYTES:
        raise FeedError('feed_invalid', 'The feed exceeds the 1 MiB limit')
    return content


def _number(value, row):
    if isinstance(value, bool):
        raise FeedError('feed_invalid', f'Row {row}: the metric must be a number')
    if isinstance(value, str):
        text = value.strip()
        if not text or len(text) > 40:
            raise FeedError('feed_invalid', f'Row {row}: the metric value is missing or invalid')
        try:
            value = float(text)
        except ValueError:
            raise FeedError('feed_invalid', f'Row {row}: the metric must be a number') from None
    if type(value) not in (int, float):
        raise FeedError('feed_invalid', f'Row {row}: the metric must be a number')
    try:
        finite = math.isfinite(value) and abs(value) <= 1e15
    except OverflowError:
        finite = False
    if not finite:
        raise FeedError('feed_invalid', f'Row {row}: the metric must be a finite number')
    return float(value)


def _stamp(value, name, row):
    if not isinstance(value, str) or not value.strip():
        raise FeedError('feed_invalid', f'Row {row}: {name} is required')
    try:
        return timestamp(value.strip())[1]
    except (ValueError, OverflowError):
        raise FeedError('feed_invalid', f'Row {row}: {name} must be ISO-8601 with an explicit timezone') from None


def parse_feed(content, suffix, metric):
    """Validate every row; one bad row rejects the whole poll so nothing is skipped silently."""
    try:
        text = content.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise FeedError('feed_invalid', 'The feed must be UTF-8 text') from None
    rows = []
    if suffix == '.json':
        try:
            data = json.loads(text, object_pairs_hook=_unique_object)
        except (ValueError, RecursionError):
            raise FeedError('feed_incomplete', 'The JSON feed is not complete or valid yet') from None
        if isinstance(data, dict):
            data = data.get('records')
        if not isinstance(data, list):
            raise FeedError('feed_invalid', 'The JSON feed must be an array of objects (or {"records": [...]})')
        if len(data) > MAX_ROWS:
            raise FeedError('feed_invalid', f'The feed exceeds {MAX_ROWS} rows')
        for index, item in enumerate(data, start=1):
            if not isinstance(item, dict):
                raise FeedError('feed_invalid', f'Row {index}: expected an object')
            rows.append((index, item.get('observed_at'), item.get('available_at'), item.get(metric, None)))
    else:
        if text and not text.endswith('\n'):
            raise FeedError('feed_incomplete', 'The CSV feed ends mid-row; waiting for the writer to finish')
        reader = csv.DictReader(io.StringIO(text), strict=True)
        names = reader.fieldnames or []
        if len(set(names)) != len(names) or not {'observed_at', 'available_at', metric} <= set(names):
            raise FeedError('feed_invalid', f'CSV needs unique columns observed_at, available_at and {metric}')
        try:
            for index, row in enumerate(reader, start=1):
                if index > MAX_ROWS:
                    raise FeedError('feed_invalid', f'The feed exceeds {MAX_ROWS} rows')
                if None in row or any(value is None for value in row.values()):
                    raise FeedError('feed_invalid', f'Row {index}: wrong number of fields')
                rows.append((index, row['observed_at'], row['available_at'], row[metric]))
        except csv.Error:
            raise FeedError('feed_invalid', 'The CSV feed is malformed') from None
    seen = {}
    for index, observed, available, value in rows:
        observed_us = _stamp(observed, 'observed_at', index)
        available_us = _stamp(available, 'available_at', index)
        if observed_us > available_us:
            raise FeedError('feed_invalid', f'Row {index}: observed_at must not be later than available_at')
        value = _number(value, index)
        known = seen.get(observed_us)
        if known is not None:
            if (known.available_us, known.value) != (available_us, value):
                raise FeedError('feed_invalid', f'Row {index}: conflicting duplicate observation for {_iso(observed_us)}')
            continue
        seen[observed_us] = Observation(observed_us, available_us, value)
    return sorted(seen.values(), key=lambda item: item.observed_us)


# ------------------------------------------------------------------ durable store


SCHEMA = '''
CREATE TABLE IF NOT EXISTS watches (
    watch_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, label TEXT NOT NULL, path TEXT NOT NULL,
    metric TEXT NOT NULL, pack TEXT NOT NULL, seed INTEGER NOT NULL, rule_kind TEXT NOT NULL,
    rule_value REAL NOT NULL, state TEXT NOT NULL, created_us INTEGER NOT NULL,
    high_water_us INTEGER, last_value REAL, status TEXT NOT NULL DEFAULT 'ok', status_detail TEXT NOT NULL DEFAULT '',
    last_poll_us INTEGER, feed_sha256 TEXT NOT NULL DEFAULT '', late_count INTEGER NOT NULL DEFAULT 0,
    conflict_count INTEGER NOT NULL DEFAULT 0, horizon_seconds INTEGER);
CREATE INDEX IF NOT EXISTS watches_session ON watches(session_id);
CREATE TABLE IF NOT EXISTS observations (
    watch_id TEXT NOT NULL, observed_us INTEGER NOT NULL, available_us INTEGER NOT NULL, value REAL NOT NULL,
    kind TEXT NOT NULL, PRIMARY KEY (watch_id, observed_us));
CREATE TABLE IF NOT EXISTS triggers (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, trigger_id TEXT UNIQUE NOT NULL, watch_id TEXT NOT NULL,
    session_id TEXT NOT NULL, state TEXT NOT NULL, prev_observed_us INTEGER NOT NULL, prev_available_us INTEGER NOT NULL,
    prev_value REAL NOT NULL, cur_observed_us INTEGER NOT NULL, cur_available_us INTEGER NOT NULL, cur_value REAL NOT NULL,
    feed_sha256 TEXT NOT NULL, window TEXT NOT NULL, job_id TEXT, briefing TEXT, attempts INTEGER NOT NULL DEFAULT 0,
    created_us INTEGER NOT NULL, detail TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS triggers_watch ON triggers(watch_id, state);
'''


class WatchStore:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.connection = sqlite3.connect(str(path), timeout=5, check_same_thread=False, isolation_level=None)
        self.connection.row_factory = sqlite3.Row
        try:
            self.connection.executescript('PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;' + SCHEMA)
            if 'horizon_seconds' not in {row[1] for row in self.connection.execute('PRAGMA table_info(watches)')}:
                self.connection.execute('ALTER TABLE watches ADD COLUMN horizon_seconds INTEGER')   # pre-Phase-29 store
        except BaseException:
            self.connection.close()
            raise

    def close(self):
        with self.lock:
            self.connection.close()

    def execute(self, sql, args=()):
        with self.lock:
            return self.connection.execute(sql, args)

    def rows(self, sql, args=()):
        with self.lock:
            return [dict(row) for row in self.connection.execute(sql, args)]

    def row(self, sql, args=()):
        found = self.rows(sql, args)
        return found[0] if found else None

    def transaction(self):
        return _Transaction(self)


class _Transaction:
    def __init__(self, store):
        self.store = store

    def __enter__(self):
        self.store.lock.acquire()
        try:
            self.store.connection.execute('BEGIN IMMEDIATE')
        except BaseException:
            self.store.lock.release()
            raise
        return self.store

    def __exit__(self, kind, value, trace):
        try:
            self.store.connection.execute('ROLLBACK' if kind else 'COMMIT')
        finally:
            self.store.lock.release()
        return False


# ------------------------------------------------------------------ engine


def _clip(text, limit):
    return str(text)[:limit]


class WatchlistEngine:
    """Deterministic single-tick watch evaluation with injected clock, storage and admission."""

    def __init__(self, store_path=WATCHLIST_PATH, *, clock=utc_now, writer_provider=None, jobs=None,
                 foreground_busy=None, resources_ok=None, session_exists=None, flush_timeout=2.0):
        self.store_path = store_path
        self.clock = clock
        self.writer_provider = writer_provider or _default_writer
        self._jobs = jobs
        self.foreground_busy = foreground_busy or _foreground_busy
        self.resources_ok = resources_ok or _resources_ok
        self.session_exists = session_exists or _session_exists
        self.flush_timeout = flush_timeout
        self._store = None
        self._guard = threading.RLock()
        self.closed = False
        self.deferred = ''
        self.last_tick = {}

    # -- storage lifecycle (a fresh installation creates no database until the first watch)
    def store(self, create=False):
        with self._guard:
            if self._store is None:
                if str(self.store_path) != ':memory:' and not create and not Path(self.store_path).exists():
                    return None
                if str(self.store_path) != ':memory:':
                    Path(self.store_path).parent.mkdir(parents=True, exist_ok=True)
                self._store = WatchStore(self.store_path)
                self._store.execute("UPDATE triggers SET state='pending', job_id=NULL WHERE state='submitted'")
            return self._store

    @property
    def jobs(self):
        if self._jobs is None:
            from core.swarm_jobs import JOBS
            self._jobs = JOBS
        return self._jobs

    def close(self):
        with self._guard:
            self.closed = True
            store, self._store = self._store, None
        if store is not None:
            store.close()

    def now_us(self):
        return _us(self.clock())

    # -- public interface
    def create(self, session_id, *, path, metric, pack, seed, rule, label=None, approved=False, horizon_seconds=None):
        self._owner(session_id)
        if not self.session_exists(session_id):
            raise LookupError('Chat session does not exist')
        metric, pack, seed, rule, label = validate_spec(
            path=path, metric=metric, pack=pack, seed=seed, rule=rule, label=label, approved=approved)
        horizon_seconds = validate_horizon(rule, horizon_seconds)
        canonical_path = approve_path(path)
        content = read_feed_bytes_for_approval(canonical_path)
        observations = parse_feed(content, Path(canonical_path).suffix.lower(), metric)
        as_of = self.now_us()
        store = self.store(create=True)
        with store.transaction():
            counts = store.row('SELECT COUNT(*) AS n, SUM(session_id=?) AS mine FROM watches', (session_id,))
            if counts['n'] >= MAX_WATCHES or (counts['mine'] or 0) >= MAX_WATCHES_PER_SESSION:
                raise WatchError('The watch limit is reached; remove a watch first')
            watch_id = uuid.uuid4().hex[:16]
            visible = [item for item in observations if item.available_us <= as_of]
            baseline = visible[-1] if visible else None
            store.execute('INSERT INTO watches(watch_id,session_id,label,path,metric,pack,seed,rule_kind,rule_value,state,'
                          'created_us,high_water_us,last_value,last_poll_us,feed_sha256,horizon_seconds) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                          (watch_id, session_id, label, canonical_path, metric, pack, seed, rule['kind'], rule['value'],
                           'active', as_of, baseline.observed_us if baseline else None,
                           baseline.value if baseline else None, as_of, hashlib.sha256(content).hexdigest(), horizon_seconds))
            store.connection.executemany(
                'INSERT INTO observations VALUES(?,?,?,?,?)',
                [(watch_id, item.observed_us, item.available_us, item.value, 'history') for item in visible])
        result = self._public(store.row('SELECT * FROM watches WHERE watch_id=?', (watch_id,)))
        result['approval'] = {'path': canonical_path, 'rule': rule_text(metric, rule['kind'], rule['value']),
                              'pack': pack, 'seed': seed, 'session_id': session_id,
                              'adopted_history_rows': len(visible)}
        if horizon_seconds:
            result['approval']['horizon_seconds'] = horizon_seconds
        return result

    def list(self, session_id):
        self._owner(session_id)
        store = self.store()
        if store is None:
            return []
        return [self._public(row) for row in store.rows(
            'SELECT * FROM watches WHERE session_id=? ORDER BY created_us, watch_id', (session_id,))]

    def set_state(self, session_id, watch_id, state):
        self._owner(session_id)
        if state not in ('active', 'disabled'):
            raise WatchError('state must be active or disabled')
        store = self._require_store()
        self._mine(store, session_id, watch_id)
        store.execute('UPDATE watches SET state=?, status=CASE WHEN ?=\'disabled\' THEN \'disabled\' ELSE \'ok\' END, '
                      'status_detail=\'\' WHERE watch_id=?', (state, state, watch_id))
        return self._public(store.row('SELECT * FROM watches WHERE watch_id=?', (watch_id,)))

    def remove(self, session_id, watch_id):
        self._owner(session_id)
        store = self._require_store()
        self._mine(store, session_id, watch_id)
        with store.transaction():
            for table in ('triggers', 'observations', 'watches'):
                store.execute(f'DELETE FROM {table} WHERE watch_id=?', (watch_id,))
        return {'removed': watch_id}

    def snapshot(self, session_id, after=0):
        """Compact status plus briefings after a durable cursor, within one SSE read budget."""
        self._owner(session_id)
        store = self.store()
        if store is None:
            return {'state': 'ok', 'watches': [], 'events': [], 'cursor': after}
        if type(after) is not int or after < 0:
            raise WatchError('Invalid event cursor')
        watches = [{'id': row['watch_id'], 'state': row['state'], 'status': row['status'],
                    'pending': row['pending']} for row in store.rows(
            'SELECT w.watch_id, w.state, w.status, (SELECT COUNT(*) FROM triggers t WHERE t.watch_id=w.watch_id '
            "AND t.state IN ('pending','submitted')) AS pending FROM watches w WHERE w.session_id=? "
            'ORDER BY w.created_us, w.watch_id LIMIT ?', (session_id, MAX_WATCHES_PER_SESSION))]
        payload = {'state': 'ok', 'watches': watches, 'events': [], 'cursor': after,
                   'deferred': self.deferred if any(item['pending'] for item in watches) else ''}
        for row in store.rows("SELECT seq, briefing FROM triggers WHERE session_id=? AND seq>? AND state IN "
                              "('complete','failed') AND briefing IS NOT NULL ORDER BY seq LIMIT 16", (session_id, after)):
            event = dict(json.loads(row['briefing']), id=row['seq'])
            candidate = dict(payload, events=payload['events'] + [event], cursor=row['seq'])
            if len(json.dumps(candidate, allow_nan=False).encode()) > EVENT_BUDGET:
                break
            payload = candidate
        return payload

    # -- ownership
    def _owner(self, session_id):
        if not isinstance(session_id, str) or not 1 <= len(session_id) <= 128:
            raise WatchError('Invalid session')
        if _is_private(session_id):
            raise PermissionError('Watches are unavailable in Incognito Mode')

    def _require_store(self):
        store = self.store()
        if store is None:
            raise LookupError('Unknown watch for this session')
        return store

    @staticmethod
    def _mine(store, session_id, watch_id):
        if not isinstance(watch_id, str) or not re.fullmatch(r'[0-9a-f]{16}', watch_id):
            raise LookupError('Unknown watch for this session')
        row = store.row('SELECT session_id FROM watches WHERE watch_id=?', (watch_id,))
        if row is None or row['session_id'] != session_id:
            raise LookupError('Unknown watch for this session')

    def _public(self, row):
        pending = self.store().row("SELECT COUNT(*) AS n FROM triggers WHERE watch_id=? AND state IN ('pending','submitted')",
                                   (row['watch_id'],))['n']
        briefings = self.store().row("SELECT COUNT(*) AS n FROM triggers WHERE watch_id=? AND state='complete'",
                                     (row['watch_id'],))['n']
        seen = self.store().row('SELECT COUNT(*) AS n FROM observations WHERE watch_id=?', (row['watch_id'],))['n']
        return {'id': row['watch_id'], 'label': row['label'], 'state': row['state'], 'status': row['status'],
                'status_detail': row['status_detail'], 'path': row['path'], 'metric': row['metric'],
                'pack': row['pack'], 'seed': row['seed'],
                'rule': {'kind': row['rule_kind'], 'value': row['rule_value'],
                         'text': rule_text(row['metric'], row['rule_kind'], row['rule_value'])},
                'pending': pending, 'briefings': briefings, 'observations': seen,
                'baseline': None if row['high_water_us'] is None else
                {'observed_at': _iso(row['high_water_us']), 'value': row['last_value']},
                'late_arrivals': row['late_count'], 'conflicts': row['conflict_count'],
                'horizon_seconds': row['horizon_seconds'], 'created_at': _iso(row['created_us']),
                'last_poll_at': None if row['last_poll_us'] is None else _iso(row['last_poll_us'])}

    # -- the tick
    def tick(self):
        """Poll every active watch once, then dispatch pending triggers. Never blocks on a job."""
        summary = {'polled': 0, 'ingested': 0, 'triggers': 0, 'submitted': 0, 'deferred': ''}
        store = self.store()
        if store is None or self.closed:
            self.deferred = ''
            return summary
        as_of = self.now_us()
        for watch in store.rows("SELECT * FROM watches WHERE state='active' ORDER BY created_us, watch_id LIMIT ?",
                                (MAX_WATCHES,)):
            if self.closed:
                break
            if _is_private(watch['session_id']) or not self.session_exists(watch['session_id']):
                store.execute("UPDATE watches SET state='disabled', status='owner_missing', "
                              "status_detail='The owning chat session no longer exists' WHERE watch_id=?", (watch['watch_id'],))
                continue
            summary['polled'] += 1
            try:
                added, created = self._poll(store, watch, as_of)
            except (sqlite3.Error, OSError, ValueError, KeyError, TypeError, OverflowError) as error:
                self._status(store, watch, 'error', 'Unexpected ' + type(error).__name__ + '; will retry', poll_us=as_of)
                continue
            summary['ingested'] += added
            summary['triggers'] += created
        summary['submitted'], summary['deferred'] = self._dispatch(store)
        self.deferred = summary['deferred']
        self.last_tick = summary
        return summary

    def _status(self, store, watch, status, detail='', *, poll_us=None):
        store.execute('UPDATE watches SET status=?, status_detail=?, last_poll_us=COALESCE(?, last_poll_us) WHERE watch_id=?',
                      (status, _clip(detail, 160), poll_us, watch['watch_id']))

    def _poll(self, store, watch, as_of):
        try:
            content = read_feed_bytes(watch['path'])
            observations = parse_feed(content, Path(watch['path']).suffix.lower(), watch['metric'])
        except FeedError as error:
            self._status(store, watch, error.status, error.message, poll_us=as_of)
            return 0, 0
        known = {row['observed_us']: row for row in store.rows(
            'SELECT observed_us, available_us, value FROM observations WHERE watch_id=?', (watch['watch_id'],))}
        eligible = [item for item in observations if item.available_us <= as_of]
        conflicts = sum(1 for item in eligible if item.observed_us in known and
                        (known[item.observed_us]['available_us'], known[item.observed_us]['value']) != (item.available_us, item.value))
        fresh = [item for item in eligible if item.observed_us not in known]
        batch = fresh[:MAX_NEW_PER_TICK]
        if not batch:
            store.execute('UPDATE watches SET status=?, status_detail=?, last_poll_us=?, feed_sha256=?, '
                          'conflict_count=conflict_count+? WHERE watch_id=?',
                          ('ok', '', as_of, hashlib.sha256(content).hexdigest(), conflicts, watch['watch_id']))
            return 0, 0
        high_water, previous = watch['high_water_us'], (None if watch['high_water_us'] is None else watch['last_value'])
        plan, triggers, late = [], [], 0
        chain_key, chain_value = high_water, previous
        anchor = None if high_water is None else store.row(
            'SELECT available_us FROM observations WHERE watch_id=? AND observed_us=?', (watch['watch_id'], high_water))
        chain_available = anchor['available_us'] if anchor else high_water
        capacity = MAX_PENDING_TRIGGERS - store.row(
            "SELECT COUNT(*) AS n FROM triggers WHERE watch_id=? AND state IN ('pending','submitted')", (watch['watch_id'],))['n']
        deferred_rows = False
        window = self._window(store, watch)
        for item in batch:
            if chain_key is not None and item.observed_us < chain_key:
                plan.append((item, 'late'))
                late += 1
                continue
            crossing = chain_value is not None and self._crosses(watch, chain_value, item.value)
            if crossing and len(triggers) >= capacity:
                deferred_rows = True  # Leave this and later rows for a tick with trigger capacity.
                break
            if crossing:
                trigger_window = (window + [item])[-WINDOW_ROWS:]
                triggers.append(self._trigger(watch, (chain_key, chain_available, chain_value), item, trigger_window,
                                              as_of, hashlib.sha256(content).hexdigest()))
            plan.append((item, 'evaluated'))
            window.append(item)
            chain_key, chain_value, chain_available = item.observed_us, item.value, item.available_us
        if not plan:
            self._status(store, watch, 'catching_up', 'Waiting for trigger capacity (pending briefings)', poll_us=as_of)
            return 0, 0
        try:
            self._ingest(watch, [item for item, _ in plan])
        except (RuntimeError, TimeoutError, OSError, ValueError, queue.Full) as error:
            self._status(store, watch, 'ingest_deferred',
                         'Graph write not confirmed (' + type(error).__name__ + '); will retry', poll_us=as_of)
            return 0, 0
        with store.transaction():
            store.connection.executemany(
                'INSERT OR IGNORE INTO observations VALUES(?,?,?,?,?)',
                [(watch['watch_id'], item.observed_us, item.available_us, item.value, kind) for item, kind in plan])
            created = 0
            for trigger in triggers:
                before = store.connection.total_changes
                store.connection.execute(
                    'INSERT OR IGNORE INTO triggers(trigger_id,watch_id,session_id,state,prev_observed_us,prev_available_us,'
                    'prev_value,cur_observed_us,cur_available_us,cur_value,feed_sha256,window,created_us) '
                    "VALUES(?,?,?,'pending',?,?,?,?,?,?,?,?,?)", trigger)
                created += store.connection.total_changes - before
            store.execute('UPDATE watches SET high_water_us=?, last_value=?, status=?, status_detail=?, last_poll_us=?, '
                          'feed_sha256=?, late_count=late_count+?, conflict_count=conflict_count+? WHERE watch_id=?',
                          (chain_key, chain_value, 'catching_up' if (len(fresh) > len(batch) or deferred_rows) else 'ok',
                           'More observations are waiting' if (len(fresh) > len(batch) or deferred_rows) else '', as_of,
                           hashlib.sha256(content).hexdigest(), late, conflicts, watch['watch_id']))
        return len(plan), created

    @staticmethod
    def _crosses(watch, previous, current):
        kind, value = watch['rule_kind'], watch['rule_value']
        if kind == 'cross_up':
            return previous < value <= current
        if kind == 'cross_down':
            return previous > value >= current
        return abs(current - previous) >= value

    def _window(self, store, watch):
        rows = store.rows("SELECT observed_us, available_us, value FROM observations WHERE watch_id=? AND kind!='late' "
                          'ORDER BY observed_us DESC LIMIT ?', (watch['watch_id'], WINDOW_ROWS))
        return [Observation(row['observed_us'], row['available_us'], row['value']) for row in reversed(rows)]

    def _trigger(self, watch, previous, item, window, as_of, sha):
        previous_key, previous_available, previous_value = previous
        identity = digest([watch['watch_id'], watch['rule_kind'], watch['rule_value'], previous_key, item.observed_us])
        rows = [{'observed_at': _iso(row.observed_us), 'available_at': _iso(row.available_us), 'value': row.value}
                for row in window]
        return (identity, watch['watch_id'], watch['session_id'], previous_key, previous_available, previous_value,
                item.observed_us, item.available_us, item.value, sha, canonical(rows), as_of)

    def _ingest(self, watch, items):
        """Confirmed, idempotent graph writes; the caller keeps the cursor back if this raises."""
        if not items:
            return
        writer = self.writer_provider()
        for item in items:
            writer.upsert_node(f"watch:{watch['watch_id']}:{item.observed_us}",
                               {'scope': 'watchlist', 'watch': watch['watch_id'], 'metric': watch['metric'],
                                'value': item.value}, observed_at=_iso(item.observed_us),
                               available_at=_iso(item.available_us))
        writer.flush(self.flush_timeout)

    # -- dispatch and completion
    def _dispatch(self, store):
        outstanding = store.row("SELECT COUNT(*) AS n FROM triggers WHERE state='submitted'")['n']
        pending = store.rows("SELECT * FROM triggers WHERE state='pending' ORDER BY seq LIMIT ?", (MAX_OUTSTANDING * 2,))
        if not pending:
            return 0, ''
        if self.foreground_busy():
            return 0, 'foreground_active'
        if not self.resources_ok():
            return 0, 'memory_pressure'
        submitted = 0
        for trigger in pending:
            if outstanding + submitted >= MAX_OUTSTANDING:
                return submitted, 'outstanding_limit'
            watch = store.row('SELECT * FROM watches WHERE watch_id=?', (trigger['watch_id'],))
            if watch is None or watch['state'] != 'active':
                continue
            key = trigger['trigger_id']
            # Mark it submitted before the job exists so a fast completion callback can never be overwritten.
            store.execute("UPDATE triggers SET state='submitted', attempts=attempts+1 WHERE trigger_id=? AND state='pending'", (key,))
            try:
                envelope = self._envelope(watch, trigger)
                job = self.jobs.submit(envelope, persist=False,
                                       on_done=lambda state, report, key=key: self._finish(key, state, report))
            except ValueError as error:
                store.execute("UPDATE triggers SET state='pending', attempts=MAX(attempts-1, 0) WHERE trigger_id=? AND state='submitted'", (key,))
                return submitted, 'queue_busy' if 'queue' in str(error).lower() else 'job_rejected'
            store.execute("UPDATE triggers SET job_id=? WHERE trigger_id=? AND state='submitted'", (job['id'], key))
            submitted += 1
        return submitted, ''

    def _envelope(self, watch, trigger):
        from core.data_envelope import MaximusDataEnvelope
        from core.ingestion import normalize_observations
        window = json.loads(trigger['window'])
        metric = watch['metric']
        rows = [{metric: row['value'], 'timestamp': row['observed_at'], 'available_at': row['available_at']} for row in window]
        cutoff = _iso(trigger['cur_available_us'])
        question = (f"Forecast {metric} using the {PACK_WORDS[watch['pack']]} pack after the watch rule fired. "
                    f"Seed {watch['seed']}.")
        clean, provenance = normalize_observations(rows, as_of=cutoff, received_at=cutoff)
        provenance = dict(provenance, source='watchlist feed ' + _clip(Path(watch['path']).name, 64),
                          feed_sha256=trigger['feed_sha256'], metric=metric,
                          observed_at=_iso(trigger['cur_observed_us']), available_at=cutoff)
        # No random watch/trigger identifiers enter the simulation input, so the replay identity depends only on
        # the evidence window, feed digest, pack, seed and cutoff: independent installs reproduce it exactly.
        envelope = MaximusDataEnvelope(
            session_id=watch['session_id'], incognito=False, modality='text', raw_input=question, structured_data=clean,
            graph_context='', intent_mode='hybrid', pack=watch['pack'], execution_mode='background', as_of=cutoff,
            received_at=cutoff, provenance=provenance, question=question,
            forecast=forecast_for(watch, trigger['cur_available_us']))
        return envelope

    def _finish(self, trigger_id, state, report):
        """Job callback: store exactly one briefing, or return the trigger for a bounded retry."""
        store = self.store()
        if store is None:
            return
        trigger = store.row('SELECT * FROM triggers WHERE trigger_id=?', (trigger_id,))
        if trigger is None or trigger['state'] in ('complete', 'failed'):
            return
        if state == 'complete' and report:
            watch = store.row('SELECT * FROM watches WHERE watch_id=?', (trigger['watch_id'],))
            briefing = build_briefing(watch, trigger, report)
            with store.transaction():
                store.execute("UPDATE triggers SET state='complete', briefing=?, detail='' WHERE trigger_id=? AND state!='complete'",
                              (canonical(briefing), trigger_id))
                self._trim(store, trigger['session_id'])
            return
        if self.closed or state == 'cancelled':
            store.execute("UPDATE triggers SET state='pending', job_id=NULL WHERE trigger_id=?", (trigger_id,))
            return
        if trigger['attempts'] >= MAX_ATTEMPTS:
            watch = store.row('SELECT * FROM watches WHERE watch_id=?', (trigger['watch_id'],))
            briefing = build_briefing(watch, trigger, None, failed=True)
            store.execute("UPDATE triggers SET state='failed', briefing=?, detail='The simulation could not be verified' "
                          'WHERE trigger_id=?', (canonical(briefing), trigger_id))
        else:
            store.execute("UPDATE triggers SET state='pending', job_id=NULL WHERE trigger_id=?", (trigger_id,))

    @staticmethod
    def _trim(store, session_id):
        store.execute("DELETE FROM triggers WHERE session_id=? AND state IN ('complete','failed') AND seq NOT IN "
                      "(SELECT seq FROM triggers WHERE session_id=? AND state IN ('complete','failed') "
                      'ORDER BY seq DESC LIMIT ?)', (session_id, session_id, MAX_BRIEFINGS_KEPT))


def read_feed_bytes_for_approval(canonical_path):
    try:
        return read_feed_bytes(canonical_path)
    except FeedError as error:
        raise WatchError(error.message) from None


def build_briefing(watch, trigger, report, *, failed=False):
    """A compact, replay-linked briefing; `report` is the verified simulation trace."""
    metric = watch['metric']
    briefing = {
        'event': 'watch_briefing', 'trigger_id': trigger['trigger_id'], 'watch_id': watch['watch_id'],
        'label': _clip(watch['label'], 48), 'metric': metric,
        'rule': {'kind': watch['rule_kind'], 'value': watch['rule_value'],
                 'text': _clip(rule_text(metric, watch['rule_kind'], watch['rule_value']), 120)},
        'previous': {'observed_at': _iso(trigger['prev_observed_us']), 'available_at': _iso(trigger['prev_available_us']),
                     'value': trigger['prev_value']},
        'current': {'observed_at': _iso(trigger['cur_observed_us']), 'available_at': _iso(trigger['cur_available_us']),
                    'value': trigger['cur_value']},
        'feed': {'name': _clip(Path(watch['path']).name, 48), 'sha256': trigger['feed_sha256'][:16]},
        'pack': watch['pack'], 'seed': watch['seed'], 'state': 'failed' if failed else 'complete'}
    if failed or not report:
        briefing.update(replay_id=None, consensus=None, dissent=None, weights=None, reliability=None, forecast=None)
        return briefing
    consensus = report['consensus']
    results = report.get('results', [])
    position = consensus.get('position')
    dissent = [row for row in results if row.get('assessment') and row['assessment']['position'] != position
               and row['vote_weight'] > 0]
    dissent.sort(key=lambda row: (-row['vote_weight'], row['id']))
    weights = [row['credibility_weight'] for row in results if 'credibility_weight' in row]
    basis = 'prior' if not weights or all(weight == .5 for weight in weights) else 'history'
    top = dissent[0] if dissent else None
    briefing.update(
        replay_id=report.get('replay_id'),
        source=report.get('replay_source', 'live_seeded'),
        consensus={'position': position, 'share': consensus.get('winning_share'),
                   'weighted_votes': {key: round(value, 6) for key, value in consensus.get('weighted_votes', {}).items()},
                   'participation': consensus.get('participation')},
        dissent=None if top is None else {'persona': _clip(top['id'], 64), 'position': top['assessment']['position'],
                                          'weight': round(top['vote_weight'], 6),
                                          'rationale': _clip(top['assessment']['summary'], 160)},
        dissent_state='present' if top else 'none',
        weights={'basis': basis, 'min': min(weights) if weights else None, 'max': max(weights) if weights else None,
                 'cutoff': _iso(trigger['cur_available_us'])})
    # The legacy 0.5-scale score above and the live 1.0-neutral multiplier below are different things; both are shown.
    multipliers = [row['reliability_multiplier'] for row in results if 'reliability_multiplier' in row]
    provenance = report.get('provenance') or {}
    frozen = provenance.get('forecast') or {}
    briefing['reliability'] = {'basis': 'live_resolved' if multipliers else 'neutral',
                               'min': min(multipliers) if multipliers else 1.0, 'max': max(multipliers) if multipliers else 1.0,
                               'regime': frozen.get('regime')}
    briefing['forecast'] = ({'state': 'scorable', 'evaluate_at': frozen['target']['evaluate_at']}
                            if frozen.get('target') else {'state': 'unscorable'})
    return briefing


# ------------------------------------------------------------------ default dependencies


def _is_private(session_id):
    from utils.memory import is_incognito_session
    return is_incognito_session(session_id)


def _session_exists(session_id):
    from utils.memory import get_session
    return get_session(session_id) is not None


def _default_writer():
    from memory.graph_context import context_manager
    return context_manager().live_writer()


def _foreground_busy():
    from core.hardware import MEMORY_BUDGET
    from core import pipeline
    from models import llm
    return MEMORY_BUDGET.foreground_busy() or pipeline.foreground_busy() or llm.is_generating()


def _resources_ok():
    from core.hardware import MEMORY_BUDGET
    MEMORY_BUDGET.refresh()
    return not MEMORY_BUDGET.critical and MEMORY_BUDGET.slots > 0


# ------------------------------------------------------------------ scheduler


class WatchlistScheduler:
    """One bounded daemon thread. Idle ticks cost one cheap query; stop() is prompt and final."""

    def __init__(self, engine, interval=DEFAULT_INTERVAL, *, first_delay=5.0):
        if not isinstance(interval, (int, float)) or not MIN_INTERVAL <= interval <= 3600:
            raise ValueError('Poll interval must be 5-3600 seconds')
        self.engine, self.interval, self.first_delay = engine, float(interval), float(first_delay)
        self._stop = threading.Event()
        self._thread = None
        self.ticks = 0

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name='maximus-watchlist', daemon=True)
        self._thread.start()
        return self

    def _run(self):
        delay = self.first_delay
        while not self._stop.wait(delay):
            delay = self.interval
            try:
                self.engine.tick()
            except Exception:  # A bad feed or transient failure must never kill the scheduler.
                pass
            self.ticks += 1

    def stop(self, timeout=3.0):
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
        return thread is None or not thread.is_alive()


_engine = None
_scheduler = None
_engine_lock = threading.Lock()


def get_engine():
    global _engine
    with _engine_lock:
        if _engine is None:
            _engine = WatchlistEngine()
        return _engine


def start_scheduler(interval=DEFAULT_INTERVAL):
    global _scheduler
    engine = get_engine()
    with _engine_lock:
        if _scheduler is None:
            _scheduler = WatchlistScheduler(engine, interval).start()
        return _scheduler


def stop_scheduler(timeout=3.0):
    global _scheduler, _engine
    with _engine_lock:
        scheduler, _scheduler = _scheduler, None
        engine = _engine
    stopped = scheduler.stop(timeout) if scheduler else True
    if engine is not None:
        engine.close()
        with _engine_lock:
            _engine = None
    return stopped


OPERATIONS = ('watch_create', 'watch_list', 'watch_update', 'watch_remove', 'watch_events')


def handle_watch(payload, engine=None):
    """Daemon boundary for IPC. Incognito is answered before the store or any feed is touched."""
    operation, session_id = payload.get('operation'), payload.get('session_id')
    if operation not in OPERATIONS:
        raise ValueError('Unknown watch operation')
    if not isinstance(session_id, str) or not 1 <= len(session_id) <= 128:
        raise WatchError('Invalid session')
    private = payload.get('incognito') is True or _is_private(session_id)
    if private:
        if operation in ('watch_list', 'watch_events'):
            return {'private': True, 'watches': [], 'events': []}
        raise PermissionError('Watches are unavailable in Incognito Mode')
    if payload.get('incognito') not in (None, False):
        raise WatchError('Invalid privacy flag')
    if not _session_exists(session_id):
        raise LookupError('Chat session does not exist')
    engine = engine or get_engine()
    if operation == 'watch_create':
        spec = payload.get('watch')
        required = {'path', 'metric', 'pack', 'seed', 'rule'}
        if (not isinstance(spec, dict) or set(spec) - (required | {'label', 'approved', 'horizon_seconds'}) or not required <= set(spec)):
            raise WatchError('Invalid watch request')
        return engine.create(session_id, **spec)
    if operation == 'watch_list':
        return {'watches': engine.list(session_id)}
    if operation == 'watch_events':
        return engine.snapshot(session_id, payload.get('after', 0))
    if operation == 'watch_update':
        return engine.set_state(session_id, payload.get('watch_id'), payload.get('state'))
    return engine.remove(session_id, payload.get('watch_id'))
