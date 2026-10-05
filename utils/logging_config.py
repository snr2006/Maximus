"""Bounded, single-writer service logs; no chat transcripts are logged here."""

import io
import logging
import os
import sys
import threading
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
    """Keep every newly opened file user-only, including files created on rollover."""

    def _open(self):
        stream = super()._open()
        os.fchmod(stream.fileno(), 0o600)
        return stream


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
    path.parent.mkdir(parents=True, exist_ok=True)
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
