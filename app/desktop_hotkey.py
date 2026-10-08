"""Native window lifecycle and a background, listen-only macOS summon chord."""

import logging
import threading
import time


LOG = logging.getLogger("maximus.desktop")
HOTKEY_LABEL = "Cmd + Option + M"
FOCUS_INPUT = "document.getElementById('input')?.focus({preventScroll: true});"


class SummonChord:
    """Track only chord keys, using physical M so Option's µ translation is harmless."""

    def __init__(self, keys, callback):
        self.callback = callback
        self.groups = {"cmd": {keys.cmd, keys.cmd_l, keys.cmd_r},
                       "alt": {keys.alt, keys.alt_l, keys.alt_r},
                       "shift": {keys.shift, keys.shift_l, keys.shift_r},
                       "ctrl": {keys.ctrl, keys.ctrl_l, keys.ctrl_r}}
        self.modifiers = set()
        self.m_pressed = False
        self.fired = False

    def update(self, key, pressed):
        if any(key in group for group in self.groups.values()):
            if pressed:
                self.modifiers.add(key)
            else:
                self.modifiers.discard(key)
        elif getattr(key, "vk", None) == 46:
            self.m_pressed = pressed
        else:
            return  # Never retain or log typed text.
        active = (self.m_pressed and bool(self.modifiers & self.groups["cmd"])
                  and bool(self.modifiers & self.groups["alt"])
                  and not bool(self.modifiers & (self.groups["shift"] | self.groups["ctrl"])))
        if active and not self.fired:
            self.fired = True
            self.callback()
        elif not active:
            self.fired = False


class DesktopController:
    """Hide retains WKWebView/RAM; only explicit complete quit releases the window."""

    def __init__(self, window, services, platform=None):
        self.window = window
        self.services = services
        self.platform = platform or CocoaWindow(self)
        self.quitting = False
        self.busy = False
        self.started = False
        self.stopped = False

    def start(self):
        self.platform.dispatch(self._start)

    def _start(self):
        if self.started or self.stopped:
            return
        self.platform.install()
        self.started = True
        self.show()

    def show(self, *_):
        self.platform.dispatch(self._show)

    def _show(self):
        if not self.started or self.quitting or self.stopped:
            return
        self.platform.show()
        # Focus without an eval wrapper or blocking the Cocoa loop.
        if self.window.events.loaded.is_set():
            self.platform.focus_input()

    def hide(self, *_):
        self.platform.dispatch(self._hide)

    def _hide(self):
        if not self.quitting and not self.stopped:
            self.platform.hide()

    def toggle(self):
        self.platform.dispatch(self._toggle)

    def _toggle(self):
        if not self.started or self.quitting or self.stopped:
            return
        if self.platform.focused():
            self._hide()
        else:
            self._show()

    def on_closing(self):
        if self.quitting:
            return True
        self.hide()
        return False  # pywebview cancels native close synchronously.

    def restart_daemon(self, *_):
        self._service_action(self.services.restart_daemon, False)

    def quit_completely(self, *_):
        self._service_action(self.services.stop_all, True)

    def _service_action(self, operation, quit_after):
        if self.busy or self.quitting or self.stopped:
            return
        self.busy = True
        self.platform.status("Restarting daemon…" if not quit_after else "Quitting Maximus…")

        def work():
            try:
                operation()
                error = None
            except Exception as failure:
                LOG.warning("Desktop service action failed (%s)", type(failure).__name__)
                error = "Service action failed; try again."
            self.platform.dispatch(lambda: self._service_finished(error, quit_after))

        threading.Thread(target=work, name="maximus-service-control", daemon=True).start()

    def _service_finished(self, error, quit_after):
        self.busy = False
        if self.stopped:
            return
        if error:
            self.platform.status(error)
        elif quit_after:
            self.quitting = True
            self.stop()
            self.window.destroy()
        else:
            self.platform.status("Daemon restarted")

    def stop(self):
        if self.stopped:
            return
        self.stopped = True
        self.platform.remove()


