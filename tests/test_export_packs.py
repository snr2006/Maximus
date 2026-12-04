"""Industry pack and export contracts; no live models, audio or external writes."""

import asyncio
import copy
from dataclasses import FrozenInstanceError
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from core import backtest, swarm_packs
from core.backtest import ReplayEngine
from core.ingestion import PROJECT_ROOT
from core.replay_agents import predict_batch
from core.swarm import SwarmOrchestrator
from utils import export
from utils.sandbox import SandboxManager

T1, T2, T3 = (f'2020-01-0{day}T00:00:00Z' for day in (1, 2, 3))


from tests import isolation


def setUpModule():
    isolation.module_setup('exportpacks')


def tearDownModule():
    isolation.module_teardown('exportpacks')


def replay_result():
    ticks = []
    for now, available, predicted, actual in [(T1,T2,10,12), (T2,T3,12,9)]:
        consensus = backtest.consensus([[predicted,.5],[predicted,.5]], 'regression')
        ticks.append(dict(timestamp=now, outcome_timestamp=available, consensus=consensus,
                          actual=actual, error=predicted-actual))
    return dict(schema_version=2, mode='regression', agent_count=2, ticks=ticks,
                metrics=backtest.score_ticks(ticks, 'regression'), branches=[], evolution=[],
                dataset_sha256='a'*64, predictor_sha256='b'*64, graph_sha256='c'*64, credibility_as_of=T1)


class LocalFixtures:
    def setUp(self):
        root = PROJECT_ROOT / 'build' / 'export-pack-tests'
        root.mkdir(parents=True, exist_ok=True)
        export.EXPORT_ROOT.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=root)
        outputs = tempfile.TemporaryDirectory(prefix='test-', dir=export.EXPORT_ROOT)
        self.addCleanup(temporary.cleanup)
        self.addCleanup(outputs.cleanup)
        self.root, self.outputs = Path(temporary.name), Path(outputs.name)

    def custom_pack(self, payload=None):
        payload = payload or json.loads((swarm_packs.PACK_ROOT / 'finance_pack.json').read_text())
        folder = self.root / 'personas'
        folder.mkdir(exist_ok=True)
        path = folder / 'finance_pack.json'
        path.write_text(json.dumps(payload))
        return folder, path


class PackTests(LocalFixtures, unittest.TestCase):
    def test_all_packs_have_256_distinct_immutable_personas_and_required_roles(self):
        expected = {'finance': {'Quant','Risk Manager','Macro Economist','Compliance Analyst'},
                    'defense': {'Red Teamer','Threat Intelligence Analyst','Geopolitical Analyst'},
                    'supply_chain': {'Logistics Analyst','Climate Risk Analyst','Procurement Analyst'}}
        for name, roles in expected.items():
            pack = SwarmOrchestrator.load_pack(name)
            self.assertEqual(len(pack.agents), 256)
            self.assertEqual(len({a.id for a in pack.agents}), 256)
            self.assertEqual(set(pack.metadata()['roles']), roles)
            self.assertEqual(sum(pack.metadata()['roles'].values()), 256)
            self.assertEqual(pack, SwarmOrchestrator.load_pack(name + '_pack.json'))
            self.assertEqual(pack, SwarmOrchestrator.load_pack(swarm_packs.PACK_ROOT / (name + '_pack.json')))
            with self.assertRaises(FrozenInstanceError):
                pack.agents[0].focus = 'changed'
            metadata = pack.metadata()
            metadata['roles'].clear()
            self.assertEqual(set(pack.metadata()['roles']), roles)

    def test_dynamic_reload_preserves_previous_configuration_snapshot(self):
        folder, path = self.custom_pack()
        with patch.object(swarm_packs, 'PACK_ROOT', folder):
            before = SwarmOrchestrator.load_pack('finance')
            payload = json.loads(path.read_text())
            payload['agents'][0]['focus'] = 'Updated operating assumptions'
            path.write_text(json.dumps(payload))
            after = SwarmOrchestrator.load_pack('finance')
        self.assertNotEqual(before.sha256, after.sha256)
        self.assertNotEqual(before.agents[0].focus, after.agents[0].focus)

    def test_invalid_counts_duplicate_ids_roles_and_predictors_are_rejected(self):
        original = json.loads((swarm_packs.PACK_ROOT / 'finance_pack.json').read_text())
        for change in ('count','id','role','code','window','confidence','unknown_field','schema'):
            payload = copy.deepcopy(original)
            if change == 'count': payload['agents'].pop()
            elif change == 'id': payload['agents'][1]['id'] = payload['agents'][0]['id']
            elif change == 'role': payload['agents'][0]['role'] = 'unknown'
            elif change == 'code': payload['agents'][0]['replay']['regression_strategy'] = 'execute_python'
            elif change == 'window': payload['agents'][0]['replay']['window'] = 129
            elif change == 'confidence': payload['agents'][0]['replay']['confidence'] = float('nan')
            elif change == 'unknown_field': payload['agents'][0]['command'] = 'open a tool'
            else: payload['schema_version'] = True
            folder, _ = self.custom_pack(payload)
            with self.subTest(change=change), patch.object(swarm_packs, 'PACK_ROOT', folder):
                with self.assertRaises(ValueError): SwarmOrchestrator.load_pack('finance')

    def test_pack_paths_symlinks_duplicate_keys_and_byte_limits(self):
        for name in ('unknown','../../secrets.json','/tmp/finance_pack.json'):
            with self.assertRaises(ValueError): SwarmOrchestrator.load_pack(name)
        folder, path = self.custom_pack()
        with patch.object(swarm_packs, 'PACK_ROOT', folder):
            with patch.object(swarm_packs, 'MAX_PACK_BYTES', 4), self.assertRaises(ValueError):
                SwarmOrchestrator.load_pack('finance')
            path.write_text('{"id":"finance","id":"defense"}')
            with self.assertRaises(ValueError): SwarmOrchestrator.load_pack('finance')
            path.unlink()
            path.symlink_to(PROJECT_ROOT / 'data/personas/finance_pack.json')
            with self.assertRaises(ValueError): SwarmOrchestrator.load_pack('finance')

    def test_replay_pack_mapping_is_explicit_and_modes_remain_valid(self):
        for mode in ('regression','classification'):
            engine = ReplayEngine(pack='defense', mode=mode)
            self.assertEqual(len(engine.agents), 256)
            self.assertEqual(engine.pack['id'], 'defense')
            self.assertEqual(engine.agents[0].persona, 'defense-red_team-001')
            self.assertTrue(all(a.strategy in (('last','mean','trend') if mode == 'regression' else ('last','majority')) for a in engine.agents))
        with self.assertRaises(ValueError): ReplayEngine(pack='finance', agent_count=12)
        with self.assertRaises(ValueError): ReplayEngine(pack='finance', agents=[backtest.AgentSpec()])


