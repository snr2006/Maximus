"""Local text-to-speech through the macOS `say` command.

Speech runs on a background worker thread fed by a queue, so generating text never waits
on the speaker. `stop()` is the interruption path: it empties the queue and SIGKILLs the
`say` process group mid-word.

Only when MAXIMUS_DUCK=1 is explicitly enabled, playing Spotify/Music may be paused.
After the queue drains — or immediately on `stop()` — that player is resumed.
System master volume is never read or changed by TTS, even with MAXIMUS_DUCK=1.
`MAXIMUS_AUDIO_DEVICE` optionally adds `say -a` for a specific output device.

`currently_speaking()` exposes the exact string in the air right now, which the STT
engine uses to drop acoustic echoes before they can loop back into the LLM.

Nothing leaves the machine; `say` is an OS service and the voices are installed locally.
"""

import collections
import os
import queue
import re
import shutil
import signal
import subprocess
import threading
import time
from typing import Callable


# Daniel is the built-in British English (en_GB) voice, which suits the persona.
VOICE = os.environ.get("MAXIMUS_TTS_VOICE", "Daniel")
# Set MAXIMUS_TTS=0 to keep Maximus silent (useful for tests and shared rooms).
ENABLED = os.environ.get("MAXIMUS_TTS", "1") != "0" and os.environ.get("MAXIMUS_SILENT") != "1"
# Optional `say -a` target. A device ID or name substring; `say -a '?'` lists them.
# Empty / unset keeps the system default output.
AUDIO_DEVICE = os.environ.get("MAXIMUS_AUDIO_DEVICE", "").strip() or None
# Off by default. Only an explicit 1 enables media pause/resume, never volume changes.
DUCK_ENABLED = os.environ.get("MAXIMUS_DUCK", "0") == "1"
SAY_BINARY = "say"
KILL_TIMEOUT_SECONDS = 0.4
# The microphone hears the speakers, so the listener needs to know what Maximus just said
# in order to discard its own echo. Anything older than this can no longer be in the air.
ECHO_MEMORY_SECONDS = 20.0
ECHO_MEMORY_SIZE = 32

# Split on sentence ends AND clause marks, so `say` is fed small pieces instead of
# waiting for a long sentence to finish generating. Require following whitespace:
# a period at a token boundary may still become a decimal in the next token.
_CHUNK_END = re.compile(
    r"(?<=[.!?])(?=\s)"
    r"|(?<=[:;])(?=\s)"
    r"|(?<=,)\s+(?=[A-Za-z\"'])"
    r"|\n+"
)
# `say` reads markdown aloud ("star star Boss star star"), so strip the decoration.
_MARKDOWN = re.compile(r"[*_`#>]+")
_WHITESPACE = re.compile(r"\s+")
# Emoji and other symbols are either read out as names or spoil the prosody.
_UNSPEAKABLE = re.compile(r"[^\w\s,.!?;:'\"()\[\]/&%$@+=-]", re.UNICODE)
MIN_CLAUSE_CHARACTERS = 12
MIN_CLAUSE_WORDS = 3
_WORDS = re.compile(r"\b\w+(?:['’-]\w+)*\b", re.UNICODE)
# Treat LLM text as speech, not native synthesizer directives such as [[volm ...]].
_SPEECH_CONTROL = re.compile(r"\[\[.*?\]\]", re.DOTALL)


def speakable(text: str) -> str:
    """Reduce a reply to something worth reading aloud. Empty means "say nothing"."""
    cleaned = _MARKDOWN.sub(" ", _SPEECH_CONTROL.sub("", text))
    cleaned = _UNSPEAKABLE.sub(" ", cleaned)
    cleaned = _WHITESPACE.sub(" ", cleaned).strip()
    # A fragment of pure punctuation would make `say` emit an odd click.
    return cleaned if any(character.isalnum() for character in cleaned) else ""


