import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from core.backtest import LiveReplayLedger
from core.ingestion import PROJECT_ROOT, canonical
from core.swarm import SwarmOrchestrator


from tests import isolation


def setUpModule():
    isolation.module_setup('unified', chat=True)


def tearDownModule():
    isolation.module_teardown('unified')


class LiveSwarmTests(unittest.IsolatedAsyncioTestCase):
    async def test_canonical_record_reopen_reexecute_and_malformed_ballot_weight(self):
        attempts = {}
        async def worker(task):
            who = json.loads(task.split('Context:\n')[1])['persona']
            attempts[who] = attempts.get(who, 0)+1
            if who.endswith('001') and attempts[who] % 2 == 1 or who.endswith('002'):
                return '{"stance":"bogus"}'
            await asyncio.sleep(0)
            return '{"stance":"support","confidence":0.75,"rationale":"Inventory covers the stated shortfall."}'
        operator = SwarmOrchestrator(worker)
        with TemporaryDirectory(dir=PROJECT_ROOT/'build') as temp:
            path = Path(temp)/'ledger.sqlite'
            options = dict(run_seed=402, branch_id='delivery', step_index=2)
            with LiveReplayLedger(path) as ledger:
                first = await operator.run_pack('Assess supply inventory.', 'supply_chain', ledger=ledger, **options)
            self.assertTrue(len(first['replay_id']) == 64)
            ids = [r['id'] for r in first['results']]
            self.assertEqual(ids, sorted(set(ids)))
            self.assertEqual(len({r['input_digest'] for r in first['results']}), 256)
            self.assertEqual(first['metrics']['retries'], sum(n==2 for n in attempts.values()))
            self.assertTrue(all(v <= 2 for v in attempts.values()))
            self.assertGreater(first['metrics']['personas_per_sec'], 0)
            self.assertGreater(first['metrics']['peak_non_llm_rss_mb'], 0)
            self.assertEqual(first['metrics']['quality_pass_rate'], first['completed_agents']/256)
            self.assertTrue(all(r['vote_weight']==0 for r in first['results'] if r.get('error')))
            attempts.clear()
            with LiveReplayLedger(path) as ledger:
                recorded = await operator.run_pack('Assess supply inventory.', 'supply_chain', ledger=ledger,
                                                   replay_mode='recorded', **options)
                self.assertEqual(canonical(recorded), canonical(first))
                self.assertFalse(attempts)
                fresh = await operator.run_pack('Assess supply inventory.', 'supply_chain', ledger=ledger, **options)
                self.assertEqual(fresh['exact_agreement_rate'], 1.)
                with self.assertRaises(LookupError):
                    await operator.run_pack('Other evidence.', 'supply_chain', ledger=ledger, replay_mode='recorded', **options)
                with self.assertRaises(ValueError):
                    await operator.run_pack('Private evidence.', 'supply_chain', ledger=ledger, incognito=True)
                ledger.connection.execute("UPDATE live_traces SET report=replace(report,'Inventory','Changed')")
                with self.assertRaises(ValueError):
                    ledger.baseline(first['request_key'])

    async def test_ollama_payload_seeds_offline_fallback_and_agreement_drift(self):
        operator = SwarmOrchestrator(concurrency=4, timeout=15, adaptive=False)
        payloads, observed = [], set()
        async def local(task, *, ballot_request):
            payloads.append(ballot_request)
            summary = 'Changed outcome.' if len(payloads)==257 else 'Evidence reviewed.'
            return json.dumps(dict(position='uncertain',confidence=.5,summary=summary,risks=[]))
        online = dict(available=True,tags=['qwen2.5:14b'],digests={'qwen2.5:14b':'digest'},loaded=[])
        with LiveReplayLedger() as ledger, patch('core.swarm.local_reason', side_effect=local), patch('models.runtime.runtime_snapshot', return_value=online) as inventory:
            options = dict(ledger=ledger, run_seed=1234)
            first = await operator.run_pack('Assess operating capacity.', 'finance', **options)
            for payload in payloads:
                observed.add(payload['options']['seed'])
                self.assertEqual(payload['options']['temperature'], 0)
                self.assertEqual(payload['options']['top_p'], 1)
                self.assertIn('format', payload)
            self.assertEqual(len(observed), 256)
            second = await operator.run_pack('Assess operating capacity.', 'finance', **options)
            self.assertEqual(second['exact_agreement_rate'], 255/256)
            self.assertNotEqual(second['replay_id'], first['replay_id'])
            self.assertEqual(ledger.verify(second['replay_id']), second)
            inventory.return_value = dict(available=False)
            cached = await operator.run_pack('Assess operating capacity.', 'finance', **options)
            self.assertEqual(cached['results'], first['results'])
            self.assertEqual(cached['replay_source'], 'recorded_offline')
            self.assertIsNone(cached['exact_agreement_rate'])
            self.assertEqual(len(payloads), 512)


