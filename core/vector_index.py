"""Local normalized feature vectors with versioned SQLite cosine search."""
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
            for identity, instant, observed, version, active, raw in self.conn.execute("""SELECT node_id,
                    updated_at,coalesce(observed_us,updated_at),version,is_active,vector FROM graph_vectors
                    ORDER BY updated_at,coalesce(observed_us,updated_at),version"""):
                self.high_water = max(self.high_water, instant)
                self._latest[identity] = (instant, observed, version)
                if active:
                    self._vectors[identity] = (instant, array('f', raw))
                else:
                    self._vectors.pop(identity, None)
            self._stamp = self._revision()

    def _revision(self):
        return self.conn.execute('PRAGMA data_version').fetchone()[0]

    def upsert(self, node_id, vector, timestamp_value, *, version=None, active=True, observed_us=None):
        _, instant = timestamp(timestamp_value)
        observed = instant if observed_us is None else observed_us
        raw = normalize(vector)
        if not isinstance(node_id, str) or not 1 <= len(node_id) <= 256:
            raise ValueError('Invalid vector identity')
        version = instant if version is None else version
        with self.lock:
            if self._stamp != self._revision():
                self.refresh()
            self.conn.execute('INSERT OR REPLACE INTO graph_vectors VALUES(?,?,?,?,?,?)',
                              (node_id, version, instant, int(active), raw.tobytes(), observed))
            order = (instant, observed, version)
            self.high_water = max(self.high_water, instant)
            if order >= self._latest.get(node_id, ()):
                self._latest[node_id] = order
                if active:
                    self._vectors[node_id] = (instant, raw)
                else:
                    self._vectors.pop(node_id, None)

    def remove(self, node_id, timestamp_value='9999-01-01T00:00:00Z', *, version=None):
        self.upsert(node_id, [0.] * DIMENSIONS, timestamp_value, version=version, active=False)

    def search(self, query_vector, top_k=10, min_score=0., as_of_timestamp=None, *, exclude=()):
        if type(top_k) is not int or not 1 <= top_k <= 256 or not -1 <= min_score <= 1:
            raise ValueError('Invalid vector search bounds')
        query = normalize(query_vector)
        with self.lock:
            if self._stamp != self._revision():
                self.refresh()
            instant = timestamp(as_of_timestamp)[1] if as_of_timestamp is not None else None
            if instant is None or instant >= self.high_water:
                vectors = self._vectors.items()
            else:
                rows = self.conn.execute('''WITH ranked AS (
                    SELECT *,row_number() OVER (PARTITION BY node_id ORDER BY updated_at DESC,coalesce(observed_us,updated_at) DESC,version DESC) n
                    FROM graph_vectors WHERE updated_at<=?) SELECT node_id,updated_at,vector FROM ranked
                    WHERE n=1 AND is_active=1''', (instant,)).fetchall()
                vectors = [(key, (stamp, array('f', raw))) for key, stamp, raw in rows]
            candidates = ((key, item) for key, item in vectors if key not in exclude)
            np = _numpy()
            def ranked():
                if np is None:
                    for key, (stamp, vec) in candidates:
                        yield math.fsum(a*b for a,b in zip(query,vec)), key, stamp
                    return
                q = np.asarray(query, dtype=np.float64)
                while batch := list(islice(candidates, 512)):
                    matrix = np.frombuffer(b''.join(v for _, (_,v) in batch), dtype=np.float32)
                    scores = matrix.reshape(-1, DIMENSIONS) @ q
                    for (key, (stamp, _)), score in zip(batch, scores):
                        yield float(score), key, stamp
            best = heapq.nsmallest(top_k, ((-score,key,stamp) for score,key,stamp in ranked() if score >= min_score))
            return [{'node_id': key, 'score': -score, 'updated_at': stamp} for score,key,stamp in best]

    def close(self):
        if self.owns_connection:
            self.conn.close()
