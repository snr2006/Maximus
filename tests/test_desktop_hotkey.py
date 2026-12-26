"""Native controls, physical hotkey and lifecycle regressions without native events."""

import threading
import types
import unittest
from dataclasses import dataclass
from enum import Enum, auto
from unittest.mock import Mock, patch

from app import desktop_hotkey


class Keys(Enum):
    cmd = auto()
    cmd_l = auto()
    cmd_r = auto()
    alt = auto()
    alt_l = auto()
    alt_r = auto()
    shift = auto()
    shift_l = auto()
    shift_r = auto()
    ctrl = auto()
    ctrl_l = auto()
    ctrl_r = auto()


@dataclass(frozen=True)
class KeyCode:
    vk: int | None
    char: str


class QueuedPlatform:
    """Run queued Cocoa callbacks explicitly, keeping worker completion separate."""

    def __init__(self):
        self.pending = []
        self.calls = []
        self.visible = True
        self.key = True
        self.active = True

    def dispatch(self, callback):
        self.pending.append(callback)

    def flush(self):
        for _ in range(100):
            if not self.pending:
                return
            self.pending.pop(0)()
        raise AssertionError("Unbounded UI callback loop")

    def install(self):
        self.calls.append("install")

    def show(self):
        self.calls.append("show")
        self.visible = self.key = self.active = True

    def hide(self):
        self.calls.append("hide")
        self.visible = self.key = self.active = False

    def focus_input(self):
        self.calls.append("focus_input")

    def focused(self):
        return self.visible and self.key and self.active

    def status(self, text):
        self.calls.append(("status", text))

    def remove(self):
        self.calls.append("remove")


class ControlledWorker:
    instances = []

    def __init__(self, *, target, name, daemon):
        self.target = target
        self.name = name
        self.daemon = daemon
        self.started = False
        self.__class__.instances.append(self)

    def start(self):
        self.started = True

    def finish(self):
        if not self.started:
            raise AssertionError("Worker was not started")
        self.target()


