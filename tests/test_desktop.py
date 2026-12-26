"""Native-client regressions using mock GUI/Chrome and isolated loopback services."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from app import desktop, web_ui
from memory import db
from utils import evaluation_reports


def local_get(url, headers=None):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(urllib.request.Request(url, headers=headers or {}), timeout=2)


class DesktopServerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        db_patch = patch.object(db, "DB_PATH", self.directory / "desktop-test.db")
        db_patch.start()
        self.addCleanup(db_patch.stop)

    def start_server(self):
        server = desktop.DesktopServer(0)
        self.addCleanup(server.stop)
        server.start()
        return server

    def test_ephemeral_server_binds_ipv4_without_dns_or_proxy_and_serves_ui(self):
        real_lookup = socket.getaddrinfo

        def numeric_lookup(host, *args, **kwargs):
            self.assertEqual(host, "127.0.0.1")
            return real_lookup(host, *args, **kwargs)

        with patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:1", "HTTP_PROXY": "http://127.0.0.1:1"}), \
                patch.object(socket, "getaddrinfo", side_effect=numeric_lookup), \
                patch.object(socket, "gethostbyname", side_effect=AssertionError("DNS is forbidden")):
            server = self.start_server()
            self.assertTrue(server.thread.daemon)
            self.assertTrue(server.thread.is_alive())
            self.assertTrue(server.ready.is_set())
            self.assertEqual(server.server.config.host, "127.0.0.1")
            with local_get(server.url + "/health") as response:
                self.assertEqual(json.load(response), {"service": "maximus-web", "transport": "unix"})
            with local_get(server.url + "/") as response:
                page = response.read().decode()
                self.assertIn(web_ui.TOKEN, page)
                self.assertIn("media-src 'none'", response.headers["Content-Security-Policy"])
            with local_get(server.url + "/assets/chat.js") as response:
                self.assertEqual(response.status, 200)
            with local_get(server.url + "/api/sessions", {"X-Maximus-Token": web_ui.TOKEN}) as response:
                self.assertEqual(json.load(response), [])
            server.stop()
            self.assertFalse(server.thread.is_alive())
            self.assertTrue(db.DB_PATH.is_relative_to(self.directory))
            self.assertTrue(db.DB_PATH.is_file())

    def test_reused_service_stays_alive_when_desktop_closes(self):
        owner = self.start_server()
        reused = desktop.DesktopServer(owner.port)
        self.addCleanup(reused.stop)
        reused.start()
        self.assertTrue(reused.ready.is_set())
        self.assertIsNone(reused.server)
        reused.stop()
        self.assertTrue(owner.thread.is_alive())
        self.assertTrue(desktop.is_maximus_server(owner.url))

    def test_independent_desktop_and_web_servers_share_sessions_and_survive_web_restart(self):
        background = self.start_server()
        native = self.start_server()
        self.assertNotEqual(background.port, native.port)
        self.assertIsNotNone(background.server)
        self.assertIsNotNone(native.server)
        self.assertTrue(background.thread.is_alive())
        self.assertTrue(native.thread.is_alive())
        headers = {"X-Maximus-Token": web_ui.TOKEN, "Content-Type": "application/json"}
        create = urllib.request.Request(native.url + "/api/sessions",
                                        data=json.dumps({"title": "Native shared session"}).encode(),
                                        headers=headers, method="POST")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(create, timeout=2) as response:
            session = json.load(response)
        with local_get(background.url + "/api/sessions", headers) as response:
            self.assertEqual(json.load(response), [session])
        with local_get(background.url + f"/api/sessions/{session['session_id']}/messages", headers) as response:
            self.assertEqual(json.load(response), [])
        background.stop()
        self.assertFalse(background.thread.is_alive())
        self.assertTrue(native.thread.is_alive())
        self.assertTrue(desktop.is_maximus_server(native.url))
        restarted = desktop.DesktopServer(background.port)
        self.addCleanup(restarted.stop)
        restarted.start()
        self.assertIsNotNone(restarted.server)
        self.assertTrue(restarted.thread.is_alive())
        self.assertTrue(native.thread.is_alive())
        with local_get(restarted.url + "/api/sessions", headers) as response:
            self.assertEqual(json.load(response), [session])
        native.stop()
        self.assertFalse(native.thread.is_alive())
        self.assertTrue(desktop.is_maximus_server(restarted.url))
        with local_get(restarted.url + "/api/sessions", headers) as response:
            self.assertEqual(json.load(response), [session])

    def test_foreign_service_is_not_displayed_or_stopped(self):
        class ForeignHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = b'{"service": "something-else", "transport": "unix"}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        foreign = ThreadingHTTPServer(("127.0.0.1", 0), ForeignHandler)
        worker = threading.Thread(target=foreign.serve_forever, daemon=True)
        worker.start()

        def close_foreign():
            foreign.shutdown()
            foreign.server_close()
            worker.join(2)

        self.addCleanup(close_foreign)
        backend = desktop.DesktopServer(foreign.server_port)
        self.addCleanup(backend.stop)
        with self.assertRaisesRegex(RuntimeError, "Unable to start"):
            backend.start()
        self.assertFalse(backend.thread.is_alive())
        self.assertFalse(backend.ready.is_set())
        self.assertIsNone(backend.server)
        with local_get(backend.url + "/health") as response:
            self.assertEqual(json.load(response)["service"], "something-else")
        self.assertFalse(db.DB_PATH.exists())

    def test_startup_failure_releases_socket(self):
        backend = desktop.DesktopServer(0)
        self.addCleanup(backend.stop)
        with patch.object(web_ui.memory, "init_db", side_effect=OSError("temporarily unavailable")), \
                self.assertLogs("uvicorn.error", level="ERROR"):
            with self.assertRaises(RuntimeError):
                backend.start()
        self.assertFalse(backend.thread.is_alive())
        self.assertFalse(backend.ready.is_set())
        self.assertFalse(db.DB_PATH.exists())
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", backend.port))

    def test_readiness_timeout_stops_owned_server_and_releases_socket(self):
        class StalledServer:
            started = False
            should_exit = False
            sockets = None

            def run(self, *, sockets):
                self.sockets = sockets
                while not self.should_exit:
                    time.sleep(0.005)

        stalled = StalledServer()
        backend = desktop.DesktopServer(0)
        self.addCleanup(backend.stop)
        with patch("uvicorn.Config"), patch("uvicorn.Server", return_value=stalled):
            with self.assertRaisesRegex(RuntimeError, "did not become ready"):
                backend.start(timeout=0.08)
        self.assertTrue(stalled.should_exit)
        self.assertFalse(backend.thread.is_alive())
        self.assertTrue(backend.stop_requested.is_set())
        self.assertIsNotNone(stalled.sockets)
        self.assertEqual(stalled.sockets[0].fileno(), -1)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", backend.port))

    def test_invalid_ports_are_rejected_before_thread_or_gui_start(self):
        for port in (-1, 65536):
            with self.subTest(port=port), self.assertRaises(ValueError):
                desktop.DesktopServer(port)


class DesktopWindowTests(unittest.TestCase):
    def setUp(self):
        instance = patch.object(desktop, "DesktopInstance")
        self.instance_factory = instance.start()
        self.addCleanup(instance.stop)
        self.instance_factory.return_value.acquire.return_value = True
        services = patch.object(desktop, "DesktopServices")
        self.services_factory = services.start()
        self.addCleanup(services.stop)
        controller = patch.object(desktop, "DesktopController")
        self.controller_factory = controller.start()
        self.addCleanup(controller.stop)
        cleanup = patch.object(desktop.subprocess, "terminate_children")
        cleanup.start()
        self.addCleanup(cleanup.stop)

    def mocked_window(self, failure=None):
        calls = []
        handlers = []

        class LoadedEvent:
            def __init__(self, loaded=True):
                self.loaded = loaded
                self.handlers = []

            def __iadd__(self, callback):
                self.handlers.append(callback)
                if self.loaded:
                    calls.append("attach_links")
                    handlers.append(callback)
                return self

        window = Mock(events=types.SimpleNamespace(loaded=LoadedEvent(),
                      before_show=LoadedEvent(False), shown=LoadedEvent(False),
                      closing=LoadedEvent(False)))
        backend = Mock(url="http://127.0.0.1:8765")
        navigated = threading.Event()
        injected = threading.Event()
        def server_start():
            self.assertIsNot(threading.current_thread(), threading.main_thread())
            self.assertTrue(threading.current_thread().daemon)
            calls.append("server_start")
        backend.start.side_effect = server_start
        window.load_url.side_effect = lambda *_: navigated.set()
        window.run_js.side_effect = lambda *_: injected.set()
        backend.stop.side_effect = lambda: calls.append("server_stop")
        fake_webview = types.ModuleType("webview")
        fake_webview.settings = {}
        fake_webview.__path__ = []
        from webview import menu as real_menu
        fake_webview.menu = real_menu

        def create_window(*_args, **_kwargs):
            self.assertIs(threading.current_thread(), threading.main_thread())
            calls.append("create_window")
            return window

        def gui_start(**_kwargs):
            self.assertIs(threading.current_thread(), threading.main_thread())
            calls.append("gui_start")
            for handler in window.events.before_show.handlers:
                handler()
            self.assertTrue(navigated.wait(2))
            for handler in handlers:
                handler()
            self.assertTrue(injected.wait(2))
            for thread in threading.enumerate():
                if thread.name == "maximus-desktop-links":
                    thread.join(2)
            if failure:
                raise failure

        fake_webview.create_window = Mock(side_effect=create_window)
        fake_webview.start = Mock(side_effect=gui_start)
        return calls, window, backend, fake_webview

    def test_window_starts_before_server_and_network_work_is_off_main_thread(self):
        calls, window, backend, fake_webview = self.mocked_window()
        root = Path("/tmp/maximus-desktop-runtime")
        with patch.object(desktop, "configure_runtime", return_value=root), \
                patch.object(desktop, "DesktopServer", return_value=backend) as factory, \
                patch("utils.logging_config.setup_service_logging") as logging_setup, \
                patch.dict(sys.modules, {"webview": fake_webview}):
            desktop.run_desktop(8765)
        self.assertEqual(calls, ["create_window", "attach_links", "gui_start", "server_start", "server_stop"])
        factory.assert_called_once_with(8765)
        logging_setup.assert_called_once_with("web", root=root)
        args, kwargs = fake_webview.create_window.call_args
        self.assertEqual(args, ("Maximus",))
        self.assertEqual(kwargs["html"], desktop.STARTUP_HTML)
        window.load_url.assert_called_once_with("http://127.0.0.1:8765")
        self.assertEqual((kwargs["width"], kwargs["height"], kwargs["frameless"]), (1000, 800, False))
        self.assertFalse(kwargs["on_top"])
        self.assertFalse(kwargs["easy_drag"])
        self.assertFalse(kwargs["zoomable"])
        self.assertIsInstance(kwargs["js_api"], desktop.DesktopLinks)
        bridge = kwargs["js_api"]
        self.assertFalse(hasattr(bridge, "controller"))
        self.assertEqual({name for name in dir(bridge) if not name.startswith('_')},
                         {"open_external", "hide_window", "start_echo_calibration", "cancel_echo_calibration"})
        self.assertIsNotNone(bridge._calibration)
        self.assertFalse(bridge._calibration.running())
        self.assertFalse(fake_webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"])
        self.assertFalse(fake_webview.settings["ALLOW_DOWNLOADS"])
        start_kwargs = fake_webview.start.call_args.kwargs
        self.assertFalse(start_kwargs["private_mode"])
        self.assertEqual(start_kwargs["storage_path"], str(root / "data" / "desktop-profile"))
        self.assertEqual(start_kwargs["menu"][0].title, "__app__")
        self.assertEqual([item.title for item in start_kwargs["menu"][0].items],
                         ["Show Maximus", "Calibrate Room Echo…", "Cancel Echo Calibration",
                          "Restart Daemon", "Quit Completely"])
        self.assertEqual(window.run_js.call_args_list, [unittest.mock.call(desktop.CHROME_LINKS),
                         unittest.mock.call(desktop.OVERLAY_CHROME),
                         unittest.mock.call(desktop.CALIBRATION_CHROME)])
        window.evaluate_js.assert_not_called()
        self.services_factory.return_value.ensure_running.assert_called_once()
        self.controller_factory.return_value.start.assert_called_once_with()
        self.assertEqual(window.events.shown.handlers, [])
        self.controller_factory.return_value.stop.assert_called_once()
        backend.stop.assert_called_once()
        self.instance_factory.return_value.close.assert_called_once_with()

    def test_duplicate_launch_summons_before_runtime_services_or_gui_initialization(self):
        instance = self.instance_factory.return_value
        instance.acquire.return_value = False
        with patch.object(desktop, "configure_runtime") as runtime, \
                patch.object(desktop, "DesktopServer") as backend:
            desktop.run_desktop()
        instance.summon.assert_called_once_with()
        instance.close.assert_called_once_with()
        runtime.assert_not_called()
        backend.assert_not_called()
        self.services_factory.assert_not_called()
        self.controller_factory.assert_not_called()

    def test_gui_exception_always_stops_owned_backend(self):
        calls, _window, backend, fake_webview = self.mocked_window(RuntimeError("GUI initialization failed"))
        with patch.object(desktop, "configure_runtime", return_value=Path("/tmp")), \
                patch.object(desktop, "DesktopServer", return_value=backend), \
                patch("utils.logging_config.setup_service_logging"), \
                patch.dict(sys.modules, {"webview": fake_webview}), \
                self.assertRaisesRegex(RuntimeError, "GUI initialization failed"):
            desktop.run_desktop()
        self.assertEqual(calls[-1], "server_stop")
        backend.stop.assert_called_once()

    def test_window_creation_failure_does_not_start_gui_and_stops_backend(self):
        _calls, _window, backend, fake_webview = self.mocked_window()
        fake_webview.create_window.side_effect = RuntimeError("window initialization failed")
        with patch.object(desktop, "configure_runtime", return_value=Path("/tmp")), \
                patch.object(desktop, "DesktopServer", return_value=backend), \
                patch("utils.logging_config.setup_service_logging"), \
                patch.dict(sys.modules, {"webview": fake_webview}), \
                self.assertRaisesRegex(RuntimeError, "window initialization failed"):
            desktop.run_desktop()
        fake_webview.start.assert_not_called()
        backend.stop.assert_called_once()

    def test_worker_thread_is_rejected_before_runtime_or_gui_initialization(self):
        errors = []

        def worker():
            try:
                desktop.run_desktop()
            except Exception as error:
                errors.append(error)

        with patch.object(desktop, "configure_runtime") as runtime:
            thread = threading.Thread(target=worker)
            thread.start()
            thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertRegex(str(errors[0]), "main thread")
        runtime.assert_not_called()


class DesktopLinksAndRuntimeTests(unittest.TestCase):
    def setUp(self):
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        # configure_runtime() repoints the report reader at the (temporary) installation.
        reports = patch.object(evaluation_reports, "REPORTS_ROOT", evaluation_reports.REPORTS_ROOT)
        reports.start()
        self.addCleanup(reports.stop)

    def wait_for_link(self):
        for thread in threading.enumerate():
            if thread.name == "maximus-desktop-link":
                self.assertTrue(thread.daemon)
                thread.join(1)

    def test_launcher_changes_to_validated_root_before_ui_and_worker_imports(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(sys, "frozen", True, create=True), \
                patch.dict(os.environ, {"MAXIMUS_PROJECT_ROOT": directory}), \
                patch.object(db, "PROJECT_ROOT"), patch.object(db, "DB_PATH"):
            root = desktop.configure_runtime()
            self.assertEqual(Path.cwd(), root)
            os.chdir(desktop.INSTALLED_ROOT)

    def test_explicit_user_links_launch_only_chrome(self):
        link = "https://example.com/watch?q=a%20b&v=123"
        with patch.object(desktop.subprocess, "run") as launch:
            self.assertTrue(desktop.DesktopLinks().open_external(link))
            self.wait_for_link()
        launch.assert_called_once_with(["/usr/bin/open", "-a", "Google Chrome", link],
                                       check=True, capture_output=True, timeout=10)

    def test_invalid_schemes_credentials_or_control_characters_never_launch_apps(self):
        bad_links = [None, "javascript:alert(1)", "file:///etc/passwd", "spotify:search:test", "https://",
                     "https://user:pass@example.com", "https://example.com\n", "https://" + "a" * 16000]
        with patch.object(desktop.subprocess, "run") as launch:
            for link in bad_links:
                with self.subTest(link=str(link)[:60]):
                    self.assertFalse(desktop.DesktopLinks().open_external(link))
        launch.assert_not_called()

    def test_chrome_timeout_or_missing_app_is_nonfatal(self):
        failures = [OSError("missing"), subprocess.CalledProcessError(1, ["open"]),
                    subprocess.TimeoutExpired(["open"], 10)]
        for failure in failures:
            with self.subTest(failure=type(failure)), patch.object(desktop.subprocess, "run", side_effect=failure), \
                    patch.object(desktop.LOG, "warning"):
                self.assertTrue(desktop.DesktopLinks().open_external("https://example.com"))
                self.wait_for_link()

    def test_frozen_runtime_keeps_private_database_outside_bundle_and_forces_silence(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(sys, "frozen", True, create=True), \
                patch.dict(os.environ, {"MAXIMUS_PROJECT_ROOT": directory, "MAXIMUS_SILENT": "0", "MAXIMUS_TTS": "1", "MAXIMUS_DUCK": "1"}), \
                patch.object(db, "PROJECT_ROOT"), patch.object(db, "DB_PATH"), \
                patch.object(evaluation_reports, "REPORTS_ROOT"), \
                patch.object(db, "_connect", side_effect=AssertionError("No SQLite access allowed")):
            root = desktop.configure_runtime()
            self.assertEqual(root, Path(directory).resolve())
            self.assertEqual(db.PROJECT_ROOT, root)
            self.assertEqual(db.DB_PATH, root / "data" / "maximus_memory.db")
            self.assertEqual(evaluation_reports.REPORTS_ROOT, root / "data" / "reports")
            self.assertEqual([os.environ[key] for key in ("MAXIMUS_SILENT", "MAXIMUS_TTS", "MAXIMUS_DUCK")], ["1", "0", "0"])

    def test_source_runtime_ignores_frozen_installation_override(self):
        with patch.object(sys, "frozen", False, create=True), \
                patch.dict(os.environ, {"MAXIMUS_PROJECT_ROOT": "/nonexistent/maximus"}):
            self.assertEqual(desktop.project_root(), Path(desktop.__file__).resolve().parent.parent)

    def test_missing_frozen_installation_is_reported_before_memory_access(self):
        with patch.object(sys, "frozen", True, create=True), \
                patch.dict(os.environ, {"MAXIMUS_PROJECT_ROOT": "/nonexistent/maximus-installation"}), \
                patch.object(db, "_connect", side_effect=AssertionError("No SQLite access allowed")), \
                self.assertRaisesRegex(RuntimeError, "installation is missing"):
            desktop.configure_runtime()

    def test_self_test_checks_resources_without_memory_or_native_media_calls(self):
        with patch.object(desktop, "configure_runtime", return_value=Path(desktop.__file__).resolve().parent.parent), \
                patch.object(desktop.importlib, "import_module") as imports, \
                patch.object(web_ui.memory, "init_db", side_effect=AssertionError("No SQLite startup allowed")), \
                patch.object(db, "_connect", side_effect=AssertionError("No SQLite access allowed")), \
                patch.object(desktop.subprocess, "run", side_effect=AssertionError("No native launch allowed")), \
                patch.dict(os.environ, {"MAXIMUS_SILENT": "1", "MAXIMUS_TTS": "0"}):
            result = desktop.self_test()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["host"], "127.0.0.1")
        self.assertEqual((result["silent"], result["tts"]), ("1", "0"))
        self.assertTrue(Path(result["resources"]).joinpath("templates/chat.html").is_file())
        self.assertEqual(Path(result["reports"]), Path(desktop.__file__).resolve().parent.parent / "data" / "reports")
        imports.assert_not_called()

    def test_self_test_requires_the_bundled_watchlist_panel(self):
        real = Path.is_file
        with patch.object(desktop, "configure_runtime", return_value=Path(desktop.__file__).resolve().parent.parent), \
                patch.object(Path, "is_file", lambda path: False if path.name == "watchlist.js" else real(path)), \
                patch.object(db, "_connect", side_effect=AssertionError("No SQLite access allowed")), \
                patch.dict(os.environ, {"MAXIMUS_SILENT": "1", "MAXIMUS_TTS": "0"}), \
                self.assertRaisesRegex(RuntimeError, "Missing bundled UI resource: static/watchlist.js"):
            desktop.self_test()

    def test_self_test_requires_the_bundled_reliability_panel(self):
        real = Path.is_file
        with patch.object(desktop, "configure_runtime", return_value=Path(desktop.__file__).resolve().parent.parent), \
                patch.object(Path, "is_file", lambda path: False if path.name == "reliability.js" else real(path)), \
                patch.object(db, "_connect", side_effect=AssertionError("No SQLite access allowed")), \
                patch.dict(os.environ, {"MAXIMUS_SILENT": "1", "MAXIMUS_TTS": "0"}), \
                self.assertRaisesRegex(RuntimeError, "Missing bundled UI resource: static/reliability.js"):
            desktop.self_test()

    def test_self_test_requires_the_bundled_stress_panel(self):
        real = Path.is_file
        with patch.object(desktop, "configure_runtime", return_value=Path(desktop.__file__).resolve().parent.parent), \
                patch.object(Path, "is_file", lambda path: False if path.name == "stress.js" else real(path)), \
                patch.object(db, "_connect", side_effect=AssertionError("No SQLite access allowed")), \
                patch.dict(os.environ, {"MAXIMUS_SILENT": "1", "MAXIMUS_TTS": "0"}), \
                self.assertRaisesRegex(RuntimeError, "Missing bundled UI resource: static/stress.js"):
            desktop.self_test()

    def test_health_identification_never_reads_memory_or_calls_daemon(self):
        with patch.object(db, "_connect", side_effect=AssertionError("No SQLite access allowed")), \
                patch.object(web_ui.memory, "init_db", side_effect=AssertionError("No SQLite startup allowed")), \
                patch.object(web_ui, "send_session_command", side_effect=AssertionError("No daemon request allowed")):
            client = TestClient(web_ui.app, base_url="http://127.0.0.1")
            self.addCleanup(client.close)
            response = client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"service": "maximus-web", "transport": "unix"})

    def test_self_test_missing_renderer_fails_without_gui_or_memory(self):
        with patch.object(desktop, "configure_runtime", return_value=Path(desktop.__file__).resolve().parent.parent), \
                patch.object(desktop.importlib.util, "find_spec", return_value=None), \
                patch.object(desktop.importlib, "import_module", side_effect=AssertionError("No GUI imports allowed")), \
                patch.object(db, "_connect", side_effect=AssertionError("No SQLite access allowed")), \
                self.assertRaisesRegex(RuntimeError, "Missing desktop dependency"):
            desktop.self_test()


class MayStopTests(unittest.TestCase):
    """The question before "Restart Daemon" and "Quit Completely"."""

    def ask(self, answer, choice=False, quitting=False):
        window = Mock()
        window.create_confirmation_dialog.return_value = choice
        with patch("utils.ipc.exchange", **({"side_effect": answer} if isinstance(answer, Exception) else {"return_value": answer})) as sent:
            allowed = desktop.may_stop(window, quitting)
        self.assertEqual(json.loads(sent.call_args.args[0]), {"operation": "pack_active"})
        return allowed, window.create_confirmation_dialog.call_args

    def test_only_a_run_that_is_going_is_asked_about(self):
        self.assertEqual(self.ask(b'{"running": 0}'), (True, None))
        for error in (OSError("gone"), RuntimeError("late"), ):
            self.assertEqual(self.ask(error), (True, None))
        self.assertEqual(self.ask(b'not json'), (True, None))
        for quitting, word in ((False, "Restarting"), (True, "Quitting")):
            for choice in (False, True):
                allowed, shown = self.ask(b'{"running": 1}', choice, quitting)
                self.assertIs(allowed, choice)
                self.assertIn(f"A run is still going. {word} cancels it.", shown.args[1])

if __name__ == "__main__":
    unittest.main()
