"""Immutable, local traces of the exact ballots used in a live pack consensus."""
import hashlib
import json
import sqlite3
import threading

from core.ingestion import canonical, project_path


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def persona_seed(run_seed, branch_id, step_index, persona_id):
    return int(digest([run_seed, branch_id, step_index, persona_id])[:8], 16) & 0x7fffffff


class LiveReplayLedger:
    def __init__(self, path=':memory:', *, timeout=5):
        self.private = str(path) == ':memory:'
        self.lock = threading.RLock()
        self.connection = sqlite3.connect(':memory:' if self.private else project_path(path),
                                          timeout=timeout, check_same_thread=False)
        try:
            self.connection.execute('''CREATE TABLE IF NOT EXISTS live_traces (
                request_key TEXT PRIMARY KEY, replay_id TEXT UNIQUE NOT NULL,
                checksum TEXT NOT NULL, report TEXT NOT NULL)''')
            self.connection.execute("""CREATE TABLE IF NOT EXISTS live_observations (
                replay_id TEXT PRIMARY KEY, request_key TEXT NOT NULL, checksum TEXT NOT NULL, report TEXT NOT NULL)""")
        except BaseException:
            self.connection.close()
            raise

    @classmethod
    def open_readonly(cls, path):
        """A non-creating, read-only view of an existing ledger, or None when none exists yet."""
        path = project_path(path)
        if not path.is_file():
            return None
        ledger = cls.__new__(cls)
        ledger.private, ledger.lock = False, threading.RLock()
        ledger.connection = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2, check_same_thread=False)
        try:
            ledger.connection.execute('PRAGMA query_only=ON')
            tables = {row[0] for row in ledger.connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'live_traces' not in tables:
                raise ValueError('Not a live replay ledger')
        except BaseException:
            ledger.connection.close()
            raise
        return ledger

    def canonical_trace(self, replay_id):
        """The verified decision trace. A comparison observation is not a decision and is never returned."""
        with self.lock:
            row = self.connection.execute('SELECT request_key,replay_id,checksum,report FROM live_traces WHERE replay_id=?',
                                          (replay_id,)).fetchone()
        if row is None:
            raise LookupError('Unknown canonical live replay')
        return self._verified(row[0], row[1:])

    def is_comparison(self, replay_id):
        with self.lock:
            return self.connection.execute('SELECT 1 FROM live_observations WHERE replay_id=?', (replay_id,)).fetchone() is not None

    def verify(self, replay_id):
        with self.lock:
            row = self.connection.execute("""SELECT request_key,replay_id,checksum,report FROM live_traces
                WHERE replay_id=? UNION ALL SELECT request_key,replay_id,checksum,report FROM live_observations
                WHERE replay_id=? LIMIT 1""", (replay_id, replay_id)).fetchone()
        if row is None:
            raise LookupError('Unknown live replay')
        return self._verified(row[0], row[1:])

    def baseline(self, request_key):
        with self.lock:
            row = self.connection.execute('SELECT replay_id,checksum,report FROM live_traces WHERE request_key=?',
                                          (request_key,)).fetchone()
        if row is None:
            return None
        return self._verified(request_key, row)

    def _verified(self, request_key, row):
        report = json.loads(row[2])
        if (digest(report) != row[1] or report.get('replay_id') != row[0]
                or self._identity(request_key, report) != row[0]):
            raise ValueError('Live replay integrity check failed')
        return report

    @staticmethod
    def _identity(request_key, report):
        return digest([request_key, report['model'], report['results'], report['consensus']])

    def record(self, request_key, report):
        ids = [row['id'] for row in report['results']]
        if len(ids) != 256 or ids != sorted(set(ids)) or any(
                not row.get('input_digest') or row.get('error') == 'unavailable' for row in report['results']):
            raise ValueError('Only fully observed, canonical pack traces can be recorded')
        report = dict(report, replay_id=self._identity(request_key, report))
        with self.lock, self.connection:
            self.connection.execute('INSERT OR IGNORE INTO live_traces VALUES(?,?,?,?)',
                                    (request_key, report['replay_id'], digest(report), canonical(report)))
            return self.baseline(request_key)

    def record_comparison(self, request_key, report, baseline):
        result = dict(report, replay_id=self._identity(request_key, report), baseline_id=baseline['replay_id'],
                      replay_source='live_seeded', exact_agreement_rate=sum(
                      a == b for a,b in zip(report['results'], baseline['results'])) / 256)
        if result['replay_id'] != baseline['replay_id'] and all(row.get('error') != 'unavailable' for row in result['results']):
            with self.lock, self.connection:
                self.connection.execute('INSERT OR IGNORE INTO live_observations VALUES(?,?,?,?)',
                                        (result['replay_id'], request_key, digest(result), canonical(result)))
        elif result['replay_id'] != baseline['replay_id']:
            result.pop('replay_id')
        return result

    def close(self):
        self.connection.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
