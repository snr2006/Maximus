from contextlib import contextmanager, suppress
from concurrent.futures import ThreadPoolExecutor
import asyncio
import http.client
import io
import json
import socket
import statistics
import threading
import time
import unittest
from unittest.mock import Mock, patch

from core import hardware
from models import llm, runtime


class RequestCancellationTests(unittest.TestCase):
    def setUp(self):
        llm.clear_cancellation()
        self.addCleanup(llm.clear_cancellation)
        self.budget = hardware.MemoryBudget()
        self.budget.enabled = False
        self.enterContext(patch.object(llm, 'MEMORY_BUDGET', self.budget))
        self.enterContext(patch.object(llm, 'effective_model', return_value='qwen2.5:14b'))

    @contextmanager
    def stream(self):
        client, peer = socket.socketpair()
        client.settimeout(2)
        peer.settimeout(.1)
        peer.sendall(b'HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n'
                     b'{"message":{"content":"first"}}\n')
        response = http.client.HTTPResponse(client)
        response.begin()
        started, resume = threading.Event(), threading.Event()
        received = {}

        def open_request(request):
            received['id'] = request.get_header('X-maximus-request-id')
            return response

        def text(fragment):
            started.set()
            if not resume.wait(2):
                raise TimeoutError('Test failed to release its streaming callback')

        with client, peer, ThreadPoolExecutor(max_workers=1) as pool:
            try:
                yield open_request, text, started, resume, received, peer, pool
            finally:
                resume.set()
                with suppress(OSError):
                    client.shutdown(socket.SHUT_RDWR)
                response.close()

    def test_fifty_barge_ins_close_socket_and_release_slot_before_stream_cleanup(self):
        from app import main
        from array import array
        from utils import tts
        from voice.vad import StreamingVAD
        elapsed, identities = [], set()
        with patch.object(tts, 'stop'), patch.object(main, '_barge_times', main.collections.deque(maxlen=256)):
            for trial in range(50):
                llm.clear_cancellation()
                with self.stream() as (opener, callback, started, resume, received, peer, pool):
                    with patch.object(llm, '_open_chat', side_effect=opener):
                        future = pool.submit(llm.query_ollama, [], None, callback)
                        self.assertTrue(started.wait(1))
                        request_id = received['id']
                        self.assertNotIn(request_id, identities)
                        identities.add(request_id)
                        with llm._chat_lock:
                            state = llm._requests[request_id]
                        self.assertEqual(state.epoch, llm.cancellation_epoch())
                        self.assertTrue(state.thread_id)
                        self.assertEqual(self.budget.active, 1)
                        detector = StreamingVAD(backends=[])
                        detector.feed(array('h', [200] * 160), playback=True)
                        loud = array('h', [1800] * 160)
                        time.sleep(.01)
                        self.assertIsNone(detector.feed(loud, playback=True))
                        time.sleep(.01)
                        onset = detector.feed(loud, playback=True)
                        self.assertIsNotNone(onset)
                        main.trigger_barge_in(onset)
                        self.assertEqual(peer.recv(1), b'')
                        self.assertEqual(self.budget.active, 0)
                        elapsed.append((time.monotonic_ns() - onset) / 1e6)
                        self.assertTrue(state.cancelled.is_set())
                        self.assertFalse(future.done())
                        self.assertFalse(state.sockets)
                        with self.budget.reservation() as next_slot:
                            self.assertEqual(self.budget.active, 1)
                            resume.set()
                            with self.assertRaises(llm.GenerationCancelled):
                                future.result(1)
                            self.assertTrue(state.finished.is_set())
                            self.assertEqual(self.budget.active, 1)
                        self.assertTrue(next_slot.released)
                        self.assertEqual(self.budget.active, 0)
                        self.assertNotIn(request_id, llm._requests)
        mean, p95 = statistics.mean(elapsed), sorted(elapsed)[47]
        print(f'Voice socket closure and admission release, 50 trials: mean={mean:.2f}ms p95={p95:.2f}ms')
        self.assertLess(mean, 100.)
        self.assertLess(p95, 100.)

    def test_request_and_epoch_cancellation_leave_new_request_admitted(self):
        with self.stream() as (open_first, first_text, first_started, first_resume, first, first_peer, first_pool), \
                self.stream() as (open_next, next_text, next_started, next_resume, following, next_peer, next_pool):
            with patch.object(llm, '_open_chat', side_effect=open_first):
                old = first_pool.submit(llm.query_ollama, [], None, first_text)
                self.assertTrue(first_started.wait(1))
            old_epoch = llm.cancellation_epoch()
            self.assertTrue(llm.cancel_request(first['id']))
            self.assertEqual(first_peer.recv(1), b'')
            self.assertEqual(self.budget.active, 0)
            llm.request_cancellation(wait_seconds=0)
            llm.clear_cancellation()
            with patch.object(llm, '_open_chat', side_effect=open_next):
                new = next_pool.submit(llm.query_ollama, [], None, next_text)
                self.assertTrue(next_started.wait(1))
            self.assertEqual(self.budget.active, 1)
            self.assertEqual(llm.cancel_epoch(old_epoch), 1)
            self.assertFalse(llm._requests[following['id']].cancelled.is_set())
            first_resume.set()
            with self.assertRaises(llm.GenerationCancelled):
                old.result(1)
            self.assertEqual(self.budget.active, 1)
            self.assertFalse(llm.cancel_request(first['id']))
            next_peer.sendall(b'{"message":{"content":" final"},"done":true}\n')
            next_resume.set()
            self.assertEqual(new.result(1)['content'], 'first final')
            self.assertEqual(self.budget.active, 0)

    def test_cancel_while_waiting_for_admission_never_opens_socket(self):
        self.budget.slots = 1
        with self.budget.reservation(), ThreadPoolExecutor(1) as pool, \
                patch.object(llm, '_open_chat') as network:
            future = pool.submit(llm.query_ollama, [])
            deadline = time.monotonic() + 1
            while time.monotonic() < deadline:
                with llm._chat_lock:
                    requests = tuple(llm._requests)
                if requests:
                    break
                time.sleep(.001)
            self.assertEqual(len(requests), 1)
            self.assertTrue(llm.cancel_request(requests[0]))
            with self.assertRaises(llm.GenerationCancelled):
                future.result(.1)
            network.assert_not_called()
            self.assertEqual(self.budget.active, 1)
        self.assertEqual(self.budget.active, 0)

    def test_cancel_one_of_two_same_epoch_requests_keeps_other_socket_and_slot(self):
        with self.stream() as (open_first, first_text, first_started, first_resume, first, first_peer, first_pool), \
                self.stream() as (open_next, next_text, next_started, next_resume, following, next_peer, next_pool):
            with patch.object(llm, '_open_chat', side_effect=open_first):
                old = first_pool.submit(llm.query_ollama, [], None, first_text)
                self.assertTrue(first_started.wait(1))
            with patch.object(llm, '_open_chat', side_effect=open_next):
                new = next_pool.submit(llm.query_ollama, [], None, next_text)
                self.assertTrue(next_started.wait(1))
            self.assertEqual(self.budget.active, 2)
            with ThreadPoolExecutor(2) as cancellers:
                list(cancellers.map(llm.cancel_request, [first['id']] * 8))
            self.assertEqual(first_peer.recv(1), b'')
            self.assertEqual(self.budget.active, 1)
            first_resume.set()
            with self.assertRaises(llm.GenerationCancelled):
                old.result(1)
            self.assertEqual(self.budget.active, 1)
            next_peer.sendall(b'{"message":{"content":" final"},"done":true}\n')
            next_resume.set()
            self.assertEqual(new.result(1)['content'], 'first final')
            self.assertEqual(self.budget.active, 0)


