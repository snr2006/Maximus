"""Offline routing and one-shot Ollama recovery; no real network/OS/audio actions."""

import errno
import io
import json
from pathlib import Path
import plistlib
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import uuid
from unittest.mock import Mock, patch

from core import assistant as assistant_module
from models import llm
from utils import tools
from utils.features import Capability, FeatureSnapshot


def refused():
    return urllib.error.URLError(ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused"))


def stream(content="local reply", calls=None):
    return io.BytesIO(json.dumps({"message": {"role": "assistant", "content": content,
                            **({"tool_calls": calls} if calls else {})}, "done": True}).encode() + b"\n")


def tool_call(name, arguments=None):
    return {"role": "assistant", "tool_calls": [{"function": {
        "name": name, "arguments": arguments or {}}}]}


class OllamaRecoveryTests(unittest.TestCase):
    def setUp(self):
        llm.clear_cancellation()
        self.addCleanup(llm.clear_cancellation)
        for name, value in (("_revive_process", None), ("_revive_retry_at", 0.0)):
            change = patch.object(llm, name, value)
            change.start()
            self.addCleanup(change.stop)
        self.process = Mock()
        self.process.poll.return_value = None
        launch = patch.object(llm.subprocess, "Popen", return_value=self.process)
        self.launch = launch.start()
        self.addCleanup(launch.stop)
        binary = patch.object(llm.shutil, "which", return_value="/opt/homebrew/bin/ollama")
        binary.start()
        self.addCleanup(binary.stop)
        self.wait = Mock(return_value=False)
        request_type = llm._InferenceRequest

        def request_state(epoch):
            state = request_type(epoch)
            state.cancelled.wait = self.wait
            return state

        self.enterContext(patch.object(llm, "_InferenceRequest", side_effect=request_state))

    def test_refused_connection_revives_ipv4_silent_server_then_retries_identical_request_once(self):
        fragments = []
        calls = [{"function": {"name": "get_system_status", "arguments": {}}}]
        with patch.object(llm, "_local_urlopen", side_effect=[refused(), stream("recovered", calls)]) as open_chat:
            result = llm.query_ollama([{"role": "user", "content": "PRIVATE-TEST"}], on_text=fragments.append)
        self.assertEqual(result["content"], "recovered")
        self.assertEqual(result["tool_calls"], calls)
        self.assertEqual(fragments, ["recovered"])
        self.assertEqual(open_chat.call_count, 2)
        self.assertIs(open_chat.call_args_list[0].args[0], open_chat.call_args_list[1].args[0])
        self.launch.assert_called_once()
        args, kwargs = self.launch.call_args
        self.assertEqual(args[0], ["/opt/homebrew/bin/ollama", "serve"])
        for pipe in ("stdin", "stdout", "stderr"):
            self.assertEqual(kwargs[pipe], subprocess.DEVNULL)
        self.assertEqual(kwargs["env"]["OLLAMA_HOST"], "127.0.0.1:11434")
        self.assertTrue(kwargs["start_new_session"])
        self.wait.assert_called_once_with(2.0)
        self.assertTrue(llm._generation_idle.is_set())

    def test_failed_retry_returns_exact_clean_status_without_partial_content_or_tool_calls(self):
        fragments = []
        with patch.object(llm, "_local_urlopen", side_effect=[refused(), refused()]) as opening:
            result = llm.query_ollama([], on_text=fragments.append)
        self.assertEqual(result, {"role":"assistant", "content":llm.OLLAMA_UNAVAILABLE_REPLY,
                                  "ollama_unavailable": True})
        self.assertEqual(opening.call_count, 2)
        self.assertEqual(fragments, [])
        self.assertNotIn("Errno", result["content"])
        self.assertTrue(llm._generation_idle.is_set())

    def test_retry_http_error_closes_response_and_returns_clean_status(self):
        body = io.BytesIO(b"private server detail")
        error = urllib.error.HTTPError(llm.OLLAMA_URL, 503, "unavailable", {}, body)
        with patch.object(llm, "_local_urlopen", side_effect=[refused(), error]):
            self.assertTrue(llm.query_ollama([])["ollama_unavailable"])
        self.assertTrue(body.closed)

    def test_spawn_error_or_missing_binary_is_nonfatal_and_still_permits_one_retry(self):
        for missing in (False, True):
            with self.subTest(missing=missing), patch.object(llm, "_revive_retry_at", 0.0), \
                    patch.object(llm.shutil, "which", return_value=None if missing else "/bin/ollama"), \
                    patch.object(llm.os.path, "isfile", return_value=False), \
                    patch.object(llm.subprocess, "Popen", side_effect=FileNotFoundError("not installed")) as launch, \
                    patch.object(llm, "_local_urlopen", side_effect=[refused(), refused()]) as opening:
                self.assertTrue(llm.query_ollama([])["ollama_unavailable"])
                self.assertEqual(opening.call_count, 2)
                self.assertEqual(launch.call_count, 0 if missing else 1)

    def test_live_revive_process_prevents_duplicate_servers_on_subsequent_requests(self):
        with patch.object(llm, "_local_urlopen", side_effect=[refused(), refused(), refused(), stream()]):
            self.assertTrue(llm.query_ollama([])["ollama_unavailable"])
            self.assertEqual(llm.query_ollama([])["content"], "local reply")
        self.launch.assert_called_once()

    def test_exited_spawn_is_reaped_and_cooldown_prevents_launch_storm(self):
        self.process.poll.return_value = 1
        with patch.object(llm.time, "monotonic", return_value=100):
            llm._revive_ollama()
            llm._revive_ollama()
        self.launch.assert_called_once()
        with patch.object(llm.time, "monotonic", return_value=111):
            llm._revive_ollama()
        self.assertEqual(self.launch.call_count, 2)

    def test_http_model_error_and_other_network_failures_do_not_revive_or_replay(self):
        failures = [urllib.error.HTTPError(llm.OLLAMA_URL, 404, "missing model", {}, io.BytesIO(b"not installed")),
                    urllib.error.URLError(OSError(errno.ENETDOWN, "interface reset")),
                    TimeoutError("timed out")]
        for error in failures:
            with self.subTest(error=type(error).__name__), \
                    patch.object(llm, "_local_urlopen", side_effect=error) as opening:
                with self.assertRaises(llm.OllamaError):
                    llm.query_ollama([])
                opening.assert_called_once()
                self.assertTrue(llm._generation_idle.is_set())
        self.launch.assert_not_called()
        self.wait.assert_not_called()

    def test_partial_stream_refusal_never_replays_fragments_or_tools(self):
        class Interrupted(io.BytesIO):
            def __next__(self):
                if self.tell():
                    raise ConnectionRefusedError(errno.ECONNREFUSED, "interrupted")
                return super().__next__()
        response = Interrupted(b'{"message":{"content":"partial"}}\n')
        fragments = []
        with patch.object(llm, "_local_urlopen", return_value=response) as opening:
            with self.assertRaises(llm.OllamaError):
                llm.query_ollama([], on_text=fragments.append)
        self.assertEqual(fragments, ["partial"])
        opening.assert_called_once()
        self.launch.assert_not_called()
        self.assertTrue(response.closed)
        self.assertTrue(llm._generation_idle.is_set())

    def test_cancellation_before_connection_or_during_delay_never_retries(self):
        llm.cancel_generation_flag.set()
        with patch.object(llm, "_local_urlopen") as opening:
            with self.assertRaises(llm.GenerationCancelled):
                llm.query_ollama([])
            opening.assert_not_called()
        self.launch.assert_not_called()
        llm.clear_cancellation()
        self.wait.return_value = True
        with patch.object(llm, "_local_urlopen", side_effect=refused()) as opening:
            with self.assertRaises(llm.GenerationCancelled):
                llm.query_ollama([])
            opening.assert_called_once()
        self.assertTrue(llm._generation_idle.is_set())

    def test_idle_unload_never_auto_revives_an_unreachable_server(self):
        with patch.object(llm, "_local_urlopen", side_effect=refused()):
            self.assertFalse(llm.unload_model())
        self.launch.assert_not_called()

    def test_cancellation_arriving_during_refused_connection_never_spawns_or_retries(self):
        def interrupted(*args, **kwargs):
            llm.cancel_generation_flag.set()
            raise refused()
        self.wait.side_effect = lambda timeout: llm.cancel_generation_flag.is_set()
        with patch.object(llm, "_local_urlopen", side_effect=interrupted) as opening:
            with self.assertRaises(llm.GenerationCancelled):
                llm.query_ollama([])
        opening.assert_called_once()
        self.launch.assert_not_called()
        self.assertTrue(llm._generation_idle.is_set())

    def test_concurrent_revive_callers_spawn_only_one_live_process(self):
        barrier = threading.Barrier(6)
        def revive():
            barrier.wait(timeout=2)
            llm._revive_ollama()
        workers = [threading.Thread(target=revive) for _ in range(6)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=3)
            self.assertFalse(worker.is_alive())
        self.launch.assert_called_once()


class NetworkProbeTests(unittest.TestCase):
    def test_online_probe_uses_numeric_ip_bounded_timeout_and_closes_socket(self):
        connection = Mock()
        connection.__enter__ = Mock(return_value=connection)
        connection.__exit__ = Mock(return_value=False)
        with patch.object(tools.socket, "create_connection", return_value=connection) as connect:
            self.assertTrue(tools.is_online())
        connect.assert_called_once_with(("1.1.1.1", 53), timeout=1.5)
        connection.__exit__.assert_called_once()

    def test_denied_timed_out_or_refused_probe_returns_false(self):
        for error in (PermissionError("network blocked"), TimeoutError("no route"), ConnectionRefusedError("blocked")):
            with self.subTest(error=type(error).__name__), patch.object(tools.socket, "create_connection", side_effect=error):
                self.assertFalse(tools.is_online())

    def test_builtin_tool_categories_are_disjoint_and_complete(self):
        self.assertFalse(tools.ONLINE_TOOLS & tools.OFFLINE_TOOLS)
        self.assertEqual(tools.ONLINE_TOOLS | tools.OFFLINE_TOOLS, set(tools.TOOL_FUNCTIONS))


class LegacyOfflineOpenTests(unittest.TestCase):
    def setUp(self):
        self.probe = Mock(return_value=False)
        self.app = Mock(return_value="Opened and activated Calculator.")
        self.target = Mock(return_value="Opened local file.")
        self.web = Mock(return_value="Success: Opened a website in Google Chrome.")
        handlers = patch.dict(tools.TOOL_FUNCTIONS, {
            "open_app": self.app, "open_target": self.target, "open_url": self.web})
        handlers.start()
        self.addCleanup(handlers.stop)
        features = patch.object(tools, "get_feature_snapshot", return_value=FeatureSnapshot())
        features.start()
        self.addCleanup(features.stop)

    def execute(self, name, arguments):
        with tools.network_aware_tools(self.probe):
            return tools.execute_tool_call(name, arguments)

    def test_successful_legacy_app_launch_is_native_only_and_never_checks_internet(self):
        self.assertEqual(self.execute("open_app", {"app_name": "Calculator"}), self.app.return_value)
        self.app.assert_called_once_with(app_name="Calculator", local_only=True)
        self.probe.assert_not_called()
        self.web.assert_not_called()

    def test_failed_ambiguous_app_probes_only_after_one_native_attempt(self):
        self.app.return_value = "Error: local app not installed."
        order = []
        self.app.side_effect = lambda **kwargs: order.append("native") or self.app.return_value
        self.probe.side_effect = lambda: order.append("probe") or False
        self.assertEqual(self.execute("open_app", {"app_name": "Obscure App"}), tools.SYSTEM_OFFLINE_ERROR)
        self.assertEqual(order, ["native", "probe"])
        self.app.assert_called_once_with(app_name="Obscure App", local_only=True)
        self.web.assert_not_called()

    def test_online_fallback_preserves_mapped_site_and_encoded_google_routes_without_native_replay(self):
        self.app.return_value = "Error: local app not installed."
        self.probe.return_value = True
        for app, url in (("Steam", "https://store.steampowered.com"),
                         ("Odd App & Name", "https://www.google.com/search?q=Odd+App+%26+Name")):
            self.app.reset_mock()
            self.web.reset_mock()
            with self.subTest(app=app):
                self.assertTrue(self.execute("open_app", {"app_name": app}).startswith("Opened"))
                self.app.assert_called_once_with(app_name=app, local_only=True)
                self.web.assert_called_once_with(url=url)

    def test_missing_explicit_native_bundle_and_local_only_calls_do_not_fallback_or_probe(self):
        self.app.return_value = "Error: local app not installed."
        for args in ({"app_name": "/tmp/Missing.app"}, {"app_name": "Missing.app"},
                     {"app_name": "Missing", "local_only": True}):
            with self.subTest(args=args):
                self.assertEqual(self.execute("open_app", args), self.app.return_value)
        self.probe.assert_not_called()
        self.web.assert_not_called()

    def test_failed_browser_alias_launch_returns_native_error_without_web_fallback(self):
        self.app.return_value = "Error: Chrome unavailable."
        for browser in ("Chrome", "Google Chrome", "Safari", "Firefox", "Google Chrome.app"):
            with self.subTest(browser=browser):
                self.assertEqual(self.execute("open_app", {"app_name": browser}), self.app.return_value)
        self.probe.assert_not_called()
        self.web.assert_not_called()

    def test_explicit_legacy_urls_and_domains_are_blocked_before_any_launch(self):
        for target in ("https://example.com", "//example.com", "example.com/page", "example:8000"):
            with self.subTest(target=target):
                self.assertEqual(self.execute("open_target", {"target": target}), tools.SYSTEM_OFFLINE_ERROR)
        self.target.assert_not_called()
        self.app.assert_not_called()
        self.web.assert_not_called()

    def test_local_documents_html_folders_and_missing_paths_bypass_network(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            document = root / "report.txt"
            html = root / "page.html"
            document.write_text("local document")
            html.write_text("<p>local page</p>")
            for target in (str(document), str(html), str(root), str(root / "missing.txt")):
                with self.subTest(target=target):
                    self.assertEqual(self.execute("open_target", {"target": target}), self.target.return_value)
        self.probe.assert_not_called()
        self.app.assert_not_called()
        self.web.assert_not_called()

    def test_bare_legacy_target_uses_one_native_attempt_before_guarded_fallback(self):
        self.app.return_value = "Error: local app not installed."
        self.assertEqual(self.execute("open_target", {"target": "Unknown App"}), tools.SYSTEM_OFFLINE_ERROR)
        self.app.assert_called_once_with(app_name="Unknown App", local_only=True)
        self.target.assert_not_called()
        self.probe.assert_called_once()
        self.web.assert_not_called()

    def test_valid_shortcuts_are_blocked_offline_and_open_the_single_parsed_url_online(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            webloc = root / "site.webloc"
            internet_shortcut = root / "site.url"
            webloc.write_bytes(plistlib.dumps({"URL": "https://example.com/webloc"}))
            internet_shortcut.write_text("[InternetShortcut]\nURL=https://example.com/shortcut\n")
            for path in (webloc, internet_shortcut):
                with self.subTest(path=path.name):
                    self.assertEqual(self.execute("open_target", {"target": str(path)}), tools.SYSTEM_OFFLINE_ERROR)
            self.web.assert_not_called()
            self.probe.return_value = True
            self.assertEqual(self.execute("open_target", {"target": str(webloc)}), self.web.return_value)
            self.web.assert_called_once_with(url="https://example.com/webloc")
        self.target.assert_not_called()
        self.app.assert_not_called()

    def test_malformed_or_oversized_shortcuts_fail_locally_without_network(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "broken.webloc"
            for content in (b"broken plist", plistlib.dumps({"URL": 42}), b"x" * 1_048_577):
                path.write_bytes(content)
                self.assertTrue(self.execute("open_target", {"target": str(path)}).startswith("Error"))
        self.probe.assert_not_called()
        self.web.assert_not_called()
        self.target.assert_not_called()

    def test_legacy_policy_is_request_scoped_and_invalid_arguments_do_not_probe(self):
        self.app.return_value = "Error: invalid app name."
        for args in ({"app_name": 'bad"name'}, {"app_name": ""}):
            self.assertEqual(self.execute("open_app", args), self.app.return_value)
        self.assertEqual(json.loads(self.execute('open_app', {'app_name': 42}))['error']['code'], 'validation_error')
        self.probe.assert_not_called()
        self.app.reset_mock()
        tools.execute_tool_call("open_app", {"app_name": "Calculator"})
        self.app.assert_called_once_with(app_name="Calculator")


class OfflineExecutionTests(unittest.TestCase):
    def setUp(self):
        self.assistant = object.__new__(assistant_module.MaximusAssistant)
        self.private_id = "incognito-" + str(uuid.uuid4())
        for name in ("recall_facts", "get_recent_history", "add_message"):
            forbidden = patch.object(assistant_module, name, side_effect=AssertionError("No private DB access"))
            forbidden.start()
            self.addCleanup(forbidden.stop)
        snapshot = patch.object(assistant_module, "get_feature_snapshot", return_value=FeatureSnapshot())
        snapshot.start()
        self.addCleanup(snapshot.stop)
        probe = patch.object(assistant_module, "is_online", return_value=False)
        self.probe = probe.start()
        self.addCleanup(probe.stop)
        execute = patch.object(assistant_module, "execute_tool_call", return_value="Success: completed")
        self.execute = execute.start()
        self.addCleanup(execute.stop)

    def answer(self, prompt, *, modality="text", callback=None):
        return self.assistant.process_input(prompt, callback, session_id=self.private_id,
                                            incognito=True, history=[], modality=modality)

    def test_knowledge_and_code_do_not_probe_network(self):
        for prompt in ("Explain binary search", "Write a Python function to reverse a list"):
            with self.subTest(prompt=prompt), patch.object(assistant_module, "query_ollama", return_value={"content":"Local knowledge answer"}):
                self.assertEqual(self.answer(prompt), "Local knowledge answer")
        self.probe.assert_not_called()
        self.execute.assert_not_called()

    def test_all_offline_tools_bypass_network_and_keep_incognito_text_silent(self):
        cases = [("open_mac_app", {"app_name":"camera"}, "Launch camera", "Camera has been opened."),
                 ("control_mac_system", {"action":"dark_mode"}, "Enable dark mode", "Dark mode is enabled."),
                 ("get_system_status", {}, "Check my Mac", "CPU is idle."),
                 ("run_shell_command", {"command":"pwd"}, "Run pwd", "The working directory is available."),
                 ("control_media", {"action":"pause"}, "Pause music", "Playback is paused."),
                 ("close_app_or_window", {"target":"Notes", "mode":"app"}, "Close Notes", "Notes has been closed."),
                 ("open_app", {"app_name":"/Applications/Calculator.app"}, "Open /Applications/Calculator.app", "Calculator has been opened."),
                 ("open_target", {"target":"/tmp/report.txt"}, "Open /tmp/report.txt", "The document has been opened."),
                 ("open_new_tab", {}, "Open a new Chrome tab", "The tab has been opened.")]
        speech = Mock()
        for name, arguments, prompt, final in cases:
            self.execute.reset_mock()
            with self.subTest(name=name), patch.object(assistant_module, "query_ollama", side_effect=[
                    tool_call(name, arguments), {"content":final}]):
                self.assertEqual(self.answer(prompt, callback=speech), final)
            self.execute.assert_called_once_with(name, arguments)
        self.probe.assert_not_called()
        speech.assert_not_called()

    def test_offline_online_calls_are_blocked_and_sent_to_final_generation_in_both_modalities(self):
        cases = [("search_web", {"query":"current news"}, "Research current news"),
                 ("fetch_web_info", {"url":"https://example.com"}, "Read https://example.com"),
                 ("open_url", {"url":"nykaa"}, "Open nykaa website"),
                 ("play_media", {"query":"piano", "platform":"youtube"}, "Play piano"),
                 ("smart_open", {"query":"nykaa", "intent":"website"}, "Open nykaa"),
                 ("install_or_update_app", {"app_name":"zoom"}, "Install Zoom")]
        for name, arguments, prompt in cases:
            for modality in ("text", "voice"):
                self.probe.reset_mock()
                callback = Mock()
                with self.subTest(name=name, modality=modality), \
                        patch.object(assistant_module, "query_ollama", side_effect=[
                            tool_call(name, arguments), {"content":tools.OFFLINE_REPLY}]) as model:
                    reply = self.answer(prompt, modality=modality, callback=callback)
                self.assertEqual(reply, tools.OFFLINE_REPLY)
                self.assertEqual(model.call_count, 2)
                results = [row for row in model.call_args.args[0] if row.get("role") == "tool"]
                self.assertEqual(results[-1]["content"], tools.SYSTEM_OFFLINE_ERROR)
                self.probe.assert_called_once()
                if modality == "text":
                    callback.assert_not_called()
                else:
                    callback.assert_called_once_with(reply)
        self.execute.assert_not_called()

    def test_fabricated_empty_and_raw_replies_cannot_turn_offline_block_into_success(self):
        for content in ("Opened YouTube.", "", "(no response)", tools.SYSTEM_OFFLINE_ERROR):
            with self.subTest(content=content), patch.object(assistant_module, "query_ollama", side_effect=[
                    tool_call("open_url", {"url":"youtube"}), {"content":content}]):
                self.assertEqual(self.answer("Open youtube website"), tools.OFFLINE_REPLY)
        self.execute.assert_not_called()

    def test_one_request_checks_internet_once_and_still_executes_local_tools_in_same_batch(self):
        response = {"role":"assistant", "tool_calls":[
            tool_call("search_web", {"query":"news"})["tool_calls"][0],
            tool_call("get_system_status")["tool_calls"][0],
            tool_call("fetch_web_info", {"url":"https://example.com"})["tool_calls"][0]]}
        with patch.object(assistant_module, "query_ollama", side_effect=[response, {"content":tools.OFFLINE_REPLY}]):
            self.assertEqual(self.answer("Research current news and check my Mac"), tools.OFFLINE_REPLY)
        self.probe.assert_called_once()
        self.execute.assert_called_once_with("get_system_status", {})

    def test_online_calls_use_existing_executor_with_arguments_unchanged(self):
        self.probe.return_value = True
        self.execute.return_value = "Success: Opened https://www.nykaa.com in Google Chrome."
        with patch.object(assistant_module, "query_ollama", side_effect=[
                tool_call("open_url", {"url":"nykaa"}), {"content":"Nykaa has been opened."}]):
            self.assertEqual(self.answer("Open nykaa website"), "Nykaa has been opened.")
        self.execute.assert_called_once_with("open_url", {"url":"nykaa"})
        self.probe.assert_called_once()

    def test_existing_intent_and_system_guards_run_before_any_network_probe(self):
        for name, arguments, prompt in (("search_web", {"query":"binary search"}, "Explain binary search"),
                                        ("control_mac_system", {"action":"sleep"}, "Explain Mac sleep")):
            with self.subTest(name=name), patch.object(assistant_module, "query_ollama", side_effect=[
                    tool_call(name, arguments), {"content":"A local explanation."}]):
                self.assertEqual(self.answer(prompt), "A local explanation.")
        self.probe.assert_not_called()
        self.execute.assert_not_called()

    def test_refused_model_status_is_delivered_once_without_action_repair_or_raw_exception(self):
        for prompt in ("Launch camera", "Research current news", "Explain Python"):
            with self.subTest(prompt=prompt), patch.object(assistant_module, "query_ollama", return_value={
                    "role":"assistant", "content":llm.OLLAMA_UNAVAILABLE_REPLY,
                    "ollama_unavailable":True}) as model:
                self.assertEqual(self.answer(prompt), llm.OLLAMA_UNAVAILABLE_REPLY)
                model.assert_called_once()
        self.execute.assert_not_called()
        self.probe.assert_not_called()

    def test_generic_model_failure_is_clean_and_completed_tool_is_never_replayed(self):
        with patch.object(assistant_module, "query_ollama", side_effect=llm.OllamaError("[Errno 61] private detail")):
            self.assertEqual(self.answer("Explain Python"), llm.OLLAMA_UNAVAILABLE_REPLY)
        self.execute.return_value = "Success: Opened Photo Booth."
        with patch.object(assistant_module, "query_ollama", side_effect=[
                tool_call("open_mac_app", {"app_name":"camera"}), llm.OllamaError("disconnected")]):
            self.assertEqual(self.answer("Open camera"), "I've opened that.")
        self.execute.assert_called_once_with("open_mac_app", {"app_name":"camera"})
        self.probe.assert_not_called()

    def test_dynamic_local_features_bypass_network_and_web_features_obey_network_gate(self):
        for scope, prompt in (("local", "Run feature sample"), ("web_research", "Research current news"),
                              ("web_launch", "Open an online portal")):
            schema = {"type":"function", "function":{"name":"sample", "description":"Sample",
                      "parameters":{"type":"object", "properties":{}, "required":[]}}}
            feature = Capability("sample.py", "digest", schema, Mock(), scope, True)
            snapshot = FeatureSnapshot([feature])
            self.execute.reset_mock()
            self.probe.reset_mock()
            final = "Sample completed." if scope == "local" else tools.OFFLINE_REPLY
            with self.subTest(scope=scope), patch.object(assistant_module, "get_feature_snapshot", return_value=snapshot), \
                    patch.object(assistant_module, "query_ollama", side_effect=[tool_call("sample"), {"content":final}]):
                self.assertEqual(self.answer(prompt), final)
            if scope == "local":
                self.execute.assert_called_once_with("sample", {})
                self.probe.assert_not_called()
            else:
                self.probe.assert_called_once()
                self.execute.assert_not_called()

    def test_core_supplies_lazy_policy_to_legacy_target_without_changing_public_arguments(self):
        arguments = {"target": "https://example.com"}
        with patch.object(assistant_module, "execute_tool_call", side_effect=tools.execute_tool_call) as execute, \
                patch.object(assistant_module, "app_launch_hint", return_value=None), \
                patch.object(assistant_module, "query_ollama", side_effect=[
                    tool_call("open_target", arguments), {"content":tools.OFFLINE_REPLY}]), \
                patch.dict(tools.TOOL_FUNCTIONS, {"open_target": Mock(side_effect=AssertionError("browser launch"))}):
            self.assertEqual(self.answer("Open an online portal"), tools.OFFLINE_REPLY)
        execute.assert_called_once_with("open_target", arguments)
        self.probe.assert_called_once()

    def test_normal_saved_session_offline_gate_preserves_history_and_storage_paths(self):
        session_id = "saved-session"
        with patch.object(assistant_module, "get_session", return_value={"session_id":session_id}), \
                patch.object(assistant_module, "recall_facts", return_value="No saved facts") as recall, \
                patch.object(assistant_module, "get_recent_history", return_value=[
                    {"role":"user", "content":"Research current news"}]) as history, \
                patch.object(assistant_module, "add_message") as save, \
                patch.object(assistant_module, "query_ollama", side_effect=[
                    tool_call("search_web", {"query":"current news"}), {"content":tools.OFFLINE_REPLY}]):
            self.assertEqual(self.assistant.process_input("Research current news", session_id=session_id),
                             tools.OFFLINE_REPLY)
        recall.assert_called_once_with("Research current news")
        history.assert_called_once_with(assistant_module.HISTORY_LIMIT, session_id)
        self.assertEqual(save.call_count, 2)
        self.assertEqual(save.call_args_list[0].args, (session_id, "user", "Research current news", "text"))
        self.assertEqual(save.call_args_list[1].args, (session_id, "assistant", tools.OFFLINE_REPLY, "text"))
        self.probe.assert_called_once()
        self.execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
