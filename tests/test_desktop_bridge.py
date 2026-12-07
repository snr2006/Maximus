"""The desktop window's page-to-native bridge must work under the HUD's no-eval CSP."""

import json
import os
import subprocess
import sys
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from app import desktop, desktop_bridge, desktop_hotkey
from app.web_ui import CONTENT_SECURITY_POLICY


ROOT = Path(__file__).resolve().parent.parent
PAGE = "http://127.0.0.1:8001"


def page_message(body, protocol="http", host="127.0.0.1", port=8001, main=True):
    origin = Mock()
    origin.protocol.return_value, origin.host.return_value, origin.port.return_value = protocol, host, port
    message = Mock()
    message.frameInfo.return_value.isMainFrame.return_value = main
    message.frameInfo.return_value.securityOrigin.return_value = origin
    message.body.return_value = body
    return message


class SynchronousThread:
    def __init__(self, target, args=(), **_kwargs):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


class BridgeMessageTests(unittest.TestCase):
    def test_injected_controls_never_depend_on_the_eval_built_pywebview_api(self):
        self.assertNotIn("unsafe-eval", CONTENT_SECURITY_POLICY)
        for script in (desktop.CHROME_LINKS, desktop.OVERLAY_CHROME, desktop.CALIBRATION_CHROME):
            self.assertNotIn("pywebview", script)
            self.assertIn("window.webkit.messageHandlers.maximusDesktop", script)
            self.assertIn("postMessage(JSON.stringify(message))", script)
            self.assertNotIn("eval(", script)
            self.assertNotIn("new Function", script)
        self.assertIn("nativePost({action: 'hide_window'})", desktop.OVERLAY_CHROME)
        self.assertIn("nativePost({action: 'open_external', url: url.href})", desktop.CHROME_LINKS)
        self.assertIn("nativePost({action: 'start_echo_calibration', incognito: Boolean(toggle && toggle.checked)})",
                      desktop.CALIBRATION_CHROME)
        self.assertIn("nativePost({action: 'cancel_echo_calibration'})", desktop.CALIBRATION_CHROME)

    def test_only_the_exact_window_loopback_origin_is_trusted(self):
        self.assertTrue(desktop_bridge.trusted_origin("http", "127.0.0.1", 8001, PAGE))
        for protocol, host, port, page in (("https", "127.0.0.1", 8001, PAGE), ("http", "localhost", 8001, PAGE),
                                           ("http", "127.0.0.1", 8000, PAGE), ("http", "127.0.0.1", 0, PAGE),
                                           ("http", "example.com", 8001, "http://example.com:8001"),
                                           ("http", "127.0.0.1", 8001, "http://127.0.0.1"),
                                           ("http", "127.0.0.1", 8001, "http://127.0.0.1:bad"),
                                           ("http", "127.0.0.1", 8001, None)):
            self.assertFalse(desktop_bridge.trusted_origin(protocol, host, port, page), (protocol, host, port, page))

    def test_messages_must_be_small_json_with_exactly_the_action_fields(self):
        self.assertEqual(desktop_bridge.parse_message('{"action": "hide_window"}'), {"action": "hide_window"})
        self.assertEqual(desktop_bridge.parse_message('{"action": "start_echo_calibration", "incognito": true}'),
                         {"action": "start_echo_calibration", "incognito": True})
        for body in ('{"action": "hide_window", "extra": 1}', '{"action": "start_echo_calibration"}',
                     '{"action": "quit"}', '{"action": ["hide_window"]}', '["hide_window"]', "not json",
                     None, {"action": "hide_window"}, json.dumps({"action": "open_external", "url": "x" * 40000})):
            self.assertIsNone(desktop_bridge.parse_message(body), body if not isinstance(body, str) else body[:60])

    def test_dispatch_reuses_desktop_links_validation(self):
        links = desktop.DesktopLinks()
        links._controller, links._calibration = Mock(), Mock()
        links._calibration.start.return_value = links._calibration.cancel.return_value = True
        self.assertTrue(desktop_bridge.dispatch(links, {"action": "hide_window"}))
        links._controller.hide.assert_called_once_with()
        self.assertFalse(desktop_bridge.dispatch(links, {"action": "start_echo_calibration", "incognito": "yes"}))
        links._calibration.start.assert_not_called()
        self.assertTrue(desktop_bridge.dispatch(links, {"action": "start_echo_calibration", "incognito": True}))
        links._calibration.start.assert_called_once_with(incognito=True)
        self.assertTrue(desktop_bridge.dispatch(links, {"action": "cancel_echo_calibration"}))
        with patch.object(desktop.subprocess, "run") as launch:
            self.assertFalse(desktop_bridge.dispatch(links, {"action": "open_external", "url": "file:///etc/hosts"}))
            self.assertTrue(desktop_bridge.dispatch(links, {"action": "open_external", "url": "https://example.com"}))
            for thread in threading.enumerate():
                if thread.name == "maximus-desktop-link":
                    thread.join(2)
        launch.assert_called_once_with(["/usr/bin/open", "-a", "Google Chrome", "https://example.com"],
                                       check=True, capture_output=True, timeout=10)

    def test_receive_runs_actions_off_cocoa_and_rejects_untrusted_frames(self):
        links = Mock()
        bridge = desktop_bridge.PageBridge(links, lambda: PAGE)
        with patch.object(desktop_bridge.threading, "Thread", SynchronousThread):
            bridge.receive(page_message('{"action": "hide_window"}'))
            links.hide_window.assert_called_once_with()
            for message in (page_message('{"action": "hide_window"}', main=False),
                            page_message('{"action": "hide_window"}', port=8000),
                            page_message('{"action": "hide_window"}', protocol="https"),
                            page_message('{"action": "quit"}')):
                bridge.receive(message)
            links.hide_window.assert_called_once_with()
            links.open_external.side_effect = RuntimeError("/private/path")
            with patch.object(desktop_bridge.LOG, "warning") as warning:
                bridge.receive(page_message('{"action": "open_external", "url": "https://example.com"}'))
                broken = page_message('{"action": "hide_window"}')
                broken.frameInfo.side_effect = RuntimeError("/private/path")
                bridge.receive(broken)
            self.assertEqual(warning.call_count, 2)
            self.assertNotIn("/private/path", str(warning.call_args_list))
        with patch.object(desktop_bridge.threading, "Thread") as thread:
            bridge.receive(page_message('{"action": "hide_window"}'))
        self.assertTrue(thread.call_args.kwargs["daemon"])
        self.assertEqual(thread.call_args.kwargs["name"], "maximus-desktop-action")

    def test_install_and_remove_own_exactly_one_named_handler(self):
        webview = Mock()
        controller = webview.configuration.return_value.userContentController.return_value
        handler = MagicMock()
        handler_class = Mock()
        handler_class.alloc.return_value.init.return_value = handler
        bridge = desktop_bridge.PageBridge(Mock(), lambda: PAGE)
        with patch.object(desktop_bridge, "_handler_class", return_value=handler_class):
            self.assertIs(bridge.install(webview), bridge)
        controller.addScriptMessageHandler_name_.assert_called_once_with(handler, "maximusDesktop")
        self.assertIs(handler.bridge, bridge)
        bridge.remove()
        controller.removeScriptMessageHandlerForName_.assert_called_once_with("maximusDesktop")
        self.assertIsNone(handler.bridge)
        bridge.remove()
        controller.removeScriptMessageHandlerForName_.assert_called_once()


