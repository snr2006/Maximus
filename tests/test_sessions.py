"""Lossless migration, thread isolation, and silent session IPC regression tests."""

import json
import socket
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from core import assistant as assistant_module
from memory import db
from utils import memory
from utils.ipc import TextIpcServer, send_session_command


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name)
        self.patch = patch.object(db, "DB_PATH", self.path / "history.db")
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_migration_preserves_rows_timestamps_order_and_does_not_repeat(self):
        with closing(sqlite3.connect(db.DB_PATH)) as conn, conn:
            conn.execute("CREATE TABLE conversations (id INTEGER PRIMARY KEY, timestamp TEXT, role TEXT, content TEXT)")
            conn.executemany("INSERT INTO conversations VALUES (?, ?, ?, ?)", [
                (2, "2026-01-01 00:00:00", "user", "Remember this"),
                (9, "2026-01-02 00:00:00", "assistant", "Remembered"),
            ])
        memory.init_db()
        memory.init_db()
        rows = memory.get_session_messages(memory.LEGACY_SESSION_ID)
        self.assertEqual([r["content"] for r in rows], ["Remember this", "Remembered"])
        self.assertEqual(rows[0]["timestamp"], "2026-01-01 00:00:00")
        self.assertEqual(len(memory.get_all_sessions()), 1)
        memory.delete_session(memory.LEGACY_SESSION_ID)
        memory.init_db()
        self.assertEqual(memory.get_all_sessions(), [])

    def test_session_sort_titles_foreign_keys_and_cascade(self):
        memory.init_db()
        first = memory.create_session("New chat")
        second = memory.create_session("Another chat")
        memory.add_message(first, "user", "  My\nnew idea  ", "voice")
        self.assertEqual(memory.get_all_sessions()[0]["session_id"], first)
        self.assertEqual(memory.get_session(first)["title"], "My new idea")
        self.assertEqual(memory.get_session_messages(first)[0]["modality"], "voice")
        with self.assertRaises(ValueError):
            memory.add_message("missing", "user", "hello", "text")
        with self.assertRaises(ValueError):
            memory.add_message(first, "user", "hello", "video")
        self.assertTrue(memory.delete_session(first))
        self.assertEqual(memory.get_session_messages(first), [])
        self.assertIsNotNone(memory.get_session(second))

    def test_llm_receives_only_selected_session_and_text_drops_speech_callback(self):
        with patch.object(assistant_module, "init_memory_bank"), \
             patch.object(assistant_module, "recall_facts", return_value="no facts"), \
             patch.object(assistant_module, "query_ollama", return_value={"content": "Thread answer"}) as query:
            assistant = assistant_module.MaximusAssistant()
            one, two = memory.create_session("One"), memory.create_session("Two")
            memory.add_message(two, "user", "PRIVATE OTHER THREAD", "text")
            speak = Mock()
            reply = assistant.process_input("my request", speak, session_id=one, modality="text")
            self.assertEqual(reply, "Thread answer")
            speak.assert_not_called()
            self.assertIsNone(query.call_args.kwargs["on_text"])
            history = query.call_args.args[0]
            self.assertNotIn("PRIVATE OTHER THREAD", str(history))
            self.assertEqual(history[-1], {"role": "user", "content": "my request"})
            self.assertEqual(len(memory.get_session_messages(one)), 2)
            self.assertEqual(len(memory.get_session_messages(two)), 1)

    def test_legacy_client_and_multiline_json_round_trip_reject_voice(self):
        memory.init_db()
        session = memory.create_session("Socket chat")
        with patch.object(assistant_module, "init_memory_bank"):
            assistant = assistant_module.MaximusAssistant()
        path = self.path / "ipc.sock"
        handler = Mock(side_effect=lambda text, sid: assistant.process_input(text, session_id=sid))
        server = TextIpcServer(lambda text: "legacy reply", path, session_handler=handler)
        server.start()
        self.addCleanup(server.stop)
        self.assertIn(":", send_session_command("time", session, path))
        handler.assert_called_with("time", session)
        self.assertEqual(len(memory.get_session_messages(session)), 2)
        # A JSON string transports newlines without prematurely ending the request.
        server.session_handler = lambda command, sid: command
        self.assertEqual(send_session_command("line one\nline two", session, path), "line one\nline two")
        for request, expected in [("hello", "legacy reply"),
                                  (json.dumps({"command": "time", "session_id": session, "modality": "voice"}), "text only")]:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                conn.settimeout(5)
                conn.connect(str(path))
                conn.sendall(request.encode() + b"\n")
                reply = conn.recv(8192).decode()
                self.assertIn(expected, reply)

    def test_silent_mode_blocks_announcements_microphone_and_default_speaker(self):
        import app.main as main
        with patch.object(main, "SILENT_MODE", True), patch.object(main.tts, "speak") as speak:
            main._announce("silence")
            speak.assert_not_called()
            self.assertIn("disabled", main._enable_microphone())
        with patch.dict("os.environ", {"MAXIMUS_SILENT": "1"}), patch.object(main.tts._speaker, "enabled", True):
            self.assertFalse(main.tts.available())
            self.assertFalse(main.tts.speak("must never play"))


if __name__ == "__main__":
    unittest.main()
