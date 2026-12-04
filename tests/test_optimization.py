"""Phase 25 resource, temporal compression, cleanup and telemetry contracts."""
import asyncio
import gc
import json
import os
from pathlib import Path
import tempfile
import time
import tracemalloc
import unittest
from unittest.mock import AsyncMock, Mock, patch

from core import hardware, swarm
from core.backtest import AgentSpec, ReplayEngine, ReplayExecutionError
from core.graph_memory import GraphMemory, GraphContextError, MAX_CACHED_CONTEXTS, VECTOR_DIMENSIONS
from core.ingestion import PROJECT_ROOT, canonical
from core.replay_agents import predict_batch
from core.replay_telemetry import validate
from utils import processes

T1, T2, T3 = (f'2020-01-0{d}T00:00:00Z' for d in (1, 2, 3))
from tests import isolation


def setUpModule():
    isolation.module_setup('optimization')


def tearDownModule():
    isolation.module_teardown('optimization')


HEALTHY = hardware.ResourceSample(.3, .2, 1., 16 * 1024**3, 100)
PRESSURE = hardware.ResourceSample(.86, .2, 1., 2 * 1024**3, 100)


class HardwareTests(unittest.TestCase):
    def test_os_pressure_overrides_reclaimable_page_estimates(self):
        sample = hardware.parse_sample('page size of 4096 bytes\nPages free: 40.\nPages inactive: 30.\nPages speculative: 10.\n',
            f'{100*4096}\n8\n{{ 1.0 1.0 1.0 }}', 'CPU_Speed_Limit = 100',
            'System-wide memory free percentage: 10%')
        self.assertAlmostEqual(sample.memory_pressure, .9)
        self.assertEqual(hardware.LanePolicy(4).update(sample), 1)

    def test_native_page_size_reclaimable_memory_and_thermal_parsing(self):
        vm = ('Mach Virtual Memory Statistics: (page size of 16384 bytes)\n'
              'Pages free: 10.\nPages inactive: 20.\nPages speculative: 5.\n'
              'Pages stored in compressor: 900.\nPages occupied by compressor: 12.\nSwapouts: 19.\n')
        sample = hardware.parse_sample(vm, f'{100 * 16384}\n8\n{{ 4.0 2.0 1.0 }}',
                                       'CPU_Speed_Limit = 90\nCPU_Scheduler_Limit = 80')
        self.assertAlmostEqual(sample.memory_pressure, .65)
        self.assertEqual(sample.available_bytes, 35 * 16384)
        self.assertEqual(sample.cpu_load, .5)
        self.assertEqual(sample.thermal_limit, .8)
        self.assertEqual(sample.swapouts, 19)

    def test_pressure_immediately_reduces_admission_and_recovery_has_hysteresis(self):
        policy = hardware.LanePolicy(4)
        for _ in range(6): policy.update(HEALTHY)
        self.assertEqual(policy.lanes, 4)
        self.assertEqual(policy.update(PRESSURE), 1)
        self.assertEqual(policy.update(HEALTHY), 1)
        self.assertEqual(policy.update(HEALTHY), 1)
        self.assertEqual(policy.update(HEALTHY), 2)
        self.assertEqual(policy.update(hardware.ResourceSample(.82, .2, 1, 8 * 1024**3, 100)), 2)

    def test_swap_growth_cpu_and_thermal_limits_never_promote(self):
        for change in (hardware.ResourceSample(.2, 1.2, 1, 16 * 1024**3, 100),
                       hardware.ResourceSample(.2, .2, .6, 16 * 1024**3, 100),
                       hardware.ResourceSample(.2, .2, 1, 16 * 1024**3, 101)):
            policy = hardware.LanePolicy(4)
            policy.update(HEALTHY)
            self.assertEqual(policy.update(change), 1)
        policy = hardware.LanePolicy(4)
        for _ in range(12): policy.update(hardware.ResourceSample(.2, .2, 1, 3 * 1024**3, 100))
        self.assertEqual(policy.lanes, 1)

    def test_unavailable_and_nonfinite_probes_fall_back_to_one_lane(self):
        for sample in (hardware.ResourceSample(), hardware.ResourceSample(float('nan'), .2, 1),
                       hardware.ResourceSample(.2, .2, None)):
            self.assertEqual(hardware.LanePolicy(4).update(sample), 1)
        with patch.object(hardware, '_read', side_effect=OSError):
            self.assertEqual(hardware.ResourceMonitor().sample(), hardware.ResourceSample())
        with patch.object(hardware, '_read', side_effect=['17179869184\n8\n{ 1.0 1.0 1.0 }',
                'page size of 4096 bytes\n', '', '']):
            self.assertEqual(hardware.ResourceMonitor().sample(), hardware.ResourceSample())

    def test_explicit_ollama_ceiling_is_respected_without_environment_mutation(self):
        for value, expected in [('1',1), ('2',2), ('4',4), ('9',4), ('invalid',2)]:
            with patch.dict(os.environ, {'OLLAMA_NUM_PARALLEL':value}):
                policy = hardware.LanePolicy()
                for _ in range(12): policy.update(HEALTHY)
                self.assertEqual(policy.lanes, expected)
                self.assertEqual(os.environ['OLLAMA_NUM_PARALLEL'], value)

    def test_native_commands_are_owned_bounded_and_failure_is_not_healthy(self):
        with patch.object(processes, 'run', return_value=Mock(returncode=0, stdout='native')) as run:
            self.assertEqual(hardware._read(['/usr/bin/vm_stat']), 'native')
            self.assertLessEqual(run.call_args.kwargs['timeout'], .5)
        with patch.object(processes, 'run', return_value=Mock(returncode=0, stdout='x' * 16385)):
            with self.assertRaises(ValueError): hardware._read(['/usr/bin/vm_stat'])
        with patch.object(processes, 'run', side_effect=processes.TimeoutExpired('vm_stat', .35)):
            self.assertEqual(hardware.ResourceMonitor().sample(), hardware.ResourceSample())


class AdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_live_runs_share_one_gate_and_drain_after_pressure(self):
        gate = hardware.AdaptiveGate()
        gate.policy = hardware.LanePolicy(4)
        gate.policy.lanes = 4
        monitor = Mock(read=AsyncMock(return_value=HEALTHY))
        running, peak, starts = 0, 0, []
        release = asyncio.Event()
        async def worker(index):
            nonlocal running, peak
            starts.append(index); running += 1; peak = max(peak, running)
            try:
                await release.wait()
                await asyncio.sleep(.005)
                return str(index)
            finally: running -= 1
        runners = [asyncio.create_task(swarm.SwarmOrchestrator(worker, 4, 2,
                   adaptive=True, resource_monitor=monitor, gate=gate).run(range(8))) for _ in range(2)]
        while len(starts) < 4: await asyncio.sleep(.001)
        gate.policy.update(PRESSURE)
        await asyncio.sleep(.03)
        self.assertEqual(len(starts), 4)  # Existing requests drain; no new admission.
        release.set()
        results = await asyncio.gather(*runners)
        self.assertEqual(results, [list(map(str, range(8)))] * 2)
        self.assertEqual(peak, 4)
        self.assertEqual(gate.active, 0)
        self.assertEqual(running, 0)
        self.assertFalse([t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()])

    async def test_monitor_changes_running_gate_and_cancellation_releases_every_slot(self):
        gate = hardware.AdaptiveGate()
        monitor = Mock(read=AsyncMock(side_effect=[HEALTHY, PRESSURE, PRESSURE]))
        entered = asyncio.Event()
        async def worker(_):
            entered.set()
            await asyncio.Event().wait()
        with patch.object(hardware, 'SAMPLE_INTERVAL', .01), patch.object(swarm, 'SAMPLE_INTERVAL', .01):
            task = asyncio.create_task(swarm.SwarmOrchestrator(worker, 4, 2, adaptive=True,
                resource_monitor=monitor, gate=gate).run(range(50)))
            await entered.wait()
            for _ in range(100):
                if gate.policy.lanes == 1: break
                await asyncio.sleep(.005)
            self.assertEqual(gate.policy.lanes, 1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError): await task
        self.assertEqual(gate.active, 0)
        self.assertFalse(gate._sampling)
        self.assertFalse([t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()])

    async def test_probe_cancellation_waits_for_bounded_thread_cleanup(self):
        monitor = hardware.ResourceMonitor()
        ended = []
        def slow():
            time.sleep(.04); ended.append(True); return HEALTHY
        with patch.object(monitor, 'sample', side_effect=slow):
            task = asyncio.create_task(monitor.read())
            await asyncio.sleep(.01); task.cancel()
            with self.assertRaises(asyncio.CancelledError): await task
        self.assertEqual(ended, [True])

    async def test_local_prompt_budget_reserves_output_and_unicode_is_valid(self):
        reader = AsyncMock()
        reader.readuntil.return_value = b'HTTP/1.0 200 OK\r\n\r\n'
        reader.read.side_effect = [b'{"message":{"content":"ok"}}', b'']
        writer = Mock(drain=AsyncMock(), wait_closed=AsyncMock())
        with patch.object(asyncio, 'open_connection', AsyncMock(return_value=(reader, writer))):
            self.assertEqual(await swarm.local_reason('😺' * 10000), 'ok')
        payload = json.loads(writer.write.call_args.args[0].split(b'\r\n\r\n')[1])
        prompt_bytes = sum(len(row['content'].encode()) for row in payload['messages'])
        self.assertLess(prompt_bytes + 384 + 256, payload['options']['num_ctx'])
        self.assertIn('Middle omitted', payload['messages'][1]['content'])
        writer.close.assert_called_once()


