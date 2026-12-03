"""Signal and Cocoa termination with one sub-second cleanup budget."""

import os
import signal
import sys
import threading

from utils.processes import terminate_children


class ShutdownManager:
    def __init__(self, cleanup, *, exit_on_signal=True):
        self.cleanup = cleanup
        self.stopping = False
        self.finished = threading.Event()
        self.previous = {}
        self.exit_on_signal = exit_on_signal

    def install(self):
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            previous = signal.signal(sig, self.graceful_shutdown)
            self.previous.setdefault(sig, previous)

    def restore(self):
        for sig, handler in self.previous.items():
            signal.signal(sig, handler)
        self.previous.clear()

    def shutdown(self):
        if self.stopping:
            return
        self.stopping = True

        def deadline():
            # Last resort for Cocoa, extension code, or third-party non-daemon
            # threads stuck during interpreter shutdown. Normal exit uses sys.exit.
            threading.Event().wait(0.8)
            os._exit(0)

        def clean():
            try:
                terminate_children()
            finally:
                try:
                    self.cleanup()
                finally:
                    self.finished.set()

        threading.Thread(target=deadline, name="maximus-exit-deadline", daemon=True).start()
        threading.Thread(target=clean, name="maximus-shutdown", daemon=True).start()
        # Cleanup has a shared budget, including locks and child termination.
        self.finished.wait(0.5)

    def graceful_shutdown(self, signum, frame):
        self.shutdown()
        print(f"Received termination signal ({signum}). Cleaning up Maximus...")
        # Raising SystemExit through a PyObjC callback becomes an uncaught native
        # exception. Cocoa exits by closing its window; daemon loops use sys.exit.
        if self.exit_on_signal:
            sys.exit(0)
