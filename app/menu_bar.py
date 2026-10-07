"""Menu-bar lifecycle and a listen-only macOS summon chord; no assistant imports."""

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


class OverlayController:
    """Hide retains WKWebView/RAM; only explicit complete quit releases the window."""

    def __init__(self, window, services, platform=None):
        self.window = window
        self.services = services
        self.platform = platform or CocoaMenuBar(self)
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
                LOG.warning("Menu service action failed (%s)", type(failure).__name__)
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


class CocoaMenuBar:
    """Attach rumps menu items to pywebview's existing main-thread Cocoa loop."""

    def __init__(self, controller):
        self.controller = controller
        self.item = None
        self.menu = None
        self.listener = None
        self.timer = None
        self.stopped = False
        self.hotkey_state = "not_started"
        self.hotkey_message = "Shortcut: " + HOTKEY_LABEL
        self.retry_after = 0

    def dispatch(self, callback):
        from PyObjCTools import AppHelper
        if threading.current_thread() is threading.main_thread():
            callback()
        else:
            AppHelper.callAfter(callback)

    def install(self):
        import AppKit
        import rumps
        from rumps.rumps import Menu
        self.app = AppKit.NSApplication.sharedApplication()
        # Cocoa's renderer sets Regular on import. Restore agent-app behavior
        # after window creation rather than replacing its application delegate.
        self.app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
        native = self.controller.window.native
        close_button = native.standardWindowButton_(AppKit.NSWindowCloseButton)
        if close_button is not None:
            close_button.setHidden_(False)
        native.setCollectionBehavior_(native.collectionBehavior() |
            AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces |
            AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary)
        self.menu = Menu()
        for title, callback in (("Show Maximus", self.controller.show),
                                ("Restart Daemon", self.controller.restart_daemon),
                                ("Quit Completely", self.controller.quit_completely)):
            self.menu.add(rumps.MenuItem(title, callback=callback))
        self.hint = rumps.MenuItem(self.hotkey_message)
        self.menu.insert_before("Quit Completely", self.hint)
        self.item = AppKit.NSStatusBar.systemStatusBar().statusItemWithLength_(AppKit.NSVariableStatusItemLength)
        self.item.button().setTitle_("M")
        self.item.button().setToolTip_("Maximus · " + HOTKEY_LABEL)
        self.item.setMenu_(self.menu._menu)
        LOG.info("Maximus menu bar installed; close hides the retained chat window")
        # No rumps.App.run(): pywebview owns NSApplication.run on the main thread.
        self._check_hotkey()
        self.timer = rumps.Timer(lambda _: self._check_hotkey(), 2)
        self.timer.start()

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
        # pywebview.run_js waits on Cocoa's main loop, so never call it from
        # that loop. Its loaded Cocoa contentView is the WKWebView; this native
        # asynchronous API runs the fixed script directly without eval/CSP changes.
        self.controller.window.native.contentView().evaluateJavaScript_completionHandler_(FOCUS_INPUT, None)

    def focused(self):
        native = self.controller.window.native
        return bool(native.isVisible() and native.isKeyWindow() and self.app.isActive())

    def status(self, text):
        if self.item is not None:
            self.item.button().setToolTip_("Maximus · " + text)

    def _check_hotkey(self):
        if self.stopped:
            return
        import HIServices
        import Quartz
        trusted = bool(HIServices.AXIsProcessTrusted())
        permitted = bool(Quartz.CGPreflightListenEventAccess())
        if not trusted or not permitted:
            self._stop_listener()
            self._hotkey_status("permission_required", "Enable Accessibility / Input Monitoring for Maximus")
            return  # Do not trigger permission dialogs or capture keys without permission.
        if self.listener is not None and self.listener.is_alive():
            self._hotkey_status("active", "Shortcut: " + HOTKEY_LABEL)
            return
        if self.listener is not None:
            self._hotkey_status("unavailable", "Shortcut unavailable · use Show Maximus")
        if time.monotonic() < self.retry_after:
            return
        self._stop_listener()
        try:
            from pynput import keyboard
            chord = SummonChord(keyboard.Key, self.controller.toggle)
            self.listener = keyboard.Listener(
                on_press=lambda key, injected=False: None if injected else chord.update(key, True),
                on_release=lambda key, injected=False: None if injected else chord.update(key, False),
                suppress=False)
            self.listener.start()
            self.retry_after = time.monotonic() + 10
            self._hotkey_status("starting", "Starting shortcut: " + HOTKEY_LABEL)
        except Exception as error:
            LOG.warning("Global shortcut unavailable (%s)", type(error).__name__)
            self.retry_after = time.monotonic() + 10
            self._hotkey_status("unavailable", "Shortcut unavailable · use Show Maximus")

    def _hotkey_status(self, state, message):
        if state != self.hotkey_state:
            LOG.info("Global summon shortcut: %s", state)
        self.hotkey_state = state
        if message != self.hotkey_message:
            self.hotkey_message = message
            self.hint.title = message

    def _stop_listener(self):
        if self.listener is not None:
            self.listener.stop()
            self.listener = None

    def remove(self):
        self.stopped = True
        self._stop_listener()
        if self.timer is not None:
            self.timer.stop()
            self.timer = None
        if self.item is not None:
            import AppKit
            AppKit.NSStatusBar.systemStatusBar().removeStatusItem_(self.item)
            self.item = None
        if self.menu is not None:
            # rumps keeps a callback map; release references to this window.
            from rumps.rumps import NSApp
            for menu_item in self.menu.values():
                NSApp._ns_to_py_and_callback.pop(menu_item._menuitem, None)
            self.menu = None