class DesktopControllerTests(unittest.TestCase):
    def setUp(self):
        self.platform = QueuedPlatform()
        loaded = threading.Event()
        loaded.set()
        self.window = Mock(events=types.SimpleNamespace(loaded=loaded))
        self.window.run_js.side_effect = AssertionError("Do not wait on WKWebView from its main thread")
        self.window.ram_context = {"incognito": True, "messages": ["temporary private text"]}
        self.services = Mock()
        self.controller = desktop_hotkey.DesktopController(self.window, self.services, self.platform)
        self.controller.started = True  # A running platform for interaction tests.
        ControlledWorker.instances = []
        worker_patch = patch("app.desktop_hotkey.threading.Thread", ControlledWorker)
        worker_patch.start()
        self.addCleanup(worker_patch.stop)

    def test_start_installs_once_and_focuses_only_when_loaded(self):
        self.controller.started = False
        self.controller.start()
        self.controller.start()
        self.assertEqual(self.platform.calls, [])
        self.platform.flush()
        self.assertEqual(self.platform.calls, ["install", "show", "focus_input"])
        self.assertTrue(self.controller.started)
        self.window.run_js.assert_not_called()
        self.window.evaluate_js.assert_not_called()

    def test_loaded_show_arriving_before_shown_waits_for_native_install(self):
        self.controller.started = False
        self.controller.show()
        self.controller.toggle()
        self.platform.flush()
        self.assertEqual(self.platform.calls, [])
        self.controller.start()
        self.platform.flush()
        self.assertEqual(self.platform.calls, ["install", "show", "focus_input"])

    def test_show_before_page_load_does_not_touch_javascript_or_focus(self):
        self.window.events.loaded.clear()
        self.controller.show()
        self.platform.flush()
        self.assertEqual(self.platform.calls, ["show"])
        self.window.run_js.assert_not_called()
        self.window.events.loaded.set()
        self.controller.show()
        self.platform.flush()
        self.assertEqual(self.platform.calls[-2:], ["show", "focus_input"])

    def test_red_close_hides_and_cancels_without_reloading_page_or_clearing_ram(self):
        ram = self.window.ram_context
        self.assertIs(self.controller.on_closing(), False)
        self.assertEqual(self.platform.calls, [])
        self.platform.flush()
        self.assertEqual(self.platform.calls, ["hide"])
        self.assertFalse(self.controller.stopped)
        self.assertFalse(self.controller.quitting)
        self.assertIs(self.window.ram_context, ram)
        self.assertEqual(ram["messages"], ["temporary private text"])
        self.window.destroy.assert_not_called()
        self.window.load_url.assert_not_called()
        self.window.run_js.assert_not_called()
        self.services.stop_all.assert_not_called()
        self.services.ensure_running.assert_not_called()

    def test_focused_toggle_hides_but_hidden_and_visible_inactive_windows_summon(self):
        self.controller.toggle()
        self.platform.flush()
        self.assertEqual(self.platform.calls, ["hide"])
        self.controller.toggle()
        self.platform.flush()
        self.assertEqual(self.platform.calls[-2:], ["show", "focus_input"])
        self.platform.active = False
        self.assertTrue(self.platform.visible)
        self.controller.toggle()
        self.platform.flush()
        self.assertEqual(self.platform.calls[-2:], ["show", "focus_input"])
        self.window.destroy.assert_not_called()

    def test_background_page_load_never_steals_focus_or_reveals_hidden_window(self):
        for visible, active in ((True, False), (False, False)):
            self.platform.visible, self.platform.active = visible, active
            self.controller.focus_if_active()
            self.platform.flush()
            self.assertEqual(self.platform.calls, [])
        self.platform.visible = self.platform.active = True
        self.controller.focus_if_active()
        self.platform.flush()
        self.assertEqual(self.platform.calls, ["focus_input"])

    def test_queued_callbacks_after_stop_are_inert_and_remove_is_idempotent(self):
        self.controller.start()
        self.controller.show()
        self.controller.hide()
        self.controller.toggle()
        self.controller.stop()
        self.controller.stop()
        self.platform.flush()
        self.assertEqual(self.platform.calls, ["remove"])
        self.window.destroy.assert_not_called()

    def test_restart_runs_in_worker_and_duplicate_actions_are_ignored(self):
        self.controller.restart_daemon()
        self.controller.restart_daemon()
        self.controller.quit_completely()
        self.services.restart_daemon.assert_not_called()
        self.assertTrue(self.controller.busy)
        self.assertEqual(len(ControlledWorker.instances), 1)
        worker = ControlledWorker.instances[0]
        self.assertTrue(worker.daemon)
        self.assertEqual(worker.name, "maximus-service-control")
        worker.finish()
        self.services.restart_daemon.assert_called_once_with()
        self.assertTrue(self.controller.busy)
        self.platform.flush()
        self.assertFalse(self.controller.busy)
        self.assertEqual(self.platform.calls[-1], ("status", "Daemon restarted"))
        self.window.destroy.assert_not_called()
        self.services.stop_all.assert_not_called()
        self.assertFalse(self.controller.stopped)

    def test_explicit_quit_destroys_only_after_both_service_operations_succeed(self):
        order = []
        self.services.stop_all.side_effect = lambda: order.append("services_stopped")
        original_remove = self.platform.remove

        def remove():
            order.append("native_callbacks_removed")
            original_remove()

        self.platform.remove = remove
        self.window.destroy.side_effect = lambda: order.append("window_destroyed")
        self.controller.quit_completely()
        self.assertEqual(order, [])
        self.assertIs(self.controller.on_closing(), False)
        ControlledWorker.instances[0].finish()
        self.assertEqual(order, ["services_stopped"])
        self.window.destroy.assert_not_called()
        self.platform.flush()
        self.assertEqual(order, ["services_stopped", "native_callbacks_removed", "window_destroyed"])
        self.assertTrue(self.controller.quitting)
        self.assertTrue(self.controller.stopped)
        self.assertIs(self.controller.on_closing(), True)
        self.services.restart_daemon.assert_not_called()

    def test_a_run_that_would_be_cancelled_is_asked_about_first(self):
        for method, operation, quitting in ((self.controller.restart_daemon, self.services.restart_daemon, False), (self.controller.quit_completely, self.services.stop_all, True)):
            with self.subTest(operation=method.__name__):
                self.controller.may_stop = Mock(return_value=False)
                method()
                self.controller.may_stop.assert_not_called()                 # never on the Cocoa thread, which shows the question
                ControlledWorker.instances[-1].finish()
                self.platform.flush()
                self.controller.may_stop.assert_called_once_with(quitting)
                operation.assert_not_called()
                self.assertEqual((self.controller.busy, self.controller.quitting, self.controller.stopped), (False, False, False))
                self.window.destroy.assert_not_called()
                self.controller.may_stop.return_value = True
                method()
                ControlledWorker.instances[-1].finish()
                self.platform.flush()
                operation.assert_called_once_with()

    def test_restart_and_quit_failures_leave_window_alive_and_retryable(self):
        for method, operation in (
            (self.controller.restart_daemon, self.services.restart_daemon),
            (self.controller.quit_completely, self.services.stop_all),
        ):
            with self.subTest(operation=method.__name__), patch.object(desktop_hotkey.LOG, "warning") as warning:
                operation.side_effect = RuntimeError("private paths and environment")
                method()
                ControlledWorker.instances[-1].finish()
                self.platform.flush()
                self.assertFalse(self.controller.busy)
                self.assertFalse(self.controller.stopped)
                self.assertFalse(self.controller.quitting)
                self.assertEqual(self.platform.calls[-1], ("status", "Service action failed; try again."))
                self.assertNotIn("private", str(warning.call_args))
                self.window.destroy.assert_not_called()
                self.assertNotIn("remove", self.platform.calls)
                operation.side_effect = None

    def test_service_completion_queued_before_stop_does_not_destroy_or_update_native_ui_after_stop(self):
        for quit_after in (False, True):
            with self.subTest(quit_after=quit_after):
                platform = QueuedPlatform()
                window = Mock(events=self.window.events)
                controller = desktop_hotkey.DesktopController(window, self.services, platform)
                action = controller.quit_completely if quit_after else controller.restart_daemon
                action()
                ControlledWorker.instances[-1].finish()
                controller.stop()
                before = list(platform.calls)
                platform.flush()
                self.assertEqual(platform.calls, before)
                window.destroy.assert_not_called()

    def test_stopped_controller_refuses_new_service_workers(self):
        self.controller.stop()
        self.controller.restart_daemon()
        self.controller.quit_completely()
        self.assertEqual(ControlledWorker.instances, [])
        self.services.restart_daemon.assert_not_called()
        self.services.stop_all.assert_not_called()


