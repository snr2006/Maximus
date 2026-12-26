"""Temporal SQLite graph foundation with isolated, rollbackable replay branches."""

from contextlib import contextmanager
import hashlib
import heapq
import json
import math
import re
import sqlite3
import time
import threading
from functools import wraps

from core.vector_index import VectorIndex, embed

from core.ingestion import PROJECT_ROOT, canonical, project_path, timestamp

GRAPH_PATH = PROJECT_ROOT / 'data' / 'graph_memory.db'
MAX_VERSIONS = 50000
CONTEXT_BYTES = 2048
VECTOR_DIMENSIONS = 32
MAX_CACHED_CONTEXTS = 32
CLOCK = re.compile(r'\d{4}-\d\d-\d\d[t ]\d\d:\d\d(?::\d\d(?:[.,]\d+)?)?(?:z|[+-]\d\d:?\d\d)?', re.I)


class GraphContextError(ValueError):
    pass


def vectors_of(text):
    """The search vectors of a record or question: the whole text, and its words without time stamps.

    A hashed stamp can cancel a word: "26T08" hid "inventory" in every note stored on the 26th of a month from 08:00 to
    09:00 UTC. The first vector still ranks, so evidence reaches a decision in the order it always did; the second finds
    what the first misses.
    """
    whole, words = embed(text), CLOCK.sub(' ', text)
    return whole, whole if words == text else embed(words)


def _locked(function):
    @wraps(function)
    def guarded(self, *args, **kwargs):
        with self._lock:
            return function(self, *args, **kwargs)
    return guarded


def _atomic(function):
    @wraps(function)
    def guarded(self, *args, **kwargs):
        with self._lock:
            self._conn.execute('SAVEPOINT graph_write')
            try:
                result = function(self, *args, **kwargs)
            except BaseException:
                self._conn.execute('ROLLBACK TO graph_write')
                self.vectors.refresh()
                raise
            finally:
                self._conn.execute('RELEASE graph_write')
            return result
    return guarded


def _temporal(value, cutoff):
    # Validate BEFORE hashing/summarizing: vectors must not conceal future text.
    if isinstance(value, str):
        try:
            _, instant = timestamp(value)
        except (ValueError, OverflowError):
            return
        if instant > cutoff:
            raise GraphContextError('Graph context contains a future timestamp')
    elif isinstance(value, dict):
        for key, child in value.items():
            _temporal(key, cutoff)
            _temporal(child, cutoff)
    elif isinstance(value, list):
        for child in value:
            _temporal(child, cutoff)


class _Cluster:
    """Fixed-size signed feature hashing; deterministic, not a learned embedding."""
    def __init__(self):
        self.count, self.vector, self.examples = 0, [0] * VECTOR_DIMENSIONS, []

    def add(self, node):
        self.count += 1
        text = canonical(node)
        for word in re.findall(r'\w+', text.lower()):
            digest = hashlib.sha256(word.encode()).digest()
            self.vector[digest[0] % VECTOR_DIMENSIONS] += 1 if digest[1] & 1 else -1
        if len(self.examples) < 2:
            self.examples.append(text[:100])

    def summary(self, name):
        norm = math.sqrt(sum(value * value for value in self.vector)) or 1
        return {'cluster': name, 'nodes': self.count,
                'summary': 'Representative excerpts: ' + ' | '.join(self.examples),
                'vector': [round(127 * value / norm) for value in self.vector]}


