import sqlite3
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "data" / "maximus_memory.db"


def _connect():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    from utils.memory import init_db as initialize
    initialize()


def save_message(role: str, content: str):
    from utils.memory import save_message as save
    save(role, content)


def get_recent_history(limit: int = 5, session_id: str | None = None):
    from utils.memory import get_recent_history as history
    return history(limit, session_id)
