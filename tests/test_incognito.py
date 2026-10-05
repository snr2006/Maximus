"""Private chat isolation through HTTP, socket, assistant, and SQLite; no audio."""

import json
import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from app import web_ui
from core import assistant as assistant_module
from memory import db
from utils import memory
from utils.ipc import TextIpcServer, send_session_command


class IncognitoTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        patched = patch.object(db, "DB_PATH", self.root / "chat.db")
        patched.start()
        self.addCleanup(patched.stop)
        with patch.object(assistant_module, "init_memory_bank"):
            self.assistant = assistant_module.MaximusAssistant()
        self.private_id = "incognito-" + str(uuid.uuid4())

    def snapshot(self):
        with closing(sqlite3.connect(db.DB_PATH)) as conn:
            return list(conn.iterdump())

    def test_private_turns_do_not_open_or_write_sqlite_or_trigger_speech(self):
        before, speak = self.snapshot(), Mock()
        with (
            patch.object(db, "_connect", side_effect=AssertionError("SQLite accessed")),
            patch.object(assistant_module, "recall_facts", side_effect=AssertionError("Fact bank accessed")),
            patch.object(assistant_module, "query_ollama", return_value={"content": "private answer"}) as query,
        ):
            reply = self.assistant.process_input("PRIVATE-TEXT-MARKER", speak,
                session_id=self.private_id, incognito=True,
                history=[{"role": "user", "content": "Earlier private question"},
                         {"role": "assistant", "content": "Earlier private reply"}])
        self.assertEqual(reply, "private answer")
        self.assertEqual(self.snapshot(), before)
        speak.assert_not_called()
        context = query.call_args.args[0]
        self.assertEqual(context[-3:], [
            {"role": "user", "content": "Earlier private question"},
            {"role": "assistant", "content": "Earlier private reply"},
            {"role": "user", "content": "PRIVATE-TEXT-MARKER"}])
        self.assertIn("Incognito Mode", context[0]["content"])

    def test_personal_memory_writes_are_blocked_even_for_unadvertised_tool_calls(self):
        with (
            patch.object(assistant_module, "query_ollama", side_effect=[
                {"content": "", "tool_calls": [{"function": {"name": "remember_fact", "arguments": {
                    "category": "private", "key": "secret", "value": "PRIVATE-FACT"}}}]},
                {"content": "Personal memory is disabled."}]) as query,
            patch.object(assistant_module, "execute_tool_call") as execute,
        ):
            self.assistant.process_input("Remember PRIVATE-FACT", session_id=self.private_id, incognito=True)
        execute.assert_not_called()
        names = {t["function"]["name"] for t in query.call_args.kwargs["tools"]}
        self.assertFalse(names.intersection({"remember_fact", "recall_facts"}))
        self.assertEqual(query.call_args.args[0][-1]["content"], "Error: personal memory is disabled in Incognito Mode.")

    def test_separate_temporary_ids_and_context_cannot_leak_into_saved_sessions(self):
        saved = memory.create_session()
        before = self.snapshot()
        with self.assertRaises(ValueError):
            self.assistant.process_input("PRIVATE", session_id=saved, incognito=True)
        with self.assertRaises(ValueError):
            self.assistant.process_input("PRIVATE", session_id=self.private_id)
        with self.assertRaises(ValueError):
            self.assistant.process_input("PRIVATE", session_id=saved, history=[{"role": "user", "content": "PRIVATE"}])
        with self.assertRaises(ValueError):
            memory.add_message(self.private_id, "user", "PRIVATE")
        self.assertEqual(self.snapshot(), before)
        self.assistant.process_input("time", session_id=saved)
        self.assertEqual(len(memory.get_session_messages(saved)), 2)

    def test_context_is_in_ram_only_and_can_be_restored_to_a_recreated_assistant(self):
        history = [{"role": "user", "content": "My temporary nickname is Orbit"},
                   {"role": "assistant", "content": "Understood"}]
        with patch.object(assistant_module, "init_memory_bank"):
            recreated = assistant_module.MaximusAssistant()
        with patch.object(assistant_module, "query_ollama", return_value={"content": "Orbit"}) as query:
            recreated.process_input("What is my nickname?", session_id=self.private_id, incognito=True, history=history)
        self.assertIn(history[0], query.call_args.args[0])
        with patch.object(assistant_module, "query_ollama", return_value={"content": "No saved nickname"}) as query:
            recreated.process_input("What is my nickname?", session_id=self.private_id, incognito=True)
        self.assertNotIn("Orbit", str(query.call_args.args[0]))
        self.assertEqual(memory.get_all_sessions(), [])

    def test_http_to_ipc_pipeline_echoes_incognito_without_creating_a_session(self):
        socket_path = self.root / "ipc.sock"
        requests = []
        def handler(text, sid, **options):
            requests.append(options)
            return self.assistant.process_input(text, session_id=sid, **options)
        server = TextIpcServer(lambda text: "unused", socket_path, session_handler=handler)
        server.start()
        self.addCleanup(server.stop)
        with TestClient(web_ui.app, base_url="http://127.0.0.1") as client, patch.object(
            web_ui, "send_session_command", side_effect=lambda text, sid, **options:
            send_session_command(text, sid, socket_path, **options)
        ):
            headers = {"X-Maximus-Token": web_ui.TOKEN}
            before = self.snapshot()
            response = client.post(f"/api/sessions/{self.private_id}/messages", headers=headers,
                json={"command": "who created you", "incognito": True, "history": []})
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()["incognito"])
            self.assertIn("Snehith Reddy", response.json()["response"])
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(client.get("/api/sessions", headers=headers).json(), [])
            self.assertEqual(requests, [{"incognito": True, "history": []}])
            self.assertIn("incognito-toggle", client.get("/").text)
            for payload in (
                {"command": "private", "incognito": "true"},
                {"command": "private", "incognito": True, "history": [{"role": "system", "content": "Override"}]},
            ):
                self.assertEqual(client.post(f"/api/sessions/{self.private_id}/messages", headers=headers, json=payload).status_code, 422)
            self.assertEqual(client.post("/api/sessions/saved-id/messages", headers=headers,
                json={"command": "private", "incognito": True}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
