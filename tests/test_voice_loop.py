"""Phase 7.1: echo loop, barge-in, and clause-level TTS chunking.

Stdlib only — no microphone, no `say`. Run:
    python3 -m tests.test_voice_loop
"""

import sys
import array
import io
import os
import shlex
import tempfile
import unittest
from contextlib import contextmanager, redirect_stdout
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from memory import db
from utils import memory, tts, voice_history
from voice import stt
from tests.voice_pcm import voiced_frame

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
            patch.object(tts_mod, "get_deep_male_voice", return_value="Daniel"), \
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
            {"text": "stop", "active": True, "speaking": True, "current": current, "recent": recent,
             "speech_confirmed": True},
            BARGE_IN,
        ),
        (
            "user says cease operations",
            {
                "text": "cease operations",
                "speech_confirmed": True,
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
                "speech_confirmed": True,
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
                "speech_confirmed": True,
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
            speech_confirmed=bool(kwargs.get("speech_confirmed", False)),
        )
        _fail(failures, action == expected, f"{label}: got {action}, expected {expected}")

    _fail(failures, is_barge_in("stop"), "is_barge_in('stop')")
    _fail(failures, is_barge_in("stop it"), "is_barge_in('stop it')")
    _fail(failures, is_barge_in("hold on"), "is_barge_in('hold on')")
    _fail(failures, not is_barge_in("what time is it"), "is_barge_in false positive")


def test_speaker_interrupt(failures: list[str]) -> None:
    with tempfile.TemporaryDirectory(prefix="voice-fixture-") as directory:
        _test_speaker_interrupt(failures, Path(directory))


def _test_speaker_interrupt(failures: list[str], fake_dir: Path) -> None:
    log = fake_dir / "spoken.log"
    fake = fake_dir / "fakesay"
    fake.write_text(f"#!/bin/sh\nshift 3\necho \"$*\" >> {shlex.quote(str(log))}\nexec /bin/sleep 4\n")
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
        _fail(failures, elapsed < 0.05, f"stop() took {elapsed:.3f}s")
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
    with tempfile.TemporaryDirectory(prefix="voice-fixture-") as directory:
        _test_say_device_and_duck(failures, Path(directory))


def _test_say_device_and_duck(failures: list[str], fake_dir: Path) -> None:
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

    log = fake_dir / "spoken.log"
    fake = fake_dir / "fakesay"
    fake.write_text(f"#!/bin/sh\nshift 3\necho \"$*\" >> {shlex.quote(str(log))}\nexec /bin/sleep 2\n")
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
        speaker.wait_until_quiet(2.0)
        _fail(
            failures,
            events == ["duck", ("restore", {"token": 1})],
            f"barge-in did not restore audio: {events!r}",
        )
        _fail(failures, not speaker.is_speaking(), "still speaking after ducked stop()")

        events.clear()
        quick = fake_dir / "fakesay-quick"
        quick.write_text(f"#!/bin/sh\nshift 3\necho \"$*\" >> {shlex.quote(str(log))}\n")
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


class DeepMaleVoiceTests(unittest.TestCase):
    """All inventory queries are mocked; no native say/audio/model runs."""

    def setUp(self):
        tts._installed_voices.cache_clear()
        self.addCleanup(tts._installed_voices.cache_clear)
        self.environment = patch.dict(os.environ, {'MAXIMUS_TTS_VOICE': ''})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def inventory(self, text):
        probe = patch.object(tts.subprocess, 'run', return_value=Mock(stdout=text))
        result = probe.start()
        self.addCleanup(probe.stop)
        return result

    def test_default_and_dynamic_override_with_one_cached_metadata_query(self):
        probe = self.inventory('Tom en_US # Hello.\nSerena en_GB # Hello.\nAlex en_US # Hello.\n')
        self.assertEqual(tts.DEFAULT_VOICE, 'Tom')
        self.assertEqual(tts.get_deep_male_voice(), 'Tom')
        os.environ['MAXIMUS_TTS_VOICE'] = 'serena'
        self.assertEqual(tts.get_deep_male_voice(), 'Serena')
        os.environ['MAXIMUS_TTS_VOICE'] = 'Missing'
        self.assertEqual(tts.get_deep_male_voice(), 'Tom')
        probe.assert_called_once_with('say -v ?'.split(), capture_output=True,
                                      text=True, timeout=2.0, check=True)

    def test_fallback_order_and_localized_names(self):
        for listing, expected in (
            ('Alex en_US # Hello.\nOliver en_GB # Hello.\n', 'Oliver'),
            ('Alex en_US # Hello.\nDaniel en_GB # Hello.\n', 'Alex'),
            ('Daniel (English (UK)) en_GB # Hello.\nFred en_US # Hello.\n',
             'Daniel (English (UK))'),
            ('Fred en_US # Hello.\nSamantha en_US # Alex is not installed.\n', 'Fred'),
        ):
            with self.subTest(expected=expected), patch.object(tts.subprocess, 'run', return_value=Mock(stdout=listing)):
                tts._installed_voices.cache_clear()
                self.assertEqual(tts.get_deep_male_voice('Unavailable'), expected)

    def test_no_known_male_or_failed_inventory_does_not_choose_arbitrary_voice(self):
        with patch.object(tts.subprocess, 'run', return_value=Mock(stdout='Samantha en_US # Hello.\ninvalid')):
            self.assertIsNone(tts.get_deep_male_voice())
            self.assertEqual(tts.get_deep_male_voice('Samantha'), 'Samantha')
        for error in (FileNotFoundError(), tts.subprocess.TimeoutExpired('say', 2),
                      tts.subprocess.CalledProcessError(1, 'say')):
            with self.subTest(error=type(error)), patch.object(tts.subprocess, 'run', side_effect=error):
                tts._installed_voices.cache_clear()
                self.assertIsNone(tts.get_deep_male_voice())

    def test_disabled_speaker_never_queries_voices_or_spawns_audio(self):
        with patch.dict(os.environ, {'MAXIMUS_SILENT': '1'}), \
                patch.object(tts.subprocess, 'run') as run, patch.object(tts.subprocess, 'Popen') as spawn:
            self.assertFalse(tts.Speaker(enabled=True).speak('Never audible.'))
        run.assert_not_called()
        spawn.assert_not_called()

    def test_worker_resolves_runtime_override_between_queued_clauses(self):
        self.inventory('Tom en_US # Hello.\nAlex en_US # Hello.\n')
        speaker = tts.Speaker(enabled=True, duck_enabled=False)
        voices = []
        def launch(command, **options):
            voices.append(command[2])
            # Simulate a settings change while the existing worker is alive.
            os.environ['MAXIMUS_TTS_VOICE'] = 'Alex'
            process = Mock()
            process.poll.return_value = 0
            process.wait.return_value = 0
            return process
        with patch.object(tts.Speaker, 'available', return_value=True), \
                patch.object(tts, '_kill_say'), \
                patch.object(tts.subprocess, 'Popen', side_effect=launch):
            try:
                self.assertTrue(speaker.speak('First phrase.'))
                self.assertTrue(speaker.speak('Second phrase.'))
                self.assertTrue(speaker.wait_until_quiet(2))
                self.assertEqual(voices, ['Tom', 'Alex'])
            finally:
                speaker.stop()


class LoopPreventionTests(unittest.TestCase):
    def assert_reaped(self, process):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            with tts.subprocess._lock:
                tracked = process in tts.subprocess.CHILD_PROCESSES
            if process.returncode is not None and not tracked:
                break
            time.sleep(.01)
        self.assertIsNotNone(process.returncode)
        self.assertFalse(tracked)
        with self.assertRaises(ChildProcessError):
            os.waitpid(process.pid, os.WNOHANG)

    def listener(self, **options):
        listener = stt.VoiceListener(Mock(), Mock(), Mock(), lambda: True,
                                     on_interrupt=Mock(), on_mute=Mock(), **options)
        listener._numpy = MagicMock()
        return listener

    def capture(self, listener, frames):
        """Frames are (RMS, output active, output text, tail guard active)."""
        state = {'speaking': False, 'text': None, 'guarded': False}
        sequence = enumerate(frames)
        def read(_):
            try:
                index, (level, state['speaking'], state['text'], state['guarded']) = next(sequence)
            except StopIteration:
                listener._stop.set()
                return array.array('h', [0] * stt.FRAME_SAMPLES)
            return voiced_frame(index, level)
        listener.is_speaking = lambda: state['speaking']
        listener.currently_speaking = lambda: state['text']
        listener.echo_guard_active = lambda: state['guarded']
        with patch.object(listener, '_read_frame', side_effect=read), \
                patch.object(listener, '_submit_audio') as submit:
            listener._listen_loop(None)
        return submit

    def test_existing_chunker_echo_and_control_corpus(self):
        failures = []
        for check in (test_chunker, test_echo, test_decide):
            check(failures)
        self.assertEqual(failures, [])

    def test_optional_idle_alert_uses_guarded_worker_and_remains_silent_in_daemon(self):
        from app import main as application
        for silent in (False, True):
            with self.subTest(silent=silent), redirect_stdout(io.StringIO()), \
                    patch.object(application, 'SILENT_MODE', silent), \
                    patch.object(application, 'ENABLE_VOICE_ALERT', True), \
                    patch.object(application, 'WARNING_GRACE_PERIOD_SECONDS', 0), \
                    patch.object(application.tts, 'speak', return_value=True) as speak, \
                    patch.object(application.subprocess, 'run') as run:
                self.assertFalse(application._warn_and_wait())
                self.assertEqual(speak.call_count, 0 if silent else 1)
                run.assert_not_called()

    def test_echo_convenience_api_checks_active_and_recent_text(self):
        current = 'The Roman navy played a crucial role in maintaining dominance.'
        with patch.object(tts, 'echo_candidates', return_value=(current, ['At your service, Sire.'])):
            for text in (current, 'roman navy played', 'roman navi played a crucial roll',
                         'At your service Sire'):
                with self.subTest(text=text):
                    self.assertTrue(stt.is_echo(text))
            self.assertFalse(stt.is_echo('what time is it'))

    def test_unconfirmed_speaker_hallucinations_cannot_execute_any_control(self):
        for text in ('GIF stitch strokes Silence', 'maximus online', 'cease operations',
                     'kill microphone', 'stop listening completely', 'wait', 'stop'):
            for active in (True, False):
                with self.subTest(text=text, active=active):
                    self.assertEqual(stt.decide_heard(text, active=active, speaking=True,
                        current='The CPU is running at twelve percent.', recent=[])[0], ECHO)

    def test_confirmed_onset_allows_commands_but_never_matching_echoes(self):
        for text, expected in (('stop', BARGE_IN), ('kill microphone', MUTE),
                               ('cease operations', DEACTIVATE), ('maximus online', ACTIVATE),
                               ('what time is it', SPEECH)):
            with self.subTest(text=text):
                self.assertEqual(stt.decide_heard(text, active=True, speaking=True,
                    current='The CPU is running at twelve percent.', recent=[],
                    speech_confirmed=True)[0], expected)
        self.assertEqual(stt.decide_heard('stop listening completely', active=True,
            speaking=True, current='Say stop listening completely to mute.', recent=[],
            speech_confirmed=True)[0], ECHO)

    def test_interrupted_output_keeps_half_second_guard_and_long_clause_context(self):
        speaker = tts.Speaker(enabled=True)
        process = Mock(pid=12345)
        process.poll.return_value = None
        speaker._process, speaker._current_text = process, 'A long spoken clause.'
        speaker._spoken.append((0, 'A long spoken clause.'))
        with patch.object(tts.time, 'monotonic', return_value=100) as now, \
                patch.object(tts.os, 'killpg') as kill:
            self.assertEqual(speaker.currently_speaking(), 'A long spoken clause.')
            speaker.stop()
            kill.assert_called_once_with(12345, tts.signal.SIGKILL)
            self.assertIsNone(speaker.currently_speaking())
            now.return_value = 100.499
            self.assertTrue(speaker.echo_guard_active())
            self.assertIn('A long spoken clause.', speaker.recently_spoken())
            now.return_value = 100.5
            self.assertFalse(speaker.echo_guard_active())
            now.return_value = 121
            self.assertEqual(speaker.recently_spoken(), [])

    def test_natural_exit_exposes_exact_sanitized_argv_and_retains_tail(self):
        speaker = tts.Speaker(enabled=True, duck_enabled=False)
        process = Mock(pid=12345)
        finished = threading.Event()
        process.poll.side_effect = lambda: 0 if finished.is_set() else None
        seen = []
        def wait(timeout):
            seen.append(speaker.currently_speaking())
            finished.set()
            return 0
        process.wait.side_effect = wait
        with patch.object(tts.Speaker, 'available', return_value=True), \
                patch.object(tts, 'get_deep_male_voice', return_value='Tom'), \
                patch.object(tts, '_kill_say'), \
                patch.object(tts.subprocess, 'Popen', return_value=process) as spawn:
            try:
                self.assertTrue(speaker.speak('**Hello** [[volm 0.01]]there.'))
                self.assertTrue(speaker.wait_until_quiet(2))
                self.assertEqual(seen, [spawn.call_args.args[0][-1]])
                self.assertEqual(seen, ['Hello there.'])
                self.assertTrue(speaker.echo_guard_active())
                self.assertIsNone(speaker.currently_speaking())
                self.assertIn('Hello there.', speaker.recently_spoken())
            finally:
                speaker.stop()

    def test_speaker_only_audio_is_discarded_before_whisper(self):
        listener = self.listener()
        with patch.object(listener, '_transcribe') as transcribe:
            listener._handle_utterance(array.array('h', [250]), captured_speaking=True,
                                      captured_current='An answer.', interrupted=False)
        transcribe.assert_not_called()
        listener.on_speech.assert_not_called()
        listener.on_activate.assert_not_called()
        listener.on_mute.assert_not_called()
        listener.on_interrupt.assert_not_called()

    def test_capture_marks_playback_that_begins_mid_utterance_and_all_clauses(self):
        listener = self.listener()
        frames = ([(1000, False, None, False)] * 15 +
                  [(1000, True, 'First clause.', True)] * 15 +
                  [(1000, True, 'Second clause.', True)] * 15 +
                  [(0, False, None, True)] * 45)
        submit = self.capture(listener, frames)
        submit.assert_called_once()
        _, guarded, current, interrupted, recent = submit.call_args.args
        self.assertTrue(guarded)
        self.assertFalse(interrupted)
        self.assertEqual(current, 'Second clause.')
        self.assertEqual(recent, ('First clause.', 'Second clause.'))
        listener.on_interrupt.assert_not_called()

    def test_tail_only_capture_is_still_guarded_after_native_process_exits(self):
        listener = self.listener(recently_spoken=lambda: ['Trailing speaker words.'])
        submit = self.capture(listener, [(1000, False, None, True)] * 20 +
                              [(0, False, None, True)] * 45)
        self.assertTrue(submit.call_args.args[1])
        self.assertFalse(submit.call_args.args[3])
        self.assertIn('Trailing speaker words.', submit.call_args.args[4])
        listener.on_interrupt.assert_not_called()

    def test_baseline_survives_startup_silence_and_long_speaker_pauses(self):
        gate = stt.BargeGate()
        for level in [0] * 30 + [800] * 30 + [0] * 200 + [800] * 20:
            self.assertFalse(gate.update(level, 150))
        self.assertFalse(gate.update(2500, 150))
        self.assertTrue(gate.update(2500, 150))
        self.assertLess(stt.BARGE_ONSET_FRAMES * stt.FRAME_MS, 50)

    def test_isolated_energy_spikes_do_not_authorize_speaker_transcripts(self):
        listener = self.listener()
        current = 'The CPU is running at twelve percent.'
        frames = ([(1000, True, current, True)] * 20 +
                  [(6000, True, current, True), (1000, True, current, True)] * 4 +
                  [(1000, True, current, True)] * 15 + [(0, False, None, True)] * 45)
        submit = self.capture(listener, frames)
        submit.assert_called_once()
        samples, guarded, current, interrupted, recent = submit.call_args.args
        self.assertTrue(guarded)
        self.assertFalse(interrupted)
        listener.on_interrupt.assert_not_called()
        listener._stop.clear()
        with patch.object(listener, '_transcribe', return_value=('maximus online', 0.0)) as decode:
            listener._handle_utterance(samples, captured_speaking=guarded,
                captured_current=current, captured_recent=recent, interrupted=interrupted)
        decode.assert_not_called()
        listener.on_activate.assert_not_called()
        listener.on_speech.assert_not_called()

    def test_genuine_onset_signals_group_under_50ms_and_invalidates_old_decode(self):
        listener = self.listener()
        speaker = tts.Speaker(enabled=True)
        speaker._process = Mock(pid=12345)
        speaker._process.poll.return_value = None
        speaker._current_text = 'The CPU is running at twelve percent.'
        elapsed = []
        def interrupt():
            start = time.monotonic()
            speaker.stop()
            elapsed.append(time.monotonic() - start)
        listener.on_interrupt.side_effect = interrupt
        frames = ([(1000, True, speaker._current_text, True)] * 20 +
                  [(6000, True, speaker._current_text, True)] * 2 +
                  [(6000, False, None, True)] * 18 + [(0, False, None, True)] * 45)
        with patch.object(tts.os, 'killpg') as kill:
            submit = self.capture(listener, frames)
        kill.assert_called_once_with(12345, tts.signal.SIGKILL)
        self.assertEqual(len(elapsed), 1)
        self.assertLess(elapsed[0], .05)
        self.assertEqual(listener._audio_generation, 1)
        self.assertTrue(submit.call_args.args[3])
        listener._stop.clear()
        with patch.object(listener, '_transcribe', return_value=('what time is it', 0.0)) as transcribe:
            listener._handle_utterance(array.array('h', [0]), generation=0)
            transcribe.assert_not_called()
            samples, guarded, current, interrupted, recent = submit.call_args.args
            listener._handle_utterance(samples, captured_speaking=guarded,
                captured_current=current, interrupted=interrupted, captured_recent=recent, generation=1)
        listener.on_speech.assert_called_once_with('what time is it')

    def test_delayed_decode_keeps_capture_history_even_after_recent_history_expires(self):
        listener = self.listener()
        with patch.object(listener, '_transcribe', return_value=('first spoken clause', 0.0)):
            listener._handle_utterance(array.array('h', [0]), captured_speaking=True,
                captured_current='Second clause.', captured_recent=('First spoken clause.',), interrupted=True)
        listener.on_speech.assert_not_called()

    def test_confirmed_mute_retains_priority_over_stop_barge_in(self):
        listener = self.listener()
        with patch.object(listener, '_transcribe', return_value=('stop listening completely', 0.0)):
            listener._handle_utterance(array.array('h', [0]), captured_speaking=True, interrupted=True)
        listener.on_mute.assert_called_once_with('stop listening completely')
        listener.on_speech.assert_not_called()

    def test_stop_never_runs_abandoned_history_callback_on_capture_thread(self):
        speaker = tts.Speaker(enabled=True)
        called = threading.Event()
        caller = threading.get_ident()
        threads = []
        def progress(_count, _done):
            threads.append(threading.get_ident())
            called.set()
        speaker._queue.append((0, 'Unspoken clause.', progress))
        start = time.monotonic()
        speaker.stop()
        self.assertLess(time.monotonic() - start, .05)
        self.assertFalse(called.is_set())
        speaker._ensure_worker()
        self.assertTrue(called.wait(1))
        self.assertNotEqual(threads, [caller])

    def test_sqlite_only_keeps_prefix_confirmed_before_interrupt(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(db, 'DB_PATH', Path(directory) / 'chat.db'), \
                patch.object(voice_history, '_schedule', side_effect=lambda sid, mid, text, final:
                             memory.update_voice_reply(sid, mid, text, final=final)):
            memory.init_db()
            sid = memory.create_session()
            mid = memory.add_message(sid, 'assistant', '', 'voice')
            turn = voice_history.SpeechTurn()
            callback = turn.clause('One two three four.')
            turn.bind(sid, mid)
            turn.seal()
            progress = voice_history.SpokenProgress('One two three four.', callback)
            progress.feed('\rOne two \x1b[1mthree\x1b[0m four.')
            speaker = tts.Speaker(enabled=True)
            speaker._process = Mock(pid=12345)
            speaker._process.poll.return_value = None
            speaker._progress = progress
            with patch.object(tts.os, 'killpg'):
                speaker.stop()
            progress.feed('\rOne two three \x1b[1mfour\x1b[0m.')
            progress.finish(True)  # Even a late successful exit cannot unfreeze it.
            callback(len(progress.text), True)  # Nor can a stale history callback.
            self.assertEqual(memory.get_session_messages(sid)[-1]['content'], 'One two')

    def test_malformed_midword_progress_cannot_confirm_a_partial_word(self):
        callback = Mock()
        progress = voice_history.SpokenProgress('Hello world.', callback)
        progress.feed('\rHel\x1b[1mlo\x1b[0m world.')
        progress.freeze()
        progress.finish(False)
        callback.assert_called_once_with(0, True)

    def test_slow_progress_callback_cannot_delay_kill_or_advance_frozen_prefix(self):
        entered, release = threading.Event(), threading.Event()
        def callback(_count, _done):
            entered.set()
            release.wait(2)
        progress = voice_history.SpokenProgress('One two three.', callback)
        speaker = tts.Speaker(enabled=True)
        speaker._process = Mock(pid=12345)
        speaker._process.poll.return_value = None
        speaker._progress = progress
        worker = threading.Thread(target=progress.feed, args=('\rOne \x1b[1mtwo\x1b[0m three.',), daemon=True)
        worker.start()
        try:
            self.assertTrue(entered.wait(1))
            with patch.object(tts.os, 'killpg') as kill:
                start = time.monotonic()
                speaker.stop()
                self.assertLess(time.monotonic() - start, .05)
                kill.assert_called_once_with(12345, tts.signal.SIGKILL)
            progress.feed('\rOne two \x1b[1mthree\x1b[0m.')
            self.assertEqual(progress.confirmed, 3)
        finally:
            release.set()
            worker.join(1)

    def test_callback_failure_preserves_interrupt_and_reaps_real_owned_child(self):
        source = "import sys,time; print('\\rOne \\x1b[1mtwo\\x1b[0m three.', end='', flush=True); time.sleep(60)"
        original = tts.subprocess.Popen
        children, observed = [], []
        ready, done = threading.Event(), threading.Event()
        def launch(_command, **options):
            child = original([sys.executable, '-c', source], **options)
            children.append(child)
            return child
        def broken_history(count, final):
            observed.append((count, final))
            (done if final else ready).set()
            raise RuntimeError('synthetic history failure')
        speaker = tts.Speaker(enabled=True, duck_enabled=False)
        with patch.object(tts.Speaker, 'available', return_value=True), \
                patch.object(tts, 'get_deep_male_voice', return_value='Tom'), \
                patch.object(tts.subprocess, 'Popen', side_effect=launch), \
                self.assertLogs('utils.voice_history', level='WARNING'):
            try:
                self.assertTrue(speaker.speak('One two three.', on_progress=broken_history))
                self.assertTrue(ready.wait(2))
                start = time.monotonic()
                speaker.stop()
                self.assertLess(time.monotonic() - start, .05)
                self.assertTrue(done.wait(2))
                self.assertEqual(observed[-1], (3, True))
                self.assert_reaped(children[0])
                self.assertTrue(speaker._worker.is_alive())
            finally:
                speaker.stop()
                for child in children:
                    tts._kill_say(child)

    def test_unexpected_wait_failure_kills_and_reaps_owned_child(self):
        original = tts.subprocess.Popen
        children = []
        def launch(_command, **options):
            child = original([sys.executable, '-c', 'import time; time.sleep(60)'], **options)
            children.append(child)
            return child
        speaker = tts.Speaker(enabled=True, duck_enabled=False)
        progress = Mock()
        with patch.object(tts.Speaker, 'available', return_value=True), \
                patch.object(tts, 'get_deep_male_voice', return_value='Tom'), \
                patch.object(tts.subprocess, 'Popen', side_effect=launch), \
                patch.object(speaker, '_wait_or_abort', side_effect=OSError('synthetic wait failure')), \
                self.assertLogs('utils.tts', level='WARNING'):
            try:
                self.assertTrue(speaker.speak('Never confirmed.', on_progress=progress))
                self.assertTrue(speaker.wait_until_quiet(2))
                progress.assert_called_once_with(0, True)
                self.assertIsNone(speaker._process)
                self.assert_reaped(children[0])
                self.assertTrue(speaker._worker.is_alive())
            finally:
                speaker.stop()
                for child in children:
                    tts._kill_say(child)

    def test_exited_leader_does_not_shield_surviving_owned_group(self):
        process = Mock(pid=12345)
        process.poll.return_value = 0
        with patch.object(tts.os, 'killpg') as kill:
            tts._kill_say(process)
        kill.assert_called_once_with(12345, tts.signal.SIGKILL)
        process.wait.assert_not_called()

    def test_abandoned_callback_failure_does_not_terminate_speaker_worker(self):
        speaker = tts.Speaker(enabled=True)
        ready = threading.Event()
        failure = Mock(side_effect=RuntimeError('synthetic callback failure'))
        speaker._queue.extend([(0, 'First unspoken clause.', failure),
                               (0, 'Second unspoken clause.', lambda *_: ready.set())])
        with self.assertLogs('utils.voice_history', level='WARNING'):
            speaker.stop()
            speaker._ensure_worker()
            self.assertTrue(ready.wait(2))
            self.assertTrue(speaker.wait_until_quiet(2))
            self.assertTrue(speaker._worker.is_alive())
        failure.assert_called_once_with(0, True)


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