class CompressionTests(unittest.TestCase):
    def graph(self):
        graph = GraphMemory(':memory:'); self.addCleanup(graph.close)
        return graph

    def populate(self, graph, count=400):
        for i in range(count):
            graph.upsert_node(f'cluster:{i:04}', {'signal': i, 'detail': 'older evidence ' * 30},
                              observed_at=T1, available_at=T1)

    def test_large_context_compresses_to_dense_vectors_without_deleting_archive(self):
        graph = self.graph(); self.populate(graph)
        fingerprint = graph.fingerprint()
        view = graph.snapshot(T1)
        self.assertLessEqual(len(canonical(view).encode()), 2048)
        self.assertEqual(view['compression']['source_nodes'], 400)
        self.assertEqual(view['compression']['compressed_nodes'] + len(view['nodes']), 400)
        clusters = view['compression']['clusters']
        self.assertTrue(clusters)
        self.assertTrue(all(len(c['vector']) == VECTOR_DIMENSIONS for c in clusters))
        self.assertTrue(all(-127 <= n <= 127 for c in clusters for n in c['vector']))
        self.assertEqual(graph._conn.execute('SELECT count(*) FROM graph_versions').fetchone()[0], 400)
        self.assertEqual(graph.fingerprint(), fingerprint)
        self.assertEqual(graph.prune(T1), view)

    def test_future_versions_cannot_influence_vectors_summaries_or_selection(self):
        graph = self.graph(); self.populate(graph)
        before = graph.snapshot(T1)
        graph.upsert_node('cluster:0000', {'signal':99999, 'secret':'future'}, observed_at=T1, available_at=T3)
        graph.upsert_node('future', {'secret':'hidden'}, observed_at=T2, available_at=T2)
        self.assertEqual(before, graph.snapshot(T1))
        with graph.fork(T1) as branch:
            self.assertEqual(before, branch.snapshot(T1))

    def test_future_text_is_rejected_before_compression_can_hide_it(self):
        graph = self.graph(); self.populate(graph)
        graph.upsert_node('cluster:zzzz', {'future':T3}, observed_at=T1, available_at=T1)
        with self.assertRaises(GraphContextError): graph.prune(T1)

    def test_required_old_signal_survives_large_properties_and_newer_noise(self):
        graph = self.graph(); self.populate(graph)
        graph.upsert_node('important', {'signal':42, 'noise':'x' * 7000}, observed_at=T1, available_at=T1)
        view = graph.snapshot(T1, protected_ids=['important'], property_keys=['signal'])
        self.assertIn({'id':'important','properties':{'signal':42}}, view['nodes'])
        self.assertLessEqual(len(canonical(view).encode()), 2048)
        self.assertNotIn('x' * 1000, canonical(view))

    def test_irreducible_input_and_invalid_limits_fail_before_inference(self):
        graph = self.graph()
        graph.upsert_node('big', {'text':'x' * 7000}, observed_at=T1, available_at=T1)
        with self.assertRaises(GraphContextError): graph.snapshot(T1, protected_ids=['big'])
        for budget in (0, 100, True, 33000):
            with self.assertRaises(GraphContextError): graph.snapshot(T1, byte_budget=budget)

    def test_cache_is_bounded_and_rollback_removes_speculative_summaries(self):
        graph = self.graph(); self.populate(graph, 50)
        original = graph.snapshot(T1)
        with graph.savepoint():
            graph.upsert_node('new', {'signal':3}, observed_at=T2, available_at=T2)
            self.assertNotEqual(original, graph.snapshot(T2))
        self.assertEqual(original, graph.snapshot(T1))
        for limit in range(1, 50): graph.snapshot(T1, limit=limit)
        self.assertLessEqual(graph._conn.execute('SELECT count(*) FROM graph_context_cache').fetchone()[0], MAX_CACHED_CONTEXTS)
        graph.rollback_to(T1)
        self.assertEqual(graph._conn.execute('SELECT count(*) FROM graph_context_cache').fetchone()[0], 0)

    def test_unicode_cluster_and_many_edges_still_obey_byte_budget(self):
        graph = self.graph()
        for i in range(100):
            graph.upsert_node(f'😺{i}', {'text':'数据' * 100}, observed_at=T1, available_at=T1)
            if i: graph.upsert_edge(str(i), f'😺{i-1}', f'😺{i}', 'related', observed_at=T1, available_at=T1)
        for budget in (1024, 2048, 8192):
            self.assertLessEqual(len(canonical(graph.snapshot(T1, byte_budget=budget)).encode()), budget)

    def test_repeated_context_creation_does_not_retain_python_objects(self):
        tracemalloc.start()
        try:
            gc.collect(); before = tracemalloc.get_traced_memory()[0]
            for _ in range(12):
                with GraphMemory(':memory:') as graph:
                    self.populate(graph, 60); graph.snapshot(T1)
            gc.collect()
            self.assertLess(tracemalloc.get_traced_memory()[0] - before, 500000)
        finally: tracemalloc.stop()


