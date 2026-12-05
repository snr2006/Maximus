"""Budgeted hybrid local retrieval and explicit asynchronous evidence storage."""
from datetime import datetime, timezone
import json
import math
import threading

from core.graph_memory import GraphMemory
from core.graph_writer import AsyncGraphWriter


class MemoryManager:
    def __init__(self, graph=None, lexical=None, *, writer=True):
        self.graph = graph or GraphMemory()
        if lexical is None:
            from memory.memory_manager import recall_facts
            lexical = recall_facts
        self.lexical = lexical
        self.writer = AsyncGraphWriter(self.graph) if writer else None
        self._writer_lock = threading.Lock()

    def retrieve_context(self, query, top_k=8, max_hops=2, token_budget=600, *, as_of=None, lexical_text=None,
                         operational_only=False):
        if (not isinstance(query, str) or not 1 <= top_k <= 32 or not 0 <= max_hops <= 2
                or type(token_budget) is not int or not 32 <= token_budget <= 2048):
            raise ValueError('Invalid retrieval bounds')
        as_of = as_of or datetime.now(timezone.utc).isoformat()
        candidates = {}
        hits = self.graph.search(query[:2000], as_of, top_k)
        neighborhoods = self.graph.neighborhood([hit['node_id'] for hit in hits], as_of, max_hops=max_hops)
        for hit in hits:
            for row in neighborhoods[hit['node_id']]:
                identity = row['id']
                score = hit['score'] / (1 + row['hops'])
                score *= 1 + .05 * math.exp(-max(0, datetime.fromisoformat(as_of.replace('Z','+00:00')).timestamp() - hit['updated_at']/1e6) / 2592000)
                candidates[identity] = max(score, candidates.get(identity, 0.))
        # UTF-8 byte count upper-bounds byte-fallback tokens, including Unicode.
        budget = token_budget
        parts = []
        lexical = '' if operational_only else self.lexical(query[:2000]) if lexical_text is None else lexical_text
        if lexical:
            excerpt = ('Saved facts\n' + lexical).encode()[:budget//2].decode(errors='ignore')
            parts.append(excerpt)
            budget -= len(excerpt.encode()) + 1
        for identity in sorted(candidates, key=lambda key: (-candidates[key], key)):
            node = self.graph.lookup(identity, as_of)
            if node is None:
                continue
            if operational_only and (node.get('scope') != 'swarm' or node.get('private') or node.get('personal')):
                continue
            line = json.dumps({'entity': identity, 'evidence': node}, ensure_ascii=False, sort_keys=True)
            if len(line.encode()) + 1 <= budget:
                parts.append(line)
                budget -= len(line.encode()) + 1
        return '\n'.join(parts)

    def live_writer(self):
        """The writer, restarted once its worker has failed a batch.

        A failed batch is rolled back whole and reported to whoever flushes it, but that writer refuses all later
        work. Without this restart one transient SQLite error stopped watchlist ingestion and swarm evidence
        indexing until the daemon itself was restarted.
        """
        with self._writer_lock:
            writer = self.writer
            if writer is None or not writer.failed:
                return writer
            try:
                writer.close()   # drains what is still queued, then stops the old worker
            except (RuntimeError, TimeoutError):
                pass             # the failure was already reported to the caller that flushed the batch
            if writer.worker.is_alive():
                return writer    # still draining: it keeps refusing work and the caller retries later
            self.writer = AsyncGraphWriter(self.graph)
            return self.writer

    def enqueue_evidence(self, identity, properties, *, observed_at=None):
        if self.writer is None:
            raise RuntimeError('Writer is disabled')
        now = datetime.now(timezone.utc).isoformat()
        return self.live_writer().upsert_node(identity, properties, observed_at=observed_at or now, available_at=now)

    def enqueue_relation(self, source, target, relation):
        from core.live_replay import digest
        now = datetime.now(timezone.utc).isoformat()
        return self.live_writer().upsert_edge(digest([source,target,relation]),source,target,relation,
                                      observed_at=now,available_at=now)

    def close(self):
        try:
            if self.writer:
                self.writer.close()
        finally:
            self.graph.close()


_manager = None
_lock = threading.Lock()


def context_manager():
    global _manager
    with _lock:
        if _manager is None:
            _manager = MemoryManager(GraphMemory(':memory:'), lexical=lambda query: '')
        return _manager


def conversational_context(query, *, lexical_text=None):
    return context_manager().retrieve_context(query, lexical_text=lexical_text)


def configure_context():
    global _manager
    with _lock:
        previous = _manager
        _manager = MemoryManager()
    if previous:
        previous.close()


def close_context():
    global _manager
    with _lock:
        manager, _manager = _manager, None
    if manager:
        manager.close()


def trim_context(critical=False):
    with _lock:
        if _manager:
            graph = _manager.graph
            with graph._lock:
                graph._conn.execute('DELETE FROM graph_context_cache')
                graph._conn.execute('PRAGMA shrink_memory')
                if critical:
                    with graph.vectors.lock:
                        graph.vectors._vectors.clear()
                        graph.vectors._latest.clear()
                        graph.vectors._stamp = None
