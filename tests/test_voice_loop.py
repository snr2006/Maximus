"""Phase 7.1: echo loop, barge-in, and clause-level TTS chunking.

Stdlib only — no microphone, no `say`. Run:
    python3 -m tests.test_voice_loop
"""

import sys
from contextlib import contextmanager
import threading
import time
from pathlib import Path
from unittest.mock import patch

from utils.tts import SentenceStream, Speaker, build_say_command, speakable
from voice.stt import (
    ACTIVATE,
    BARGE_IN,
    DEACTIVATE,
    ECHO,
    MUTE,
    NOISE,
    SPEECH,
    STANDBY,
    decide_heard,
    is_barge_in,
    is_echo,
)


def _fail(failures: list[str], cond: bool, message: str) -> None:
    if not cond:
        failures.append(message)


@contextmanager
def _fake_say_only(executables: set[Path]):
    """Exercise queue/process behavior silently; reject every non-fixture executable."""
    import utils.tts as tts_mod

    allowed = {str(path.resolve()) for path in executables}
    original_popen = tts_mod.subprocess.Popen

    def guarded_popen(command, *args, **kwargs):
        if (not isinstance(command, (list, tuple)) or not command
                or str(Path(command[0]).resolve()) not in allowed
                or kwargs.get("shell") or kwargs.get("executable")):
            raise AssertionError("Voice fixture attempted a non-fake executable")
        return original_popen(command, *args, **kwargs)

    # Production silence remains enabled. Only these fake-only tests bypass the
    # availability gate; neither fixture can reach macOS say or media controls.
    with patch.object(Speaker, "available", return_value=True), \
            patch.object(tts_mod.subprocess, "Popen", side_effect=guarded_popen):
        yield


def test_chunker(failures: list[str]) -> None:
    stream = SentenceStream()
    released: list[str] = []
    for fragment in [
        "Right ",
        "away",
        ", Sire",
        ". The CPU ",
        "is at 12 percent, ",
        "with 8 GB free",
        "; shall I ",
        "continue",
        "?\nMore",
        " after a break: yes.",
    ]:
        released.extend(stream.feed(fragment))
    released.extend(stream.flush())

    expected = [
        "Right away, Sire.",
        "The CPU is at 12 percent,",
        "with 8 GB free;",
        "shall I continue?",
        "More after a break: yes.",
    ]
    _fail(failures, released == expected, f"chunker released {released!r}, expected {expected!r}")

    # Thousands separators and decimals must stay intact (comma-split requires a letter).
    late = SentenceStream()
    got = late.feed("RAM is 15GB of 16GB, 21.22% used.")
    got.extend(late.flush())
    _fail(
        failures,
        got == ["RAM is 15GB of 16GB, 21.22% used."],
        f"number-safe split failed: {got!r}",
    )


def test_echo(failures: list[str]) -> None:
    current = "The Roman navy, or the Classis Romana, played a crucial role in maintaining dominance."
    recent = [current, "At your service, Sire."]

    should_echo = [
        current,
        "the roman navy or the classis romana",
        "played a crucial role in maintaining",
        "At your service, Sire.",
        "classis romana played a crucial",
    ]
    for text in should_echo:
        _fail(
            failures,
            is_echo(text, recent, current=current),
            f"missed echo: {text!r}",
        )

    should_pass = [
        "stop",
        "cease operations",
        "what time is it",
        "halt maximus",
    ]
    for text in should_pass:
        _fail(
            failures,
            not is_echo(text, recent, current=current),
            f"false echo (would block barge-in): {text!r}",
        )

    # A trigger-shaped echo of the current line must still be an echo.
    suicide = "Shall I shut down Maximus or keep the session open, Sire?"
    _fail(
        failures,
        is_echo("shut down Maximus or keep the session", [suicide], current=suicide),
        "failed to catch a trigger-shaped echo of the current line",
    )


