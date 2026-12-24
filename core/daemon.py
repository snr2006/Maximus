"""Daemon lifecycle shared by silent, voice and interactive entry points."""

import os
import signal
import sys
import logging
import sqlite3
import threading
from pathlib import Path

from utils.lifecycle import ShutdownManager
from utils.instance_lock import InstanceLock
from utils.memory import prune_old_sessions, remove_orphaned_results


DAEMON_LOCK_PATH = Path(f"/tmp/maximus_daemon_{os.getuid()}.lock")


def start_session_retention(response_lock) -> threading.Thread:
    """Run once after DB initialization, without racing an active saved-chat turn."""
    def prune():
        try:
            with response_lock:
                prune_old_sessions()
                remove_orphaned_results()
        except (sqlite3.Error, OSError, ValueError, OverflowError):
            from utils import pack_ledger
            if pack_ledger.damaged():
                logging.getLogger(__name__).warning(
                    "Session retention skipped: the file of saved pack results is damaged. Delete any chat to be offered a reset.")
                return
            # No chat contents, titles, facts or raw database errors in daemon logs.
            logging.getLogger(__name__).warning(
                "Session retention skipped; check database access and SESSION_RETENTION_DAYS."
            )

    worker = threading.Thread(target=prune, name="session-retention", daemon=True)
    try:
        worker.start()
    except RuntimeError:
        logging.getLogger(__name__).warning("Session retention worker unavailable; startup will continue.")
    return worker


def claim_instance():
    """Claim ownership before feature, assistant or voice initialization."""
    lock = InstanceLock(DAEMON_LOCK_PATH)
    if lock.acquire():
        return lock
    from app.desktop_instance import request_desktop_show
    request_desktop_show()
    return None


def install_shutdown(cleanup):
    manager = ShutdownManager(cleanup)
    manager.install()
    return manager