class NativeAttachTests(unittest.TestCase):
    def setUp(self):
        self.controller = Mock()
        self.window = desktop_hotkey.CocoaWindow(self.controller)
        self.window.hotkey = Mock()
        self.webkit = types.ModuleType("WebKit")
        self.webkit.WKWebView = object()
        self.view = self.controller.window.native.contentView.return_value

    def test_attaches_once_to_the_loaded_webview_and_removes_on_teardown(self):
        bridge = Mock()
        self.view.isKindOfClass_.return_value = True
        with patch.dict(sys.modules, {"WebKit": self.webkit}):
            self.window.attach_bridge(bridge)
            self.window.attach_bridge(bridge)
        self.view.isKindOfClass_.assert_called_once_with(self.webkit.WKWebView)
        bridge.install.assert_called_once_with(self.view)
        self.window.remove()
        bridge.install.return_value.remove.assert_called_once_with()
        self.assertIsNone(self.window.bridge)

    def test_startup_view_before_first_navigation_is_skipped_for_a_later_load(self):
        bridge = Mock()
        self.view.isKindOfClass_.return_value = False
        with patch.dict(sys.modules, {"WebKit": self.webkit}):
            self.window.attach_bridge(bridge)
        bridge.install.assert_not_called()
        self.assertIsNone(self.window.bridge)
        bridge.install.side_effect = RuntimeError("/private/path")
        self.view.isKindOfClass_.return_value = True
        with patch.dict(sys.modules, {"WebKit": self.webkit}), \
                patch.object(desktop_hotkey.LOG, "warning") as warning:
            self.window.attach_bridge(bridge)
        self.assertIsNone(self.window.bridge)
        self.assertNotIn("/private/path", str(warning.call_args))

    def test_controller_attaches_only_while_running_with_a_bridge(self):
        platform = Mock()
        platform.dispatch.side_effect = lambda callback: callback()
        controller = desktop_hotkey.DesktopController(Mock(), Mock(), platform=platform)
        controller.attach_page_bridge()
        platform.attach_bridge.assert_not_called()
        controller.started = True
        controller.attach_page_bridge()
        platform.attach_bridge.assert_not_called()
        controller.page_bridge = bridge = Mock()
        controller.attach_page_bridge()
        platform.attach_bridge.assert_called_once_with(bridge)
        controller.stopped = True
        controller.attach_page_bridge()
        platform.attach_bridge.assert_called_once()


class RealWebKitBridgeTests(unittest.TestCase):
    def test_controls_reach_python_in_a_real_webview_under_the_production_csp(self):
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        completed = subprocess.run([sys.executable, "-m", "tests.desktop_bridge_probe"], cwd=ROOT, env=env,
                                   capture_output=True, text=True, timeout=90)
        self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
        result = json.loads(completed.stdout.strip().splitlines()[-1])
        # The probe really runs under the no-eval policy that defeats pywebview's api builder.
        self.assertEqual(result["eval"], "EvalError")
        self.assertEqual(result["interact"], "done")
        self.assertEqual(result["calls"], [["hide_window"], ["start_echo_calibration", False],
                                           ["open_external", "https://example.com/briefing"],
                                           ["cancel_echo_calibration"]])
        self.assertEqual(result["foreign_calls"], [])
        self.assertFalse(result["after_remove"])


if __name__ == "__main__":
    unittest.main()