class SentenceStream:
    """Stream substantial clauses while keeping short tails with their predecessor.

    Keep one completed clause pending until the next clause is large enough to speak
    separately. This small lookahead lets even token-split "Sire." join the preceding
    clause before it reaches `say`. A short leading "Sire," joins the following text.
    Long replies still stream before completion; a short reply is preserved at flush.
    """

    def __init__(self) -> None:
        self._buffer = ""
        self._pending = ""

    @staticmethod
    def _is_short(text: str) -> bool:
        spoken = speakable(text)
        return (
            len(spoken) < MIN_CLAUSE_CHARACTERS
            or len(_WORDS.findall(spoken)) < MIN_CLAUSE_WORDS
        )

    def feed(self, fragment: str) -> list[str]:
        """Release clauses only when their following text can stand on its own."""
        self._buffer += fragment
        parts = _CHUNK_END.split(self._buffer)
        # The trailing part has no terminator yet, so it stays buffered.
        self._buffer = parts.pop() if parts else ""
        ready: list[str] = []
        for part in parts:
            clause = part.strip()
            if not clause:
                continue
            if not self._pending:
                self._pending = clause
            elif self._is_short(self._pending) or self._is_short(clause):
                self._pending = f"{self._pending} {clause}"
            else:
                ready.append(self._pending)
                self._pending = clause

        # No need to wait for the next punctuation once enough text has arrived.
        if (
            self._pending
            and not self._is_short(self._pending)
            and not self._is_short(self._buffer)
        ):
            ready.append(self._pending)
            self._pending = ""
        return ready

    def flush(self) -> list[str]:
        """Join any final short tail and release the last chunk exactly once."""
        remainder = " ".join(part for part in (self._pending, self._buffer.strip()) if part)
        self._pending = ""
        self._buffer = ""
        return [remainder] if remainder else []


def build_say_command(
    text: str,
    voice: str = VOICE,
    audio_device: str | None = AUDIO_DEVICE,
) -> list[str]:
    """Allow only voice/device options; speech cannot inject flags or voice controls."""
    command = [SAY_BINARY, "-v", voice]
    if audio_device:
        command.extend(["-a", str(audio_device)])
    command.extend(["--", _SPEECH_CONTROL.sub("", text)])
    return command


def _default_duck() -> object:
    from utils.mac_automation import duck_background_audio

    return duck_background_audio()


def _default_restore(state: object) -> None:
    from utils.mac_automation import restore_background_audio

    restore_background_audio(state)  # type: ignore[arg-type]


