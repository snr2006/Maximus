"""Phase 31: per-request stream cancellation, probe evidence handling and native HUD verdicts.

Real loopback sockets stand in for Ollama, so a stalled peer, a half-sent chunk and a disconnect are
actual kernel events. Synchronisation uses events and accepted connections, never sleeps. No model,
speaker, microphone, GUI or particular power mode is needed.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

from core import hardware
from models import llm, runtime
from tests import isolation
from tests.probe_support import (HUD_CRITERIA, LogEvents, classify_hud, correlate_trial, memory_state,
                                 parse_power, percentile, power_state, stage_failures, summarize,
                                 window_validity)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def setUpModule():
    isolation.module_setup('phase31')


def tearDownModule():
    isolation.module_teardown('phase31')


def read_request(conn):
    """Read one HTTP request from the fixture peer; return its lower-cased headers and body."""
    conn.settimeout(2)
    data = b''
    while b'\r\n\r\n' not in data:
        chunk = conn.recv(65536)
        if not chunk:
            raise ConnectionError('client closed before sending a request')
        data += chunk
    head, body = data.split(b'\r\n\r\n', 1)
    headers = {}
    for line in head.split(b'\r\n')[1:]:
        key, _, value = line.decode().partition(':')
        headers[key.strip().lower()] = value.strip()
    while len(body) < int(headers.get('content-length', 0)):
        body += conn.recv(65536)
    return headers, json.loads(body or b'{}')


def peer_closed(conn, timeout=2):
    """True once the client side has shut the connection down (EOF or reset)."""
    conn.settimeout(timeout)
    try:
        while True:
            if not conn.recv(65536):
                return True
    except ConnectionResetError:
        return True
    except socket.timeout:
        return False


HEADERS = b'HTTP/1.1 200 OK\r\nContent-Type: application/x-ndjson\r\nConnection: close\r\n\r\n'


def chunk(text, done=False, **extra):
    return json.dumps({'message': {'role': 'assistant', 'content': text, **extra}, 'done': done}).encode() + b'\n'


class LoopbackCancellationTests(unittest.TestCase):
    """Every case drives a real loopback socket; the peer records what it observes."""

    def setUp(self):
        llm.clear_cancellation()
        self.addCleanup(llm.clear_cancellation)
        self.budget = hardware.MemoryBudget()
        self.budget.enabled = False
        self.listener = socket.socket()
        self.listener.bind(('127.0.0.1', 0))
        self.listener.listen(8)
        self.listener.settimeout(2)
        self.addCleanup(self.listener.close)
        url = f'http://127.0.0.1:{self.listener.getsockname()[1]}/api/chat'
        self.enterContext(patch.object(llm, 'MEMORY_BUDGET', self.budget))
        self.enterContext(patch.object(llm, 'effective_model', return_value='qwen2.5:14b'))
        self.enterContext(patch.object(llm, 'OLLAMA_URL', url))
        self.enterContext(patch.object(llm, '_revive_ollama', side_effect=AssertionError('no revive in tests')))
        self.releases = []
        original = hardware.AdmissionLease.release

        def counted(lease):
            effective = original(lease)
            if effective:
                self.releases.append(lease)
            return effective
        self.enterContext(patch.object(hardware.AdmissionLease, 'release', counted))
        self.pool = ThreadPoolExecutor(max_workers=4)
        self.addCleanup(self.pool.shutdown, wait=True)
        self.addCleanup(lambda: llm.request_cancellation(wait_seconds=1))

    def submit(self, on_text=None, tools=None, **options):
        return self.pool.submit(llm.query_ollama, [{'role': 'user', 'content': 'synthetic'}], tools, on_text, **options)

    @contextmanager
    def accepted(self):
        conn, _ = self.listener.accept()
        with conn:
            headers, body = read_request(conn)
            yield conn, headers['x-maximus-request-id'], body

    def assert_clean(self, *request_ids):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and (llm.is_generating() or self.budget.active):
            time.sleep(.001)
        self.assertFalse(llm.is_generating())
        self.assertEqual(self.budget.active, 0)
        with llm._chat_lock:
            for request_id in request_ids:
                self.assertNotIn(request_id, llm._requests)
            self.assertFalse([key for key, value in llm._chat_sockets.items() if value[1] in request_ids])

    def test_cancel_during_header_wait_unblocks_worker_and_peer_sees_disconnect(self):
        future = self.submit()
        with self.accepted() as (conn, request_id, body):
            self.assertTrue(body['stream'])
            self.assertEqual(self.budget.active, 1)
            started = time.monotonic()
            self.assertTrue(llm.cancel_request(request_id))
            self.assertTrue(peer_closed(conn))
            with self.assertRaises(llm.GenerationCancelled):
                future.result(2)
            self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual(len(self.releases), 1)
        self.assert_clean(request_id)

    def test_cancel_while_blocked_on_a_half_sent_chunk_is_a_cancel_not_a_server_fault(self):
        seen = []
        first = threading.Event()
        future = self.submit(lambda text: (seen.append(text), first.set()))
        with self.accepted() as (conn, request_id, _):
            conn.sendall(HEADERS + chunk('one') + b'{"message":{"content":"tw')
            self.assertTrue(first.wait(2))
            self.assertTrue(llm.cancel_request(request_id))
            self.assertTrue(peer_closed(conn))
            with self.assertRaises(llm.GenerationCancelled):
                future.result(2)
        self.assertEqual(seen, ['one'])
        self.assertEqual(len(self.releases), 1)
        self.assert_clean(request_id)

    def test_cancel_landing_while_a_chunk_is_parsed_never_delivers_it(self):
        seen, parsed = [], []
        original = json.loads

        class Parser:
            @staticmethod
            def loads(text, *args, **kwargs):
                value = original(text, *args, **kwargs)
                parsed.append(value)
                if len(parsed) == 2:  # the cancel arrives between the loop check and delivery
                    llm.cancel_request(holder['id'])
                return value

            def __getattr__(self, name):
                return getattr(json, name)
        holder = {}
        with patch.object(llm, 'json', Parser()):
            future = self.submit(seen.append, tools=llm.AVAILABLE_TOOLS[:1])
            with self.accepted() as (conn, request_id, _):
                holder['id'] = request_id
                call = {'function': {'name': 'get_system_status', 'arguments': {}}}
                conn.sendall(HEADERS + chunk('one') + chunk(' two', tool_calls=[call]) + chunk('', done=True))
                with self.assertRaises(llm.GenerationCancelled):
                    future.result(2)
        self.assertEqual(seen, ['one'])
        self.assertEqual(len(self.releases), 1)
        self.assert_clean(holder['id'])

    def test_completion_racing_a_cancel_is_never_delivered_with_its_tool_calls(self):
        original = llm._query_ollama

        def completes_then_cancelled(*args, **kwargs):
            reply = original(*args, **kwargs)
            llm.cancel_request(llm._current_request.get().request_id)
            return reply
        with patch.object(llm, '_query_ollama', completes_then_cancelled):
            future = self.submit(tools=llm.AVAILABLE_TOOLS[:1])
            with self.accepted() as (conn, request_id, _):
                call = {'function': {'name': 'get_system_status', 'arguments': {}}}
                conn.sendall(HEADERS + chunk('', tool_calls=[call]) + chunk('', done=True))
                with self.assertRaises(llm.GenerationCancelled):
                    future.result(2)
        self.assertEqual(len(self.releases), 1)
        self.assert_clean(request_id)

    def test_normal_completion_still_delivers_text_and_tool_calls(self):
        seen = []
        future = self.submit(seen.append, tools=llm.AVAILABLE_TOOLS[:1])
        with self.accepted() as (conn, request_id, _):
            call = {'function': {'name': 'get_system_status', 'arguments': {}}}
            conn.sendall(HEADERS + chunk('hello') + chunk(' world', tool_calls=[call]) + chunk('', done=True))
            reply = future.result(2)
        self.assertEqual(reply['content'], 'hello world')
        self.assertEqual(reply['tool_calls'], [call])
        self.assertEqual(seen, ['hello', ' world'])
        self.assertFalse(llm.cancel_request(request_id))
        self.assertEqual(len(self.releases), 1)
        self.assert_clean(request_id)

    def test_duplicate_request_and_epoch_cancels_release_one_admission_once(self):
        future = self.submit()
        with self.accepted() as (conn, request_id, _):
            epoch = llm.cancellation_epoch()
            with ThreadPoolExecutor(6) as cancellers:
                calls = [cancellers.submit(llm.cancel_request, request_id) for _ in range(6)]
                calls.append(cancellers.submit(llm.cancel_epoch, epoch))
                calls.append(cancellers.submit(llm.request_cancellation, 0))
                for call in calls:
                    call.result(2)
            self.assertTrue(peer_closed(conn))
            with self.assertRaises(llm.GenerationCancelled):
                future.result(2)
        self.assertEqual(len(self.releases), 1)
        self.assertFalse(llm.cancel_request(request_id))
        self.assert_clean(request_id)

    def test_deadline_expiry_closes_the_stalled_stream_and_frees_the_worker(self):
        future = self.submit(timeout=.3)
        with self.accepted() as (conn, request_id, _):
            conn.sendall(HEADERS + chunk('partial'))
            with self.assertRaises(llm.OllamaError):
                future.result(3)
            self.assertTrue(peer_closed(conn))
        self.assertEqual(len(self.releases), 1)
        self.assert_clean(request_id)

    def test_cancel_one_request_while_another_streams_on_its_own_connection(self):
        old_text, new_text = [], []
        old_started, new_started = threading.Event(), threading.Event()
        old = self.submit(lambda text: (old_text.append(text), old_started.set()))
        with self.accepted() as (old_conn, old_id, _):
            old_conn.sendall(HEADERS + chunk('old-1'))
            self.assertTrue(old_started.wait(2))
            new = self.submit(lambda text: (new_text.append(text), new_started.set()))
            with self.accepted() as (new_conn, new_id, _):
                self.assertNotEqual(old_id, new_id)
                new_conn.sendall(HEADERS + chunk('new-1'))
                self.assertTrue(new_started.wait(2))
                self.assertEqual(self.budget.active, 2)
                self.assertTrue(llm.cancel_request(old_id))
                self.assertTrue(peer_closed(old_conn))
                self.assertEqual(self.budget.active, 1)
                with suppress(OSError):
                    old_conn.sendall(chunk('old-late') + chunk('', done=True))
                with self.assertRaises(llm.GenerationCancelled):
                    old.result(2)
                new_conn.sendall(chunk(' new-2') + chunk('', done=True))
                self.assertEqual(new.result(2)['content'], 'new-1 new-2')
        self.assertEqual(old_text, ['old-1'])
        self.assertEqual(new_text, ['new-1', ' new-2'])
        self.assertEqual(len(self.releases), 2)
        self.assertEqual(len(set(map(id, self.releases))), 2)
        self.assert_clean(old_id, new_id)

    def test_rapid_cancel_and_new_request_interleaving(self):
        identities = set()
        for round_number in range(12):
            first_seen = threading.Event()
            old = self.submit(lambda text: first_seen.set())
            with self.accepted() as (old_conn, old_id, _):
                old_conn.sendall(HEADERS + chunk('a'))
                self.assertTrue(first_seen.wait(2))
                llm.request_cancellation(wait_seconds=0)
                llm.clear_cancellation()
                new = self.submit()
                with self.accepted() as (new_conn, new_id, _):
                    self.assertTrue(peer_closed(old_conn))
                    new_conn.sendall(HEADERS + chunk(f'r{round_number}') + chunk('', done=True))
                    self.assertEqual(new.result(2)['content'], f'r{round_number}')
                with self.assertRaises(llm.GenerationCancelled):
                    old.result(2)
            identities.update((old_id, new_id))
        self.assertEqual(len(identities), 24)
        self.assertEqual(len(self.releases), 24)
        self.assert_clean(*identities)

    def test_connect_is_bounded_and_reads_keep_the_request_timeout(self):
        timeouts, original = [], socket.create_connection

        def create_connection(address, timeout=None, *args, **kwargs):
            timeouts.append(timeout)
            return original(address, timeout, *args, **kwargs)
        with patch.object(socket, 'create_connection', create_connection):
            future = self.submit()
            with self.accepted() as (conn, request_id, _):
                with llm._chat_lock:
                    sockets = [value[2] for value in llm._chat_sockets.values() if value[1] == request_id]
                self.assertEqual(timeouts, [llm.CONNECT_TIMEOUT])
                # Before anything streams the read may wait for model load and prompt evaluation ...
                self.assertEqual({item.gettimeout() for item in sockets}, {llm.FIRST_TOKEN_TIMEOUT})
                conn.sendall(HEADERS + chunk('o'))
                deadline = time.monotonic() + 2
                while {item.gettimeout() for item in sockets} != {llm.REQUEST_TIMEOUT} and time.monotonic() < deadline:
                    time.sleep(.005)
                # ... and once it streams, a silence longer than the 15-second request timeout is a stall.
                self.assertEqual({item.gettimeout() for item in sockets}, {llm.REQUEST_TIMEOUT})
                conn.sendall(chunk('k', done=True))
                self.assertEqual(future.result(2)['content'], 'ok')
        self.assert_clean(request_id)

    def test_cancel_before_registration_never_connects(self):
        llm.request_cancellation(wait_seconds=0)
        with self.assertRaises(llm.GenerationCancelled):
            self.submit().result(2)
        self.listener.settimeout(.05)
        with self.assertRaises(socket.timeout):
            self.listener.accept()
        self.assertEqual(self.releases, [])


class ProbeEvidenceTests(unittest.TestCase):
    def test_percentile_and_denominators(self):
        self.assertEqual(percentile([5, 1, 3, 2, 4], 95), 5)
        self.assertEqual(percentile(list(range(1, 21)), 95), 19)
        self.assertIsNone(percentile([], 95))
        summary = summarize([10.0, None, 30.0], 8)
        self.assertEqual((summary['observed'], summary['total'], summary['missing']), (2, 8, 6))
        self.assertEqual(summary['p50_ms'], 20.0)
        empty = summarize([], 8)
        self.assertEqual((empty['observed'], empty['p95_ms']), (0, None))

    def test_log_parser_keeps_events_only_and_handles_split_lines(self):
        parsed = LogEvents()
        parsed.feed(b'[GIN] 2026/12/05 - 01:00:00 | 200 |  1.2s | 127.0.0.1 | POST     "/api/ch', 10)
        self.assertEqual(parsed.events, [])
        parsed.feed(b'at"\nslot      release: id  1 | task 42 | stop processing: n_tokens = 9, truncated = 0\n'
                    b'prompt text that must not be kept\n', 20)
        kinds = [(e.kind, e.arrived_ns) for e in parsed.events]
        self.assertEqual(kinds, [('handler', 20), ('release', 20)])
        self.assertEqual((parsed.events[0].status, parsed.events[0].path), (200, '/api/chat'))
        self.assertEqual((parsed.events[1].slot, parsed.events[1].task), (1, 42))
        self.assertNotIn('prompt', repr(parsed))

    def events(self, *rows):
        parsed = LogEvents()
        for data, at in rows:
            parsed.feed(data, at)
        return parsed.events

    def test_missing_logs_and_missing_runner_events_stay_missing(self):
        self.assertEqual(correlate_trial([], trial_start_ns=0, onset_ns=100),
                         {'handler': ('missing', None), 'release': ('missing', None, None)})
        events = self.events((b'[GIN] x | 200 | 1s | 127.0.0.1 | POST "/api/chat"\n', 130))
        found = correlate_trial(events, trial_start_ns=0, onset_ns=100)
        self.assertEqual(found['handler'], ('observed', 130))
        self.assertEqual(found['release'], ('missing', None, None))

    def test_events_from_an_earlier_trial_are_never_attributed(self):
        events = self.events((b'slot release: id 0 | task 7 | stop processing\n', 50),
                             (b'[GIN] x | 200 | 1s | 127.0.0.1 | POST "/api/chat"\n', 60))
        self.assertEqual(correlate_trial(events, trial_start_ns=80, onset_ns=100)['release'][0], 'missing')
        self.assertEqual(correlate_trial(events, trial_start_ns=0, onset_ns=100)['handler'][0], 'missing')

    def test_follow_up_lines_are_disambiguated_by_task_or_marked_ambiguous(self):
        both = self.events((b'slot release: id 1 | task 22 | stop processing\n', 400),
                           (b'slot release: id 0 | task 21 | stop processing\n', 401))
        self.assertEqual(correlate_trial(both, trial_start_ns=0, onset_ns=100, followup_first_token_ns=300)['release'],
                         ('observed', 401, 21))
        lone = self.events((b'slot release: id 0 | task 21 | stop processing\n', 400))
        self.assertEqual(correlate_trial(lone, trial_start_ns=0, onset_ns=100, followup_first_token_ns=300)['release'][0],
                         'ambiguous')
        early = self.events((b'slot release: id 0 | task 21 | stop processing\n', 250))
        self.assertEqual(correlate_trial(early, trial_start_ns=0, onset_ns=100, followup_first_token_ns=300)['release'],
                         ('observed', 250, 21))
        late_handler = self.events((b'[GIN] x | 200 | 1s | 127.0.0.1 | POST "/api/chat"\n', 500))
        self.assertEqual(correlate_trial(late_handler, trial_start_ns=0, onset_ns=100,
                                         followup_first_token_ns=300)['handler'][0], 'ambiguous')

    def test_power_state_parsing_and_unreadable_state(self):
        ac = parse_power("Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t95%; AC attached; not charging present: true",
                         ' lowpowermode         0\n')
        self.assertEqual((ac['source'], ac['battery_percent'], ac['low_power_mode']), ('ac', 95, False))
        battery = parse_power("Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t89%; discharging; 16:00 remaining",
                              'lowpowermode 1')
        self.assertEqual((battery['source'], battery['charging'], battery['low_power_mode']), ('battery', False, True))
        unknown = parse_power('', '')
        self.assertEqual((unknown['source'], unknown['low_power_mode']), (None, None))
        failed = power_state(lambda *argv: (_ for _ in ()).throw(OSError('no pmset')))
        self.assertEqual(set(failed.values()), {None})
        memory = memory_state(lambda *argv: '61\n' if 'kern.memorystatus_level' in argv else
                              'total = 2048.00M  used = 976.38M  free = 1071.62M  (encrypted)')
        self.assertEqual(memory, {'free_percent': 61, 'swap_used_mib': 976.38})

    def test_window_validity_splits_on_any_condition_change(self):
        base = {'low_power_mode': False, 'power_source': 'ac', 'display_max_hz': 60, 'display_id': 1,
                'visible': True, 'hidden': False}
        samples = [dict(base, at_ms=0), dict(base, at_ms=500), dict(base, at_ms=900, power_source='battery')]
        self.assertEqual(window_validity(samples, 0, 600), {'valid': True, 'changed': [], 'samples': 2})
        self.assertEqual(window_validity(samples, 0, 1000)['changed'], ['power_source'])
        self.assertFalse(window_validity(samples, 2000, 3000)['valid'])


def row(stage, callback_fps, rendered_fps, interval, count=None, **extra):
    count = count or max(1, int(rendered_fps * 4))
    intervals = interval if isinstance(interval, list) else [interval] * count
    return {'stage': stage, 'callback_fps': callback_fps, 'rendered_fps': rendered_fps, 'intervals_ms': intervals,
            'valid': True, **extra}


ACTIVE = ('listening', 'thinking', 'speaking', 'swarm_active', 'replay_active')


def result(rows, **conditions):
    return {'conditions': {'low_power_mode': False, 'display_max_hz': 60, 'power_source': 'ac', **conditions},
            'stages': rows}


class HudVerdictTests(unittest.TestCase):
    def test_sixty_hertz_normal_power_passes(self):
        rows = [row(name, 60.0, 59.9, 16.67) for name in ACTIVE] + [row('idle', 60.0, 30.0, 33.3)]
        verdict = classify_hud(result(rows))
        self.assertEqual(verdict['verdict'], 'verified_normal_power_pass')
        self.assertTrue(verdict['idle_cadence_ok'])

    def test_one_twenty_hertz_display_passes_at_sixty_draws(self):
        rows = [row(name, 120.0, 60.0, 16.67) for name in ACTIVE]
        self.assertEqual(classify_hud(result(rows, display_max_hz=120))['verdict'], 'verified_normal_power_pass')

    def test_deliberately_bad_cadence_fails_normal_power_acceptance(self):
        stutter = [16.67] * 200 + [50.0] * 10 + [120.0]
        rows = [row(name, 60.0, 59.0, 16.67) for name in ACTIVE[:-1]] + [row('replay_active', 60.0, 52.0, stutter)]
        verdict = classify_hud(result(rows))
        self.assertEqual(verdict['verdict'], 'observed_performance_failure')
        self.assertEqual(set(verdict['failures']), {'replay_active'})
        self.assertTrue({'draws_below_target', 'long_gaps', 'max_gap'} <= set(verdict['failures']['replay_active']))

    def test_healthy_callbacks_with_half_the_draws_is_a_hud_failure(self):
        rows = [row(name, 60.0, 30.0, 33.3) for name in ACTIVE]
        verdict = classify_hud(result(rows))
        self.assertEqual(verdict['verdict'], 'observed_performance_failure')
        self.assertIn('draw_utilization_low', verdict['failures']['listening'])

    def test_low_power_mode_reports_delivered_cadence_and_never_passes(self):
        rows = [row(name, 30.0, 30.0, 33.3) for name in ACTIVE]
        verdict = classify_hud(result(rows, low_power_mode=True, power_source='battery'))
        self.assertEqual((verdict['verdict'], verdict['reason']), ('power_or_display_limited', 'low_power_mode'))
        self.assertEqual(verdict['investigate'], [])
        self.assertEqual(verdict['delivered_hz']['speaking'], 30.0)

    def test_thirty_hertz_callbacks_with_fifteen_draws_needs_investigation(self):
        rows = [row(name, 30.0, 15.0, 66.7) for name in ACTIVE]
        verdict = classify_hud(result(rows, low_power_mode=True))
        self.assertEqual(verdict['verdict'], 'power_or_display_limited')
        self.assertEqual(verdict['investigate'], list(ACTIVE))
        self.assertIn('draw_utilization_low', verdict['failures']['thinking'])

    def test_slow_display_is_limited_not_failed(self):
        rows = [row(name, 30.0, 30.0, 33.3) for name in ACTIVE]
        verdict = classify_hud(result(rows, display_max_hz=30))
        self.assertEqual((verdict['verdict'], verdict['reason']), ('power_or_display_limited', 'display_below_60hz'))

    def test_unavailable_states(self):
        rows = [row(name, 60.0, 60.0, 16.67) for name in ACTIVE]
        self.assertEqual(classify_hud({'error': 'no GUI session'})['verdict'], 'unavailable')
        self.assertEqual(classify_hud(result(rows, low_power_mode=None))['reason'], 'low_power_mode_unreadable')
        self.assertEqual(classify_hud(result(rows[:-1]))['reason'], 'stage_windows_missing')
        changed = [dict(rows[0], valid=False)] + rows[1:]
        self.assertEqual(classify_hud(result(changed))['reason'], 'conditions_changed_during_sampling')
        synthetic = classify_hud(result(rows), source='headless_chrome')
        self.assertNotEqual(synthetic['verdict'], 'verified_normal_power_pass')
        self.assertEqual(synthetic['reason'], 'not_native_hardware')

    def test_criteria_are_fixed_and_strict(self):
        self.assertEqual((HUD_CRITERIA['target_fps'], HUD_CRITERIA['min_fps'], HUD_CRITERIA['max_p95_interval_ms']),
                         (60.0, 57.0, 20.0))
        self.assertEqual(stage_failures(row('thinking', 60.0, 60.0, [])), ['no_draw_intervals'])
        self.assertEqual(stage_failures(row('thinking', 56.0, 56.0, 17.0)),
                         ['callbacks_below_target', 'draws_below_target'])


class ProbeHarnessTests(unittest.TestCase):
    def test_shared_server_is_reused_read_only(self):
        from scripts import benchmark_live_pack as pack
        with patch.object(pack, 'inspect_ollama_runtime', return_value={'available': True, 'loaded': []}), \
                patch.object(pack, '_json_get', return_value={'version': '0.0-test'}), \
                patch.object(pack.subprocess, 'Popen', side_effect=AssertionError('no server may start')):
            with pack.local_server('unused', mode='shared') as server:
                self.assertEqual((server.owned, server.port, server.log_path), (False, 11434, None))
                self.assertEqual(llm.OLLAMA_URL, 'http://127.0.0.1:11434/api/chat')
        with patch.object(pack, 'inspect_ollama_runtime', return_value={'available': False, 'loaded': []}):
            with self.assertRaises(RuntimeError), pack.local_server('unused', mode='shared'):
                pass

    def test_owned_server_refuses_to_compete_with_a_loaded_model_or_low_memory(self):
        from scripts import benchmark_live_pack as pack
        loaded = {'available': True, 'loaded': [{'name': 'qwen2.5:14b'}]}
        with patch.object(pack, 'inspect_ollama_runtime', return_value=loaded), \
                patch.object(pack.shutil, 'which', return_value='/bin/false'), \
                patch.object(pack, '_start', side_effect=AssertionError('must not start')):
            with self.assertRaisesRegex(RuntimeError, 'already holds a loaded model'), \
                    pack.local_server('unused', mode='owned'):
                pass
        idle = {'available': True, 'loaded': []}
        with patch.object(pack, 'inspect_ollama_runtime', return_value=idle), \
                patch.object(pack.shutil, 'which', return_value='/bin/false'), \
                patch.object(pack, 'memory_state', return_value={'free_percent': 12, 'swap_used_mib': 100.}), \
                patch.object(pack, '_start', side_effect=AssertionError('must not start')):
            with self.assertRaisesRegex(RuntimeError, 'below the'), pack.local_server('unused', mode='owned'):
                pass

    def test_owned_server_redirects_this_process_and_stops_only_its_own_process(self):
        from scripts import benchmark_live_pack as pack
        own = object()
        stopped = []
        with patch.object(pack, 'inspect_ollama_runtime', return_value={'available': True, 'loaded': []}), \
                patch.object(pack.shutil, 'which', return_value='/bin/false'), \
                patch.object(pack, 'memory_state', return_value={'free_percent': 70, 'swap_used_mib': 100.}), \
                patch.object(pack, '_free_port', return_value=11447), \
                patch.object(pack, '_start', return_value=(own, Path('/tmp/owned.log'), '0.0-test')), \
                patch.object(pack, '_stop_group', side_effect=stopped.append):
            with pack.local_server('unused', mode='owned') as server:
                self.assertTrue(server.owned)
                self.assertEqual(llm.OLLAMA_URL, 'http://127.0.0.1:11447/api/chat')
                self.assertEqual(runtime.OLLAMA_ORIGIN, 'http://127.0.0.1:11447')
                self.assertIsNone(llm._revive_ollama())
        self.assertEqual(stopped, [own])
        self.assertEqual(llm.OLLAMA_URL, 'http://127.0.0.1:11434/api/chat')
        self.assertEqual(runtime.OLLAMA_ORIGIN, 'http://127.0.0.1:11434')

    def test_shared_server_probe_labels_backend_metrics_unavailable(self):
        from tests import check_native_barge_in as probe
        from scripts.benchmark_live_pack import LocalServer
        rows = []
        for index in range(-1, 3):
            values = {name: 30.0 + index for name in probe.ENDPOINTS if name not in probe.LOG_ENDPOINTS}
            status = {name: 'observed' for name in values}
            for name in probe.LOG_ENDPOINTS:
                values[name], status[name] = None, 'unavailable'
            rows.append({'trial': index, 'warmup': index < 0, 'ms': values, 'status': status,
                         'fragments_after_cancel': 0, 'admissions_active_after': 0, 'say_returncode': -9})
        server = LocalServer(False, 11434, None, '0.0-test')
        with patch.object(probe, 'run_trial', side_effect=rows), patch.object(probe, 'preload', return_value=1.0), \
                patch.object(probe, 'loaded_models', return_value=[]), \
                patch.object(probe, 'control_waits', return_value=[100.0, 110.0, 120.0]), \
                patch.object(probe.tts, 'get_deep_male_voice', return_value=None), \
                patch.object(probe.llm, 'effective_model', return_value='qwen2.5:14b'):
            report = probe.measure('unused', server, trials=3, warmups=1)
        self.assertEqual(report['completed_trials'], 3)
        for name in probe.LOG_ENDPOINTS:
            self.assertEqual(report['endpoints'][name]['observed'], 0)
            self.assertEqual(report['endpoints'][name]['unavailable'], 'shared_server_log_not_read')
        self.assertEqual(report['endpoints']['client_shutdown']['observed'], 3)
        self.assertEqual(report['endpoints']['followup_control_wait']['p50_ms'], 110.0)
        self.assertEqual(report['endpoints']['followup_wait']['kind'], 'proxy')
        self.assertFalse(report['server']['owned'])


class HudCadenceSimulationTests(unittest.TestCase):
    def test_hud_telemetry_under_simulated_displays(self):
        node = (os.getenv('MAXIMUS_TEST_NODE') or shutil.which('node')
                or str(Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node'))
        result = subprocess.run([node, str(PROJECT_ROOT / 'tests/check_hud_cadence.js')], capture_output=True,
                                text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('HUD cadence telemetry: all scenarios passed', result.stdout)


if __name__ == '__main__':
    unittest.main()
