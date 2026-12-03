#!/usr/bin/env python3
"""Watch feature scripts inside the assistant process; never restart a service."""

import logging
import threading
import time
from pathlib import Path


LOG = logging.getLogger('maximus.watch')


class FeatureWatcher:
    def __init__(self, manager, *, delay=0.3, interval=1.0, use_watchdog=True):
        self.manager = manager
        self.delay = delay
        self.interval = interval
        self.use_watchdog = use_watchdog
        self._changed = threading.Event()
        self._stop = threading.Event()
        self._last_change = 0.0
        self._event_lock = threading.Lock()
        self._observer = None
        self._thread = None

    def notify(self, path):
        path = Path(path)
        if path.parent.resolve() != self.manager.directory.resolve() or path.suffix != '.py' or path.name.startswith('_'):
            return
        with self._event_lock:
            self._last_change = time.monotonic()
            self._changed.set()

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self.manager.reload_changed()
        if self.use_watchdog:
            try:
                from watchdog.events import FileSystemEventHandler
                # Avoid native FSEvents streams, which can fail asynchronously
                # after sleep or in restricted GUI sessions. This tiny directory
                # needs only watchdog's portable, bounded polling observer.
                from watchdog.observers.polling import PollingObserver
                watcher = self

                class Events(FileSystemEventHandler):
                    def on_any_event(self, event):
                        if event.is_directory or event.event_type not in {'created', 'modified', 'moved', 'deleted'}:
                            return
                        watcher.notify(event.src_path)
                        if event.event_type == 'moved':
                            watcher.notify(event.dest_path)

                self._observer = PollingObserver(timeout=min(self.interval, 0.5))
                self._observer.daemon = True
                self._observer.schedule(Events(), str(self.manager.directory), recursive=False)
                self._observer.start()
            except Exception:
                if self._observer is not None:
                    self._observer.stop()
                self._observer = None
                LOG.info('Using lightweight feature polling fallback')
        self._thread = threading.Thread(target=self._run, name='maximus-feature-reload', daemon=True)
        self._thread.start()

    def _run(self):
        # Periodic digest scans recover missed events after sleep/wake, and retry
        # incomplete saves or documentation I/O failures. No LLM state is touched.
        while not self._stop.is_set():
            self._changed.wait(self.interval)
            while not self._stop.is_set():
                with self._event_lock:
                    remaining = self.delay - (time.monotonic() - self._last_change)
                    if remaining <= 0:
                        self._changed.clear()
                        break
                self._stop.wait(remaining)
            if self._stop.is_set():
                break
            try:
                self.manager.reload_changed()
            except Exception as error:
                LOG.warning('Feature scan will retry (%s)', type(error).__name__)

    def stop(self, timeout=2):
        self._stop.set()
        self._changed.set()
        if self._observer is not None:
            self._observer.stop()
            self._observer.join(timeout=timeout)
            self._observer = None
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None


if __name__ == '__main__':
    raise SystemExit('Feature watching now runs inside Maximus. Launch python -m app.main --silent; no separate watcher is needed.')
