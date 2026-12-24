"""Session-scoped SQLite chat history, including an idempotent legacy migration."""

import logging
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone

from memory import db
from utils import pack_ledger


SESSION_RETENTION_DAYS = 30  # Whole days since last activity; 0 disables pruning.
DEFAULT_SESSION_ID = "default"
LEGACY_SESSION_ID = "legacy-conversations"
INCOGNITO_PREFIX = "incognito-"
MAX_PRIVATE_CONTEXT_CHARS = 12000
# Deletions are logged as counts only (no IDs, titles or contents) so a drop in saved chats can be explained later.
LOG = logging.getLogger("maximus.memory")


def is_incognito_session(session_id: str) -> bool:
    if not isinstance(session_id, str) or not session_id.startswith(INCOGNITO_PREFIX):
        return False
    try:
        return str(uuid.UUID(session_id[len(INCOGNITO_PREFIX):])) == session_id[len(INCOGNITO_PREFIX):]
    except ValueError:
        return False


def private_context(history: list[dict] | None, command: str, limit: int = 6) -> list[dict]:
    """Validate/copy browser RAM history. This function never opens a database."""
    history = [] if history is None else history
    if not isinstance(history, list) or len(history) > limit:
        raise ValueError("Incognito history must contain at most six messages.")
    result, size = [], 0
    for message in history:
        if (not isinstance(message, dict) or message.get("role") not in {"user", "assistant"}
                or not isinstance(message.get("content"), str)):
            raise ValueError("Incognito history must contain user/assistant text only.")
        size += len(message["content"])
        if size > MAX_PRIVATE_CONTEXT_CHARS:
            raise ValueError("Incognito context is too large.")
        result.append({"role": message["role"], "content": message["content"]})
    return (result + [{"role": "user", "content": command}])[-limit:]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def init_db() -> None:
    db.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with db.write_guard(), closing(db._connect()) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        # DDL and the import commit together, even if two services start at once.
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("""CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
                role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'system', 'tool')),
                content TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                modality TEXT NOT NULL CHECK(modality IN ('text', 'voice'))
            )""")
            conn.execute("CREATE INDEX IF NOT EXISTS messages_session_id ON messages(session_id, id)")
            conn.execute("CREATE INDEX IF NOT EXISTS sessions_updated_at ON sessions(updated_at DESC)")
            legacy = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='conversations'"
            ).fetchone()
            if legacy:
                dates = conn.execute(
                    "SELECT MIN(timestamp), MAX(timestamp), COUNT(*) FROM conversations"
                ).fetchone()
                if dates[2]:
                    # Old rows have no modality; label them text without inferring audio.
                    conn.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", (
                        LEGACY_SESSION_ID, "Previous conversations", dates[0], dates[1],
                    ))
                    conn.execute("""INSERT INTO messages (session_id, role, content, timestamp, modality)
                        SELECT ?, role, content, timestamp, 'text' FROM conversations ORDER BY id""",
                        (LEGACY_SESSION_ID,))
                conn.execute("DROP TABLE conversations")
            conn.commit()
        except BaseException:
            conn.rollback()
            raise


def prune_old_sessions() -> int:
    """Delete expired saved chats and their messages; durable facts are separate."""
    days = SESSION_RETENTION_DAYS
    if type(days) is not int or days < 0:
        raise ValueError("SESSION_RETENTION_DAYS must be a non-negative integer.")
    if days == 0:
        return 0
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    with db.write_connection(pack_ledger.attachable()) as conn:
        # Normalize both legacy SQLite timestamps and timezone-aware ISO timestamps.
        # Foreign keys are enabled by _connect(), so messages cascade atomically.
        messages = conn.execute(
            "SELECT COUNT(*) FROM messages WHERE session_id IN "
            "(SELECT session_id FROM sessions WHERE julianday(updated_at) < julianday(?))", (cutoff,)
        ).fetchone()[0]
        expired = [row[0] for row in conn.execute(
            "SELECT session_id FROM sessions WHERE julianday(updated_at) < julianday(?)", (cutoff,))]
        removed = conn.execute(
            "DELETE FROM sessions WHERE julianday(updated_at) < julianday(?)", (cutoff,)
        ).rowcount
        for session_id in expired:
            pack_ledger.forget(session_id, conn)    # same transaction: an error keeps every chat and every result
    if removed:
        LOG.info("Session retention removed %d saved chat(s) with %d message(s), idle for more than %d days.",
                 removed, messages, days)
    return removed


def remove_orphaned_results() -> int:
    """Finish a deletion that a crash cut short: saved pack results whose chat is already gone."""
    results = pack_ledger.attachable()
    if results is None:
        return 0
    with db.write_connection(results) as conn:
        removed = pack_ledger.forget_orphans(conn, [row[0] for row in conn.execute("SELECT session_id FROM sessions")])
    if removed:
        LOG.info("Removed %d saved pack result(s) whose chat was already deleted.", removed)
    return removed


def list_all_facts() -> str:
    """Return the entire durable bank, independently of session retention."""
    from memory.memory_manager import list_all_facts as list_facts
    return list_facts()


def forget_fact(fact_id_or_keyword: str | int) -> str:
    """Explicitly remove durable facts by ID or a literal keyword."""
    from memory.memory_manager import forget_fact as forget
    return forget(fact_id_or_keyword)


