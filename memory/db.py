import sqlite3
import threading
from contextlib import closing, contextmanager
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "data" / "maximus_memory.db"
WRITE_TIMEOUT = 5.0
WRITE_LOCK = threading.Lock()


@contextmanager
def write_guard(lock=WRITE_LOCK):
    """Bound in-process writer contention; SQLite still coordinates other processes."""
    if not lock.acquire(timeout=WRITE_TIMEOUT):
        raise sqlite3.OperationalError("Memory is busy; please try again shortly.")
    try:
        yield
    finally:
        lock.release()


@contextmanager
def write_connection(attach=None):
    with write_guard(), closing(_connect()) as conn, conn:
        if attach is not None:          # a second database in the same transaction: both change, or neither does
            conn.execute("ATTACH DATABASE ? AS attached", (str(attach),))
        # Reserve before read/modify/write, avoiding deferred transaction upgrades.
        conn.execute("BEGIN IMMEDIATE")
        yield conn


def _connect():
    # Each caller owns/closes its connection on the same thread. Never share it.
    conn = sqlite3.connect(DB_PATH, timeout=WRITE_TIMEOUT, check_same_thread=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    from utils.memory import init_db as initialize
    initialize()


def save_message(role: str, content: str):
    from utils.memory import save_message as save
    save(role, content)


def prune_old_sessions() -> int:
    from utils.memory import prune_old_sessions as prune
    return prune()


def get_recent_history(limit: int = 5, session_id: str | None = None):
    from utils.memory import get_recent_history as history
    return history(limit, session_id)