class BudgetTests(unittest.TestCase):
    def test_overlapping_chat_and_background_reservations_share_unified_limit(self):
        policy = hardware.MemoryBudget()
        policy.enabled = False
        self.assertEqual(policy.update(1000, 11000), 2)
        with policy.reservation():
            asyncio.run(policy.acquire_async())
            with self.assertRaises(MemoryError):
                policy.acquire(timeout=.001)
            policy.release()
        self.assertEqual(policy.active, 0)
        self.assertEqual(policy.update(3000, 14000), 0)
        with self.assertRaises(MemoryError):
            policy.acquire(timeout=0)

    def test_pressure_callbacks_and_rss_cap(self):
        policy = hardware.MemoryBudget()
        policy.enabled = False
        callback = Mock()
        policy.register_trim('test', callback)
        policy.update(3047, 9216)
        callback.assert_called_once_with(False)
        self.assertEqual(policy.slots, 1)
        policy.update(3405, 9216)
        callback.assert_called_with(True)
        with self.assertRaises(MemoryError):
            policy.acquire(essential=False, timeout=.001)
        self.assertEqual(policy.update(3584, 9216), 0)

    def test_14b_inventory_and_missing_primary_fallback(self):
        def opener(url, *, timeout):
            self.assertEqual(timeout, .5)
            data = {'name':'qwen2.5:14b','size_vram':6*1024**3,'size':8*1024**3}
            return io.BytesIO(json.dumps({'models':[data]}).encode())
        report = llm.inspect_ollama_runtime(opener)
        self.assertEqual(report['weights_mb'], 8192)
        self.assertEqual(runtime.select_model('hermes4:14b', report), 'qwen2.5:14b')
        offline = llm.inspect_ollama_runtime(Mock(side_effect=OSError))
        self.assertFalse(offline['available'])
        self.assertEqual(runtime.select_model('hermes4:14b', offline), 'hermes4:14b')
        with self.assertRaises(ValueError):
            runtime.select_model('remote:cloud', report)
        with self.assertRaises(ValueError):
            runtime.select_model('remote:CLOUD', report)
        with patch.dict('os.environ', {'MAXIMUS_HERMES_MODEL': 'local-custom:14b'}):
            self.assertTrue(runtime.uses_hermes_template('local-custom:14b'))
            self.assertFalse(runtime.uses_hermes_template('qwen2.5:14b'))

    def test_hermes_stream_yields_only_visible_text_and_one_tool(self):
        llm.clear_cancellation()
        chunks = ['I', ' can.', '<tool_', 'call>{"name":"get_system_status",', '"arguments":{}}</tool_ca', 'll>']
        encoded = b''.join(json.dumps({'message': {'content': chunk}, 'done': i == len(chunks)-1}).encode() + b'\n'
                           for i, chunk in enumerate(chunks))
        visible = []
        with patch.object(llm, '_open_chat', return_value=io.BytesIO(encoded)), patch.object(llm, 'effective_model', return_value='hermes4:14b'):
            reply = llm._query_ollama([], llm.AVAILABLE_TOOLS, visible.append)
        self.assertEqual(''.join(visible), 'I can.')
        self.assertEqual(reply['content'], 'I can.')
        self.assertEqual(reply['tool_calls'][0]['function'], {'name':'get_system_status','arguments':{}})
        with self.assertRaises(ValueError):
            runtime.ToolCallStream().feed('<tool_call>{"name":', final=True)


