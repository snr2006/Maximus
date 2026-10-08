"""Three-tier browser boundaries; LLM, tool execution, storage and audio are mocked."""

import copy
import unittest
import uuid
from unittest.mock import Mock, patch

from core import assistant as assistant_module
from memory import db


BROWSER_NAMES = {"play_media", "smart_open", "open_url", "open_new_tab", "search_web", "fetch_web_info"}
LOCAL_NAMES = {"get_system_status", "run_shell_command", "control_media", "open_target",
               "open_app", "close_app_or_window", "install_or_update_app"}
UNCONFIRMED = "I couldn't complete that action. No action was confirmed."


def tool_response(name, **arguments):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"function": {"name": name, "arguments": arguments}}]}


def schema_names(model_call):
    return {tool["function"]["name"] for tool in model_call.kwargs["tools"]}


class IntentTierBoundaryTests(unittest.TestCase):
    def test_classification_follows_explicit_intent_without_keyword_only_launches(self):
        cases = {
            1: ["Explain binary search", "What is photosynthesis?", "What is news?",
                "Write a Python function to sort a list", "How do I open a website in Chrome?",
                "What is my Mac's current system status?", "Pause", "Resume", "Play",
                "Play current track", "Play the current song", "Next song", "Previous song",
                "Search my files for report.pdf", "Search this Python list for a value"],
            2: ["Open nykaa website", "Go to https://example.com", "Play Bohemian Rhapsody",
                "Start playing a relaxing piano video", "Open the latest news website",
                "Play the latest news video"],
            3: ["Search the web for Python documentation", "Research the latest AI developments",
                "Write a summary of current news",
                "What are the latest news headlines?", "Read https://example.com and summarize it",
                "Read example.com", "Summarize example.com", "Fetch data from example.com",
                "Extract prices from amazon.in", "What's the current price of Bitcoin?",
                "What is the latest version of Python?", "Who is the current CEO of OpenAI?",
                "Open example.com and summarize the page"],
        }
        for expected, prompts in cases.items():
            for prompt in prompts:
                with self.subTest(prompt=prompt):
                    self.assertEqual(assistant_module.classify_web_intent(prompt), expected)

    def test_browser_gate_enforces_tiers_and_keeps_native_tools_available(self):
        permitted = {1: set(), 2: {"play_media", "smart_open", "open_url", "open_new_tab"},
                     3: {"search_web", "fetch_web_info"}}
        for tier in (1, 2, 3):
            for name in BROWSER_NAMES:
                with self.subTest(tier=tier, name=name):
                    self.assertEqual(assistant_module._browser_tool_allowed(name, {}, tier),
                                     name in permitted[tier])
            native_calls = [
                ("get_system_status", {}), ("run_shell_command", {"command": "uptime"}),
                ("control_media", {"action": "pause"}), ("open_target", {"target": "~/Downloads"}),
                ("open_app", {"app_name": "Calculator"}),
                ("close_app_or_window", {"mode": "tab", "target": "Google Chrome"}),
                ("install_or_update_app", {"app_name": "visual-studio-code", "action": "update"}),
            ]
            for name, arguments in native_calls:
                with self.subTest(tier=tier, native=name):
                    self.assertTrue(assistant_module._browser_tool_allowed(name, arguments, tier))

    def test_local_openers_cannot_bypass_browser_gate_for_obvious_web_targets(self):
        calls = [
            ("open_target", {"target": "https://example.com"}),
            ("open_target", {"target": "nykaa"}),
            ("open_app", {"app_name": "Google Chrome"}),
            ("open_target", {"target": "/tmp/page.html"}),
            ("open_target", {"target": "/tmp/site.webloc"}),
            ("open_target", {"target": "/tmp/site.url"}),
        ]
        for name, arguments in calls:
            for tier in (1, 2, 3):
                with self.subTest(name=name, arguments=arguments, tier=tier):
                    self.assertEqual(assistant_module._browser_tool_allowed(name, arguments, tier),
                                     tier == 2)