class SummonChordTests(unittest.TestCase):
    def test_option_translated_mu_uses_physical_m_and_suppresses_key_repeat(self):
        callback = Mock()
        chord = desktop_hotkey.SummonChord(Keys, callback)
        chord.update(Keys.cmd_l, True)
        chord.update(Keys.alt_l, True)
        m = KeyCode(46, "µ")
        chord.update(m, True)
        for _ in range(10):
            chord.update(m, True)
            chord.update(Keys.alt_l, True)
        callback.assert_called_once_with()
        chord.update(m, False)
        chord.update(m, True)
        self.assertEqual(callback.call_count, 2)

    def test_either_left_or_right_modifier_combination_works(self):
        for cmd in (Keys.cmd, Keys.cmd_l, Keys.cmd_r):
            for alt in (Keys.alt, Keys.alt_l, Keys.alt_r):
                with self.subTest(cmd=cmd, alt=alt):
                    callback = Mock()
                    chord = desktop_hotkey.SummonChord(Keys, callback)
                    chord.update(cmd, True)
                    chord.update(alt, True)
                    chord.update(KeyCode(46, "m"), True)
                    callback.assert_called_once_with()

    def test_shift_or_control_modified_chord_does_not_summon(self):
        for extra in (Keys.shift, Keys.shift_l, Keys.shift_r, Keys.ctrl, Keys.ctrl_l, Keys.ctrl_r):
            with self.subTest(extra=extra):
                callback = Mock()
                chord = desktop_hotkey.SummonChord(Keys, callback)
                for key in (extra, Keys.cmd_l, Keys.alt_r, KeyCode(46, "M")):
                    chord.update(key, True)
                callback.assert_not_called()
                chord.update(KeyCode(46, "M"), False)
                chord.update(extra, False)
                chord.update(KeyCode(46, "µ"), True)
                callback.assert_called_once_with()

    def test_releasing_one_duplicate_modifier_does_not_rearm_held_chord(self):
        callback = Mock()
        chord = desktop_hotkey.SummonChord(Keys, callback)
        for key in (Keys.cmd_l, Keys.cmd_r, Keys.alt_l, Keys.alt_r, KeyCode(46, "m")):
            chord.update(key, True)
        chord.update(Keys.cmd_l, False)
        chord.update(Keys.alt_l, False)
        chord.update(KeyCode(46, "µ"), True)
        callback.assert_called_once_with()
        chord.update(Keys.cmd_r, False)
        chord.update(Keys.cmd_r, True)
        self.assertEqual(callback.call_count, 2)

    def test_unrelated_characters_are_never_retained_or_used_as_the_shortcut(self):
        callback = Mock()
        chord = desktop_hotkey.SummonChord(Keys, callback)
        chord.update(Keys.cmd_l, True)
        chord.update(Keys.alt_l, True)
        for key in (KeyCode(12, "q"), KeyCode(None, "m"), KeyCode(99, "private")):
            chord.update(key, True)
            chord.update(key, False)
        callback.assert_not_called()
        self.assertEqual(chord.modifiers, {Keys.cmd_l, Keys.alt_l})
        self.assertFalse(chord.m_pressed)
        self.assertNotIn("private", str(vars(chord)))


