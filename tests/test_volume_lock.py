"""Master-volume lock tests. No real audio, AppleScript, or daemon calls.

Run: python3 -m unittest tests.test_volume_lock
"""

import json
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from utils import mac_automation, tools, tts


ROOT = Path(__file__).resolve().parents[1]


class VolumeLockTests(unittest.TestCase):
    def test_defaults_and_only_explicit_opt_in(self):
        for configured in (None, "", "0", "1", "true"):
            with self.subTest(configured=configured):
                environment = os.environ.copy()
                environment.pop("MAXIMUS_DUCK", None)
                if configured is not None:
                    environment["MAXIMUS_DUCK"] = configured
                result = subprocess.run(
                    [sys.executable, "-c", "from utils import tts; import app.main; "
                     "import json; print(json.dumps([tts.DUCK_ENABLED, "
                     "tts.Speaker().duck_enabled, app.main.tts.DUCK_ENABLED]))"],
                    cwd=ROOT, env=environment, text=True, capture_output=True, check=True,
                )
                self.assertEqual(json.loads(result.stdout), [configured == "1"] * 3)

    def test_old_volume_actions_are_inert_and_not_advertised(self):
        with patch.object(mac_automation, "_osascript") as script:
            for action in ("volume_down", "volume_up", " VOLUME_DOWN "):
                self.assertIn("disabled", tools.execute_tool_call("control_media", {"action": action}))
            script.assert_not_called()
        schema = next(t["function"] for t in tools.AVAILABLE_TOOLS
                      if t["function"]["name"] == "control_media")
        self.assertEqual(schema["parameters"]["properties"]["action"]["enum"],
                         ["play", "pause", "next", "previous"])

    def test_say_has_only_voice_and_device_options(self):
        for device in (None, "2", "Built-in Output"):
            command = tts.build_say_command(
                "--volume=0 [[volm 0.01]]Sire, all done.", voice="Daniel", audio_device=device
            )
            options = ["say", "-v", "Daniel"]
            if device:
                options += ["-a", device]
            self.assertEqual(command[:-2], options)
            self.assertEqual(command[-2], "--")
            self.assertEqual(command[-1], "--volume=0 Sire, all done.")
        self.assertEqual(tts.speakable("[[volm 0.01]]Sire, all done."), "Sire, all done.")

    def test_playback_and_interruption_never_issue_volume_commands(self):
        for duck_enabled in (False, True):
            for interrupt in (False, True):
                with self.subTest(duck_enabled=duck_enabled, interrupt=interrupt):
                    started = threading.Event()
                    finished = threading.Event()
                    process = Mock()
                    process.poll.side_effect = lambda: 0 if finished.is_set() else None

                    def wait(timeout=None):
                        if not finished.wait(timeout):
                            raise subprocess.TimeoutExpired("fake-say", timeout)
                        return 0

                    process.wait.side_effect = wait

                    def launch(*args, **kwargs):
                        started.set()
                        return process

                    def media(script, language="AppleScript"):
                        if script == 'application "Spotify" is running':
                            output = "true"
                        elif script == 'tell application "Spotify" to get player state as string':
                            output = "playing"
                        else:
                            output = ""
                        return subprocess.CompletedProcess(["osascript"], 0, output, "")

                    with patch.object(mac_automation, "_osascript", side_effect=media) as script, \
                         patch.object(tts.Speaker, "available", return_value=True), \
                         patch.object(tts, "get_deep_male_voice", return_value="Tom"), \
                         patch.object(tts.subprocess, "Popen", side_effect=launch) as popen, \
                         patch.object(tts, "_kill_say", side_effect=lambda _: finished.set()):
                        speaker = tts.Speaker(voice="Tom", enabled=True, duck_enabled=duck_enabled, audio_device=None)
                        try:
                            speaker.speak("Sire, the volume stays as you set it.")
                            self.assertTrue(started.wait(2))
                            self.assertEqual(popen.call_args.args[0],
                                             ["say", "-v", speaker.voice, "--",
                                              "Sire, the volume stays as you set it."])
                            if interrupt:
                                speaker.stop()
                            else:
                                finished.set()
                            self.assertTrue(speaker.wait_until_quiet(2))
                            scripts = [call.args[0] for call in script.call_args_list]
                            if duck_enabled:
                                self.assertEqual(scripts, [
                                    'application "Spotify" is running',
                                    'tell application "Spotify" to get player state as string',
                                    'tell application "Spotify" to pause',
                                    'tell application "Spotify" to play',
                                ])
                            else:
                                self.assertEqual(scripts, [])
                        finally:
                            finished.set()
                            speaker.stop()


if __name__ == "__main__":
    unittest.main()