def test_decide(failures: list[str]) -> None:
    current = "The CPU is running at twelve percent, Sire."
    recent = [current]

    cases: list[tuple[str, dict[str, object], str]] = [
        (
            "his own sentence",
            {"text": current, "active": True, "speaking": True, "current": current, "recent": recent},
            ECHO,
        ),
        (
            "whisper-mangled echo",
            {
                "text": "The CPU is running at twelve percent",
                "active": True,
                "speaking": True,
                "current": current,
                "recent": recent,
            },
            ECHO,
        ),
        (
            "hallucination while speaking (the loop)",
            {
                "text": "GIF stitch strokes Silence",
                "active": True,
                "speaking": True,
                "current": current,
                "recent": recent,
            },
            ECHO,
        ),
        (
            "user says stop",
            {"text": "stop", "active": True, "speaking": True, "current": current, "recent": recent},
            BARGE_IN,
        ),
        (
            "user says cease operations",
            {
                "text": "cease operations",
                "active": True,
                "speaking": True,
                "current": current,
                "recent": recent,
            },
            DEACTIVATE,
        ),
        (
            "user says halt maximus",
            {
                "text": "halt maximus",
                "active": True,
                "speaking": True,
                "current": current,
                "recent": recent,
            },
            DEACTIVATE,
        ),
        (
            "user says take a break maximus",
            {
                "text": "take a break maximus",
                "active": True,
                "speaking": False,
                "current": None,
                "recent": [],
            },
            DEACTIVATE,
        ),
        (
            "hard mute while speaking",
            {
                "text": "kill microphone",
                "active": True,
                "speaking": True,
                "current": current,
                "recent": recent,
            },
            MUTE,
        ),
        (
            "hard mute from standby",
            {
                "text": "maximus mute",
                "active": False,
                "speaking": False,
                "current": None,
                "recent": [],
            },
            MUTE,
        ),
        (
            "ordinary question after he finished",
            {
                "text": "what time is it",
                "active": True,
                "speaking": False,
                "current": None,
                "recent": [],
            },
            SPEECH,
        ),
        (
            "wake phrase while asleep",
            {
                "text": "maximus online",
                "active": False,
                "speaking": False,
                "current": None,
                "recent": [],
            },
            ACTIVATE,
        ),
        (
            "punctuation noise",
            {"text": "!", "active": True, "speaking": False, "current": None, "recent": []},
            NOISE,
        ),
        (
            "near-miss on standby",
            {
                "text": "thanks maximus",
                "active": False,
                "speaking": False,
                "current": None,
                "recent": [],
            },
            STANDBY,
        ),
    ]

    for label, kwargs, expected in cases:
        action, _phrase, _score = decide_heard(
            str(kwargs["text"]),
            active=bool(kwargs["active"]),
            speaking=bool(kwargs["speaking"]),
            current=kwargs["current"] if isinstance(kwargs["current"], str) else None,
            recent=list(kwargs["recent"]) if isinstance(kwargs["recent"], list) else [],
        )
        _fail(failures, action == expected, f"{label}: got {action}, expected {expected}")

    _fail(failures, is_barge_in("stop"), "is_barge_in('stop')")
    _fail(failures, is_barge_in("stop it"), "is_barge_in('stop it')")
    _fail(failures, is_barge_in("hold on"), "is_barge_in('hold on')")
    _fail(failures, not is_barge_in("what time is it"), "is_barge_in false positive")


