"""Direct-site resolution and safe media automation; no real browser or audio."""

import io
import subprocess
import unittest
import urllib.error
import uuid
from unittest.mock import patch
from urllib.parse import quote

from utils import mac_automation as automation, tools
from core import assistant as assistant_module


def completed(code=0, output=""):
    return subprocess.CompletedProcess([], code, output, "private low-level diagnostic")


class SiteResolutionTests(unittest.TestCase):
    def test_known_brands_and_domains_enter_directly_and_unknown_sites_search(self):
        cases = {
            "Steam": "https://store.steampowered.com",
            "nykaa website": "https://www.nykaa.com",
            "youtube": "https://www.youtube.com",
            "steam/app/730": "https://store.steampowered.com/app/730",
            "nykaa.com/sale?q=a b": "https://nykaa.com/sale?q=a%20b",
            "exams mlrit": "https://www.google.com/search?q=exams%20mlrit",
            "unknown-brand": "https://www.google.com/search?q=unknown-brand",
            "https://": "https://www.google.com/search?q=https%3A%2F%2F",
            "https://x:bad": "https://www.google.com/search?q=https%3A%2F%2Fx%3Abad",
            "http://[bad": "https://www.google.com/search?q=http%3A%2F%2F%5Bbad",
            "https://x:0": "https://www.google.com/search?q=https%3A%2F%2Fx%3A0",
        }
        with (patch.object(automation.subprocess, "run", return_value=completed()) as run,
              patch.object(automation, "_osascript") as script):
            for query, target in cases.items():
                with self.subTest(query=query):
                    self.assertTrue(automation.open_url(query).startswith("Success:"))
                    self.assertEqual(run.call_args.args[0], ["/usr/bin/open", "-a", "Google Chrome", target])
            script.assert_not_called()

    def test_unsafe_schemes_credentials_and_controls_never_fall_back_to_search(self):
        with patch.object(automation.subprocess, "run") as run:
            for query in ("javascript:alert(1)", "file:///tmp/private", "https://user:password@example.com",
                          "user:password@example.com", "https://example.com\nactivate"):
                with self.subTest(query=query):
                    self.assertTrue(automation.open_url(query).startswith("Error:"))
            run.assert_not_called()

    def test_legacy_reader_keeps_strict_url_validation(self):
        with patch.object(automation.subprocess, "run") as run:
            for url in ("https://", "http://[bad", "https://x:bad", "https://x:0"):
                self.assertTrue(automation.fetch_web_info(url).startswith("Error:"))
            run.assert_not_called()