class GraphMemory:
    def __init__(self, path=GRAPH_PATH):
        self._lock = threading.RLock()
        self._pending = {}
        self._pending_revision = 0
        self.path = None if path == ':memory:' else project_path(path)
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(':memory:' if self.path is None else self.path,
                                     timeout=5, isolation_level=None, check_same_thread=False)
        self._savepoint_id = 0
        try:
            self._conn.execute('PRAGMA temp_store=MEMORY')
            self._conn.execute('PRAGMA busy_timeout=5000')
            self._conn.execute('PRAGMA journal_mode=WAL')
            self._conn.execute('PRAGMA synchronous=NORMAL')
            tables = {row[0] for row in self._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            if tables - {'graph_versions', 'graph_context_cache', 'graph_vectors'}:
                raise ValueError('Refusing to alter a non-graph database')
            self._conn.executescript('''
                CREATE TABLE IF NOT EXISTS graph_versions (
                    revision INTEGER PRIMARY KEY,
                    kind TEXT NOT NULL CHECK(kind IN ('node','edge')),
                    identity TEXT NOT NULL,
                    observed_us INTEGER NOT NULL,
                    available_us INTEGER NOT NULL CHECK(available_us >= observed_us),
                    payload TEXT NOT NULL,
                    deleted INTEGER NOT NULL CHECK(deleted IN (0,1)),
                    UNIQUE(kind, identity, observed_us, available_us)
                );
                CREATE INDEX IF NOT EXISTS graph_temporal
                    ON graph_versions(available_us, observed_us, kind, identity);
                CREATE INDEX IF NOT EXISTS graph_identity
                    ON graph_versions(kind, identity, available_us DESC, observed_us DESC);
                CREATE INDEX IF NOT EXISTS graph_edges_from ON graph_versions(json_extract(payload,'$.source'),available_us)
                    WHERE kind='edge' AND deleted=0;
                CREATE TABLE IF NOT EXISTS graph_context_cache (
                    cache_key TEXT PRIMARY KEY, cutoff_us INTEGER NOT NULL, payload TEXT NOT NULL
                );
            ''')
            self.vectors = VectorIndex(self._conn, lock=self._lock)
            # Index older archives once, preserving each version's availability. This only adds rows: the vectors an
            # earlier version stored are rewritten with the same values, and an interrupted run continues next time.
            for revision, identity, observed, available, payload, deleted in self._conn.execute('''SELECT revision,identity,
                    observed_us,available_us,payload,deleted FROM graph_versions WHERE kind='node'
                    AND -revision NOT IN (SELECT version FROM graph_vectors WHERE is_active=2) ORDER BY revision''').fetchall():
                from datetime import datetime, timezone
                instant = datetime.fromtimestamp(available / 1e6, timezone.utc).isoformat()
                vector, words = vectors_of(payload)
                self.vectors.upsert(identity, vector, instant, version=revision, active=not deleted, observed_us=observed, words=words)
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    @_locked
    def close(self):
        self._conn.close()

    @_atomic
    def _put(self, kind, identity, payload, observed_at, available_at, deleted=False):
        if not isinstance(identity, str) or not 1 <= len(identity) <= 256:
            raise ValueError('Invalid graph identity')
        _, observed = timestamp(observed_at)
        _, available = timestamp(available_at)
        encoded = canonical(payload)
        if available < observed or len(encoded.encode()) > 8192:
            raise ValueError('Invalid graph availability or payload size')
        existing = self._conn.execute('''SELECT payload, deleted FROM graph_versions
            WHERE kind=? AND identity=? AND observed_us=? AND available_us=?''',
            (kind, identity, observed, available)).fetchone()
        if existing is not None:
            if existing != (encoded, int(deleted)):
                raise ValueError('Conflicting graph versions at the same availability time')
            return
        if self._conn.execute('SELECT count(*) FROM graph_versions').fetchone()[0] >= MAX_VERSIONS:
            raise ValueError('Graph version budget exceeded')
        cursor = self._conn.execute('''INSERT INTO graph_versions
            (kind, identity, observed_us, available_us, payload, deleted) VALUES(?,?,?,?,?,?)''',
            (kind, identity, observed, available, encoded, int(deleted)))
        if kind == 'node':
            vector, words = vectors_of(encoded)
            self.vectors.upsert(identity, vector, available_at, version=cursor.lastrowid, active=not deleted, observed_us=observed, words=words)
        self._conn.execute('DELETE FROM graph_context_cache')

    def upsert_node(self, identity, properties, *, observed_at, available_at):
        if not isinstance(properties, dict):
            raise ValueError('Node properties must be a JSON object')
        self._put('node', identity, properties, observed_at, available_at)

    def upsert_edge(self, identity, source, target, relation, *, observed_at, available_at):
        if any(not isinstance(value, str) or not 1 <= len(value) <= 256
               for value in (source, target, relation)):
            raise ValueError('Invalid graph edge')
        self._put('edge', identity, dict(source=source, target=target, relation=relation),
                  observed_at, available_at)

    def delete(self, identity, *, kind='node', observed_at, available_at):
        if kind not in ('node', 'edge'):
            raise ValueError('Invalid graph kind')
        self._put(kind, identity, {}, observed_at, available_at, True)

    def _visible(self, cutoff, kind):
        # snapshot() holds the read lock throughout iteration. Merge the small
        # pending overlay by recency without materializing archived JSON payloads.
        pending = {}
        for pending_kind, identity in self._pending:
            if pending_kind == kind and (record := self._overlay(kind, identity, cutoff)):
                pending[identity] = record
        revisions = self._conn.execute("""WITH visible AS (
            SELECT revision, identity, available_us, deleted, row_number() OVER (
                PARTITION BY identity ORDER BY available_us DESC, observed_us DESC, revision DESC) AS position
            FROM graph_versions WHERE kind=? AND available_us<=?)
            SELECT -v.available_us,v.identity,g.payload FROM visible v JOIN graph_versions g ON g.revision=v.revision
            WHERE v.position=1 AND v.deleted=0 ORDER BY v.available_us DESC,v.identity""", (kind, cutoff))
        archived = ((stamp, identity, json.loads(raw)) for stamp, identity, raw in revisions
                    if identity not in pending)
        queued = sorted((-record['available_us'], identity, record['payload'])
                        for identity, record in pending.items() if not record['deleted'])
        try:
            for _, identity, payload in heapq.merge(archived, queued, key=lambda row: row[:2]):
                yield identity, payload
        finally:
            revisions.close()

    def _overlay(self, kind, identity, cutoff):
        records = self._pending.get((kind, identity), ())
        pending = max((r for r in records if r['available_us'] <= cutoff),
                      key=lambda r: (r['available_us'], r['observed_us'], r['sequence']), default=None)
        if pending:
            row = self._conn.execute("""SELECT available_us,observed_us FROM graph_versions
                WHERE kind=? AND identity=? AND available_us<=?
                ORDER BY available_us DESC,observed_us DESC,revision DESC LIMIT 1""", (kind,identity,cutoff)).fetchone()
            if row is None or (pending['available_us'],pending['observed_us']) >= row:
                return pending

    @_locked
    def snapshot(self, as_of, *, limit=128, byte_budget=CONTEXT_BYTES,
                 protected_ids=(), property_keys=None):
        """Automatic point-in-time context pruning; the original archive is intact.

        Recent nodes stay verbatim when possible. Older overflow is compressed into
        bounded namespace clusters, extractive summaries and quantized hash vectors.
        Protected predictor inputs cannot silently disappear; oversized mandatory
        input fails before inference. The cache participates in SQLite savepoints.
        """
        stamp, cutoff = timestamp(as_of)
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError('Invalid graph snapshot limit')
        protected = tuple(sorted(set(protected_ids)))
        if (type(byte_budget) is not int or not 1024 <= byte_budget <= 32768
                or len(protected) > limit or any(not isinstance(v, str) for v in protected)):
            raise GraphContextError('Invalid graph context budget or protected identities')
        keys = None if property_keys is None else tuple(sorted(set(property_keys)))
        if keys is not None and (len(keys) > 64 or any(not isinstance(k, str) for k in keys)):
            raise GraphContextError('Invalid graph projection fields')
        revision = self._conn.execute('SELECT max(revision), count(*) FROM graph_versions').fetchone()
        cache_key = hashlib.sha256(canonical([1, revision, stamp, limit, byte_budget, protected, keys, self._pending_revision]).encode()).hexdigest()
        cached = self._conn.execute('SELECT payload FROM graph_context_cache WHERE cache_key=?', (cache_key,)).fetchone()
        if cached:
            return json.loads(cached[0])
        nodes, clusters, size, count = [], {}, 0, 0
        def compress(node):
            label = node['id'].split(':', 1)[0][:24]
            if label not in clusters and len(clusters) >= 2:
                label = 'other'
            if label not in clusters:
                clusters[label] = _Cluster()
            clusters[label].add(node)
        for identity, properties in self._visible(cutoff, 'node'):
            node = {'id': identity, 'properties': properties}
            _temporal(node, cutoff)
            count += 1
            if identity in protected and keys is not None:
                node = {'id': identity, 'properties': {k: properties[k] for k in keys if k in properties}}
            cost = len(canonical(node).encode()) + 1
            if identity in protected or (len(nodes) < limit and size + cost <= byte_budget - 128):
                nodes.append(node)
                size += cost
            else:
                compress(node)
        result = {'as_of': stamp, 'nodes': nodes, 'edges': []}
        identities = {node['id'] for node in nodes}
        omitted_edges = 0
        for identity, edge in self._visible(cutoff, 'edge'):
            _temporal(edge, cutoff)
            if edge['source'] in identities and edge['target'] in identities and len(result['edges']) < limit:
                result['edges'].append({'id': identity, **edge})
                if len(canonical(result).encode()) > byte_budget:
                    result['edges'].pop()
                    omitted_edges += 1
            else:
                omitted_edges += 1
        def metadata():
            if clusters or omitted_edges:
                result['compression'] = {'method': 'extractive-hash-v1', 'source_nodes': count,
                    'compressed_nodes': sum(c.count for c in clusters.values()), 'omitted_edges': omitted_edges,
                    'clusters': [clusters[k].summary(k) for k in sorted(clusters)]}
        metadata()
        while len(nodes) > limit or len(canonical(result).encode()) > byte_budget:
            if result['edges']:
                result['edges'].pop()
                omitted_edges += 1
            else:
                candidate = next((i for i in range(len(nodes)-1, -1, -1) if nodes[i]['id'] not in protected), None)
                if candidate is None:
                    # Fold summaries before refusing an irreducible required input.
                    if 'compression' in result and result['compression'].get('clusters'):
                        result['compression']['clusters'] = []
                        result['compression']['summary'] = 'Older clusters omitted to preserve mandatory inputs.'
                        if len(canonical(result).encode()) <= byte_budget:
                            break
                    raise GraphContextError('Mandatory graph inputs exceed the context budget')
                removed = nodes.pop(candidate)
                compress(removed)
                kept = [edge for edge in result['edges'] if removed['id'] not in (edge['source'], edge['target'])]
                omitted_edges += len(result['edges']) - len(kept)
                result['edges'] = kept
            metadata()
        result['nodes'].sort(key=lambda n: n['id'])
        result['edges'].sort(key=lambda e: e['id'])
        encoded = canonical(result)
        self._conn.execute('INSERT OR REPLACE INTO graph_context_cache VALUES(?,?,?)', (cache_key, cutoff, encoded))
        self._conn.execute('''DELETE FROM graph_context_cache WHERE rowid NOT IN (
            SELECT rowid FROM graph_context_cache ORDER BY rowid DESC LIMIT ?)''', (MAX_CACHED_CONTEXTS,))
        return result

    def prune(self, as_of, **options):
        """Explicit trigger for the same automatic, non-destructive context pruning."""
        return self.snapshot(as_of, **options)

    @_locked
    def traverse(self, identity, as_of, *, max_hops=2, limit=64):
        """Breadth-first traversal of visible, directed relations, including the root.

        Resolve temporal revisions and tombstones before traversal. Use identities
        from the archive so compression cannot remove a bridge between entities.
        """
        if (not isinstance(identity, str) or not 1 <= len(identity) <= 256
                or type(max_hops) is not int or not 0 <= max_hops <= 8
                or type(limit) is not int or not 1 <= limit <= 256):
            raise ValueError('Invalid graph traversal bounds')
        return {'as_of': timestamp(as_of)[0], 'nodes': self.neighborhood([identity], as_of, max_hops=max_hops, limit=limit)[identity]}

    @_locked
    def neighborhood(self, identities, as_of, *, max_hops=2, limit=32):
        _, cutoff = timestamp(as_of)
        with self.savepoint():
            edges, present = {}, {}
            def neighbors(source):
                if source in edges:
                    return edges[source]
                rows = self._conn.execute("""SELECT v.identity,v.payload FROM graph_versions v
                    WHERE v.kind='edge' AND v.deleted=0 AND json_extract(v.payload,'$.source')=? AND v.available_us<=?
                    AND v.revision=(SELECT revision FROM graph_versions WHERE kind='edge' AND identity=v.identity
                    AND available_us<=? ORDER BY available_us DESC,observed_us DESC,revision DESC LIMIT 1)""",
                    (source, cutoff, cutoff))
                current = {key: json.loads(payload) for key, payload in rows}
                for kind, identity in self._pending:
                    if kind == 'edge' and (r := self._overlay(kind, identity, cutoff)):
                        current.pop(identity, None)
                        if not r['deleted'] and r['payload']['source'] == source:
                            current[identity] = r['payload']
                targets = set()
                for edge in current.values():
                    _temporal(edge, cutoff)
                    targets.add(edge['target'])
                edges[source] = targets
                return targets

            def exists(key):
                if key not in present:
                    present[key] = self.lookup(key, as_of) is not None
                return present[key]

            result = {}
            for identity in identities:
                found = {identity: 0} if exists(identity) else {}
                frontier = set(found)
                for depth in range(1, max_hops + 1):
                    adjacent = set().union(*(neighbors(key) for key in frontier))
                    frontier = set()
                    for key in sorted(adjacent - found.keys()):
                        if len(found) >= limit:
                            break
                        if exists(key):
                            found[key] = depth
                            frontier.add(key)
                for key in found:
                    _temporal(key, cutoff)
                result[identity] = [{'id': name, 'hops': depth} for name, depth in found.items()]
        return result

    @_locked
    def fork(self, as_of=None):
        """Freeze one consistent source revision in RAM; never lock it during inference."""
        if self._conn.in_transaction:
            raise ValueError('Finish the graph transaction before creating a replay branch')
        branch = GraphMemory(':memory:')
        deadline = time.monotonic() + 2
        def progress(*_):
            if time.monotonic() > deadline:
                raise TimeoutError('Graph snapshot timed out')
        try:
            self._conn.backup(branch._conn, pages=128, progress=progress, sleep=.01)
            branch.vectors.refresh()
            if as_of is not None:
                branch.rollback_to(as_of)
            return branch
        except BaseException:
            branch.close()
            raise

    @_locked
    def fingerprint(self):
        """Content identity for reproducibility; never supplied to replay agents."""
        digest = hashlib.sha256()
        for row in self._conn.execute('''SELECT kind, identity, observed_us, available_us, payload, deleted
            FROM graph_versions ORDER BY kind, identity, observed_us, available_us'''):
            digest.update(canonical(row).encode())
            digest.update(b'\n')
        return digest.hexdigest()

    @_locked
    def rollback_to(self, as_of):
        if self.path is not None:
            raise ValueError('Destructive time travel is only allowed on an in-memory branch')
        _, cutoff = timestamp(as_of)
        self._conn.execute('DELETE FROM graph_versions WHERE observed_us > ? OR available_us > ?',
                           (cutoff, cutoff))
        self._conn.execute('DELETE FROM graph_context_cache')
        self._conn.execute('DELETE FROM graph_vectors WHERE updated_at > ?', (cutoff,))
        self.vectors.refresh()

    @contextmanager
    def savepoint(self, *, commit=False):
        """Rollback by default; optionally retain a successful tick on a RAM branch."""
        if commit and self.path is not None:
            raise ValueError('Only an in-memory replay branch may retain a speculative tick')
        with self._lock:
            self._savepoint_id += 1
            name = f'replay_{self._savepoint_id}'
            changes = self._conn.total_changes
            self._conn.execute(f'SAVEPOINT {name}')
            rollback = not commit
            try:
                yield self
            except BaseException:
                rollback = True
                raise
            finally:
                if rollback:
                    self._conn.execute(f'ROLLBACK TO {name}')
                self._conn.execute(f'RELEASE {name}')
                if rollback and self._conn.total_changes != changes:
                    self.vectors.refresh()

    @_locked
    def lookup(self, identity, as_of):
        _, cutoff = timestamp(as_of)
        pending = self._overlay('node', identity, cutoff)
        if pending:
            value = None if pending['deleted'] else pending['payload']
            _temporal(value, cutoff)
            return json.loads(canonical(value))
        row = self._conn.execute('''SELECT payload,deleted FROM graph_versions WHERE kind='node'
            AND identity=? AND available_us<=? ORDER BY available_us DESC,observed_us DESC,revision DESC LIMIT 1''',
            (identity, cutoff)).fetchone()
        value = json.loads(row[0]) if row and not row[1] else None
        if value is not None:
            _temporal(value, cutoff)
        return value

    @_locked
    def search(self, query, as_of, top_k=8):
        cutoff = timestamp(as_of)[1]
        q, q_words = vectors_of(query)
        pending = {key: record for kind,key in self._pending if kind=='node'
                   and (record := self._overlay(kind,key,cutoff)) is not None}
        hits = self.vectors.search(q, top_k, .01, as_of, exclude=pending, words=q_words)
        for identity, record in pending.items():
            if not record['deleted']:
                # Embedded once per queued version, not once per query: re-embedding every pending record
                # dominated retrieval while the write queue was deep (146 ms at 2,047 pending).
                if 'vectors' not in record:
                    record['vectors'] = vectors_of(canonical(record['payload']))
                vector, words = record['vectors']
                score = math.fsum(a*b for a,b in zip(q, vector))
                if score < .01:
                    score = math.fsum(a*b for a,b in zip(q_words, words))
                if score >= .01:
                    hits.append({'node_id': identity,'score': score,'updated_at': record['available_us']})
        return sorted(hits, key=lambda v: (-v['score'],v['node_id']))[:top_k]


# Both APIs share the same temporal archive, savepoints and context budget.
LocalGraphMemory = GraphMemory

from core.graph_writer import AsyncGraphWriter
