"""Menu-bar, physical hotkey and lifecycle regressions without native events."""

import threading
import types
import unittest
from dataclasses import dataclass
from enum import Enum, auto
from unittest.mock import Mock, patch

from app import menu_bar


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


class OverlayControllerTests(unittest.TestCase):
    def setUp(self):
        self.platform = QueuedPlatform()
        loaded = threading.Event()
        loaded.set()
        self.window = Mock(events=types.SimpleNamespace(loaded=loaded))
        self.window.run_js.side_effect = AssertionError("Do not wait on WKWebView from its main thread")
        self.window.ram_context = {"incognito": True, "messages": ["temporary private text"]}
        self.services = Mock()
        self.controller = menu_bar.OverlayController(self.window, self.services, self.platform)
        self.controller.started = True  # A running platform for interaction tests.
        ControlledWorker.instances = []
        worker_patch = patch("app.menu_bar.threading.Thread", ControlledWorker)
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
            order.append("menu_removed")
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
        self.assertEqual(order, ["services_stopped", "menu_removed", "window_destroyed"])
        self.assertTrue(self.controller.quitting)
        self.assertTrue(self.controller.stopped)
        self.assertIs(self.controller.on_closing(), True)
        self.services.restart_daemon.assert_not_called()

    def test_restart_and_quit_failures_leave_window_and_menu_alive_and_retryable(self):
        for method, operation in (
            (self.controller.restart_daemon, self.services.restart_daemon),
            (self.controller.quit_completely, self.services.stop_all),
        ):
            with self.subTest(operation=method.__name__), patch.object(menu_bar.LOG, "warning") as warning:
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

    def test_service_completion_queued_before_stop_does_not_destroy_or_update_menu_after_stop(self):
        for quit_after in (False, True):
            with self.subTest(quit_after=quit_after):
                platform = QueuedPlatform()
                window = Mock(events=self.window.events)
                controller = menu_bar.OverlayController(window, self.services, platform)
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
        chord = menu_bar.SummonChord(Keys, callback)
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
                    chord = menu_bar.SummonChord(Keys, callback)
                    chord.update(cmd, True)
                    chord.update(alt, True)
                    chord.update(KeyCode(46, "m"), True)
                    callback.assert_called_once_with()

    def test_shift_or_control_modified_chord_does_not_summon(self):
        for extra in (Keys.shift, Keys.shift_l, Keys.shift_r, Keys.ctrl, Keys.ctrl_l, Keys.ctrl_r):
            with self.subTest(extra=extra):
                callback = Mock()
                chord = menu_bar.SummonChord(Keys, callback)
                for key in (extra, Keys.cmd_l, Keys.alt_r, KeyCode(46, "M")):
                    chord.update(key, True)
                callback.assert_not_called()
                chord.update(KeyCode(46, "M"), False)
                chord.update(extra, False)
                chord.update(KeyCode(46, "µ"), True)
                callback.assert_called_once_with()

    def test_releasing_one_duplicate_modifier_does_not_rearm_held_chord(self):
        callback = Mock()
        chord = menu_bar.SummonChord(Keys, callback)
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
        chord = menu_bar.SummonChord(Keys, callback)
        chord.update(Keys.cmd_l, True)
        chord.update(Keys.alt_l, True)
        for key in (KeyCode(12, "q"), KeyCode(None, "m"), KeyCode(99, "private")):
            chord.update(key, True)
            chord.update(key, False)
        callback.assert_not_called()
        self.assertEqual(chord.modifiers, {Keys.cmd_l, Keys.alt_l})
        self.assertFalse(chord.m_pressed)
        self.assertNotIn("private", str(vars(chord)))


