"""Bounded service logs with nonblocking restart locks; no chat transcripts."""

import fcntl
import io
import logging
import os
import sys
import threading
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path


MAX_LOG_BYTES = 10_485_760
LOG_BACKUP_COUNT = 3
LOG_FILES = {
    "assistant": "maximus_daemon.log",
    "web": "com.maximus.web.err.log",
    "watch": "com.maximus.dev-watch.err.log",
}
ROOT = Path(__file__).resolve().parent.parent


class PrivateRotatingFileHandler(RotatingFileHandler):
    """Private rotation that tolerates overlapping restarts and temporary I/O locks.

    All writers cooperate through a stable sidecar lock. Busy/unavailable files queue
    at most 64 records in RAM and retry on the next emit, without blocking chat or
    recursively reporting an I/O error to the same log.
    """

    def __init__(self, *args, **kwargs):
        kwargs["delay"] = True  # A locked log must not prevent a service starting.
        super().__init__(*args, **kwargs)
        self._lock_fd = None
        self._pending = deque(maxlen=64)
        self._io_failed = False

    def _open(self):
        stream = super()._open()
        try:
            os.fchmod(stream.fileno(), 0o600)
        except OSError:
            stream.close()
            raise
        return stream

    def _discard_stream(self):
        if self.stream is not None:
            try:
                self.stream.close()
            except OSError:
                pass
            self.stream = None

    def emit(self, record):
        self._pending.append(record)
        locked = False
        try:
            if self._lock_fd is None:
                Path(self.baseFilename).parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(self.baseFilename + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
                try:
                    os.fchmod(fd, 0o600)
                except OSError:
                    os.close(fd)
                    raise
                self._lock_fd = fd
            fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
            if self.stream is not None:
                # Another process may have rotated while this writer was stopping.
                try:
                    current = os.stat(self.baseFilename)
                    opened = os.fstat(self.stream.fileno())
                    changed = (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino)
                except FileNotFoundError:
                    changed = True
                if changed:
                    self._discard_stream()
            while self._pending:
                self._io_failed = False
                super().emit(self._pending[0])
                if self._io_failed:
                    self._discard_stream()
                    break
                self._pending.popleft()
        except OSError:
            self._discard_stream()
        finally:
            if locked:
                try:
                    fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
                except OSError:
                    pass

    def handleError(self, record):
        # RotatingFileHandler catches rollover/write errors here. Retain I/O-failed
        # records for retry; malformed logging records must not poison the queue.
        self._io_failed = isinstance(sys.exc_info()[1], OSError)

    def flush(self):
        try:
            super().flush()
        except OSError:
            self._io_failed = True
            self._discard_stream()

    def close(self):
        self.acquire()
        try:
            self._discard_stream()
            if self._lock_fd is not None:
                os.close(self._lock_fd)
                self._lock_fd = None
            self._pending.clear()
            super().close()
        finally:
            self.release()


class LogStream(io.TextIOBase):
    """Route Python prints/tracebacks through rotation rather than a stale file FD."""

    def __init__(self, logger: logging.Logger, level: int):
        self.logger, self.level = logger, level
        self._buffers: dict[int, str] = {}
        self._lock = threading.RLock()
        self._emitting = threading.local()

    @property
    def encoding(self):
        return "utf-8"

    def write(self, text):
        if getattr(self._emitting, "active", False):
            return len(text)  # A logging I/O error must not recurse through stderr.
        if not text:
            return 0
        with self._lock:
            ident = threading.get_ident()
            lines = (self._buffers.get(ident, "") + text).split("\n")
            self._buffers[ident] = lines.pop()
            for line in lines:
                if line.strip():
                    self._emitting.active = True
                    try:
                        self.logger.log(self.level, line)
                    finally:
                        self._emitting.active = False
        return len(text)

    def flush(self):
        if getattr(self._emitting, "active", False):
            return
        with self._lock:
            lines = list(self._buffers.values())
            self._buffers.clear()
            self._emitting.active = True
            try:
                for line in lines:
                    if line.strip():
                        self.logger.log(self.level, line)
            finally:
                self._emitting.active = False


def setup_service_logging(service: str, *, root: Path = ROOT, capture_output: bool = True):
    path = root / "logs" / LOG_FILES[service]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass  # The delayed handler retries when the filesystem becomes available.
    logger = logging.getLogger()
    # One writer per service. Do not leave Uvicorn's stderr handlers competing with it.
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        handler.close()
    handler = PrivateRotatingFileHandler(
        path, maxBytes=MAX_LOG_BYTES, backupCount=LOG_BACKUP_COUNT, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        child = logging.getLogger(name)
        for old in child.handlers[:]:
            child.removeHandler(old)
            old.close()
        child.propagate = True
    if capture_output:
        sys.stdout = LogStream(logging.getLogger(f"maximus.{service}"), logging.INFO)
        sys.stderr = LogStream(logging.getLogger(f"maximus.{service}"), logging.ERROR)
    return handler