def test_speaker_interrupt(failures: list[str]) -> None:
    fake_dir = Path("/tmp/mxtts71")
    fake_dir.mkdir(exist_ok=True)
    log = fake_dir / "spoken.log"
    fake = fake_dir / "fakesay"
    fake.write_text("#!/bin/sh\nshift 3\necho \"$*\" >> /tmp/mxtts71/spoken.log\nsleep 4\n")
    fake.chmod(0o755)
    log.write_text("")

    import utils.tts as tts_mod

    with patch.object(tts_mod, "SAY_BINARY", str(fake)), _fake_say_only({fake}):
        speaker = Speaker(voice="Daniel", enabled=True, audio_device=None, duck_enabled=False)
        flag = threading.Event()
        speaker.bind_cancel_flag(flag)

        speaker.speak("Sentence one, Sire.")
        speaker.speak("Sentence two, Sire.")
        deadline = time.monotonic() + 2
        while speaker.currently_speaking() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        current = speaker.currently_speaking()
        _fail(
            failures,
            current == "Sentence one, Sire.",
            f"currently_speaking() was {current!r}",
        )
        # Wait until the stub has actually started (written its argv) so we can
        # prove sentence two never reaches it after the kill.
        while time.monotonic() < deadline and not log.read_text().strip():
            time.sleep(0.02)

        t0 = time.monotonic()
        flag.set()
        speaker.stop()
        elapsed = time.monotonic() - t0
        _fail(failures, elapsed < 0.4, f"stop() took {elapsed:.3f}s")
        _fail(failures, speaker.currently_speaking() is None, "still reporting current text")
        _fail(failures, not speaker.is_speaking(), "still speaking after stop()")
        time.sleep(0.3)
        lines = [line for line in log.read_text().splitlines() if line.strip()]
        _fail(
            failures,
            lines == ["Sentence one, Sire."],
            f"queued sentence leaked after kill: {lines}",
        )

        flag.clear()
        speaker.speak("Back again, Sire.")
        deadline = time.monotonic() + 2
        while speaker.currently_speaking() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        _fail(
            failures,
            speaker.currently_speaking() == "Back again, Sire.",
            "could not speak again after an interrupt",
        )
        speaker.stop()
    _fail(failures, speakable("**Right away**, Sire.") == "Right away , Sire.", "speakable markdown")


def test_say_device_and_duck(failures: list[str]) -> None:
    default_cmd = build_say_command("Hello, Sire.", voice="Daniel", audio_device=None)
    _fail(
        failures,
        default_cmd == ["say", "-v", "Daniel", "--", "Hello, Sire."],
        f"default say argv was {default_cmd!r}",
    )
    routed = build_say_command("Hello, Sire.", voice="Daniel", audio_device="2")
    _fail(
        failures,
        routed == ["say", "-v", "Daniel", "-a", "2", "--", "Hello, Sire."],
        f"routed say argv was {routed!r}",
    )

    fake_dir = Path("/tmp/mxtts11")
    fake_dir.mkdir(exist_ok=True)
    log = fake_dir / "spoken.log"
    fake = fake_dir / "fakesay"
    fake.write_text("#!/bin/sh\nshift 3\necho \"$*\" >> /tmp/mxtts11/spoken.log\nsleep 2\n")
    fake.chmod(0o755)
    log.write_text("")

    import utils.tts as tts_mod

    events: list[object] = []
    with patch.object(tts_mod, "SAY_BINARY", str(fake)), \
            _fake_say_only({fake, fake_dir / "fakesay-quick"}):
        speaker = Speaker(
            voice="Daniel",
            enabled=True,
            audio_device=None,
            duck_enabled=True,
            on_duck=lambda: (events.append("duck") or {"token": 1}),
            on_restore=lambda state: events.append(("restore", state)),
        )
        speaker.speak("Sentence one, Sire.")
        speaker.speak("Sentence two, Sire.")
        deadline = time.monotonic() + 2
        while speaker.currently_speaking() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        _fail(failures, events == ["duck"], f"pre-speech duck was {events!r}")

        speaker.stop()
        _fail(
            failures,
            events == ["duck", ("restore", {"token": 1})],
            f"barge-in did not restore audio: {events!r}",
        )
        _fail(failures, not speaker.is_speaking(), "still speaking after ducked stop()")

        events.clear()
        quick = fake_dir / "fakesay-quick"
        quick.write_text("#!/bin/sh\nshift 3\necho \"$*\" >> /tmp/mxtts11/spoken.log\n")
        quick.chmod(0o755)
        tts_mod.SAY_BINARY = str(quick)
        speaker.speak("All done, Sire.")
        _fail(failures, speaker.wait_until_quiet(2.0), "queue did not drain")
        _fail(
            failures,
            events == ["duck", ("restore", {"token": 1})],
            f"idle restore was {events!r}",
        )

