"""Bounded asynchronous graph commits with visible pending versions and error receipts."""
import copy
import queue
import threading
import time

from core.ingestion import canonical, timestamp


class AsyncGraphWriter:
    def __init__(self, graph, capacity=2048):
        from core.graph_memory import GraphMemory
        self.graph = graph
        self.target = GraphMemory(graph.path) if graph.path is not None else graph
        self.queue = queue.Queue(maxsize=capacity)
        self._closed = False
        self._error = None
        self._guard = threading.Lock()
        self._sequence = 0
        self.worker = threading.Thread(target=self._run, name='maximus-graph-writer', daemon=True)
        self.worker.start()

    def enqueue(self, kind, identity, payload, *, observed_at, available_at, deleted=False):
        if kind not in ('node', 'edge') or not isinstance(identity, str) or not 1 <= len(identity) <= 256:
            raise ValueError('Invalid graph operation')
        _, observed = timestamp(observed_at)
        _, available = timestamp(available_at)
        if available < observed or not isinstance(payload, dict) or len(canonical(payload).encode()) > 8192:
            raise ValueError('Invalid graph payload')
        if kind == 'edge' and not deleted and (set(payload) != {'source','target','relation'} or
                any(not isinstance(v, str) or not 1 <= len(v) <= 256 for v in payload.values())):
            raise ValueError('Invalid graph relation')
        with self._guard, self.graph._lock:
            if self._closed or self._error:
                raise RuntimeError('Graph writer is closed or failed') from self._error
            self._sequence += 1
            record = dict(sequence=self._sequence, payload=copy.deepcopy(payload), observed_us=observed, available_us=available,
                          deleted=deleted, observed_at=observed_at, available_at=available_at)
            # Publish and queue atomically relative to readers and the worker.
            self.queue.put_nowait((kind, identity, record))
            self.graph._pending.setdefault((kind, identity), []).append(record)
            self.graph._pending_revision += 1
        return self._sequence

    def upsert_node(self, identity, properties, **times):
        return self.enqueue('node', identity, properties, **times)

    def upsert_edge(self, identity, source, target, relation, **times):
        return self.enqueue('edge', identity, dict(source=source, target=target, relation=relation), **times)

    def prune(self, as_of):
        with self._guard:
            if self._closed:
                raise RuntimeError('Graph writer is closed')
            self.queue.put_nowait(('prune', as_of, None))

    def _run(self):
        while True:
            first = self.queue.get()
            if first is None:
                self.queue.task_done()
                return
            batch = [first]
            stopping = False
            for _ in range(31):
                try:
                    item = self.queue.get_nowait()
                    if item is None:
                        self.queue.task_done()
                        stopping = True
                        break
                    batch.append(item)
                except queue.Empty:
                    break
            try:
                with self.target._lock:
                    self.target._conn.execute('SAVEPOINT async_batch')
                    try:
                        for kind, identity, record in batch:
                            if kind == 'prune':
                                self.target.prune(identity)
                            else:
                                self.target._put(kind, identity, record['payload'], record['observed_at'],
                                                 record['available_at'], record['deleted'])
                    except BaseException:
                        self.target._conn.execute('ROLLBACK TO async_batch')
                        self.target.vectors.refresh()
                        raise
                    finally:
                        self.target._conn.execute('RELEASE async_batch')
            except Exception as error:
                self._error = error
            finally:
                with self.graph._lock:
                    for kind, identity, record in batch:
                        if record is not None:
                            pending = self.graph._pending[(kind, identity)]
                            pending.remove(record)
                            if not pending:
                                del self.graph._pending[(kind, identity)]
                    self.graph._pending_revision += 1
                for _ in batch:
                    self.queue.task_done()
            if stopping:
                return

    @property
    def failed(self):
        """True once a batch has failed. The batch was rolled back whole; this writer then refuses new work."""
        return self._error is not None

    def flush(self, timeout=5.):
        deadline = time.monotonic() + timeout
        with self.queue.all_tasks_done:
            while self.queue.unfinished_tasks:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('Graph writer flush timed out')
                self.queue.all_tasks_done.wait(remaining)
        if self._error:
            raise RuntimeError('Graph batch failed') from self._error

    def close(self):
        with self._guard:
            if self._closed:
                return
            self._closed = True
        try:
            self.flush()
        finally:
            self.queue.put(None, timeout=5)
            self.worker.join(5)
            if self.worker.is_alive():
                raise TimeoutError('Graph writer did not stop')
            if self.target is not self.graph:
                self.target.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
