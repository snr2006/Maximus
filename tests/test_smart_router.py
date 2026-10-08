"""Intent routing and fabricated-action protection; all GUI/audio/LLM calls mocked."""

import subprocess
import unittest
import uuid
from unittest.mock import Mock, patch

from core import assistant as assistant_module
from models import llm
from utils import mac_automation as automation, tools


def call(name="smart_open", **arguments):
    return {"role": "assistant", "content": "I already opened it.", "tool_calls": [
        {"function": {"name": name, "arguments": arguments}}]}


class SmartRouterTests(unittest.TestCase):
    def test_intents_encode_queries_resolve_known_brands_and_keep_ambiguous_fallbacks(self):
        cases = [
            ("nykaa", "website", "https://www.nykaa.com"),
            ("Steam website", "website", "https://store.steampowered.com"),
            (" exams mlrit ", "website", "https://www.google.com/search?q=exams%20mlrit"),
            ("C++ tips & tricks/2026", "website", "https://www.google.com/search?q=C%2B%2B%20tips%20%26%20tricks%2F2026"),
            ("nykaa.com", "website", "https://nykaa.com"),
            ("http://nykaa.com", "website", "https://nykaa.com"),
            ("exams.mlrit.ac.in/results?q=a b", "website", "https://exams.mlrit.ac.in/results?q=a%20b"),
            ("https://example.com/?q=10%25", "website", "https://example.com/?q=10%25"),
            ("http://127.0.0.1:8000/", "website", "http://127.0.0.1:8000/"),
        ]
        with (patch.object(automation.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run,
              patch.object(automation, "_osascript") as script,
              patch.object(automation, "play_youtube_media") as media):
            for query, intent, expected in cases:
                with self.subTest(query=query, intent=intent):
                    receipt = tools.execute_tool_call("smart_open", {"query": query, "intent": intent})
                    self.assertTrue(receipt.startswith("Success:"))
                    self.assertNotIn("playing", receipt)
                    self.assertEqual(run.call_args.args[0], ["/usr/bin/open", "-a", "Google Chrome", expected])
                    self.assertFalse(run.call_args.kwargs["check"])
                    self.assertNotIn("shell", run.call_args.kwargs)
            script.assert_not_called()
            media.assert_not_called()

    def test_invalid_intent_or_url_does_not_execute_and_failure_is_truthful(self):
        with patch.object(automation.subprocess, "run") as run:
            for query, intent in [("song", "audio"), ("", "music"), (None, "website"),
                                  ("javascript:alert(1)", "website"),
                                  ("https://name:secret@example.com", "website"), ("bad\nquery", "video")]:
                self.assertTrue(automation.smart_open(query, intent).startswith("Error:"))
            run.assert_not_called()
        with patch.object(automation.subprocess, "run", return_value=subprocess.CompletedProcess([], 1)):
            self.assertEqual(automation.smart_open("nykaa", "website"), "Error: I couldn't open Google Chrome right now.")

    def test_registry_and_prompt_enforce_intents_without_platform_clarification(self):
        schema = next(t["function"] for t in tools.AVAILABLE_TOOLS if t["function"]["name"] == "smart_open")
        self.assertEqual(schema["parameters"]["properties"]["intent"]["enum"], ["music", "video", "website"])
        self.assertEqual(schema["parameters"]["required"], ["query", "intent"])
        self.assertIn("CRITICAL: If the user asks to play ANY song, open ANY website, or search ANY topic, you MUST invoke the associated tool. NEVER generate a text response claiming you opened something without actually calling the tool first.", llm.SYSTEM_PROMPT)
        self.assertNotIn("Which Google Chrome profile should I use?", llm.SYSTEM_PROMPT)


class ActionVerificationTests(unittest.TestCase):
    def setUp(self):
        online = patch.object(assistant_module, "is_online", return_value=True)
        online.start()
        self.addCleanup(online.stop)
        # Incognito process_input must not touch persistent state; init is unnecessary.
        self.assistant = object.__new__(assistant_module.MaximusAssistant)
        self.private_id = "incognito-" + str(uuid.uuid4())

    def answer(self, prompt, callback=None, modality="text", history=None):
        return self.assistant.process_input(prompt, callback, session_id=self.private_id,
                                            incognito=True, history=history or [], modality=modality)

    def test_false_success_is_withheld_then_repaired_by_a_real_tool_call(self):
        for modality in ("text", "voice"):
            callback = Mock()
            receipt = "Success: Opened Google search results in Google Chrome."
            with (self.subTest(modality=modality),
                  patch.object(assistant_module, "query_ollama", side_effect=[
                      {"content": "Opened Nykaa. Anything else?"},
                      call(query="nykaa", intent="website"),
                      {"content": "Nykaa.com is already open!"}]) as model,
                  patch.object(assistant_module, "execute_tool_call", return_value=receipt) as execute):
                reply = self.answer("Please open nykaa", callback, modality=modality,
                                    history=[{"role": "assistant", "content": "Nykaa is already open."}])
                self.assertEqual(reply, "I've opened the Google search results in Chrome.")
                execute.assert_called_once_with("smart_open", {"query": "nykaa", "intent": "website"})
                self.assertTrue(all(c.kwargs["on_text"] is None for c in model.call_args_list))
                if modality == "text":
                    callback.assert_not_called()
                else:
                    callback.assert_called_once_with(reply)

    def test_repeat_hallucination_or_unrelated_tool_cannot_count_as_execution(self):
        with (patch.object(assistant_module, "query_ollama", side_effect=[
                  call("get_system_status"), {"content": "Done."}, {"content": "YouTube is now open."}]),
              patch.object(assistant_module, "execute_tool_call", return_value="CPU is idle")):
            reply = self.answer("Open youtube")
            self.assertEqual(reply, "I couldn't complete that action. No action was confirmed.")

    def test_failed_tool_cannot_be_rewritten_as_success(self):
        failure = "Error: I couldn't open Google Chrome right now."
        with (patch.object(assistant_module, "query_ollama", side_effect=[
                  call(query="exams mlrit", intent="website"), {"content": "I opened the portal."}]),
              patch.object(assistant_module, "execute_tool_call", return_value=failure)):
            self.assertEqual(self.answer("Open exams mlrit"), "I couldn't complete that request just now. Please try again.")

    def test_search_receipt_cannot_be_rewritten_as_started_playback(self):
        receipt = "Success: Opened YouTube results in Google Chrome. Select a video to start playback."
        with (patch.object(assistant_module, "query_ollama", side_effect=[
                  call(query="favorite song", intent="music"), {"content": "Your song is playing now."}]),
              patch.object(assistant_module, "execute_tool_call", return_value=receipt)):
            self.assertEqual(self.answer("Play favorite song"), "I've opened the YouTube search results in Chrome.")

    def test_missing_target_can_be_clarified_without_fabrication_or_execution(self):
        with (patch.object(assistant_module, "query_ollama", return_value={"content": "Which song would you like?"}),
              patch.object(assistant_module, "execute_tool_call") as execute):
            self.assertEqual(self.answer("Play a song"), "Which song would you like?")
            execute.assert_not_called()

    def test_completed_open_is_reported_even_if_final_generation_disconnects(self):
        receipt = "Success: Opened Google search results in Google Chrome."
        with (patch.object(assistant_module, "query_ollama", side_effect=[
                  call(query="nykaa", intent="website"), llm.OllamaError("disconnected")]),
              patch.object(assistant_module, "execute_tool_call", return_value=receipt)):
            self.assertEqual(self.answer("Open nykaa"), "I've opened the Google search results in Chrome.")


if __name__ == "__main__":
    unittest.main()
