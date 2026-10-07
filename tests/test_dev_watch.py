"""Watcher debounce, atomic saves, exclusions, and syntax guards without launchd."""

import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scripts.dev_watch import FeatureWatcher
from scripts.install_local_services import SERVICES, bootstrap_service, service_config


class WatchTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.manager = Mock(directory=self.root)
        self.handler = FeatureWatcher(self.manager, delay=0.04, interval=100, use_watchdog=False)
        self.addCleanup(self.handler.stop)

    def test_save_burst_debounces_to_one_in_process_reload(self):
        self.handler.start()
        self.manager.reload_changed.reset_mock()
        for _ in range(4):
            self.handler.notify(self.root / 'example.py')
        deadline = time.monotonic() + 2
        while not self.manager.reload_changed.called and time.monotonic() < deadline:
            time.sleep(0.02)
        time.sleep(0.1)
        self.manager.reload_changed.assert_called_once()

    def test_atomic_move_and_non_feature_paths(self):
        self.handler.start()
        self.manager.reload_changed.reset_mock()
        for name in ('app/web_ui.py', '__pycache__/test.py', '_helper.py', 'README.md', 'dist/Maximus.app/a.py'):
            self.handler.notify(self.root / name)
        time.sleep(0.08)
        self.manager.reload_changed.assert_not_called()
        self.handler.notify(self.root / 'feature.py')
        deadline = time.monotonic() + 2
        while not self.manager.reload_changed.called and time.monotonic() < deadline:
            time.sleep(0.02)
        self.manager.reload_changed.assert_called_once()

    def test_shutdown_and_scan_failure_never_restart_processes(self):
        self.manager.reload_changed.side_effect = [None, OSError('temporary'), None]
        with patch('subprocess.run') as launch:
            self.handler.start()
            self.handler.notify(self.root / 'feature.py')
            deadline = time.monotonic() + 2
            while self.manager.reload_changed.call_count < 2 and time.monotonic() < deadline:
                time.sleep(0.02)
            self.handler.stop()
            count = self.manager.reload_changed.call_count
            self.handler.notify(self.root / 'feature.py')
            time.sleep(0.08)
            self.assertEqual(self.manager.reload_changed.call_count, count)
            launch.assert_not_called()

    def test_every_service_has_silent_environment_and_old_watcher_is_retired(self):
        self.assertNotIn('com.maximus.dev-watch', SERVICES)
        for label, wrapper in SERVICES.items():
            config = service_config(label, wrapper)
            self.assertEqual(config['EnvironmentVariables']['MAXIMUS_SILENT'], '1')
            self.assertEqual(config['EnvironmentVariables']['MAXIMUS_TTS'], '0')
            self.assertEqual(config['EnvironmentVariables']['MAXIMUS_DUCK'], '0')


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