def create_session(title: str = "New chat") -> str:
    title = title.strip()[:120] or "New chat"
    session_id, now = str(uuid.uuid4()), _now()
    with db.write_connection() as conn:
        conn.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", (session_id, title, now, now))
    return session_id


def ensure_default_session() -> str:
    now = _now()
    with db.write_connection() as conn:
        conn.execute("INSERT OR IGNORE INTO sessions VALUES (?, ?, ?, ?)", (
            DEFAULT_SESSION_ID, "Terminal & voice", now, now,
        ))
    return DEFAULT_SESSION_ID


def get_all_sessions() -> list[dict]:
    with closing(db._connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM sessions ORDER BY updated_at DESC, session_id"
        ).fetchall()
    return [dict(row) for row in rows]


def get_session(session_id: str) -> dict | None:
    if is_incognito_session(session_id):
        return None
    with closing(db._connect()) as conn:
        row = conn.execute("SELECT * FROM sessions WHERE session_id=?", (session_id,)).fetchone()
    return dict(row) if row else None


def get_session_messages(session_id: str) -> list[dict]:
    if is_incognito_session(session_id):
        return []
    with closing(db._connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM messages WHERE session_id=? ORDER BY id", (session_id,)
        ).fetchall()
    return [dict(row) for row in rows]


def get_recent_history(limit: int = 5, session_id: str | None = None) -> list[dict[str, str]]:
    if is_incognito_session(session_id):
        return []
    session_id = session_id or ensure_default_session()
    with closing(db._connect()) as conn:
        rows = conn.execute(
            "SELECT role, content FROM messages WHERE session_id=? ORDER BY id DESC LIMIT ?",
            (session_id, max(0, limit)),
        ).fetchall()
    return [{"role": row["role"], "content": row["content"]} for row in reversed(rows)]


def holds_vote(session_id: str | None, history: list[dict]) -> bool:
    """Whether Chat can see a vote result here, or an earlier answer that may repeat its statement."""
    if session_id in pack_ledger.told or any(pack_ledger.STATEMENT in (item.get("content") or "") for item in history):
        return True
    if is_incognito_session(session_id):
        return False
    with closing(db._connect()) as conn:
        return conn.execute("SELECT 1 FROM messages WHERE session_id=? AND instr(content, ?) LIMIT 1",
                            (session_id, pack_ledger.STATEMENT)).fetchone() is not None


def add_message(session_id: str, role: str, content: str, modality: str = "text",
                *, incognito: bool = False) -> int | None:
    if not isinstance(incognito, bool):
        raise ValueError("incognito must be a boolean")
    if modality not in {"text", "voice"}:
        raise ValueError("modality must be text or voice")
    if role not in {"user", "assistant", "system", "tool"}:
        raise ValueError("invalid message role")
    if incognito:
        if not is_incognito_session(session_id):
            raise ValueError("Incognito requires a separate temporary session ID.")
        return None  # No session, title, timestamp, prompt, or reply is written to disk.
    if is_incognito_session(session_id):
        raise ValueError("Temporary chats cannot be saved as ordinary sessions.")
    now = _now()
    with db.write_connection() as conn:
        session = conn.execute("SELECT title FROM sessions WHERE session_id=?", (session_id,)).fetchone()
        if session is None:
            raise ValueError("Chat session does not exist.")
        cursor = conn.execute(
            "INSERT INTO messages (session_id, role, content, timestamp, modality) VALUES (?, ?, ?, ?, ?)",
            (session_id, role, content, now, modality),
        )
        title = session["title"]
        if role == "user" and title == "New chat":
            title = " ".join(content.split())[:70] or title
        conn.execute("UPDATE sessions SET title=?, updated_at=? WHERE session_id=?", (title, now, session_id))
        return cursor.lastrowid


def delete_session(session_id: str) -> bool:
    if is_incognito_session(session_id):
        return False
    with db.write_connection(pack_ledger.attachable()) as conn:
        messages = conn.execute("SELECT COUNT(*) FROM messages WHERE session_id=?", (session_id,)).fetchone()[0]
        removed = conn.execute("DELETE FROM sessions WHERE session_id=?", (session_id,)).rowcount > 0
        if removed:
            pack_ledger.forget(session_id, conn)    # same transaction: an error keeps both
    if removed:
        LOG.info("A saved chat with %d message(s) was deleted on request.", messages)
    return removed


def update_voice_reply(session_id: str, message_id: int, spoken: str, *, final: bool = False) -> bool:
    """Replace one voice reply with its observed spoken prefix, never another chat."""
    if is_incognito_session(session_id):
        return False
    with db.write_connection() as conn:
        if final and not spoken:
            cursor = conn.execute(
                "DELETE FROM messages WHERE id=? AND session_id=? AND role='assistant' AND modality='voice'",
                (message_id, session_id))
        else:
            cursor = conn.execute(
                "UPDATE messages SET content=? WHERE id=? AND session_id=? AND role='assistant' AND modality='voice'",
                (spoken, message_id, session_id))
        return cursor.rowcount > 0


def save_message(role: str, content: str) -> None:
    """Compatibility for callers of the pre-session memory API."""
    add_message(ensure_default_session(), role, content, "text")