class LivePackTests(LocalFixtures, unittest.IsolatedAsyncioTestCase):
    async def simulate(self, *, private=False):
        active, maximum, contexts = 0, 0, []
        async def worker(task):
            nonlocal active, maximum
            context = json.loads(task.split('Context:\n', 1)[1])
            contexts.append(context)
            active += 1; maximum = max(maximum, active)
            try:
                await asyncio.sleep(0)
                position = 'oppose' if context['role'] == 'Risk Manager' else 'support'
                return json.dumps(dict(position=position, confidence=.5,
                    summary='Review the supplied operating assumptions.', risks=['Validate demand estimates.']))
            finally:
                active -= 1
        result = await SwarmOrchestrator(worker, timeout=5).run_pack('Assess the supplied proposal.', 'finance', incognito=private)
        self.assertEqual(active, 0)
        self.assertLessEqual(maximum, 2)
        self.assertEqual(len(contexts), 256)
        self.assertTrue(all(set(c) == {'brief','persona','role','mandate','focus','pack_guidance'} for c in contexts))
        return result

    async def test_all_personas_execute_with_bounded_concurrency_and_weighted_consensus(self):
        result = await self.simulate()
        self.assertEqual(result['status'], 'complete')
        self.assertEqual(result['completed_agents'], 256)
        self.assertEqual(result['consensus']['position'], 'support')
        self.assertEqual(result['consensus']['winning_share'], .75)
        self.assertEqual(result['consensus']['weighted_votes'], {'support':96.,'oppose':32.,'uncertain':0.})

    async def test_pack_ballots_cannot_dispatch_sandbox_or_host_tools(self):
        worker = AsyncMock(return_value='{"tool":"execute_python","code":"print(123)"}')
        updates = []
        with patch.object(SandboxManager, 'execute_python', AsyncMock()) as execute:
            result = await SwarmOrchestrator(worker).run_pack('A brief', 'defense', on_update=updates.append)
            execute.assert_not_called()
        self.assertEqual(result['completed_agents'], 0)
        self.assertEqual(result['failed_agents'], 256)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(updates[-1]['state'], 'failed')
        self.assertEqual(updates[-1]['completed'], 0)
        self.assertIsNone(result['consensus']['winning_share'])

    async def test_timeout_and_cancellation_drain_every_worker(self):
        active = 0
        async def worker(_):
            nonlocal active
            active += 1
            try: await asyncio.Event().wait()
            finally: active -= 1
        result = await SwarmOrchestrator(worker, timeout=.03).run_pack('A brief', 'supply_chain')
        self.assertEqual(result['status'], 'timed_out')
        self.assertEqual(result['completed_agents'], 0)
        self.assertEqual(active, 0)
        with self.assertRaises(asyncio.CancelledError):
            await SwarmOrchestrator(worker).run_pack('A brief', 'supply_chain', cancelled=lambda: True)
        self.assertEqual(active, 0)

    async def test_export_live_consensus_and_private_export_guard(self):
        result = await self.simulate()
        paths = export.export_report(result, output_dir=self.outputs)
        markdown = Path(paths['md_path']).read_text()
        self.assertIn('75.0%', markdown)
        self.assertIn('No historical outcomes', markdown)
        self.assertIn('Risk Manager', markdown)
        private = copy.deepcopy(result)
        private['incognito'] = True
        before = list(self.outputs.iterdir())
        with self.assertRaises(ValueError): export.export_report(private, output_dir=self.outputs)
        with self.assertRaises(ValueError): export.export_report(result, output_dir=self.outputs, incognito=True)
        self.assertEqual(list(self.outputs.iterdir()), before)

    async def test_inconsistent_consensus_is_not_exported_as_a_fact(self):
        result = await self.simulate()
        result['consensus']['position'] = 'oppose'
        with self.assertRaises(ValueError):
            export.export_report(result, output_dir=self.outputs)
        self.assertEqual(list(self.outputs.iterdir()), [])

    async def test_tied_votes_and_zero_confidence_are_not_presented_as_agreement(self):
        index = 0
        async def worker(_):
            nonlocal index
            index += 1
            return json.dumps(dict(position='support' if index % 2 else 'oppose', confidence=.5,
                                   summary='A limited assessment.', risks=[]))
        result = await SwarmOrchestrator(worker).run_pack('A brief', 'defense')
        self.assertEqual(result['consensus']['position'], 'uncertain')
        self.assertTrue(result['consensus']['tied'])
        self.assertEqual(result['consensus']['winning_share'], .5)
        paths = export.export_report(result, output_dir=self.outputs)
        self.assertIn('Weighted vote tie', Path(paths['md_path']).read_text())
        abstaining = AsyncMock(return_value=json.dumps(dict(position='support', confidence=0,
                                           summary='Insufficient evidence.', risks=[])))
        result = await SwarmOrchestrator(abstaining).run_pack('A brief', 'defense')
        self.assertEqual(result['consensus']['position'], 'uncertain')
        self.assertEqual(result['consensus']['participation'], 0)
        self.assertIsNone(result['consensus']['winning_share'])

    async def test_replay_pack_report_exports_without_sending_pack_text_to_agents(self):
        report_root = self.root / 'reports'
        engine = ReplayEngine(pack='supply_chain', telemetry_path=None, credibility_path=self.root / 'credibility.db')
        async def local_batch(view, agents):
            self.assertNotIn('mandate', json.dumps(view))
            self.assertTrue(all(set(a) == {'strategy','window','confidence','graph_node','persona','seed'} for a in agents))
            return predict_batch(view, agents)
        report_root.mkdir()
        with patch.object(backtest, 'REPORT_ROOT', report_root), patch.object(engine, '_execute_batch', side_effect=local_batch):
            result = await engine.run(PROJECT_ROOT / 'tests/fixtures/backtest_synthetic.json',
                feature_columns=['signal'], signal_field='signal', report_dir=report_root)
        self.assertEqual(result['report']['pack']['id'], 'supply_chain')
        paths = export.export_report(result, output_dir=self.outputs)
        self.assertIn('Supply Chain &amp; Operations', Path(paths['html_path']).read_text())