class SafeAutoplayTests(unittest.TestCase):
    def setUp(self):
        online = patch.object(assistant_module, "is_online", return_value=True)
        online.start()
        self.addCleanup(online.stop)

    def test_backend_resolves_first_valid_id_before_direct_chrome_open(self):
        query = "R&B café / first #song?"
        for intent in ("music", "video"):
            order = []
            response = io.BytesIO(b'<a href="/watch?v=A_b-12XyZ90">first</a><a href="/watch?v=abcdefghijk">second</a>')
            def fetch(request, **options):
                order.append("fetch")
                self.assertEqual(request.full_url, "https://www.youtube.com/results?search_query=" + quote(query, safe=""))
                self.assertEqual(options["timeout"], automation.WEB_QUERY_TIMEOUT)
                return response
            def launch(*args, **options):
                order.append("launch")
                self.assertTrue(response.closed)
                self.assertEqual(args[0][:2], [automation.OSASCRIPT_BINARY, "-e"])
                source = args[0][2]
                self.assertIn('tell application "Google Chrome"', source)
                self.assertIn('activate', source)
                self.assertIn('open location "https://www.youtube.com/watch?v=A_b-12XyZ90"', source)
                self.assertNotIn('javascript', source)
                self.assertNotIn('delay', source)
                self.assertNotIn('search_query', source)
                self.assertTrue(options["check"])
                self.assertEqual(options["timeout"], automation.OSASCRIPT_TIMEOUT)
                return completed()
            with (self.subTest(intent=intent), patch.object(automation.urllib.request, "urlopen", side_effect=fetch),
                  patch.object(automation.subprocess, "run", side_effect=launch)):
                reply = tools.execute_tool_call("open_url", {"url": query, "intent": intent})
                self.assertEqual(order, ["fetch", "launch"])
                self.assertTrue(reply.startswith("Success:"))
                self.assertIn("requested playback", reply)
                self.assertNotIn("is playing", reply)

    def test_embedded_video_renderer_without_watch_links_resolves_in_backend(self):
        response = io.BytesIO(b'{"videoRenderer":{"videoId":"abcdefghijk","title":"first"}},'
                              b'{"videoRenderer":{"videoId":"ZYXWVUTSRQP"}}')
        with patch.object(automation.urllib.request, "urlopen", return_value=response):
            self.assertEqual(automation._resolve_youtube_video_id("piano"), "abcdefghijk")
        self.assertTrue(response.closed)

    def test_no_results_or_invalid_ids_never_open_a_browser(self):
        cases = (b"<html>Consent required</html>", b'watch?v=short', b'watch?v=abc\";evil!!',
                 b'{"videoRenderer":{"videoId":"not-a-valid-video-id"}}')
        for html in cases:
            with (self.subTest(html=html), patch.object(automation.urllib.request, "urlopen", return_value=io.BytesIO(html)),
                  patch.object(automation.subprocess, "run") as run):
                reply = automation.play_youtube_media("my song")
                self.assertEqual(reply, "Error: Could not find any YouTube videos for that request.")
                run.assert_not_called()

    def test_network_failures_are_nonfatal_private_and_do_not_launch_chrome(self):
        cases = (OSError("private connection detail"), TimeoutError("private timeout"),
                 urllib.error.HTTPError("https://private.example", 429, "private server detail", {}, None),
                 RuntimeError("unexpected private lookup failure"))
        for failure in cases:
            with (self.subTest(failure=failure), patch.object(automation.urllib.request, "urlopen", side_effect=failure),
                  patch.object(automation.subprocess, "run") as run,
                  self.assertLogs(automation.LOG, level="INFO") as log):
                reply = automation.open_url("my song", intent="music")
                self.assertTrue(reply.startswith("Error:"))
                self.assertNotIn("private", reply)
                self.assertNotIn("private", " ".join(log.output))
                run.assert_not_called()

    def test_overlong_watch_ids_are_rejected_without_reordering_valid_results(self):
        cases = (
            (b'watch?v=abcdefghijkX', None),
            (b'watch?v=abcdefghijk-foo watch?v=ZYXWVUTSRQP&list=example watch?v=abcdefghijk', 'ZYXWVUTSRQP'),
            (b'watch?v=abcdefghijk_ watch?v=A_b-12XyZ90', 'A_b-12XyZ90'),
        )
        for html, expected in cases:
            response = io.BytesIO(html)
            with (self.subTest(html=html), patch.object(automation.urllib.request, "urlopen", return_value=response),
                  patch.object(automation.subprocess, "run") as launch):
                self.assertEqual(automation._resolve_youtube_video_id("piano"), expected)
                launch.assert_not_called()
            self.assertTrue(response.closed)

    def test_response_size_is_bounded_and_response_is_closed(self):
        response = io.BytesIO(b"x" * (automation.MAX_YOUTUBE_HTML_BYTES + 1))
        with (patch.object(automation.urllib.request, "urlopen", return_value=response),
              patch.object(automation.subprocess, "run") as run):
            self.assertTrue(automation.play_youtube_media("piano").startswith("Error:"))
            run.assert_not_called()
        self.assertTrue(response.closed)

    def test_daemon_script_restrictions_fall_back_to_same_direct_url_in_chrome(self):
        cases = (completed(1), subprocess.CalledProcessError(1, "osascript"),
                 FileNotFoundError("osascript missing"), subprocess.TimeoutExpired("osascript", 10),
                 RuntimeError("unexpected scripting failure"))
        for failure in cases:
            with (self.subTest(failure=failure), patch.object(automation, "_resolve_youtube_video_id", return_value="abcdefghijk"),
                  patch.object(automation.subprocess, "run", side_effect=[failure, completed()]) as run):
                reply = automation.play_youtube_media("my song")
                self.assertTrue(reply.startswith("Success:"))
                self.assertEqual(run.call_args.args[0], ["/usr/bin/open", "-a", "Google Chrome", "https://www.youtube.com/watch?v=abcdefghijk"])
                self.assertFalse(run.call_args.kwargs["check"])

    def test_failed_primary_and_fallback_launches_never_claim_success(self):
        with (patch.object(automation, "_resolve_youtube_video_id", return_value="abcdefghijk"),
              patch.object(automation.subprocess, "run", side_effect=[completed(1), completed(1)])):
            self.assertEqual(automation.open_url("my video", intent="video"), "Error: I couldn't open Google Chrome right now.")

    def test_website_opening_never_attempts_playback(self):
        with (patch.object(automation.subprocess, "run", return_value=completed()),
              patch.object(automation.urllib.request, "urlopen") as fetch):
            self.assertEqual(automation.open_url("nykaa"), "Success: Opened https://www.nykaa.com in Google Chrome.")
            fetch.assert_not_called()

    def test_legacy_media_router_and_invalid_direct_queries(self):
        with patch.object(automation, "play_youtube_media", return_value="media receipt") as media:
            for intent in ("music", "video"):
                self.assertEqual(tools.execute_tool_call("smart_open", {"query": "piano", "intent": intent}), "media receipt")
                media.assert_called_with("piano")
        with (patch.object(automation.urllib.request, "urlopen") as fetch,
              patch.object(automation.subprocess, "run") as run):
            for query in ("", "  ", None, "private\nquery"):
                self.assertTrue(automation.play_youtube_media(query).startswith("Error:"))
            fetch.assert_not_called()
            run.assert_not_called()

    def test_named_media_mislabelled_or_omitted_intent_still_reaches_backend_in_both_modalities(self):
        assistant = object.__new__(assistant_module.MaximusAssistant)
        for modality in ("text", "voice"):
            for name, target_key, extra in (("open_url", "url", {}), ("smart_open", "query", {"intent": "website"})):
                response = {"tool_calls": [{"function": {"name": name, "arguments": {target_key: "piano", **extra}}}]}
                with (self.subTest(modality=modality, tool=name),
                      patch.object(assistant_module, "query_ollama", side_effect=[response, {"content": "The song is playing!"}]),
                      patch.object(automation.urllib.request, "urlopen", return_value=io.BytesIO(b'watch?v=abcdefghijk')),
                      patch.object(automation.subprocess, "run", return_value=completed())):
                    reply = assistant.process_input("Play piano", modality=modality, session_id="incognito-" + str(uuid.uuid4()), incognito=True, history=[])
                    self.assertEqual(reply, "I've opened piano on YouTube.")
                    self.assertNotIn("is playing", reply)
                    self.assertEqual(response["tool_calls"][0]["function"]["name"], "play_media")
                    self.assertEqual(response["tool_calls"][0]["function"]["arguments"], {"query": "piano", "platform": "youtube"})


if __name__ == "__main__":
    unittest.main()
