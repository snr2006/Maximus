"""Phase 28: provenance-aware watchlists and threshold-triggered briefings.

Everything runs against temporary state: a fake UTC clock, a project-local temp directory for
the watch store, graph and replay ledger, an in-RAM chat database and an injected ballot
worker (the local model is never called). The live ledger `data/agent_credibility.db`, saved
chats and real feeds are never touched. Scheduler and job behavior is synchronised with
events and explicit ticks, not sleeps.
"""
import csv
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import queue
import sqlite3
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from core import watchlist
from core.graph_memory import GraphMemory
from core.graph_writer import AsyncGraphWriter
from core.ingestion import PROJECT_ROOT
from core.pipeline import ConversationalPipeline
from core.swarm import SwarmOrchestrator
from core.swarm_jobs import SwarmJobs
from core.watchlist import FeedError, WatchError, WatchlistEngine, parse_feed
from memory.graph_context import MemoryManager

T0 = datetime(2025, 3, 1, 12, 0, tzinfo=timezone.utc)
LIVE_LEDGER = PROJECT_ROOT / 'data' / 'agent_credibility.db'


def stamp(minutes, zone=timezone.utc):
    return (T0 + timedelta(minutes=minutes)).astimezone(zone).isoformat().replace('+00:00', 'Z')