class IntentTierExecutionTests(unittest.TestCase):
    def setUp(self):
        online = patch.object(assistant_module, "is_online", return_value=True)
        online.start()
        self.addCleanup(online.stop)
        self.assistant = object.__new__(assistant_module.MaximusAssistant)
        self.private_id = "incognito-" + str(uuid.uuid4())

    def answer(self, prompt, callback=None, history=None):
        return self.assistant.process_input(prompt, callback, session_id=self.private_id,
                                            incognito=True, history=history or [], modality="text")

    def test_general_knowledge_has_no_browser_schemas_and_retains_local_tools(self):
        cases = [("Explain binary search", "Binary search halves a sorted search interval."),
                 ("Search this Python list for a value", "Use value in items to test list membership.")]
        for prompt, answer in cases:
            with self.subTest(prompt=prompt):
                with (patch.object(assistant_module, "query_ollama", return_value={"content": answer}) as model,
                      patch.object(assistant_module, "execute_tool_call") as execute):
                    self.assertEqual(self.answer(prompt), answer)
                names = schema_names(model.call_args)
                self.assertFalse(names.intersection(BROWSER_NAMES))
                self.assertTrue(LOCAL_NAMES.issubset(names))
                self.assertFalse(names.intersection({"remember_fact", "recall_facts"}))
                execute.assert_not_called()

    def test_unadvertised_browser_call_is_blocked_then_local_answer_is_delivered(self):
        answer = "Binary search repeatedly halves a sorted search interval."
        with (patch.object(assistant_module, "query_ollama", side_effect=[
                  tool_response("search_web", query="binary search"), {"content": answer}]) as model,
              patch.object(assistant_module, "execute_tool_call") as execute):
            self.assertEqual(self.answer("Explain binary search"), answer)
        execute.assert_not_called()
        messages = model.call_args.args[0]
        blocked = [message for message in messages if message.get("tool_name") == "search_web"]
        self.assertEqual(len(blocked), 1)
        self.assertTrue(blocked[0]["content"].startswith("Error"))

    def test_direct_opening_advertises_only_launch_browser_tools_and_returns_natural_reply(self):
        receipt = "Success: Opened https://www.nykaa.com in Google Chrome."
        with (patch.object(assistant_module, "query_ollama", side_effect=[
                  tool_response("open_url", url="nykaa"), {"content": "Nykaa is now open."}]) as model,
              patch.object(assistant_module, "execute_tool_call", return_value=receipt) as execute):
            self.assertEqual(self.answer("Open nykaa website"), "Nykaa is now open.")
        names = schema_names(model.call_args_list[0])
        self.assertEqual(names.intersection(BROWSER_NAMES), {"play_media", "smart_open", "open_url", "open_new_tab"})
        self.assertTrue(LOCAL_NAMES.issubset(names))
        execute.assert_called_once_with("open_url", {"url": "nykaa"})

    def test_research_advertises_reading_tools_and_requires_a_fresh_reading_receipt(self):
        answer = "The latest headlines are supported by the retrieved news sources."
        with (patch.object(assistant_module, "query_ollama", side_effect=[
                  {"content": "The latest headlines are already known."},
                  tool_response("search_web", query="latest news headlines"),
                  {"content": answer}]) as model,
              patch.object(assistant_module, "execute_tool_call", return_value="Chrome snapshot: news sources") as execute):
            self.assertEqual(self.answer("What are the latest news headlines?"), answer)
        self.assertEqual(model.call_count, 3)
        names = schema_names(model.call_args_list[0])
        self.assertEqual(names.intersection(BROWSER_NAMES), {"search_web", "fetch_web_info"})
        self.assertTrue(LOCAL_NAMES.issubset(names))
        execute.assert_called_once_with("search_web", {"query": "latest news headlines"})

    def test_system_or_shell_receipts_cannot_confirm_research(self):
        for name, arguments in (("get_system_status", {}), ("run_shell_command", {"command": "date"})):
            with (self.subTest(name=name),
                  patch.object(assistant_module, "query_ollama", side_effect=[
                      tool_response(name, **arguments), {"content": "Current news is confirmed."},
                      {"content": "Current news is confirmed."}]),
                  patch.object(assistant_module, "execute_tool_call", return_value="Local status result") as execute):
                self.assertEqual(self.answer("What are the latest news headlines?"), UNCONFIRMED)
                execute.assert_called_once_with(name, arguments)

    def test_unrelated_shell_receipt_cannot_confirm_direct_website_opening(self):
        with (patch.object(assistant_module, "query_ollama", side_effect=[
                  tool_response("run_shell_command", command="uptime"),
                  {"content": "Nykaa is now open."}, {"content": "I opened Nykaa."}]),
              patch.object(assistant_module, "execute_tool_call", return_value="up 3 days") as execute):
            self.assertEqual(self.answer("Open nykaa website"), UNCONFIRMED)
        execute.assert_called_once_with("run_shell_command", {"command": "uptime"})

    def test_existing_system_shell_and_current_media_controls_still_execute(self):
        cases = [
            ("Check my system status", "get_system_status", {}, "CPU: idle", "The CPU is idle."),
            ("Run uptime", "run_shell_command", {"command": "uptime"}, "up 3 days", "The Mac has been up 3 days."),
            ("Pause", "control_media", {"action": "pause"}, "Sent 'pause' to Music.", "Paused the current media."),
            ("Resume", "control_media", {"action": "play"}, "Sent 'play' to Music.", "Resumed the current media."),
            ("Play", "control_media", {"action": "play"}, "Sent 'play' to Music.", "Resumed the current media."),
            ("Play current track", "control_media", {"action": "play"}, "Sent 'play' to Music.", "Resumed the current media."),
            ("Play the current song", "control_media", {"action": "play"}, "Sent 'play' to Music.", "Resumed the current media."),
            ("Next song", "control_media", {"action": "next"}, "Sent 'next' to Music.", "Advanced to the next song."),
            ("Previous song", "control_media", {"action": "previous"}, "Sent 'previous' to Music.", "Returned to the previous song."),
            ("Search my files for report.pdf", "run_shell_command", {"command": "ls ~/Downloads"},
             "report.pdf", "The Downloads listing contains report.pdf."),
        ]
        for prompt, name, arguments, result, answer in cases:
            with (self.subTest(prompt=prompt),
                  patch.object(assistant_module, "query_ollama", side_effect=[
                      tool_response(name, **arguments), {"content": answer}, {"content": answer}]) as model,
                  patch.object(assistant_module, "execute_tool_call", return_value=result) as execute):
                self.assertEqual(self.answer(prompt), answer)
                execute.assert_called_once_with(name, arguments)
                self.assertTrue(LOCAL_NAMES.issubset(schema_names(model.call_args_list[0])))

    def test_native_app_receipt_cannot_confirm_named_song_playback(self):
        with (patch.object(assistant_module, "query_ollama", side_effect=[
                  tool_response("open_app", app_name="Music"),
                  {"content": "The requested song is playing."},
                  {"content": "The requested song is playing."}]),
              patch.object(assistant_module, "execute_tool_call", return_value="Opened and activated Music.") as execute):
            self.assertEqual(self.answer("Play Bohemian Rhapsody"), UNCONFIRMED)
        execute.assert_called_once_with("open_app", {"app_name": "Music"})

    def test_private_context_and_text_silence_survive_browser_policy_repair(self):
        history = [{"role": "user", "content": "My private codeword is Orbit"},
                   {"role": "assistant", "content": "Understood."}]
        captured = []
        responses = iter([tool_response("search_web", query="codeword"), {"content": "Orbit"}])
        def query(messages, tools, on_text):
            captured.append((copy.deepcopy(messages), copy.deepcopy(tools), on_text))
            return next(responses)
        speech = Mock()
        with (patch.object(db, "_connect", side_effect=AssertionError("SQLite accessed")),
              patch.object(assistant_module, "recall_facts", side_effect=AssertionError("Fact bank accessed")),
              patch.object(assistant_module, "query_ollama", side_effect=query),
              patch.object(assistant_module, "execute_tool_call") as execute):
            self.assertEqual(self.answer("What is my codeword?", speech, history), "Orbit")
        execute.assert_not_called()
        speech.assert_not_called()
        self.assertEqual(captured[0][0][-3:], history + [{"role": "user", "content": "What is my codeword?"}])
        self.assertEqual([message["role"] for message in captured[0][0][:2]], ["system", "system"])
        self.assertIn("Incognito Mode", captured[0][0][0]["content"])
        for _, tools, callback in captured:
            self.assertIsNone(callback)
            self.assertFalse({tool["function"]["name"] for tool in tools}.intersection(
                BROWSER_NAMES | {"remember_fact", "recall_facts"}))


if __name__ == "__main__":
    unittest.main()
