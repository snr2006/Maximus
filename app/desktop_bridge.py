"""CSP-safe page-to-native bridge for the desktop window.

The HUD's Content-Security-Policy deliberately omits 'unsafe-eval'. pywebview builds
``window.pywebview.api`` with ``new Function``, which that policy blocks, so its api
object stays empty in the real window and every control calling it does nothing.
A WebKit script message handler needs no eval: the injected desktop controls post one
small JSON message here. Only the four ``DesktopLinks`` actions are reachable, and only
from the main frame of the window's own loopback origin.
"""

import json
import logging
import threading
import urllib.parse


LOG = logging.getLogger("maximus.desktop")
HANDLER_NAME = "maximusDesktop"
MAX_MESSAGE_CHARS = 32_768
# The injected scripts post plain JSON; nothing here is evaluated with eval/new Function.
ACTIONS = {
    "hide_window": frozenset({"action"}),
    "cancel_echo_calibration": frozenset({"action"}),
    "start_echo_calibration": frozenset({"action", "incognito"}),
    "open_external": frozenset({"action", "url"}),
}


def trusted_origin(protocol, host, port, page_url) -> bool:
    """Accept only the exact loopback origin the window was pointed at."""
    try:
        expected = urllib.parse.urlsplit(page_url)
        expected_port = expected.port
    except (TypeError, ValueError):
        return False
    return (expected.scheme == "http" and expected.hostname == "127.0.0.1" and expected_port is not None
            and protocol == "http" and host == "127.0.0.1" and port == expected_port)


def parse_message(body):
    if not isinstance(body, str) or len(body) > MAX_MESSAGE_CHARS:
        return None
    try:
        message = json.loads(body)
    except ValueError:
        return None
    if not isinstance(message, dict) or not isinstance(message.get("action"), str) \
            or ACTIONS.get(message["action"]) != set(message):
        return None
    return message


def dispatch(links, message) -> bool:
    """Run one validated action through the existing ``DesktopLinks`` methods."""
    action = message["action"]
    if action == "hide_window":
        links.hide_window()
        return True
    if action == "cancel_echo_calibration":
        return bool(links.cancel_echo_calibration())
    if action == "start_echo_calibration":
        return bool(links.start_echo_calibration(message["incognito"]))
    return bool(links.open_external(message["url"]))


_HANDLER_CLASS = None


def _handler_class():
    global _HANDLER_CLASS
    if _HANDLER_CLASS is None:
        import Foundation

        class MaximusPageMessageHandler(Foundation.NSObject):
            def userContentController_didReceiveScriptMessage_(self, _controller, message):
                bridge = getattr(self, "bridge", None)
                if bridge is not None:
                    bridge.receive(message)

        _HANDLER_CLASS = MaximusPageMessageHandler
    return _HANDLER_CLASS


class PageBridge:
    """Own one named WebKit message handler; Cocoa delivers messages on its main thread."""

    def __init__(self, links, page_url):
        self.links = links
        self.page_url = page_url  # Callable: the server port is known only after startup.
        self.webview = None
        self.handler = None

    def install(self, webview):
        handler = _handler_class().alloc().init()
        handler.bridge = self
        webview.configuration().userContentController().addScriptMessageHandler_name_(handler, HANDLER_NAME)
        self.webview, self.handler = webview, handler
        return self

    def receive(self, message):
        try:
            frame = message.frameInfo()
            origin = frame.securityOrigin()
            if not bool(frame.isMainFrame()) or not trusted_origin(
                    str(origin.protocol()), str(origin.host()), int(origin.port()), self.page_url()):
                return
            payload = parse_message(message.body())
        except Exception as error:
            LOG.warning("Desktop page message rejected (%s)", type(error).__name__)
            return
        if payload is None:
            return
        # Never block Cocoa: calibration and Chrome launches start child processes.
        threading.Thread(target=self._run, args=(payload,), name="maximus-desktop-action",
                         daemon=True).start()

    def _run(self, payload):
        try:
            dispatch(self.links, payload)
        except Exception as error:
            LOG.warning("Desktop page action failed (%s)", type(error).__name__)

    def remove(self):
        webview, handler = self.webview, self.handler
        self.webview = self.handler = None
        if handler is not None:
            handler.bridge = None
        if webview is not None:
            try:
                webview.configuration().userContentController().removeScriptMessageHandlerForName_(HANDLER_NAME)
            except Exception as error:
                LOG.warning("Desktop page bridge cleanup failed (%s)", type(error).__name__)
