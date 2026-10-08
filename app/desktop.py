"""Silent native macOS chat window; run with .venv/bin/python -m app.desktop."""

import argparse
import importlib.util
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from app.desktop_services import DesktopServices
from app.desktop_hotkey import DesktopController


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
    return root


def is_maximus_server(url: str) -> bool:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url + "/health", timeout=0.5) as response:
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
                                    log_config=None, loop="asyncio", http="h11")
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

    def stop(self) -> None:
        self.stop_requested.set()
        if self.server is not None:
            self.server.should_exit = True
        if self.thread.is_alive() and self.thread is not threading.current_thread():
            self.thread.join(timeout=3)
        # A reused LaunchAgent is deliberately left running for web/CLI clients.


class DesktopLinks:
    """The only native bridge: open explicitly clicked HTTP links in Chrome."""

    def __init__(self):
        self._controller = None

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
            subprocess.run(["/usr/bin/open", "-a", "Google Chrome", url],
                           check=True, capture_output=True, timeout=10)
            return True
        except (OSError, ValueError, subprocess.SubprocessError):
            LOG.warning("Desktop link launch was not accepted by Chrome")
            return False


CHROME_LINKS = """
(() => {
  if (window.maximusDesktopLinks) return;
  window.maximusDesktopLinks = true;
  const openLink = event => {
    if (event.type === 'auxclick' && event.button !== 1) return;
    const link = event.target.closest && event.target.closest('a[href]');
    if (!link) return;
    const url = new URL(link.href, location.href);
    if (url.origin === location.origin) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if ((url.protocol === 'http:' || url.protocol === 'https:') && window.pywebview) {
      window.pywebview.api.open_external(url.href);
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
  const button = document.createElement('button');
  button.id = 'desktop-hide';
  button.className = 'icon-button';
  button.type = 'button';
  button.textContent = '−';
  button.title = 'Hide Maximus · Cmd + Option + M';
  button.setAttribute('aria-label', 'Hide Maximus');
  button.addEventListener('click', () => window.pywebview.api.hide_window());
  header.appendChild(button);
  document.documentElement.dataset.maximusDesktop = 'true';
})();
"""


def run_desktop(port: int = DEFAULT_PORT) -> None:
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("The Maximus desktop GUI must run on the main thread.")
    root = configure_runtime()
    from utils.logging_config import setup_service_logging
    setup_service_logging("web", root=root)
    import webview
    backend = DesktopServer(port)
    services = DesktopServices(root)
    controller = None
    try:
        try:
            services.ensure_running()
        except RuntimeError as error:
            LOG.warning("Could not restore Maximus services: %s", error)
        backend.start()
        # The existing interface stays intact; the desktop's explicit-link bridge
        # prevents pywebview's default-browser fallback from selecting Safari.
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = False
        webview.settings["ALLOW_DOWNLOADS"] = False
        links = DesktopLinks()
        window = webview.create_window("Maximus", backend.url, width=1000, height=800,
                                       frameless=False, on_top=True, easy_drag=False,
                                       text_select=True, zoomable=False,
                                       background_color="#17191e", js_api=links)
        controller = DesktopController(window, services)
        links._controller = controller
        window.events.closing += controller.on_closing
        # Cocoa emits before_show synchronously after assigning window.native.
        # Restore native controls on that thread; the hotkey monitor itself
        # runs on a daemon worker and never owns an application event loop.
        window.events.before_show += controller.start
        # No result is needed. evaluate_js wraps code in eval(), which the UI's
        # strict CSP intentionally forbids; run_js sends the trusted code as-is.
        def loaded():
            window.run_js(CHROME_LINKS)
            window.run_js(OVERLAY_CHROME)
            controller.show()
        window.events.loaded += loaded
        from webview.menu import Menu, MenuAction
        native_menu = [Menu("__app__", [MenuAction("Show Maximus", controller.show),
                       MenuAction("Restart Daemon", controller.restart_daemon),
                       MenuAction("Quit Completely", controller.quit_completely)])]
        webview.start(private_mode=False, storage_path=str(root / "data" / "desktop-profile"),
                      menu=native_menu)
    finally:
        if controller is not None:
            controller.stop()
        backend.stop()


def self_test() -> dict:
    """Verify frozen dependencies/assets without GUI, sockets, DB writes or audio."""
    root = configure_runtime()
    from app import web_ui
    from memory import db
    from utils.ipc import SOCKET_PATH
    # Importing the Cocoa renderer initializes NSApplication. Check availability
    # here instead, keeping this diagnostic safe in a terminal without a GUI.
    for module in ("webview.platforms.cocoa", "AppKit", "WebKit", "Foundation", "objc", "uvicorn",
                   "pynput", "ApplicationServices", "Quartz"):
        if importlib.util.find_spec(module) is None:
            raise RuntimeError(f"Missing desktop dependency: {module}")
    for asset in ("templates/chat.html", "static/chat.js", "static/chat.css", "static/theme.js"):
        if not (web_ui.ROOT / "ui" / asset).is_file():
            raise RuntimeError(f"Missing bundled UI resource: {asset}")
    return {"status": "ok", "project_root": str(root), "database": str(db.DB_PATH),
            "resources": str(web_ui.ROOT / "ui"), "host": HOST, "socket": str(SOCKET_PATH),
            "silent": os.environ["MAXIMUS_SILENT"], "tts": os.environ["MAXIMUS_TTS"],
            "menu_bar": False, "native_controls": True, "hotkey": "Cmd + Option + M",
            "close_action": "hide"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="IPv4 loopback UI port (default: 8001)")
    parser.add_argument("--self-test", action="store_true", help="Check dependencies/assets without opening a window")
    args = parser.parse_args()
    if args.self_test:
        print(json.dumps(self_test()))
    else:
        run_desktop(args.port)


if __name__ == "__main__":
    main()
