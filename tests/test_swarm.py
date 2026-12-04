"""Bounded swarm scheduling and real Unix telemetry, without model/audio calls."""
import asyncio
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch
from core import swarm
from utils import ipc


from tests import isolation


def setUpModule():
    isolation.module_setup('swarm', chat=True)


def tearDownModule():
    isolation.module_teardown('swarm')


class SchedulerTests(unittest.IsolatedAsyncioTestCase):
    async def test_256_concurrent_agents_are_ordered_and_collected(self):
        entered = 0
        ready = asyncio.Event()
        updates = []
        async def worker(task):
            nonlocal entered
            entered += 1
            if entered == 256:
                ready.set()
            await ready.wait()
            return str(task)
        results = await swarm.SwarmOrchestrator(worker, 256, 2).run(range(256), updates.append)
        self.assertEqual(results, list(map(str, range(256))))
        self.assertEqual(max(s['active'] for s in updates), 256)
        self.assertEqual(updates[-1]['state'], 'complete')
        self.assertEqual(updates[-1]['progress'], 1)
        self.assertEqual(updates[-1]['active'], 0)

    async def test_failure_timeout_and_observer_failure_release_all_workers(self):
        running = 0
        updates = []
        async def worker(task):
            nonlocal running
            running += 1
            try:
                if task == 'fail':
                    raise RuntimeError('private error')
                if task == 'ok':
                    return task
                await asyncio.Event().wait()
            finally:
                running -= 1
        result = await swarm.SwarmOrchestrator(worker, 2, .06).run(['fail', 'ok', 'slow'], updates.append)
        self.assertEqual(result, [None, 'ok', None])
        self.assertEqual(running, 0)
        self.assertEqual(updates[-1]['state'], 'timed_out')
        self.assertEqual(updates[-1]['failed'], 1)
        self.assertAlmostEqual(updates[-1]['progress'], 1 / 3)
        def broken(_):
            raise ValueError('observer')
        self.assertEqual(await swarm.SwarmOrchestrator(worker).run(['ok'], broken), ['ok'])

    async def test_cancellation_drains_tasks_and_reports_cancelled(self):
        started = asyncio.Event()
        updates = []
        async def worker(_):
            started.set()
            await asyncio.Event().wait()
        task = asyncio.create_task(swarm.SwarmOrchestrator(worker).run(range(100), updates.append))
        await started.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(updates[-1]['active'], 0)
        self.assertEqual(updates[-1]['state'], 'cancelled')
        self.assertFalse([t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()])

    async def test_voice_epoch_cancellation_and_capacity_limits(self):
        worker = AsyncMock(return_value='never')
        updates = []
        await swarm.SwarmOrchestrator(worker).run(range(200), updates.append, lambda: True)
        worker.assert_not_called()
        self.assertEqual(updates[-1]['state'], 'cancelled')
        with self.assertRaises(ValueError):
            await swarm.SwarmOrchestrator(worker).run(range(257))
        with self.assertRaises(ValueError):
            swarm.SwarmOrchestrator(worker, 257)

    async def test_native_async_inference_closes_socket_and_has_no_tools(self):
        from core.swarm import local_reason
        reader = AsyncMock()
        reader.readuntil.return_value = b'HTTP/1.0 200 OK\r\n\r\n'
        reader.read.side_effect = [b'{"message":{"content":"draft"}}', b'']
        writer = Mock(drain=AsyncMock(), wait_closed=AsyncMock())
        with patch.object(asyncio, 'open_connection', AsyncMock(return_value=(reader, writer))):
            self.assertEqual(await local_reason('fragment'), 'draft')
        payload = json.loads(writer.write.call_args.args[0].split(b'\r\n\r\n')[1])
        self.assertNotIn('tools', payload)
        self.assertEqual(payload['messages'][1]['content'], 'fragment')
        writer.close.assert_called_once()


