"""Watcher debounce, atomic saves, exclusions, and syntax guards without launchd."""

import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from watchdog.events import FileMovedEvent
from scripts.dev_watch import ReloadHandler
from scripts.install_local_services import SERVICES, bootstrap_service, service_config


class WatchTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.runner = Mock(return_value=subprocess.CompletedProcess([], 0, "", ""))
        self.handler = ReloadHandler(self.root, delay=0.04, runner=self.runner)
        self.addCleanup(self.handler.close)

    def test_save_burst_is_one_daemon_restart(self):
        source = self.root / "example.py"
        source.write_text("value = 1\n")
        for _ in range(4):
            self.handler.notify(source)
        deadline = time.monotonic() + 2
        while not self.runner.called and time.monotonic() < deadline:
            time.sleep(0.02)
        self.runner.assert_called_once()
        self.assertEqual(self.runner.call_args.args[0][1:3], ["kickstart", "-k"])
        self.assertTrue(self.runner.call_args.args[0][-1].endswith("/com.maximus.assistant"))

    def test_atomic_move_ignored_paths_and_web_reload(self):
        source = self.root / "app" / "web_ui.py"
        source.parent.mkdir()
        source.write_text("value = 1\n")
        self.handler.on_any_event(FileMovedEvent(str(self.root / "save.tmp"), str(source)))
        self.handler.flush()
        self.assertEqual(self.runner.call_count, 2)
        self.assertTrue(self.runner.call_args.args[0][-1].endswith("/com.maximus.web"))
        self.runner.reset_mock()
        for name in (".venv/lib/module.py", "data/test.py", "__pycache__/test.py", "logs/a.py", "README.md",
                     "build/desktop/module.py", "dist/Maximus.app/Contents/Resources/module.py",
                     "Maximus.app/Contents/Resources/module.py"):
            self.handler.notify(self.root / name)
        self.handler.flush()
        self.runner.assert_not_called()

    def test_invalid_python_and_shutdown_do_not_restart(self):
        source = self.root / "invalid.py"
        source.write_text("def broken(\n")
        self.handler.notify(source)
        with self.assertLogs("maximus.watch", level="ERROR"):
            self.handler.flush()
        self.runner.assert_not_called()
        self.handler.close()
        source.write_text("value = 2\n")
        self.handler.notify(source)
        self.handler.flush()
        self.runner.assert_not_called()

    def test_every_service_has_silent_environment(self):
        for label, wrapper in SERVICES.items():
            config = service_config(label, wrapper)
            self.assertEqual(config["EnvironmentVariables"]["MAXIMUS_SILENT"], "1")
            self.assertEqual(config["EnvironmentVariables"]["MAXIMUS_TTS"], "0")
            self.assertEqual(config["EnvironmentVariables"]["MAXIMUS_DUCK"], "0")


class LaunchdBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.destination = Path("/tmp/com.maximus.assistant.plist")
        self.command = ["/bin/launchctl", "bootstrap", "gui/501", str(self.destination)]

    def test_bootout_eio_race_retries_only_bootstrap_then_succeeds(self):
        failed = subprocess.CompletedProcess(self.command, 5, "", "Bootstrap failed: 5: Input/output error")
        ready = subprocess.CompletedProcess(self.command, 0, "", "")
        with patch("scripts.install_local_services.subprocess.run", side_effect=[failed, ready]) as run, \
             patch("scripts.install_local_services.time.sleep") as wait:
            bootstrap_service("gui/501", self.destination)
        self.assertEqual(run.call_count, 2)
        for call in run.call_args_list:
            self.assertEqual(call.args[0], self.command)
            self.assertEqual(call.kwargs, {"capture_output": True, "text": True, "timeout": 10, "check": False})
        wait.assert_called_once_with(0.25)

    def test_persistent_eio_is_bounded_and_retains_launchctl_diagnostics(self):
        failed = subprocess.CompletedProcess(self.command, 5, "", "Bootstrap failed: 5: Input/output error")
        with patch("scripts.install_local_services.subprocess.run", return_value=failed) as run, \
             patch("scripts.install_local_services.time.sleep") as wait:
            with self.assertRaisesRegex(RuntimeError, "com.maximus.assistant.*exit 5.*Input/output error"):
                bootstrap_service("gui/501", self.destination)
        self.assertEqual(run.call_count, 4)
        self.assertEqual([call.args[0] for call in wait.call_args_list], [0.25, 0.5, 1.0])

    def test_non_eio_error_does_not_retry_or_reload_a_job(self):
        failed = subprocess.CompletedProcess(self.command, 3, "No such process", "")
        with patch("scripts.install_local_services.subprocess.run", return_value=failed) as run, \
             patch("scripts.install_local_services.time.sleep") as wait:
            with self.assertRaisesRegex(RuntimeError, "exit 3.*No such process"):
                bootstrap_service("gui/501", self.destination)
        run.assert_called_once()
        wait.assert_not_called()

    def test_bootstrap_timeout_fails_promptly_without_replaying_launchctl(self):
        with patch("scripts.install_local_services.subprocess.run",
                   side_effect=subprocess.TimeoutExpired(self.command, 10)) as run, \
             patch("scripts.install_local_services.time.sleep") as wait:
            with self.assertRaisesRegex(RuntimeError, "Timed out.*com.maximus.assistant.*10 seconds"):
                bootstrap_service("gui/501", self.destination)
        run.assert_called_once()
        wait.assert_not_called()


if __name__ == "__main__":
    unittest.main()
