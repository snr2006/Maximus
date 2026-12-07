"""Drive the desktop bridge in a real, windowless WKWebView under the HUD's real CSP.

Run as ``python -m tests.desktop_bridge_probe``; prints one JSON line. The process never
activates (prohibited activation policy), opens no window, records nothing and launches
nothing: the links object only records which actions reached Python.
"""

import http.server
import json
import socketserver
import threading
import time

from app import desktop
from app.desktop_bridge import PageBridge
from app.web_ui import CONTENT_SECURITY_POLICY


PAGE = (b'<!doctype html><html><head><meta charset="utf-8"></head><body>'
        b'<header class="topbar"></header><input type="checkbox" id="incognito-toggle">'
        b'<a id="external" href="https://example.com/briefing">briefing</a></body></html>')
INTERACT = """
document.getElementById('desktop-hide').click();
window.maximusEchoCalibration.request();
document.getElementById('external').click();
window.maximusEchoCalibration.update({event: 'started', message: 'Calibrating'});
document.querySelector('#desktop-echo-calibration button').click();
'done';
"""
EVAL_CHECK = "(() => { try { new Function('return 1'); return 'allowed'; } catch (e) { return e.name; } })()"


class Recorder:
    def __init__(self):
        self.calls = []
        self.lock = threading.Lock()

    def _add(self, *call):
        with self.lock:
            self.calls.append(list(call))
        return True

    def hide_window(self):
        self._add("hide_window")

    def start_echo_calibration(self, incognito=False):
        return self._add("start_echo_calibration", incognito)

    def cancel_echo_calibration(self):
        return self._add("cancel_echo_calibration")

    def open_external(self, url):
        return self._add("open_external", url)


def serve():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
            self.end_headers()
            self.wfile.write(PAGE)

        def log_message(self, *_):
            pass

    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def main():
    import AppKit
    import Foundation
    import WebKit
    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyProhibited)
    loop = Foundation.NSRunLoop.currentRunLoop()

    def pump(seconds, until=lambda: False):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and not until():
            loop.runUntilDate_(Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.02))

    def run(script, seconds=5):
        box = {}
        view.evaluateJavaScript_completionHandler_(
            script, lambda value, error: box.update(value=value, error=str(error) if error else None))
        pump(seconds, lambda: box)
        return box.get("value")

    def load(url):
        view.loadRequest_(Foundation.NSURLRequest.requestWithURL_(Foundation.NSURL.URLWithString_(url)))
        pump(10, lambda: run("document.readyState === 'complete' && location.href", 1) == url + "/")

    page_server, page_url = serve()
    foreign_server, foreign_url = serve()
    config = WebKit.WKWebViewConfiguration.alloc().init()
    config.setWebsiteDataStore_(WebKit.WKWebsiteDataStore.nonPersistentDataStore())
    view = WebKit.WKWebView.alloc().initWithFrame_configuration_(Foundation.NSMakeRect(0, 0, 400, 300), config)
    links = Recorder()
    result = {}
    try:
        load(page_url)
        result["eval"] = run(EVAL_CHECK)
        for script in (desktop.CHROME_LINKS, desktop.OVERLAY_CHROME, desktop.CALIBRATION_CHROME):
            run(script)
        # Production attaches after the page has loaded; the page must see it immediately.
        bridge = PageBridge(links, lambda: page_url).install(view)
        result["interact"] = run(INTERACT)
        pump(5, lambda: len(links.calls) >= 4)
        result["calls"] = list(links.calls)
        # A different loopback origin in the same view must not reach any action.
        load(foreign_url)
        run(desktop.OVERLAY_CHROME)
        run("document.getElementById('desktop-hide').click(); 'done';")
        pump(1)
        result["foreign_calls"] = list(links.calls)[len(result["calls"]):]
        bridge.remove()
        result["after_remove"] = run("Boolean(window.webkit && window.webkit.messageHandlers"
                                     " && window.webkit.messageHandlers.maximusDesktop)")
    finally:
        page_server.shutdown()
        foreign_server.shutdown()
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
