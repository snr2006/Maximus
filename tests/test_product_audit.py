"""Regressions for defects found by the whole-product audit (December 2026).

Each test reproduces the user-visible failure through the caller that exposed it: the confirmation endpoint over
the real Unix socket, the tool dispatcher and the public ``open_target`` tool. ``osascript`` and ``open`` are never
run: every subprocess call is mocked and fails the test if a refused file would have been launched.
"""
import json
import os
from pathlib import Path
import socket
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from core import events
from utils import ipc, tools
from utils import mac_automation as automation
from utils.dispatch_gate import DISPATCH_OWNER, RiskLevel
from utils.tool_runtime import run_tool
from tests import isolation

SCHEMA = {'type': 'object', 'properties': {'text': {'type': 'string', 'maxLength': 4000}},
          'required': ['text'], 'additionalProperties': False}


def setUpModule():
    isolation.module_setup('product_audit', chat=True)   # temporary chat DB; real data/ stores fail loudly


def tearDownModule():
    isolation.module_teardown('product_audit')


def _request(path, payload):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(10)
        client.connect(str(path))
        client.sendall(json.dumps(payload).encode() + b'\n')
        return json.loads(ipc.read_response(client))


def _all_events(session):
    """Page through the bounded snapshot the way the HUD's event stream does (by cursor)."""
    collected, after = [], 0
    while page := events.snapshot(session, after)['events']:
        collected += page
        after = page[-1]['id']
    return collected


class EventBudgetTests(unittest.TestCase):
    def test_fit_text_respects_the_escaped_byte_budget(self):
        for text in ('plain ascii ' * 400, 'résumé 東京 ' * 400, '😀' * 900, 'short'):
            fitted = events.fit_text(text, 1800)
            self.assertLessEqual(len(json.dumps(fitted)), 1800)
            self.assertTrue(text.startswith(fitted.removesuffix('…')))
        self.assertEqual(events.fit_text('short'), 'short')


class ConfirmationReceiptTests(unittest.TestCase):
    """A consequential action with non-ASCII text must ask for confirmation and report its real result."""

    def setUp(self):
        self.calls = []

        def action(text):
            self.calls.append(text)
            return 'Sent: ' + text
        self.action = action
        tools.DISPATCHER.register('audit_message', action, SCHEMA, RiskLevel.CONSEQUENTIAL, description='send message')
        self.addCleanup(tools.DISPATCHER._tools.pop, 'audit_message', None)
        patcher = patch.dict(tools.TOOL_FUNCTIONS, {'audit_message': action})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.session = 'audit-session-' + os.urandom(4).hex()

    def pending(self, text):
        owner = DISPATCH_OWNER.set(self.session)
        try:
            receipt = json.loads(tools.execute_tool_call('audit_message', {'text': text}))
        finally:
            DISPATCH_OWNER.reset(owner)
        return receipt

    def test_long_non_ascii_request_still_shows_the_confirmation_panel(self):
        receipt = self.pending('Happy birthday! ' + '🎉🎂' * 150)  # ~3.6 KB once escaped
        self.assertEqual(receipt['status'], 'pending_confirmation')
        self.assertEqual(self.calls, [])
        prompts = [event for event in _all_events(self.session) if event['event'] == 'confirm_action']
        self.assertEqual(len(prompts), 1)
        self.assertEqual(prompts[0]['confirmation_token'], receipt['confirmation_token'])
        self.assertLessEqual(len(json.dumps(prompts[0])), 3072)

    def test_confirmed_action_reports_its_result_once_over_the_socket(self):
        text = 'Привет, как дела? Всё хорошо ✓ ' * 50
        receipt = self.pending(text)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'audit.sock'
            server = ipc.TextIpcServer(lambda request: 'unused', path)
            server.start()
            try:
                answer = _request(path, {'operation': 'confirm_action', 'session_id': self.session,
                                         'confirmation_token': receipt['confirmation_token']})
                self.assertNotIn('error', answer)
                self.assertEqual(answer['result'], 'Sent: ' + text)
                self.assertEqual(self.calls, [text])
                again = _request(path, {'operation': 'confirm_action', 'session_id': self.session,
                                        'confirmation_token': receipt['confirmation_token']})
                self.assertEqual(self.calls, [text], 'a consumed confirmation must never run twice')
                self.assertEqual(json.loads(again['result'])['status'], 'error')
            finally:
                server.stop()
        results = [event for event in _all_events(self.session) if event['event'] == 'action_result']
        self.assertEqual(len(results), 2)
        self.assertTrue(('Sent: ' + text).startswith(results[0]['result'].removesuffix('…')))


