#!/usr/bin/env python3
"""Debounced Python-save reloads of the silent Maximus launchd daemon."""

import logging
import os
import signal
import subprocess
import threading
from pathlib import Path

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from utils.logging_config import setup_service_logging


PROJECT_ROOT = Path(__file__).resolve().parent.parent
IGNORED = {".venv", ".git", "__pycache__", ".pytest_cache", ".mypy_cache", "data", "logs", "node_modules", "build", "dist"}
LOG = logging.getLogger("maximus.watch")


class ReloadHandler(FileSystemEventHandler):
    def __init__(self, root: Path = PROJECT_ROOT, delay: float = 0.8, runner=None) -> None:
        self.root = root.resolve()
        self.delay = delay
        self.runner = runner or subprocess.run
        self._pending: set[Path] = set()
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None
        self._closed = False

    def on_any_event(self, event) -> None:
        if event.is_directory or event.event_type not in {"created", "modified", "moved", "deleted"}:
            return
        paths = [event.src_path]
        if event.event_type == "moved":
            paths.append(event.dest_path)
        for path in paths:
            self.notify(Path(path))

    def notify(self, path: Path) -> None:
        path = path.resolve()
        try:
            relative = path.relative_to(self.root)
        except ValueError:
            return
        if path.suffix != ".py" or any(part in IGNORED or part.startswith(".") or part.endswith(".app") for part in relative.parts):
            return
        with self._lock:
            if self._closed:
                return
            self._pending.add(path)
            if self._timer:
                self._timer.cancel()
            self._timer = threading.Timer(self.delay, self.flush)
            self._timer.daemon = True
            self._timer.start()

    def flush(self) -> None:
        # Keep reloads sequential, including saves that arrive during kickstart.
        with self._lock:
            if self._closed or not self._pending:
                return
            paths, self._pending = self._pending, set()
            for path in paths:
                if path.exists():
                    try:
                        compile(path.read_bytes(), str(path), "exec")
                    except (SyntaxError, OSError) as error:
                        LOG.error("Reload skipped until the next save: %s", error)
                        return
            # Reload the web process too when its Python renderer/API changes.
            labels = ["com.maximus.assistant"]
            if any(path.relative_to(self.root).parts[0] in {"app", "utils", "memory"} for path in paths):
                labels.append("com.maximus.web")
            for label in labels:
                try:
                    result = self.runner(["/bin/launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{label}"],
                                         capture_output=True, text=True, timeout=30, check=False)
                    if result.returncode:
                        LOG.error("Reload failed for %s: %s", label, result.stderr.strip())
                    else:
                        LOG.info("Reloaded %s after Python save", label)
                except (OSError, subprocess.TimeoutExpired) as error:
                    LOG.error("Reload failed for %s: %s", label, error)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._timer:
                self._timer.cancel()


def main() -> None:
    setup_service_logging("watch")
    stopped = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopped.set())
    handler = ReloadHandler()
    observer = Observer()
    observer.schedule(handler, str(PROJECT_ROOT), recursive=True)
    observer.start()
    LOG.info("Watching project Python files; virtualenv, data, logs, and caches ignored")
    try:
        stopped.wait()
    finally:
        observer.stop()
        handler.close()
        observer.join(timeout=5)


if __name__ == "__main__":
    main()
