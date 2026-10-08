"""Chrome-only browser regression checks; no real browser, audio, or internet calls."""

import json
import plistlib
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from models import llm
from memory import db
from core import assistant as assistant_module
from utils import mac_automation as automation
from utils import tools


def result(code=0, stdout="", stderr=""):
    return subprocess.CompletedProcess([], code, stdout, stderr)


class ChromeBrowserTests(unittest.TestCase):
    def setUp(self):
        online = patch.object(assistant_module, "is_online", return_value=True)
        online.start()
        self.addCleanup(online.stop)

    def test_url_open_forces_chrome_even_when_safari_is_the_system_default(self):
        with (
            patch.object(automation.subprocess, "run", return_value=result()) as run,
            patch.object(automation, "_osascript", return_value=result()) as script,
            patch.object(automation, "_frontmost_app", return_value="Google Chrome"),
        ):
            self.assertEqual(
                automation.open_url("example.com/?q=a%20b"),
                "Success: Opened https://example.com/?q=a%20b in Google Chrome.",
            )
        script.assert_not_called()
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], ['/usr/bin/open', '-a', 'Google Chrome', 'https://example.com/?q=a%20b'])
        self.assertFalse(run.call_args.kwargs['check'])

    def test_missing_chrome_never_launches_another_browser(self):
        with (
            patch.object(automation.subprocess, "run", return_value=result(1, stderr="not found")) as run,
            patch.object(automation, "_osascript", return_value=result(1, stderr="denied")) as script,
        ):
            self.assertTrue(automation.open_url("https://example.com").startswith("Error"))
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.args[0][1:3], ["-a", "Google Chrome"])
        script.assert_not_called()
        with (
            patch.object(automation, "_open_with_system", return_value="Error: Chrome unavailable"),
            patch.object(automation, "_open_web_fallback") as fallback,
        ):
            self.assertEqual(automation.open_app("Safari"), "Error: Chrome unavailable")
        fallback.assert_not_called()

    def test_names_paths_quotes_unicode_and_ports_normalize_without_losing_queries(self):
        addresses = {
            '<HTTPS://EXAMPLE.COM/a b?q="hello">': 'https://example.com/a%20b?q=%22hello%22',
            '//example.com/?q=10%25': 'https://example.com/?q=10%25',
            'https://example.com/?q=10%': 'https://example.com/?q=10%25',
            'bücher.de/lesen': 'https://xn--bcher-kva.de/lesen',
            '127.0.0.1:8000/': 'https://127.0.0.1:8000/',
            'http://[::1]:8000/': 'http://[::1]:8000/',
        }
        with patch.object(automation.subprocess, 'run', return_value=result()) as run:
            for address, expected in addresses.items():
                with self.subTest(address=address):
                    self.assertEqual(automation.open_url(address), f'Success: Opened {expected} in Google Chrome.')
                    self.assertEqual(run.call_args.args[0][-1], expected)

    def test_opener_does_not_require_background_apple_event_permission(self):
        with (
            patch.object(automation, '_osascript', return_value=result(1, stderr='Not authorized (-1743)')) as script,
            patch.object(automation.subprocess, 'run', return_value=result()) as run,
        ):
            self.assertEqual(automation.open_url('youtube'), 'Success: Opened https://www.youtube.com in Google Chrome.')
        self.assertEqual(run.call_args.args[0], [automation.OPEN_BINARY, '-a', 'Google Chrome', 'https://www.youtube.com'])
        script.assert_not_called()

    def test_missing_launcher_and_timeout_do_not_raise_or_report_false_success(self):
        for failure in (FileNotFoundError('open unavailable'), subprocess.TimeoutExpired('open', 15)):
            with (
                self.subTest(failure=failure),
                patch.object(automation.subprocess, 'run', side_effect=failure),
            ):
                self.assertEqual(automation.open_url('example'), "Error: I couldn't open Google Chrome right now.")

    def test_bare_domains_route_directly_but_existing_documents_and_apps_stay_native(self):
        with patch.object(automation, 'open_url', return_value='Success') as opener:
            for address in ('example.com', 'example.com/path?q=1', 'example.com:8080', 'youtube/watch?v=123'):
                self.assertEqual(automation.open_target(address), 'Success')
                opener.assert_called_with(address)
        with patch.object(automation, 'open_app', return_value='App') as opener:
            self.assertEqual(automation.open_target('Calculator.app'), 'App')
            opener.assert_called_with('Calculator.app')

    def test_invalid_web_urls_cannot_execute_a_browser_or_script(self):
        with patch.object(automation.subprocess, "run") as run:
            for url in ("", "/", None, "javascript:alert(1)", "file:///tmp/test", "https://x\nactivate", "https://good.com@evil.com"):
                with self.subTest(url=url):
                    self.assertTrue(automation.open_url(url).startswith("Error"))
                    self.assertTrue(automation.fetch_web_info(url).startswith("Error"))
        run.assert_not_called()

    def test_stale_browser_arguments_and_explicit_app_names_cannot_select_safari(self):
        for browser in ("Safari", "Safari.app", "Firefox", "Brave Browser", "Google Chrome", "chrome"):
            with (
                self.subTest(browser=browser),
                patch.object(automation, "_is_running", return_value=True) as running,
                patch.object(automation, "_osascript", return_value=result()) as script,
                patch.object(automation, "_activate_with_open_fallback", return_value=None),
                patch.object(automation, "_open_with_system", return_value=None) as launch,
            ):
                self.assertEqual(automation.open_new_tab(browser), "New tab opened in Google Chrome.")
                self.assertEqual(automation.open_app(browser), "Opened and activated Google Chrome.")
                running.assert_called_once_with("Google Chrome")
                self.assertIn('tell application "Google Chrome"', script.call_args.args[0])
                launch.assert_called_once_with("Google Chrome")

    def test_tab_permission_failure_never_sends_a_keystroke_to_another_app(self):
        with (
            patch.object(automation, "_is_running", return_value=True),
            patch.object(automation, "_osascript", return_value=result(1, stderr="denied")) as script,
        ):
            self.assertTrue(automation.open_new_tab("Safari").startswith("Error"))
        self.assertEqual(script.call_count, 2)
        for call in script.call_args_list:
            self.assertIn('tell application "Google Chrome"', call.args[0])
            self.assertNotIn("System Events", call.args[0])

    def test_web_shortcuts_html_and_browser_bundles_cannot_bypass_chrome(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            webloc = root / "site.webloc"
            webloc.write_bytes(plistlib.dumps({"URL": "https://example.com/"}))
            shortcut = root / "site.url"
            shortcut.write_text("[InternetShortcut]\nURL=https://example.com/?q=10%25\n")
            html = root / "site.html"
            html.write_text("<a href='https://example.com/'>Site</a>")
            bundle = root / "Safari.app"
            bundle.mkdir()
            with patch.object(automation, "open_url", return_value="Opened URL") as opener:
                self.assertEqual(automation.open_target(str(webloc)), "Opened URL")
                self.assertEqual(automation.open_target(str(shortcut)), "Opened URL")
            self.assertEqual([call.args[0] for call in opener.call_args_list], [
                "https://example.com/", "https://example.com/?q=10%25"
            ])
            with patch.object(automation.subprocess, "run", return_value=result()) as run:
                automation.open_target(str(html))
            self.assertEqual(run.call_args.args[0], [automation.OPEN_BINARY, "-a", "Google Chrome", str(html.resolve())])
            with patch.object(automation, "open_app", return_value="Chrome") as app:
                self.assertEqual(automation.open_target(str(bundle)), "Chrome")
            app.assert_called_once_with("Google Chrome")

    def test_fetch_reads_only_its_identified_chrome_tab_after_loading(self):
        page = {"url": "https://example.com/", "title": "Example", "text": "Example Domain", "links": []}
        with (
            patch.object(automation, "_open_with_system", return_value=None) as launch,
            patch.object(automation, "_osascript", side_effect=[
                result(stdout="101:202\n"), result(stdout="MAXIMUS_LOADING"), result(stdout=page["url"])
            ]) as script,
            patch.object(automation.time, "sleep"),
            patch.object(automation, "_saved_chrome_snapshot", return_value=json.dumps(page)) as snapshot,
        ):
            response = automation.fetch_web_info('https://example.com/?q="quoted"')
        self.assertIn("Example Domain", response)
        launch.assert_called_once_with("Google Chrome")
        snapshot.assert_called_once_with("101", "202")
        creation = script.call_args_list[0].args[0]
        self.assertIn('tell application "Google Chrome"', creation)
        self.assertIn('q=%22quoted%22', creation)
        for call in script.call_args_list[1:]:
            self.assertIn("tab id 202 of window id 101", call.args[0])
            self.assertNotIn("active tab of front window", call.args[0])

    def test_read_permission_errors_do_not_fetch_using_http_or_another_browser(self):
        with (
            patch.object(automation, "_open_with_system", return_value=None),
            patch.object(automation, "_osascript", side_effect=[
                result(stdout="101:202"), result(1, stderr="Not authorized to send Apple events. (-1743)")
            ]) as script,
            patch.object(automation, "open_url") as fallback,
        ):
            response = automation.fetch_web_info("https://example.com/")
        self.assertIn("Not authorized", response)
        self.assertEqual(script.call_count, 2)
        fallback.assert_not_called()

    def test_native_chrome_save_extracts_text_and_links_without_javascript(self):
        def save(script):
            path = Path(re.search(r'in POSIX file "([^"]+)"', script).group(1))
            path.write_text('<html><head><title>Example</title><style>ignored</style></head>'
                            '<body><script>ignore()</script><p hidden>secret</p>'
                            '<p>Hello &amp; world</p><a href="/more">Read more</a></body></html>')
            return result(stdout="https://example.com/")

        with patch.object(automation, "_osascript", side_effect=save) as script:
            response = automation._saved_chrome_snapshot("101", "202")
        page = json.loads(response.split("\n", 1)[1])
        self.assertEqual(page["title"], "Example")
        self.assertEqual(page["text"], "Hello & world Read more")
        self.assertEqual(page["links"], [{"title": "Read more", "url": "https://example.com/more"}])
        self.assertIn("tab id 202 of window id 101", script.call_args.args[0])
        self.assertNotIn("javascript", script.call_args.args[0])
        self.assertFalse(Path(re.search(r'in POSIX file "([^"]+)"', script.call_args.args[0]).group(1)).exists())

    def test_native_snapshot_prefers_main_content_and_source_links(self):
        page = automation._ChromePageText("https://search.example/")
        page.feed('<nav><a href="/settings">Settings</a></nav><main>'
                  '<a href="/next">Next</a><a href="https://docs.example/">Documentation</a>'
                  '<p aria-hidden="true">Hidden</p><p style>Visible</p></main>'
                  '<footer>Unrelated account details</footer>')
        self.assertEqual(page.main_text, "Next Documentation Visible")
        self.assertEqual([link["title"] for link in page.main_links], ["Next", "Documentation"])

    def test_text_and_voice_requests_execute_the_same_chrome_tool(self):
        for modality in ("text", "voice"):
            with (
                self.subTest(modality=modality),
                tempfile.TemporaryDirectory() as directory,
                patch.object(db, "DB_PATH", Path(directory) / "history.db"),
                patch.object(assistant_module, "init_memory_bank"),
                patch.object(assistant_module, "recall_facts", return_value="preferred browser: Safari"),
                patch.object(assistant_module, "query_ollama", side_effect=[
                    {"role": "assistant", "content": "", "tool_calls": [{"function": {
                        "name": "open_url", "arguments": {"url": "https://example.com/"}
                    }}]},
                    {"role": "assistant", "content": "Opened in Chrome."},
                ]),
                patch.object(automation.subprocess, "run", return_value=result()) as run,
                patch.object(automation, "_osascript", return_value=result()) as script,
                patch.object(automation, "_activate_with_open_fallback", return_value=None),
            ):
                assistant = assistant_module.MaximusAssistant()
                self.assertEqual(assistant.process_input("Open example.com", modality=modality),
                                 "Opened in Chrome.")
                self.assertEqual(run.call_args.args[0], ['/usr/bin/open', '-a', 'Google Chrome', 'https://example.com/'])
                script.assert_not_called()

    def test_search_and_installer_discovery_share_the_chrome_reader(self):
        with patch.object(automation, "fetch_web_info", return_value="page includes installer.dmg") as reader:
            self.assertEqual(automation.search_web("C++ tips & tricks"), "page includes installer.dmg")
            reader.assert_called_with("https://www.google.com/search?q=C%2B%2B+tips+%26+tricks")
            found, _ = automation._verify_web_macos_installer("Example App")
            self.assertTrue(found)
            self.assertIn("https://www.google.com/search?q=Example+App+macOS+download+DMG+PKG", reader.call_args.args[0])

    def test_registry_and_system_prompt_apply_to_all_modalities(self):
        schemas = {tool["function"]["name"]: tool["function"] for tool in tools.AVAILABLE_TOOLS}
        self.assertEqual(set(schemas), set(tools.TOOL_FUNCTIONS))
        for name in ("open_target", "open_app", "open_url", "open_new_tab", "search_web", "fetch_web_info", "install_or_update_app"):
            self.assertIn("Google Chrome", schemas[name]["description"])
        self.assertEqual(schemas["open_new_tab"]["parameters"]["properties"]["browser"]["enum"], ["Google Chrome"])
        self.assertIn(
            "For any task requiring you to open a website, search the internet, or fetch online information, you MUST strictly use Google Chrome.",
            llm.SYSTEM_PROMPT,
        )
        with patch.dict(tools.TOOL_FUNCTIONS, {"search_web": lambda query: "Chrome result: " + query}):
            self.assertEqual(tools.execute_tool_call("search_web", {"query": "weather"}), "Chrome result: weather")


if __name__ == "__main__":
    unittest.main()