def test_whisper_repo_argv(failures: list[str]) -> None:
    import app.main as main

    _fail(
        failures,
        main._whisper_repo_from_argv(["--voice"]) is None,
        "missing --whisper-repo should be None",
    )
    _fail(
        failures,
        main._whisper_repo_from_argv(
            ["--voice", "--whisper-repo", "mlx-community/whisper-medium.en-mlx"]
        )
        == "mlx-community/whisper-medium.en-mlx",
        "--whisper-repo value was not parsed",
    )
    _fail(
        failures,
        main._whisper_repo_from_argv(["--model=mlx-community/whisper-medium.en-mlx"])
        == "mlx-community/whisper-medium.en-mlx",
        "--model=value was not parsed",
    )


def test_hard_mute(failures: list[str]) -> None:
    import app.main as main

    unloaded: list[bool] = []
    spoken: list[str] = []
    stopped: list[bool] = []

    class _Listener:
        def stop(self) -> None:
            stopped.append(True)

    def _unload() -> bool:
        unloaded.append(True)
        return True

    def _speak(text: str) -> bool:
        spoken.append(text)
        return True

    main.unload_model = _unload  # type: ignore[assignment]
    main.tts.speak = _speak
    main.tts.wait_until_quiet = lambda timeout=None: True
    main.tts.stop = lambda: None
    main._voice_listener = _Listener()

    _fail(
        failures,
        main.DEEP_SLEEP_REPLY == "Entering background standby.",
        f"sleep cue is {main.DEEP_SLEEP_REPLY!r}",
    )
    _fail(
        failures,
        main.MUTE_REPLY == "Microphone completely disabled.",
        f"mute cue is {main.MUTE_REPLY!r}",
    )

    main.hard_mute()
    expected_spoken = [] if main.SILENT_MODE else [main.MUTE_REPLY]
    _fail(failures, spoken == expected_spoken, f"hard_mute spoke {spoken}, expected {expected_spoken}")
    _fail(failures, unloaded == [True], "hard_mute did not unload the model")
    _fail(failures, stopped == [True], "hard_mute did not stop the microphone listener")
    _fail(
        failures,
        main.get_state() is main.AssistantState.STANDBY,
        "hard_mute left a non-standby state",
    )


def test_silent_text_response(failures: list[str]) -> None:
    import app.main as main

    spoken: list[str] = []

    class _Assistant:
        def process_input(self, text: str, on_text=None, **kwargs) -> str:
            _fail(failures, text == "open google chrome", f"text was {text!r}")
            _fail(failures, on_text is None, "text request received a TTS callback")
            return "Chrome opened."

    main.tts.speak = lambda text: spoken.append(text) or True
    reply = main._respond(_Assistant(), "open google chrome", source="text")
    _fail(failures, reply == "Chrome opened.", f"text reply was {reply!r}")
    _fail(failures, not spoken, f"silent text request spoke {spoken!r}")


def main() -> int:
    failures: list[str] = []
    test_chunker(failures)
    test_echo(failures)
    test_decide(failures)
    test_speaker_interrupt(failures)
    test_say_device_and_duck(failures)
    test_whisper_repo_argv(failures)
    test_hard_mute(failures)
    test_silent_text_response(failures)

    total = 8
    if failures:
        print(f"voice loop: {total} groups, {len(failures)} failure(s)")
        for item in failures:
            print("  FAIL", item)
        return 1
    print("voice loop: all groups passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
