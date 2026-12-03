from array import array
import json
from pathlib import Path
import statistics
import tempfile
import threading
import time
import unittest

from core.graph_memory import GraphMemory
from core.graph_writer import AsyncGraphWriter
from core.vector_index import VectorIndex, DIMENSIONS, embed
from memory.graph_context import MemoryManager

T1, T2, T3 = ('2020-01-01T00:00:00Z', '2020-01-02T00:00:00Z', '2020-01-03T00:00:00Z')


class GraphRagPipelineTests(unittest.TestCase):
    def test_vectors_normalization_ranking_temporal_remove_and_persistence(self):
        with GraphMemory(':memory:') as graph:
            graph.upsert_node('freight', {'text': 'ocean cargo'}, observed_at=T1, available_at=T1)
            graph.upsert_node('rain', {'text': 'precipitation rainfall'}, observed_at=T1, available_at=T1)
            self.assertEqual(graph.vectors.search(embed('maritime freight'))[0]['node_id'], 'freight')
            self.assertEqual(graph.vectors.search(embed('maritime freight'), min_score=1.0), [])
            self.assertEqual(graph.vectors.search(embed('cargo'), as_of_timestamp='2019-01-01T00:00:00Z'), [])
            with graph.savepoint():
                graph.delete('freight', observed_at=T2, available_at=T2)
                self.assertNotIn('freight', [h['node_id'] for h in graph.vectors.search(embed('cargo'))])
            self.assertEqual(graph.vectors.search(embed('ocean cargo'))[0]['node_id'], 'freight')
            graph.delete('freight', observed_at=T2, available_at=T2)
            self.assertIn('freight', [h['node_id'] for h in graph.vectors.search(embed('cargo'), as_of_timestamp=T1)])
            graph.rollback_to(T1)
            self.assertEqual(graph.vectors.search(embed('ocean cargo'))[0]['node_id'], 'freight')
        with VectorContext() as index:
            with self.assertRaises(ValueError): index.search([0.] * 3)

    def test_async_read_your_writes_flush_close_and_reopen(self):
        with tempfile.TemporaryDirectory(dir='build') as temp:
            path = Path(temp) / 'graph.db'
            with GraphMemory(path) as graph:
                writer = AsyncGraphWriter(graph)
                with writer.target._lock:
                    writer.upsert_node('port', {'text': 'ocean cargo'}, observed_at=T1, available_at=T1)
                    self.assertEqual(graph.lookup('port', T1), {'text': 'ocean cargo'})
                    self.assertEqual(graph.search('maritime freight', T1)[0]['node_id'], 'port')
                    self.assertEqual(graph.snapshot(T1)['nodes'][0]['id'], 'port')
                writer.flush()
                writer.close()
                self.assertFalse(writer.worker.is_alive())
            with GraphMemory(path) as reopened:
                self.assertEqual(reopened.vectors.search(embed('ocean cargo'))[0]['node_id'], 'port')

    def test_hybrid_zero_keyword_overlap_relations_and_budget(self):
        graph = GraphMemory(':memory:')
        manager = MemoryManager(graph, lexical=lambda query: 'Saved operating preference', writer=False)
        try:
            graph.upsert_node('port', {'text': 'ocean cargo'}, observed_at=T1, available_at=T1)
            graph.upsert_node('hazard', {'text': 'Bridge closed'}, observed_at=T1, available_at=T1)
            graph.upsert_edge('route', 'port', 'hazard', 'affected', observed_at=T1, available_at=T1)
            result = manager.retrieve_context('maritime freight', as_of=T2)
            self.assertIn('Bridge closed', result)
            self.assertIn('Saved operating preference', result)
            self.assertLessEqual(len(result.encode()), 600)
        finally:
            manager.close()

    def test_overlay_preserves_intermediate_versions_and_committed_newer_facts(self):
        with tempfile.TemporaryDirectory(dir='build') as folder, GraphMemory(Path(folder)/'g.db') as graph:
            graph.upsert_node('port', {'text':'rain'}, observed_at=T3, available_at=T3)
            with AsyncGraphWriter(graph) as writer:
                with writer.target._lock:
                    writer.upsert_node('port', {'text':'freight'}, observed_at=T1, available_at=T1)
                    writer.upsert_node('port', {'text':'bridge'}, observed_at=T2, available_at=T2)
                    for stamp, text in ((T1,'freight'),(T2,'bridge'),(T3,'rain')):
                        self.assertEqual(graph.lookup('port', stamp), {'text':text})
                        self.assertEqual(graph.search(text, stamp)[0]['node_id'], 'port')
                writer.flush()
                self.assertEqual(graph.lookup('port', T1), {'text':'freight'})

    def test_failed_batches_are_atomic_and_reported(self):
        with GraphMemory(':memory:') as graph:
            graph.upsert_node('port', {'text':'old'}, observed_at=T1, available_at=T1)
            writer = AsyncGraphWriter(graph)
            writer.upsert_node('port', {'text':'conflicting'}, observed_at=T1, available_at=T1)
            with self.assertRaises(RuntimeError): writer.flush()
            with self.assertRaises(RuntimeError): writer.close()
            self.assertEqual(graph.lookup('port', T1), {'text':'old'})

    def test_2500_entities_5000_relations_concurrent_retrieval_latency(self):
        graph = GraphMemory(':memory:')
        manager = MemoryManager(graph, lexical=lambda query: '')
        stop = threading.Event()
        failures = []
        try:
            for i in range(2500):
                graph.upsert_node(f'entity:{i}', {'text': f'ocean cargo terminal {i}'}, observed_at=T1, available_at=T1)
            for i in range(5000):
                graph.upsert_edge(f'edge:{i}', f'entity:{i%2500}', f'entity:{(i+1)%2500}', 'route', observed_at=T1, available_at=T1)
            def write():
                i = 0
                try:
                    while not stop.wait(.015):
                        manager.writer.upsert_node(f'live:{i}', {'text':'cargo update'}, observed_at=T2, available_at=T2)
                        i += 1
                except Exception as error:
                    failures.append(error)
            worker = threading.Thread(target=write)
            worker.start()
            timings = []
            try:
                for i in range(25):
                    started = time.perf_counter()
                    self.assertTrue(manager.retrieve_context('maritime freight terminal', as_of=T3))
                    timings.append((time.perf_counter() - started) * 1000)
            finally:
                stop.set()
                worker.join(2)
            self.assertFalse(failures)
            self.assertFalse(worker.is_alive())
            mean, p95 = statistics.mean(timings), sorted(timings)[int(.95*(len(timings)-1))]
            print(f'GraphRAG 2500/5000 concurrent benchmark mean={mean:.2f}ms p95={p95:.2f}ms', flush=True)
            self.assertLess(mean, 150)
            self.assertLess(p95, 150)
        finally:
            stop.set()
            manager.close()


class VectorContext(VectorIndex):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
