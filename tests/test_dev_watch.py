"""Watcher debounce, atomic saves, exclusions, and syntax guards without launchd."""

import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

from watchdog.events import FileMovedEvent
from scripts.dev_watch import ReloadHandler
from scripts.install_local_services import SERVICES, service_config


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
        for name in (".venv/lib/module.py", "data/test.py", "__pycache__/test.py", "logs/a.py", "README.md"):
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


if __name__ == "__main__":
    unittest.main()