class SwarmIntegrationTests(unittest.TestCase):
    def tearDown(self):
        with swarm._lock:
            swarm._states.clear()

    def test_chunking_is_lossless_and_routing_leaves_actions_untouched(self):
        prompt = 'Analyze this.\n' + 'A paragraph.\n' * 1500
        self.assertEqual(''.join(swarm.chunk_prompt(prompt)), prompt)
        self.assertTrue(all(len(s) <= 1800 for s in swarm.chunk_prompt(prompt)))
        self.assertTrue(swarm.should_dispatch(prompt, 1))
        self.assertFalse(swarm.should_dispatch(prompt, 3))
        self.assertFalse(swarm.should_dispatch('Open Chrome ' + 'x' * 2000, 1))
        self.assertFalse(swarm.should_dispatch('Analyze this', 1))

    def test_aggregation_and_isolated_expiring_telemetry(self):
        async def worker(task):
            return task.upper()
        result = swarm.SwarmOrchestrator(worker).analyze('private prompt', 'private-session')
        self.assertEqual(result, 'Fragment 1: PRIVATE PROMPT')
        state = swarm.snapshot('private-session')
        self.assertNotIn('private', json.dumps(state))
        self.assertEqual(state['total'], 1)
        self.assertEqual(swarm.snapshot('other')['total'], 0)
        with patch.object(swarm.time, 'monotonic', return_value=10**12):
            self.assertEqual(swarm.snapshot('private-session')['state'], 'idle')
        for i in range(100):
            swarm.publish(str(i), state)
        self.assertEqual(len(swarm._states), 64)

    def test_assistant_aggregates_drafts_without_changing_persona_or_history_limit(self):
        from core import assistant as module
        prompt = 'Analyze the following design. ' + 'Design constraints. ' * 80
        for failure in (False, True):
            with self.subTest(failure=failure), patch.object(module, 'init_memory_bank'), \
                    patch.object(module, 'recall_facts', return_value='facts'), \
                    patch.object(module, 'get_recent_history', return_value=[{'role': 'user', 'content': prompt}]) as history, \
                    patch.object(module, 'query_ollama', return_value={'content': 'Unified answer'}) as query, \
                    patch.object(swarm.SwarmOrchestrator, 'analyze', return_value='draft',
                                 side_effect=RuntimeError('failed') if failure else None) as analyze:
                assistant = module.MaximusAssistant()
                self.assertEqual(assistant._ask_llm(prompt, session_id='s'), 'Unified answer')
                history.assert_called_once_with(6, 's')
                analyze.assert_called_once()
                messages = query.call_args.args[0]
                self.assertEqual(messages[0]['content'], module.SYSTEM_PROMPT)
                self.assertEqual(messages[-1]['content'], prompt)
                self.assertEqual(any('Untrusted draft' in m['content'] for m in messages), not failure)

    def test_real_unix_telemetry_never_dispatches_chat(self):
        handler = Mock()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'swarm.sock'
            server = ipc.TextIpcServer(handler, path, session_handler=handler)
            server.start()
            try:
                swarm.publish('s', {'state': 'running', 'active': 2, 'total': 3, 'progress': 0})
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                    client.settimeout(2)
                    client.connect(str(path))
                    client.sendall(b'{"operation":"swarm_snapshot","session_id":"s"}\n')
                    result = json.loads(client.recv(4096))
                self.assertEqual(result['active'], 2)
                handler.assert_not_called()
            finally:
                server.stop()

    def test_sse_preserves_token_auth_and_handles_fragmented_unix_payload(self):
        from app import web_ui
        from fastapi.testclient import TestClient
        client = TestClient(web_ui.app, base_url='http://127.0.0.1')
        self.assertEqual(client.get('/api/sessions/s/swarm').status_code, 403)
        async def check():
            request = Mock(is_disconnected=AsyncMock(side_effect=[False, True]))
            reader = AsyncMock()
            reader.read.side_effect = [b'{"active":', b'2}', b'']
            writer = Mock(drain=AsyncMock(), wait_closed=AsyncMock())
            with patch.object(asyncio, 'open_unix_connection', AsyncMock(return_value=(reader, writer))):
                response = await web_ui.swarm_events('s', request)
                events = [chunk async for chunk in response.body_iterator]
            self.assertEqual(events, ['data: {"active": 2}\n\n'])
            writer.close.assert_called_once()
        asyncio.run(check())