class ConfirmEndpointTests(unittest.TestCase):
    """The HTTP confirmation must report an unreachable daemon honestly (503), never as a server crash."""

    def test_daemon_unavailable_is_a_503_that_warns_against_a_blind_retry(self):
        from fastapi.testclient import TestClient
        from app import web_ui
        failure = RuntimeError('Maximus IPC failed or timed out; the request was not retried and may still finish.')
        with patch('utils.ipc.exchange', side_effect=failure):
            client = TestClient(web_ui.app, base_url='http://127.0.0.1', raise_server_exceptions=False)
            response = client.post('/api/sessions/audit/confirm', headers={'X-Maximus-Token': web_ui.TOKEN},
                                   json={'confirmation_token': 'x' * 22})
        self.assertEqual(response.status_code, 503)
        self.assertIn('may still finish', response.json()['detail'])

    def test_confirmation_panel_never_reports_success_for_a_failed_request(self):
        source = (Path(__file__).resolve().parents[1] / 'ui/static/actions.js').read_text()
        handler = source[source.index('button.onclick'):source.index('panel.append(text, button, cancel)')]
        self.assertIn('if (!response.ok)', handler)
        self.assertLess(handler.index('if (!response.ok)'), handler.index("'Action completed.'"))
        self.assertNotIn('Request the action again', handler)


class GenerationBudgetTests(unittest.TestCase):
    """A reachable local model that is merely slow must finish its reply, and a real stall must be named as one.

    Before the audit a whole generation shared one 15-second wall clock: on this Mac (about 6 tokens/s on battery)
    any reply longer than ~90 tokens was cut off and reported as "trouble accessing my core neural link (Ollama)".
    The peer below streams on a real loopback socket with the budgets scaled down.
    """

    def setUp(self):
        from core import hardware
        from models import llm
        from tests.test_phase31_interruption import read_request
        self.llm, self.read_request = llm, read_request
        llm.clear_cancellation()
        self.addCleanup(llm.clear_cancellation)
        budget = hardware.MemoryBudget()
        budget.enabled = False
        self.listener = socket.socket()
        self.listener.bind(('127.0.0.1', 0))
        self.listener.listen(4)
        self.listener.settimeout(3)
        self.addCleanup(self.listener.close)
        url = f'http://127.0.0.1:{self.listener.getsockname()[1]}/api/chat'
        for name, value in (('MEMORY_BUDGET', budget), ('OLLAMA_URL', url),
                            ('effective_model', Mock(return_value='qwen2.5:14b')),
                            ('_revive_ollama', Mock(side_effect=AssertionError('no revive in tests')))):
            patcher = patch.object(llm, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def serve(self, script):
        """Accept one request and play ``script``: a list of (delay_seconds, payload_bytes)."""
        import threading
        from tests.test_phase31_interruption import HEADERS

        def run():
            try:
                conn, _ = self.listener.accept()
            except OSError:
                return
            with conn:
                self.read_request(conn)
                conn.sendall(HEADERS)
                for delay, payload in script:
                    time.sleep(delay)
                    try:
                        conn.sendall(payload)
                    except OSError:
                        return
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)

    def test_a_slow_reply_longer_than_the_stall_limit_still_completes(self):
        from tests.test_phase31_interruption import chunk
        words = [f'w{index} ' for index in range(20)]
        self.serve([(0.05, chunk(word, done=index == len(words) - 1)) for index, word in enumerate(words)])
        with patch.object(self.llm, 'REQUEST_TIMEOUT', 0.3):   # each gap 0.05 s, the whole reply ~1 s
            started = time.monotonic()
            reply = self.llm.query_ollama([{'role': 'user', 'content': 'synthetic'}], None, None)
        self.assertGreater(time.monotonic() - started, 0.6)
        self.assertEqual(reply['content'], ''.join(words))

    def test_silence_after_the_first_token_is_a_named_stall(self):
        from tests.test_phase31_interruption import chunk
        self.serve([(0.0, chunk('partial ')), (2.0, chunk('late', done=True))])
        with patch.object(self.llm, 'REQUEST_TIMEOUT', 0.2):
            started = time.monotonic()
            with self.assertRaises(self.llm.GenerationTimeout):
                self.llm.query_ollama([{'role': 'user', 'content': 'synthetic'}], None, None)
        self.assertLess(time.monotonic() - started, 1.5)

    def test_a_spent_turn_budget_never_starts_another_generation(self):
        token = self.llm.GENERATION_DEADLINE.set(time.monotonic() - 1)
        try:
            with patch.object(self.llm, '_open_chat', Mock(side_effect=AssertionError('connected'))):
                with self.assertRaises(self.llm.GenerationTimeout):
                    self.llm.query_ollama([{'role': 'user', 'content': 'synthetic'}], None, None)
        finally:
            self.llm.GENERATION_DEADLINE.reset(token)