class HotkeyMonitorTests(unittest.TestCase):
    def setUp(self):
        self.callback = Mock()
        self.monitor = desktop_hotkey.HotkeyMonitor(self.callback)
        self.trust = types.ModuleType("HIServices")
        self.trust.AXIsProcessTrusted = Mock(return_value=True)
        self.quartz = types.ModuleType("Quartz")
        self.quartz.CGPreflightListenEventAccess = Mock(return_value=True)
        self.keyboard = types.SimpleNamespace(Key=Keys, Listener=Mock())
        self.pynput = types.ModuleType("pynput")
        self.pynput.keyboard = self.keyboard

    def permission_modules(self):
        return patch.dict("sys.modules", {"HIServices": self.trust, "Quartz": self.quartz,
                                         "pynput": self.pynput})

    def test_listener_supervisor_has_explicit_background_daemon_thread(self):
        self.assertTrue(self.monitor.thread.daemon)
        self.assertEqual(self.monitor.thread.name, "maximus-global-hotkey")
        self.assertEqual(self.monitor.thread._target, self.monitor.hotkey_listener)
        self.assertIsNone(self.monitor.listener)
        with patch.object(self.monitor.thread, "start") as start:
            self.monitor.start()
        start.assert_called_once_with()
        self.trust.AXIsProcessTrusted.assert_not_called()
        self.keyboard.Listener.assert_not_called()

    def test_worker_handles_permission_api_failure_without_crashing_gui(self):
        self.monitor.stopped = Mock()
        self.monitor.stopped.is_set.side_effect = [False, True]
        with patch.object(self.monitor, "_check_hotkey", side_effect=OSError("private error")), \
                patch.object(desktop_hotkey.LOG, "warning") as warning:
            self.monitor.hotkey_listener()
        self.assertEqual(self.monitor.state, "unavailable")
        self.monitor.stopped.wait.assert_called_once_with(2)
        self.assertNotIn("private error", str(warning.call_args))

    def test_worker_checks_permissions_without_busy_wait(self):
        self.monitor.stopped = Mock()
        self.monitor.stopped.is_set.side_effect = [False, True]
        with patch.object(self.monitor, "_check_hotkey") as check:
            self.monitor.hotkey_listener()
        check.assert_called_once_with()
        self.monitor.stopped.wait.assert_called_once_with(2)

    def test_permission_denial_and_revocation_stop_listener_without_prompt_or_input(self):
        for trusted, permitted in ((False, False), (False, True), (True, False)):
            with self.subTest(trusted=trusted, permitted=permitted), self.permission_modules():
                listener = Mock()
                self.monitor.listener = listener
                self.trust.AXIsProcessTrusted.return_value = trusted
                self.quartz.CGPreflightListenEventAccess.return_value = permitted
                self.monitor._check_hotkey()
                listener.stop.assert_called_once_with()
                self.assertIsNone(self.monitor.listener)
                self.assertEqual(self.monitor.state, "permission_required")
                self.keyboard.Listener.assert_not_called()

    def test_permitted_listener_tracks_only_requested_chord_and_ignores_injected_keys(self):
        listener = Mock()
        listener.is_alive.return_value = False
        self.keyboard.Listener.return_value = listener
        with self.permission_modules():
            self.monitor._check_hotkey()
        options = self.keyboard.Listener.call_args.kwargs
        self.assertIs(options["suppress"], False)
        listener.start.assert_called_once_with()
        for key in (Keys.cmd_r, Keys.alt_l, KeyCode(46, "µ")):
            options["on_press"](key, injected=True)
        self.callback.assert_not_called()
        for key in (Keys.cmd_r, Keys.alt_l, KeyCode(46, "µ")):
            options["on_press"](key)
        self.callback.assert_called_once_with()
        options["on_release"](KeyCode(46, "µ"))
        listener.is_alive.return_value = True
        with self.permission_modules():
            self.monitor._check_hotkey()
        self.assertEqual(self.monitor.state, "active")
        self.keyboard.Listener.assert_called_once()

    def test_failed_event_tap_has_bounded_retry_and_releases_previous_listener(self):
        old, new = Mock(), Mock()
        old.is_alive.return_value = new.is_alive.return_value = False
        self.keyboard.Listener.side_effect = [old, new]
        with self.permission_modules(), patch.object(desktop_hotkey.time, "monotonic", side_effect=[0, 0, 5, 11, 11]):
            self.monitor._check_hotkey()
            self.monitor._check_hotkey()
            self.keyboard.Listener.assert_called_once()
            old.stop.assert_not_called()
            self.monitor._check_hotkey()
        self.assertEqual(self.keyboard.Listener.call_count, 2)
        old.stop.assert_called_once_with()
        new.start.assert_called_once_with()

    def test_stop_is_idempotent_nonblocking_and_prevents_late_permission_check(self):
        listener = Mock()
        self.monitor.listener = listener
        self.monitor.stop()
        self.monitor.stop()
        with self.permission_modules():
            self.monitor._check_hotkey()
        listener.stop.assert_called_once_with()
        self.assertTrue(self.monitor.stopped.is_set())
        self.assertIsNone(self.monitor.listener)
        self.trust.AXIsProcessTrusted.assert_not_called()

    def test_listener_stop_error_is_sanitized_and_nonfatal(self):
        listener = Mock()
        listener.stop.side_effect = RuntimeError("private text")
        self.monitor.listener = listener
        with patch.object(desktop_hotkey.LOG, "warning") as warning:
            self.monitor.stop()
        self.assertIsNone(self.monitor.listener)
        self.assertNotIn("private text", str(warning.call_args))


