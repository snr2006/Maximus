"""Silent native macOS chat window; run with .venv/bin/python -m app.desktop."""

import argparse
import importlib.util
import json
import logging
import os
import signal
import socket
from utils import processes as subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from app.desktop_bridge import PageBridge
from app.desktop_calibration import EchoCalibrationLauncher
from app.desktop_services import DesktopServices
from app.desktop_hotkey import DesktopController
from app.desktop_instance import DesktopInstance
from utils.lifecycle import ShutdownManager
from utils.network import open_url, run_http


HOST = "127.0.0.1"
# Keep the native server separate from the web LaunchAgent's permanent port.
# Either service can restart without competing for the other's listener.
DEFAULT_PORT = 8001
INSTALLED_ROOT = Path("/Applications/MAXIMUS/Maximus")
LOG = logging.getLogger("maximus.desktop")


def project_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(os.environ.get("MAXIMUS_PROJECT_ROOT", str(INSTALLED_ROOT))).expanduser().resolve()
    return Path(__file__).resolve().parent.parent


def configure_runtime() -> Path:
    # The desktop never imports the assistant/voice stack or enables audio.
    os.environ.update(MAXIMUS_SILENT="1", MAXIMUS_TTS="0", MAXIMUS_DUCK="0")
    root = project_root()
    if not root.is_dir():
        raise RuntimeError("The Maximus installation is missing. Set MAXIMUS_PROJECT_ROOT to its directory.")
    os.chdir(root)
    if getattr(sys, "frozen", False):
        # UI resources live in the signed bundle; private mutable files never do.
        from memory import db
        db.PROJECT_ROOT = root
        db.DB_PATH = root / "data" / "maximus_memory.db"
        from utils import evaluation_reports
        evaluation_reports.REPORTS_ROOT = root / "data" / "reports"
    return root


def is_maximus_server(url: str) -> bool:
    try:
        return run_http(lambda: _health_check(url), timeout=0.5)
    except (OSError, ValueError):
        return False


def _health_check(url: str) -> bool:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with open_url(opener.open, url + "/health", timeout=0.5) as response:
            return response.status == 200 and json.loads(response.read(1024)) == {
                "service": "maximus-web", "transport": "unix"}
    except (OSError, ValueError):
        return False


class DesktopServer:
    """Reuse the local LaunchAgent, or own a FastAPI server in a daemon thread."""

    def __init__(self, port: int = DEFAULT_PORT):
        if not 0 <= port <= 65535:
            raise ValueError("Port must be between 0 and 65535.")
        self.port = port
        self.server = None
        self.error = None
        self.ready = threading.Event()
        self.stop_requested = threading.Event()
        self.thread = threading.Thread(target=self._run, name="maximus-desktop-web", daemon=True)

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.port}"

    def _run(self) -> None:
        listener = None
        try:
            if self.port and is_maximus_server(self.url):
                self.ready.set()
                return
            # Bind explicitly before Uvicorn starts. An occupied foreign port is
            # never shown in the native window; it cannot impersonate the chat UI.
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((HOST, self.port))
            self.port = listener.getsockname()[1]
            import uvicorn
            from app.web_ui import app
            config = uvicorn.Config(app, host=HOST, port=self.port, access_log=False,
                                    log_config=None, loop="asyncio", http="h11",
                                    timeout_graceful_shutdown=0.2)
            self.server = uvicorn.Server(config)
            if self.stop_requested.is_set():
                return
            self.server.run(sockets=[listener])
        except BaseException as error:
            self.error = error
        finally:
            if listener is not None:
                listener.close()

    def start(self, timeout: float = 15) -> None:
        self.thread.start()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.stop_requested.is_set():
                raise RuntimeError("Desktop startup was cancelled.")
            if self.error is not None:
                self.stop()
                raise RuntimeError(f"Unable to start the local chat service on {self.url}.") from self.error
            if self.ready.is_set():
                return
            if self.server is not None and self.server.started and is_maximus_server(self.url):
                self.ready.set()
                return
            if not self.thread.is_alive():
                self.stop()
                raise RuntimeError("The local chat service stopped during desktop startup.")
            self.stop_requested.wait(0.02)
        self.stop()
        raise RuntimeError("The local chat service did not become ready in time.")

    def stop(self, timeout: float = 0.5) -> None:
        self.stop_requested.set()
        if self.server is not None:
            self.server.should_exit = True
        if self.thread.is_alive() and self.thread is not threading.current_thread():
            self.thread.join(timeout=timeout)
        # A reused LaunchAgent is deliberately left running for web/CLI clients.