class ExportTests(LocalFixtures, unittest.TestCase):
    def test_replay_exports_are_deterministic_complete_and_private(self):
        source = replay_result()
        unchanged = copy.deepcopy(source)
        first = export.export_report(source, output_dir=self.outputs, title='Operating Review')
        second = export.export_report(source, output_dir=self.outputs, title='Operating Review')
        self.assertEqual(first, second)
        self.assertEqual(source, unchanged)
        for name in ('md_path','html_path'):
            path = Path(first[name])
            self.assertTrue(path.is_relative_to(export.EXPORT_ROOT))
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertIn('Operating Review', path.read_text())
            self.assertIn('2.5', path.read_text())
        self.assertEqual(len(list(self.outputs.iterdir())), 1)
        self.assertEqual(stat.S_IMODE(Path(first['md_path']).parent.stat().st_mode), 0o700)

    def test_json_path_single_format_and_incognito_envelopes(self):
        source = self.root / 'source.json'
        source.write_text(json.dumps(replay_result()))
        result = export.ExportEngine().export(source, formats='html', output_dir=self.outputs)
        self.assertEqual(set(result), {'html_path'})
        self.assertFalse(Path(result['html_path']).with_suffix('.md').exists())
        with self.assertRaises(ValueError):
            export.export_report({'incognito':True, 'report':replay_result()}, output_dir=self.outputs)

    def test_html_and_markdown_neutralize_untrusted_content(self):
        payload = '<script>alert(1)</script> [open](javascript:bad) ![x](https://bad/x)'
        source = replay_result()
        result = export.export_report(source, title=payload, output_dir=self.outputs)
        html_body, markdown = Path(result['html_path']).read_text(), Path(result['md_path']).read_text()
        self.assertNotIn('<script>', html_body)
        self.assertNotIn('<img', html_body)
        self.assertNotIn('href=', html_body)
        self.assertIn('&lt;script&gt;', html_body)
        self.assertIn('\\[open\\]', markdown)
        self.assertIn('Content-Security-Policy', html_body)
        self.assertIn('@media print', html_body)

    def test_missing_targets_abstentions_and_classification_remain_explicit(self):
        source = replay_result()
        source['ticks'][0]['actual'] = None
        source['ticks'][1]['consensus'] = backtest.consensus([[None,0],[None,0]], 'regression')
        source['metrics'] = backtest.score_ticks(source['ticks'], 'regression')
        result = export.export_report(source, output_dir=self.outputs)
        body = Path(result['md_path']).read_text()
        self.assertIn('Not available', body)
        self.assertIn('0.0%', body)
        source['mode'] = 'classification'
        for tick in source['ticks']:
            tick['actual'] = 'down'
            tick['consensus'] = backtest.consensus([['up',.5],['up',.5]], 'classification')
        source['metrics'] = backtest.score_ticks(source['ticks'], 'classification')
        result = export.export_report(source, output_dir=self.outputs)
        self.assertIn('Scored accuracy', Path(result['md_path']).read_text())

    def test_nexus_comparisons_do_not_claim_counterfactual_truth(self):
        source = replay_result()
        source['branches'] = [dict(timeline='nexus-example', fork_tick=1, metrics={'mae':7})]
        result = export.export_report(source, output_dir=self.outputs)
        self.assertIn('Actual counterfactual outcomes are unknown', Path(result['md_path']).read_text())

    def test_output_paths_tampering_and_symlink_redirection_are_rejected(self):
        for directory in ('/tmp/exports', self.root):
            with self.assertRaises(ValueError): export.export_report(replay_result(), output_dir=directory)
        redirect = self.outputs / 'redirect'
        redirect.symlink_to('/tmp', target_is_directory=True)
        with self.assertRaises(ValueError): export.export_report(replay_result(), output_dir=redirect)
        result = export.export_report(replay_result(), output_dir=self.outputs)
        path = Path(result['md_path'])
        path.write_text('tampered')
        with self.assertRaises(ValueError): export.export_report(replay_result(), output_dir=self.outputs)
        self.assertEqual(path.read_text(), 'tampered')

    def test_malformed_oversized_or_nonfinite_input_publishes_nothing(self):
        for source in ({}, [], {'schema_version':99}, {**replay_result(), 'metrics':{'mae':float('nan')}}):
            with self.assertRaises(ValueError): export.export_report(source, output_dir=self.outputs)
        for formats in ([], ['pdf'], ['md','md']):
            with self.assertRaises(ValueError): export.export_report(replay_result(), output_dir=self.outputs, formats=formats)
        with patch.object(export, 'MAX_INPUT_BYTES', 5), self.assertRaises(ValueError):
            export.export_report(replay_result(), output_dir=self.outputs)
        with patch.object(export, 'MAX_EXPORT_BYTES', 5), self.assertRaises(ValueError):
            export.export_report(replay_result(), output_dir=self.outputs)
        self.assertEqual(list(self.outputs.iterdir()), [])

    def test_failed_second_format_does_not_publish_a_partial_export(self):
        original = export.os.open
        def fail_html(path, *args, **kwargs):
            if str(path).endswith('report.html'):
                raise OSError('disk unavailable')
            return original(path, *args, **kwargs)
        with patch.object(export.os, 'open', side_effect=fail_html), self.assertRaises(OSError):
            export.export_report(replay_result(), output_dir=self.outputs)
        self.assertEqual(list(self.outputs.iterdir()), [])