class TimeoutReplyTests(unittest.TestCase):
    def setUp(self):
        from memory import memory_manager
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        patcher = patch.object(memory_manager, '_default_bank', memory_manager.MemoryBank(Path(directory.name) / 'facts.db'))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_timed_out_reply_is_not_reported_as_an_unreachable_server(self):
        from core import assistant as assistant_module
        from models import llm
        from utils import memory
        session = memory.create_session('timeout reply')
        with patch.object(assistant_module, 'query_ollama', side_effect=llm.GenerationTimeout('budget')), \
                patch.object(assistant_module, 'recall_facts', return_value=''):
            reply = assistant_module.MaximusAssistant().process_input('Explain heat pumps in detail.', session_id=session)
        self.assertEqual(reply, llm.GENERATION_TIMEOUT_REPLY)
        self.assertNotIn('neural link', reply)
        with patch.object(assistant_module, 'query_ollama', side_effect=llm.OllamaError('[Errno 61] refused')), \
                patch.object(assistant_module, 'recall_facts', return_value=''):
            self.assertEqual(assistant_module.MaximusAssistant().process_input('Hello there.', session_id=session),
                             llm.OLLAMA_UNAVAILABLE_REPLY)

    def test_the_turn_deadline_is_set_only_while_the_model_is_asked(self):
        from core import assistant as assistant_module
        from models import llm
        from utils import memory
        seen = []

        def model(messages, tools=None, on_text=None):
            seen.append(llm.GENERATION_DEADLINE.get() - time.monotonic())
            return {'role': 'assistant', 'content': 'Paris.'}
        with patch.object(assistant_module, 'query_ollama', side_effect=model), \
                patch.object(assistant_module, 'recall_facts', return_value=''):
            assistant_module.MaximusAssistant().process_input('What is the capital of France?',
                                                              session_id=memory.create_session('deadline'))
        self.assertTrue(seen and all(0 < left <= assistant_module.TURN_SECONDS for left in seen))
        self.assertIsNone(llm.GENERATION_DEADLINE.get())

    def test_a_chat_client_waits_past_the_15_second_io_budget(self):
        import threading
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'chat.sock'
            release = threading.Event()

            def handler(command, session_id, **options):
                release.wait(0.4)
                return 'slow but complete'
            server = ipc.TextIpcServer(lambda request: 'unused', path, session_handler=handler)
            server.start()
            try:
                with patch.object(ipc, 'IO_TIMEOUT', 0.1):   # stands in for the 15-second connect/send budget
                    self.assertEqual(ipc.send_session_command('hi', 'audit', path), 'slow but complete')
            finally:
                server.stop()
        self.assertGreater(ipc.CHAT_RESPONSE_TIMEOUT, ipc.IO_TIMEOUT)

    def test_the_text_client_waits_for_a_plain_chat_turn(self):
        """`scripts/text_mode.py "question"` sends a plain line, which is a whole chat turn in the daemon."""
        import threading
        from scripts import text_mode
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'plain.sock'
            server = ipc.TextIpcServer(lambda request: (threading.Event().wait(0.4), 'plain reply')[1], path)
            server.start()
            try:
                with patch.object(ipc, 'IO_TIMEOUT', 0.1), patch.object(text_mode, 'SOCKET_PATH', path):
                    self.assertEqual(text_mode.send('What is the capital of France?'), 'plain reply')
            finally:
                server.stop()

    def test_a_confirmed_action_gets_the_chat_turn_budget(self):
        from fastapi.testclient import TestClient
        from app import web_ui
        seen = {}

        def exchange(encoded, path=None, *, response_timeout=None):
            seen['timeout'] = response_timeout
            return json.dumps({'result': 'Installed.'}).encode()
        with patch.object(ipc, 'exchange', exchange):
            client = TestClient(web_ui.app, base_url='http://127.0.0.1', raise_server_exceptions=False)
            response = client.post('/api/sessions/s1/confirm', json={'confirmation_token': 't' * 43},
                                   headers={'X-Maximus-Token': web_ui.TOKEN})
        self.assertEqual((response.status_code, response.json()), (200, {'result': 'Installed.'}))
        self.assertEqual(seen['timeout'], ipc.CHAT_RESPONSE_TIMEOUT)