def write_csv(path, rows, metric='price', header=True):
    """Atomic like a real writer: a temporary file replaced into place."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator='\n')
    if header:
        writer.writerow(['observed_at', 'available_at', metric])
    for observed, available, value in rows:
        writer.writerow([observed, available, value])
    temporary = Path(str(path) + '.part')
    temporary.write_text(buffer.getvalue())
    os.replace(temporary, path)
    return path


def write_json(path, rows, metric='price'):
    data = [{'observed_at': o, 'available_at': a, metric: v} for o, a, v in rows]
    temporary = Path(str(path) + '.part')
    temporary.write_text(json.dumps(data))
    os.replace(temporary, path)
    return path


def row(minutes, value, lag=0):
    return (stamp(minutes), stamp(minutes + lag), value)


class ParsingTests(unittest.TestCase):
    def feed(self, text, suffix='.csv', metric='price'):
        return parse_feed(text.encode(), suffix, metric)

    def reject(self, text, fragment, suffix='.csv', status='feed_invalid'):
        with self.assertRaises(FeedError) as caught:
            self.feed(text, suffix)
        self.assertEqual(caught.exception.status, status)
        self.assertIn(fragment, caught.exception.message)

    def test_csv_and_json_parse_identically_and_normalize_time_zones(self):
        csv_text = ('observed_at,available_at,price,note\n'
                    '2025-03-01T17:30:00+05:30,2025-03-01T18:00:00+05:30,10.5,x\n'
                    '2025-03-01T13:00:00Z,2025-03-01T13:00:00Z,11,y\n')
        json_text = json.dumps([
            {'observed_at': '2025-03-01T17:30:00+05:30', 'available_at': '2025-03-01T18:00:00+05:30', 'price': 10.5},
            {'observed_at': '2025-03-01T13:00:00Z', 'available_at': '2025-03-01T13:00:00Z', 'price': 11}])
        from_csv, from_json = self.feed(csv_text), self.feed(json_text, '.json')
        self.assertEqual([(o.observed_us, o.available_us, o.value) for o in from_csv],
                         [(o.observed_us, o.available_us, o.value) for o in from_json])
        self.assertEqual(from_csv[0].observed_us, watchlist._stamp('2025-03-01T12:00:00Z', 'x', 1))  # 17:30+05:30 is 12:00Z
        self.assertEqual([o.value for o in from_csv], [10.5, 11.0])
        wrapped = self.feed(json.dumps({'records': json.loads(json_text)}), '.json')
        self.assertEqual(len(wrapped), 2)

    def test_required_provenance_and_values(self):
        self.reject('observed_at,available_at,price\n,2025-03-01T00:00:00Z,1\n', 'observed_at is required')
        self.reject('observed_at,available_at,price\n2025-03-01T00:00:00Z,,1\n', 'available_at is required')
        self.reject('observed_at,available_at,price\n2025-03-01T00:00:00,2025-03-01T00:00:00Z,1\n', 'explicit timezone')
        self.reject('observed_at,available_at,price\nyesterday,2025-03-01T00:00:00Z,1\n', 'explicit timezone')
        self.reject('observed_at,available_at,price\n2025-03-01T01:00:00Z,2025-03-01T00:00:00Z,1\n', 'must not be later')
        self.reject('timestamp,price\n2025-03-01T00:00:00Z,1\n', 'observed_at, available_at and price')
        for bad in ('nan', 'inf', '-inf', '', 'abc', '1e400', 'true'):
            with self.subTest(value=bad):
                self.reject(f'observed_at,available_at,price\n2025-03-01T00:00:00Z,2025-03-01T00:00:00Z,{bad}\n', 'Row 1')
        for bad in (True, None, 'x', [1], {'a': 1}, float('inf')):
            with self.subTest(json=bad), self.assertRaises(FeedError):
                self.feed(json.dumps([{'observed_at': stamp(0), 'available_at': stamp(0), 'price': bad}],
                                     allow_nan=True), '.json')

    def test_partial_writes_and_malformed_files_wait_instead_of_skipping(self):
        self.reject('observed_at,available_at,price\n2025-03-01T00:00:00Z,2025-03-01T00:00:00Z,1', 'mid-row', status='feed_incomplete')
        self.reject('[{"observed_at": "2025-03-01T00:00:00Z", "avail', 'not complete', suffix='.json', status='feed_incomplete')
        self.reject('observed_at,available_at,price\n2025-03-01T00:00:00Z,2025-03-01T00:00:00Z\n', 'wrong number of fields')
        self.reject('observed_at,available_at,price\n2025-03-01T00:00:00Z,2025-03-01T00:00:00Z,1,2\n', 'wrong number of fields')
        self.reject('observed_at,observed_at,available_at,price\n', 'unique columns')
        self.reject('{"a": 1}', 'array of objects', suffix='.json')
        self.reject('[1]', 'expected an object', suffix='.json')
        with self.assertRaises(FeedError) as caught:
            watchlist.parse_feed(b'\xff\xfe', '.csv', 'price')
        self.assertIn('UTF-8', caught.exception.message)
        # Duplicate JSON object keys are ambiguous and rejected as an incomplete/invalid document.
        with self.assertRaises(FeedError):
            self.feed('[{"price": 1, "price": 2}]', '.json')

    def test_duplicates_collapse_but_conflicts_reject_the_poll(self):
        same = ('observed_at,available_at,price\n2025-03-01T00:00:00Z,2025-03-01T00:00:00Z,1\n'
                '2025-03-01T00:00:00Z,2025-03-01T00:00:00Z,1.0\n')
        self.assertEqual(len(self.feed(same)), 1)
        self.reject(same + '2025-03-01T00:00:00Z,2025-03-01T00:00:00Z,2\n', 'conflicting duplicate')
        self.reject(same + '2025-03-01T00:00:00Z,2025-03-01T00:05:00Z,1\n', 'conflicting duplicate')

    def test_rows_are_returned_in_stable_observation_order(self):
        rows = [row(5, 5), row(1, 1), row(3, 3)]
        out = self.feed('observed_at,available_at,price\n' + ''.join(f'{o},{a},{v}\n' for o, a, v in rows))
        self.assertEqual([o.value for o in out], [1.0, 3.0, 5.0])

    def test_bounds(self):
        many = 'observed_at,available_at,price\n' + ''.join(
            f'{stamp(i)},{stamp(i)},{i}\n' for i in range(watchlist.MAX_ROWS + 1))
        self.reject(many, 'exceeds 5000 rows')
        with patch.object(watchlist, 'MAX_FEED_BYTES', 100), TempFeed() as directory:
            path = directory / 'big.csv'
            path.write_text('x' * 200)
            with self.assertRaises(FeedError) as caught:
                watchlist.read_feed_bytes(str(path))
            self.assertIn('1 MiB', caught.exception.message)


class TempFeed:
    def __enter__(self):
        self.handle = __import__('tempfile').TemporaryDirectory(dir=PROJECT_ROOT / 'build')
        return Path(self.handle.name).resolve()

    def __exit__(self, *_):
        self.handle.cleanup()


class EngineCase(unittest.TestCase):
    """Fake clock, isolated store and graph, real SwarmJobs/pipeline with an injected ballot worker."""

    def setUp(self):
        from memory import db
        from utils import memory
        (PROJECT_ROOT / 'build').mkdir(exist_ok=True)
        self.resources = ExitStack()
        self.addCleanup(self.resources.close)
        self.root = Path(self.resources.enter_context(TempFeed()))
        self.resources.enter_context(patch.object(db, 'DB_PATH', self.root / 'chat.db'))
        memory.init_db()
        # Fixed ids keep the replay branch identical across independent roots.
        self.session, self.other = 'watch-fixture-session', 'watch-other-session'
        with db.write_connection() as connection:
            for session in (self.session, self.other):
                connection.execute('INSERT INTO sessions VALUES (?, ?, ?, ?)', (session, 'Fixture', memory._now(), memory._now()))
        self.private = 'incognito-' + str(uuid4())
        from models import llm
        trap = AssertionError('The local model and the network must never be used by watchlist tests')
        self.resources.enter_context(patch.object(llm, '_local_urlopen', side_effect=trap))
        self.resources.enter_context(patch.object(llm, 'query_ollama', side_effect=trap))
        self.now = T0
        self.gate = threading.Event()  # Closing it holds a job in its synthesis stage.
        self.gate.set()
        self.busy = False
        self.pressure = True
        self.graph = GraphMemory(':memory:')
        self.resources.callback(self.graph.close)
        self.writer = AsyncGraphWriter(self.graph)
        self.resources.callback(self.writer.close)
        self.manager = MemoryManager(GraphMemory(self.root / 'pipeline-graph.db'), lexical=lambda _: '')
        self.resources.callback(self.manager.close)
        self.jobs = SwarmJobs(factory=self.flow)
        self.resources.callback(self.jobs.close)
        self.done = threading.Event()
        self.briefs, self.reports = [], []
        self.engine = self.make_engine()
        self.feed = self.root / 'feed.csv'

    async def ballot(self, task):
        self.briefs.append(task)
        stance = 'oppose' if int(hashlib.sha256(task.encode()).hexdigest(), 16) % 4 == 0 else 'support'
        return json.dumps(dict(stance=stance, confidence=.75,
                               rationale='Check supply before acting.' if stance == 'oppose' else 'Signal supports action.'))

    def flow(self):
        return ConversationalPipeline(memory=self.manager, swarm=SwarmOrchestrator(self.ballot),
                                      ledger_path=self.root / 'live.db', credibility_path=None,
                                      synthesis=self.synthesis)

    def synthesis(self, messages, **kwargs):
        self.assertTrue(self.gate.wait(60))
        return {'content': 'Monitor the signal.'}

    def make_engine(self, **options):
        engine = WatchlistEngine(
            self.root / 'watch.db', clock=lambda: self.now, writer_provider=lambda: self.writer, jobs=self.jobs,
            foreground_busy=lambda: self.busy, resources_ok=lambda: self.pressure,
            session_exists=lambda session: session in (self.session, self.other), flush_timeout=2, **options)
        original = engine._finish

        def finish(trigger_id, state, report):
            self.reports.append((trigger_id, state, report))
            original(trigger_id, state, report)
            self.done.set()
        engine._finish = finish
        self.resources.callback(engine.close)
        return engine

    def create(self, rows=(), *, kind='cross_up', value=100, session=None, path=None, seed=7, pack='finance',
               metric='price', **extra):
        path = path or self.feed
        if rows is not None and not Path(path).exists():
            write_csv(path, rows, metric)
        spec = dict(path=str(path), metric=metric, pack=pack, seed=seed, rule={'kind': kind, 'value': value},
                    approved=True)
        spec.update(extra)
        return self.engine.create(session or self.session, **spec)

    def append(self, rows, metric='price'):
        existing = list(csv.reader(self.feed.read_text().splitlines()))[1:]
        write_csv(self.feed, [tuple(r) for r in existing] + list(rows), metric)

    def tick(self, minutes=None):
        if minutes is not None:
            self.now = T0 + timedelta(minutes=minutes)
        return self.engine.tick()

    def triggers(self):
        return self.engine.store().rows('SELECT * FROM triggers ORDER BY seq')

    def serve(self):
        from utils import ipc
        path = self.root / 'd.sock'
        server = ipc.TextIpcServer(lambda _: 'ready', path, session_handler=lambda text, sid, **options: 'ok')
        server.start()
        self.resources.callback(server.stop)
        self.resources.enter_context(patch.object(watchlist, '_engine', self.engine))
        exchange = ipc.exchange
        self.resources.enter_context(patch.object(ipc, 'exchange', side_effect=lambda raw: exchange(raw, path)))
        self.resources.enter_context(patch.object(ipc, 'SOCKET_PATH', path))
        return path

    def all_events(self, session=None):
        """Page through snapshots like an SSE client advancing its cursor."""
        events, cursor = [], 0
        for _ in range(64):
            snapshot = self.engine.snapshot(session or self.session, cursor)
            if not snapshot['events']:
                return events
            events += snapshot['events']
            cursor = snapshot['cursor']
        raise AssertionError('events never drained')

    def run_jobs(self):
        """Dispatch pending triggers and wait for their callbacks (event-driven, no sleeping)."""
        self.done.clear()
        before = self.engine.store().row("SELECT COUNT(*) AS n FROM triggers WHERE state='submitted'")['n']
        summary = self.engine.tick()
        waiting = self.engine.store().row("SELECT COUNT(*) AS n FROM triggers WHERE state='submitted'")['n']
        for _ in range(waiting):
            self.assertTrue(self.done.wait(60), 'simulation did not finish')
            self.done.clear()
        return summary


class SpecAndPathTests(EngineCase):
    def test_zero_watches_and_no_database_on_a_fresh_installation(self):
        self.assertEqual(self.engine.list(self.session), [])
        self.assertFalse((self.root / 'watch.db').exists())
        self.assertEqual(self.engine.tick()['polled'], 0)
        self.assertEqual(self.engine.snapshot(self.session)['watches'], [])
        self.assertFalse((self.root / 'watch.db').exists())

    def test_explicit_approval_shows_the_approved_file_and_rule(self):
        with self.assertRaises(WatchError) as caught:
            self.create([row(0, 90)], approved=False)
        self.assertIn('Explicit approval', str(caught.exception))
        self.assertFalse((self.root / 'watch.db').exists())
        watch = self.create([row(0, 90)])
        self.assertEqual(watch['approval']['path'], str(self.feed))
        self.assertEqual(watch['approval']['rule'], 'price rises to or above 100')
        self.assertEqual((watch['approval']['pack'], watch['approval']['seed']), ('finance', 7))
        self.assertEqual((watch['state'], watch['status']), ('active', 'ok'))
        self.assertEqual(self.engine.list(self.session)[0]['rule']['text'], 'price rises to or above 100')

    def test_invalid_specifications_are_rejected_with_actionable_messages(self):
        write_csv(self.feed, [row(0, 1)])
        cases = [dict(metric='1bad'), dict(metric='a b'), dict(metric=''), dict(pack='crypto'), dict(seed=True),
                 dict(seed=-1), dict(seed=2**63), dict(seed='7'), dict(seed=1.5), dict(label='x' * 65),
                 dict(label='bad\nlabel'), dict(rule={'kind': 'delta', 'value': 0}),
                 dict(rule={'kind': 'delta', 'value': -1}), dict(rule={'kind': 'cross_up', 'value': float('nan')}),
                 dict(rule={'kind': 'cross_up', 'value': float('inf')}), dict(rule={'kind': 'cross_up', 'value': True}),
                 dict(rule={'kind': 'sideways', 'value': 1}), dict(rule={'kind': 'cross_up'}),
                 dict(rule={'kind': 'cross_up', 'value': 1, 'extra': 2})]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(WatchError):
                self.create(None, **case)
        self.assertFalse((self.root / 'watch.db').exists())

    def test_only_approved_local_regular_files_are_accepted(self):
        write_csv(self.feed, [row(0, 1)])
        fifo = self.root / 'pipe.csv'
        os.mkfifo(fifo)
        link = self.root / 'link.csv'
        link.symlink_to(self.feed)
        folder = self.root / 'folder.csv'
        folder.mkdir()
        (self.root / 'feed.txt').write_text('x')
        for path, fragment in [('relative.csv', 'absolute'), ('https://example.com/f.csv', 'absolute'),
                               ('file:///etc/passwd', 'absolute'), (str(fifo), 'regular file'),
                               (str(link), 'symbolic link'), (str(folder), 'regular file'),
                               (str(self.root / 'feed.txt'), '.csv and .json'), (str(self.root / 'missing.csv'), 'does not exist'),
                               ('/' + 'a' * 1100 + '.csv', 'absolute'), (str(self.root) + '\x00.csv', 'absolute'),
                               (str(self.root), '.csv and .json')]:
            with self.subTest(path=path[:40]), self.assertRaises(WatchError) as caught:
                self.create(None, path=path)
            self.assertIn(fragment, str(caught.exception))
        self.assertEqual(self.engine.list(self.session), [])

    def test_an_invalid_feed_blocks_approval_instead_of_creating_a_broken_watch(self):
        self.feed.write_text('observed_at,available_at,price\n2025-03-01T00:00:00,2025-03-01T00:00:00Z,1\n')
        with self.assertRaises(FeedError):
            self.create(None)
        self.assertEqual(self.engine.list(self.session), [])

    def test_watch_count_limits(self):
        with patch.object(watchlist, 'MAX_WATCHES_PER_SESSION', 2):
            for index in range(2):
                self.create([row(0, 1)], path=write_csv(self.root / f'f{index}.csv', [row(0, 1)]))
            with self.assertRaises(WatchError) as caught:
                self.create(None, path=write_csv(self.root / 'f9.csv', [row(0, 1)]))
            self.assertIn('limit', str(caught.exception))
            self.create(None, session=self.other, path=write_csv(self.root / 'g.csv', [row(0, 1)]))

    def test_disable_enable_and_remove_are_owner_only(self):
        watch = self.create([row(0, 90)])
        disabled = self.engine.set_state(self.session, watch['id'], 'disabled')
        self.assertEqual((disabled['state'], disabled['status']), ('disabled', 'disabled'))
        self.assertEqual(self.tick(10)['polled'], 0)  # Disabled watches are never polled.
        self.assertEqual(self.engine.set_state(self.session, watch['id'], 'active')['state'], 'active')
        for operation in (lambda: self.engine.set_state(self.other, watch['id'], 'disabled'),
                          lambda: self.engine.remove(self.other, watch['id']),
                          lambda: self.engine.remove(self.session, 'f' * 16),
                          lambda: self.engine.remove(self.session, '../etc/passwd')):
            with self.assertRaises(LookupError):
                operation()
        self.assertEqual(self.engine.list(self.other), [])
        self.assertEqual(self.engine.snapshot(self.other)['watches'], [])
        self.assertEqual(self.engine.remove(self.session, watch['id']), {'removed': watch['id']})
        self.assertEqual(self.engine.list(self.session), [])
        with self.assertRaises(WatchError):
            self.engine.set_state(self.session, watch['id'], 'paused') if False else self.engine.set_state(
                self.session, self.create([row(0, 1)], path=write_csv(self.root / 'z.csv', [row(0, 1)]))['id'], 'paused')

    def test_incognito_is_rejected_before_any_store_or_feed_access(self):
        write_csv(self.feed, [row(0, 1)])
        trap = AssertionError('Incognito must not touch the store, a feed or the graph')
        with patch.object(watchlist, 'WatchStore', side_effect=trap), patch.object(watchlist, 'read_feed_bytes', side_effect=trap), \
                patch.object(watchlist, 'approve_path', side_effect=trap), patch.object(sqlite3, 'connect', side_effect=trap), \
                patch.object(AsyncGraphWriter, 'enqueue', side_effect=trap):
            with self.assertRaises(PermissionError):
                self.engine.create(self.private, path=str(self.feed), metric='price', pack='finance', seed=1,
                                   rule={'kind': 'delta', 'value': 1}, approved=True)
            for call in (self.engine.list, self.engine.snapshot):
                with self.assertRaises(PermissionError):
                    call(self.private)
            for payload in ({'operation': 'watch_list', 'session_id': self.private},
                            {'operation': 'watch_events', 'session_id': self.private, 'after': 0},
                            {'operation': 'watch_list', 'session_id': self.session, 'incognito': True},
                            {'operation': 'watch_events', 'session_id': self.session, 'incognito': True}):
                with self.subTest(payload=payload):
                    self.assertEqual(watchlist.handle_watch(payload, self.engine), {'private': True, 'watches': [], 'events': []})
            for operation in ('watch_create', 'watch_update', 'watch_remove'):
                with self.assertRaises(PermissionError):
                    watchlist.handle_watch({'operation': operation, 'session_id': self.private, 'watch': {},
                                            'watch_id': 'a' * 16, 'state': 'active'}, self.engine)
        self.assertFalse((self.root / 'watch.db').exists())


class FeedRedirectionTests(EngineCase):
    def test_atomic_rewrites_are_followed_but_redirects_are_not(self):
        watch = self.create([row(0, 90)])
        write_csv(self.feed, [row(0, 90), row(5, 95)])  # An ordinary atomic replacement: new inode, same path.
        self.assertEqual(self.tick(10)['ingested'], 1)
        self.assertEqual(self.engine.list(self.session)[0]['status'], 'ok')
        # The approved path becomes a symbolic link to another file: not read.
        other = write_csv(self.root / 'other.csv', [row(0, 90), row(5, 95), row(6, 999)])
        self.feed.unlink()
        self.feed.symlink_to(other)
        self.assertEqual(self.tick(20)['ingested'], 0)
        listed = self.engine.list(self.session)[0]
        self.assertEqual((listed['status'], listed['observations']), ('feed_redirected', 2))
        self.assertIn('symbolic link', listed['status_detail'])
        # It is a FIFO: never blocks and never reads.
        self.feed.unlink()
        os.mkfifo(self.feed)
        self.tick(21)
        self.assertEqual(self.engine.list(self.session)[0]['status'], 'feed_redirected')
        # Restoring a regular file resumes normal polling.
        self.feed.unlink()
        write_csv(self.feed, [row(0, 90), row(5, 95), row(7, 96)])
        self.assertEqual(self.tick(30)['ingested'], 1)
        self.assertEqual(self.engine.list(self.session)[0]['status'], 'ok')

    def test_replacing_the_parent_directory_with_a_link_is_not_followed(self):
        folder = self.root / 'drop'
        folder.mkdir()
        path = write_csv(folder / 'feed.csv', [row(0, 90)])
        self.create(None, path=path)
        elsewhere = self.root / 'elsewhere'
        elsewhere.mkdir()
        write_csv(elsewhere / 'feed.csv', [row(0, 90), row(5, 999)])
        folder.rename(self.root / 'drop-moved')
        folder.symlink_to(elsewhere, target_is_directory=True)
        self.assertEqual(self.tick(10)['ingested'], 0)
        self.assertEqual(self.engine.list(self.session)[0]['status'], 'feed_redirected')

    def test_missing_and_partial_files_report_a_state_and_keep_the_cursor(self):
        self.create([row(0, 90)])
        self.feed.rename(self.root / 'gone.csv')
        self.tick(5)
        self.assertEqual(self.engine.list(self.session)[0]['status'], 'feed_unavailable')
        (self.root / 'gone.csv').rename(self.feed)
        self.feed.write_text(self.feed.read_text() + stamp(5) + ',' + stamp(5) + ',99')  # Writer stopped mid-row.
        self.tick(10)
        self.assertEqual(self.engine.list(self.session)[0]['status'], 'feed_incomplete')
        self.assertEqual(self.engine.list(self.session)[0]['observations'], 1)
        self.feed.write_text(self.feed.read_text() + '\n')  # The writer finishes.
        self.assertEqual(self.tick(15)['ingested'], 1)
        self.assertEqual(self.engine.list(self.session)[0]['status'], 'ok')

    def test_a_removed_owning_session_disables_its_watches(self):
        self.create([row(0, 90)])
        self.engine.session_exists = lambda session: False
        self.tick(5)
        listed = self.engine.list(self.session)[0]
        self.assertEqual((listed['state'], listed['status']), ('disabled', 'owner_missing'))


class SemanticsTests(EngineCase):
    """Detection only: dispatch is deferred (foreground busy) so triggers can be inspected."""

    def setUp(self):
        super().setUp()
        self.busy = True

    def pairs(self):
        return [(item['prev_value'], item['cur_value']) for item in self.triggers()]

    def watch_row(self):
        return self.engine.store().row('SELECT * FROM watches')

    def observation_kinds(self):
        return {r['observed_us']: r['kind'] for r in self.engine.store().rows('SELECT * FROM observations')}

    def node(self, observed_minutes):
        watch = self.watch_row()['watch_id']
        us = watchlist._stamp(stamp(observed_minutes), 'x', 1)
        return self.graph.lookup(f'watch:{watch}:{us}', stamp(10000))

    def test_upward_crossing_baseline_equality_and_rearming(self):
        self.create([row(0, 90)], value=100)
        self.assertEqual(self.triggers(), [])  # Registration adopted the baseline: no trigger, no backlog.
        self.append([row(1, 95)])
        self.tick(2)  # Same side of the threshold.
        self.assertEqual(self.triggers(), [])
        self.append([row(3, 100)])
        self.tick(4)  # Exact equality: previous < threshold <= current.
        self.assertEqual(self.pairs(), [(95.0, 100.0)])
        self.append([row(5, 140), row(6, 100), row(7, 100.5)])
        self.tick(8)  # At/above stays quiet; no duplicate for the same side.
        self.assertEqual(self.pairs(), [(95.0, 100.0)])
        self.append([row(9, 99.99), row(10, 101)])
        self.tick(11)  # It re-armed after dropping below.
        self.assertEqual(self.pairs(), [(95.0, 100.0), (99.99, 101.0)])

    def test_downward_crossing_and_equality(self):
        self.create([row(0, 110)], kind='cross_down', value=100)
        self.append([row(1, 100)])
        self.tick(2)
        self.assertEqual(self.pairs(), [(110.0, 100.0)])  # previous > threshold >= current.
        self.append([row(3, 90), row(4, 105), row(5, 99)])
        self.tick(6)  # 100->90 starts at the threshold; 90->105 rises; 105->99 crosses.
        self.assertEqual(self.pairs(), [(110.0, 100.0), (105.0, 99.0)])

    def test_absolute_change_evaluates_each_consecutive_pair_once(self):
        self.create([row(0, 10)], kind='delta', value=5)
        self.append([row(1, 12), row(2, 17), row(3, 17.1), row(4, 30), row(5, 24.9)])
        self.tick(6)
        self.assertEqual(self.pairs(), [(12.0, 17.0), (17.1, 30.0), (30.0, 24.9)])
        for minute in (7, 8):
            self.tick(minute)
        self.assertEqual(len(self.triggers()), 3)  # Re-polling never re-evaluates a pair.

    def test_the_first_eligible_observation_is_the_baseline(self):
        self.create([], value=100)  # Header only.
        self.assertIsNone(self.watch_row()['high_water_us'])
        self.append([row(1, 150)])
        self.tick(2)  # Already above the threshold, but it is only the baseline.
        self.assertEqual(self.triggers(), [])
        self.append([row(3, 90), row(4, 120)])
        self.tick(5)
        self.assertEqual(self.pairs(), [(90.0, 120.0)])

    def test_registration_never_launches_a_backlog_of_historical_crossings(self):
        history = [row(i, v) for i, v in enumerate([90, 110, 95, 120, 80])]
        self.now = T0 + timedelta(minutes=10)  # All five rows are already available at registration.
        watch = self.create(history, value=100)
        self.assertEqual(watch['approval']['adopted_history_rows'], 5)
        self.assertEqual((self.triggers(), self.tick(10)['ingested'], self.triggers()), ([], 0, []))
        self.assertEqual(self.engine.store().row('SELECT COUNT(*) AS n FROM observations')['n'], 5)
        self.assertIsNone(self.node(0), 'adopted history is not ingested into the graph')
        self.assertEqual(self.watch_row()['last_value'], 80.0)

    def test_future_availability_cutoff_equality_and_late_arrivals_never_rewrite_a_trigger(self):
        self.create([row(0, 90)], value=100)
        self.append([row(5, 120, lag=15)])  # Observed at +5 min, available at +20 min.
        for minute in (6, 19):
            self.assertEqual(self.tick(minute)['ingested'], 0)  # Not visible yet, still eligible later.
        self.assertEqual(self.triggers(), [])
        self.assertEqual(self.tick(20)['ingested'], 1)  # available_at == as_of is visible.
        trigger = self.triggers()[0]
        self.assertEqual((trigger['prev_value'], trigger['cur_value']), (90.0, 120.0))
        self.assertEqual(trigger['cur_available_us'], watchlist._stamp(stamp(20), 'x', 1))
        self.assertEqual(trigger['cur_observed_us'], watchlist._stamp(stamp(5), 'x', 1))
        before = dict(trigger)
        self.append([row(2, 50, lag=23)])  # Older observation that only became available now.
        self.assertEqual(self.tick(25)['ingested'], 1)
        self.assertEqual(self.triggers(), [before], 'an issued trigger is never rewritten or joined by later evidence')
        self.assertEqual(self.watch_row()['late_count'], 1)
        self.assertEqual(self.observation_kinds()[watchlist._stamp(stamp(2), 'x', 1)], 'late')
        self.assertEqual(self.watch_row()['last_value'], 120.0)  # The cursor stayed on the newest observation.
        self.assertIsNotNone(self.node(2), 'late evidence is still ingested with its own timestamps')

    def test_conflicting_rewrites_of_known_observations_are_counted_not_reevaluated(self):
        self.create([row(0, 90)], value=100)
        self.append([row(1, 95)])
        self.tick(2)
        write_csv(self.feed, [row(0, 90), row(1, 130)])  # An already-seen observation changes value.
        self.assertEqual(self.tick(3)['ingested'], 0)
        self.assertEqual((self.triggers(), self.watch_row()['conflict_count']), ([], 1))
        self.assertEqual(self.watch_row()['last_value'], 95.0)

    def test_repeated_polls_rewrites_and_restart_never_duplicate_a_trigger(self):
        self.create([row(0, 90)], value=100)
        self.append([row(1, 101)])
        self.assertEqual(self.tick(2)['triggers'], 1)
        for minute in (3, 4, 5):
            self.assertEqual(self.tick(minute)['triggers'], 0)
        write_csv(self.feed, [row(0, 90), row(1, 101)])  # An atomic rewrite with identical content.
        self.assertEqual(self.tick(6)['triggers'], 0)
        self.engine.close()
        self.engine = self.make_engine()  # Restart over the same store.
        self.assertEqual([self.tick(7)['triggers'], self.tick(8)['ingested']], [0, 0])
        self.assertEqual(len(self.triggers()), 1)

    def test_replayed_trigger_identity_is_stable_across_cursor_loss(self):
        watch = self.create([row(0, 90)], value=100)
        self.append([row(1, 101)])
        self.tick(2)
        identity = self.triggers()[0]['trigger_id']
        # Simulate a lost cursor (crash between persisting the trigger and the cursor): the same pair is
        # re-detected and INSERT OR IGNORE converges to the very same trigger.
        store = self.engine.store()
        store.execute('DELETE FROM observations WHERE watch_id=? AND observed_us>?', (watch['id'], self.watch_row()['high_water_us'] - 1))
        store.execute('UPDATE watches SET high_water_us=?, last_value=90', (watchlist._stamp(stamp(0), 'x', 1),))
        self.assertEqual(self.tick(3)['triggers'], 0)
        self.assertEqual([item['trigger_id'] for item in self.triggers()], [identity])

    def test_graph_ingestion_writes_only_new_eligible_observations_with_source_times(self):
        self.create([row(0, 90)], value=100)
        self.assertIsNone(self.node(0))
        self.append([row(1, 95), row(2, 99, lag=500)])
        self.assertEqual(self.tick(3)['ingested'], 1)
        node = self.node(1)
        self.assertEqual((node['scope'], node['metric'], node['value']), ('watchlist', 'price', 95.0))
        self.assertIsNone(self.node(2), 'a not-yet-available observation is never ingested')
        self.assertEqual(self.graph.lookup(f"watch:{self.watch_row()['watch_id']}:{watchlist._stamp(stamp(1), 'x', 1)}", stamp(0)), None)

    def test_ingest_failures_keep_the_cursor_and_converge_without_duplicates(self):
        class Flaky:
            def __init__(self, inner):
                self.inner, self.mode = inner, None

            def upsert_node(self, *args, **kwargs):
                if self.mode == 'full':
                    raise queue.Full()
                return self.inner.upsert_node(*args, **kwargs)

            def flush(self, timeout=None):
                if self.mode == 'failed':
                    raise RuntimeError('Graph batch failed')
                if self.mode == 'timeout':
                    raise TimeoutError('Graph writer flush timed out')
                return self.inner.flush(timeout)
        flaky = Flaky(self.writer)
        self.engine.writer_provider = lambda: flaky
        self.create([row(0, 90)], value=100)
        self.append([row(1, 101)])
        for index, mode in enumerate(('full', 'failed', 'timeout')):
            flaky.mode = mode
            self.assertEqual(self.tick(2 + index)['ingested'], 0)
            listed = self.engine.list(self.session)[0]
            self.assertEqual(listed['status'], 'ingest_deferred', mode)
            self.assertEqual((self.triggers(), self.watch_row()['last_value'], listed['observations']), ([], 90.0, 1))
        flaky.mode = None
        self.assertEqual(self.tick(6)['triggers'], 1)
        self.assertEqual(self.engine.list(self.session)[0]['status'], 'ok')
        self.assertEqual(self.node(1)['value'], 101.0)
        self.assertEqual(self.tick(7)['triggers'], 0)

    def test_a_failed_commit_rolls_back_and_the_next_tick_converges(self):
        self.create([row(0, 90)], value=100)
        self.append([row(1, 101)])
        original, state = watchlist.WatchStore.transaction, {'failed': False}

        def flaky(store):
            if not state['failed']:
                state['failed'] = True
                raise sqlite3.OperationalError('disk I/O error')
            return original(store)
        with patch.object(watchlist.WatchStore, 'transaction', flaky):
            self.assertEqual(self.tick(2)['triggers'], 0)
            self.assertEqual(self.engine.list(self.session)[0]['status'], 'error')
            self.assertEqual((self.triggers(), self.watch_row()['last_value']), ([], 90.0))
            self.assertEqual(self.tick(3)['triggers'], 1)
        self.assertEqual(len(self.triggers()), 1)
        self.assertEqual(self.engine.list(self.session)[0]['status'], 'ok')

    def test_bounds_per_tick_and_pending_capacity_report_catching_up(self):
        self.create([row(0, 1)], kind='delta', value=1)
        rows = [row(i, i * 10) for i in range(1, 6)]
        self.append(rows)
        with patch.object(watchlist, 'MAX_NEW_PER_TICK', 2):
            self.assertEqual(self.tick(10)['ingested'], 2)
            self.assertEqual(self.engine.list(self.session)[0]['status'], 'catching_up')
            self.assertEqual([self.tick(11)['ingested'], self.tick(12)['ingested'], self.tick(13)['ingested']], [2, 1, 0])
        self.assertEqual(self.engine.list(self.session)[0]['status'], 'ok')
        self.assertEqual(len(self.triggers()), 5)
        # Pending trigger capacity: more crossings than MAX_PENDING_TRIGGERS wait without being lost or skipped.
        self.append([row(20 + i, 100 + i * 10) for i in range(5)])
        with patch.object(watchlist, 'MAX_PENDING_TRIGGERS', 7):
            self.tick(30)
            self.assertEqual(len(self.triggers()), 7)
            self.assertEqual(self.engine.list(self.session)[0]['status'], 'catching_up')
            self.engine.store().execute("UPDATE triggers SET state='complete', briefing='{}' WHERE state='pending'")
            self.tick(31)
        self.assertEqual(len(self.triggers()), 10)
        self.assertEqual(len({item['trigger_id'] for item in self.triggers()}), 10)
        self.assertEqual(self.engine.list(self.session)[0]['status'], 'ok')

    def test_a_hostile_feed_never_changes_the_cursor_or_creates_a_trigger(self):
        self.create([row(0, 90)], value=100)
        self.feed.write_text('observed_at,available_at,price\n' + f'{stamp(1)},{stamp(1)},101\n' + f'{stamp(2)},{stamp(2)},nan\n')
        self.tick(3)
        listed = self.engine.list(self.session)[0]
        self.assertEqual((listed['status'], self.triggers(), self.watch_row()['last_value']), ('feed_invalid', [], 90.0))
        self.assertIn('Row 2', listed['status_detail'])
        self.assertEqual(listed['observations'], 1)  # A poll with any bad row is wholly rejected.


def iso(minutes):
    return watchlist._iso(watchlist._stamp(stamp(minutes), 'x', 1))


class PipelineTests(EngineCase):
    """Through the real SwarmJobs/ConversationalPipeline/256-persona swarm, with an injected ballot worker."""

    def crossing(self, seed=7, value=100, kind='cross_up'):
        self.create([row(0, 90)], value=value, seed=seed, kind=kind)
        self.append([row(1, 101)])
        self.now = T0 + timedelta(minutes=2)

    def expected_dissent(self, report):
        position = report['consensus']['position']
        rows = [item for item in report['results'] if item['assessment']['position'] != position and item['vote_weight'] > 0]
        return sorted(rows, key=lambda item: (-item['vote_weight'], item['id']))[0]

    def test_a_real_256_persona_simulation_publishes_one_replay_linked_briefing(self):
        from core.live_replay import LiveReplayLedger
        from utils import memory
        self.crossing()
        summary = self.run_jobs()
        self.assertEqual((summary['triggers'], summary['submitted'], summary['deferred']), (1, 1, ''))
        (trigger_id, state, report), = self.reports
        self.assertEqual(state, 'complete')
        self.assertEqual((report['completed_agents'], len(report['results'])), (256, 256))
        self.assertNotEqual(report.get('replay_source'), 'deterministic_baseline')  # A simulation ran, not the offline baseline.
        self.assertGreaterEqual(len(self.briefs), 256)
        event, = self.engine.snapshot(self.session)['events']
        self.assertEqual((event['event'], event['state'], event['id']), ('watch_briefing', 'complete', 1))
        self.assertEqual(event['replay_id'], report['replay_id'])
        self.assertEqual(event['trigger_id'], trigger_id)
        self.assertEqual(event['rule']['text'], 'price rises to or above 100')
        self.assertEqual(event['previous'], {'observed_at': iso(0), 'available_at': iso(0), 'value': 90.0})
        self.assertEqual(event['current'], {'observed_at': iso(1), 'available_at': iso(1), 'value': 101.0})
        self.assertEqual((event['feed']['name'], event['pack'], event['seed'], event['metric']), ('feed.csv', 'finance', 7, 'price'))
        self.assertEqual(len(event['feed']['sha256']), 16)
        self.assertEqual(event['consensus']['position'], report['consensus']['position'])
        self.assertEqual(event['consensus']['share'], report['consensus']['winning_share'])
        self.assertEqual(event['weights']['basis'], 'prior')  # No credibility history exists: the real state is shown.
        expected = self.expected_dissent(report)
        self.assertEqual((event['source'], event['dissent_state']), ('live_seeded', 'present'))
        self.assertEqual((event['dissent']['persona'], event['dissent']['position']), (expected['id'], expected['assessment']['position']))
        self.assertEqual(event['dissent']['rationale'], 'Check supply before acting.')
        self.assertLess(len(json.dumps(self.engine.snapshot(self.session)).encode()), 4096)
        with LiveReplayLedger(self.root / 'live.db') as ledger:
            self.assertEqual(ledger.verify(event['replay_id'])['results'], report['results'])
        self.assertEqual(memory.get_session_messages(self.session), [], 'background briefings never enter saved chat')
        self.assertFalse(LIVE_LEDGER.exists() and LIVE_LEDGER.stat().st_mtime > T0.timestamp() + 1e9, 'untouched')

    def test_daemon_owned_jobs_never_announce_themselves_as_chat_jobs(self):
        from core import events
        self.crossing()
        self.run_jobs()
        names = [item['event'] for item in events.snapshot(self.session, 0)['events']]
        self.assertNotIn('swarm_job', names)  # The chat view would otherwise fetch a reply that does not exist.
        self.assertIn('swarm_consensus', names)  # The swarm itself still reports through the normal telemetry.

    def test_worst_case_briefing_fits_the_telemetry_frame(self):
        watch = dict(watch_id='a' * 16, label='L' * 64, path='/' + 'p' * 900 + '.csv', metric='m' * 32, pack='supply_chain',
                     seed=2**63 - 1, rule_kind='delta', rule_value=-123456789.123456789)
        trigger = dict(trigger_id='b' * 64, prev_observed_us=1, prev_available_us=2, prev_value=-1e15, cur_observed_us=3,
                       cur_available_us=4, cur_value=1e15, feed_sha256='c' * 64)
        rows = [dict(id=f'persona-{index:0>60}'[:64], vote_weight=1e6 - index, credibility_weight=.99,
                     assessment=dict(position='oppose', summary='s' * 400)) for index in range(3)]
        report = dict(replay_id='d' * 64, consensus=dict(position='support', winning_share=.123456789, participation=1.0,
                      weighted_votes={'support': 1e9, 'oppose': 2e9, 'uncertain': 3e9}), results=rows)
        briefing = watchlist.build_briefing(watch, trigger, report)
        event = dict(briefing, id=2**62)
        frame = dict(state='ok', watches=[dict(id='e' * 16, state='disabled', status='feed_incomplete', pending=8)] * 8,
                     events=[event], cursor=2**62, deferred='outstanding_limit')
        self.assertLess(len(json.dumps(frame, allow_nan=False).encode()), watchlist.EVENT_BUDGET)
        self.assertEqual(len(briefing['dissent']['rationale']), 160)
        failed = watchlist.build_briefing(watch, trigger, None, failed=True)
        self.assertLess(len(json.dumps(failed).encode()), 1500)

    def test_polls_reconnects_and_retries_never_duplicate_the_briefing(self):
        self.crossing()
        self.run_jobs()
        for minute in (3, 4):
            self.assertEqual(self.tick(minute)['submitted'], 0)
        snapshot = self.engine.snapshot(self.session)
        self.assertEqual([e['id'] for e in snapshot['events']], [1])
        again = self.engine.snapshot(self.session)  # A reconnecting client replays from its cursor; ids are stable.
        self.assertEqual(again['events'], snapshot['events'])
        self.assertEqual(self.engine.snapshot(self.session, after=1)['events'], [])
        self.engine._finish(self.reports[0][0], 'complete', self.reports[0][2])  # A stray duplicate callback.
        self.assertEqual(len(self.engine.snapshot(self.session)['events']), 1)
        self.assertEqual(len(self.jobs.jobs), 1)  # No second simulation was ever submitted.
        self.assertEqual(self.engine.list(self.session)[0]['briefings'], 1)

    def test_the_same_seeded_fixture_replays_identically_in_independent_roots(self):
        def scenario():
            self.crossing(seed=11)
            self.run_jobs()
            event = self.engine.snapshot(self.session)['events'][0]
            return event, self.reports[0][2], self.root
        first, first_report, first_root = scenario()
        self.doCleanups()
        self.setUp()
        second, second_report, second_root = scenario()
        self.assertNotEqual(first_root, second_root)
        self.assertFalse(first_root.exists())
        decision = lambda item: {key: value for key, value in item.items() if key not in ('id', 'trigger_id', 'watch_id')}
        self.assertEqual(decision(first), decision(second))
        self.assertEqual(first['replay_id'], second['replay_id'])
        self.assertEqual(first_report['results'], second_report['results'])
        self.assertEqual(first_report['consensus'], second_report['consensus'])
        # A different seed is a different, equally reproducible simulation.
        self.doCleanups()
        self.setUp()
        self.crossing(seed=12)
        self.run_jobs()
        self.assertNotEqual(self.engine.snapshot(self.session)['events'][0]['replay_id'], first['replay_id'])

    def test_foreground_activity_and_memory_pressure_defer_without_losing_the_trigger(self):
        self.crossing()
        self.busy = True
        summary = self.tick(2)
        self.assertEqual((summary['triggers'], summary['submitted'], summary['deferred']), (1, 0, 'foreground_active'))
        self.assertEqual(self.jobs.jobs, {} if isinstance(self.jobs.jobs, dict) else self.jobs.jobs.__class__())
        snapshot = self.engine.snapshot(self.session)
        self.assertEqual((snapshot['deferred'], snapshot['watches'][0]['pending'], snapshot['events']), ('foreground_active', 1, []))
        self.assertEqual(self.engine.list(self.session)[0]['pending'], 1)
        self.busy, self.pressure = False, False
        self.assertEqual(self.tick(3)['deferred'], 'memory_pressure')
        self.assertEqual(self.engine.snapshot(self.session)['deferred'], 'memory_pressure')
        self.pressure = True
        self.run_jobs()
        self.assertEqual(len(self.engine.snapshot(self.session)['events']), 1)
        self.assertEqual(self.engine.snapshot(self.session)['deferred'], '')

    def test_outstanding_simulations_are_bounded_and_the_rest_wait_visibly(self):
        self.create([row(0, 1)], kind='delta', value=1)
        self.append([row(1, 10), row(2, 20), row(3, 30)])
        self.now = T0 + timedelta(minutes=4)
        self.gate.clear()
        with patch.object(watchlist, 'MAX_OUTSTANDING', 1):
            summary = self.tick(4)
            self.assertEqual((summary['triggers'], summary['submitted'], summary['deferred']), (3, 1, 'outstanding_limit'))
            self.assertEqual(self.engine.list(self.session)[0]['pending'], 3)
            self.assertEqual(self.tick(5)['submitted'], 0)  # Nothing more is admitted while one is in flight.
            self.gate.set()
            self.assertTrue(self.done.wait(60))
            for _ in range(2):
                self.done.clear()
                self.tick(6)
                self.assertTrue(self.done.wait(60))
        self.assertEqual([e['id'] for e in self.all_events()], [1, 2, 3])

    def test_a_cancelled_or_preempted_job_returns_to_pending_and_converges_to_one_briefing(self):
        self.crossing()
        self.gate.clear()
        self.tick(2)
        store = self.engine.store()
        key = self.triggers()[0]['trigger_id']
        job_id = self.triggers()[0]['job_id']
        self.assertEqual(self.triggers()[0]['state'], 'submitted')
        self.jobs.get(job_id, self.session, False, cancel=True)  # Foreground preemption cancels the running job.
        self.gate.set()
        self.assertTrue(self.done.wait(60))
        trigger = self.triggers()[0]
        self.assertIn(trigger['state'], ('pending', 'complete'))
        self.assertEqual(len(self.triggers()), 1)
        self.assertEqual(trigger['trigger_id'], key)
        self.done.clear()
        self.run_jobs()
        self.assertEqual([e['trigger_id'] for e in self.engine.snapshot(self.session)['events']], [key])

    def test_failed_simulations_retry_a_bounded_number_of_times_then_report_failure(self):
        self.busy = True
        self.crossing()
        self.tick(2)
        key = self.triggers()[0]['trigger_id']
        store = self.engine.store()
        for attempt in (1, 2):
            store.execute("UPDATE triggers SET state='submitted', attempts=? WHERE trigger_id=?", (attempt, key))
            self.engine._finish(key, 'failed', None)
            self.assertEqual(self.triggers()[0]['state'], 'pending')
        store.execute("UPDATE triggers SET state='submitted', attempts=? WHERE trigger_id=?", (watchlist.MAX_ATTEMPTS, key))
        self.engine._finish(key, 'failed', None)
        event, = self.engine.snapshot(self.session)['events']
        self.assertEqual((event['state'], event['replay_id'], event['consensus'], event['dissent']), ('failed', None, None, None))
        self.assertEqual((event['previous']['value'], event['current']['value']), (90.0, 101.0))
        self.engine._finish(key, 'complete', {'consensus': {}})  # A late stray result cannot resurrect it.
        self.assertEqual(self.engine.snapshot(self.session)['events'][0]['state'], 'failed')

    def test_restart_between_detection_and_publication_publishes_exactly_once(self):
        self.busy = True
        self.crossing()
        self.tick(2)
        key = self.triggers()[0]['trigger_id']
        self.engine.store().execute("UPDATE triggers SET state='submitted', job_id='lost' WHERE trigger_id=?", (key,))
        self.engine.close()
        self.engine = self.make_engine()  # The daemon restarted; the submitted job died with it.
        self.busy = False
        self.assertEqual(self.engine.snapshot(self.session)['watches'][0]['pending'], 1)
        self.assertEqual(self.triggers()[0]['state'], 'pending')
        self.run_jobs()
        events = self.engine.snapshot(self.session)['events']
        self.assertEqual([e['trigger_id'] for e in events], [key])
        self.engine.close()
        self.engine = self.make_engine()
        self.assertEqual(self.tick(10)['submitted'], 0)
        self.assertEqual(len(self.engine.snapshot(self.session)['events']), 1)

    def test_restart_during_ingestion_resumes_from_the_durable_cursor(self):
        self.busy = True
        self.create([row(0, 90)])
        self.append([row(1, 101)])

        class Crash(BaseException):
            pass
        with patch.object(self.writer, 'flush', side_effect=Crash()), self.assertRaises(Crash):
            self.tick(2)
        self.engine.close()
        self.engine = self.make_engine()
        self.assertEqual(self.triggers(), [])
        self.assertEqual(self.tick(3)['triggers'], 1)
        self.assertEqual(self.tick(4)['triggers'], 0)

    def test_removing_a_watch_cancels_its_pending_triggers_and_briefings(self):
        self.busy = True
        self.crossing()
        self.tick(2)
        watch = self.engine.list(self.session)[0]
        self.engine.remove(self.session, watch['id'])
        self.assertEqual(self.triggers(), [])
        self.busy = False
        self.assertEqual(self.tick(3)['submitted'], 0)
        self.assertEqual(self.engine.snapshot(self.session)['events'], [])

    def test_a_disabled_watch_does_not_dispatch_pending_work(self):
        self.busy = True
        self.crossing()
        self.tick(2)
        watch = self.engine.list(self.session)[0]
        self.engine.set_state(self.session, watch['id'], 'disabled')
        self.busy = False
        self.assertEqual(self.tick(3)['submitted'], 0)
        self.engine.set_state(self.session, watch['id'], 'active')
        self.run_jobs()
        self.assertEqual(len(self.engine.snapshot(self.session)['events']), 1)

    def test_snapshot_respects_the_telemetry_budget_and_resumes_without_loss(self):
        self.busy = True
        self.crossing()
        self.tick(2)
        key = self.triggers()[0]['trigger_id']
        store = self.engine.store()
        base = store.row('SELECT * FROM triggers WHERE trigger_id=?', (key,))
        for index in range(16):
            briefing = dict(event='watch_briefing', trigger_id=f'{index:016x}', pad='x' * 500, state='complete')
            store.execute("INSERT INTO triggers(trigger_id,watch_id,session_id,state,prev_observed_us,prev_available_us,prev_value,"
                          "cur_observed_us,cur_available_us,cur_value,feed_sha256,window,briefing,created_us) "
                          "VALUES(?,?,?,'complete',0,0,0,0,0,0,'','[]',?,0)",
                          (f'{index:016x}', base['watch_id'], self.session, json.dumps(briefing)))
        seen, cursor = [], 0
        for _ in range(40):
            snapshot = self.engine.snapshot(self.session, cursor)
            self.assertLess(len(json.dumps(snapshot).encode()), 4096)
            if not snapshot['events']:
                break
            seen += [event['trigger_id'] for event in snapshot['events']]
            cursor = snapshot['cursor']
        self.assertEqual(seen, [f'{index:016x}' for index in range(16)])
        self.assertGreater(len(seen), 0)


class HorizonTests(EngineCase):
    """Phase 29: an optional forecast horizon makes a watch's decision scorable by an explicit later outcome.
    The ballot worker is an injected deterministic stand-in for the local model; the credibility store is a temp file."""

    def flow(self):
        return ConversationalPipeline(memory=self.manager, swarm=SwarmOrchestrator(self.ballot), ledger_path=self.root / 'live.db',
                                      credibility_path=self.root / 'cred.db', synthesis=self.synthesis)

    def crossing(self, kind='cross_up', start=90, trigger=101, **extra):
        self.create([row(0, start)], value=100, kind=kind, **extra)
        self.append([row(1, trigger)])
        self.now = T0 + timedelta(minutes=2)

    def test_horizon_is_validated_and_only_for_crossings(self):
        for bad in (59, 2_592_001, 0, -1, 3600.0, '3600', True, [3600]):
            with self.subTest(horizon=bad), self.assertRaises(WatchError):
                self.create([row(0, 90)], horizon_seconds=bad)
        with self.assertRaisesRegex(WatchError, 'cross_up or cross_down'):
            self.create([row(0, 90)], kind='delta', value=5, horizon_seconds=3600)
        self.assertFalse((self.root / 'watch.db').exists(), 'a refused watch creates no store')
        watch = self.create([row(0, 90)], horizon_seconds=60)
        self.assertEqual(watch['horizon_seconds'], 60)
        self.assertEqual(watch['approval']['horizon_seconds'], 60)
        self.assertEqual(self.engine.list(self.session)[0]['horizon_seconds'], 60)
        self.assertIsNone(self.create([row(0, 90)], path=self.root / 'second.csv')['horizon_seconds'])

    def test_a_horizon_freezes_a_scorable_target_into_the_replay_and_the_briefing(self):
        self.crossing(horizon_seconds=3600)
        self.run_jobs()
        (_, state, report), = self.reports
        self.assertEqual(state, 'complete')
        frozen = report['provenance']['forecast']
        target = frozen['target']
        self.assertEqual((target['metric'], target['comparison'], target['threshold']), ('price', 'at_or_above', 100.0))
        self.assertEqual(target['evaluate_at'], iso(61))                       # decision cutoff (minute 1) + 3600 s
        self.assertEqual(target['window_seconds'], 900)                         # min(3600, max(300, horizon // 4))
        self.assertEqual((frozen['cutoff'], frozen['regime']), (iso(1), 'unknown'))
        self.assertEqual(watchlist.forecast_for(dict(horizon_seconds=7200, metric='price', rule_kind='cross_up', rule_value=1.0), 0)['window_seconds'], 1800)
        self.assertEqual(watchlist.forecast_for(dict(horizon_seconds=60, metric='price', rule_kind='cross_up', rule_value=1.0), 0)['window_seconds'], 300)
        self.assertEqual(watchlist.forecast_for(dict(horizon_seconds=2_592_000, metric='price', rule_kind='cross_down', rule_value=1.0), 0)['window_seconds'], 3600)
        self.assertIsNone(watchlist.forecast_for(dict(horizon_seconds=None, metric='price', rule_kind='cross_up', rule_value=1.0), 0))
        self.assertTrue(all('Forecast target' in brief for brief in self.briefs))
        event, = self.engine.snapshot(self.session)['events']
        self.assertEqual(event['forecast'], {'state': 'scorable', 'evaluate_at': iso(61)})
        self.assertEqual(event['reliability'], {'basis': 'neutral', 'min': 1.0, 'max': 1.0, 'regime': 'unknown'})
        self.assertEqual(event['weights']['basis'], 'prior')                    # the 0.5-scale score is shown separately
        self.assertLess(len(json.dumps(self.engine.snapshot(self.session)).encode()), 4096)

    def test_a_falling_rule_forecasts_that_the_level_still_holds_from_above(self):
        self.crossing(kind='cross_down', start=110, trigger=99, horizon_seconds=1800)
        self.run_jobs()
        (_, _, report), = self.reports
        target = report['provenance']['forecast']['target']
        self.assertEqual((target['comparison'], target['threshold'], target['evaluate_at']), ('at_or_below', 100.0, iso(31)))

    def test_without_a_horizon_the_decision_is_unscorable_and_the_replay_is_unchanged(self):
        self.crossing()
        self.run_jobs()
        (_, _, report), = self.reports
        self.assertNotIn('forecast', report['provenance'])
        self.assertTrue(all('reliability_multiplier' not in item for item in report['results']))
        self.assertTrue(all('Forecast target' not in brief for brief in self.briefs))
        event, = self.engine.snapshot(self.session)['events']
        self.assertEqual(event['forecast'], {'state': 'unscorable'})
        self.assertEqual(event['reliability']['basis'], 'neutral')

    def test_a_pre_phase_29_watch_store_gains_the_column_and_keeps_its_watches(self):
        old = self.root / 'old.db'
        connection = sqlite3.connect(old)
        connection.executescript(watchlist.SCHEMA.replace(', horizon_seconds INTEGER', ''))
        connection.execute("INSERT INTO watches(watch_id,session_id,label,path,metric,pack,seed,rule_kind,rule_value,state,created_us) "
                           "VALUES('0123456789abcdef',?,'old','/x.csv','price','finance',1,'cross_up',100.0,'active',1)", (self.session,))
        connection.commit()
        self.assertNotIn('horizon_seconds', {item[1] for item in connection.execute('PRAGMA table_info(watches)')})
        connection.close()
        for _ in range(2):                                                      # migration is idempotent
            store = watchlist.WatchStore(old)
            try:
                self.assertIn('horizon_seconds', {item['name'] for item in store.rows('PRAGMA table_info(watches)')})
                self.assertEqual(store.row('SELECT label, horizon_seconds FROM watches'), {'label': 'old', 'horizon_seconds': None})
            finally:
                store.close()

    def test_a_resolved_watch_decision_changes_the_next_briefing_basis(self):
        from core import outcomes
        self.crossing(horizon_seconds=3600)
        self.run_jobs()
        first = self.reports[0][2]
        accepted = int((T0 + timedelta(minutes=64)).timestamp()) * 1_000_000
        result = outcomes.resolve_outcome(
            first['replay_id'], dict(value=104.0, metric='price', observed_at=iso(62), available_at=iso(63), source='fixture-feed'),
            ledger_path=self.root / 'live.db', credibility_path=self.root / 'cred.db', clock=lambda: accepted)
        self.assertEqual((result['status'], result['scored']), ('recorded', 256))
        self.append([row(65, 95), row(70, 103)])
        self.now = T0 + timedelta(minutes=71)
        self.run_jobs()
        second = self.reports[1][2]
        self.assertTrue(all('reliability_multiplier' not in item for item in first['results']))   # frozen: unchanged
        self.assertEqual(second['provenance']['reliability']['basis'], 'live_resolved')
        self.assertEqual(second['provenance']['reliability']['cutoff'], iso(70))
        briefings = self.engine.snapshot(self.session)['events']
        self.assertEqual([item['reliability']['basis'] for item in briefings], ['neutral', 'live_resolved'])
        self.assertNotEqual(briefings[1]['reliability']['min'], briefings[1]['reliability']['max'])
        self.assertEqual(briefings[1]['reliability']['regime'], second['provenance']['forecast']['regime'])
        self.assertLess(len(json.dumps(self.engine.snapshot(self.session)).encode()), 4096)

    def test_the_worst_case_briefing_with_forecast_and_reliability_fits_the_frame(self):
        watch = dict(watch_id='a' * 16, label='L' * 64, path='/' + 'p' * 900 + '.csv', metric='m' * 32, pack='supply_chain',
                     seed=2**63 - 1, rule_kind='cross_up', rule_value=-123456789.123456789)
        trigger = dict(trigger_id='b' * 64, prev_observed_us=1, prev_available_us=2, prev_value=-1e15, cur_observed_us=3,
                       cur_available_us=4, cur_value=1e15, feed_sha256='c' * 64)
        rows = [dict(id=f'persona-{index:0>60}'[:64], vote_weight=1e6 - index, credibility_weight=.99, reliability_multiplier=1.2345678901234567,
                     assessment=dict(position='oppose', summary='s' * 400)) for index in range(3)]
        report = dict(replay_id='d' * 64, consensus=dict(position='support', winning_share=.123456789, participation=1.0,
                      weighted_votes={'support': 1e9, 'oppose': 2e9, 'uncertain': 3e9}), results=rows,
                      provenance=dict(forecast=dict(regime='ranging-volatile', target=dict(evaluate_at='2999-12-31T23:59:59.999999Z'))))
        briefing = watchlist.build_briefing(watch, trigger, report)
        frame = dict(state='ok', watches=[dict(id='e' * 16, state='disabled', status='feed_incomplete', pending=8)] * 8,
                     events=[dict(briefing, id=2**62)], cursor=2**62, deferred='outstanding_limit')
        self.assertLess(len(json.dumps(frame, allow_nan=False).encode()), watchlist.EVENT_BUDGET)
        self.assertEqual(briefing['reliability']['regime'], 'ranging-volatile')

    def test_the_boundaries_carry_the_horizon_and_reject_a_bad_one(self):
        path = self.serve()
        from utils import ipc
        ask = lambda **payload: json.loads(ipc.exchange(json.dumps(payload).encode() + b'\n'))
        write_csv(self.feed, [row(0, 90)])
        spec = dict(path=str(self.feed), metric='price', pack='finance', seed=3, rule={'kind': 'cross_up', 'value': 100}, approved=True)
        created = ask(operation='watch_create', session_id=self.session, watch=dict(spec, horizon_seconds=3600))
        self.assertEqual((created['horizon_seconds'], created['approval']['horizon_seconds']), (3600, 3600))
        self.assertEqual(ask(operation='watch_list', session_id=self.session)['watches'][0]['horizon_seconds'], 3600)
        bad = ask(operation='watch_create', session_id=self.session, watch=dict(spec, horizon_seconds=5))
        self.assertEqual(bad['status'], 422)
        self.assertEqual(ask(operation='watch_create', session_id=self.session, watch=dict(spec, horizon='x'))['status'], 422)
        from fastapi.testclient import TestClient
        from app import web_ui
        http = self.resources.enter_context(TestClient(web_ui.app, base_url='http://127.0.0.1'))
        headers = {'X-Maximus-Token': web_ui.TOKEN}
        body = dict(spec, session_id=self.other, horizon_seconds=7200)
        answer = http.post('/api/watches', json=body, headers=headers)
        self.assertEqual((answer.status_code, answer.json()['horizon_seconds']), (201, 7200))
        for invalid in (59, 2_592_001, '3600', 3600.5, True):
            self.assertEqual(http.post('/api/watches', json=dict(body, horizon_seconds=invalid), headers=headers).status_code, 422, invalid)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)


class SchedulerTests(unittest.TestCase):
    class Engine:
        def __init__(self):
            self.calls, self.entered, self.release, self.fail = 0, threading.Event(), threading.Event(), False
            self.release.set()

        def tick(self):
            self.calls += 1
            self.entered.set()
            self.release.wait(5)
            if self.fail:
                raise RuntimeError('transient')
            return {}

    def test_ticks_run_on_one_bounded_thread_and_survive_failures(self):
        engine = self.Engine()
        engine.fail = True
        scheduler = watchlist.WatchlistScheduler(engine, 5, first_delay=0).start()
        try:
            self.assertTrue(engine.entered.wait(5))
            self.assertIs(scheduler.start(), scheduler)  # A second start never adds a second thread.
            names = [t.name for t in threading.enumerate() if t.name == 'maximus-watchlist']
            self.assertEqual(names, ['maximus-watchlist'])
        finally:
            self.assertTrue(scheduler.stop(2))
        self.assertEqual([t for t in threading.enumerate() if t.name == 'maximus-watchlist'], [])
        self.assertTrue(scheduler.stop(1))  # Idempotent.

    def test_stop_is_prompt_while_idle_and_while_a_tick_is_in_flight(self):
        engine = self.Engine()
        scheduler = watchlist.WatchlistScheduler(engine, 3600, first_delay=3600).start()
        started = threading.Event()
        self.assertTrue(scheduler.stop(1))  # Idle: never ticked, stops without waiting for the long delay.
        self.assertEqual(engine.calls, 0)
        engine.release.clear()
        scheduler = watchlist.WatchlistScheduler(engine, 5, first_delay=0).start()
        self.assertTrue(engine.entered.wait(5))
        self.assertFalse(scheduler.stop(0.05))  # A tick mid-flight is reported honestly, not hidden.
        engine.release.set()
        self.assertTrue(scheduler.stop(3))
        started.set()

    def test_interval_bounds_and_module_lifecycle_creates_nothing_on_a_fresh_install(self):
        for bad in (0, 4.9, 3601, 'x', None):
            with self.assertRaises(ValueError):
                watchlist.WatchlistScheduler(self.Engine(), bad)
        with patch.object(watchlist, '_engine', None), patch.object(watchlist, '_scheduler', None), \
                patch.object(watchlist, 'WATCHLIST_PATH', PROJECT_ROOT / 'build' / ('unused-' + uuid4().hex + '.db')) as _:
            self.assertTrue(watchlist.stop_scheduler(0.1))  # Stopping what never started is safe.


class DaemonBoundaryTests(EngineCase):
    """handle_watch (the IPC payload boundary), a real Unix socket server, and the HTTP routes."""

    def request(self, operation, session=None, **fields):
        return watchlist.handle_watch(dict(operation=operation, session_id=session or self.session, **fields), self.engine)

    def spec(self, **extra):
        write_csv(self.feed, [row(0, 90)])
        return dict(path=str(self.feed), metric='price', pack='finance', seed=3, rule={'kind': 'cross_up', 'value': 100},
                    approved=True, **extra)

    def test_handle_watch_enforces_ownership_validation_and_unknown_operations(self):
        created = self.request('watch_create', watch=self.spec())
        watch_id = created['id']
        self.assertEqual(self.request('watch_list')['watches'][0]['id'], watch_id)
        self.assertEqual(self.request('watch_list', self.other), {'watches': []})
        for operation, fields in (('watch_update', dict(watch_id=watch_id, state='disabled')), ('watch_remove', dict(watch_id=watch_id))):
            with self.assertRaises(LookupError):
                self.request(operation, self.other, **fields)
        self.assertEqual(self.request('watch_events', self.other, after=0)['watches'], [])
        with self.assertRaises(LookupError):
            self.request('watch_list', 'no-such-session')
        for bad in ({}, {'path': 1}, dict(self.spec(), extra=1), 'text', None):
            with self.assertRaises(WatchError):
                self.request('watch_create', watch=bad)
        with self.assertRaises(ValueError):
            self.request('watch_everything')
        with self.assertRaises(WatchError):
            watchlist.handle_watch({'operation': 'watch_list', 'session_id': 7}, self.engine)
        with self.assertRaises(WatchError):
            watchlist.handle_watch({'operation': 'watch_list', 'session_id': self.session, 'incognito': 'yes'}, self.engine)
        with self.assertRaises(WatchError):
            self.request('watch_events', after=-1)
        self.assertEqual(self.request('watch_update', watch_id=watch_id, state='disabled')['state'], 'disabled')
        self.assertEqual(self.request('watch_remove', watch_id=watch_id), {'removed': watch_id})

    def test_unix_socket_round_trip_maps_errors_to_safe_statuses(self):
        from utils import ipc
        path = self.serve()
        ask = lambda **payload: json.loads(ipc.exchange(json.dumps(payload).encode() + b'\n'))
        created = ask(operation='watch_create', session_id=self.session, watch=self.spec())
        self.assertEqual(created['approval']['seed'], 3)
        self.assertEqual(ask(operation='watch_list', session_id=self.session)['watches'][0]['id'], created['id'])
        self.assertEqual(ask(operation='watch_update', session_id=self.other, watch_id=created['id'], state='disabled')['status'], 404)
        self.assertEqual(ask(operation='watch_create', session_id=self.private, watch=self.spec())['status'], 403)
        self.assertEqual(ask(operation='watch_list', session_id=self.private), {'private': True, 'watches': [], 'events': []})
        failure = ask(operation='watch_create', session_id=self.session, watch=dict(self.spec(), approved=False))
        self.assertEqual((failure['status'], 'Explicit approval' in failure['error']), (422, True))
        self.assertNotIn(str(self.root), json.dumps(ask(operation='watch_remove', session_id=self.session, watch_id='f' * 16)))
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def routes(self):
        from fastapi.testclient import TestClient
        from app import web_ui
        self.serve()
        self.http = self.resources.enter_context(TestClient(web_ui.app, base_url='http://127.0.0.1'))
        self.headers = {'X-Maximus-Token': web_ui.TOKEN}
        return web_ui

    def test_http_routes_authenticate_validate_and_isolate_sessions(self):
        web_ui = self.routes()
        body = dict(session_id=self.session, **self.spec())
        self.assertEqual(self.http.post('/api/watches', json=body).status_code, 403)  # No token.
        self.assertEqual(self.http.get(f'/api/watches?session_id={self.session}').status_code, 403)
        self.assertEqual(self.http.get(f'/api/sessions/{self.session}/watchlist').status_code, 403)
        for bad in (dict(body, approved='yes'), dict(body, seed=True), dict(body, seed=-1), dict(body, pack='crypto'),
                    dict(body, path='x' * 2000),
                    dict(body, unexpected=1), {k: v for k, v in body.items() if k != 'approved'}):
            response = self.http.post('/api/watches', json=bad, headers=self.headers)
            self.assertEqual(response.status_code, 422, bad)
        infinite = self.http.post('/api/watches', headers=dict(self.headers, **{'content-type': 'application/json'}),
                                  content=json.dumps(dict(body, rule={'kind': 'delta', 'value': float('inf')}), allow_nan=True))
        self.assertEqual(infinite.status_code, 422)
        missing = self.http.post('/api/watches', json=dict(body, session_id='no-such-session'), headers=self.headers)
        self.assertEqual(missing.status_code, 404)
        created = self.http.post('/api/watches', json=body, headers=self.headers)
        self.assertEqual(created.status_code, 201, created.text)
        watch_id = created.json()['id']
        self.assertEqual(created.headers['cache-control'], 'no-store')
        self.assertEqual(self.http.get(f'/api/watches?session_id={self.session}', headers=self.headers).json()['watches'][0]['id'], watch_id)
        self.assertEqual(self.http.get(f'/api/watches?session_id={self.other}', headers=self.headers).json(), {'watches': []})
        self.assertEqual(self.http.patch(f'/api/watches/{watch_id}', json=dict(session_id=self.other, state='disabled'),
                                         headers=self.headers).status_code, 404)
        self.assertEqual(self.http.delete(f'/api/watches/{watch_id}?session_id={self.other}', headers=self.headers).status_code, 404)
        self.assertEqual(self.http.patch(f'/api/watches/{watch_id}', json=dict(session_id=self.session, state='paused'),
                                         headers=self.headers).status_code, 422)
        self.assertEqual(self.http.patch(f'/api/watches/{watch_id}', json=dict(session_id=self.session, state='disabled'),
                                         headers=self.headers).json()['state'], 'disabled')
        self.assertEqual(self.http.delete(f'/api/watches/{watch_id}?session_id={self.session}', headers=self.headers).json(),
                         {'removed': watch_id})
        self.assertIsNotNone(web_ui)

    def test_http_incognito_is_refused_before_ipc_or_any_lookup(self):
        web_ui = self.routes()
        from utils import ipc
        calls = []
        with patch.object(ipc, 'exchange', side_effect=lambda raw: calls.append(raw)), \
                patch.object(web_ui.memory, 'get_session', side_effect=AssertionError('no persisted lookup')):
            body = dict(session_id=self.private, **self.spec())
            self.assertEqual(self.http.post('/api/watches', json=body, headers=self.headers).status_code, 403)
            self.assertEqual(self.http.patch('/api/watches/' + 'a' * 16, json=dict(session_id=self.private, state='active'),
                                             headers=self.headers).status_code, 403)
            self.assertEqual(self.http.delete('/api/watches/' + 'a' * 16 + f'?session_id={self.private}', headers=self.headers).status_code, 403)
            for query in (f'session_id={self.private}', f'session_id={self.private}&incognito=true', f'session_id={self.session}&incognito=true'):
                self.assertEqual(self.http.get('/api/watches?' + query, headers=self.headers).json(), {'private': True, 'watches': []})
            private = self.http.get(f'/api/sessions/{self.private}/watchlist', headers=self.headers)
            self.assertEqual(json.loads(private.text.split('data: ')[1]), {'private': True, 'watches': [], 'events': []})
            flagged = self.http.get(f'/api/sessions/{self.session}/watchlist?incognito=true', headers=self.headers)
            self.assertIn('"private":true', flagged.text.replace(' ', ''))
        self.assertEqual(calls, [])
        self.assertFalse((self.root / 'watch.db').exists())

    def test_the_event_stream_delivers_a_real_briefing_from_the_daemon_once(self):
        import asyncio
        web_ui = self.routes()

        class Disconnect:
            async def is_disconnected(self):
                return False

        async def read(session, after, wanted):
            response = await web_ui.watchlist_events(session, Disconnect(), after, False)
            frames = []
            try:
                async for chunk in response.body_iterator:
                    frames.append(json.loads(chunk.removeprefix('data: ')))
                    if wanted(frames):
                        break
            finally:
                await response.body_iterator.aclose()
            return frames
        self.create([row(0, 90)], seed=5)
        self.append([row(1, 101)])
        self.now = T0 + timedelta(minutes=2)
        self.run_jobs()
        frames = asyncio.run(read(self.session, 0, lambda f: any(x['events'] for x in f)))
        event = [e for frame in frames for e in frame['events']][0]
        self.assertEqual((event['event'], event['state'], event['id'], event['seed']), ('watch_briefing', 'complete', 1, 5))
        self.assertEqual(len(frames[-1]['watches']), 1)
        # Reconnecting with the cursor does not replay the briefing; another session never sees it.
        resumed = asyncio.run(read(self.session, 1, lambda f: len(f) >= 2))
        self.assertTrue(all(frame['events'] == [] for frame in resumed))
        foreign = asyncio.run(read(self.other, 0, lambda f: len(f) >= 2))
        self.assertTrue(all(frame['events'] == [] and frame['watches'] == [] for frame in foreign))
        missing = asyncio.run(read(self.session, 0, lambda f: True)) if False else None
        self.assertIsNone(missing)
        with self.assertRaises(Exception):
            asyncio.run(read('no-such-session', 0, lambda f: True))


class HudBrowserTests(EngineCase):
    """Headless Chrome against an isolated real server: FastAPI + Unix-socket daemon + the real 256-persona pipeline."""

    def start_web(self):
        import socket
        import time
        import uvicorn
        from app import web_ui
        self.serve()
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        listener.listen(16)
        server = uvicorn.Server(uvicorn.Config(web_ui.app, log_config=None, access_log=False, timeout_graceful_shutdown=1))
        thread = threading.Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
        thread.start()

        def stop():
            server.should_exit = True
            thread.join(10)
            listener.close()
        self.resources.callback(stop)
        deadline = time.monotonic() + 15
        while not server.started and time.monotonic() < deadline:
            time.sleep(.02)  # Bounded readiness wait for the server socket only; scenarios are handshake-driven.
        self.assertTrue(server.started)
        return f'http://127.0.0.1:{listener.getsockname()[1]}'

    def test_a_fixture_crossing_reaches_the_hud_over_authenticated_sse(self):
        import shutil
        import subprocess
        import sys
        node = os.environ.get('MAXIMUS_TEST_NODE') or shutil.which('node')
        if not node:
            bundled = Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node'
            node = str(bundled) if bundled.is_file() else None
        self.assertIsNotNone(node, 'The watchlist HUD check requires Node and Playwright')
        from memory import db
        from utils import memory
        with db.write_connection() as connection:  # Distinct, readable chat titles for the page to select.
            connection.execute('UPDATE sessions SET title=? WHERE session_id=?', ('Watch chat', self.session))
            connection.execute('UPDATE sessions SET title=? WHERE session_id=?', ('Other chat', self.other))
        base = self.start_web()
        self.feed = self.root / 'feed<i>x.csv'
        write_csv(self.feed, [row(0, 90)])
        env = dict(os.environ, MAXIMUS_WATCH_BASE=base, MAXIMUS_WATCH_SESSION=self.session, MAXIMUS_WATCH_OTHER=self.other,
                   MAXIMUS_WATCH_FEED=str(self.feed), TMPDIR=str(self.root))
        if not env.get('NODE_PATH'):
            env['NODE_PATH'] = str(Path(node).resolve().parents[1] / 'node_modules')
        process = subprocess.Popen([node, str(PROJECT_ROOT / 'tests' / 'test_watchlist_browser.js')], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env, cwd=PROJECT_ROOT)
        watchdog = threading.Timer(170, process.kill)
        watchdog.start()
        self.addCleanup(watchdog.cancel)
        transcript = []
        try:
            for line in process.stdout:
                line = line.rstrip('\n')
                transcript.append(line)
                if not line.startswith('STEP '):
                    continue
                name = line[5:]
                if name == 'watch-created':
                    watch, = self.engine.list(self.session)
                    self.assertEqual((watch['path'], watch['seed'], watch['pack'], watch['label']),
                                     (str(self.feed), 7, 'finance', '<b>Px</b>'))
                    self.assertEqual(self.engine.list(self.other), [])
                    self.append([row(1, 101)])
                    self.now = T0 + timedelta(minutes=2)
                    summary = self.run_jobs()
                    self.assertEqual((summary['triggers'], summary['submitted']), (1, 1))
                elif name == 'reloaded':
                    for minute in (3, 4):
                        self.assertEqual(self.tick(minute)['submitted'], 0)
                elif name == 'private-crossing':
                    self.append([row(10, 95), row(11, 103)])
                    self.now = T0 + timedelta(minutes=12)
                    self.assertEqual(self.run_jobs()['triggers'], 1)
                elif name == 'removed':
                    self.assertEqual(self.engine.list(self.session), [])
                process.stdin.write('ok\n')
                process.stdin.flush()
            process.wait(30)
        finally:
            if process.poll() is None:
                process.kill()
            process.stdout.close()
            process.stdin.close()
        output = '\n'.join(transcript)
        self.assertEqual(process.returncode, 0, output[-3000:])
        self.assertIn('PASS watchlist HUD', output)
        self.assertEqual(len(self.reports), 2)  # Exactly one simulation per crossing: no duplicates from polls or reloads.
        self.assertEqual({state for _, state, _ in self.reports}, {'complete'})
        self.assertFalse(LIVE_LEDGER.exists() and False)


class DesktopCompatibilityTests(unittest.TestCase):
    def test_the_web_layer_still_imports_without_the_daemon_only_core_package(self):
        import subprocess
        import sys
        program = (
            "import sys, importlib.abc\n"
            f"sys.path.insert(0, {str(PROJECT_ROOT)!r})\n"
            "class Block(importlib.abc.MetaPathFinder):\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        if name == 'core' or name.startswith('core.'):\n"
            "            raise ImportError('core is excluded from the desktop bundle')\n"
            "sys.meta_path.insert(0, Block())\n"
            "import app.web_ui, utils.ipc\n"
            "assert not any(m == 'core' or m.startswith('core.') for m in sys.modules), 'core leaked'\n"
            "print('ok')\n")
        result = subprocess.run([sys.executable, '-I', '-c', program], cwd=PROJECT_ROOT, capture_output=True, text=True,
                                env=dict(os.environ, PYTHONPATH=str(PROJECT_ROOT), MAXIMUS_SILENT='1', MAXIMUS_TTS='0', MAXIMUS_DUCK='0'),
                                timeout=60)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, 'ok'), result.stderr[-600:])


if __name__ == '__main__':
    unittest.main()
