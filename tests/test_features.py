"""Real file reloads and context preservation, with no GUI, media or audio."""

import copy
import json
import os
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from core import assistant as assistant_module
from core.persona import neutral_reply
from models import llm
from scripts.dev_watch import FeatureWatcher
from utils import features, tools


def script(value="old", *, name="sample_feature", scope="local", private=False):
    return f'''VALUE = {value!r}
def handle(text):
    return VALUE + ":" + text
FEATURE = {{
    "name": {name!r}, "description": "Read supplied text locally.",
    "parameters": {{"type": "object", "properties": {{"text": {{"type": "string"}}}}, "required": ["text"]}},
    "handler": handle, "scope": {scope!r}, "incognito_safe": {private!r}
}}
'''


class FeaturesTests(unittest.TestCase):
    def setUp(self):
        online = patch.object(assistant_module, "is_online", return_value=True)
        online.start()
        self.addCleanup(online.stop)
        directory = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.directory = self.root / "features"
        self.directory.mkdir()
        self.state = self.root / "docs/PROJECT_STATE.md"
        self.state.parent.mkdir()
        self.state.write_text("# State\n\n## Current Status\nExisting state.\n\n## Architecture Changes\n\n## Next Immediate Step\nKeep going.\n")
        self.manager = features.FeatureManager(self.directory, self.state, reserved=tools.TOOL_FUNCTIONS)
        self.path = self.directory / "sample.py"

    def load(self, value="old", **options):
        self.path.write_text(script(value, **options))
        return self.manager.reload_changed()

    def test_add_update_delete_and_immediate_architecture_record(self):
        self.assertEqual(self.load(), ["sample.py"])
        old = self.manager.snapshot()
        self.assertEqual(old.capabilities["sample_feature"].handler("input"), "old:input")
        state = self.state.read_text()
        self.assertIn("features/sample.py", state)
        self.assertIn("neutral", state)
        self.assertIn(old.capabilities["sample_feature"].digest, state)
        self.assertEqual(self.load("new"), ["sample.py"])
        self.assertEqual(self.manager.snapshot().capabilities["sample_feature"].handler("input"), "new:input")
        self.assertEqual(old.capabilities["sample_feature"].handler("input"), "old:input")
        self.path.unlink()
        self.assertEqual(self.manager.reload_changed(), ["sample.py"])
        self.assertFalse(self.manager.snapshot().capabilities)
        self.assertIn("No dynamic capabilities", self.state.read_text())
        self.assertIn("Keep going.", self.state.read_text())

    def test_same_timestamp_same_size_saves_do_not_use_stale_bytecode(self):
        self.load("old")
        stat = self.path.stat()
        self.path.write_text(script("new"))
        os.utime(self.path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(self.manager.reload_changed(), ["sample.py"])
        self.assertEqual(self.manager.snapshot().capabilities["sample_feature"].handler("x"), "new:x")

    def test_invalid_import_schema_or_duplicate_keeps_good_version_and_docs(self):
        self.load()
        old, state = self.manager.snapshot(), self.state.read_text()
        invalid = ["def incomplete(\n", "raise RuntimeError('broken import')", "raise SystemExit(1)",
                   script(name="open_url"), script(scope="bogus"),
                   script().replace('"handler": handle', '"handler": 3'),
                   script().replace('{"type": "string"}', '3'),
                   script().replace('def handle(text):', 'async def handle(text):'),
                   script().replace('return VALUE + ":" + text', 'yield text'),
                   script().replace('"required": ["text"]', '"required": []')]
        for source in invalid:
            with self.subTest(source=source[:45]):
                self.path.write_text(source)
                self.assertEqual(self.manager.reload_changed(), [])
                self.assertIs(self.manager.snapshot(), old)
                self.assertEqual(self.state.read_text(), state)
        self.path.write_text(script())
        (self.directory / "duplicate.py").write_text(script())
        self.assertEqual(self.manager.reload_changed(), [])
        self.assertEqual(len(self.manager.snapshot().capabilities), 1)

    def test_document_failure_prevents_publish_and_recovers_on_next_scan(self):
        self.load()
        old = self.manager.snapshot()
        self.path.write_text(script("new"))
        with patch.object(self.manager, "_document", side_effect=PermissionError("locked")):
            self.assertEqual(self.manager.reload_changed(), [])
            self.assertIs(self.manager.snapshot(), old)
        self.assertEqual(self.manager.reload_changed(), ["sample.py"])
        self.assertEqual(self.manager.snapshot().capabilities["sample_feature"].handler("x"), "new:x")

    def test_documentation_is_written_before_a_capability_becomes_available(self):
        document = self.manager._document
        observed = []
        def record(candidate):
            observed.append(dict(self.manager.snapshot().capabilities))
            document(candidate)
        with patch.object(self.manager, "_document", side_effect=record):
            self.load()
        self.assertEqual(observed, [{}])
        self.assertIn("sample_feature", self.manager.snapshot().capabilities)

    def test_unchanged_source_does_not_rewrite_state(self):
        self.load()
        with patch.object(self.manager, "_document", side_effect=AssertionError("redundant write")):
            self.assertEqual(self.manager.reload_changed(), [])

    def test_symlinks_and_unrelated_files_are_not_imported(self):
        target = self.root / "external.py"
        target.write_text("raise AssertionError('not a feature')")
        self.path.symlink_to(target)
        (self.directory / "_helper.py").write_text(target.read_text())
        (self.directory / "notes.txt").write_text(target.read_text())
        self.assertEqual(self.manager.reload_changed(), [])

    def test_schema_copy_and_scope_privacy_filters(self):
        self.load(scope="web_research", private=True)
        snapshot = self.manager.snapshot()
        self.assertEqual(snapshot.schemas(1, False), [])
        self.assertEqual(snapshot.schemas(2, False), [])
        schema = snapshot.schemas(3, True)
        schema[0]["function"]["name"] = "mutated"
        self.assertEqual(snapshot.schemas(3, True)[0]["function"]["name"], "sample_feature")
        self.load(scope="personal_memory", private=False)
        self.assertEqual(self.manager.snapshot().schemas(1, True), [])
        self.assertIsNotNone(self.manager.snapshot().policy_error("sample_feature", 1, True))

    def test_default_features_are_denied_in_incognito(self):
        self.load()
        self.assertEqual(self.manager.snapshot().schemas(1, True), [])
        with patch.object(features, "_manager", self.manager), \
             patch.object(assistant_module, "execute_tool_call") as dispatch, \
             patch.object(assistant_module, "query_ollama", side_effect=[
                 {"tool_calls": [{"function": {"name": "sample_feature", "arguments": {"text": "private"}}}]},
                 {"content": "This feature is unavailable in a private chat."}]), \
             patch.object(assistant_module, "recall_facts", side_effect=AssertionError("fact read")), \
             patch.object(assistant_module, "get_recent_history", side_effect=AssertionError("history read")):
            assistant_module.MaximusAssistant.__new__(assistant_module.MaximusAssistant)._ask_llm(
                "What can this feature do?", incognito=True, context=[{"role": "user", "content": "private"}])
        dispatch.assert_not_called()

    def test_in_flight_llm_rounds_keep_old_handler_and_full_ram_context(self):
        self.load(private=True)
        current = self.manager.snapshot()
        seen, results = [], []
        original = tools.execute_tool_call
        def execute(name, arguments):
            result = original(name, arguments)
            results.append(result)
            return result
        def model(messages, **options):
            seen.append(copy.deepcopy(messages))
            if len(seen) == 1:
                self.load("new", private=True)  # Save during an active LLM turn.
                return {"role": "assistant", "tool_calls": [{"function": {"name": "sample_feature", "arguments": {"text": "current"}}}]}
            return {"content": "The result uses the current request's pinned version."}
        context = [{"role": "user", "content": "Earlier RAM context"},
                   {"role": "assistant", "content": "Earlier answer"},
                   {"role": "user", "content": "Analyze this text"}]
        with patch.object(features, "_manager", self.manager), \
             patch.object(assistant_module, "query_ollama", side_effect=model), \
             patch.object(assistant_module, "execute_tool_call", side_effect=execute), \
             patch.object(assistant_module, "recall_facts", side_effect=AssertionError("fact read")), \
             patch.object(assistant_module, "get_recent_history", side_effect=AssertionError("saved history")):
            reply = assistant_module.MaximusAssistant.__new__(assistant_module.MaximusAssistant)._ask_llm(
                "Analyze this text", incognito=True, context=context)
            self.assertEqual(tools.execute_tool_call("sample_feature", {"text": "next"}), "new:next")
        self.assertEqual(results, ["old:current"])
        self.assertIn("pinned version", reply)
        self.assertEqual(seen[0][-3:], context)
        self.assertEqual(seen[1][-2:], [{"role": "assistant", "tool_calls": [{"function": {
            "name": "sample_feature", "arguments": {"text": "current"}}}], "content": ""},
            {"role": "tool", "tool_name": "sample_feature", "content": "old:current"}])
        self.assertEqual(current.capabilities["sample_feature"].handler("still"), "old:still")

    def test_watchdog_add_atomic_save_and_delete_integrate_without_restart(self):
        watcher = FeatureWatcher(self.manager, delay=0.03, interval=0.1)
        self.addCleanup(watcher.stop)
        watcher.start()
        def wait_for(predicate):
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                if predicate():
                    return
                time.sleep(0.02)
            self.fail("file change did not integrate")
        with patch("subprocess.run", side_effect=AssertionError("no service restart")):
            self.path.write_text(script())
            wait_for(lambda: "sample_feature" in self.manager.snapshot().capabilities)
            replacement = self.directory / "save.tmp"
            replacement.write_text(script("new"))
            replacement.replace(self.path)
            wait_for(lambda: self.manager.snapshot().capabilities["sample_feature"].handler("x") == "new:x")
            self.path.unlink()
            wait_for(lambda: not self.manager.snapshot().capabilities)
        self.assertIn("No dynamic capabilities", self.state.read_text())

    def test_builtin_registry_and_daemon_state_do_not_change(self):
        from app import main
        original = (dict(tools.TOOL_FUNCTIONS), copy.deepcopy(tools.AVAILABLE_TOOLS), main.get_state())
        with patch.object(main, "request_cancellation", side_effect=AssertionError("cancelled")), \
             patch.object(main, "unload_model", side_effect=AssertionError("unloaded")):
            self.load()
            self.load("new")
        self.assertEqual(original, (dict(tools.TOOL_FUNCTIONS), tools.AVAILABLE_TOOLS, main.get_state()))

    def test_feature_results_and_handler_exits_do_not_break_tool_loop(self):
        with patch.object(features, "_manager", self.manager):
            self.path.write_text(script().replace('return VALUE + ":" + text', 'return {"text": text}'))
            self.manager.reload_changed()
            self.assertEqual(json.loads(tools.execute_tool_call("sample_feature", {"text": "result"})),
                             {"text": "result"})
            self.path.write_text(script().replace('return VALUE + ":" + text', 'raise SystemExit(1)'))
            self.manager.reload_changed()
            self.assertIn("Error running feature", tools.execute_tool_call("sample_feature", {"text": "result"}))

    def test_explicit_feature_call_requires_a_fresh_result_not_a_cached_answer(self):
        self.load("new", private=True)
        responses = [
            {"content": "The previous feature version was old."},
            {"role": "assistant", "tool_calls": [{"function": {"name": "sample_feature", "arguments": {"text": "x"}}}]},
            {"content": "The current feature version is new."},
        ]
        with patch.object(features, "_manager", self.manager), \
             patch.object(assistant_module, "query_ollama", side_effect=responses) as model:
            reply = assistant_module.MaximusAssistant.__new__(assistant_module.MaximusAssistant)._ask_llm(
                "Use sample_feature with text x", incognito=True, context=[{"role": "assistant", "content": "old:x"}])
        self.assertEqual(model.call_count, 3)
        self.assertIn("current feature version is new", reply)
        self.assertIn('"tool_name": "sample_feature"', json.dumps(model.call_args.args[0]))


class NeutralPersonaTests(unittest.TestCase):
    def test_removing_an_address_cannot_produce_an_empty_reply(self):
        with patch.object(assistant_module, "query_ollama", return_value={"content": "Sire,"}):
            reply = assistant_module.MaximusAssistant.__new__(assistant_module.MaximusAssistant)._ask_llm(
                "Explain this concept", incognito=True, context=[{"role": "user", "content": "Explain this concept"}])
        self.assertTrue(reply.strip())
        self.assertNotIn("Sire", reply)

    def test_prompt_is_neutral_and_addresses_are_removed(self):
        self.assertIn("completely neutral", llm.SYSTEM_PROMPT)
        self.assertNotIn("British flavour", llm.SYSTEM_PROMPT)
        self.assertNotIn("Use honorifics occasionally", llm.SYSTEM_PROMPT)
        self.assertEqual(neutral_reply("Sire, the request is complete, Boss."), "the request is complete.")
        self.assertEqual(neutral_reply("Bro, here is the answer."), "here is the answer.")
        self.assertEqual(neutral_reply("Sire, use `df`. Boss, the code stays intact."), "use `df`. the code stays intact.")
        self.assertEqual(assistant_module.EMPTY_REPLY_FALLBACK, "Done. I've taken care of that.")

    def test_quoted_titles_and_code_are_preserved(self):
        text = '> "Sire, this is quoted."\n\n```text\nBoss, code sample.\n```\n`Sire, inline code.`\nThe word Boss is part of this explanation.'
        self.assertEqual(neutral_reply(text), text)


if __name__ == "__main__":
    unittest.main()
