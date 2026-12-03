"""Synthetic Phase 19 audio/control tests; no microphone, real say or model load."""

import array
import io
import json
import os
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app import main
from core import assistant as assistant_module
from memory import db
from models import llm
from utils import tts
from voice import stt
from tests.voice_pcm import voiced_frame


class VoiceRealtimeTests(unittest.TestCase):
    def setUp(self):
        llm.clear_cancellation()
        self.addCleanup(llm.clear_cancellation)

    def listener(self, **kwargs):
        return stt.VoiceListener(Mock(), Mock(), Mock(), lambda: True, **kwargs)

    def test_fast_initial_phrase_released_without_next_sentence(self):
        for phrase in ('On it, Boss.', 'Right away, Sire.', 'At your service, Sire.'):
            stream = tts.SentenceStream(fast_start=True)
            chunks = []
            for char in phrase:
                chunks.extend(stream.feed(char))
            self.assertEqual(chunks, [phrase])
            self.assertEqual(stream.flush(), [])
        stream = tts.SentenceStream(fast_start=True)
        self.assertEqual(stream.feed('Let me check th'), [])
        self.assertEqual(stream.feed('at '), ['Let me check that'])
        self.assertEqual(stream.feed('for you.'), [])
        self.assertEqual(stream.flush(), ['for you.'])

    def test_acknowledgement_precedes_assistant_and_text_remains_silent(self):
        for source, silent in (('voice', False), ('voice', True), ('text', False)):
            calls = []
            def answer(text, on_text=None, **kwargs):
                calls.append('model')
                if on_text:
                    on_text('Here is the verified answer.')
                return 'Here is the verified answer.'
            with self.subTest(source=source, silent=silent), \
                    patch.object(main, 'SILENT_MODE', silent), patch.object(main, 'LOG_CONVERSATION', False), \
                    patch.object(main, '_shutdown', None), patch.object(main.tts, 'available', return_value=True), \
                    patch.object(main.tts, 'speak', side_effect=lambda text, **kwargs: calls.append(text) or True):
                main._respond(types.SimpleNamespace(process_input=answer), 'test', source=source)
            if source == 'voice' and not silent:
                self.assertEqual(calls[0], 'On it, Boss.')
                self.assertEqual(calls[1], 'model')
                self.assertIn('verified answer', ' '.join(calls[2:]))
            else:
                self.assertEqual(calls, ['model'])

    def test_interruption_has_no_generation_wait_and_stale_speech_cannot_resume(self):
        with patch.object(main, 'request_cancellation', wraps=llm.request_cancellation) as cancel, \
                patch.object(main.tts, 'stop') as stop:
            voice = main._ReplyVoice(fast_start=True)
            llm._generation_idle.clear()
            try:
                start = time.monotonic()
                main.interrupt_speech()
                self.assertLess(time.monotonic() - start, .05)
                cancel.assert_called_once_with(wait_seconds=0)
                stop.assert_called_once_with()
            finally:
                llm._generation_idle.set()
            llm.clear_cancellation()
            with patch.object(main.tts, 'speak') as speak:
                voice.feed('Old reply must stay cancelled.')
                voice.finish()
            speak.assert_not_called()

    def test_kill_path_signals_group_without_waitpid(self):
        process = Mock(pid=12345)
        process.poll.return_value = None
        process.wait.side_effect = AssertionError('wait on microphone thread')
        with patch.object(tts.os, 'killpg') as kill:
            speaker = tts.Speaker(enabled=True)
            speaker._process = process
            speaker._queue.extend((0, 'abandoned') for _ in range(128))
            start = time.monotonic()
            speaker.stop()
            self.assertLess(time.monotonic() - start, .05)
            kill.assert_called_once_with(process.pid, tts.signal.SIGKILL)
            self.assertFalse(speaker._queue)
            process.wait.assert_not_called()
        self.assertEqual(tts.build_say_command('On it, Boss.', voice='Daniel'),
                         ['say', '-v', 'Daniel', '--', 'On it, Boss.'])

    def test_vad_fast_and_soft_endpoints_and_barge_gate(self):
        vad = stt.EnergyVAD(150)
        self.assertFalse(vad.update(20))
        self.assertTrue(vad.update(1000))
        self.assertEqual(vad.endpoint_frames() * stt.FRAME_MS, 150)
        soft = stt.EnergyVAD(150)
        self.assertTrue(soft.update(180))
        self.assertEqual(soft.endpoint_frames() * stt.FRAME_MS, 220)
        gate = stt.BargeGate()
        for _ in range(20):
            self.assertFalse(gate.update(250, 150))
        self.assertFalse(gate.update(1500, 150))
        self.assertTrue(gate.update(1500, 150))
        self.assertLess(stt.BARGE_ONSET_FRAMES * stt.FRAME_MS, 50)

    def test_capture_keeps_reading_while_decoder_is_blocked(self):
        listener = self.listener()
        entered, release = threading.Event(), threading.Event()
        def slow(*args, **kwargs):
            entered.set()
            release.wait(2)
        worker = threading.Thread(target=listener._decode_loop, daemon=True)
        with patch.object(listener, '_handle_utterance', side_effect=slow):
            worker.start()
            try:
                listener._submit_audio(array.array('h', [1]))
                self.assertTrue(entered.wait(1))
                # A modulated voiced segment has real pitch and formants. The
                # native VAD correctly rejects the old constant DC fixture.
                speech = [voiced_frame(i, 1000) for i in range(32)]
                silence = array.array('h', [0] * stt.FRAME_SAMPLES)
                sequence = (speech + [silence] * 55) * 5
                frames = iter(sequence)
                read_count = 0
                def read(_):
                    nonlocal read_count
                    try:
                        frame = next(frames)
                    except StopIteration:
                        listener._stop.set()
                        return silence
                    read_count += 1
                    return frame
                with patch.object(listener, '_read_frame', side_effect=read):
                    listener._listen_loop(None)
                self.assertEqual(read_count, len(sequence))
                self.assertEqual(listener._audio_queue.qsize(), 2)
            finally:
                listener.stop()
                release.set()
                worker.join(1)
                self.assertFalse(worker.is_alive())

    def test_stale_decode_after_mute_cannot_dispatch(self):
        listener = self.listener()
        # A tiny numpy double avoids touching the optional native audio stack.
        audio = Mock()
        audio.astype.return_value.__truediv__ = Mock(return_value='audio')
        listener._numpy = Mock()
        listener._numpy.frombuffer.return_value = audio
        def transcribe(_):
            listener.stop()
            return 'open google chrome', 0.0
        with patch.object(listener, '_transcribe', side_effect=transcribe):
            listener._handle_utterance(array.array('h', [1]), generation=0)
        listener.on_speech.assert_not_called()

    def test_whisper_warms_once_with_pinned_weights_and_no_decode_fallbacks(self):
        listener = self.listener()
        whisper = types.ModuleType('mlx_whisper')
        whisper.transcribe = Mock(return_value={'text': '', 'segments': []})
        mx = types.ModuleType('mlx.core')
        mx.float16, mx.eval = 'fp16', Mock()
        mlx = types.ModuleType('mlx')
        mlx.core = mx
        numpy = types.ModuleType('numpy')
        numpy.float32, numpy.zeros = 'fp32', Mock(return_value='warm-samples')
        holder = Mock()
        backend = types.ModuleType('mlx_whisper.transcribe')
        backend.ModelHolder = holder
        with patch.dict(os.environ, {'MAXIMUS_SILENT': '0'}), patch.dict('sys.modules', {
                'mlx': mlx, 'mlx.core': mx, 'mlx_whisper': whisper,
                'mlx_whisper.transcribe': backend, 'numpy': numpy}):
            listener.load_model()
            listener.load_model()
        holder.get_model.assert_called_once_with(listener.whisper_repo, 'fp16')
        self.assertIs(listener._model, holder.get_model.return_value)
        self.assertTrue(listener.is_loaded())
        kwargs = whisper.transcribe.call_args.kwargs
        self.assertEqual(kwargs['temperature'], 0.0)
        self.assertTrue(kwargs['without_timestamps'])
        self.assertFalse(kwargs['condition_on_previous_text'])
        self.assertFalse(kwargs['word_timestamps'])
        whisper.transcribe.assert_called_once()

    def test_silent_mode_blocks_model_loading_and_microphone_start(self):
        listener = self.listener()
        with patch.dict(os.environ, {'MAXIMUS_SILENT': '1'}), patch.object(stt.threading.Thread, 'start') as start:
            self.assertFalse(listener.start())
            with self.assertRaises(RuntimeError):
                listener.load_model()
            start.assert_not_called()

    def test_cancelled_ollama_stream_stays_cancelled_after_new_turn_clears_flag(self):
        fragments = []
        def lines():
            llm.request_cancellation(wait_seconds=0)
            llm.clear_cancellation()
            yield json.dumps({'message': {'content': 'stale'}, 'done': True}).encode()
        response = Mock()
        response.__enter__ = Mock(return_value=lines())
        response.__exit__ = Mock(return_value=False)
        with patch.object(llm, '_open_chat', return_value=response), self.assertRaises(llm.GenerationCancelled):
            llm._query_ollama([], None, fragments.append)
        self.assertEqual(fragments, [])

    def test_voice_tool_completion_after_interrupt_does_not_speak_old_reply(self):
        def tool(*args):
            llm.request_cancellation(wait_seconds=0)
            llm.clear_cancellation()
            return 'Completed tool'
        with tempfile.TemporaryDirectory() as directory, patch.object(db, 'DB_PATH', Path(directory) / 'chat.db'), \
                patch.object(assistant_module, 'init_memory_bank'), \
                patch.object(assistant_module, 'recall_facts', return_value='No facts'), \
                patch.object(assistant_module, 'execute_tool_call', side_effect=tool), \
                patch.object(assistant_module, 'query_ollama', return_value={
                    'tool_calls': [{'function': {'name': 'get_system_status', 'arguments': {}}}]}):
            assistant = assistant_module.MaximusAssistant()
            voice = Mock()
            with self.assertRaises(llm.GenerationCancelled):
                assistant.process_input('Check my Mac', on_text=voice, modality='voice')
            voice.assert_not_called()


if __name__ == '__main__':
    unittest.main()
