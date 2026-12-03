"""Long-lived, user-approved facts for Maximus.

This is deliberately separate from ``memory/db.py``.  That database is a rolling
conversation transcript; this one is a small, editable bank of stable facts such as
preferences and project details.
"""

import re
import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from memory.db import WRITE_TIMEOUT, write_guard


PROJECT_ROOT = Path(__file__).resolve().parent.parent
MEMORY_BANK_PATH = PROJECT_ROOT / "data" / "memory_bank.db"
MAX_FACT_LENGTH = 2_000
MAX_RESULTS = 5
_WRITE_LOCK = threading.Lock()  # Shared even by different MemoryBank instances.
_SEARCH_WORD = re.compile(r"[a-z0-9_]{2,}")
_BROAD_RECALL_WORDS = {"remember", "memory", "memories", "know", "preferences"}


class MemoryBank:
    """SQLite-backed fact store with deterministic category/key upserts."""

    def __init__(self, path: Path = MEMORY_BANK_PATH) -> None:
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Operation-local connections are never handed to another thread.
        connection = sqlite3.connect(self.path, timeout=WRITE_TIMEOUT, check_same_thread=True)
        connection.row_factory = sqlite3.Row
        return connection

    def initialize(self) -> None:
        with write_guard(_WRITE_LOCK), closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS facts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL COLLATE NOCASE,
                    key TEXT NOT NULL COLLATE NOCASE,
                    value TEXT NOT NULL,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(category, key)
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_facts_updated_at ON facts(updated_at DESC)"
            )

    @staticmethod
    def _clean(field: str, value: str) -> str:
        if not isinstance(value, str):
            raise ValueError(f"{field} must be text.")
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError(f"{field} cannot be empty.")
        if len(cleaned) > MAX_FACT_LENGTH:
            raise ValueError(f"{field} is too long (maximum {MAX_FACT_LENGTH} characters).")
        return cleaned

    def remember_fact(self, category: str, key: str, value: str) -> str:
        """Store a fact, replacing the prior value for the same category and key."""
        category = self._clean("category", category)
        key = self._clean("key", key)
        value = self._clean("value", value)
        self.initialize()

        with write_guard(_WRITE_LOCK), closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT 1 FROM facts WHERE category = ? AND key = ?", (category, key)
            ).fetchone()
            connection.execute(
                """
                INSERT INTO facts (category, key, value)
                VALUES (?, ?, ?)
                ON CONFLICT(category, key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (category, key, value),
            )

        verb = "Updated" if existing else "Saved"
        return f"{verb} memory: {category} / {key}."

    def list_all_facts(self) -> str:
        """List every durable fact with its stable ID, without the recall limit."""
        self.initialize()
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT id, category, key, value FROM facts ORDER BY id"
            ).fetchall()
        return "\n".join(
            f"- [id={row['id']}] [{row['category']}] {row['key']}: {row['value']}"
            for row in rows
        ) or "No saved facts found."

    def forget_fact(self, fact_id_or_keyword: str | int) -> str:
        """Delete an exact numeric ID or all case-insensitive literal matches."""
        if type(fact_id_or_keyword) is int:
            selector = str(fact_id_or_keyword)
        else:
            selector = self._clean("fact_id_or_keyword", fact_id_or_keyword)
        numeric = bool(re.fullmatch(r"[+-]?[0-9]+", selector))
        if numeric:
            fact_id = int(selector)
            if not 0 < fact_id <= 2**63 - 1:
                raise ValueError("Fact ID must be a positive SQLite integer.")
        self.initialize()
        with write_guard(_WRITE_LOCK), closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if numeric:
                count = connection.execute("DELETE FROM facts WHERE id = ?", (fact_id,)).rowcount
            else:
                # instr treats %, _ and quotes literally; no wildcard or SQL expansion.
                count = connection.execute(
                    """DELETE FROM facts WHERE instr(lower(category), lower(?)) > 0
                       OR instr(lower(key), lower(?)) > 0 OR instr(lower(value), lower(?)) > 0""",
                    (selector, selector, selector),
                ).rowcount
        if not count:
            return "No matching saved facts found."
        return f"Deleted {count} saved fact{'s' if count != 1 else ''}."

    def recall_facts(self, query: str) -> str:
        """Return compact, relevant facts for an LLM tool result or prompt context."""
        query = self._clean("query", query)
        self.initialize()
        words = list(dict.fromkeys(_SEARCH_WORD.findall(query.lower())))

        # Rank direct lexical matches. A broad "what do you remember?" request may
        # receive a small recent set; unrelated requests must not receive every fact.
        conditions: list[str] = []
        where_parameters: list[str] = []
        score_parameters: list[str] = []
        score_parts: list[str] = []
        for word in words:
            pattern = f"%{word}%"
            conditions.append("(lower(category) LIKE ? OR lower(key) LIKE ? OR lower(value) LIKE ?)")
            where_parameters.extend([pattern, pattern, pattern])
            score_parts.append(
                "(lower(category) LIKE ? OR lower(key) LIKE ? OR lower(value) LIKE ?)"
            )
            score_parameters.extend([pattern, pattern, pattern])

        with closing(self._connect()) as connection:
            if conditions:
                score = " + ".join(f"CASE WHEN {part} THEN 1 ELSE 0 END" for part in score_parts)
                rows = connection.execute(
                    f"""
                    SELECT category, key, value, {score} AS relevance
                    FROM facts
                    WHERE {' OR '.join(conditions)}
                    ORDER BY relevance DESC, updated_at DESC
                    LIMIT ?
                    """,
                    [*score_parameters, *where_parameters, MAX_RESULTS],
                ).fetchall()
            else:
                rows = []

            broad_recall = bool(_BROAD_RECALL_WORDS.intersection(words)) or "about me" in query.lower()
            if not rows and broad_recall:
                rows = connection.execute(
                    """
                    SELECT category, key, value, 0 AS relevance
                    FROM facts
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """,
                    (MAX_RESULTS,),
                ).fetchall()

        if not rows:
            return "No saved facts found."
        return "\n".join(
            f"- [{row['category']}] {row['key']}: {row['value']}" for row in rows
        )


_default_bank = MemoryBank()


def init_memory_bank() -> None:
    _default_bank.initialize()


def remember_fact(category: str, key: str, value: str) -> str:
    """LLM-facing helper for explicitly persisting an important fact."""
    return _default_bank.remember_fact(category, key, value)


def recall_facts(query: str) -> str:
    """LLM-facing helper for finding relevant persistent facts."""
    return _default_bank.recall_facts(query)


def list_all_facts() -> str:
    return _default_bank.list_all_facts()


def forget_fact(fact_id_or_keyword: str | int) -> str:
    return _default_bank.forget_fact(fact_id_or_keyword)


from memory.graph_context import MemoryManager
