"""Point-in-time, idempotent evidence for deterministic replay personas."""

from contextlib import contextmanager
import math
import sqlite3

from core.ingestion import PROJECT_ROOT, project_path

CREDIBILITY_PATH = PROJECT_ROOT / 'data' / 'agent_credibility.db'


def credibility(quality_sum=0, samples=0):
    # Two neutral pseudo-observations keep sparse evidence from dominating a vote.
    return (1 + quality_sum) / (2 + samples)


class CredibilityStore:
    def __init__(self, path=CREDIBILITY_PATH):
        path = project_path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path, timeout=2, isolation_level=None)
        try:
            tables = {row[0] for row in self.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            if tables - {'agent_evidence', 'agent_credibility','pack_personas'}:
                raise ValueError('Refusing to alter a non-credibility database')
            self.connection.executescript('''
                PRAGMA temp_store=MEMORY;
                CREATE TABLE IF NOT EXISTS agent_evidence (
                    sample_id TEXT PRIMARY KEY,
                    persona_id TEXT NOT NULL,
                    available_us INTEGER NOT NULL,
                    quality REAL NOT NULL CHECK(quality >= 0 AND quality <= 1)
                );
                CREATE TABLE IF NOT EXISTS pack_personas (
                    persona_id TEXT NOT NULL, pack_digest TEXT NOT NULL, name TEXT NOT NULL,
                    PRIMARY KEY(persona_id,pack_digest,name));
                CREATE INDEX IF NOT EXISTS evidence_cutoff
                    ON agent_evidence(persona_id, available_us);
                CREATE TABLE IF NOT EXISTS agent_credibility (
                    persona_id TEXT PRIMARY KEY,
                    samples INTEGER NOT NULL,
                    quality_sum REAL NOT NULL,
                    agent_credibility_score REAL NOT NULL
                );
            ''')
        except BaseException:
            self.close()
            raise

    def close(self):
        self.connection.close()

    def snapshot(self, personas, cutoff):
        """Never use a global aggregate to weight an earlier historical decision."""
        result = {}
        for persona in sorted(set(personas)):
            values = [row[0] for row in self.connection.execute('''
                SELECT quality FROM agent_evidence WHERE persona_id=? AND available_us<=?
                ORDER BY sample_id''', (persona, cutoff))]
            total = math.fsum(values)
            result[persona] = {'samples': len(values), 'quality_sum': total,
                              'agent_credibility_score': credibility(total, len(values))}
        return result

    def pack_weights(self, pack_digest, cutoff):
        rows = self.connection.execute("""SELECT p.name,e.quality FROM pack_personas p JOIN agent_evidence e
            ON e.persona_id=p.persona_id WHERE p.pack_digest=? AND e.available_us<=? ORDER BY p.name,e.sample_id""",
            (pack_digest, cutoff))
        scores = {}
        for name, quality in rows:
            total, count = scores.get(name, (0., 0))
            scores[name] = (total + quality, count + 1)
        return {name: credibility(total,count) for name,(total,count) in scores.items()}

    @contextmanager
    def record(self, evidence, *, pack_members=()):
        """Commit successful baseline evidence once, together with report publication.

        Call only after inference; no SQLite write lock spans an awaited operation.
        Hypothetical branches must never be passed to this method.
        """
        self.connection.execute('BEGIN IMMEDIATE')
        try:
            self.connection.executemany('INSERT OR IGNORE INTO pack_personas VALUES(?,?,?)', pack_members)
            self.connection.executemany('INSERT OR IGNORE INTO agent_evidence VALUES(?,?,?,?)', evidence)
            for persona in sorted({row[1] for row in evidence}):
                values = [row[0] for row in self.connection.execute(
                    'SELECT quality FROM agent_evidence WHERE persona_id=? ORDER BY sample_id', (persona,))]
                total = math.fsum(values)
                self.connection.execute('INSERT OR REPLACE INTO agent_credibility VALUES(?,?,?,?)',
                    (persona, len(values), total, credibility(total, len(values))))
            yield
            self.connection.execute('COMMIT')
        except BaseException:
            self.connection.execute('ROLLBACK')
            raise
