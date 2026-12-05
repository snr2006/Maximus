"""Isolated termination/deadline checks; no real service, chat, tool or audio calls."""

import ast
import io
import json
import os
from pathlib import Path
import select
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch

from app import desktop, desktop_hotkey, web_ui
from models import llm
from utils import ipc, network, processes
from utils.lifecycle import ShutdownManager

ROOT = Path(__file__).resolve().parents[1]


class ShutdownTests(unittest.TestCase):
    def test_cocoa_signal_callback_does_not_raise_system_exit_through_objc(self):
        desktop_shutdown = ShutdownManager(Mock(), exit_on_signal=False)
        with patch.object(desktop_shutdown, 'shutdown') as cleanup, patch('builtins.print'):
            desktop_shutdown.graceful_shutdown(signal.SIGTERM, None)
        cleanup.assert_called_once_with()
        daemon_shutdown = ShutdownManager(Mock())
        with patch.object(daemon_shutdown, 'shutdown'), patch('builtins.print'):
            with self.assertRaises(SystemExit) as exit_status:
                daemon_shutdown.graceful_shutdown(signal.SIGTERM, None)
        self.assertEqual(exit_status.exception.code, 0)

    def test_tracked_subprocess_retains_run_contract(self):
        result = processes.run([sys.executable, '-c', 'import sys; print(sys.stdin.read().upper())'],
                               input='hello', text=True, capture_output=True, timeout=2, check=True)
        self.assertEqual(result.stdout, 'HELLO\n')
        self.assertEqual(result.returncode, 0)
        with self.assertRaises(subprocess.CalledProcessError) as failure:
            processes.run([sys.executable, '-c', 'import sys; print("failed"); sys.exit(3)'],
                          text=True, capture_output=True, timeout=2, check=True)
        self.assertEqual(failure.exception.returncode, 3)
        self.assertEqual(failure.exception.stdout, 'failed\n')
        with self.assertRaises(subprocess.TimeoutExpired):
            processes.run([sys.executable, '-c', 'import time; time.sleep(60)'], timeout=0.05)

    def test_all_signals_release_owned_socket_and_children_in_under_one_second(self):
        # A deliberately stuck non-daemon third-party thread exercises the final
        # exit deadline too; it must never veto interpreter shutdown.
        source = r'''
import json, signal, sys, threading
from pathlib import Path
from core.daemon import install_shutdown
from utils.ipc import TextIpcServer
from utils import processes
server = TextIpcServer(lambda text: threading.Event().wait(), Path(sys.argv[1]))
server.start()
child = processes.Popen([sys.executable, '-u', '-c',
    'import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print("ready", flush=True); time.sleep(60)'],
    stdout=processes.PIPE, text=True)
assert child.stdout.readline().strip() == 'ready'
install_shutdown(lambda: server.stop(timeout=0))
threading.Thread(target=lambda: threading.Event().wait(), daemon=False).start()
print(json.dumps({'child': child.pid}), flush=True)
threading.Event().wait()
'''
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=sig), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'ipc.sock'
                process = subprocess.Popen([sys.executable, '-u', '-c', source, str(path)],
                                           cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                child_pid = None
                try:
                    self.assertTrue(select.select([process.stdout], [], [], 5)[0])
                    child_pid = json.loads(process.stdout.readline())['child']
                    with socket.socket(socket.AF_UNIX) as stalled:
                        stalled.settimeout(1)
                        stalled.connect(str(path))
                        stalled.sendall(b'partial command')
                        start = time.monotonic()
                        process.send_signal(sig)
                        stdout, stderr = process.communicate(timeout=2)
                        elapsed = time.monotonic() - start
                        self.assertEqual(process.returncode, 0, stderr)
                        self.assertLess(elapsed, 1.0)
                        self.assertFalse(path.exists())
                        self.assertEqual(stalled.recv(32), b'')
                        with self.assertRaises(ProcessLookupError):
                            os.kill(child_pid, 0)
                        self.assertIn('termination signal', stdout)
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.communicate(timeout=2)
                    if child_pid is not None:
                        try:
                            os.kill(child_pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass

    def test_daemon_entrypoint_registers_before_startup_and_never_waits_for_generation(self):
        from app import main
        manager = Mock(stopping=True)
        order = []
        def install(cleanup):
            order.append('signals')
            return manager
        with patch.object(main, 'install_shutdown', side_effect=install), \
                patch.object(main, 'claim_instance', return_value=Mock()), \
                patch.object(main, 'start_feature_runtime', side_effect=lambda: order.append('features')), \
                patch.object(main, 'SILENT_MODE', True), patch.object(main, 'DAEMON_MODE', True), \
                patch.object(main, '_shutdown', None), \
                patch.object(main, 'start_silent_daemon', side_effect=lambda: order.append('daemon')):
            main.start()
        self.assertEqual(order, ['signals', 'features', 'daemon'])
        with patch.object(main, '_ipc_server') as server, patch.object(main, '_voice_listener') as voice, \
                patch.object(main, 'stop_feature_runtime') as watcher, \
                patch.object(main, 'request_cancellation') as cancel, \
                patch.object(main, 'unload_model') as unload:
            main._cleanup_runtime()
        server.stop.assert_called_once_with(timeout=0)
        voice.stop.assert_called_once_with()
        watcher.assert_called_once_with(timeout=0)
        cancel.assert_not_called()
        unload.assert_not_called()
        llm.clear_cancellation()

    def test_hotkey_stop_does_not_wait_for_native_start_lock(self):
        monitor = desktop_hotkey.HotkeyMonitor(Mock())
        held, release = threading.Event(), threading.Event()
        def hold():
            with monitor.lock:
                held.set()
                release.wait(2)
        thread = threading.Thread(target=hold, daemon=True)
        thread.start()
        self.assertTrue(held.wait(1))
        try:
            start = time.monotonic()
            monitor.stop()
            self.assertLess(time.monotonic() - start, 0.1)
        finally:
            release.set()
            thread.join(1)

    def test_runtime_threads_explicitly_set_daemon(self):
        for directory in ('app', 'core', 'models', 'utils', 'voice'):
            for path in (ROOT / directory).glob('*.py'):
                for node in ast.walk(ast.parse(path.read_text())):
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'Thread':
                        daemon = next((kw.value for kw in node.keywords if kw.arg == 'daemon'), None)
                        self.assertIsInstance(daemon, ast.Constant, str(path))
                        self.assertIs(daemon.value, True, str(path))


class DeadlineTests(unittest.TestCase):
    def test_stalled_and_slow_drip_ipc_reads_have_total_deadlines(self):
        for drip in (False, True):
            with self.subTest(drip=drip), _socket_pair() as pair:
                reader, writer = pair
                stop = threading.Event()
                def write():
                    while not stop.wait(0.01):
                        if drip:
                            try:
                                writer.sendall(b'x')
                            except OSError:
                                return
                thread = threading.Thread(target=write, daemon=True)
                thread.start()
                try:
                    with patch.object(ipc, 'IO_TIMEOUT', 0.08):
                        start = time.monotonic()
                        with self.assertRaises(TimeoutError):
                            ipc.read_response(reader)
                        self.assertLess(time.monotonic() - start, 0.25)
                finally:
                    stop.set()
                    thread.join(1)

    def test_stop_closes_accepted_reads_and_active_handler_connections(self):
        with tempfile.TemporaryDirectory() as directory:
            started, release = threading.Event(), threading.Event()
            def handle(text):
                started.set()
                release.wait(2)
                return text
            path = Path(directory) / 'ipc.sock'
            server = ipc.TextIpcServer(handle, path)
            server.start()
            try:
                with socket.socket(socket.AF_UNIX) as connection:
                    connection.connect(str(path))
                    connection.sendall(b'hello\n')
                    self.assertTrue(started.wait(1))
                    start = time.monotonic()
                    server.stop()
                    self.assertLess(time.monotonic() - start, 0.5)
                    connection.settimeout(0.2)
                    self.assertEqual(connection.recv(32), b'')
                    self.assertFalse(path.exists())
            finally:
                release.set()
                server.stop()

    def test_slow_http_headers_and_body_cannot_extend_total_budget(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                try:
                    if self.path == '/headers':
                        time.sleep(0.3)
                    self.send_response(200)
                    self.end_headers()
                    for _ in range(40):
                        self.wfile.write(b'x')
                        self.wfile.flush()
                        time.sleep(0.01)
                except OSError:
                    pass
            def log_message(self, *_):
                pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            for path in ('/headers', '/body'):
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                def read():
                    with network.open_url(opener.open, f'http://127.0.0.1:{server.server_port}{path}') as response:
                        return response.read()
                with self.subTest(path=path):
                    start = time.monotonic()
                    with self.assertRaises(TimeoutError):
                        network.run_http(read, 0.08)
                    self.assertLess(time.monotonic() - start, 0.25)
        finally:
            server.shutdown()
            server.server_close()

    def test_llm_runs_on_daemon_worker_and_returns_deadline_error(self):
        llm.clear_cancellation()
        release = threading.Event()
        def opening(*args, **kwargs):
            self.assertIsNot(threading.current_thread(), threading.main_thread())
            self.assertTrue(threading.current_thread().daemon)
            release.wait(1)
            return io.BytesIO(b'{"message":{"content":"late"},"done":true}\n')
        fragments = []
        try:
            # The whole call is bounded by GENERATION_TIMEOUT (it was REQUEST_TIMEOUT before the December 2026 audit).
            with patch.object(llm, 'GENERATION_TIMEOUT', 0.05), patch.object(llm, '_local_urlopen', side_effect=opening):
                started = time.monotonic()
                with self.assertRaises(llm.GenerationTimeout):
                    llm.query_ollama([], on_text=fragments.append)
                self.assertLess(time.monotonic() - started, 0.5)
        finally:
            release.set()
            llm._generation_idle.wait(1)
        self.assertEqual(fragments, [])
        # Silence while streaming stays at 15 s; loading + prompt evaluation and the whole call have their own caps.
        self.assertEqual(llm.REQUEST_TIMEOUT, 15)
        self.assertEqual(llm.UNLOAD_TIMEOUT, 15)
        self.assertEqual((llm.FIRST_TOKEN_TIMEOUT, llm.GENERATION_TIMEOUT), (90, 150))

    def test_busy_http_requests_and_deletions_do_not_wait_or_run_tools(self):
        with web_ui.CHAT_LOCK, patch.object(web_ui, 'send_session_command') as send, \
                patch.object(web_ui.memory, 'delete_session') as delete:
            for action in (lambda: web_ui.chat('test', web_ui.ChatInput(command='test')),
                           lambda: web_ui.remove_session('test')):
                with self.assertRaises(web_ui.HTTPException) as failure:
                    action()
                self.assertEqual(failure.exception.status_code, 409)
            send.assert_not_called()
            delete.assert_not_called()


from contextlib import contextmanager


from tests import isolation


def setUpModule():
    isolation.module_setup('stability')


def tearDownModule():
    isolation.module_teardown('stability')


@contextmanager
def _socket_pair():
    left, right = socket.socketpair()
    try:
        yield left, right
    finally:
        left.close()
        right.close()
