"""Native menu service lifecycle checks; every launchctl invocation is mocked."""

import plistlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

from app.desktop_services import DesktopServices, SERVICES


class DesktopServicesTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve() / "Maximus"
        (self.root / "scripts").mkdir(parents=True)
        self.home = Path(directory.name) / "home"
        self.agents = self.home / "Library" / "LaunchAgents"
        self.agents.mkdir(parents=True)
        self.home_patch = patch("app.desktop_services.Path.home", return_value=self.home)
        self.uid_patch = patch("app.desktop_services.os.getuid", return_value=501)
        self.run_patch = patch("app.desktop_services.subprocess.run")
        self.wait_patch = patch("app.desktop_services.time.sleep")
        for mock_patch in (self.home_patch, self.uid_patch, self.run_patch, self.wait_patch):
            self.addCleanup(mock_patch.stop)
        self.home_patch.start()
        self.uid_patch.start()
        self.run = self.run_patch.start()
        self.wait = self.wait_patch.start()
        self.run.return_value = self.result()
        self.controller = DesktopServices(self.root)
        for label, script in SERVICES.items():
            (self.root / "scripts" / script).write_text("#!/bin/sh\nexit 0\n")
            self.write_config(label)

    def result(self, code=0, output="", error=""):
        return subprocess.CompletedProcess([], code, output, error)

    def config(self, label):
        return {
            "Label": label,
            "ProgramArguments": [str(self.root / "scripts" / SERVICES[label])],
            "WorkingDirectory": str(self.root),
            "KeepAlive": True,
            "EnvironmentVariables": {
                "MAXIMUS_SILENT": "1", "MAXIMUS_TTS": "0", "MAXIMUS_DUCK": "0",
            },
        }

    def path(self, label):
        return self.agents / f"{label}.plist"

    def write_config(self, label, config=None):
        self.path(label).write_bytes(plistlib.dumps(config if config is not None else self.config(label)))

    def commands(self):
        return [mock_call.args[0] for mock_call in self.run.call_args_list]

    def assert_private_bounded_commands(self):
        for invocation in self.run.call_args_list:
            self.assertEqual(invocation.kwargs, {
                "capture_output": True, "text": True, "timeout": 10, "check": False,
            })
            self.assertEqual(invocation.args[0][0], "/bin/launchctl")

    def test_startup_preserves_loaded_jobs_without_kickstart_or_rewriting_plists(self):
        before = {label: self.path(label).read_bytes() for label in SERVICES}
        self.assertIsNone(self.controller.ensure_running())
        self.assertEqual(self.commands(), [
            ["/bin/launchctl", "print", "gui/501/com.maximus.assistant"],
            ["/bin/launchctl", "print", "gui/501/com.maximus.web"],
        ])
        self.assertEqual(before, {label: self.path(label).read_bytes() for label in SERVICES})
        self.assert_private_bounded_commands()

    def test_startup_restores_both_unloaded_installed_jobs(self):
        self.run.side_effect = [self.result(113), self.result(), self.result(113), self.result()]
        self.assertIsNone(self.controller.ensure_running())
        self.assertEqual(self.commands(), [
            ["/bin/launchctl", "print", "gui/501/com.maximus.assistant"],
            ["/bin/launchctl", "bootstrap", "gui/501", str(self.path("com.maximus.assistant"))],
            ["/bin/launchctl", "print", "gui/501/com.maximus.web"],
            ["/bin/launchctl", "bootstrap", "gui/501", str(self.path("com.maximus.web"))],
        ])
        self.assert_private_bounded_commands()

    def test_restart_uses_exact_requested_daemon_command_only(self):
        self.assertIsNone(self.controller.restart_daemon())
        self.assertEqual(self.commands(), [
            ["/bin/launchctl", "print", "gui/501/com.maximus.assistant"],
            ["/bin/launchctl", "kickstart", "-k", "gui/501/com.maximus.assistant"],
        ])
        self.assert_private_bounded_commands()

    def test_restart_restores_a_previously_unloaded_daemon_then_kickstarts(self):
        self.run.side_effect = [self.result(113), self.result(), self.result()]
        self.controller.restart_daemon()
        self.assertEqual(self.commands(), [
            ["/bin/launchctl", "print", "gui/501/com.maximus.assistant"],
            ["/bin/launchctl", "bootstrap", "gui/501", str(self.path("com.maximus.assistant"))],
            ["/bin/launchctl", "kickstart", "-k", "gui/501/com.maximus.assistant"],
        ])

    def test_complete_quit_unloads_both_keepalive_jobs_without_removing_plists(self):
        before = {label: self.path(label).read_bytes() for label in SERVICES}
        self.assertIsNone(self.controller.stop_all())
        self.assertEqual(self.commands(), [
            ["/bin/launchctl", "print", "gui/501/com.maximus.web"],
            ["/bin/launchctl", "bootout", "gui/501/com.maximus.web"],
            ["/bin/launchctl", "print", "gui/501/com.maximus.assistant"],
            ["/bin/launchctl", "bootout", "gui/501/com.maximus.assistant"],
        ])
        self.assertEqual(before, {label: self.path(label).read_bytes() for label in SERVICES})
        self.assertFalse(any("ollama" in argument for command in self.commands() for argument in command))

    def test_complete_quit_is_idempotent_for_unloaded_and_racing_absent_jobs(self):
        self.run.side_effect = [self.result(113), self.result(), self.result(113)]
        self.assertIsNone(self.controller.stop_all())
        self.assertEqual(self.commands(), [
            ["/bin/launchctl", "print", "gui/501/com.maximus.web"],
            ["/bin/launchctl", "print", "gui/501/com.maximus.assistant"],
            ["/bin/launchctl", "bootout", "gui/501/com.maximus.assistant"],
        ])

    def test_complete_quit_still_attempts_daemon_after_web_failure(self):
        self.run.side_effect = [self.result(), self.result(5, error="private secret"), self.result(), self.result()]
        with self.assertRaisesRegex(RuntimeError, "could not quit completely.*com.maximus.web.*exit 5") as caught:
            self.controller.stop_all()
        self.assertNotIn("private secret", str(caught.exception))
        self.assertEqual(self.commands()[-1], ["/bin/launchctl", "bootout", "gui/501/com.maximus.assistant"])

    def test_unknown_status_fails_without_bootstrapping_or_parroting_launchctl_output(self):
        self.run.return_value = self.result(5, output="personal file paths", error="private environment")
        with self.assertRaisesRegex(RuntimeError, "Could not check com.maximus.assistant.*exit 5") as caught:
            self.controller.ensure_running()
        self.assertNotIn("personal", str(caught.exception))
        self.assertNotIn("private environment", str(caught.exception))
        self.assertEqual(len(self.commands()), 1)

    def test_bad_installed_configuration_never_bootstraps(self):
        label = "com.maximus.assistant"
        mutations = (
            ("Label", "com.someone.else"),
            ("ProgramArguments", ["/bin/sh", str(self.root / "scripts" / "start_background.sh")]),
            ("ProgramArguments", ["/elsewhere/start_background.sh"]),
            ("ProgramArguments", [str(self.root / "scripts" / "start_background.sh"), "--voice"]),
            ("WorkingDirectory", "/another/installation"),
            ("KeepAlive", {"NetworkState": True}),
            ("KeepAlive", 1),
            ("EnvironmentVariables", {"MAXIMUS_SILENT": "0", "MAXIMUS_TTS": "0", "MAXIMUS_DUCK": "0"}),
            ("EnvironmentVariables", {"MAXIMUS_SILENT": "1", "MAXIMUS_TTS": "1", "MAXIMUS_DUCK": "0"}),
            ("EnvironmentVariables", {"MAXIMUS_SILENT": "1", "MAXIMUS_TTS": "0", "MAXIMUS_DUCK": "1"}),
            ("EnvironmentVariables", {"MAXIMUS_SILENT": 1, "MAXIMUS_TTS": "0", "MAXIMUS_DUCK": "0"}),
            ("EnvironmentVariables", ["MAXIMUS_SILENT=1"]),
        )
        for key, value in mutations:
            with self.subTest(key=key, value=value):
                self.run.reset_mock()
                self.run.return_value = self.result(113)
                config = self.config(label)
                config[key] = value
                self.write_config(label, config)
                with self.assertRaisesRegex(RuntimeError, "not the expected silent Maximus job"):
                    self.controller.ensure_running()
                self.assertEqual(self.commands(), [["/bin/launchctl", "print", "gui/501/com.maximus.assistant"]])

    def test_missing_invalid_or_oversized_configuration_fails_safely(self):
        label = "com.maximus.assistant"
        for content in (None, b"not a plist", b'<?xml version="1.0"?><plist><dict',
                        b"x" * 1_048_577, plistlib.dumps(["not a configuration"])):
            with self.subTest(content_type=type(content).__name__):
                self.run.reset_mock()
                self.run.return_value = self.result(113)
                if content is None:
                    self.path(label).unlink(missing_ok=True)
                else:
                    self.path(label).write_bytes(content)
                with self.assertRaises(RuntimeError):
                    self.controller.ensure_running()
                self.assertEqual(len(self.commands()), 1)

    def test_missing_script_or_disabled_voice_configuration_blocks_explicit_restart(self):
        label = "com.maximus.assistant"
        config = self.config(label)
        config["EnvironmentVariables"]["MAXIMUS_TTS"] = "1"
        self.write_config(label, config)
        with self.assertRaises(RuntimeError):
            self.controller.restart_daemon()
        self.run.assert_not_called()
        self.write_config(label)
        (self.root / "scripts" / SERVICES[label]).unlink()
        with self.assertRaises(RuntimeError):
            self.controller.restart_daemon()
        self.run.assert_not_called()

    def test_transient_post_bootout_eio_retries_only_bootstrap(self):
        self.run.side_effect = [
            self.result(113), self.result(5), self.result(113), self.result(), self.result(),
        ]
        self.controller.ensure_running()
        expected = ["/bin/launchctl", "bootstrap", "gui/501", str(self.path("com.maximus.assistant"))]
        self.assertEqual(self.commands().count(expected), 2)
        self.assertFalse(any(command[1] in {"bootout", "kickstart"} for command in self.commands()))
        self.wait.assert_called_once_with(0.25)

    def test_racing_bootstrap_preserves_the_already_loaded_job(self):
        self.run.side_effect = [self.result(113), self.result(5), self.result(), self.result()]
        self.controller.ensure_running()
        self.wait.assert_not_called()
        self.assertFalse(any(command[1] == "kickstart" for command in self.commands()))

    def test_persistent_bootstrap_failure_is_bounded_and_sanitized(self):
        self.run.side_effect = [self.result(113)] + [
            result for _ in range(4) for result in (self.result(5, error="secret"), self.result(113))
        ]
        with self.assertRaisesRegex(RuntimeError, "Could not start com.maximus.assistant.*exit 5") as caught:
            self.controller.ensure_running()
        self.assertNotIn("secret", str(caught.exception))
        self.assertEqual(len(self.commands()), 9)
        self.assertEqual(self.wait.call_args_list, [call(0.25), call(0.5), call(1.0)])

    def test_non_eio_bootstrap_failure_is_not_replayed(self):
        self.run.side_effect = [self.result(113), self.result(64, error="private details")]
        with self.assertRaisesRegex(RuntimeError, "Could not start.*exit 64"):
            self.controller.ensure_running()
        self.assertEqual(len(self.commands()), 2)
        self.wait.assert_not_called()

    def test_timeout_and_unavailable_launchctl_do_not_retry_or_escape_as_os_errors(self):
        for error, message in (
            (subprocess.TimeoutExpired(["/bin/launchctl", "print"], 10), "timed out after 10 seconds"),
            (FileNotFoundError("private path"), "service manager is unavailable"),
        ):
            with self.subTest(error=type(error).__name__):
                self.run.reset_mock()
                self.run.side_effect = error
                with self.assertRaisesRegex(RuntimeError, message):
                    self.controller.ensure_running()
                self.run.assert_called_once()
                self.wait.assert_not_called()

    def test_restart_error_is_reported_without_touching_other_services(self):
        self.run.side_effect = [self.result(), self.result(5, output="secret")]
        with self.assertRaisesRegex(RuntimeError, "Could not restart com.maximus.assistant.*exit 5") as caught:
            self.controller.restart_daemon()
        self.assertNotIn("secret", str(caught.exception))
        self.assertEqual(len(self.commands()), 2)


if __name__ == "__main__":
    unittest.main()