class HotkeyMonitor:
    """Supervise pynput entirely off the Cocoa thread, without permission prompts."""

    def __init__(self, callback):
        self.callback = callback
        self.listener = None
        self.lock = threading.RLock()
        self.stopped = threading.Event()
        self.state = "not_started"
        self.retry_after = 0
        self.thread = threading.Thread(target=self.hotkey_listener,
                                       name="maximus-global-hotkey", daemon=True)

    def start(self):
        self.thread.start()

    def hotkey_listener(self):
        while not self.stopped.is_set():
            try:
                self._check_hotkey()
            except Exception as error:
                LOG.warning("Global shortcut unavailable (%s)", type(error).__name__)
                self._stop_listener()
                self._status("unavailable")
                self.retry_after = time.monotonic() + 10
            self.stopped.wait(2)
        self._stop_listener()

    def _check_hotkey(self):
        if self.stopped.is_set():
            return
        import HIServices
        import Quartz
        if not bool(HIServices.AXIsProcessTrusted()) or not bool(Quartz.CGPreflightListenEventAccess()):
            self._stop_listener()
            self._status("permission_required")
            return  # User grants Accessibility/Input Monitoring in macOS Settings.
        with self.lock:
            if self.listener is not None and self.listener.is_alive():
                self._status("active")
                return
            if self.listener is not None:
                self._status("unavailable")
            if time.monotonic() < self.retry_after:
                return
            self._stop_listener()
            from pynput import keyboard
            chord = SummonChord(keyboard.Key, self.callback)
            listener = keyboard.Listener(
                on_press=lambda key, injected=False: None if injected else chord.update(key, True),
                on_release=lambda key, injected=False: None if injected else chord.update(key, False),
                suppress=False)
            self.listener = listener
            if self.stopped.is_set():
                self._stop_listener()
                return
            listener.start()
            self.retry_after = time.monotonic() + 10
            self._status("starting")

    def _status(self, state):
        if state != self.state:
            LOG.info("Global summon shortcut: %s", state)
        self.state = state

    def _stop_listener(self):
        with self.lock:
            if self.listener is not None:
                try:
                    self.listener.stop()
                except Exception as error:
                    LOG.warning("Global shortcut cleanup failed (%s)", type(error).__name__)
                self.listener = None

    def stop(self):
        self.stopped.set()
        self._stop_listener()
        # Never join an event-tap thread from the Cocoa event loop.


def application_callbacks(app, controller):
    """Extend pywebview's delegate, retaining its event loop/restoration behavior."""
    original = app.delegate()

    class MaximusApplicationDelegate(type(original)):
        def applicationShouldTerminate_(self, sender):
            controller.quit_completely()
            return 0  # Cancel now; the worker closes the retained window on success.

        def applicationShouldHandleReopen_hasVisibleWindows_(self, sender, visible):
            controller.show()
            return True

    delegate = MaximusApplicationDelegate.alloc().init()
    app.setDelegate_(delegate)
    return original, delegate


class CocoaWindow:
    """Use pywebview's native Cocoa window; never own another application loop."""

    def __init__(self, controller):
        self.controller = controller
        self.app = None
        self.original_delegate = None
        self.delegate = None
        self.hotkey = HotkeyMonitor(controller.toggle)

    def dispatch(self, callback):
        from PyObjCTools import AppHelper
        if threading.current_thread() is threading.main_thread():
            callback()
        else:
            AppHelper.callAfter(callback)

    def install(self):
        import AppKit
        self.app = AppKit.NSApplication.sharedApplication()
        self.app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)
        native = self.controller.window.native
        for kind in (AppKit.NSWindowCloseButton, AppKit.NSWindowMiniaturizeButton,
                     AppKit.NSWindowZoomButton):
            button = native.standardWindowButton_(kind)
            if button is not None:
                button.setHidden_(False)
        self.original_delegate, self.delegate = application_callbacks(self.app, self.controller)
        try:
            self.hotkey.start()
        except Exception as error:
            LOG.warning("Global shortcut worker unavailable (%s)", type(error).__name__)
        LOG.info("Maximus native controls installed; pywebview owns the main Cocoa loop")

    def show(self):
        native = self.controller.window.native
        if native.isMiniaturized():
            native.deminiaturize_(None)
        self.app.activateIgnoringOtherApps_(True)
        native.makeKeyAndOrderFront_(None)
        native.orderFrontRegardless()

    def hide(self):
        self.controller.window.native.orderOut_(None)

    def focus_input(self):
        # pywebview.run_js waits on Cocoa, so use the native async API on its thread.
        self.controller.window.native.contentView().evaluateJavaScript_completionHandler_(FOCUS_INPUT, None)

    def focused(self):
        native = self.controller.window.native
        return bool(native.isVisible() and native.isKeyWindow() and self.app.isActive())

    def status(self, text):
        LOG.info("Desktop service status: %s", text)

    def remove(self):
        self.hotkey.stop()
        if self.app is not None and self.delegate is not None:
            if self.app.delegate() is self.delegate:
                self.app.setDelegate_(self.original_delegate)
            self.delegate = None
            self.original_delegate = None
