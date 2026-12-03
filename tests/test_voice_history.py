"""Spoken-history truncation with synthetic progress and isolated SQLite only."""

import json
import tempfile
import threading
import time
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import Mock, patch

from app import main
from core import assistant as assistant_module
from memory import db
from models import llm
from utils import memory, tts, voice_history


class SpokenHistoryTests(unittest.TestCase):
    def tearDown(self):
        llm.clear_cancellation()

    def test_only_completed_word_prefix_is_reported(self):
        callback = Mock()
        progress = voice_history.SpokenProgress('One two three.', callback)
        for char in '\r\x1b[1mOne\x1b[0m two three.\rOne \x1b[1mtwo\x1b[0m three.':
            progress.feed(char)
        self.assertEqual(progress.confirmed, 3)
        progress.feed('\rOne two \x1b[1mthree\x1b[0m.')
        progress.finish(False)
        callback.assert_called_with(7, True)
        self.assertEqual(progress.text[:progress.confirmed], 'One two')

    def test_plain_or_unrecognized_progress_never_confirms_unspoken_words(self):
        callback = Mock()
        progress = voice_history.SpokenProgress('Do not guess.', callback)
        progress.feed('Do not guess.\rBAD \x1b[1mguess\x1b[0m')
        progress.finish(False)
        callback.assert_called_once_with(0, True)
        progress.finish(True)
        callback.assert_called_once_with(0, True)

    def test_turn_cannot_skip_an_unspoken_clause(self):
        turn = voice_history.SpeechTurn()
        first = turn.clause('First clause.')
        second = turn.clause('Second clause.')
        with patch.object(voice_history, '_schedule') as schedule:
            turn.bind('session', 4)
            second(14, True)
            self.assertEqual(schedule.call_args.args[2], '')
            first(5, True)
            turn.seal()
            schedule.assert_called_with('session', 4, 'First', True)

    def test_live_voice_saves_only_observed_prefix_without_touching_other_rows(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(db, 'DB_PATH', Path(directory) / 'chat.db'), \
                patch.object(assistant_module, 'init_memory_bank'), \
                patch.object(assistant_module, 'recall_facts', return_value='No facts'), \
                patch.object(main, 'SILENT_MODE', False), patch.object(main, 'LOG_CONVERSATION', False), \
                patch.object(main, '_shutdown', None), patch.object(tts, 'available', return_value=True):
            assistant = assistant_module.MaximusAssistant()
            sid = memory.create_session()
            other = memory.create_session()
            memory.add_message(other, 'assistant', 'untouched', 'text')
            callbacks = []
            def speak(text, on_progress=None):
                if on_progress:
                    callbacks.append(on_progress)
                return True
            def persist(session, message, text, final):
                memory.update_voice_reply(session, message, text, final=final)
            with patch.object(tts, 'speak', side_effect=speak), \
                    patch.object(assistant_module, 'query_ollama', return_value={'content': 'One two three four.'}), \
                    patch.object(voice_history, '_schedule', side_effect=persist):
                main._respond(assistant, 'Tell me something', source='voice', session_id=sid)
                self.assertEqual(memory.get_session_messages(sid)[-1]['content'], '')
                self.assertEqual(len(callbacks), 1)
                callbacks[0](7, True)  # Third word started; only One two is confirmed.
                self.assertEqual(memory.get_session_messages(sid)[-1]['content'], 'One two')
                self.assertEqual(memory.get_session_messages(other)[0]['content'], 'untouched')
                memory.delete_session(sid)
                callbacks[0](18, True)
                self.assertIsNone(memory.get_session(sid))

    def test_empty_final_reply_is_removed_and_incognito_never_opens_sqlite(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(db, 'DB_PATH', Path(directory) / 'chat.db'):
            memory.init_db()
            sid = memory.create_session()
            mid = memory.add_message(sid, 'assistant', '', 'voice')
            self.assertTrue(memory.update_voice_reply(sid, mid, '', final=True))
            self.assertEqual(memory.get_session_messages(sid), [])
        with patch.object(db, '_connect', side_effect=AssertionError('SQLite accessed')):
            self.assertFalse(memory.update_voice_reply('incognito-' + str(uuid.uuid4()), 1, 'private'))

    def test_progress_pipe_and_interrupt_with_fake_say_process(self):
        # This child only prints terminal markers and sleeps. No audio/native say.
        source = "import sys,time; print('\\rOne \\x1b[1mtwo\\x1b[0m three.', end='', flush=True); time.sleep(5)"
        original = tts.subprocess.Popen
        def launch(args, **kwargs):
            self.assertEqual(args[:3], ['say', '-v', 'Daniel'])
            self.assertIn('--interactive=bold', args)
            return original([sys.executable, '-c', source], **kwargs)
        observed = []
        ready = threading.Event()
        done = threading.Event()
        def progress(count, finished):
            observed.append(count)
            if count:
                ready.set()
            if finished:
                done.set()
        speaker = tts.Speaker(voice='Daniel', enabled=True, duck_enabled=False)
        with patch.object(tts.Speaker, 'available', return_value=True), \
                patch.object(tts, 'get_deep_male_voice', return_value='Daniel'), \
                patch.object(tts.subprocess, 'Popen', side_effect=launch):
            try:
                self.assertTrue(speaker.speak('One two three.', on_progress=progress))
                self.assertTrue(ready.wait(2))
                start = time.monotonic()
                speaker.stop()
                self.assertLess(time.monotonic() - start, .05)
                self.assertTrue(done.wait(2))
                self.assertEqual(max(observed), 3)
            finally:
                speaker.stop()


if __name__ == '__main__':
    unittest.main()
