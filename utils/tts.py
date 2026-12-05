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
import codecs
import functools
import logging
import pty
import re
import shutil
import signal
from utils import processes as subprocess
import threading
import time
from typing import Callable
from utils.voice_history import SpokenProgress, notify_progress


# Requested default; actual playback resolves installed voices lazily on the worker.
DEFAULT_VOICE = "Tom"
VOICE = os.environ.get("MAXIMUS_TTS_VOICE", "").strip() or DEFAULT_VOICE
# say lists names/locales, not gender or pitch. Prefer known natural male voices;
# this is a deterministic preference order, not a measured acoustic pitch ranking.
DEEP_MALE_VOICES = ("Tom", "Oliver", "Alex", "Daniel", "Rishi", "Fred", "Ralph", "Bruce")
# Set MAXIMUS_TTS=0 to keep Maximus silent (useful for tests and shared rooms).
ENABLED = os.environ.get("MAXIMUS_TTS", "1") != "0" and os.environ.get("MAXIMUS_SILENT") != "1"
# Optional `say -a` target. A device ID or name substring; `say -a '?'` lists them.
# Empty / unset keeps the system default output.
AUDIO_DEVICE = os.environ.get("MAXIMUS_AUDIO_DEVICE", "").strip() or None
# Off by default. Only an explicit 1 enables media pause/resume, never volume changes.
DUCK_ENABLED = os.environ.get("MAXIMUS_DUCK", "0") == "1"
SAY_BINARY = "say"
MAX_QUEUED_CLAUSES = 128
WORKER_IDLE_SECONDS = 2.0
# The microphone hears the speakers, so the listener needs to know what Maximus just said
# in order to discard its own echo. Anything older than this can no longer be in the air.
ECHO_MEMORY_SECONDS = 20.0
ECHO_MEMORY_SIZE = 32
ECHO_TAIL_SECONDS = 0.5
# say's interactive output wraps the word being spoken in ANSI bold. Its first highlight
# is when the clause starts sounding: on a MacBook Air `say` launches, loads its voice and
# opens the output for about one second before any audio (measured December 5, 2026), so
# the in-RAM playback reference is anchored here, never at process launch.
SPEECH_STARTED = b"\x1b[1m"


@functools.lru_cache(maxsize=4)
def _installed_voices(binary: str) -> tuple[tuple[str, str], ...]:
    """Read local voice metadata only. Never synthesize audio or download a voice."""
    options = dict(capture_output=True, text=True, check=True)
    try:
        result = subprocess.run([binary, "-v", "?"], timeout=2.0, **options)
    except subprocess.TimeoutExpired:
        # A cold macOS voice registry can take longer while a local model loads.
        result = subprocess.run([binary, "-v", "?"], timeout=6.0, **options)
    voices = []
    for line in result.stdout.splitlines():
        match = re.match(r"^\s*(.+?)\s+([a-z]{2,3}_[A-Za-z0-9_]+)\s+#", line)
        if match and (match[1], match[2]) not in voices:
            voices.append((match[1], match[2]))
    return tuple(voices)


