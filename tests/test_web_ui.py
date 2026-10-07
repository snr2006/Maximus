"""Real local IPC through the HTTP API; no microphone, TTS, tools, or LLM."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import web_ui
from core import assistant as assistant_module
from memory import db
from utils.ipc import TextIpcServer, send_session_command


class WebTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(directory.cleanup)
        path = Path(directory.name)
        db_patch = patch.object(db, "DB_PATH", path / "history.db")
        db_patch.start()
        self.addCleanup(db_patch.stop)
        self.client = TestClient(web_ui.app, base_url="http://127.0.0.1")
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.headers = {"X-Maximus-Token": web_ui.TOKEN}
        with patch.object(assistant_module, "init_memory_bank"):
            assistant = assistant_module.MaximusAssistant()
        self.socket_path = path / "daemon.sock"
        server = TextIpcServer(lambda text: "unused", self.socket_path,
            session_handler=lambda text, sid, **options: assistant.process_input(text, session_id=sid, **options))
        server.start()
        self.addCleanup(server.stop)
        transport = patch.object(web_ui, "send_session_command",
            side_effect=lambda text, sid, **options: send_session_command(text, sid, self.socket_path, **options))
        transport.start()
        self.addCleanup(transport.stop)

    def test_crud_and_chat_returns_saved_history_with_correct_session(self):
        created = self.client.post("/api/sessions", json={}, headers=self.headers)
        self.assertEqual(created.status_code, 201)
        sid = created.json()["session_id"]
        response = self.client.post(f"/api/sessions/{sid}/messages", json={"command": "time"}, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["session_id"], sid)
        self.assertFalse(response.json()["incognito"])
        messages = self.client.get(f"/api/sessions/{sid}/messages", headers=self.headers).json()
        self.assertEqual([m["role"] for m in messages], ["user", "assistant"])
        self.assertTrue(all(m["modality"] == "text" for m in messages))
        self.assertEqual(self.client.delete(f"/api/sessions/{sid}", headers=self.headers).status_code, 204)
        self.assertEqual(self.client.get(f"/api/sessions/{sid}/messages", headers=self.headers).status_code, 404)

    def test_html_markdown_code_highlight_copy_and_local_assets(self):
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(web_ui.TOKEN, page.text)
        for path in ("/assets/chat.js", "/assets/chat.css", "/assets/highlight.css"):
            self.assertEqual(self.client.get(path).status_code, 200)
        rendered = web_ui.MARKDOWN.render('**hello**\n\n```python\nprint("hello")\n```\n<script>alert(1)</script>\n[x](javascript:alert(1))')
        self.assertIn("<strong>hello</strong>", rendered)
        self.assertIn("copy-code", rendered)
        self.assertIn('class="', rendered)
        self.assertNotIn("<script>", rendered)
        self.assertNotIn('href="javascript:', rendered)
        self.assertIn("media-src 'none'", page.headers["content-security-policy"])

    def test_origin_token_host_validation_and_unavailable_daemon(self):
        self.assertEqual(self.client.get("/api/sessions").status_code, 403)
        self.assertEqual(self.client.get("/api/sessions", headers={**self.headers, "Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(self.client.get("/", headers={"Host": "evil.example"}).status_code, 400)
        sid = self.client.post("/api/sessions", json={}, headers=self.headers).json()["session_id"]
        self.assertEqual(self.client.post(f"/api/sessions/{sid}/messages", json={"command": "  "}, headers=self.headers).status_code, 422)
        with patch.object(web_ui, "send_session_command", side_effect=RuntimeError("Daemon unavailable")):
            response = self.client.post(f"/api/sessions/{sid}/messages", json={"command": "time"}, headers=self.headers)
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json()["detail"], "Daemon unavailable")

    def test_health_probe_has_no_memory_or_daemon_side_effects(self):
        with patch.object(db, "_connect", side_effect=AssertionError("health opened memory")), \
             patch.object(web_ui, "send_session_command", side_effect=AssertionError("health invoked daemon")):
            response = self.client.get("/health")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"service": "maximus-web", "transport": "unix"})
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(self.client.get("/health", headers={"Host": "evil.example"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