class DesktopLinks:
    """The only native actions: explicit links in Chrome, hiding, and the explicit echo calibration.

    The page reaches them through ``desktop_bridge.PageBridge`` (a WebKit message handler);
    pywebview's own JS api cannot be built under the page's no-eval CSP.
    """

    def __init__(self):
        self._controller = None
        self._calibration = None

    def start_echo_calibration(self, incognito=False) -> bool:
        """Start only from the person's own menu choice; Incognito never stores a result."""
        if self._calibration is None or not isinstance(incognito, bool):
            return False
        return self._calibration.start(incognito=incognito)

    def cancel_echo_calibration(self) -> bool:
        return self._calibration is not None and self._calibration.cancel()

    def hide_window(self) -> None:
        if self._controller is not None:
            self._controller.hide()

    def open_external(self, url: str) -> bool:
        if not isinstance(url, str) or len(url) > 16000 or any(ord(c) < 32 for c in url):
            return False
        try:
            parsed = urllib.parse.urlsplit(url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
                return False
        except ValueError:
            return False
        def launch():
            try:
                subprocess.run(["/usr/bin/open", "-a", "Google Chrome", url],
                               check=True, capture_output=True, timeout=10)
            except (OSError, subprocess.SubprocessError):
                LOG.warning("Desktop link launch was not accepted by Chrome")
        threading.Thread(target=launch, name="maximus-desktop-link", daemon=True).start()
        return True  # Accepted for dispatch; JS does not wait on the native opener.


CHROME_LINKS = """
(() => {
  if (window.maximusDesktopLinks) return;
  window.maximusDesktopLinks = true;
  const nativePost = message => {
    const bridge = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.maximusDesktop;
    if (bridge) bridge.postMessage(JSON.stringify(message));
  };
  const openLink = event => {
    if (event.type === 'auxclick' && event.button !== 1) return;
    const link = event.target.closest && event.target.closest('a[href]');
    if (!link) return;
    const url = new URL(link.href, location.href);
    if (url.origin === location.origin) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (url.protocol === 'http:' || url.protocol === 'https:') {
      nativePost({action: 'open_external', url: url.href});
    }
  };
  document.addEventListener('click', openLink, true);
  document.addEventListener('auxclick', openLink, true);
})();
"""

OVERLAY_CHROME = """
(() => {
  if (document.getElementById('desktop-hide')) return;
  const header = document.querySelector('.topbar');
  if (!header) return;
  const nativePost = message => {
    const bridge = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.maximusDesktop;
    if (bridge) bridge.postMessage(JSON.stringify(message));
  };
  const button = document.createElement('button');
  button.id = 'desktop-hide';
  button.className = 'icon-button';
  button.type = 'button';
  button.textContent = '−';
  button.title = 'Hide Maximus · Cmd + Option + M';
  button.setAttribute('aria-label', 'Hide Maximus');
  button.addEventListener('click', () => nativePost({action: 'hide_window'}));
  header.appendChild(button);
  document.documentElement.dataset.maximusDesktop = 'true';
})();
"""

# The calibration banner reads the page's own Incognito switch, so an Incognito
# window never stores a calibration. Styles use CSSOM (allowed by the page's CSP).
CALIBRATION_CHROME = """
(() => {
  if (window.maximusEchoCalibration) return;
  let box = null, text = null, action = null, hideTimer = null;
  const nativePost = message => {
    const bridge = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.maximusDesktop;
    if (bridge) bridge.postMessage(JSON.stringify(message));
  };
  const ensure = () => {
    if (box && document.body.contains(box)) return;
    box = document.createElement('div');
    box.id = 'desktop-echo-calibration';
    box.setAttribute('role', 'status');
    box.setAttribute('aria-live', 'polite');
    Object.assign(box.style, {position: 'fixed', left: '50%', bottom: '24px', transform: 'translateX(-50%)',
      maxWidth: '560px', padding: '12px 16px', borderRadius: '10px', background: 'rgba(8,12,16,0.94)',
      color: '#d6eeee', border: '1px solid rgba(120,220,220,0.35)', font: '14px system-ui',
      zIndex: '2147483647', display: 'flex', gap: '12px', alignItems: 'center'});
    text = document.createElement('span');
    action = document.createElement('button');
    action.type = 'button';
    action.className = 'icon-button';
    action.addEventListener('click', () => {
      if (action.dataset.mode === 'close') { box.hidden = true; return; }
      nativePost({action: 'cancel_echo_calibration'});
    });
    box.append(text, action);
    document.body.appendChild(box);
  };
  window.maximusEchoCalibration = {
    request() {
      const toggle = document.getElementById('incognito-toggle');
      nativePost({action: 'start_echo_calibration', incognito: Boolean(toggle && toggle.checked)});
    },
    update(state) {
      if (!state || state.event === 'trial') return;
      ensure();
      clearTimeout(hideTimer);
      box.hidden = false;
      const count = state.trial && state.of ? ` (${state.trial}/${state.of})` : '';
      text.textContent = (state.message || '') + count;
      const done = state.event === 'result';
      action.dataset.mode = done ? 'close' : 'cancel';
      action.textContent = done ? 'Close' : 'Cancel';
      if (done) hideTimer = setTimeout(() => { box.hidden = true; }, 20000);
    }
  };
})();
"""
CALIBRATION_REQUEST = "window.maximusEchoCalibration && window.maximusEchoCalibration.request()"

STARTUP_HTML = """<!doctype html><html><body style="background:#080C10;color:#d6eeee;
font:16px system-ui;padding:32px">Starting Maximus…</body></html>"""


def run_desktop(port: int = DEFAULT_PORT) -> None:
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("The Maximus desktop GUI must run on the main thread.")
    instance = DesktopInstance()
    try:
        if not instance.acquire():
            if instance.summon():
                return
            # The previous process may have been completing a quit while we
            # tried to notify it. Only a newly acquired flock permits takeover.
            if not instance.acquire():
                LOG.warning("Maximus is already running; its window is not ready to be summoned.")
                return
        _run_desktop(port, instance)
    finally:
        instance.close()


def may_stop(window, quitting: bool) -> bool:
    """Ask before stopping the services while a run is going. Called on a worker thread, never on Cocoa's."""
    from utils.ipc import exchange
    try:
        running = json.loads(exchange(b'{"operation": "pack_active"}\n', response_timeout=3)).get("running", 0)
    except (OSError, RuntimeError, ValueError, AttributeError):
        return True  # The service is not answering, so it has no run to lose and may need this restart.
    return not running or bool(window.create_confirmation_dialog(
        "Maximus", f"A run is still going. {'Quitting' if quitting else 'Restarting'} cancels it. Go on anyway?"))


def _run_desktop(port, instance):
    root = configure_runtime()
    from utils.logging_config import setup_service_logging
    setup_service_logging("web", root=root)
    backend = DesktopServer(port)
    services = DesktopServices(root)
    controller = None
    window = None
    ready = threading.Event()

    calibration = None

    def cleanup():
        instance.stop()
        if calibration is not None:
            calibration.cancel()
        backend.stop(timeout=0)
        if controller is not None:
            controller.quitting = True
            controller.platform.dispatch(controller.close_for_shutdown)

    shutdown = ShutdownManager(cleanup, exit_on_signal=False)
    shutdown.install()
    try:
        import webview
        if shutdown.stopping:
            return
        # The existing interface stays intact; the desktop's explicit-link bridge
        # prevents pywebview's default-browser fallback from selecting Safari.
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = False
        webview.settings["ALLOW_DOWNLOADS"] = False
        links = DesktopLinks()
        def show_calibration(event):
            if window is not None and ready.is_set() and not shutdown.stopping:
                window.run_js("window.maximusEchoCalibration && window.maximusEchoCalibration.update("
                              + json.dumps(event) + ")")
        calibration = EchoCalibrationLauncher(root, show_calibration)
        links._calibration = calibration
        window = webview.create_window("Maximus", html=STARTUP_HTML, width=1000, height=800,
                                       frameless=False, on_top=False, easy_drag=False,
                                       text_select=True, zoomable=False,
                                       background_color="#080C10", js_api=links)
        controller = DesktopController(window, services)
        controller.shutdown = shutdown.shutdown
        controller.refresh_signals = shutdown.install
        controller.page_bridge = PageBridge(links, lambda: backend.url)
        controller.show_requested = instance.show_requested
        controller.may_stop = lambda quitting: may_stop(window, quitting)
        links._controller = controller
        window.events.closing += controller.on_closing
        # Cocoa emits before_show synchronously after assigning window.native.
        # Restore native controls on that thread; the hotkey monitor itself
        # runs on a daemon worker and never owns an application event loop.
        window.events.before_show += controller.start
        def bootstrap():
            try:
                try:
                    services.ensure_running()
                except RuntimeError as error:
                    LOG.warning("Could not restore Maximus services: %s", error)
                if shutdown.stopping:
                    return
                backend.start()
                if shutdown.stopping:
                    return
                ready.set()
                window.load_url(backend.url)
            except Exception as error:
                LOG.error("Desktop startup failed (%s)", type(error).__name__)
                if not shutdown.stopping:
                    try:
                        window.load_html(STARTUP_HTML.replace("Starting Maximus…",
                                         "Maximus could not start its local service. Please reopen the app."))
                    except Exception:
                        LOG.warning("Desktop startup view is no longer available")

        def start_workers():
            threading.Thread(target=bootstrap, name="maximus-desktop-startup", daemon=True).start()

        window.events.before_show += start_workers
        # No result is needed. evaluate_js wraps code in eval(), which the UI's
        # strict CSP intentionally forbids; run_js sends the trusted code as-is.
        def loaded():
            if not ready.is_set() or shutdown.stopping:
                return
            def inject():
                try:
                    if shutdown.stopping:
                        return
                    controller.attach_page_bridge()
                    window.run_js(CHROME_LINKS)
                    window.run_js(OVERLAY_CHROME)
                    window.run_js(CALIBRATION_CHROME)
                    controller.focus_if_active()
                except Exception:
                    LOG.warning("Desktop page changed before native controls were attached")
            threading.Thread(target=inject, name="maximus-desktop-links", daemon=True).start()
        window.events.loaded += loaded
        def request_calibration(*_):
            # The page supplies its Incognito state; the child starts only after this click.
            if ready.is_set() and not shutdown.stopping:
                controller.show()
                window.run_js(CALIBRATION_REQUEST)

        from webview.menu import Menu, MenuAction
        native_menu = [Menu("__app__", [MenuAction("Show Maximus", controller.show),
                       MenuAction("Calibrate Room Echo…", request_calibration),
                       MenuAction("Cancel Echo Calibration", lambda *_: calibration.cancel()),
                       MenuAction("Restart Daemon", controller.restart_daemon),
                       MenuAction("Quit Completely", controller.quit_completely)])]
        if shutdown.stopping:
            return
        webview.start(private_mode=False, storage_path=str(root / "data" / "desktop-profile"),
                      menu=native_menu)
    finally:
        instance.stop()
        if not shutdown.stopping:
            if controller is not None:
                controller.quitting = True
                controller.stop()
            backend.stop()
            subprocess.terminate_children()
            shutdown.restore()


def self_test() -> dict:
    """Verify frozen dependencies/assets without GUI, sockets, DB writes or audio."""
    root = configure_runtime()
    from app import web_ui
    from memory import db
    from utils import evaluation_reports
    from utils.ipc import SOCKET_PATH
    # The HUD's read-only report routes must find the installation's reports directory
    # (paths only here; no report or database is opened).
    if evaluation_reports.REPORTS_ROOT != root / "data" / "reports":
        raise RuntimeError("Evaluation reports directory is not configured for this installation")
    # Importing the Cocoa renderer initializes NSApplication. Check availability
    # here instead, keeping this diagnostic safe in a terminal without a GUI.
    for module in ("webview.platforms.cocoa", "AppKit", "WebKit", "Foundation", "objc", "uvicorn",
                   "pynput", "ApplicationServices", "Quartz"):
        if importlib.util.find_spec(module) is None:
            raise RuntimeError(f"Missing desktop dependency: {module}")
    for asset in ("templates/chat.html", "static/chat.js", "static/chat.css", "static/theme.js",
                  "static/hud.js", "static/hud-scene.js", "static/swarm.js", "static/replay.js", "static/watchlist.js", "static/reliability.js", "static/stress.js", "static/lead.js", "static/pack.js",
                  "static/actions.js", "static/telemetry.js", "static/vendor/three-r125.min.js",
                  "static/vendor/three-LICENSE.txt", "static/vendor/three-runtime.js"):
        if not (web_ui.ROOT / "ui" / asset).is_file():
            raise RuntimeError(f"Missing bundled UI resource: {asset}")
    return {"status": "ok", "project_root": str(root), "database": str(db.DB_PATH),
            "resources": str(web_ui.ROOT / "ui"), "reports": str(evaluation_reports.REPORTS_ROOT),
            "host": HOST, "socket": str(SOCKET_PATH),
            "silent": os.environ["MAXIMUS_SILENT"], "tts": os.environ["MAXIMUS_TTS"],
            "menu_bar": False, "native_controls": True, "hotkey": "Cmd + Option + M",
            "close_action": "hide", "on_top": False, "single_instance": True,
            "echo_calibration": {"action": "Calibrate Room Echo…", "records_at_launch": False,
                                 "interpreter_present": EchoCalibrationLauncher(root, None).python.is_file()}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="IPv4 loopback UI port (default: 8001)")
    parser.add_argument("--self-test", action="store_true", help="Check dependencies/assets without opening a window")
    parser.add_argument("--calibration-preflight", action="store_true",
                        help="Check the room echo calibration action's child without recording")
    args = parser.parse_args()
    if args.self_test:
        print(json.dumps(self_test()))
    elif args.calibration_preflight:
        root = configure_runtime()
        report = EchoCalibrationLauncher(root, None).preflight()
        report["parent_environment_after"] = {name: os.environ.get(name)
                                              for name in ("MAXIMUS_SILENT", "MAXIMUS_TTS", "MAXIMUS_DUCK")}
        print(json.dumps(report))
        sys.exit(0 if report.get("status") == "ok" else 1)
    else:
        run_desktop(args.port)


if __name__ == "__main__":
    main()