class ReplayCompressionTests(unittest.IsolatedAsyncioTestCase):
    async def test_large_multiverse_keeps_signal_predictions_and_bounded_views(self):
        from core.backtest import REPORT_ROOT
        root = PROJECT_ROOT / 'build' / 'optimization-tests'; root.mkdir(parents=True, exist_ok=True)
        REPORT_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as temp, tempfile.TemporaryDirectory(dir=REPORT_ROOT) as output:
            path = Path(temp) / 'feed.json'
            rows = [{'timestamp':T1,'outcome_timestamp':T2,'signal':10,'actual':11},
                    {'timestamp':T2,'outcome_timestamp':T3,'signal':11,'actual':12}]
            for row in rows: row.update({f'extra{i}':'x'*2000 for i in range(30)})
            path.write_text(json.dumps(rows))
            seen = []
            with GraphMemory(':memory:') as graph:
                for i in range(180): graph.upsert_node(str(i), {'signal':i}, observed_at=T1, available_at=T1)
                engine = ReplayEngine(agents=[AgentSpec()], graph=graph,
                    credibility_path=Path(temp)/'credibility.db', telemetry_path=None)
                engine.inject_counterfactual({'features':{'signal':20}}, 1)
                async def batch(view, agents):
                    seen.append(view)
                    return predict_batch(view, agents)
                with patch.object(engine, '_execute_batch', side_effect=batch):
                    result = await engine.run(path, feature_columns=list(rows[0].keys() - {'timestamp','outcome_timestamp','actual'}),
                                              signal_field='signal', report_dir=output)
            self.assertTrue(all(len(canonical(v).encode()) <= 40000 for v in seen))
            self.assertTrue(all('context_compression' in v for v in seen))
            self.assertEqual([t['consensus']['prediction'] for t in result['report']['ticks']], [10,11])
            self.assertEqual(result['report']['branches'][0]['ticks'][-1]['consensus']['prediction'], 20)


class TelemetryLimitsTests(unittest.TestCase):
    def test_swarm_payload_is_fixed_metadata_even_with_large_private_results(self):
        state = swarm.telemetry_state({'state':'running','active':4,'completed':128,'total':256,
                'progress':.5,'inference_lanes':4,'private_result':'secret'*100000})
        self.assertLess(len(json.dumps(state).encode()), 1024)
        self.assertNotIn('secret', repr(state))
        for field, value in [('total',257),('progress',float('nan')),('inference_lanes',5),('state','private')]:
            with self.assertRaises(ValueError): swarm.telemetry_state(dict(state, **{field:value}))

    def test_replay_payload_bounds_match_browser_capacity(self):
        state = dict(run_id='a'*32,sequence=100000,timeline='nexus-'+'f'*16,state='scored',timestamp=T2,
                     decision_timestamp=T1,agent_count=256,predicted='x'*64,actual='y'*64,divergence_delta=1,drift=1)
        self.assertLess(len(json.dumps(validate(state)).encode()), 1024)
        with self.assertRaises(ValueError): validate(dict(state, predicted='x'*8193))


if __name__ == '__main__': unittest.main()