class GraphWriterRecoveryTests(unittest.TestCase):
    """Interrupt a graph write, then retry: the shared writer must come back without a daemon restart."""

    def setUp(self):
        import shutil
        from core.graph_memory import GraphMemory
        from memory.graph_context import MemoryManager
        root = isolation.new_root('graph-writer')
        self.addCleanup(shutil.rmtree, root, True)
        self.manager = MemoryManager(GraphMemory(root / 'graph.db'), lexical=lambda query: '')
        self.addCleanup(self.close)

    def close(self):
        try:
            self.manager.close()
        except RuntimeError:
            pass

    def fail_next_batch(self):
        import sqlite3
        target = self.manager.writer.target
        real = target._put
        state = {'failed': False}

        def put(*args, **kwargs):
            if not state['failed']:
                state['failed'] = True
                raise sqlite3.OperationalError('disk I/O error')
            return real(*args, **kwargs)
        patcher = patch.object(target, '_put', put)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_failed_batch_is_reported_and_the_retry_is_stored(self):
        import threading
        threads = threading.active_count()
        for attempt in range(3):
            self.fail_next_batch()
            self.manager.enqueue_evidence(f'case-{attempt}', {'v': attempt})
            with self.assertRaises(RuntimeError):               # the caller that flushes learns its batch failed
                self.manager.writer.flush(5)
            self.assertIsNone(self.manager.graph.lookup(f'case-{attempt}', '2100-01-01T00:00:00+00:00'))
            self.manager.enqueue_evidence(f'case-{attempt}', {'v': attempt})   # the retry restarts the worker
            self.manager.writer.flush(5)
            self.assertEqual(self.manager.graph.lookup(f'case-{attempt}', '2100-01-01T00:00:00+00:00'), {'v': attempt})
        self.assertLessEqual(threading.active_count(), threads)    # each failed worker was stopped, not leaked

    def test_watchlist_ingestion_gets_the_restarted_writer(self):
        from core import watchlist
        from memory import graph_context
        self.fail_next_batch()
        failed = self.manager.writer
        failed.upsert_node('watch:x:1', {'value': 1.0}, observed_at='2026-12-01T00:00:00+00:00',
                           available_at='2026-12-01T00:00:00+00:00')
        with self.assertRaises(RuntimeError):
            failed.flush(5)
        with patch.object(graph_context, '_manager', self.manager):
            writer = watchlist._default_writer()
        self.assertIsNot(writer, failed)
        self.assertFalse(failed.worker.is_alive())
        writer.upsert_node('watch:x:1', {'value': 1.0}, observed_at='2026-12-01T00:00:00+00:00',
                           available_at='2026-12-01T00:00:00+00:00')
        writer.flush(5)
        self.assertEqual(self.manager.graph.lookup('watch:x:1', '2026-12-02T00:00:00+00:00'), {'value': 1.0})


class PendingRetrievalTests(unittest.TestCase):
    """Retrieval while the write queue is deep: same answers, each queued version embedded once."""

    def test_repeated_searches_embed_each_pending_record_once_and_rank_identically(self):
        import math
        import threading
        from core import graph_memory
        from core.ingestion import canonical
        from core.vector_index import embed
        now = '2026-12-01T00:00:00+00:00'
        words = 'copper tariff port strike freight inventory energy grid bond yield drone shortage'.split()
        import shutil
        root = isolation.new_root('pending-retrieval')
        self.addCleanup(shutil.rmtree, root, True)
        with graph_memory.GraphMemory(root / 'graph.db') as graph:     # on disk: the worker writes on its own connection
            writer = graph_memory.AsyncGraphWriter(graph)
            gate = threading.Event()
            real = writer.target._put
            with patch.object(writer.target, '_put', lambda *a, **k: (gate.wait(5), real(*a, **k))[1]):
                for index in range(64):
                    writer.upsert_node(f'p{index}', {'summary': f'{words[index % 12]} {words[(index * 5) % 12]} {index}'},
                                       observed_at=now, available_at=now)
                calls = []

                def counted(text):
                    calls.append(text)
                    return embed(text)
                with patch.object(graph_memory, 'embed', counted):
                    first = graph.search('copper port strike', now, top_k=8)
                    embedded = len(calls)
                    second = graph.search('copper port strike', now, top_k=8)
                    third = graph.search('energy grid', now, top_k=8)
                self.assertEqual(first, second)
                self.assertEqual(len(calls) - embedded, 2)          # only the two query strings, not 64 records again
                query = embed('energy grid')
                expected = sorted(({'node_id': identity, 'score': math.fsum(a * b for a, b in zip(query, embed(canonical(
                    record[-1]['payload'])))), 'updated_at': record[-1]['available_us']}
                    for (kind, identity), record in graph._pending.items()), key=lambda v: (-v['score'], v['node_id']))
                self.assertEqual(third, [hit for hit in expected if hit['score'] >= .01][:8])
                gate.set()
            writer.close()