def _kill_say(process: subprocess.Popen[bytes] | None) -> None:
    """Tear down `say` immediately. SIGKILL on the process group, then kill()."""
    if process is None or process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            process.kill()
        except (ProcessLookupError, OSError):
            pass
    try:
        process.wait(timeout=KILL_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        try:
            process.kill()
        except (ProcessLookupError, OSError):
            pass


class Speaker:
    """A queue and a worker thread in front of `say`."""

    def __init__(
        self,
        voice: str = VOICE,
        enabled: bool = ENABLED,
        audio_device: str | None = AUDIO_DEVICE,
        duck_enabled: bool = DUCK_ENABLED,
        on_duck: Callable[[], object] | None = None,
        on_restore: Callable[[object], None] | None = None,
    ) -> None:
        self.voice = voice
        self.enabled = enabled
        self.audio_device = audio_device
        self.duck_enabled = duck_enabled
        self._on_duck = on_duck if on_duck is not None else _default_duck
        self._on_restore = on_restore if on_restore is not None else _default_restore
        self._queue: queue.Queue[tuple[int, str]] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._process: subprocess.Popen[bytes] | None = None
        self._current_text: str | None = None
        self._lock = threading.Lock()
        self._idle = threading.Event()
        self._idle.set()
        # Bumped by stop() so anything queued for an abandoned reply is discarded
        # instead of being spoken after Maximus has already acknowledged the quit.
        self._generation = 0
        self._spoken: collections.deque[tuple[float, str]] = collections.deque(
            maxlen=ECHO_MEMORY_SIZE
        )
        # Wired to models.llm.cancel_generation_flag so any cancel also kills audio,
        # even if a caller forgets tts.stop().
        self._cancel_flag: threading.Event | None = None
        # One duck session covers every queued clause of a reply; restore once idle.
        self._ducking = False
        self._duck_state: object | None = None

    def bind_cancel_flag(self, flag: threading.Event | None) -> None:
        with self._lock:
            self._cancel_flag = flag

    def available(self) -> bool:
        return (self.enabled and os.environ.get("MAXIMUS_SILENT") != "1"
                and shutil.which(SAY_BINARY) is not None)

    def _ensure_worker(self) -> None:
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._run, daemon=True)
            self._worker.start()

    def speak(self, text: str) -> bool:
        """Queue one clause. Returns False if it was empty or TTS is unavailable."""
        if not self.available():
            return False
        spoken = speakable(text)
        if not spoken:
            return False
        with self._lock:
            generation = self._generation
        self._idle.clear()
        self._queue.put((generation, spoken))
        self._ensure_worker()
        return True

    def currently_speaking(self) -> str | None:
        """The exact string `say` is reading right now, or None if the mouth is closed."""
        with self._lock:
            if self._process is None or self._process.poll() is not None:
                return None
            return self._current_text

    def recently_spoken(self) -> list[str]:
        """Clauses that have actually reached the speakers recently."""
        cutoff = time.monotonic() - ECHO_MEMORY_SECONDS
        with self._lock:
            return [text for spoken_at, text in self._spoken if spoken_at >= cutoff]

    def echo_candidates(self) -> tuple[str | None, list[str]]:
        """Current utterance first, then everything still in acoustic memory."""
        return self.currently_speaking(), self.recently_spoken()

    def _aborting(self, generation: int) -> bool:
        with self._lock:
            if generation != self._generation:
                return True
            flag = self._cancel_flag
        return flag is not None and flag.is_set()

    def _run(self) -> None:
        while True:
            generation, text = self._queue.get()
            if self._aborting(generation):
                self._mark_idle_if_drained()
                continue

            self._begin_speech_session()
            try:
                process = subprocess.Popen(
                    build_say_command(text, voice=self.voice, audio_device=self.audio_device),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except OSError:
                # No `say` binary or no audio device: stay silent rather than crash.
                self._mark_idle_if_drained()
                continue

            with self._lock:
                stale = generation != self._generation
                flag = self._cancel_flag
                cancelled = flag is not None and flag.is_set()
                if stale or cancelled:
                    kill_now = process
                    self._process = None
                    self._current_text = None
                else:
                    kill_now = None
                    self._process = process
                    self._current_text = text
                    self._spoken.append((time.monotonic(), text))

            if kill_now is not None:
                _kill_say(kill_now)
                self._mark_idle_if_drained()
                continue

            try:
                self._wait_or_abort(process, generation)
            finally:
                with self._lock:
                    if self._process is process:
                        self._process = None
                    if self._current_text == text:
                        self._current_text = None
                self._mark_idle_if_drained()

    def _wait_or_abort(self, process: subprocess.Popen[bytes], generation: int) -> None:
        while True:
            try:
                process.wait(timeout=0.05)
                return
            except subprocess.TimeoutExpired:
                if self._aborting(generation):
                    _kill_say(process)
                    return

    def _begin_speech_session(self) -> None:
        """Pause playing media once, before the first clause of a reply leaves `say`."""
        with self._lock:
            if not self.duck_enabled or self._ducking:
                return
            self._ducking = True
        try:
            state = self._on_duck()
        except Exception:
            state = None
        with self._lock:
            if not self._ducking:
                # stop() already restored; undo the duck we just performed.
                if state is not None:
                    try:
                        self._on_restore(state)
                    except Exception:
                        pass
                return
            self._duck_state = state

    def _end_speech_session(self) -> None:
        """Resume paused media. Idempotent; safe from barge-in and idle drain."""
        with self._lock:
            if not self._ducking:
                return
            self._ducking = False
            state = self._duck_state
            self._duck_state = None
        if state is None:
            return
        try:
            self._on_restore(state)
        except Exception:
            pass

    def _mark_idle_if_drained(self) -> None:
        if self._queue.empty():
            self._end_speech_session()
            self._idle.set()

    def stop(self) -> None:
        """Interrupt immediately: drop queued clauses and SIGKILL the running `say`."""
        with self._lock:
            self._generation += 1
            process = self._process
            self._process = None
            self._current_text = None

        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break

        _kill_say(process)
        self._end_speech_session()
        self._idle.set()

    def wait_until_quiet(self, timeout: float | None = None) -> bool:
        """Block until the queue drains. Mostly for tests and clean shutdowns."""
        return self._idle.wait(timeout)

    def is_speaking(self) -> bool:
        with self._lock:
            return self._process is not None and self._process.poll() is None


# Module-level default, so callers can just `from utils import tts; tts.speak(...)`.
_speaker = Speaker()


def speak(text: str) -> bool:
    return _speaker.speak(text)


def stop() -> None:
    _speaker.stop()


def available() -> bool:
    return _speaker.available()


def wait_until_quiet(timeout: float | None = None) -> bool:
    return _speaker.wait_until_quiet(timeout)


def is_speaking() -> bool:
    return _speaker.is_speaking()


def currently_speaking() -> str | None:
    return _speaker.currently_speaking()


def recently_spoken() -> list[str]:
    return _speaker.recently_spoken()


def echo_candidates() -> tuple[str | None, list[str]]:
    return _speaker.echo_candidates()


def bind_cancel_flag(flag: threading.Event | None) -> None:
    _speaker.bind_cancel_flag(flag)
