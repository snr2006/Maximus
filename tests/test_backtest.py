"""Synthetic replay, with every fixture/report/worker workspace inside Maximus."""

import asyncio
import copy
from contextlib import closing
import csv
import io
import json
import math
import os
from pathlib import Path
import sqlite3
import socket
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from core import backtest
from core.backtest import AgentSpec, ReplayEngine, ReplayExecutionError, consensus, score_ticks
from core.graph_memory import GraphMemory
from core.credibility import CredibilityStore
from core import replay_telemetry
from core.ingestion import DataIngestionEngine, PROJECT_ROOT, canonical, timestamp
from utils import ipc, processes
from utils.sandbox import SandboxManager

T1, T2, T3, T4 = (f'2020-01-0{day}T00:00:00Z' for day in range(1, 5))
from tests import isolation


def setUpModule():
    isolation.module_setup('backtest')


def tearDownModule():
    isolation.module_teardown('backtest')


FIXTURE = PROJECT_ROOT / 'tests' / 'fixtures' / 'backtest_synthetic.json'


class ProjectFixtures:
    def setUp(self):
        root = PROJECT_ROOT / 'build' / 'backtest-tests'
        root.mkdir(parents=True, exist_ok=True)
        backtest.REPORT_ROOT.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=root)
        reports = tempfile.TemporaryDirectory(prefix='test-', dir=backtest.REPORT_ROOT)
        self.addCleanup(temporary.cleanup)
        self.addCleanup(reports.cleanup)
        self.root, self.reports = Path(temporary.name), Path(reports.name)
        ledger = patch.object(backtest, 'CREDIBILITY_PATH', self.root / 'credibility.db')
        ledger.start()
        self.addCleanup(ledger.stop)
        self.rows = json.loads(FIXTURE.read_text())
        self.source = self.write(self.rows)

    def write(self, rows, name='feed.json'):
        path = self.root / name
        path.write_text(json.dumps(rows), encoding='utf-8')
        return path

    def graph(self):
        graph = GraphMemory(self.root / 'graph_memory.db')
        self.addCleanup(graph.close)
        return graph