class CocoaMenuBarTests(unittest.TestCase):
    def setUp(self):
        self.controller = Mock()
        self.menu = menu_bar.CocoaMenuBar(self.controller)
        self.menu.hint = types.SimpleNamespace(title=self.menu.hotkey_message)
        self.trust = types.ModuleType("HIServices")
        self.trust.AXIsProcessTrusted = Mock(return_value=True)
        self.quartz = types.ModuleType("Quartz")
        self.quartz.CGPreflightListenEventAccess = Mock(return_value=True)
        self.keyboard = types.SimpleNamespace(Key=Keys, Listener=Mock())
        self.pynput = types.ModuleType("pynput")
        self.pynput.keyboard = self.keyboard

    def permission_modules(self):
        return patch.dict("sys.modules", {"HIServices": self.trust, "Quartz": self.quartz, "pynput": self.pynput})

    def test_permission_required_never_starts_a_listener_or_prompts_and_revocation_stops_old_listener(self):
        for trusted, permitted in ((False, False), (False, True), (True, False)):
            with self.subTest(trusted=trusted, permitted=permitted), self.permission_modules():
                listener = Mock()
                self.menu.listener = listener
                self.trust.AXIsProcessTrusted.return_value = trusted
                self.quartz.CGPreflightListenEventAccess.return_value = permitted
                self.menu._check_hotkey()
                listener.stop.assert_called_once_with()
                self.assertIsNone(self.menu.listener)
                self.assertEqual(self.menu.hotkey_state, "permission_required")
                self.assertIn("Accessibility / Input Monitoring", self.menu.hint.title)
                self.keyboard.Listener.assert_not_called()

    def test_granted_permission_creates_listen_only_listener_and_uses_existing_controller(self):
        listener = Mock()
        listener.is_alive.return_value = False
        self.keyboard.Listener.return_value = listener
        with self.permission_modules():
            self.menu._check_hotkey()
            listener.start.assert_called_once_with()
            self.assertEqual(self.menu.hotkey_state, "starting")
            options = self.keyboard.Listener.call_args.kwargs
            self.assertIs(options["suppress"], False)
            for key in (Keys.cmd_r, Keys.alt_l, KeyCode(46, "µ")):
                options["on_press"](key)
            self.controller.toggle.assert_called_once_with()
            options["on_release"](KeyCode(46, "µ"))
            listener.is_alive.return_value = True
            self.menu._check_hotkey()
            self.assertEqual(self.menu.hotkey_state, "active")
            self.keyboard.Listener.assert_called_once()
            self.quartz.CGPreflightListenEventAccess.return_value = False
            self.menu._check_hotkey()
            listener.stop.assert_called_once_with()
            self.assertIsNone(self.menu.listener)
            self.assertEqual(self.menu.hotkey_state, "permission_required")

    def test_injected_keys_are_ignored_before_chord_processing(self):
        listener = Mock()
        listener.is_alive.return_value = False
        self.keyboard.Listener.return_value = listener
        with self.permission_modules():
            self.menu._check_hotkey()
        options = self.keyboard.Listener.call_args.kwargs
        for key in (Keys.cmd_r, Keys.alt_l, KeyCode(46, "µ")):
            options["on_press"](key, injected=True)
        self.controller.toggle.assert_not_called()
        for key in (Keys.cmd_r, Keys.alt_l, KeyCode(46, "µ")):
            options["on_press"](key, injected=False)
        self.controller.toggle.assert_called_once_with()

    def test_failed_event_tap_retries_with_backoff_without_spinning_timer_or_leaking_listener(self):
        old, new = Mock(), Mock()
        old.is_alive.return_value = new.is_alive.return_value = False
        self.keyboard.Listener.side_effect = [old, new]
        with self.permission_modules(), patch.object(menu_bar.time, "monotonic", side_effect=[0, 0, 5, 11, 11]):
            self.menu._check_hotkey()
            self.menu._check_hotkey()
            self.keyboard.Listener.assert_called_once()
            old.stop.assert_not_called()
            self.menu._check_hotkey()
        self.assertEqual(self.keyboard.Listener.call_count, 2)
        old.stop.assert_called_once_with()
        new.start.assert_called_once_with()
        self.assertIs(self.menu.listener, new)

    def test_listener_failure_is_nonfatal_and_does_not_echo_private_error_text(self):
        self.keyboard.Listener.side_effect = RuntimeError("private environment")
        with self.permission_modules(), patch.object(menu_bar.LOG, "warning") as warning:
            self.menu._check_hotkey()
        self.assertEqual(self.menu.hotkey_state, "unavailable")
        self.assertIn("use Show Maximus", self.menu.hint.title)
        self.assertNotIn("private environment", str(warning.call_args))
        self.controller.toggle.assert_not_called()

    def test_stopped_permission_timer_callback_is_inert(self):
        self.menu.stopped = True
        with self.permission_modules():
            self.menu._check_hotkey()
        self.trust.AXIsProcessTrusted.assert_not_called()
        self.quartz.CGPreflightListenEventAccess.assert_not_called()
        self.keyboard.Listener.assert_not_called()

    def test_dispatch_uses_main_thread_directly_and_posts_worker_callbacks_without_waiting(self):
        helper = types.ModuleType("PyObjCTools")
        helper.AppHelper = types.SimpleNamespace(callAfter=Mock())
        callback = Mock()
        main = object()
        with patch.dict("sys.modules", {"PyObjCTools": helper}), \
                patch.object(menu_bar.threading, "main_thread", return_value=main), \
                patch.object(menu_bar.threading, "current_thread", return_value=main):
            self.menu.dispatch(callback)
        callback.assert_called_once_with()
        helper.AppHelper.callAfter.assert_not_called()
        callback.reset_mock()
        with patch.dict("sys.modules", {"PyObjCTools": helper}), \
                patch.object(menu_bar.threading, "main_thread", return_value=main), \
                patch.object(menu_bar.threading, "current_thread", return_value=object()):
            self.menu.dispatch(callback)
        callback.assert_not_called()
        helper.AppHelper.callAfter.assert_called_once_with(callback)

    def test_show_deminiaturizes_focuses_and_hide_only_orders_window_out(self):
        native = self.controller.window.native
        native.isMiniaturized.return_value = True
        native.isVisible.return_value = True
        native.isKeyWindow.return_value = True
        self.menu.app = Mock()
        self.menu.app.isActive.return_value = True
        self.menu.show()
        native.deminiaturize_.assert_called_once_with(None)
        self.menu.app.activateIgnoringOtherApps_.assert_called_once_with(True)
        native.makeKeyAndOrderFront_.assert_called_once_with(None)
        native.orderFrontRegardless.assert_called_once_with()
        self.assertTrue(self.menu.focused())
        self.menu.app.isActive.return_value = False
        self.assertFalse(self.menu.focused())
        self.menu.hide()
        native.orderOut_.assert_called_once_with(None)
        self.controller.window.destroy.assert_not_called()

    def test_input_focus_uses_native_async_webkit_without_eval_or_main_thread_wait(self):
        self.menu.focus_input()
        view = self.controller.window.native.contentView.return_value
        view.evaluateJavaScript_completionHandler_.assert_called_once_with(menu_bar.FOCUS_INPUT, None)
        self.controller.window.run_js.assert_not_called()
        self.controller.window.evaluate_js.assert_not_called()

    def test_install_uses_existing_cocoa_loop_and_installs_expected_menu_with_periodic_permission_recheck(self):
        items = []

        class FakeMenu:
            def __init__(self):
                self._menu = object()

            def add(self, item):
                items.append(item)

            def insert_before(self, title, item):
                index = next(index for index, candidate in enumerate(items) if candidate.title == title)
                items.insert(index, item)

        def make_item(title, callback=None):
            return types.SimpleNamespace(title=title, callback=callback, _menuitem=object())

        appkit = types.ModuleType("AppKit")
        appkit.NSApplication = Mock()
        appkit.NSApplicationActivationPolicyAccessory = 1
        appkit.NSWindowCloseButton = 0
        appkit.NSWindowCollectionBehaviorCanJoinAllSpaces = 8
        appkit.NSWindowCollectionBehaviorFullScreenAuxiliary = 16
        appkit.NSVariableStatusItemLength = -1
        appkit.NSStatusBar = Mock()
        rumps = types.ModuleType("rumps")
        rumps.__path__ = []
        runtime = types.ModuleType("rumps.rumps")
        runtime.Menu = FakeMenu  # rumps 0.4 does not export Menu at package level.
        rumps.MenuItem = Mock(side_effect=make_item)
        rumps.Timer = Mock()
        rumps.App = Mock()
        native = self.controller.window.native
        native.collectionBehavior.return_value = 4
        with patch.dict("sys.modules", {"AppKit": appkit, "rumps": rumps, "rumps.rumps": runtime}), \
                patch.object(self.menu, "_check_hotkey") as permissions:
            self.menu.install()
            permissions.assert_called_once_with()
            timer_callback, interval = rumps.Timer.call_args.args
            self.assertEqual(interval, 2)
            timer_callback(None)
            self.assertEqual(permissions.call_count, 2)
        appkit.NSApplication.sharedApplication.return_value.setActivationPolicy_.assert_called_once_with(1)
        native.standardWindowButton_.assert_called_once_with(0)
        native.standardWindowButton_.return_value.setHidden_.assert_called_once_with(False)
        native.setCollectionBehavior_.assert_called_once_with(28)
        self.assertEqual([item.title for item in items], [
            "Show Maximus", "Restart Daemon", "Shortcut: " + menu_bar.HOTKEY_LABEL, "Quit Completely",
        ])
        self.assertIs(items[0].callback, self.controller.show)
        self.assertIs(items[1].callback, self.controller.restart_daemon)
        self.assertIs(items[3].callback, self.controller.quit_completely)
        self.menu.item.button.return_value.setTitle_.assert_called_once_with("M")
        self.menu.item.setMenu_.assert_called_once_with(self.menu.menu._menu)
        self.menu.timer.start.assert_called_once_with()
        rumps.App.assert_not_called()

    def test_remove_stops_timer_listener_and_releases_status_and_callback_references(self):
        listener, timer, item = Mock(), Mock(), Mock()
        self.menu.listener, self.menu.timer, self.menu.item = listener, timer, item
        tokens = [object(), object()]
        items = [types.SimpleNamespace(_menuitem=token) for token in tokens]
        self.menu.menu = Mock()
        self.menu.menu.values.return_value = items
        mapping = {token: (self.controller, "callback") for token in tokens}
        appkit = types.ModuleType("AppKit")
        bar = Mock()
        appkit.NSStatusBar = Mock()
        appkit.NSStatusBar.systemStatusBar.return_value = bar
        rumps_package = types.ModuleType("rumps")
        rumps_package.__path__ = []
        rumps_runtime = types.ModuleType("rumps.rumps")
        rumps_runtime.NSApp = types.SimpleNamespace(_ns_to_py_and_callback=mapping)
        with patch.dict("sys.modules", {"AppKit": appkit, "rumps": rumps_package, "rumps.rumps": rumps_runtime}):
            self.menu.remove()
            self.menu.remove()
        listener.stop.assert_called_once_with()
        timer.stop.assert_called_once_with()
        bar.removeStatusItem_.assert_called_once_with(item)
        self.assertEqual(mapping, {})
        self.assertIsNone(self.menu.listener)
        self.assertIsNone(self.menu.timer)
        self.assertIsNone(self.menu.item)
        self.assertIsNone(self.menu.menu)
        self.assertTrue(self.menu.stopped)


if __name__ == "__main__":
    unittest.main()