class CocoaWindowTests(unittest.TestCase):
    def setUp(self):
        foundation = patch.dict("sys.modules", {"Foundation": types.SimpleNamespace(
            NSTimer=Mock(), NSRunLoop=Mock(), NSRunLoopCommonModes="common")})
        foundation.start()
        self.addCleanup(foundation.stop)
        self.controller = Mock()
        self.native = self.controller.window.native
        self.window = desktop_hotkey.CocoaWindow(self.controller)
        self.window.hotkey = Mock()
        self.appkit = types.ModuleType("AppKit")
        self.appkit.NSApplication = Mock()
        self.appkit.NSApplication.sharedApplication.return_value.mainMenu.return_value.itemArray.return_value = []
        self.appkit.NSApplicationActivationPolicyRegular = 0
        self.appkit.NSWindowCloseButton = 0
        self.appkit.NSWindowMiniaturizeButton = 1
        self.appkit.NSWindowZoomButton = 2

    def test_install_restores_three_traffic_lights_and_keeps_regular_dock_presence(self):
        original, delegate = object(), object()
        with patch.dict("sys.modules", {"AppKit": self.appkit}), \
                patch.object(desktop_hotkey, "application_callbacks", return_value=(original, delegate)) as callbacks:
            self.window.install()
        app = self.appkit.NSApplication.sharedApplication.return_value
        app.setActivationPolicy_.assert_called_once_with(0)
        self.assertEqual(self.native.standardWindowButton_.call_args_list,
                         [unittest.mock.call(0), unittest.mock.call(1), unittest.mock.call(2)])
        self.assertEqual(self.native.standardWindowButton_.return_value.setHidden_.call_args_list,
                         [unittest.mock.call(False)] * 3)
        callbacks.assert_called_once_with(app, self.controller)
        self.window.hotkey.start.assert_called_once_with()
        self.assertIs(self.window.original_delegate, original)
        self.assertIs(self.window.delegate, delegate)
        app.run.assert_not_called()
        app.setMainMenu_.assert_not_called()

    def test_hotkey_worker_start_failure_does_not_prevent_native_window_install(self):
        self.window.hotkey.start.side_effect = RuntimeError("private failure")
        with patch.dict("sys.modules", {"AppKit": self.appkit}), \
                patch.object(desktop_hotkey, "application_callbacks", return_value=(object(), object())), \
                patch.object(desktop_hotkey.LOG, "warning") as warning:
            self.window.install()
        self.assertIsNotNone(self.window.delegate)
        self.assertNotIn("private failure", str(warning.call_args))

    def test_native_install_skips_missing_buttons_without_exception(self):
        self.native.standardWindowButton_.return_value = None
        with patch.dict("sys.modules", {"AppKit": self.appkit}), \
                patch.object(desktop_hotkey, "application_callbacks", return_value=(object(), object())):
            self.window.install()
        self.window.hotkey.start.assert_called_once_with()

    def test_dispatch_main_calls_directly_worker_posts_without_wait(self):
        helper = types.ModuleType("PyObjCTools")
        helper.AppHelper = types.SimpleNamespace(callAfter=Mock())
        callback = Mock()
        main = object()
        with patch.dict("sys.modules", {"PyObjCTools": helper}), \
                patch.object(desktop_hotkey.threading, "main_thread", return_value=main), \
                patch.object(desktop_hotkey.threading, "current_thread", return_value=main):
            self.window.dispatch(callback)
        callback.assert_called_once_with()
        helper.AppHelper.callAfter.assert_not_called()
        callback.reset_mock()
        with patch.dict("sys.modules", {"PyObjCTools": helper}), \
                patch.object(desktop_hotkey.threading, "main_thread", return_value=main), \
                patch.object(desktop_hotkey.threading, "current_thread", return_value=object()):
            self.window.dispatch(callback)
        callback.assert_not_called()
        helper.AppHelper.callAfter.assert_called_once_with(callback)

    def test_show_deminiaturizes_and_focuses_hide_keeps_webview_alive(self):
        self.native.isMiniaturized.return_value = True
        self.native.isVisible.return_value = True
        self.native.isKeyWindow.return_value = True
        self.window.app = Mock()
        self.window.app.isActive.return_value = True
        self.window.show()
        self.native.deminiaturize_.assert_called_once_with(None)
        self.window.app.activateIgnoringOtherApps_.assert_called_once_with(True)
        self.native.makeKeyAndOrderFront_.assert_called_once_with(None)
        self.native.orderFrontRegardless.assert_not_called()
        self.native.setLevel_.assert_not_called()
        self.native.isMiniaturized.return_value = False
        self.assertTrue(self.window.focused())
        self.native.isMiniaturized.return_value = True
        self.assertFalse(self.window.focused())
        self.native.isMiniaturized.return_value = False
        self.window.app.isActive.return_value = False
        self.assertFalse(self.window.focused())
        self.window.hide()
        self.native.orderOut_.assert_called_once_with(None)
        self.controller.window.destroy.assert_not_called()

    def test_duplicate_launch_notification_is_consumed_once_on_cocoa_tick(self):
        self.window.app = Mock()
        self.window.app.mainMenu.return_value = None
        self.window.signals_refreshed = True
        self.controller.show_requested = threading.Event()
        self.controller.show_requested.set()
        self.window._tick(None)
        self.window._tick(None)
        self.controller.show.assert_called_once_with()
        self.assertFalse(self.controller.show_requested.is_set())

    def test_focus_is_native_async_javascript_without_csp_eval_or_main_thread_wait(self):
        self.window.focus_input()
        self.native.contentView.return_value.evaluateJavaScript_completionHandler_.assert_called_once_with(
            desktop_hotkey.FOCUS_INPUT, None)
        self.controller.window.run_js.assert_not_called()
        self.controller.window.evaluate_js.assert_not_called()

    def test_remove_stops_background_listener_and_restores_renderer_delegate(self):
        original, delegate = object(), object()
        self.window.original_delegate, self.window.delegate = original, delegate
        self.window.app = Mock()
        self.window.app.delegate.return_value = delegate
        self.window.remove()
        self.window.app.setDelegate_.assert_called_once_with(original)
        self.window.hotkey.stop.assert_called_once_with()
        self.assertIsNone(self.window.delegate)
        self.window.remove()
        self.window.app.setDelegate_.assert_called_once()

    def test_remove_does_not_replace_a_delegate_changed_by_renderer(self):
        self.window.delegate = object()
        self.window.app = Mock()
        self.window.app.delegate.return_value = object()
        self.window.remove()
        self.window.app.setDelegate_.assert_not_called()

    def test_delegate_extends_renderer_restoration_and_routes_cmd_q_and_dock_reopen(self):
        class RendererDelegate:
            @classmethod
            def alloc(cls):
                return cls()

            def init(self):
                return self

            def applicationSupportsSecureRestorableState_(self, app):
                return True

        original = RendererDelegate()
        app = Mock()
        app.delegate.return_value = original
        saved, delegate = desktop_hotkey.application_callbacks(app, self.controller)
        self.assertIs(saved, original)
        self.assertIsInstance(delegate, RendererDelegate)
        self.assertTrue(delegate.applicationSupportsSecureRestorableState_(app))
        app.setDelegate_.assert_called_once_with(delegate)
        self.assertEqual(delegate.applicationShouldTerminate_(app), 1)
        self.controller.terminate.assert_called_once_with()
        self.controller.quit_completely.assert_not_called()
        delegate.maximusQuit_(app)
        self.controller.quit_completely.assert_called_once_with()
        self.assertIs(delegate.applicationShouldHandleReopen_hasVisibleWindows_(app, False), True)
        self.controller.show.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