class IngestionTests(ProjectFixtures, unittest.TestCase):
    def test_csv_json_equivalence_chronology_and_explicit_columns(self):
        fields = ['timestamp','signal','actual','outcome_timestamp']
        path = self.root / 'feed.csv'
        with path.open('w', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(reversed(self.rows))
        left = DataIngestionEngine().load(self.source, feature_columns=['signal'])
        right = DataIngestionEngine().load(path, feature_columns=['signal'])
        self.assertEqual(left, right)
        self.assertEqual([row.features['signal'] for row in right], [10,12,9])
        with self.assertRaises(TypeError):
            left[0].features['signal'] = 99

    def test_timezone_normalization_duplicate_times_and_availability_validation(self):
        self.assertEqual(timestamp(T1), timestamp('2020-01-01T05:30:00+05:30'))
        with self.assertRaises(ValueError):
            timestamp('2020-01-01T00:00:00')
        for change in ['duplicate', 'same_outcome', 'early_outcome', 'naive']:
            rows = copy.deepcopy(self.rows)
            if change == 'duplicate':
                rows[1]['timestamp'] = '2020-01-01T05:30:00+05:30'
            elif change == 'same_outcome':
                rows[0]['outcome_timestamp'] = T1
            elif change == 'early_outcome':
                rows[1]['outcome_timestamp'] = T1
            else:
                rows[0]['timestamp'] = '2020-01-01'
            with self.subTest(change=change), self.assertRaises(ValueError):
                DataIngestionEngine().load(self.write(rows), feature_columns=['signal'])

    def test_invalid_and_ambiguous_feeds_are_rejected_before_execution(self):
        for rows in [[], {}, [None], [{'timestamp': T1}], [{**self.rows[0], 'signal': float('nan')}],
                     [{**self.rows[0], 'signal': {'future':'secret'}}]]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                DataIngestionEngine().load(self.write(rows), feature_columns=['signal'])
        self.source.write_text('[{"timestamp":"a","timestamp":"b"}]')
        with self.assertRaises(ValueError):
            DataIngestionEngine().load(self.source, feature_columns=['signal'])
        with self.assertRaises(ValueError):
            DataIngestionEngine().load(FIXTURE, feature_columns=['actual'])
        path = self.root / 'bad.csv'
        path.write_text('timestamp,timestamp\na,b\n')
        with self.assertRaises(ValueError):
            DataIngestionEngine().load(path, feature_columns=['signal'])

    def test_custom_columns_and_unselected_future_metadata(self):
        path = self.write([{'t':T1,'s':7,'y':9,'ready':T2,'future_file':'SECRET','future_date':T4}])
        record, = DataIngestionEngine().load(path, feature_columns=['s'], timestamp_column='t',
                                           outcome_column='y', outcome_timestamp_column='ready')
        self.assertEqual(dict(record.features), {'s':7})
        self.assertNotIn('SECRET', repr(record))

    def test_paths_and_size_budgets(self):
        with self.assertRaises(ValueError):
            DataIngestionEngine().load('/tmp/foreign-feed.json', feature_columns=['signal'])
        with patch('core.ingestion.MAX_FEED_BYTES', 8), self.assertRaises(ValueError):
            DataIngestionEngine().load(self.source, feature_columns=['signal'])
        with patch('core.ingestion.MAX_ROWS', 2), self.assertRaises(ValueError):
            DataIngestionEngine().load(self.source, feature_columns=['signal'])


class GraphTests(ProjectFixtures, unittest.TestCase):
    def test_as_of_snapshot_filters_late_revisions_and_tombstones(self):
        graph = self.graph()
        graph.upsert_node('a', {'signal':1}, observed_at=T1, available_at=T1)
        graph.upsert_node('a', {'signal':999}, observed_at=T1, available_at=T3)
        graph.upsert_node('b', {}, observed_at=T2, available_at=T2)
        graph.upsert_edge('ab','a','b','related', observed_at=T2, available_at=T2)
        graph.delete('b', observed_at=T3, available_at=T3)
        self.assertEqual(graph.snapshot(T2)['nodes'][0]['properties']['signal'], 1)
        self.assertEqual(len(graph.snapshot(T2)['edges']), 1)
        self.assertEqual(graph.snapshot(T3)['nodes'], [{'id':'a','properties':{'signal':999}}])
        self.assertEqual(graph.snapshot(T3)['edges'], [])

    def test_fork_and_temporal_rollback_leave_persistent_graph_intact(self):
        graph = self.graph()
        graph.upsert_node('a', {'signal':1}, observed_at=T1, available_at=T1)
        graph.upsert_node('a', {'signal':9}, observed_at=T3, available_at=T3)
        before = graph.snapshot(T4)
        with graph.fork() as branch:
            branch.rollback_to(T2)
            self.assertEqual(branch.snapshot(T4)['nodes'][0]['properties']['signal'], 1)
        self.assertEqual(graph.snapshot(T4), before)
        with self.assertRaises(ValueError):
            graph.rollback_to(T2)
        with graph.fork(T2) as branch:
            self.assertEqual(branch.snapshot(T4)['nodes'][0]['properties']['signal'], 1)

    def test_nested_savepoints_roll_back_on_success_and_exception(self):
        graph = self.graph()
        original = graph.snapshot(T4)
        with graph.savepoint():
            graph.upsert_node('a', {}, observed_at=T1, available_at=T1)
            with self.assertRaises(RuntimeError), graph.savepoint():
                graph.upsert_node('b', {}, observed_at=T1, available_at=T1)
                raise RuntimeError('abort')
            self.assertEqual([node['id'] for node in graph.snapshot(T4)['nodes']], ['a'])
            with self.assertRaises(ValueError):
                graph.fork()
        self.assertEqual(graph.snapshot(T4), original)

    def test_conflicting_versions_and_other_databases_are_not_overwritten(self):
        graph = self.graph()
        graph.upsert_node('a', {}, observed_at=T1, available_at=T1)
        graph.upsert_node('a', {}, observed_at=T1, available_at=T1)
        with self.assertRaises(ValueError):
            graph.upsert_node('a', {'different':True}, observed_at=T1, available_at=T1)
        path = self.root / 'unrelated.db'
        with sqlite3.connect(path) as conn:
            conn.execute('CREATE TABLE saved_messages (content TEXT)')
        conn.close()
        with self.assertRaises(ValueError):
            GraphMemory(path)
        with sqlite3.connect(path) as conn:
            self.assertEqual(conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(),
                             [('saved_messages',)])
        conn.close()

    def test_snapshot_copies_do_not_mutate_graph_and_limits_ignore_future_nodes(self):
        graph = self.graph()
        graph.upsert_node('a', {'signal':1}, observed_at=T1, available_at=T1)
        graph.upsert_node('future', {'signal':999}, observed_at=T3, available_at=T3)
        snapshot = graph.snapshot(T1, limit=1)
        snapshot['nodes'][0]['properties']['signal'] = 777
        self.assertEqual(graph.snapshot(T1, limit=1)['nodes'][0]['properties']['signal'], 1)

    def test_retained_ticks_are_ram_only_and_failed_ticks_roll_back(self):
        graph = self.graph()
        with self.assertRaises(ValueError), graph.savepoint(commit=True):
            self.fail('Must not commit speculative ticks to disk')
        with graph.fork() as branch:
            with branch.savepoint(commit=True):
                branch.upsert_node('a', {'signal':1}, observed_at=T1, available_at=T1)
            with self.assertRaises(RuntimeError), branch.savepoint(commit=True):
                branch.upsert_node('b', {'signal':2}, observed_at=T2, available_at=T2)
                raise RuntimeError('failed tick')
            self.assertEqual([n['id'] for n in branch.snapshot(T4)['nodes']], ['a'])
        self.assertEqual(graph.snapshot(T4)['nodes'], [])


class ReplayTests(ProjectFixtures, unittest.IsolatedAsyncioTestCase):
    async def run_engine(self, engine=None, **kwargs):
        engine = engine or ReplayEngine(agents=[AgentSpec()])
        engine.telemetry_path = getattr(self, 'telemetry_socket', None)
        return await engine.run(self.source,
            feature_columns=['signal'], signal_field='signal', report_dir=self.reports, **kwargs)

    async def test_actual_predictions_metrics_reports_and_graph_rollback(self):
        graph = self.graph()
        graph.upsert_node('seed', {'signal':3}, observed_at=T1, available_at=T1)
        before = graph.path.read_bytes()
        result = await self.run_engine(ReplayEngine(agents=[AgentSpec()], graph=graph))
        report = result['report']
        self.assertEqual([tick['consensus']['prediction'] for tick in report['ticks']], [10,12,9])
        self.assertEqual(report['metrics']['mae'], 11/3)
        self.assertAlmostEqual(report['metrics']['rmse'], math.sqrt(49/3))
        self.assertEqual(report['metrics']['coverage'], 1)
        self.assertEqual(graph.path.read_bytes(), before)
        self.assertEqual(json.loads(Path(result['json_path']).read_text()), report)
        self.assertIn('| Decision (UTC)', Path(result['markdown_path']).read_text())
        self.assertTrue(Path(result['json_path']).is_relative_to(backtest.REPORT_ROOT))

    async def test_256_agents_are_scheduled_scored_and_deterministic(self):
        engine = ReplayEngine(seed=17)
        engine.inject_counterfactual({'features': {'signal':30}}, 1)
        first = await self.run_engine(engine)
        second = await self.run_engine(engine)
        self.assertEqual(first, second)
        self.assertEqual(first['report']['agent_count'], 256)
        self.assertTrue(all(len(tick['forecasts']) == 256 for tick in first['report']['ticks']))
        self.assertTrue(all(tick['consensus']['valid_agents'] == 256 for tick in first['report']['ticks']))
        self.assertTrue(all(len(tick['forecasts']) == 256 for tick in first['report']['branches'][0]['ticks']))

    async def test_future_targets_rows_paths_and_graph_versions_cannot_leak(self):
        graph = self.graph()
        graph.upsert_node('known', {'signal':7}, observed_at=T1, available_at=T1)
        graph.upsert_node('known', {'signal':999}, observed_at=T1, available_at=T3)
        engine = ReplayEngine(agents=[AgentSpec('graph', graph_node='known')], graph=graph)
        views = []
        execute = engine._execute_batch
        async def inspect(view, agents):
            views.append(copy.deepcopy(view))
            return await execute(view, agents)
        self.rows[0]['future_file'] = 'SECRET_FUTURE_FILE'
        self.write(self.rows)
        with patch.object(engine, '_execute_batch', side_effect=inspect):
            first = await self.run_engine(engine)
        self.assertEqual([tick['consensus']['prediction'] for tick in first['report']['ticks']], [7,7,999])
        self.assertNotIn('actual', canonical(views[0]))
        self.assertNotIn('outcome_timestamp', canonical(views))
        self.assertNotIn('SECRET_FUTURE_FILE', canonical(views))
        self.assertNotIn(str(self.source), canonical(views))
        self.assertNotIn('999', canonical(views[1]))
        self.assertIn('"actual":12', canonical(views[1]))  # Only a matured prior target.
        for view in views:
            self.assertTrue(all(row['timestamp'] <= view['timestamp'] for row in view['history']))
            self.assertEqual(view['graph']['as_of'], view['timestamp'])
        # Mutating later features and unreleased targets cannot affect earlier views/seeds.
        self.rows[2]['signal'] = 500
        self.rows[2]['actual'] = 888
        self.write(self.rows)
        second = await self.run_engine(engine)
        for left, right in zip(first['report']['ticks'][:2], second['report']['ticks'][:2]):
            self.assertEqual(left['context_sha256'], right['context_sha256'])
            self.assertEqual(left['forecasts'], right['forecasts'])

    async def test_current_target_changes_only_scoring_until_it_matures(self):
        engine = ReplayEngine(agent_count=3, seed=5)
        first = await self.run_engine(engine)
        self.rows[0]['actual'] = -100
        self.write(self.rows)
        second = await self.run_engine(engine)
        self.assertEqual(first['report']['ticks'][0]['context_sha256'], second['report']['ticks'][0]['context_sha256'])
        self.assertEqual(first['report']['ticks'][0]['forecasts'], second['report']['ticks'][0]['forecasts'])
        self.assertNotEqual(first['report']['metrics'], second['report']['metrics'])

    async def test_source_graph_is_frozen_even_if_live_updates_arrive(self):
        graph = self.graph()
        engine = ReplayEngine(agents=[AgentSpec()], graph=graph)
        execute = engine._execute_batch
        seen = []
        async def update(view, agents):
            seen.append(canonical(view))
            graph.upsert_node('late-live-write', {'value':'not in this run'}, observed_at=T1, available_at=T1)
            return await execute(view, agents)
        with patch.object(engine, '_execute_batch', side_effect=update):
            await self.run_engine(engine)
        self.assertTrue(all('late-live-write' not in view for view in seen))
        self.assertIn('late-live-write', canonical(graph.snapshot(T4)))

    async def test_classification_scoring_and_safe_markdown(self):
        for row, label, actual in zip(self.rows, ['up','down','<script>'], ['up','up','<script>']):
            row.update(signal=label, actual=actual)
        self.write(self.rows)
        result = await self.run_engine(ReplayEngine(agents=[AgentSpec()], mode='classification'))
        metrics = result['report']['metrics']
        self.assertEqual(metrics['accuracy'], 2/3)
        self.assertAlmostEqual(metrics['brier_score'], 2/3)
        markdown = Path(result['markdown_path']).read_text()
        self.assertNotIn('<script>', markdown)
        self.assertIn('&lt;script&gt;', markdown)

    async def test_missing_targets_and_zero_confidence_are_not_counted_as_correct(self):
        self.rows[0]['actual'] = None
        self.write(self.rows)
        result = await self.run_engine(ReplayEngine(agents=[AgentSpec(confidence=0)]))
        metrics = result['report']['metrics']
        self.assertEqual(metrics['labeled_ticks'], 2)
        self.assertEqual(metrics['coverage'], 0)
        self.assertIsNone(metrics['mae'])
        self.assertTrue(all(tick['error'] is None for tick in result['report']['ticks']))

    async def test_failed_or_malformed_worker_publishes_no_report(self):
        for receipt in [{'stdout':'[1]','stderr':'','exit_code':0,'timed_out':False},
                        {'stdout':'','stderr':'','exit_code':-9,'timed_out':True,'error':'timeout'}]:
            with patch.object(SandboxManager, 'execute_python', AsyncMock(return_value=receipt)), \
                    self.assertRaises(ReplayExecutionError):
                await self.run_engine()
            self.assertEqual(list(self.reports.iterdir()), [])

    async def test_cancellation_kills_reaps_and_rolls_back_without_reports(self):
        graph = self.graph()
        before = graph.path.read_bytes()
        ready, owned = asyncio.Event(), []
        original_spawn = processes.Popen
        original_execute = SandboxManager.execute_python
        def spawn(*args, **kwargs):
            child = original_spawn(*args, **kwargs)
            self.assertTrue(Path(kwargs['cwd']).is_relative_to(PROJECT_ROOT))
            owned.append(child)
            ready.set()
            return child
        async def slow(manager, code, **kwargs):
            return await original_execute(manager, 'import time; time.sleep(20)', **kwargs)
        with patch.object(processes, 'Popen', side_effect=spawn), \
                patch.object(SandboxManager, 'execute_python', slow):
            task = asyncio.create_task(self.run_engine(ReplayEngine(agents=[AgentSpec()], graph=graph)))
            await asyncio.wait_for(ready.wait(), 3)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(list(self.reports.iterdir()), [])
        self.assertEqual(graph.path.read_bytes(), before)
        for child in owned:
            with self.assertRaises(ChildProcessError):
                os.waitpid(child.pid, os.WNOHANG)
            self.assertNotIn(child, processes.CHILD_PROCESSES)
            self.assertFalse(Path(child.args[-1]).parent.exists())

    async def test_deadlines_and_pre_cancel_abort_without_outputs(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.run_engine(cancelled=lambda: True)
        engine = ReplayEngine(agents=[AgentSpec()], run_timeout=.03)
        async def stuck(*args):
            await asyncio.Event().wait()
        with patch.object(engine, '_execute_batch', side_effect=stuck), self.assertRaises(ReplayExecutionError):
            await self.run_engine(engine)
        self.assertEqual(list(self.reports.iterdir()), [])

    async def test_context_budget_and_path_rejections_do_not_start_workers(self):
        with patch.object(SandboxManager, 'execute_python', AsyncMock()) as execute:
            with patch.object(backtest, 'MAX_CONTEXT_BYTES', 4), self.assertRaises(ReplayExecutionError):
                await self.run_engine()
            with self.assertRaises(ValueError):
                await ReplayEngine().run(self.source, feature_columns=['signal'], signal_field='signal',
                                         report_dir='/tmp/reports')
            with self.assertRaises(ValueError):
                await ReplayEngine().run(self.source, feature_columns=['signal'], signal_field='actual')
            execute.assert_not_called()

    async def test_explicit_future_timestamp_in_features_or_graph_is_rejected(self):
        graph = self.graph()
        graph.upsert_node('unsafe', {'nested':{'future_timestamp':T4}}, observed_at=T1, available_at=T1)
        with patch.object(SandboxManager, 'execute_python', AsyncMock()) as execute:
            with self.assertRaises(ReplayExecutionError):
                await self.run_engine(ReplayEngine(agents=[AgentSpec()], graph=graph))
            execute.assert_not_called()
        self.rows[0]['next_date'] = T4
        for row in self.rows[1:]:
            row['next_date'] = T1
        self.write(self.rows)
        with self.assertRaises(ReplayExecutionError):
            await ReplayEngine().run(self.source, feature_columns=['signal','next_date'],
                                     signal_field='signal', report_dir=self.reports)

    async def test_report_tampering_and_symlink_redirection_are_rejected(self):
        result = await self.run_engine()
        report = Path(result['json_path'])
        report.write_text('{}')
        with self.assertRaises(ValueError):
            backtest.write_report(result['report'], self.reports)
        redirect = self.reports / 'redirect'
        redirect.symlink_to('/tmp', target_is_directory=True)
        with self.assertRaises(ValueError):
            backtest.write_report(result['report'], redirect)

    async def test_nexus_branches_preserve_prefix_and_baseline_without_training_scenarios(self):
        graph = self.graph()
        graph.upsert_node('known', {'signal':7}, observed_at=T1, available_at=T1)
        before = graph.path.read_bytes()
        engine = ReplayEngine(agents=[AgentSpec('trend', window=3)], graph=graph)
        identity = engine.inject_counterfactual({'features': {'signal':30}}, 1)
        self.assertEqual(identity, engine.inject_counterfactual({'features': {'signal':30}}, 1))
        first = await self.run_engine(engine)
        report = first['report']
        branch, = report['branches']
        self.assertEqual(branch['ticks'][0], report['ticks'][0])
        self.assertNotEqual(branch['ticks'][1]['consensus'], report['ticks'][1]['consensus'])
        self.assertNotEqual(branch['ticks'][2]['consensus'], report['ticks'][2]['consensus'])
        self.assertEqual(graph.path.read_bytes(), before)
        baseline = await self.run_engine(ReplayEngine(agents=engine.agents, graph=graph))
        self.assertEqual(report['ticks'], baseline['report']['ticks'])
        self.assertEqual(report['evolution'], baseline['report']['evolution'])
        self.assertEqual(first, await self.run_engine(engine))
        with closing(sqlite3.connect(engine.credibility_path)) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM agent_evidence').fetchone()[0], 3)

    async def test_live_injection_branches_at_next_tick_and_rejects_the_started_tick(self):
        engine = ReplayEngine(agents=[AgentSpec('trend', 3)])
        execute = engine._execute_batch
        seen = []
        async def inject(view, agents):
            seen.append(copy.deepcopy(view))
            if len(seen) == 1:
                with self.assertRaises(ValueError):
                    engine.inject_counterfactual({'features': {'signal':50}}, 0)
                engine.inject_counterfactual({'features': {'signal':50}}, T2)
            return await execute(view, agents)
        with patch.object(engine, '_execute_batch', side_effect=inject):
            result = await self.run_engine(engine)
        self.assertEqual(len(result['report']['branches']), 1)
        # A post-fork historical target must not masquerade as a scenario observation.
        branch_view = seen[-1]
        self.assertNotIn('replay:outcome:' + timestamp(T2)[0], canonical(branch_view))
        self.assertIn('replay:outcome:' + timestamp(T1)[0], canonical(branch_view))

    async def test_invalid_or_future_counterfactuals_never_reach_workers(self):
        for event, tick in [({'actual':99}, 1), ({'features': {'signal':99}}, -1),
                            ({'features': {'signal': {'path':'future'}}}, 1)]:
            with self.assertRaises(ValueError):
                ReplayEngine().inject_counterfactual(event, tick)
        for event, tick in [({'features': {'other':99}}, 1),
                            ({'graph_nodes':[{'id':'x','properties':{'future':T4}}]}, 1),
                            ({'features': {'signal':99}}, 99)]:
            engine = ReplayEngine(agents=[AgentSpec()])
            engine.inject_counterfactual(event, tick)
            with patch.object(engine, '_execute_batch', AsyncMock()) as execute:
                with self.assertRaises((ValueError, ReplayExecutionError)):
                    await self.run_engine(engine)
                execute.assert_not_called()

    async def test_future_trained_scores_never_weight_earlier_replay_and_reruns_deduplicate(self):
        for row in self.rows:
            row['actual'] = 1
        self.write(self.rows)
        graph = self.graph()
        for name, signal in [('good',1), ('bad',100)]:
            graph.upsert_node(name, {'signal':signal}, observed_at=T1, available_at=T1)
        agents = [AgentSpec('graph', graph_node='good'), AgentSpec('graph', graph_node='bad')]
        engine = ReplayEngine(agents=agents, graph=graph)
        first = await self.run_engine(engine)
        self.assertEqual(first['report']['consensus_weights'], [.5,.5])
        self.assertEqual([a['change'] for a in first['report']['evolution']], ['promoted','demoted'])
        self.assertEqual(first, await self.run_engine(engine))
        with closing(sqlite3.connect(engine.credibility_path)) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM agent_evidence').fetchone()[0], 6)
            scores = sorted(row[0] for row in conn.execute('SELECT agent_credibility_score FROM agent_credibility'))
            self.assertLess(scores[0], .5)
            self.assertGreater(scores[1], .5)
        # A later evaluation can use earlier matured training outcomes.
        for i, row in enumerate(self.rows):
            row['timestamp'] = f'2020-01-{5+i:02}T00:00:00Z'
            row['outcome_timestamp'] = f'2020-01-{6+i:02}T00:00:00Z'
        self.write(self.rows)
        later = await self.run_engine(engine)
        good, bad = later['report']['consensus_weights']
        self.assertGreater(good, bad)
        self.assertLess(later['report']['ticks'][0]['consensus']['prediction'], 50.5)

    async def test_backtest_evidence_is_never_promoted_into_live_reliability(self):
        graph = self.graph()
        for name, signal in [('good', 1), ('bad', 100)]:
            graph.upsert_node(name, {'signal': signal}, observed_at=T1, available_at=T1)
        engine = ReplayEngine(agents=[AgentSpec('graph', graph_node='good'), AgentSpec('graph', graph_node='bad')], graph=graph)
        calls = []

        def refuse(*args, **kwargs):
            calls.append(args)
            raise AssertionError('a backtest must not touch live resolved evidence')
        with patch.object(CredibilityStore, 'record_resolution', refuse):
            await self.run_engine(engine)
            await self.run_engine(engine)
        self.assertEqual(calls, [])
        with closing(sqlite3.connect(engine.credibility_path)) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM agent_evidence').fetchone()[0], 6)   # the legacy score learned
            self.assertEqual(conn.execute('SELECT count(*) FROM live_resolutions').fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT count(*) FROM live_evidence').fetchone()[0], 0)
        store = CredibilityStore.open_readonly(engine.credibility_path)
        try:
            members = [row[0] for row in store.connection.execute('SELECT DISTINCT pack_digest FROM pack_personas')] or ['0' * 64]
            far_future = 2 ** 60
            for digest in members:
                multipliers, info = store.live_multipliers(digest, ['good', 'bad'], far_future, 'unknown')
                self.assertEqual((multipliers, info['basis']), ({}, 'neutral'))   # multipliers stay neutral 1.0
        finally:
            store.close()

    async def test_failed_report_rolls_back_credibility_evidence(self):
        engine = ReplayEngine(agents=[AgentSpec()])
        with patch.object(backtest, 'write_report', side_effect=OSError('disk unavailable')):
            with self.assertRaises(OSError):
                await self.run_engine(engine)
        with closing(sqlite3.connect(engine.credibility_path)) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM agent_evidence').fetchone()[0], 0)
        self.assertEqual(list(self.reports.iterdir()), [])

    async def test_real_unix_stream_matures_metrics_and_never_dispatches_chat(self):
        handler, captured = Mock(), []
        # Keep the path short enough for macOS sockaddr_un, and inside the project.
        self.telemetry_socket = self.root / 'r.sock'
        server = ipc.TextIpcServer(handler, self.telemetry_socket, session_handler=handler)
        server.start()
        self.addCleanup(server.stop)
        original = replay_telemetry.publish
        def capture(state):
            captured.append(copy.deepcopy(state))
            original(state)
        engine = ReplayEngine(agents=[AgentSpec()])
        engine.inject_counterfactual({'features': {'signal':30}}, 1)
        with patch.object(replay_telemetry, 'publish', side_effect=capture):
            result = await self.run_engine(engine)
        self.assertEqual(result['telemetry']['failed'], 0)
        self.assertEqual(result['telemetry']['delivered'], len(captured))
        self.assertEqual(captured[-1]['state'], 'complete')
        for state in captured:
            if state['state'] == 'predicted':
                self.assertIsNone(state['actual'])
                self.assertIsNone(state['divergence_delta'])
            elif state['state'] == 'scored':
                row = next(row for row in self.rows if timestamp(row['timestamp'])[0] == state['decision_timestamp'])
                self.assertGreaterEqual(timestamp(state['timestamp'])[1], timestamp(row['outcome_timestamp'])[1])
                self.assertEqual(state['divergence_delta'], state['predicted'] - state['actual'])
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(2)
            client.connect(str(self.telemetry_socket))
            client.sendall(b'{"operation":"replay_snapshot"}\n')
            self.assertEqual(json.loads(client.recv(4096)), captured[-1])
        handler.assert_not_called()

    async def test_unavailable_telemetry_does_not_change_reports(self):
        first = await self.run_engine()
        self.telemetry_socket = self.root / 'absent.sock'
        second = await self.run_engine()
        self.assertEqual(first['report'], second['report'])
        self.assertEqual(second['telemetry'], {'delivered':0, 'failed':1})

    async def test_parallel_nexus_graphs_do_not_contaminate_each_other(self):
        graph = self.graph()
        graph.upsert_node('indicator', {'signal':1}, observed_at=T1, available_at=T1)
        engine = ReplayEngine(agents=[AgentSpec('graph', graph_node='indicator')], graph=graph)
        for value in (30, -50):
            engine.inject_counterfactual({'graph_nodes':[{'id':'indicator','properties':{'signal':value}}]}, 1)
        result = await self.run_engine(engine)
        self.assertEqual([t['consensus']['prediction'] for t in result['report']['ticks']], [1,1,1])
        self.assertEqual([[t['consensus']['prediction'] for t in branch['ticks']]
                          for branch in result['report']['branches']], [[1,30,30],[1,-50,-50]])
        self.assertEqual(graph.snapshot(T4)['nodes'][0]['properties']['signal'], 1)


class ReplayTransportTests(unittest.IsolatedAsyncioTestCase):
    def test_metrics_expire_and_cannot_carry_unbounded_or_future_context(self):
        state = dict(run_id='a'*32, sequence=0, timeline='baseline', state='scored', timestamp=T2,
                     decision_timestamp=T1, agent_count=256, predicted=12, actual=10,
                     divergence_delta=2, drift=.2)
        replay_telemetry.publish(state)
        copy_of_state = replay_telemetry.snapshot()
        copy_of_state['actual'] = 999
        self.assertEqual(replay_telemetry.snapshot()['actual'], 10)
        for change in [dict(feed_path='/secret'), dict(drift=float('nan')),
                       dict(decision_timestamp=T3), dict(agent_count=257)]:
            with self.assertRaises(ValueError):
                replay_telemetry.publish(dict(state, **change))
        with patch.object(replay_telemetry.time, 'monotonic', return_value=10**12):
            self.assertEqual(replay_telemetry.snapshot(), {'state':'idle'})

    async def test_replay_sse_uses_authenticated_route_and_bounded_socket(self):
        from app import web_ui
        from fastapi.testclient import TestClient
        client = TestClient(web_ui.app, base_url='http://127.0.0.1')
        self.assertEqual(client.get('/api/replay').status_code, 403)
        request = Mock(is_disconnected=AsyncMock(side_effect=[False, True]))
        reader = AsyncMock()
        reader.read.side_effect = [b'{"state":"idle"}', b'']
        writer = Mock(drain=AsyncMock(), wait_closed=AsyncMock())
        with patch.object(asyncio, 'open_unix_connection', AsyncMock(return_value=(reader, writer))):
            response = await web_ui.replay_events(request)
            self.assertEqual([chunk async for chunk in response.body_iterator], ['data: {"state": "idle"}\n\n'])
        self.assertEqual(json.loads(writer.write.call_args.args[0]), {'operation':'replay_snapshot'})
        writer.close.assert_called_once()


class ScoringTests(unittest.TestCase):
    def test_regression_weighting_confidence_and_divergence(self):
        result = consensus([[1,.25],[3,.75],[None,0]], 'regression')
        self.assertEqual(result['prediction'], 2.5)
        self.assertAlmostEqual(result['divergence'], math.sqrt(.75))
        self.assertEqual(result['agent_confidence'], .5)
        self.assertAlmostEqual(result['consensus_confidence'], 1/3)

    def test_classification_ties_are_stable_and_disagreement_is_explicit(self):
        result = consensus([['b',.5],['a',.5]], 'classification')
        self.assertEqual(result['prediction'], 'a')
        self.assertEqual(result['divergence'], .5)
        self.assertEqual(result['consensus_confidence'], .25)
        metrics = score_ticks([{'actual':'b','consensus':result}], 'classification')
        self.assertEqual(metrics['accuracy'], 0)
        self.assertEqual(metrics['brier_score'], .5)

    def test_invalid_configuration_cannot_disable_limits(self):
        for options in [{'agent_count':257}, {'seed':-1}, {'history_limit':0}, {'tick_timeout':float('nan')},
                        {'run_timeout':float('inf')}, {'agents':[AgentSpec(confidence=2)]},
                        {'agents':[AgentSpec('unknown')]}, {'mode':'invalid'}]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                ReplayEngine(**options)
