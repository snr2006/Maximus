"""Autonomous synthetic PCM and TTS checks; never open hardware or spawn say."""
import array
import unittest
from unittest.mock import Mock, patch
from voice import stt
from utils import tts
from tests.voice_pcm import voiced_frame


class SyntheticVoiceTests(unittest.TestCase):
    def test_pcm_capture_endpoints_then_streams_british_acknowledgement(self):
        listener = stt.VoiceListener(Mock(), Mock(), Mock(), lambda: True)
        frames = iter([voiced_frame(i, 1500) for i in range(20)] +
                      [array.array('h', [0] * stt.FRAME_SAMPLES)] * 15)
        def read(_):
            try:
                return next(frames)
            except StopIteration:
                listener._stop.set()
                return array.array('h', [0] * stt.FRAME_SAMPLES)
        with patch.object(listener, '_read_frame', side_effect=read), \
                patch.object(listener, '_submit_audio') as submit:
            listener._listen_loop(None)
        submit.assert_called_once()
        self.assertEqual(len(submit.call_args.args[0]), 35 * stt.FRAME_SAMPLES)
        stream = tts.SentenceStream(fast_start=True)
        self.assertEqual(stream.feed('On it, Boss.'), ['On it, Boss.'])
        self.assertEqual(tts.build_say_command('On it, Boss.', voice='Daniel'),
                         ['say', '-v', 'Daniel', '--', 'On it, Boss.'])

    def test_synthetic_barge_in_kills_and_flushes_without_waiting(self):
        gate = stt.BargeGate()
        for _ in range(20):
            self.assertFalse(gate.update(200, 150))
        self.assertFalse(gate.update(2000, 150))
        self.assertTrue(gate.update(2000, 150))
        speaker = tts.Speaker(enabled=True)
        process = Mock(pid=12345)
        process.poll.return_value = None
        speaker._process = process
        speaker._queue.append((0, 'Unspoken text'))
        with patch.object(tts.os, 'killpg') as kill:
            speaker.stop()
        kill.assert_called_once_with(process.pid, tts.signal.SIGKILL)
        process.wait.assert_not_called()
        self.assertFalse(speaker._queue)