class UnifiedWorkflowTests(unittest.TestCase):
    def test_long_synthesis_stream_matches_final_reply_in_bounded_unicode_packets(self):
        from uuid import uuid4
        from core import events
        from core.pipeline import ConversationalPipeline
        text = '🚢 Cargo. ' * 130
        def synthesize(messages, *, tools, on_text):
            on_text(text)
            return {'content': text}
        result = {'pack': {'name': 'Supply chain'}, 'completed_agents': 256, 'results': [],
                  'consensus': {'position': 'support', 'winning_share': .75}, 'incognito': True}
        chunks = []
        session = 'synthetic-' + uuid4().hex
        reply = ConversationalPipeline(synthesis=synthesize)._synthesize(
            'Assess deliveries', result, '', session, chunks.append, lambda: None)
        self.assertEqual(''.join(chunks), reply)
        parts, cursor = [], 0
        while batch := events.snapshot(session, cursor)['events']:
            for event in batch:
                self.assertLess(len(json.dumps(event).encode()), 3072)
                if 'part' in event:
                    self.assertEqual(event['part'], len(parts))
                    parts.append(event['delta'])
            cursor = batch[-1]['id']
        self.assertEqual(''.join(parts), reply)

    def test_pack_routing_and_escaped_ballot_context_budget(self):
        from core.ballots import task
        from core.swarm_packs import load_pack
        from utils.ipc import select_pack
        self.assertIsNone(select_pack('What is the finance pack?'))
        self.assertEqual(select_pack('Could you use the supply-chain pack?'), 'supply_chain')
        self.assertEqual(select_pack('defence pack: forecast inventories'), 'defense')
        self.assertEqual(select_pack('What would happen if ocean freight rose?'), 'supply_chain')
        pack = load_pack('finance')
        brief = 'start' + ('\x00"🚢' * 1000) + 'end'
        payload = task(brief, pack.agents[0], pack.instructions)
        self.assertLess(len(payload.encode('utf-8')), 3000)
        clipped = json.loads(payload.split('Context:\n')[1])['brief']
        self.assertTrue(clipped.startswith('start') and clipped.endswith('end'))

    def test_authenticated_chat_runs_all_stages_and_persists_only_observed_simulation(self):
        from contextlib import ExitStack
        from fastapi.testclient import TestClient
        from core import assistant, events, pipeline
        from core.credibility import CredibilityStore
        from core.graph_memory import GraphMemory
        from memory.graph_context import MemoryManager
        from memory import db
        from app import web_ui
        from utils import ipc
        from models import llm
        llm.clear_cancellation()
        with ExitStack() as resources:
            folder = Path(resources.enter_context(TemporaryDirectory(dir=PROJECT_ROOT/'build')))
            resources.enter_context(patch.object(db, 'DB_PATH', folder/'chat.db'))
            resources.enter_context(patch.object(assistant, 'init_memory_bank'))
            graph = GraphMemory(folder/'graph.db')
            manager = MemoryManager(graph, lexical=lambda q: 'PRIVATE_PERSONAL_MEMORY')
            resources.callback(manager.close)
            manager.enqueue_evidence('warehouse', {'scope':'swarm', 'text':'Inventory covers 80 units; shipment delay at the warehouse'})
            credibility = folder/'credibility.db'
            store = CredibilityStore(credibility)
            pack = SwarmOrchestrator.load_pack('supply_chain')
            agent = pack.agents[0].id
            try:
                with store.record([('known-1','past-agent',1,1.)], pack_members=[('past-agent',pack.sha256,agent)]):
                    self.assertTrue(store.pack_weights(pack.sha256,0) == {})
            finally:
                store.close()
            briefs = []
            async def ballot(task):
                briefs.append(task)
                return '{"stance":"support","confidence":0.75,"rationale":"Supplied capacity covers the shortage."}'
            def synth(messages, *, tools, on_text):
                self.assertIsNone(tools)
                self.assertIn('weighted_share', messages[-1]['content'])
                on_text('Check demand.'); on_text(' Monitor delivery.')
                return {'content':'Check demand. Monitor delivery.'}
            flow = pipeline.ConversationalPipeline(memory=manager,swarm=SwarmOrchestrator(ballot),synthesis=synth,
                                                   ledger_path=folder/'live.db',credibility_path=credibility)
            resources.enter_context(patch.object(pipeline,'ConversationalPipeline',return_value=flow))
            bot = assistant.MaximusAssistant()
            path = folder/'chat.sock'
            server = ipc.TextIpcServer(lambda _: '',path,
                session_handler=lambda text,sid,**opts: bot.process_input(text, session_id=sid, **opts))
            server.start(); resources.callback(server.stop)
            resources.enter_context(patch.object(web_ui,'send_session_command',side_effect=lambda text,sid,**opts:
                                                ipc.send_session_command(text,sid,path,**opts)))
            client = resources.enter_context(TestClient(web_ui.app,base_url='http://127.0.0.1'))
            headers = {'X-Maximus-Token':web_ui.TOKEN}
            sid = client.post('/api/sessions',json={},headers=headers).json()['session_id']
            payload = {'session_id':sid,'command':'Forecast warehouse delivery using the supply chain pack'}
            self.assertEqual(client.post('/api/chat', json=payload).status_code,403)
            reply = client.post('/api/chat',json=payload,headers=headers)
            self.assertEqual(reply.status_code,200,reply.text)
            trace = reply.json()['response'].split('Replay ID ')[1]
            self.assertEqual(len(briefs),256)
            self.assertTrue(all('Inventory covers 80 units' in brief for brief in briefs))
            self.assertTrue(all('PRIVATE_PERSONAL_MEMORY' not in brief for brief in briefs))
            manager.writer.flush()
            with LiveReplayLedger(folder/'live.db') as ledger:
                record = ledger.verify(trace)
                row = next(a for a in record['results'] if a['id']==agent)
                self.assertAlmostEqual(row['credibility_weight'], 2/3)
            as_of = '9999-01-01T00:00:00Z'
            self.assertEqual(graph.lookup('scenario:'+trace,as_of)['valid_ballots'],256)
            self.assertIn('industry:supply_chain',[n['id'] for n in graph.neighborhood(['scenario:'+trace],as_of)['scenario:'+trace]])
            stream = events.snapshot(sid)['events']
            self.assertEqual([s['stage'] for s in stream if s['event']=='stage_update'],['graph_rag','swarm','replay','synthesis'])
            self.assertIn('Monitor delivery.',[s for s in stream if s['event']=='synthesis_delta'][-1]['preview'])
            self.assertEqual(events.snapshot('different-session')['events'],[])
            fingerprint = graph.fingerprint()
            before = (folder/'live.db').read_bytes()
            briefs.clear()
            private = 'incognito-99999999-9999-4999-8999-999999999999'
            reply = client.post('/api/chat',headers=headers,json=dict(session_id=private, command=payload['command'],
                                                                      incognito=True,history=[]))
            self.assertEqual(reply.status_code,200,reply.text)
            self.assertIn('Temporary replay ID',reply.json()['response'])
            self.assertTrue(all('Inventory covers 80 units' not in brief for brief in briefs))
            self.assertEqual(graph.fingerprint(),fingerprint)
            self.assertEqual((folder/'live.db').read_bytes(),before)

    def test_voice_confirmation_uses_only_its_own_session_and_current_handler(self):
        from core import assistant
        from memory import db
        from utils import tools, memory
        from utils.dispatch_gate import DISPATCH_OWNER
        from unittest.mock import Mock
        with TemporaryDirectory(dir=PROJECT_ROOT/'build') as temp, patch.object(db,'DB_PATH',Path(temp)/'chat.db'), patch.object(assistant,'init_memory_bank'):
            bot = assistant.MaximusAssistant()
            sid = memory.ensure_default_session()
            other = memory.create_session()
            action = Mock(return_value='confirmed')
            with patch.dict(tools.TOOL_FUNCTIONS,{'control_mac_system':action}):
                token = DISPATCH_OWNER.set(sid)
                try:
                    result = json.loads(tools.execute_tool_call('control_mac_system',{'action':'sleep'}))
                    self.assertEqual(result['status'],'pending_confirmation')
                finally:
                    DISPATCH_OWNER.reset(token)
                self.assertIn('no single',bot.process_input('confirm pending action',session_id=other,modality='voice'))
                action.assert_not_called()
                self.assertEqual(bot.process_input('confirm pending action',session_id=sid,modality='voice'),'confirmed')
                action.assert_called_once()
                bot.process_input('confirm pending action',session_id=sid)
                action.assert_called_once()

    def test_authenticated_hud_confirmation_executes_once_over_real_ipc(self):
        from contextlib import ExitStack
        from uuid import uuid4
        from unittest.mock import Mock
        from fastapi.testclient import TestClient
        from app import web_ui
        from utils import ipc, tools
        from utils.dispatch_gate import DISPATCH_OWNER
        with ExitStack() as stack:
            folder = Path(stack.enter_context(TemporaryDirectory(dir=PROJECT_ROOT/'build')))
            path = folder/'confirm.sock'
            server = ipc.TextIpcServer(lambda text: text, path)
            server.start()
            stack.callback(server.stop)
            exchange = ipc.exchange
            stack.enter_context(patch.object(ipc, 'exchange', side_effect=lambda request, **options: exchange(request, path, **options)))
            action = Mock(return_value='Mock appearance change completed.')
            stack.enter_context(patch.dict(tools.TOOL_FUNCTIONS, {'control_mac_system': action}))
            session = 'incognito-' + str(uuid4())
            owner = DISPATCH_OWNER.set(session)
            try:
                pending = json.loads(tools.execute_tool_call('control_mac_system', {'action':'dark_mode'}))
            finally:
                DISPATCH_OWNER.reset(owner)
            packet = {'confirmation_token':pending['confirmation_token']}
            client = stack.enter_context(TestClient(web_ui.app, base_url='http://127.0.0.1'))
            headers = {'X-Maximus-Token':web_ui.TOKEN}
            url = '/api/sessions/' + session + '/confirm'
            self.assertEqual(client.post(url, json=packet).status_code, 403)
            client.post('/api/sessions/another-session/confirm', json=packet, headers=headers)
            action.assert_not_called()
            reply = client.post(url, json=packet, headers=headers)
            self.assertEqual(reply.json(), {'result': 'Mock appearance change completed.'})
            client.post(url, json=packet, headers=headers)
            action.assert_called_once_with(action='dark_mode')

    def test_active_hud_adapts_under_paced_display_and_sse_bursts(self):
        import os
        import shutil
        import subprocess
        node = os.getenv('MAXIMUS_TEST_NODE') or shutil.which('node') or str(Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node')
        result = subprocess.run([node, str(PROJECT_ROOT/'tests/check_hud_lod.js')],capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