def get_deep_male_voice(requested: str | None = None) -> str | None:
    """Resolve an override or the preferred installed male voice; fail closed.

    Environment overrides are read on each call, including after module import.
    Explicit installed overrides may select any voice. Localized/enhanced names
    remain intact, so e.g. Daniel (English (UK)) works on newer macOS versions.
    """
    requested = (requested if requested is not None else
                 os.environ.get("MAXIMUS_TTS_VOICE", "")).strip() or DEFAULT_VOICE
    try:
        voices = _installed_voices(SAY_BINARY)
    except (OSError, subprocess.SubprocessError):
        return None
    for name, _locale in voices:
        if name.casefold() == requested.casefold():
            return name
    for preferred in (requested, *DEEP_MALE_VOICES):
        for name, locale in voices:
            if (locale.startswith("en_") and
                    name.split(" (", 1)[0].casefold() == preferred.casefold()):
                return name
    return None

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
    Optional fast_start releases a complete 3–4 word opening without lookahead.
    """

    def __init__(self, fast_start: bool = False) -> None:
        self._buffer = ""
        self._pending = ""
        self._fast_start = fast_start
        self._started = False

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
        initial = []
        if self._fast_start and not self._started:
            # Wait for a complete word boundary, never cut a streamed token/number.
            lead = re.match(r"^\s*((?:\S+\s+){2,3}\S+[.!?])(?=\s|$)", self._buffer)
            if lead is None:
                lead = re.match(r"^\s*((?:\S+\s+){3}\S+)\s+", self._buffer)
            if lead:
                initial = [lead[1].strip()]
                self._buffer = self._buffer[lead.end():]
                self._started = True
            else:
                return []
        parts = _CHUNK_END.split(self._buffer)
        # The trailing part has no terminator yet, so it stays buffered.
        self._buffer = parts.pop() if parts else ""
        ready: list[str] = initial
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
    voice: str | None = None,
    audio_device: str | None = AUDIO_DEVICE,
) -> list[str]:
    """Allow only voice/device options; speech cannot inject flags or voice controls."""
    if voice is None:
        voice = get_deep_male_voice()
    if not voice:
        raise OSError("No suitable local speech voice is available.")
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
    if process is None:
        return
    # An exited leader can still own live helpers. Always signal the private group;
    # the ownership registry retains it until both leader and helpers are gone.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            if process.poll() is None:
                process.kill()
        except (ProcessLookupError, OSError):
            pass
    # Never waitpid on the microphone/cancellation thread. Phase 18.5's owned
    # child reaper and the speaker worker perform collection asynchronously.


class Speaker:
    """A queue and a worker thread in front of `say`."""

    def __init__(
        self,
        voice: str | None = None,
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
        self._queue: collections.deque[tuple[int, str, Callable | None]] = collections.deque()
        self._worker: threading.Thread | None = None
        self._process: subprocess.Popen[bytes] | None = None
        self._reference_renderer = None
        self._reference = None
        self._progress: SpokenProgress | None = None
        self._current_text: str | None = None
        self._echo_until = 0.0
        self._abandoned: collections.deque[Callable] = collections.deque()
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)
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

    def playback_reference(self):
        with self._lock:
            if self._process is None and time.monotonic() >= self._echo_until:
                self._reference = None
            return self._reference

    def _ensure_worker(self) -> None:
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._run, daemon=True)
            self._worker.start()

    def speak(self, text: str, on_progress=None) -> bool:
        """Queue one clause. Returns False if it was empty or TTS is unavailable."""
        if not self.available():
            return False
        spoken = speakable(text)
        if not spoken:
            return False
        with self._condition:
            if len(self._queue) + len(self._abandoned) >= MAX_QUEUED_CLAUSES:
                return False
            try:
                self._ensure_worker()
            except RuntimeError:
                return False
            self._idle.clear()
            self._queue.append((self._generation, spoken, on_progress))
            self._condition.notify()
        return True

    def currently_speaking(self) -> str | None:
        """The exact string `say` is reading right now, or None if the mouth is closed."""
        with self._lock:
            if self._process is None or self._process.poll() is not None:
                return None
            return self._current_text

    def recently_spoken(self) -> list[str]:
        """RAM-only echo context, including interrupted text; never durable history."""
        cutoff = time.monotonic() - ECHO_MEMORY_SECONDS
        with self._lock:
            return [text for spoken_at, text in self._spoken if spoken_at >= cutoff]

    def echo_candidates(self) -> tuple[str | None, list[str]]:
        """Current utterance first, then everything still in acoustic memory."""
        with self._lock:
            cutoff = time.monotonic() - ECHO_MEMORY_SECONDS
            current = self._current_text if self._process is not None else None
            return current, [text for stamp, text in self._spoken if stamp >= cutoff]

    def echo_guard_active(self) -> bool:
        """Playback plus a 500 ms acoustic tail, including hard interruption."""
        with self._lock:
            return self._process is not None or time.monotonic() < self._echo_until

    def _remember_finished(self) -> None:
        # Caller holds _lock. Timestamp from completion, not clause start: a long
        # clause must still be filterable after it exits or is killed.
        if self._current_text is not None:
            now = time.monotonic()
            entry = (now, self._current_text)
            if self._spoken and self._spoken[-1][1] == self._current_text:
                self._spoken[-1] = entry
            else:
                self._spoken.append(entry)
            self._echo_until = now + ECHO_TAIL_SECONDS

    def _aborting(self, generation: int) -> bool:
        with self._lock:
            if generation != self._generation:
                return True
            flag = self._cancel_flag
        return flag is not None and flag.is_set()

    def _run(self) -> None:
        while True:
            with self._condition:
                if not self._condition.wait_for(lambda: self._queue or self._abandoned,
                                                timeout=WORKER_IDLE_SECONDS):
                    # Keep a worker warm between clauses, then release its Speaker.
                    # speak() starts its replacement under this same lock.
                    self._reference = None
                    self._worker = None
                    return
                abandoned = tuple(self._abandoned)
                self._abandoned.clear()
                item = self._queue.popleft() if self._queue else None
            for callback in abandoned:
                notify_progress(callback, 0, True)
            if item is None:
                self._mark_idle_if_drained()
                continue
            generation, text, on_progress = item
            if self._aborting(generation):
                notify_progress(on_progress, 0, True)
                self._mark_idle_if_drained()
                continue

            self._begin_speech_session()
            if self._aborting(generation):
                notify_progress(on_progress, 0, True)
                self._mark_idle_if_drained()
                continue
            master = slave = None
            renderer, reference = self._reference_renderer, None
            progress = SpokenProgress(text, on_progress) if on_progress is not None else None
            decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
            start_marker = bytearray()
            try:
                voice = get_deep_male_voice(self.voice)
                if voice is None:
                    raise OSError("No suitable local speech voice is available.")
                # Discovery can take time; stop() must invalidate this clause too.
                if self._aborting(generation):
                    raise OSError("Speech cancelled before playback.")
                command = build_say_command(text, voice=voice, audio_device=self.audio_device)
                reference = renderer.begin(text, voice) if renderer else None
                options = {}
                if progress is not None or reference is not None:
                    # Word highlights report spoken progress and, for the playback reference,
                    # when the clause actually starts sounding (see SPEECH_STARTED).
                    master, slave = pty.openpty()
                    os.set_blocking(master, False)
                    command.insert(-2, '--interactive=bold')
                    options = {'env': {**os.environ, 'TERM': 'xterm'}, 'stdin': subprocess.DEVNULL}
                process = subprocess.Popen(command, stdout=slave if slave is not None else subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL, start_new_session=True, **options)
                # reference.start_ns stays None (no echo comparison) until the first highlight.
            except OSError:
                if renderer:
                    renderer.finish(reference)
                if master is not None:
                    os.close(master)
                if progress is not None:
                    progress.finish(False)
                self._mark_idle_if_drained()
                continue
            finally:
                if slave is not None:
                    os.close(slave)

            def read_progress():
                if master is None:
                    return
                if progress is not None and self._aborting(generation):
                    progress.freeze()
                    return
                try:
                    # One bounded read per poll keeps cancellation responsive.
                    data = os.read(master, 65536)
                except (BlockingIOError, OSError):
                    return
                if not data:
                    return
                if reference is not None and reference.start_ns is None:
                    arrived = time.monotonic_ns()
                    start_marker.extend(data)
                    if SPEECH_STARTED in start_marker:
                        reference.start_ns = arrived
                    else:
                        del start_marker[:1 - len(SPEECH_STARTED)]  # keep a marker split across reads
                if progress is not None:
                    progress.feed(decoder.decode(data))

            with self._lock:
                stale = generation != self._generation
                flag = self._cancel_flag
                cancelled = flag is not None and flag.is_set()
                if stale or cancelled:
                    kill_now = process
                    if progress is not None:
                        progress.freeze()
                    self._spoken.append((time.monotonic(), text))
                    self._echo_until = time.monotonic() + ECHO_TAIL_SECONDS
                else:
                    kill_now = None
                    self._process = process
                    self._reference = reference
                    self._progress = progress
                    self._current_text = command[-1]
                    self._spoken.append((time.monotonic(), text))

            success = False
            try:
                if kill_now is not None:
                    _kill_say(kill_now)
                else:
                    self._wait_or_abort(process, generation, read_progress)
                    success = process.poll() == 0 and not self._aborting(generation)
            except Exception:
                logging.getLogger(__name__).warning('Speech playback unavailable; releasing owned process.')
            finally:
                if not success and progress is not None:
                    progress.freeze()
                # Also releases helpers after a successful leader exit. No wait here;
                # the existing Phase 18.5 reaper owns all child collection.
                _kill_say(process)
                if renderer:
                    renderer.finish(reference)
                try:
                    read_progress()
                finally:
                    if master is not None:
                        os.close(master)
                    try:
                        if progress is not None:
                            progress.finish(success)
                    finally:
                        with self._lock:
                            if self._process is process:
                                self._remember_finished()
                                self._process = None
                                self._progress = None
                                self._current_text = None
                        self._mark_idle_if_drained()

    def _wait_or_abort(self, process: subprocess.Popen[bytes], generation: int, read_progress=lambda: None) -> None:
        while True:
            if self._aborting(generation):
                _kill_say(process)
                return
            read_progress()
            try:
                process.wait(timeout=0.01)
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
        with self._lock:
            drained = not self._queue and not self._abandoned and self._process is None
        if drained:
            self._end_speech_session()
            with self._lock:
                if not self._queue and not self._abandoned and self._process is None:
                    self._idle.set()

    def stop(self) -> None:
        """Invalidate queued speech and signal say without waiting for any process."""
        with self._condition:
            self._generation += 1
            self._abandoned.extend(item[2] for item in self._queue
                                   if len(item) == 3 and item[2] is not None)
            self._queue.clear()
            process = self._process
            if self._progress is not None:
                self._progress.freeze()
            self._remember_finished()
            self._process = None
            self._progress = None
            self._current_text = None
            if not self._ducking and not self._abandoned:
                self._idle.set()
            self._condition.notify()
        _kill_say(process)
        # History callbacks and optional media restoration stay off this hot path.

    def wait_until_quiet(self, timeout: float | None = None) -> bool:
        """Block until the queue drains. Mostly for tests and clean shutdowns."""
        return self._idle.wait(timeout)

    def is_speaking(self) -> bool:
        with self._lock:
            return self._process is not None and self._process.poll() is None


# Module-level default, so callers can just `from utils import tts; tts.speak(...)`.
_speaker = Speaker()


def enable_playback_reference(calibration=None, route_probe=None):
    """Render each clause's waveform in RAM for echo rejection (explicit voice mode only).

    ``calibration`` is an optional validated room calibration (voice.echo); each clause
    applies it only while ``route_probe`` still reports the route it was measured on.
    """
    if os.environ.get('MAXIMUS_SILENT') != '1' and _speaker._reference_renderer is None:
        from voice.echo import ReferenceRenderer
        _speaker._reference_renderer = ReferenceRenderer(calibration, route_probe=route_probe)
    return _speaker.playback_reference


def close_playback_reference():
    renderer, _speaker._reference_renderer = _speaker._reference_renderer, None
    if renderer:
        renderer.close()
    with _speaker._lock:
        _speaker._reference = None


def speak(text: str, on_progress=None) -> bool:
    return _speaker.speak(text, on_progress=on_progress)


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


def echo_guard_active() -> bool:
    return _speaker.echo_guard_active()


def bind_cancel_flag(flag: threading.Event | None) -> None:
    _speaker.bind_cancel_flag(flag)


def trim_audio(critical=False):
    with _speaker._lock:
        now = time.monotonic()
        while _speaker._spoken and now - _speaker._spoken[0][0] > ECHO_MEMORY_SECONDS:
            _speaker._spoken.popleft()
        if critical and not _speaker._queue and _speaker._process is None and now > _speaker._echo_until:
            _speaker._spoken.clear()
