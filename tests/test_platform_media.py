"""Platform routing and final replies; all GUI, network, storage and speech mocked."""

import copy
import json
import subprocess
import unittest
import uuid
from unittest.mock import Mock, patch

from core import assistant as assistant_module
from models import llm
from utils import mac_automation as automation, tools


def media_result(platform="youtube", action="playback_requested", status="success"):
    return json.dumps({"status": status, "action": action, "query": "500 Miles",
                       "platform": platform, "detail": "Success: internal receipt" if status == "success" else "Error: unavailable"})


def tool_call(name="play_media", arguments=None):
    return {"role": "assistant", "content": "I already did that.", "tool_calls": [
        {"function": {"name": name, "arguments": arguments or {"query": "500 Miles", "platform": "youtube"}}}]}


class PlatformRouterTests(unittest.TestCase):
    def test_schema_requires_both_arguments_and_retains_all_existing_tools(self):
        schemas = {item["function"]["name"]: item["function"] for item in tools.AVAILABLE_TOOLS}
        self.assertEqual(set(schemas), {"play_media", "smart_open", "open_target", "remember_fact", "recall_facts",
                                       "get_system_status", "run_shell_command", "control_media", "open_app", "open_url",
                                       "open_new_tab", "search_web", "fetch_web_info", "close_app_or_window", "install_or_update_app",
                                       "open_mac_app", "control_mac_system", "forget_fact", "list_all_facts"})
        parameters = schemas["play_media"]["parameters"]
        self.assertEqual(parameters["required"], ["query", "platform"])
        self.assertEqual(set(parameters["properties"]), {"query", "platform"})
        self.assertEqual(parameters["properties"]["platform"]["enum"], list(automation.MEDIA_PLATFORMS))
        self.assertIn("Extract the exact platform the user mentions.", schemas["play_media"]["description"])
        self.assertIn("default to 'youtube'", schemas["play_media"]["description"])
        self.assertIn("FINAL REPLY MANDATE:", llm.SYSTEM_PROMPT)

    def test_both_youtube_platforms_resolve_before_opening_their_own_direct_host(self):
        for platform, host in (("youtube", "www.youtube.com"), ("youtube music", "music.youtube.com")):
            events = []

            def lookup(query):
                events.append(("lookup", query))
                return "abcdefghijk"

            def launch(args, **kwargs):
                events.append(("launch", args))
                self.assertIn(f'https://{host}/watch?v=abcdefghijk', args[-1])
                self.assertNotIn("javascript", args[-1])
                self.assertTrue(kwargs["check"])
                return subprocess.CompletedProcess(args, 0)

            with (self.subTest(platform=platform),
                  patch.object(automation, "_resolve_youtube_video_id", side_effect=lookup),
                  patch.object(automation.subprocess, "run", side_effect=launch)):
                receipt = json.loads(tools.execute_tool_call("play_media", {"query": "500 Miles", "platform": platform}))
                self.assertEqual([event[0] for event in events], ["lookup", "launch"])
                self.assertEqual(receipt["platform"], platform)
                self.assertEqual(receipt["status"], "success")
                self.assertEqual(receipt["action"], "playback_requested")

    def test_native_search_routes_encode_queries_and_never_fetch_youtube(self):
        query = "Miles & more/é #1"
        encoded = "Miles%20%26%20more%2F%C3%A9%20%231"
        for platform, args in (("spotify", ["/usr/bin/open", "spotify:search:" + encoded]),
                               ("apple music", ["/usr/bin/open", "-a", "Music", "music://music.apple.com/search?term=" + encoded])):
            with (self.subTest(platform=platform), patch.object(automation, "_resolve_youtube_video_id") as fetch,
                  patch.object(automation.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run):
                receipt = json.loads(automation.play_media(query, platform))
                self.assertEqual(receipt["status"], "success")
                self.assertEqual(receipt["action"], "search_opened")
                run.assert_called_once_with(args, capture_output=True, text=True, timeout=automation.OPEN_TIMEOUT, check=False)
                fetch.assert_not_called()

    def test_native_launch_failure_timeout_and_missing_app_are_nonfatal(self):
        for platform in ("spotify", "apple music"):
            for outcome in (subprocess.CompletedProcess([], 1), FileNotFoundError("missing"),
                            subprocess.TimeoutExpired("open", 15)):
                with (self.subTest(platform=platform, outcome=type(outcome).__name__),
                      patch.object(automation.subprocess, "run", **({"side_effect": outcome} if isinstance(outcome, Exception) else {"return_value": outcome}))):
                    self.assertEqual(json.loads(automation.play_media("song", platform))["status"], "error")

    def test_youtube_lookup_failure_is_structured_and_does_not_open_apps(self):
        with (patch.object(automation, "_resolve_youtube_video_id", side_effect=OSError("offline")),
              patch.object(automation.subprocess, "run") as run):
            receipt = json.loads(automation.play_media("song", "youtube music"))
            self.assertEqual(receipt["status"], "error")
            self.assertEqual(receipt["platform"], "youtube music")
            run.assert_not_called()

    def test_invalid_requests_cannot_execute_or_silently_switch_platforms(self):
        with (patch.object(automation, "_resolve_youtube_video_id") as fetch,
              patch.object(automation.subprocess, "run") as run):
            for query, platform in (("song", "unknown"), ("song", None), (None, "spotify"),
                                    ("", "youtube"), ("bad\nquery", "apple music")):
                self.assertTrue(automation.play_media(query, platform).startswith("Error:"))
            fetch.assert_not_called()
            run.assert_not_called()

    def test_case_and_spacing_normalize_platform_names(self):
        for platform in (" YouTube Music ", "YOUTUBE-MUSIC", "youtube_music", "YouTubeMusic"):
            self.assertEqual(automation.normalize_media_platform(platform), "youtube music")
        self.assertEqual(automation.normalize_media_platform("APPLE MUSIC"), "apple music")


class ConversationalLoopTests(unittest.TestCase):
    def setUp(self):
        online = patch.object(assistant_module, "is_online", return_value=True)
        online.start()
        self.addCleanup(online.stop)
        self.assistant = object.__new__(assistant_module.MaximusAssistant)

    def answer(self, prompt="Play 500 Miles", **kwargs):
        return self.assistant.process_input(prompt, session_id="incognito-" + str(uuid.uuid4()),
                                            incognito=True, history=[], **kwargs)

    def test_current_user_platform_overrides_wrong_model_arguments_in_both_modalities(self):
        for modality in ("text", "voice"):
            for platform in automation.MEDIA_PLATFORMS:
                callback = Mock()
                action = "search_opened" if platform in {"spotify", "apple music"} else "playback_requested"
                with (self.subTest(platform=platform, modality=modality),
                      patch.object(assistant_module, "query_ollama", side_effect=[tool_call(), {"content": "Done for you."}]),
                      patch.object(assistant_module, "execute_tool_call", return_value=media_result(platform, action)) as execute,
                      patch.object(assistant_module, "add_message") as save):
                    reply = self.answer("Play 500 Miles on " + platform, modality=modality, on_text=callback)
                    execute.assert_called_once_with("play_media", {"query": "500 Miles", "platform": platform})
                    save.assert_not_called()
                    if modality == "text":
                        callback.assert_not_called()
                    else:
                        callback.assert_called_once_with(reply)

    def test_missing_platform_defaults_to_youtube_and_legacy_calls_are_upgraded(self):
        for name, arguments in (("play_media", {"query": "500 Miles"}),
                                ("play_media", {"query": "500 Miles", "platform": "spotify"}),
                                ("open_url", {"url": "500 Miles on YouTube Music", "intent": "website"}),
                                ("smart_open", json.dumps({"query": "500 Miles", "intent": "music"}))):
            platform = "youtube music" if name == "open_url" else "youtube"
            with (self.subTest(name=name, arguments=arguments),
                  patch.object(assistant_module, "query_ollama", side_effect=[tool_call(name, arguments), {"content": "Opened the track for you."}]),
                  patch.object(assistant_module, "execute_tool_call", return_value=media_result(platform)) as execute):
                self.answer("Play 500 Miles on YouTube Music" if platform == "youtube music" else "Play 500 Miles")
                execute.assert_called_once_with("play_media", {"query": "500 Miles", "platform": platform})

    def test_platform_mentions_without_on_are_respected(self):
        for text, platform in (("Play 500 Miles YouTube Music", "youtube music"),
                               ("Play Spotify's 500 Miles", "spotify"), ("Play 500 Miles using Apple Music", "apple music")):
            self.assertEqual(assistant_module._requested_media_platform(text), platform)

    def test_every_tool_result_is_followed_by_generation_and_natural_content_survives(self):
        reply = "I've opened 500 Miles on YouTube Music for you, Boss."
        snapshots = []
        responses = iter([tool_call(), {"content": reply}])

        def generate(messages, **kwargs):
            snapshots.append(copy.deepcopy(messages))
            self.assertIsNone(kwargs["on_text"])
            return next(responses)

        receipt = media_result("youtube music")
        with (patch.object(assistant_module, "query_ollama", side_effect=generate),
              patch.object(assistant_module, "execute_tool_call", return_value=receipt)):
            self.assertEqual(self.answer("Play 500 Miles on YouTube Music"), reply.replace(", Boss", ""))
        self.assertEqual(len(snapshots), 2)
        self.assertEqual(snapshots[-1][-1], {"role": "tool", "tool_name": "play_media", "content": receipt})

    def test_empty_whitespace_and_placeholder_final_replies_use_exact_success_fallback(self):
        for content in ("", " \n\t", None, "(no response)"):
            with (self.subTest(content=content),
                  patch.object(assistant_module, "query_ollama", side_effect=[tool_call(), {"content": content}]) as model,
                  patch.object(assistant_module, "execute_tool_call", return_value=media_result())):
                self.assertEqual(self.answer(), assistant_module.EMPTY_REPLY_FALLBACK)
                self.assertEqual(model.call_count, 2)

    def test_empty_error_final_reply_is_friendly_and_never_claims_success(self):
        with (patch.object(assistant_module, "query_ollama", side_effect=[tool_call(), {"content": "   "}]) as model,
              patch.object(assistant_module, "execute_tool_call", return_value=media_result(status="error"))):
            reply = self.answer()
            self.assertIn("couldn't", reply)
            self.assertNotIn("Done", reply)
            self.assertNotIn("Error:", reply)
            self.assertEqual(model.call_count, 2)

    def test_raw_receipts_and_unproven_playback_are_rephrased(self):
        for platform, action in (("youtube music", "playback_requested"), ("spotify", "search_opened"), ("apple music", "search_opened")):
            receipt = media_result(platform, action)
            for final in (receipt, "```json\n" + receipt + "\n```", json.dumps(json.loads(receipt), sort_keys=True),
                          "Success: Opened native media search.", "Sire, Success: Opened native media search.", "I am playing 500 Miles for you.",
                          "I opened it on YouTube."):
                with (self.subTest(platform=platform, final=final),
                      patch.object(assistant_module, "query_ollama", side_effect=[tool_call(), {"content": final}]),
                      patch.object(assistant_module, "execute_tool_call", return_value=receipt)):
                    reply = self.answer("Play 500 Miles on " + platform)
                    self.assertIn(assistant_module.PLATFORM_LABELS[platform], reply)
                    self.assertNotIn("playing", reply)
                    self.assertNotIn("Success:", reply)
                    self.assertNotIn('"status"', reply)
                    if action == "search_opened":
                        self.assertIn("search", reply)

    def test_natural_error_is_preserved_but_raw_error_or_false_success_is_not(self):
        for final in ("I couldn't reach YouTube just now. Please try again.", "Error: unavailable", "Your song is playing."):
            with (self.subTest(final=final), patch.object(assistant_module, "query_ollama", side_effect=[tool_call(), {"content": final}]),
                  patch.object(assistant_module, "execute_tool_call", return_value=media_result(status="error"))):
                reply = self.answer()
                self.assertIn("couldn't", reply)
                self.assertNotIn("Error:", reply)
                self.assertNotIn("playing", reply)
                if final.startswith("I couldn't"):
                    self.assertEqual(reply, final)

    def test_final_generation_runs_after_last_tool_round(self):
        responses = [tool_call() for _ in range(assistant_module.MAX_TOOL_ROUNDS)] + [{"content": ""}]
        with (patch.object(assistant_module, "query_ollama", side_effect=responses) as model,
              patch.object(assistant_module, "execute_tool_call", return_value=media_result())):
            self.assertEqual(self.answer(), assistant_module.EMPTY_REPLY_FALLBACK)
        self.assertEqual(model.call_count, assistant_module.MAX_TOOL_ROUNDS + 1)
        self.assertIsNone(model.call_args.kwargs["tools"])
        self.assertEqual(model.call_args.args[0][-1]["role"], "tool")

    def test_disconnect_after_execution_keeps_a_friendly_truthful_receipt(self):
        with (patch.object(assistant_module, "query_ollama", side_effect=[tool_call(), llm.OllamaError("offline")]),
              patch.object(assistant_module, "execute_tool_call", return_value=media_result("spotify", "search_opened"))):
            self.assertEqual(self.answer("Play 500 Miles on Spotify"), "I've opened a search for 500 Miles in Spotify.")

    def test_unrelated_tool_and_empty_response_cannot_confirm_media(self):
        with (patch.object(assistant_module, "query_ollama", side_effect=[tool_call("get_system_status"), {"content": ""}, {"content": ""}]),
              patch.object(assistant_module, "execute_tool_call", return_value="CPU idle")):
            self.assertEqual(self.answer(), "I couldn't complete that action. No action was confirmed.")

    def test_media_tool_is_blocked_for_local_knowledge_and_research(self):
        for tier in (1, 3):
            self.assertFalse(assistant_module._browser_tool_allowed("play_media", {"query": "song", "platform": "spotify"}, tier))

    def test_system_and_shell_data_are_not_discarded_as_action_receipts(self):
        for name, arguments, prompt, content in (("get_system_status", {}, "What is my Mac's system status?", "CPU usage: 12%, 16 GB RAM available."),
                                                ("run_shell_command", {"command": "date"}, "What is the date according to the shell?", "Wed Oct 7 2026")):
            with (self.subTest(name=name),
                  patch.object(assistant_module, "query_ollama", side_effect=[tool_call(name, arguments), {"content": content}]),
                  patch.object(assistant_module, "execute_tool_call", return_value=content)):
                self.assertEqual(self.answer(prompt), content)


if __name__ == "__main__":
    unittest.main()
