"""Local normalized feature vectors with versioned SQLite cosine search.

A record may have a second vector, of its words without time stamps, for what the first one misses. It is kept as a row
of the same table with the negated version and ``is_active=2``: earlier versions of Maximus read past such a row.
"""
from array import array
import hashlib
import heapq
from functools import lru_cache
from itertools import islice
import math
import re
import sqlite3
import threading

from core.ingestion import timestamp

DIMENSIONS = 128
# Explicit operational vocabulary complements character features without remote models.
ALIASES = {'maritime': 'shipping', 'ocean': 'shipping', 'cargo': 'freight',
           'logistics': 'shipping', 'shipment': 'freight', 'disruption': 'delay',
           'precipitation': 'rain', 'rainfall': 'rain', 'equities': 'stocks'}


@lru_cache(maxsize=1)
def _numpy():
    try:
        import numpy
        return numpy
    except ImportError:
        return None


def embed(text):
    values = [0.] * DIMENSIONS
    for token in re.findall(r'\w+', str(text).casefold()):
        token = ALIASES.get(token, token)
        for feature, weight in [(token, 2.), *[(token[i:i+3], .25) for i in range(len(token)-2)]]:
            digest = hashlib.sha256(feature.encode()).digest()
            values[int.from_bytes(digest[:2], 'big') % DIMENSIONS] += weight if digest[2] & 1 else -weight
    return normalize(values)


def normalize(vector):
    if len(vector) != DIMENSIONS or any(type(v) not in (int, float) or not math.isfinite(v) for v in vector):
        raise ValueError('Invalid local vector')
    norm = math.sqrt(math.fsum(v*v for v in vector))
    return array('f', (v / norm if norm else 0. for v in vector))


