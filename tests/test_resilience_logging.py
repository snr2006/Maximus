"""Network interruption, dead sockets, and real file rollover checks; no audio."""

import errno
import fcntl
import http.client
import io
import json
import logging
import threading
import socket
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from models import llm
from scripts.install_local_services import SERVICES, service_config
from utils import ipc
from utils.logging_config import MAX_LOG_BYTES, LOG_BACKUP_COUNT, LogStream, PrivateRotatingFileHandler, setup_service_logging


def request(path):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(2)
        client.connect(str(path))
        client.sendall(b"time\n")
        return client.recv(1024).decode()


class NetworkTests(unittest.TestCase):
    def tearDown(self):
        llm.clear_cancellation()

    def test_ipv4_and_network_failures_are_reported_without_sticking_generation(self):
        self.assertEqual(llm.OLLAMA_URL, "http://127.0.0.1:11434/api/chat")
        for error in (ConnectionResetError("wake reset"), OSError(errno.ENETDOWN, "network changed"),
                      http.client.IncompleteRead(b"partial"), http.client.RemoteDisconnected("sleep")):
            with self.subTest(error=type(error).__name__), patch.object(llm, "_local_urlopen", side_effect=error):
                with self.assertRaises(llm.OllamaError):
                    llm.query_ollama([])
                self.assertTrue(llm._generation_idle.is_set())
                with self.assertRaises(llm.OllamaError):
                    llm._post({}, 1)

    def test_midstream_failure_and_early_eof_do_not_return_a_successful_partial_reply(self):
        class BrokenStream(io.BytesIO):
            def __next__(self):
                if self.tell():
                    raise ConnectionResetError("sleep interrupted stream")
                return super().__next__()
        first = json.dumps({"message": {"content": "partial"}}).encode() + b"\n"
        for response in (BrokenStream(first), io.BytesIO(first)):
            with patch.object(llm, "_local_urlopen", return_value=response):
                with self.assertRaises(llm.OllamaError):
                    llm.query_ollama([])
                self.assertTrue(llm._generation_idle.is_set())
        done = io.BytesIO(json.dumps({"message": {"content": "recovered"}, "done": True}).encode() + b"\n")
        with patch.object(llm, "_local_urlopen", return_value=done):
            self.assertEqual(llm.query_ollama([])["content"], "recovered")

    def test_local_inference_bypasses_changed_system_proxy_environment(self):
        class LocalHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.dumps({"message": {"content": "loopback reply"}, "done": True}).encode() + b"\n"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def log_message(self, *_):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), LocalHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.object(llm, "OLLAMA_URL", f"http://127.0.0.1:{server.server_port}/api/chat"), patch.dict(
                "os.environ", {"http_proxy": "http://unreachable.invalid:9", "no_proxy": ""}
            ):
                self.assertEqual(llm.query_ollama([])["content"], "loopback reply")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


class SocketTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "ipc.sock"

    def test_dead_socket_is_unlinked_and_rebound_but_live_servers_and_files_are_preserved(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as dead:
            dead.bind(str(self.path))
        server = ipc.TextIpcServer(lambda _: "ready", self.path)
        server.start()
        self.addCleanup(server.stop)
        self.assertEqual(request(self.path), "ready")
        duplicate = ipc.TextIpcServer(lambda _: "wrong", self.path)
        with self.assertRaises(RuntimeError):
            duplicate.start()
        duplicate.stop()
        self.assertEqual(request(self.path), "ready")
        server.stop()
        self.path.write_text("preserve this file")
        with self.assertRaises(RuntimeError):
            ipc.TextIpcServer(lambda _: "wrong", self.path).start()
        self.assertEqual(self.path.read_text(), "preserve this file")

    def test_bind_race_retries_after_explicit_dead_socket_cleanup(self):
        original = socket.socket.bind
        first = True
        def racing_bind(listener, path):
            nonlocal first
            if first:
                first = False
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as dead:
                    original(dead, path)
                raise OSError(errno.EADDRINUSE, "dead socket appeared")
            return original(listener, path)
        server = ipc.TextIpcServer(lambda _: "rebound", self.path)
        with patch.object(socket.socket, "bind", racing_bind), patch.object(ipc.os, "unlink", wraps=ipc.os.unlink) as unlink:
            server.start()
            self.addCleanup(server.stop)
            unlink.assert_called_with(self.path)
        self.assertEqual(request(self.path), "rebound")

    def test_accept_failure_reopens_listener_instead_of_killing_the_serving_thread(self):
        server = ipc.TextIpcServer(lambda _: "recovered", self.path)
        server.start()
        self.addCleanup(server.stop)
        server._socket.close()  # Simulate an invalid descriptor after wake.
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            try:
                if request(self.path) == "recovered":
                    break
            except OSError:
                time.sleep(0.05)
        else:
            self.fail("IPC listener did not recover")
        self.assertTrue(server._thread.is_alive())

    def test_removed_socket_path_is_rebound_while_the_process_keeps_running(self):
        server = ipc.TextIpcServer(lambda _: "still available", self.path)
        server.start()
        self.addCleanup(server.stop)
        self.path.unlink()  # The descriptor is valid, but clients cannot reach it.
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            try:
                if request(self.path) == "still available":
                    break
            except OSError:
                time.sleep(0.05)
        else:
            self.fail("IPC listener did not restore its missing pathname")
        self.assertTrue(server._thread.is_alive())
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_session_transport_needs_no_dns_or_network_interface(self):
        received = []

        def handle(command, session, **options):
            received.append((command, session, options))
            return "local reply"

        server = ipc.TextIpcServer(lambda _: "legacy reply", self.path, session_handler=handle)
        server.start()
        self.addCleanup(server.stop)
        with patch.object(socket, "getaddrinfo", side_effect=OSError(errno.ENETDOWN, "Wi-Fi down")), \
             patch.dict("os.environ", {"http_proxy": "http://unreachable.invalid:9", "no_proxy": ""}):
            self.assertEqual(ipc.send_session_command("question", "saved-chat", self.path), "local reply")
            self.assertEqual(ipc.send_session_command("private question", "incognito-chat", self.path,
                                                     incognito=True, history=[]), "local reply")
        self.assertEqual(received, [("question", "saved-chat", {}),
                                    ("private question", "incognito-chat", {"incognito": True, "history": []})])

    def test_runtime_recovery_preserves_an_unrelated_replacement_file(self):
        server = ipc.TextIpcServer(lambda _: "ready", self.path)
        server.start()
        self.addCleanup(server.stop)
        self.path.unlink()
        self.path.write_text("unrelated replacement")
        with self.assertLogs("maximus.ipc", level="WARNING"):
            deadline = time.monotonic() + 3
            while server._socket is not None and time.monotonic() < deadline:
                time.sleep(0.05)
        self.assertIsNone(server._socket)
        self.assertTrue(server._thread.is_alive())
        server.stop()
        self.assertEqual(self.path.read_text(), "unrelated replacement")


class RotationTests(unittest.TestCase):
    def make_logger(self, path):
        logger = logging.Logger("isolated.rotation", logging.INFO)
        handler = PrivateRotatingFileHandler(path, maxBytes=100, backupCount=3, encoding="utf-8")
        logger.addHandler(handler)
        self.addCleanup(handler.close)
        return logger, handler

    def test_locked_rollover_keeps_service_alive_and_retries_queued_records(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "service.log"
            logger, handler = self.make_logger(path)
            logger.info("x" * 70)
            with patch.object(handler, "rotate", side_effect=PermissionError("locked during restart")), patch("sys.stderr", io.StringIO()) as errors:
                logger.info("waiting record " + "y" * 50)
                self.assertEqual(errors.getvalue(), "")
                self.assertLessEqual(path.stat().st_size, 100)
            logger.info("recovered")
            self.assertEqual(len(handler._pending), 0)
            contents = "".join(file.read_text() for file in Path(directory).glob("service.log*.*") if not file.name.endswith("lock")) + path.read_text()
            self.assertIn("waiting record", contents)
            self.assertIn("recovered", contents)

    def test_log_open_lock_is_delayed_and_recovers_without_stderr_recursion(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "service.log"
            with patch.object(PrivateRotatingFileHandler, "_open", side_effect=PermissionError("temporarily locked")):
                logger, handler = self.make_logger(path)
                with patch("sys.stderr", io.StringIO()) as errors:
                    logger.info("queued at startup")
                    self.assertEqual(errors.getvalue(), "")
            logger.info("filesystem recovered")
            self.assertIn("queued at startup", path.read_text())
            self.assertIn("filesystem recovered", path.read_text())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_advisory_restart_lock_is_nonblocking_and_pending_records_are_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "service.log"
            logger, handler = self.make_logger(path)
            with path.with_name("service.log.lock").open("w") as owner:
                fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
                for index in range(90):
                    logger.info("record %d", index)
                self.assertFalse(path.exists())
                self.assertEqual(len(handler._pending), 64)
                fcntl.flock(owner, fcntl.LOCK_UN)
            logger.info("lock released")
            self.assertEqual(len(handler._pending), 0)
            self.assertIn("lock released", path.read_text())
            self.assertFalse(path.with_name("service.log.4").exists())

    def test_restarting_writer_reopens_the_active_log_after_another_writer_rotates(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "service.log"
            old_logger, old = self.make_logger(path)
            new_logger, new = self.make_logger(path)
            old_logger.info("old startup " + "a" * 55)
            old_inode = path.stat().st_ino
            new_logger.info("new writer " + "b" * 55)
            self.assertNotEqual(path.stat().st_ino, old_inode)
            old_logger.info("old shutting down")
            self.assertIn("old shutting down", path.read_text())
            self.assertEqual(old.stream.fileno() >= 0, True)

    def test_write_and_flush_locks_retain_records_until_the_next_log_event(self):
        for operation in ("write", "flush"):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "service.log"
                logger, handler = self.make_logger(path)
                handler.maxBytes = 1000
                logger.info("startup")
                stream = handler.stream

                class LockedStream:
                    def __getattr__(self, name):
                        if name == operation:
                            def fail(*_args):
                                raise PermissionError("restart lock")
                            return fail
                        return getattr(stream, name)

                handler.stream = LockedStream()
                logger.info("retained record")
                self.assertEqual(len(handler._pending), 1)
                logger.info("recovered")
                self.assertEqual(len(handler._pending), 0)
                self.assertIn("retained record", path.read_text())
                self.assertIn("recovered", path.read_text())

    def test_each_service_rotates_prints_and_errors_with_three_backups(self):
        root_logger = logging.getLogger()
        old_handlers, old_level = root_logger.handlers[:], root_logger.level
        root_logger.handlers = []
        try:
            with tempfile.TemporaryDirectory() as directory:
                for service, filename in (("assistant", "maximus_daemon.log"), ("web", "com.maximus.web.err.log"), ("watch", "com.maximus.dev-watch.err.log")):
                    handler = setup_service_logging(service, root=Path(directory), capture_output=False)
                    self.assertEqual(handler.maxBytes, MAX_LOG_BYTES)
                    self.assertEqual(handler.backupCount, LOG_BACKUP_COUNT)
                    handler.maxBytes = 240
                    stream = LogStream(logging.getLogger("maximus.test"), logging.ERROR)
                    for number in range(10):
                        stream.write(f"record {number}: " + "x" * 100 + "\n")
                    stream.flush()
                    handler.flush()
                    path = Path(directory) / "logs" / filename
                    self.assertTrue(path.exists())
                    self.assertTrue(path.with_name(filename + ".3").exists())
                    self.assertFalse(path.with_name(filename + ".4").exists())
                    self.assertIn("record 9", path.read_text())
                    self.assertTrue(all(file.stat().st_size <= 240 for file in path.parent.glob(filename + "*")))
                    self.assertTrue(all(file.stat().st_mode & 0o777 == 0o600
                                        for file in path.parent.glob(filename + "*")))
        finally:
            for handler in root_logger.handlers:
                handler.close()
            root_logger.handlers, root_logger.level = old_handlers, old_level

    def test_launchd_does_not_bypass_python_rotation_with_an_append_descriptor(self):
        for label, wrapper in SERVICES.items():
            config = service_config(label, wrapper)
            self.assertEqual(config["StandardOutPath"], "/dev/null")
            self.assertEqual(config["StandardErrorPath"], "/dev/null")

    def test_launchd_keeps_local_services_alive_after_clean_exits_without_network_state(self):
        for label, wrapper in SERVICES.items():
            with self.subTest(label=label):
                config = service_config(label, wrapper)
                self.assertIs(config["KeepAlive"], True)
                self.assertNotIn("NetworkState", config)


if __name__ == "__main__":
    unittest.main()
