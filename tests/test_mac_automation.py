"""Focused, no-GUI checks for LaunchServices + AppleScript foreground activation."""

import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

import utils.mac_automation as automation
from utils.tts import Speaker


def _result(code: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(["osascript"], code, stdout, stderr)


def test_media_only_ducking() -> None:
    scenarios = [
        ("no players", {}, None, None),
        ("paused", {"Spotify": "paused", "Music": "paused"}, None, None),
        ("stopped", {"Spotify": "stopped", "Music": "stopped"}, None, None),
        ("Spotify playing", {"Spotify": "playing"}, "Spotify", None),
        ("Music playing", {"Spotify": "paused", "Music": "playing"}, "Music", None),
        ("state unavailable", {"Spotify": "error", "Music": "error"}, None, None),
        ("pause denied", {"Spotify": "playing"}, None, "pause"),
        ("resume denied", {"Spotify": "playing"}, "Spotify", "play"),
    ]
    for label, players, expected_player, failed_command in scenarios:
        scripts: list[str] = []

        def media_script(script: str, language: str = "AppleScript") -> subprocess.CompletedProcess[str]:
            scripts.append(script)
            assert "volume" not in script.lower(), (label, script)
            for player in automation.MEDIA_PLAYERS:
                if script == f'application "{player}" is running':
                    return _result(stdout="true" if player in players else "false")
                if script == f'tell application "{player}" to get player state as string':
                    state = players[player]
                    return _result(1) if state == "error" else _result(stdout=state)
                for command in ("pause", "play"):
                    if script == f'tell application "{player}" to {command}':
                        return _result(1 if command == failed_command else 0)
            raise AssertionError(f"Unexpected AppleScript: {script}")

        with patch.object(automation, "_osascript", side_effect=media_script):
            state = automation.duck_background_audio()
            assert state.action == ("pause" if expected_player else "none"), (label, state)
            assert state.player == expected_player, (label, state)
            automation.restore_background_audio(state)
        plays = [script for script in scripts if script.endswith(" to play")]
        assert plays == ([f'tell application "{expected_player}" to play'] if expected_player else []), label

        # Exercise the real Speaker defaults for both normal completion and barge-in.
        # No speech process is launched; existing voice-loop tests cover that queue.
        for completion in ("idle", "stop"):
            scripts.clear()
            with patch.object(automation, "_osascript", side_effect=media_script):
                speaker = Speaker(duck_enabled=True)
                speaker._begin_speech_session()
                script_count = len(scripts)
                speaker._begin_speech_session()
                assert len(scripts) == script_count, label
                if completion == "idle":
                    speaker._mark_idle_if_drained()
                else:
                    speaker.stop()
                speaker._end_speech_session()
            assert all("volume" not in script.lower() for script in scripts), (label, scripts)
            assert [script for script in scripts if script.endswith(" to play")] == plays, label

    with patch.object(automation, "_osascript") as script:
        for state in (
            None,
            automation.AudioDuckState(action="none"),
            automation.AudioDuckState(action="volume"),  # Obsolete restore state is inert.
            automation.AudioDuckState(action="pause"),
            automation.AudioDuckState(action="pause", player="unsupported"),
        ):
            automation.restore_background_audio(state)
        speaker = Speaker(duck_enabled=False)
        speaker._begin_speech_session()
        speaker.stop()
        script.assert_not_called()


def main() -> int:
    with (
        patch.object(automation, "_open_with_system", return_value=None) as system_open,
        patch.object(automation, "_osascript", return_value=_result()) as script,
        patch.object(automation, "_frontmost_app", return_value="Calculator"),
    ):
        assert automation.open_app("Calculator") == "Opened and activated Calculator."
        system_open.assert_called_once_with("Calculator")
        assert script.call_args.args[0] == 'tell application "Calculator" to activate'

    permission_failure = _result(1, stderr="Not authorized to send Apple events. (-1743)")
    with (
        patch.object(automation, "_open_with_system", return_value=None) as system_open,
        patch.object(automation, "_osascript", return_value=permission_failure),
        patch.object(automation, "_find_local_application", return_value=None),
        patch.object(automation, "open_url", return_value="Opened URL") as open_url,
    ):
        response = automation.open_app("Calculator")
        assert response == "Opened a Google Chrome web search for Calculator.", response
        # Initial launch plus the prescribed open-and-activate fallback.
        assert system_open.call_count == 2
        assert open_url.call_args.args[0] == "https://www.google.com/search?q=Calculator"

    with (
        patch.object(automation, "_is_running", return_value=True),
        patch.object(automation, "_osascript", return_value=_result()),
        patch.object(automation, "_frontmost_app", return_value="Google Chrome"),
        patch.object(automation, "_open_with_system", return_value=None),
    ):
        assert automation.open_new_tab("Safari") == "New tab opened in Google Chrome."

    with patch.object(automation, "open_url", return_value="Opened URL") as open_url:
        assert automation.open_target("https://example.com") == "Opened URL"
        open_url.assert_called_once_with("https://example.com")

    with tempfile.TemporaryDirectory() as directory:
        document = Path(directory) / "brief.pdf"
        document.write_text("test")
        with patch.object(automation.subprocess, "run", return_value=_result()) as run:
            response = automation.open_target(str(document))
        assert response == f"Opened file: {document.resolve()}"
        assert run.call_args.args[0] == [automation.OPEN_BINARY, str(document.resolve())]

    with patch.object(automation, "open_app", return_value="Opened and activated Spotify.") as open_app:
        assert automation.open_target("Spotify") == "Opened and activated Spotify."
        open_app.assert_called_once_with("Spotify")

    assert "file or folder not found" in automation.open_target("~/definitely-not-a-real-folder")

    with (
        patch.object(automation, "_open_with_system", return_value="Error: missing"),
        patch.object(automation, "_find_local_application", return_value=None),
        patch.object(automation, "open_url", return_value="Opened URL") as open_url,
    ):
        assert automation.open_app("YouTube Music") == "Opened YouTube Music in Google Chrome via its web service."
        open_url.assert_called_once_with("https://music.youtube.com")

    with (
        patch.object(automation, "_open_with_system", return_value="Error: missing"),
        patch.object(automation, "_find_local_application", return_value=Path("/Applications/Rare.app")),
        patch.object(automation, "_open_application_bundle", return_value=None),
        patch.object(automation, "_activate_and_verify", return_value=None),
    ):
        assert automation.open_app("Rare") == "Opened and activated Rare."

    with (
        patch.object(automation, "_find_binary", side_effect=["/brew", "/mas"]),
        patch.object(automation, "_brew_install_or_update", return_value=(False, "not found")) as brew,
        patch.object(automation, "_mas_install_or_update", return_value=(False, "not found")) as mas,
        patch.object(automation, "_verify_web_macos_installer", return_value=(False, "not found")),
    ):
        response = automation.install_or_update_app("No Such App")
        assert response == (
            "Error: Exhausted Homebrew, Mac App Store, and web package checks. "
            "No Such App is not available for automated CLI installation."
        )
        brew.assert_called_once_with("/brew", "No Such App", "install")
        mas.assert_called_once_with("/mas", "No Such App", "install")

    with (
        patch.object(automation, "_find_binary", return_value="/brew"),
        patch.object(automation, "_brew_install_or_update", return_value=(True, "brew install --cask rare: done")),
    ):
        assert automation.install_or_update_app("Rare") == "Success: brew install --cask rare: done"

    test_media_only_ducking()

    print("mac automation: all checks passed")
    return 0


def load_tests(loader, tests, pattern):
    """Also run these script checks under `unittest discover` (see tests/script_checks.py)."""
    from tests.script_checks import suite
    return suite(main, __name__)


if __name__ == "__main__":
    raise SystemExit(main())