class SavedChatDeletionRecordTests(unittest.TestCase):
    """A saved-chat drop (2/126/1 -> 1/0/1 before this audit) must leave a count-only trace, never contents."""

    def test_user_deletion_over_http_is_recorded_as_counts_only(self):
        from fastapi.testclient import TestClient
        from app import web_ui
        from utils import memory
        session = memory.create_session('Private planning title')
        memory.add_message(session, 'user', 'secret message body one')
        memory.add_message(session, 'assistant', 'secret message body two')
        client = TestClient(web_ui.app, base_url='http://127.0.0.1')
        with self.assertLogs('maximus.memory', 'INFO') as logs:
            response = client.delete(f'/api/sessions/{session}', headers={'X-Maximus-Token': web_ui.TOKEN})
        self.assertEqual(response.status_code, 204)
        self.assertEqual(logs.output, ['INFO:maximus.memory:A saved chat with 2 message(s) was deleted on request.'])
        for private in ('Private planning', 'secret message', session):
            self.assertNotIn(private, '\n'.join(logs.output))

    def test_retention_records_what_it_removed_and_stays_quiet_otherwise(self):
        from memory import db
        from utils import memory
        old, fresh = memory.create_session('Old chat'), memory.create_session('Fresh chat')
        for index in range(3):
            memory.add_message(old, 'user', f'old body {index}')
        memory.add_message(fresh, 'user', 'fresh body')
        with db.write_connection() as connection:
            connection.execute("UPDATE sessions SET updated_at='2000-01-01T00:00:00+00:00' WHERE session_id=?", (old,))
        with self.assertLogs('maximus.memory', 'INFO') as logs:
            self.assertEqual(memory.prune_old_sessions(), 1)
        self.assertEqual(logs.output, ['INFO:maximus.memory:Session retention removed 1 saved chat(s) with 3 message(s), '
                                       'idle for more than 30 days.'])
        self.assertIsNotNone(memory.get_session(fresh))
        with self.assertNoLogs('maximus.memory', 'INFO'):
            self.assertEqual(memory.prune_old_sessions(), 0)


class RunnableFileTests(unittest.TestCase):
    """open_target runs without confirmation, so it may display files but never run them."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def make(self, name, mode=0o644):
        path = self.root / name
        path.write_text('#!/bin/sh\necho hi\n')
        path.chmod(mode)
        return path

    def test_scripts_installers_and_bare_executables_are_refused(self):
        refused = [self.make('setup.command'), self.make('run.tool'), self.make('build.sh', 0o755),
                   self.make('installer.pkg'), self.make('profile.mobileconfig'), self.make('app.jar'),
                   self.make('tool', 0o755), self.make('Settings.terminal')]
        launcher = Mock(side_effect=AssertionError('a runnable file was opened'))
        with patch.object(automation.subprocess, 'run', launcher):
            for path in refused:
                with self.subTest(path=path.name):
                    result = automation.open_target(str(path))
                    self.assertTrue(result.startswith('Error:'), result)
                    self.assertIn('runnable', result)
            link = self.root / 'notes-link'
            link.symlink_to(self.root / 'setup.command')
            self.assertTrue(automation.open_target(str(link)).startswith('Error:'))
        launcher.assert_not_called()

    def test_documents_and_folders_still_open(self):
        document = self.make('notes.txt', 0o755)  # Files on FAT/exFAT volumes all carry the execute bit.
        launched = Mock(return_value=automation.subprocess.CompletedProcess(['open'], 0, '', ''))
        with patch.object(automation.subprocess, 'run', launched):
            self.assertEqual(automation.open_target(str(document)), f'Opened file: {document.resolve()}')
            self.assertEqual(automation.open_target(str(self.root)), f'Opened folder: {self.root.resolve()}')
        self.assertEqual(launched.call_count, 2)

    def test_the_model_facing_tool_refuses_through_the_dispatcher(self):
        script = self.make('cleanup.command')
        with patch.object(automation.subprocess, 'run', Mock(side_effect=AssertionError('opened'))):
            receipt = json.loads(run_tool(lambda: tools.execute_tool_call('open_target', {'target': str(script)}),
                                                'open_target'))
        self.assertEqual(receipt['status'], 'error')
        self.assertIn('runnable', receipt['error']['message'])


if __name__ == '__main__':
    unittest.main()