class VectorIndex:
    def __init__(self, connection=None, *, lock=None):
        self.owns_connection = connection is None
        self.conn = connection or sqlite3.connect(':memory:', isolation_level=None, check_same_thread=False)
        self.lock = lock or threading.RLock()
        self.conn.execute('''CREATE TABLE IF NOT EXISTS graph_vectors (
            node_id TEXT NOT NULL, version INTEGER NOT NULL, updated_at INTEGER NOT NULL,
            is_active INTEGER NOT NULL, vector BLOB NOT NULL, PRIMARY KEY(node_id,version))''')
        fields = {row[1] for row in self.conn.execute('PRAGMA table_info(graph_vectors)')}
        if 'observed_us' not in fields:
            self.conn.execute('ALTER TABLE graph_vectors ADD COLUMN observed_us INTEGER')
            if self.conn.execute("SELECT 1 FROM sqlite_master WHERE name='graph_versions'").fetchone():
                self.conn.execute("""UPDATE graph_vectors SET observed_us=(SELECT observed_us FROM graph_versions
                    WHERE revision=graph_vectors.version AND kind='node' AND identity=graph_vectors.node_id)""")
        self.refresh()

    def refresh(self):
        with self.lock:
            self._vectors, self._latest = {}, {}
            self.high_water = -math.inf
            self._loaded = 0
            self._load()

    def _load(self):
        """Read the rows added since the last load; another connection only ever adds rows, always with a higher rowid.

        Reading everything again after each write took more than 150 ms near the version limit.
        """
        self._stamp, seen, words = self._revision(), self._loaded, {}
        for row, identity, instant, observed, version, active, raw in self.conn.execute("""SELECT rowid,node_id,
                updated_at,coalesce(observed_us,updated_at),version,is_active,vector FROM graph_vectors
                WHERE rowid>? ORDER BY rowid DESC""", (seen,)):
            self._loaded = max(self._loaded, row)
            if active == 2:                      # written right after the vector it belongs to
                words[identity, -version] = raw
            else:
                self._keep(identity, (instant, observed, version), active, raw, words.pop((identity, version), raw))

    def _keep(self, identity, order, active, raw, words):
        self.high_water = max(self.high_water, order[0])
        if order >= self._latest.get(identity, ()):
            self._latest[identity] = order
            if active:
                self._vectors[identity] = (order[0], raw, words)
            else:
                self._vectors.pop(identity, None)

    def _revision(self):
        return self.conn.execute('PRAGMA data_version').fetchone()[0]

    def upsert(self, node_id, vector, timestamp_value, *, version=None, active=True, observed_us=None, words=None):
        _, instant = timestamp(timestamp_value)
        observed = instant if observed_us is None else observed_us
        raw = normalize(vector)
        raw_words = raw if words is None else normalize(words)
        if not isinstance(node_id, str) or not 1 <= len(node_id) <= 256:
            raise ValueError('Invalid vector identity')
        version = instant if version is None else version
        with self.lock:
            if self._stamp is None:
                self.refresh()
            elif self._stamp != self._revision():
                self._load()
            rows = [(node_id, version, instant, int(active), raw.tobytes(), observed)]
            if words is not None:
                rows.append((node_id, -version, instant, 2, raw_words.tobytes(), observed))
            # One statement, so another connection never sees a vector without its second one.
            self.conn.execute('INSERT OR REPLACE INTO graph_vectors VALUES' + ','.join(['(?,?,?,?,?,?)'] * len(rows)),
                              [value for row in rows for value in row])
            self._keep(node_id, (instant, observed, version), active, raw, raw_words)

    def remove(self, node_id, timestamp_value='9999-01-01T00:00:00Z', *, version=None):
        self.upsert(node_id, [0.] * DIMENSIONS, timestamp_value, version=version, active=False)

    def search(self, query_vector, top_k=10, min_score=0., as_of_timestamp=None, *, exclude=(), words=None):
        """Best matches by score. ``words``, the question's vector without time stamps, scores what falls below min_score."""
        if type(top_k) is not int or not 1 <= top_k <= 256 or not -1 <= min_score <= 1:
            raise ValueError('Invalid vector search bounds')
        query = normalize(query_vector)
        query_words = None if words is None else normalize(words)
        with self.lock:
            if self._stamp is None:
                self.refresh()
            elif self._stamp != self._revision():
                self._load()
            instant = timestamp(as_of_timestamp)[1] if as_of_timestamp is not None else None
            if instant is None or instant >= self.high_water:
                vectors = self._vectors.items()
            else:
                # Only records with a version after the cutoff need the archive; the newest version of the others is in memory.
                rows = self.conn.execute('''WITH ranked AS (
                    SELECT node_id,version,updated_at,is_active,row_number() OVER (
                        PARTITION BY node_id ORDER BY updated_at DESC,coalesce(observed_us,updated_at) DESC,version DESC) n
                    FROM graph_vectors WHERE node_id IN (SELECT node_id FROM graph_vectors WHERE updated_at>?)
                    AND updated_at<=? AND is_active<2) SELECT r.node_id,r.updated_at,v.vector,coalesce(w.vector,v.vector) FROM ranked r
                    JOIN graph_vectors v ON v.node_id=r.node_id AND v.version=r.version
                    LEFT JOIN graph_vectors w ON w.node_id=r.node_id AND w.version=-r.version AND w.is_active=2
                    WHERE r.n=1 AND r.is_active=1''', (instant, instant)).fetchall()
                vectors = [(key, item) for key, item in self._vectors.items() if item[0] <= instant]
                vectors += [(key, item) for key, *item in rows]
            candidates = ((key, item) for key, item in vectors if key not in exclude)
            np = _numpy()
            def ranked():
                if np is None:
                    for key, (stamp, vec, plain) in candidates:
                        score = math.fsum(a*b for a,b in zip(query,array('f', vec)))
                        if score < min_score and query_words is not None:
                            score = math.fsum(a*b for a,b in zip(query_words,array('f', plain)))
                        yield score, key, stamp
                    return
                q = np.asarray(query, dtype=np.float64)
                while batch := list(islice(candidates, 512)):
                    matrix = np.frombuffer(b''.join(v for _, (_,v,_) in batch), dtype=np.float32)
                    scores = matrix.reshape(-1, DIMENSIONS) @ q
                    if query_words is not None:
                        matrix = np.frombuffer(b''.join(v for _, (_,_,v) in batch), dtype=np.float32)
                        scores = np.where(scores < min_score, matrix.reshape(-1, DIMENSIONS) @ np.asarray(query_words, dtype=np.float64), scores)
                    for (key, (stamp, _, _)), score in zip(batch, scores):
                        yield float(score), key, stamp
            best = heapq.nsmallest(top_k, ((-score,key,stamp) for score,key,stamp in ranked() if score >= min_score))
            return [{'node_id': key, 'score': -score, 'updated_at': stamp} for score,key,stamp in best]

    def close(self):
        if self.owns_connection:
            self.conn.close()