class VoiceBudgetTests(unittest.TestCase):
    def test_voice_response_queue_preserves_order_and_propagates_failures(self):
        import queue
        import threading
        from app.main import _serve_voice_responses

        speech = queue.Queue()
        heard = []
        for item in ('first', 'second', None):
            speech.put(item)
        _serve_voice_responses(speech, heard.append)
        self.assertEqual(heard, ['first', 'second'])
        speech.put('third')
        with self.assertRaisesRegex(RuntimeError, 'response failed'):
            _serve_voice_responses(speech, Mock(side_effect=RuntimeError('response failed')))
        self.assertFalse(any(t.name == 'maximus-voice-responses' for t in threading.enumerate()))

    def test_playback_reference_rejects_matched_echo_and_detects_overlapping_voice(self):
        from array import array
        import math
        from tests.voice_pcm import voiced_frame
        from voice.echo import PlaybackReference
        from voice.vad import StreamingVAD
        reference = PlaybackReference()
        reference.start_ns = 0
        source = [voiced_frame(i, 1000) for i in range(100)]
        reference.append(array('f', (n/32768 for frame in source for n in frame)), 16000)
        detector = StreamingVAD()
        onsets = []
        for index, far in enumerate(source):
            microphone = array('h')
            for sample, value in enumerate(far):
                t = (160 * index + sample) / 16000
                phase = 2 * math.pi * 237 * t + 4 * math.sin(2 * math.pi * 5 * t)
                near = (4800 * math.sin(phase) + 2300 * math.sin(5*phase) +
                        1200 * math.sin(8*phase)) if index >= 60 else 0
                microphone.append(round(.65 * value + near))
            now = (index + 1) * 10_000_000
            onset = detector.feed(microphone, playback=True, reference=reference, end_ns=now)
            if onset is not None:
                onsets.append((onset, now))
        self.assertTrue(onsets)
        self.assertGreaterEqual(onsets[0][0], 600_000_000)
        self.assertLess(onsets[0][1] - 600_000_000, 100_000_000)

    def test_room_calibrated_reference_keeps_rejection_and_overlap_detection(self):
        # Phase 32: the same matched echo and overlapping voice with measured priors seeded
        # from a room calibration (and its most conservative margin) instead of learning.
        from array import array
        import math
        from tests.voice_pcm import voiced_frame
        from voice.echo import PlaybackReference, validate_calibration
        from voice.vad import StreamingVAD
        calibration = validate_calibration({'version': 1, 'floor_rms': .008, 'margin': 3.5, 'echo_gain': .65,
                                            'delay_samples': 0, 'route_key': 'room'})
        for near_start in (None, 60):
            reference = PlaybackReference(calibration)
            reference.start_ns = 0
            source = [voiced_frame(i, 1000) for i in range(100)]
            reference.append(array('f', (n/32768 for frame in source for n in frame)), 16000)
            detector = StreamingVAD()
            onsets = []
            for index, far in enumerate(source):
                microphone = array('h')
                for sample, value in enumerate(far):
                    t = (160 * index + sample) / 16000
                    phase = 2 * math.pi * 237 * t + 4 * math.sin(2 * math.pi * 5 * t)
                    near = (4800 * math.sin(phase) + 2300 * math.sin(5*phase) +
                            1200 * math.sin(8*phase)) if near_start is not None and index >= near_start else 0
                    microphone.append(round(.65 * value + near))
                now = (index + 1) * 10_000_000
                onset = detector.feed(microphone, playback=True, reference=reference, end_ns=now)
                if onset is not None:
                    onsets.append((onset, now))
            if near_start is None:
                self.assertEqual(onsets, [])
            else:
                self.assertGreaterEqual(onsets[0][0], 600_000_000)
                self.assertLess(onsets[0][1] - 600_000_000, 100_000_000)

    def test_reference_renderer_replaces_inflight_work_and_releases_audio(self):
        import threading
        from voice.echo import ReferenceRenderer
        renderer = ReferenceRenderer()
        started, resume, replaced = threading.Event(), threading.Event(), threading.Event()
        def render(text, voice, reference):
            if text == 'first':
                started.set()
                resume.wait(2)
            else:
                replaced.set()
        with patch('voice.echo._numpy', return_value=object()), patch.object(renderer, '_render', side_effect=render):
            try:
                renderer.begin('first', 'Daniel')
                self.assertTrue(started.wait(1))
                worker = renderer.thread
                second = renderer.begin('second', 'Daniel')
                self.assertIs(worker, renderer.thread)
                resume.set()
                self.assertTrue(replaced.wait(1))
                renderer.finish(second)
                self.assertIsNone(renderer.current)
            finally:
                resume.set()
                renderer.close()
            self.assertFalse(worker.is_alive())

    def test_frame_alignment_backend_priority_and_playback_reference(self):
        from array import array
        from voice.vad import StreamingVAD
        secondary = Mock(return_value=lambda frame: 1.)
        observed = []
        def neural():
            return lambda frame: observed.append(len(frame)) or .99
        detector = StreamingVAD(backends=[('silero',512,neural), ('webrtc',480,secondary)])
        self.assertEqual(detector.backend, 'silero')
        for _ in range(12):
            self.assertIsNone(detector.feed(array('h', [220]*160), playback=True))
        self.assertEqual(observed, [512]*3)
        secondary.assert_not_called()
        missing = Mock(side_effect=ImportError)
        self.assertEqual(StreamingVAD(backends=[('silero',512,missing),('webrtc',480,secondary)]).backend, 'webrtc')
        fallback = StreamingVAD(backends=[])
        self.assertEqual(fallback.backend, 'energy_zcr')
        self.assertIsNone(fallback.feed(array('h', [-3000,3000]*80), generating=True))
        self.assertFalse(fallback.speech)

    def test_fifty_paced_onsets_invalidate_epoch_flush_audio_and_disconnect_peer(self):
        import array
        import statistics
        import time
        from app import main
        from utils import tts
        from voice.vad import StreamingVAD
        durations = []
        self.addCleanup(llm.clear_cancellation)
        with patch.object(main, '_barge_times', main.collections.deque(maxlen=256)), patch.object(tts.os, 'killpg') as kill:
            for _ in range(50):
                llm.clear_cancellation()
                before = llm.cancellation_epoch()
                speaker = tts.Speaker(enabled=True)
                speaker._process = Mock(pid=12345)
                speaker._queue.append((0, 'queued'))
                detector = StreamingVAD(backends=[])
                detector.feed(array.array('h',[200]*160), playback=True)
                loud = array.array('h',[1800]*160)
                with self._peers() as (client, peer):
                    response = Mock()
                    response.fp.raw._sock = client
                    with patch.object(llm, '_active_chat_response', response), patch.object(tts, '_speaker', speaker):
                        time.sleep(.01)
                        self.assertIsNone(detector.feed(loud, playback=True))
                        time.sleep(.01)
                        onset = detector.feed(loud, playback=True)
                        self.assertIsNotNone(onset)
                        main.trigger_barge_in(onset)
                        peer.settimeout(.09)
                        self.assertEqual(peer.recv(1), b'')
                        durations.append((time.monotonic_ns()-onset)/1e6)
                        self.assertFalse(speaker._queue)
                        llm.clear_cancellation()
                        self.assertTrue(llm.generation_cancelled(before))
            self.assertEqual(kill.call_count, 50)
            self.assertEqual(main.get_barge_in_stats()['count'], 50)
        p95 = sorted(durations)[47]
        print(f'Voice onset to peer EOF and playback signal, 50 trials: mean={statistics.mean(durations):.2f}ms p95={p95:.2f}ms')
        self.assertLess(p95, 100)
        self.assertLess(statistics.mean(durations), 100)

    @staticmethod
    @contextmanager
    def _peers():
        client, peer = socket.socketpair()
        with client, peer:
            yield client, peer

    def test_disconnect_before_first_ollama_response_header(self):
        import concurrent.futures
        import threading
        import time
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen(1)
            listener.settimeout(2)
            received = threading.Event()
            def prefill():
                with listener.accept()[0] as peer:
                    peer.settimeout(2)
                    request = b''
                    while b'\r\n\r\n' not in request:
                        request += peer.recv(8192)
                    received.set()
                    while peer.recv(8192):
                        continue
            llm.clear_cancellation()
            self.addCleanup(llm.clear_cancellation)
            url = f'http://127.0.0.1:{listener.getsockname()[1]}/api/chat'
            budget = hardware.MemoryBudget()
            budget.enabled = False
            with patch.object(llm, 'OLLAMA_URL', url), patch.object(llm, 'effective_model', return_value='hermes4:14b'), \
                    patch.object(llm, 'MEMORY_BUDGET', budget), concurrent.futures.ThreadPoolExecutor(2) as threads:
                peer = threads.submit(prefill)
                client = threads.submit(llm.query_ollama, [], None, None)
                self.assertTrue(received.wait(1))
                self.assertEqual(budget.active, 1)
                started = time.monotonic()
                llm.request_cancellation(wait_seconds=0)
                self.assertEqual(budget.active, 0)
                peer.result(.1)
                with self.assertRaises(llm.GenerationCancelled):
                    client.result(.1)
                self.assertLess(time.monotonic()-started, .1)
                self.assertFalse(llm._chat_sockets)
