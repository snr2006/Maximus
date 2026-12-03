"""Phase 18.5 fault injection; temporary SQLite, sockets and isolated children only."""

import contextvars
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from unittest.mock import Mock, patch

from core import assistant as assistant_module
from memory import db, memory_manager
from utils import ipc, memory, network, tool_runtime


class ConcurrencyTests(unittest.TestCase):
    def test_concurrent_session_and_fact_writes_preserve_all_rows(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(db, 'DB_PATH', Path(directory) / 'chat.db'):
            memory.init_db()
            sid = memory.create_session()
            errors = []
            barrier = threading.Barrier(9)
            def writer(n):
                try:
                    barrier.wait(2)
                    bank = memory_manager.MemoryBank(Path(directory) / 'facts.db')
                    for i in range(8):
                        memory.add_message(sid, 'user', f'{n}:{i}')
                        bank.remember_fact('preference', f'{n}:{i}', 'stable')
                    bank.forget_fact(f'{n}:0')
                except BaseException as error:
                    errors.append(error)
            threads = [threading.Thread(target=writer, args=(n,), daemon=True) for n in range(8)]
            for thread in threads:
                thread.start()
            barrier.wait(2)
            for thread in threads:
                thread.join(8)
                self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(len(memory.get_session_messages(sid)), 64)
            self.assertEqual(len(memory_manager.MemoryBank(Path(directory) / 'facts.db').list_all_facts().splitlines()), 56)
            with closing(db._connect()) as conn:
                self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')

    def test_write_lock_timeout_and_exception_release(self):
        lock = threading.Lock()
        with lock, patch.object(db, 'WRITE_TIMEOUT', 0.02):
            start = time.monotonic()
            with self.assertRaises(sqlite3.OperationalError), db.write_guard(lock):
                self.fail('lock unexpectedly acquired')
            self.assertLess(time.monotonic() - start, 0.3)
        with self.assertRaises(RuntimeError), db.write_guard(lock):
            raise RuntimeError('rollback')
        self.assertTrue(lock.acquire(blocking=False))
        lock.release()

    def test_external_writer_has_bounded_sqlite_wait_and_can_recover(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(db, 'DB_PATH', Path(directory) / 'chat.db'):
            memory.init_db()
            with closing(db._connect()) as conn:
                conn.execute('BEGIN IMMEDIATE')
                with patch.object(db, 'WRITE_TIMEOUT', 0.03), self.assertRaises(sqlite3.OperationalError):
                    memory.create_session()
                conn.rollback()
            self.assertIsNotNone(memory.get_session(memory.create_session()))


class DispatchTests(unittest.TestCase):
    def test_worker_preserves_context_and_contains_handler_exit(self):
        context = contextvars.ContextVar('fixture', default='wrong')
        context.set('pinned')
        def check():
            self.assertTrue(threading.current_thread().daemon)
            return context.get()
        self.assertEqual(tool_runtime.run_tool(check, 'fixture'), 'pinned')
        for error in (RuntimeError('private detail'), TimeoutError(), SystemExit(4)):
            def fail(error=error):
                raise error
            receipt = json.loads(tool_runtime.run_tool(fail, 'fixture'))
            self.assertEqual(receipt['status'], 'error')
            self.assertNotIn('private detail', str(receipt))
        self.assertEqual(json.loads(tool_runtime.run_tool(lambda: None, 'fixture'))['error']['code'], 'invalid_result')

    def test_timeout_retains_slot_until_original_worker_finishes(self):
        release = threading.Event()
        finished = threading.Event()
        def stuck():
            release.wait(2)
            finished.set()
            return 'late'
        try:
            with patch.object(tool_runtime, 'TOOL_TIMEOUT', 0.02):
                receipt = json.loads(tool_runtime.run_tool(stuck, 'fixture'))
            self.assertTrue(receipt['execution_pending'])
            reply = assistant_module._verified_action_reply('Done.', False, [('fixture', json.dumps(receipt))])
            self.assertIn('may complete', reply)
            self.assertNotIn('try again', reply)
            other = Mock(return_value='must not execute')
            self.assertEqual(json.loads(tool_runtime.run_tool(other, 'fixture'))['error']['code'], 'tool_busy')
            other.assert_not_called()
        finally:
            release.set()
            self.assertTrue(finished.wait(1))
            self.assertTrue(tool_runtime._slot.acquire(timeout=1))
            tool_runtime._slot.release()

    def test_failed_thread_start_releases_tool_and_http_slots(self):
        with patch('threading.Thread.start', side_effect=RuntimeError('thread limit')):
            self.assertEqual(json.loads(tool_runtime.run_tool(Mock(), 'fixture'))['error']['code'], 'worker_unavailable')
            with self.assertRaises(RuntimeError):
                network.run_http(Mock())
        self.assertEqual(tool_runtime.run_tool(lambda: 'ready', 'fixture'), 'ready')
        # Every HTTP slot must still be available (no leaked permit).
        for _ in range(4):
            self.assertTrue(network._slots.acquire(blocking=False))
        for _ in range(4):
            network._slots.release()

    def test_assistant_returns_json_errors_to_model_without_false_success(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(db, 'DB_PATH', Path(directory) / 'chat.db'), \
                patch.object(assistant_module, 'init_memory_bank'), \
                patch.object(assistant_module, 'recall_facts', return_value='No saved facts found.'):
            assistant = assistant_module.MaximusAssistant()
            for call in (None, {'function': None}, {'function': {'name': []}},
                         {'function': {'name': 'get_system_status', 'arguments': {}}}):
                with self.subTest(call=call), \
                        patch.object(assistant_module, 'execute_tool_call', side_effect=RuntimeError('PRIVATE EXCEPTION')), \
                        patch.object(assistant_module, 'query_ollama', side_effect=[
                            {'tool_calls': [call]}, {'content': 'Done.'}]) as query:
                    reply = assistant.process_input('Check system status')
                    errors = [json.loads(m['content']) for m in query.call_args.args[0] if m.get('role') == 'tool']
                    self.assertEqual(errors[-1]['status'], 'error')
                    self.assertIn("couldn't", reply)
                    self.assertNotIn('PRIVATE EXCEPTION', str(errors))

    def test_storage_failure_does_not_escape_daemon_or_hold_response_lock(self):
        from app import main
        with patch.object(main, 'LOG_CONVERSATION', False), patch.object(main, '_shutdown', None):
            assistant = Mock()
            assistant.process_input.side_effect = sqlite3.OperationalError('private path')
            self.assertIn('not retried', main._respond(assistant, 'fixture', source='text'))
            assistant.process_input.side_effect = None
            assistant.process_input.return_value = 'recovered'
            self.assertEqual(main._respond(assistant, 'fixture', source='text'), 'recovered')

    def test_long_prompt_and_unavailable_fact_bank_do_not_crash_model_request(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(db, 'DB_PATH', Path(directory) / 'chat.db'), \
                patch.object(assistant_module, 'init_memory_bank'):
            assistant = assistant_module.MaximusAssistant()
            for failure in (False, True):
                with patch.object(assistant_module, 'recall_facts',
                                  side_effect=sqlite3.OperationalError('locked') if failure else None,
                                  return_value='No saved facts found.') as recall, \
                        patch.object(assistant_module, 'query_ollama', return_value={'content': 'Answer'}) as query:
                    self.assertEqual(assistant.process_input('x' * 8000), 'Answer')
                    self.assertEqual(len(recall.call_args.args[0]), 2000)
                    self.assertEqual(len(query.call_args.args[0][-1]['content']), 8000)
            with patch.object(assistant_module, 'recall_facts', return_value='No saved facts'), \
                    patch.object(assistant_module, 'query_ollama', return_value={'content': 12}):
                self.assertIn("couldn't read", assistant.process_input('test'))


class TransportTests(unittest.TestCase):
    def test_session_client_rejects_missing_or_wrong_response_types(self):
        for response in ({}, {'response': None}, {'response': []}):
            body = json.dumps({'session_id': 'fixture', **response}).encode()
            with patch.object(ipc, 'exchange', return_value=body), self.assertRaisesRegex(RuntimeError, 'invalid reply'):
                ipc.send_session_command('test', 'fixture')

    def test_client_send_and_receive_failures_are_contained_without_retry(self):
        for failing in ('sendall', 'recv'):
            connection = Mock()
            connection.__enter__ = Mock(return_value=connection)
            connection.__exit__ = Mock(return_value=False)
            getattr(connection, failing).side_effect = TimeoutError()
            with patch.object(ipc.socket, 'socket', return_value=connection), self.assertRaisesRegex(RuntimeError, 'not retried'):
                ipc.exchange(b'test\n')
            connection.connect.assert_called_once()
            self.assertTrue(connection.settimeout.called)

    def test_failed_listener_thread_start_releases_socket_and_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'test.sock'
            server = ipc.TextIpcServer(lambda text: text, path)
            with patch('threading.Thread.start', side_effect=RuntimeError('thread limit')), self.assertRaises(RuntimeError):
                server.start()
            self.assertFalse(path.exists())
            self.assertIsNone(server._lock_fd)
            replacement = ipc.TextIpcServer(lambda text: text, path)
            replacement.start()
            try:
                self.assertEqual(ipc.exchange(b'hello\n', path), b'hello')
            finally:
                replacement.stop()

    def test_handler_bad_result_and_disconnected_client_do_not_kill_listener(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'test.sock'
            server = ipc.TextIpcServer(lambda text: None, path)
            server.start()
            try:
                self.assertIn(b'invalid reply', ipc.exchange(b'hello\n', path))
                server.handler = lambda text: 'recovered'
                self.assertEqual(ipc.exchange(b'hello\n', path), b'recovered')
            finally:
                server.stop()

    def test_server_send_deadline_with_nonreading_client(self):
        reader, writer = ipc.socket.socketpair()
        try:
            reader.sendall(b'test\n')
            server = ipc.TextIpcServer(lambda text: 'x' * (4 * 1024 * 1024))
            start = time.monotonic()
            with patch.object(ipc, 'IO_TIMEOUT', 0.03):
                server._handle_connection(writer)
            self.assertLess(time.monotonic() - start, 0.4)
        finally:
            reader.close()
            writer.close()


class ProcessTests(unittest.TestCase):
    def test_exited_leader_descendants_are_owned_and_children_are_reaped(self):
        source = r'''
import os, signal, sys, time
from utils import processes
# Exited direct children must be reaped even without another spawn or shutdown.
quick = processes.Popen([sys.executable, '-c', 'pass'])
for _ in range(100):
    if quick.returncode is not None: break
    time.sleep(.01)
assert quick.returncode == 0
try: os.waitpid(quick.pid, os.WNOHANG)
except ChildProcessError: pass
else: raise AssertionError('child not reaped')
# Forked descendant stays in the private group after its launcher exits.
code = "import os,signal,time; child=os.fork(); " \
       "signal.signal(signal.SIGTERM,signal.SIG_IGN); " \
       "print(child,flush=True) if child else None; " \
       "os._exit(0) if child else time.sleep(60)"
leader = processes.Popen([sys.executable, '-u', '-c', code], stdout=processes.PIPE, text=True)
child = int(leader.stdout.readline())
try:
    leader.wait(timeout=2)
    time.sleep(.15)
    assert leader in processes.CHILD_PROCESSES
    processes.terminate_children()
    for _ in range(100):
        try: os.kill(child, 0)
        except ProcessLookupError: break
        time.sleep(.01)
    else: raise AssertionError('descendant survived')
finally:
    try: os.killpg(leader.pid, signal.SIGKILL)
    except ProcessLookupError: pass
    leader.stdout.close()
'''
        result = subprocess.run([sys.executable, '-c', source], capture_output=True, text=True, timeout=6)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
