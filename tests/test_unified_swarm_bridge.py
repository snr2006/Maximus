"""Real assistant/pipeline/GraphRAG/ledger/IPC plumbing with bounded model doubles."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
from pathlib import Path
import threading
import time
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from core.data_envelope import MaximusDataEnvelope
from core.graph_memory import GraphMemory
from core.hardware import MemoryBudget
from core.ingestion import PROJECT_ROOT, normalize_observations
from core.live_replay import LiveReplayLedger
from core.pipeline import ConversationalPipeline
from core.swarm import SwarmOrchestrator
from core.swarm_jobs import SwarmJobs
from memory.graph_context import MemoryManager
from models import llm


class UnifiedSwarmBridgeTests(unittest.TestCase):
    def setUp(self):
        from memory import db
        from core import assistant
        from utils import memory
        self.resources = ExitStack()
        self.addCleanup(self.resources.close)
        self.root = Path(self.resources.enter_context(TemporaryDirectory(dir=PROJECT_ROOT/'build')))
        self.resources.enter_context(patch.object(db, 'DB_PATH', self.root/'chat.db'))
        self.resources.enter_context(patch.object(assistant, 'init_memory_bank'))
        self.bot = assistant.MaximusAssistant()
        self.session = memory.create_session('Bridge audit')
        self.private = 'incognito-' + str(uuid4())
        self.graph = GraphMemory(self.root/'graph.db')
        self.manager = MemoryManager(self.graph, lexical=lambda _: 'PERSONAL_PASSWORD_DO_NOT_DISCLOSE')
        self.resources.callback(self.manager.close)
        self.ledger = self.root/'live.db'
        self.briefs = []
        llm.clear_cancellation()

    async def ballot(self, task):
        self.briefs.append(task)
        stance = 'oppose' if len(self.briefs) % 4 == 0 else 'support'
        return json.dumps(dict(stance=stance, confidence=.75,
                               rationale='Verify inventory before committing delivery.' if stance == 'oppose' else 'Supplied capacity supports delivery.'))

    def flow(self, worker=None):
        return ConversationalPipeline(memory=self.manager, swarm=SwarmOrchestrator(worker or self.ballot),
            ledger_path=self.ledger, credibility_path=None,
            synthesis=lambda messages, **kwargs: {'content': 'Monitor capacity and the dissenting inventory risk.'})

    def attach(self, flow):
        self.resources.enter_context(patch('core.pipeline.ConversationalPipeline', return_value=flow))

    @staticmethod
    def dataset():
        return [{'entity': 'warehouse', 'inventory': n, 'timestamp': f'2025-01-0{i}T00:00:00Z'}
                for i, n in enumerate((80, 85, 90), 1)]

    def test_closed_loop_async_graph_256_ballots_ledger_dissent_and_provenance(self):
        from core import events
        self.attach(self.flow())
        reply = self.bot.process_input('Forecast warehouse delivery', session_id=self.session,
                                       structured_data=self.dataset())
        self.assertEqual(len(self.briefs), 256)
        self.assertTrue(all('inventory' in brief for brief in self.briefs))
        self.assertTrue(all('PERSONAL_PASSWORD' not in brief for brief in self.briefs))
        self.assertIn('Dissent:', reply)
        self.assertIn('Provenance:', reply)
        trace = reply.split('Replay ID ')[1]
        with LiveReplayLedger(self.ledger) as ledger:
            report = ledger.verify(trace)
            self.assertEqual(report['pack']['id'], 'supply_chain')
            self.assertEqual(report['agent_count'], 256)
            self.assertAlmostEqual(report['consensus']['winning_share'], .75)
            self.assertIn('input_digest', report['provenance'])
        self.manager.writer.flush()
        self.assertEqual(self.graph.lookup('scenario:'+trace, '9999-01-01T00:00:00Z')['valid_ballots'], 256)
        telemetry = events.snapshot(self.session)['events']
        self.assertTrue(any(row['event'] == 'swarm_consensus' and row['actual'] is None for row in telemetry))

    def test_temporal_isolation_private_graph_facts_and_outcomes(self):
        self.graph.upsert_node('warehouse-private', {'scope':'personal', 'text':'warehouse PRIVATE_GRAPH_SECRET'},
                               observed_at='2024-01-01T00:00:00Z', available_at='2024-01-01T00:00:00Z')
        self.graph.upsert_node('warehouse-future', {'scope':'swarm', 'text':'warehouse FUTURE_GRAPH_SECRET'},
                               observed_at='2099-01-01T00:00:00Z', available_at='2099-01-01T00:00:00Z')
        data = self.dataset() + [dict(entity='FUTURE_ROW_SECRET', inventory=999, timestamp='2099-01-01T00:00:00Z')]
        data[0]['actual'] = 'UNKNOWN_OUTCOME_SECRET'
        self.attach(self.flow())
        self.bot.process_input('Forecast warehouse delivery', session_id=self.session, structured_data=data,
                               as_of='2025-01-04T00:00:00Z')
        for brief in self.briefs:
            self.assertNotIn('SECRET', brief)
            self.assertNotIn('PERSONAL_PASSWORD', brief)

    def test_incognito_outage_deterministic_reference_no_persistent_changes(self):
        async def offline(_):
            raise ConnectionRefusedError('Ollama unavailable')
        flow = self.flow(offline)
        self.attach(flow)
        with LiveReplayLedger(self.ledger):
            pass
        before = self.ledger.read_bytes()
        fingerprint = self.graph.fingerprint()
        wal_before = {path.name: path.read_bytes() for path in self.root.glob('*-wal')}
        options = dict(session_id=self.private, incognito=True, history=[], structured_data=self.dataset(),
                       as_of='2025-01-04T00:00:00Z')
        a = self.bot.process_input('Forecast warehouse delivery', **options)
        b = self.bot.process_input('Forecast warehouse delivery', **options)
        self.assertEqual(a, b)
        self.assertIn('Deterministic baseline consensus', a)
        self.assertIn('Reference inventory forecast:', a)
        self.assertEqual(self.ledger.read_bytes(), before)
        self.assertEqual(self.graph.fingerprint(), fingerprint)
        from utils.memory import get_session
        self.assertIsNone(get_session(self.private))
        self.assertEqual({path.name: path.read_bytes() for path in self.root.glob('*-wal')}, wal_before)

    def test_inline_deadline_cancels_workers_and_yields_verified_baseline(self):
        active = 0
        async def slow(_):
            nonlocal active
            active += 1
            try:
                await asyncio.sleep(30)
            finally:
                active -= 1
        self.attach(self.flow(slow))
        with patch('core.pipeline.INLINE_SECONDS', .12):
            started = time.monotonic()
            reply = self.bot.process_input('Predict demand', session_id=self.private, incognito=True,
                                           structured_data=self.dataset())
        self.assertLess(time.monotonic()-started, 1.)
        self.assertEqual(active, 0)
        self.assertIn('Temporary replay ID', reply)
        self.assertIn('Deterministic baseline', reply)

    def test_parallel_daemon_direct_commands_memory_tools_and_chat_do_not_wait(self):
        from app import main
        from core import assistant
        started, release = threading.Event(), threading.Event()
        async def slow(task):
            started.set()
            while not release.is_set():
                await asyncio.sleep(.005)
            return await self.ballot(task)
        self.attach(self.flow(slow))
        with ThreadPoolExecutor(max_workers=5) as pool:
            heavy = pool.submit(main._respond, self.bot, 'Forecast deliveries', 'text', self.private, incognito=True)
            try:
                self.assertTrue(started.wait(2))
                with patch.object(assistant, 'execute_command', side_effect=lambda text: 'Status ready' if text == 'status' else False), \
                     patch.object(self.bot, '_ask_llm', side_effect=lambda text, *args, **kwargs: 'Receipt: '+text):
                    begin = time.perf_counter()
                    direct = [pool.submit(main._respond, self.bot, text, 'text', self.private, incognito=True)
                              for text in ('status', 'open Chrome', 'recall inventory', 'explain Python')]
                    values = [future.result(timeout=.2) for future in direct]
                    self.assertLess(time.perf_counter()-begin, .05)
                    self.assertTrue(all('busy' not in value for value in values))
                    self.assertFalse(heavy.done())
            finally:
                release.set()
            self.assertIn('replay ID', heavy.result(timeout=3))

    def test_foreground_preempts_owned_background_socket_and_releases_slots(self):
        from core import swarm
        budget = MemoryBudget()
        budget.enabled, budget.slots = False, 1
        entered, closed = threading.Event(), threading.Event()
        calls = 0
        async def request(*_):
            nonlocal calls
            calls += 1
            if calls > 1:
                return 'resumed'
            entered.set()
            try:
                await asyncio.sleep(20)
            finally:
                closed.set()
        async def run():
            task = asyncio.create_task(swarm.local_reason('sample', ballot_request={'model':'synthetic'}))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 1))
                begin = time.monotonic()
                lease = await asyncio.to_thread(budget.acquire, timeout=.5)
                self.assertTrue(closed.is_set())
                self.assertLess(time.monotonic()-begin, .1)
                self.assertEqual(budget.active, 1)
                lease.release()
                self.assertEqual(await asyncio.wait_for(task, 1), 'resumed')
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        with patch.object(swarm, 'MEMORY_BUDGET', budget), patch.object(swarm, '_local_request', side_effect=request):
            asyncio.run(run())
        self.assertEqual(budget.active, 0)
        self.assertEqual(budget._foreground_waiters, 0)
        self.assertEqual(budget._background, {})

    def test_fast_route_does_no_graph_io_or_pack_setup(self):
        from core import swarm_packs
        with patch.object(swarm_packs, 'load_pack', side_effect=AssertionError('must bypass')):
            for text in ('Open Chrome', 'Remember my name', 'Explain Python futures', 'System status'):
                begin = time.perf_counter()
                envelope = MaximusDataEnvelope.create(text, self.session)
                self.assertLess(time.perf_counter()-begin, .005)
                self.assertEqual(envelope.intent_mode, 'direct_task')

    def test_pasted_dataset_cannot_leak_withheld_rows_into_any_worker_or_synthesis(self):
        rows = self.dataset() + [dict(entity='NEVER_FORWARD_FUTURE', Timestamp='2099-01-01T00:00:00Z')]
        rows[0]['Actual'] = 'NEVER_FORWARD_TARGET'
        rows[1]['personal'] = True
        rows[1]['notes'] = 'NEVER_FORWARD_PRIVATE'
        for command in (json.dumps(rows), 'Forecast supply chain\n' + json.dumps(rows),
                        'inventory,actual,timestamp\n80,NEVER_FORWARD_TARGET,2025-01-01T00:00:00Z'):
            self.briefs.clear()
            flow = self.flow()
            reports = []
            envelope = MaximusDataEnvelope.create(command, self.private, incognito=True)
            with patch.object(llm, 'query_ollama', side_effect=AssertionError('injected synthesis only')):
                reply = flow.run(command, envelope.pack, self.private, incognito=True,
                                 envelope=envelope, on_result=reports.append)
            self.assertEqual(len(self.briefs), 256)
            self.assertNotIn('NEVER_FORWARD', json.dumps([self.briefs, reply, reports]))
        self.assertFalse(self.ledger.exists())

    def test_normal_chat_bypasses_background_toggle_and_operational_update_enters_overlay(self):
        from core import assistant
        with patch('memory.graph_context.context_manager', return_value=self.manager), \
                patch.object(self.bot, '_ask_llm', return_value='Recorded.') as direct:
            self.assertEqual(self.bot.process_input('Inventory update: inventory=84', session_id=self.session,
                execution_mode='background'), 'Recorded.')
            self.assertIn('84', self.manager.retrieve_context('inventory', operational_only=True))
            direct.assert_called_once()
        with patch.object(assistant, 'execute_command', return_value='Identity verified'):
            self.assertEqual(self.bot.process_input('who created you', session_id=self.private, incognito=True,
                                                    execution_mode='background'), 'Identity verified')

    def test_background_flag_roundtrips_via_http_and_conflicting_modes_fail_closed(self):
        from fastapi.testclient import TestClient
        from app import web_ui
        payload = dict(command='Forecast logistics', session_id=self.private, incognito=True)
        with TestClient(web_ui.app, base_url='http://127.0.0.1') as client, \
                patch.object(web_ui, 'send_session_command', return_value='Queued') as send:
            for flag in (True, False):
                response = client.post('/api/chat', json=dict(payload, background_prediction=flag),
                                       headers={'X-Maximus-Token':web_ui.TOKEN})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(send.call_args.kwargs.get('execution_mode', 'inline'), 'background' if flag else 'inline')
            for fields in (dict(background_prediction='true'), dict(background_prediction=False, execution_mode='background')):
                self.assertEqual(client.post('/api/chat', json=dict(payload, **fields),
                    headers={'X-Maximus-Token':web_ui.TOKEN}).status_code, 422)
            self.assertEqual(send.call_count, 2)

    def test_csv_json_local_files_auto_pack_and_malformed_receipt(self):
        for suffix, text in (('.csv', 'entity,inventory,timestamp\nwarehouse,90,2025-01-01T00:00:00Z'),
                             ('.json', json.dumps(self.dataset()))):
            file = self.root/('dataset'+suffix)
            file.write_text(text, encoding='utf-8')
            envelope = MaximusDataEnvelope.create('Review this dataset', self.session, source_path=str(file))
            self.assertEqual(envelope.pack, 'supply_chain')
            self.assertEqual(envelope.intent_mode, 'hybrid')
            self.assertIn('inventory', envelope.snapshot())
        self.assertEqual(MaximusDataEnvelope.create('Predict geopolitical risk', self.session).pack, 'defense')
        reply = self.bot.process_input('Forecast', session_id=self.private, incognito=True,
                                       structured_data='{"broken":')
        self.assertIn('could not ingest', reply)
        with self.assertRaises(ValueError):
            MaximusDataEnvelope.create('Forecast', self.session, source_path='/etc/passwd')

    def test_http_ipc_background_jobs_ownership_cancellation_and_result(self):
        from fastapi.testclient import TestClient
        from app import web_ui
        from core import swarm_jobs
        from utils import ipc
        jobs = SwarmJobs(factory=self.flow)
        self.resources.callback(jobs.close)
        self.resources.enter_context(patch.object(swarm_jobs, 'JOBS', jobs))
        path = self.root/'bridge.sock'
        server = ipc.TextIpcServer(lambda _: 'ready', path, session_handler=lambda text, sid, **opts:
            self.bot.process_input(text, session_id=sid, **opts))
        server.start()
        self.resources.callback(server.stop)
        exchange = ipc.exchange
        self.resources.enter_context(patch.object(ipc, 'exchange', side_effect=lambda raw: exchange(raw, path)))
        client = self.resources.enter_context(TestClient(web_ui.app, base_url='http://127.0.0.1'))
        headers = {'X-Maximus-Token':web_ui.TOKEN}
        payload = dict(command='Predict inventory', session_id=self.private, incognito=True, structured_data=self.dataset())
        self.assertEqual(client.post('/api/swarm/jobs', json=payload).status_code, 403)
        response = client.post('/api/swarm/jobs', json=payload, headers=headers)
        self.assertEqual(response.status_code, 202, response.text)
        key = response.json()['id']
        query = f'?session_id={self.private}&incognito=true'
        deadline = time.monotonic()+3
        while time.monotonic() < deadline:
            state = client.get('/api/swarm/jobs/'+key+query, headers=headers).json()['state']
            if state not in ('queued', 'running'):
                break
            time.sleep(.01)
        self.assertEqual(state, 'complete')
        result = client.get('/api/swarm/jobs/'+key+'/result'+query, headers=headers)
        self.assertIn('Temporary replay ID', result.json()['response'])
        self.assertEqual(client.get('/api/swarm/jobs/'+key+f'?session_id={self.session}', headers=headers).status_code, 404)
        self.assertFalse(self.ledger.exists())
        self.assertTrue(jobs.close())

    def test_provider_receipt_advances_live_cutoff_and_historical_pull_is_rejected(self):
        from core.ingestion import DataIngestionEngine, FeedObservation
        from datetime import datetime, timezone, timedelta
        future_receipt = (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat()
        observation = FeedObservation('fx:EUR:USD', 1.08, 'USD/EUR', 'fixture:ECB',
                                      '2025-01-01T00:00:00Z', future_receipt)
        with patch.object(DataIngestionEngine, 'pull', return_value=observation):
            envelope = MaximusDataEnvelope.create('Forecast exchange rates', self.private, incognito=True,
                                                  provider={'feed':'finance'})
            self.assertEqual(envelope.as_of, future_receipt)
            self.assertEqual(envelope.structured_data[0]['value'], 1.08)
            with self.assertRaises(ValueError):
                MaximusDataEnvelope.create('Forecast exchange rates', self.private, incognito=True,
                    provider={'feed':'finance'}, as_of='2025-01-01T00:00:00Z')

    def test_background_queue_is_bounded_and_cancel_shutdown_drain_every_worker(self):
        from core import swarm_jobs
        entered = threading.Event()
        async def held(_):
            entered.set()
            await asyncio.sleep(30)
        jobs = SwarmJobs(factory=lambda: self.flow(held))
        self.resources.callback(jobs.close)
        with patch.object(swarm_jobs, 'MAX_PENDING', 3):
            keys = []
            for _ in range(3):
                envelope = MaximusDataEnvelope.create('Forecast logistics', self.private, incognito=True)
                keys.append(jobs.submit(envelope)['id'])
            self.assertTrue(entered.wait(1))
            with self.assertRaises(ValueError):
                jobs.submit(MaximusDataEnvelope.create('Forecast logistics', self.private, incognito=True))
            jobs.get(keys[-1], self.private, True, cancel=True)
            jobs.get(keys[0], self.private, True, cancel=True)
            begin = time.monotonic()
            self.assertTrue(jobs.close())
            self.assertLess(time.monotonic()-begin, 1.)
            self.assertEqual(len(jobs.workers), 0)
            self.assertEqual(len(jobs.jobs), 0)
            self.assertFalse(self.ledger.exists())

    def test_storage_failure_uses_explicit_temporary_verified_trace(self):
        async def offline(_):
            raise ConnectionRefusedError
        flow = self.flow(offline)
        flow.ledger_path = self.root/'missing'/'ledger.db'
        self.attach(flow)
        reply = self.bot.process_input('Forecast inventory', session_id=self.session, structured_data=self.dataset())
        self.assertIn('Temporary replay ID ', reply)
        self.assertIn('Deterministic baseline consensus', reply)

    def test_nonfinite_oversized_future_and_malformed_observations_fail_before_dispatch(self):
        for data in ([{'value':float('nan')}], [{'value':1}]*129,
                     'x,x\n1,2', 'x,y\n1,2,3', [{'value':3, 'timestamp':'2099-01-01T00:00:00Z'}]):
            with self.subTest(data=repr(data)[:40]), patch.object(self.bot, '_ask_llm') as direct:
                reply = self.bot.process_input('Predict', session_id=self.private, incognito=True, structured_data=data)
                self.assertIn('could not ingest', reply)
                direct.assert_not_called()

    def test_priority_preemption_closes_real_http_socket_before_admitting_foreground(self):
        from core import swarm
        budget = MemoryBudget()
        budget.enabled, budget.slots = False, 1
        async def run():
            entered, closed = asyncio.Event(), asyncio.Event()
            handlers = set()
            number = 0
            async def handle(reader, writer):
                nonlocal number
                handlers.add(asyncio.current_task())
                number += 1
                current = number
                try:
                    headers = await reader.readuntil(b'\r\n\r\n')
                    length = int(next(line.split(b':')[1] for line in headers.split(b'\r\n')
                                      if line.lower().startswith(b'content-length:')))
                    await reader.readexactly(length)
                    if current == 1:
                        entered.set()
                        self.assertEqual(await reader.read(), b'')
                        closed.set()
                    else:
                        body = b'{"message":{"content":"resumed"}}'
                        writer.write(b'HTTP/1.0 200 OK\r\nContent-Length: '+str(len(body)).encode()+b'\r\n\r\n'+body)
                        await writer.drain()
                finally:
                    writer.close()
                    await writer.wait_closed()
                    handlers.discard(asyncio.current_task())
            server = await asyncio.start_server(handle, '127.0.0.1', 0)
            port = server.sockets[0].getsockname()[1]
            connect = asyncio.open_connection
            task = None
            try:
                with patch.object(swarm, 'MEMORY_BUDGET', budget), patch.object(asyncio, 'open_connection',
                        new=lambda *_: connect('127.0.0.1', port)):
                    task = asyncio.create_task(swarm.local_reason('sample', ballot_request={'model':'synthetic'}))
                    await asyncio.wait_for(entered.wait(), 1)
                    lease = await asyncio.to_thread(budget.acquire, timeout=.5)
                    try:
                        await asyncio.wait_for(closed.wait(), .1)
                    finally:
                        lease.release()
                    self.assertEqual(await asyncio.wait_for(task, 1), 'resumed')
            finally:
                if task is not None:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                server.close()
                await server.wait_closed()
                for handler in tuple(handlers):
                    handler.cancel()
                await asyncio.gather(*tuple(handlers), return_exceptions=True)
        asyncio.run(run())
        self.assertEqual(budget.active, 0)
        self.assertEqual(budget._background, {})


if __name__ == '__main__':
    unittest.main()
