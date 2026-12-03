"""Local speech-to-text with fuzzy wake/sleep trigger matching.

The matching half of this module is standard library only, so it can be imported and
tested without `pyaudio`, `mlx-whisper`, or a microphone. The audio dependencies are
imported lazily inside `VoiceListener`.

Privacy: nothing here ever reports what was said. Transcripts are passed to callbacks and
then dropped; status messages carry scores and counts only, because under launchd every
status line is appended to `logs/maximus_daemon.log`.
"""

import array
import difflib
import collections
import importlib
import queue
import os
import re
import threading
import time
from typing import Any, Callable

from voice.vad import StreamingVAD


ACTIVATION_PHRASES = [
    "maximus online",
    "wake up maximus",
    "listen in maximus",
    "maximus are you there",
    "arouse maximus",
    "maximus status report",
    "eyes open maximus",
    "maximus to my side",
    "system start maximus",
    "maximus report for duty",
    "maximus begin processing",
    "at attention maximus",
    "initialize maximus",
]

DEACTIVATION_PHRASES = [
    "stand down maximus",
    "halt maximus",
    "that's enough maximus",
    "maximus sleep",
    "cease operations",
    "maximus power down",
    "dismissed maximus",
    "maximus clear memory",
    "terminate session maximus",
    "go dark maximus",
    "maximus flush ram",
    "shut down maximus",
    "end of line maximus",
    "maximus deactivate",
    "retire maximus",
    "maximus sign off",
    "go to sleep maximus",
    "take a break maximus",
    "rest now maximus",
    "enter standby mode",
    "pause operations",
    "maximus standby",
    "hibernate maximus",
    "take five maximus",
    "stand down now",
]

# Hard mute: stop microphone capture while keeping the text daemon alive.
MUTE_PHRASES = [
    "mute microphone",
    "stop listening completely",
    "kill microphone",
    "maximus mute",
    "go deaf maximus",
    "cut the mic",
    "disable audio",
    "shut down listening",
    "total silence maximus",
    "terminate audio",
    "turn off microphone",
    "maximus go deaf",
    "kill audio",
]

ACTIVATE = "activate"
DEACTIVATE = "deactivate"
MUTE = "mute"

# Tuned against the positive/negative corpus in tests/test_triggers.py.
# Phase 10's larger Whisper model does not change this: every wake phrase already
# scores 1.000 on clean text, and 0.65 plus the precision gate is the lowest
# setting that still rejects "what does maximus mean in latin". Raising it would
# only hide remaining mishears; lowering it reintroduces that false positive.
MATCH_THRESHOLD = 0.65
# 0.75 is too generous: "what" scores exactly 0.75 against "halt".
WORD_MATCH_RATIO = 0.80
MIN_FUZZY_WORD_LENGTH = 4
MIN_PREFIX_LENGTH = 3
MIN_COVERAGE_GATE = 0.6
# Coverage alone can't carry a partial match at the lower threshold: "what does maximus
# mean in latin" covers two thirds of "listen in maximus". So a partly-present phrase
# must also account for a fair share of the words actually spoken.
MIN_PRECISION_GATE = 0.5

# Distinctive words that, if they appear in a trigger, must also appear in the
# transcript. "maximus" stops "please stand down from the podium"; "mic" stops
# "cut the cake" matching "cut the mic" at 0.78.
PHRASE_ANCHORS = (
    "maximus",
    "microphone",
    "mic",
    "audio",
    "deaf",
    "listening",
)
# Whisper often writes "mike" for "mic".
_MIC_FAMILY = {"mic", "mike", "microphone"}

# Maximus speaks aloud from Phase 7 on, and the microphone hears the speakers. Phase 7
# compared transcripts only against recently queued text and skipped the filter for
# trigger phrases; Whisper-mangled echoes then went to the LLM and he answered himself
# in a loop. Phase 7.1 matches against the string currently leaving the speakers, is
# much more willing to call a transcript an echo. During output (including its tail)
# even trigger-shaped transcripts require an independent vocal-energy onset.
ECHO_MATCH_RATIO = 0.62
ECHO_WORD_OVERLAP = 0.40
MIN_ECHO_WORDS = 1
MIN_ECHO_CONTAINMENT = 4
MIN_SINGLE_ECHO_WORD = 5

# Spoken while he is talking: cancel generation and kill `say`, stay ACTIVE.
BARGE_IN_PHRASES = [
    "stop",
    "stop maximus",
    "that's enough",
    "enough",
    "hold on",
    "wait",
    "wait maximus",
]

ECHO = "echo"
BARGE_IN = "barge_in"
SPEECH = "speech"
STANDBY = "standby"
NOISE = "noise"

# Audio capture
SAMPLE_RATE = 16000
FRAME_MS = 10
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000
CALIBRATION_SECONDS = 0.6
NOISE_MULTIPLIER = 3.5
MIN_RMS_THRESHOLD = 150.0
# Whisper invents repetitive text from room noise, so drop low-confidence utterances.
NO_SPEECH_THRESHOLD = 0.6
STATUS_SCORE_FLOOR = 0.4
# Short bursts of noise transcribe as "!" or "Agh!", which are not worth waking the LLM
# for. Trigger matching still sees every transcript; this only filters what is sent on.
MIN_CONTENT_LENGTH = 3
MIN_SPEECH_SECONDS = 0.12
# Clean endings close at 150 ms; soft/noisy endings get a small adaptive margin.
SILENCE_HANGOVER_SECONDS = 0.15
SOFT_ENDPOINT_SECONDS = 0.22
PRE_ROLL_FRAMES = 8
BARGE_ONSET_FRAMES = 2
BARGE_ENERGY_RATIO = 2.5
MAX_UTTERANCE_SECONDS = 12.0

# Phase 10: small.en is the accuracy upgrade that still fits a 16 GB Mac beside
# qwen2.5:14b (~9 GB) when ACTIVE. medium.en-mlx is available via
# MAXIMUS_WHISPER_REPO or --whisper-repo when unified memory allows it.
DEFAULT_WHISPER_REPO = "mlx-community/whisper-small.en-mlx"
MEDIUM_WHISPER_REPO = "mlx-community/whisper-medium.en-mlx"


def resolve_whisper_repo(override: str | None = None) -> str:
    """Pick the MLX Whisper repo: explicit override, then env, then small.en."""
    if override and override.strip():
        return override.strip()
    env = os.environ.get("MAXIMUS_WHISPER_REPO", "").strip()
    return env or DEFAULT_WHISPER_REPO


WHISPER_REPO = resolve_whisper_repo()

_PUNCTUATION = re.compile(r"[^a-z0-9]+")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def is_meaningful(text: str) -> bool:
    """Whether a transcript carries enough content to be worth sending to the LLM."""
    normalized = normalize(text)
    if not any(character.isalpha() for character in normalized):
        return False
    return len(normalized.replace(" ", "")) >= MIN_CONTENT_LENGTH


def collapse_repeats(text: str) -> str:
    """Fold Whisper's "I have a count. I have a count. ..." loops down to one copy."""
    sentences = _SENTENCE_SPLIT.split(text.strip())
    collapsed: list[str] = []
    for sentence in sentences:
        if not collapsed or normalize(sentence) != normalize(collapsed[-1]):
            collapsed.append(sentence)
    return " ".join(collapsed)


def normalize(text: str) -> str:
    return _PUNCTUATION.sub(" ", text.lower()).strip()


def _ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def _word_candidates(words: list[str]) -> list[str]:
    """Words plus adjacent pairs joined, so Whisper splitting "maximus" into
    "max emus" still matches."""
    candidates = list(words)
    candidates += [a + b for a, b in zip(words, words[1:])]
    return candidates


def _word_matches(candidate: str, target: str) -> bool:
    if candidate == target:
        return True
    if candidate in _MIC_FAMILY and target in _MIC_FAMILY:
        return True
    if len(candidate) >= MIN_PREFIX_LENGTH and target.startswith(candidate):
        return True
    if len(target) >= MIN_PREFIX_LENGTH and candidate.startswith(target):
        return True
    if len(candidate) >= MIN_FUZZY_WORD_LENGTH and len(target) >= MIN_FUZZY_WORD_LENGTH:
        return _ratio(candidate, target) >= WORD_MATCH_RATIO
    return False


def _coverage(text_words: list[str], phrase_words: list[str]) -> float:
    candidates = _word_candidates(text_words)
    matched = sum(
        1 for target in phrase_words if any(_word_matches(c, target) for c in candidates)
    )
    return matched / len(phrase_words)


def _precision(text_words: list[str], phrase_words: list[str]) -> float:
    """Fraction of the spoken words that belong to the phrase.

    Coverage asks "how much of the trigger is here?"; this asks "how much of what was
    said is the trigger?". A command is mostly trigger; a sentence that merely mentions
    Maximus is mostly other words.
    """
    if not text_words:
        return 0.0
    matched = sum(
        1 for word in text_words if any(_word_matches(word, target) for target in phrase_words)
    )
    return matched / len(text_words)


def _best_window_ratio(text_words: list[str], phrase: str, phrase_word_count: int) -> float:
    """Best character similarity over word windows, so a trigger buried in a longer
    transcript still scores well."""
    best = _ratio(" ".join(text_words), phrase)
    for size in {phrase_word_count - 1, phrase_word_count, phrase_word_count + 1}:
        if size < 1 or size > len(text_words):
            continue
        for start in range(len(text_words) - size + 1):
            window = " ".join(text_words[start : start + size])
            best = max(best, _ratio(window, phrase))
    return best


def phrase_score(text: str, phrase: str) -> float:
    """How strongly `text` resembles the trigger `phrase`, from 0.0 to 1.0."""
    normalized_text = normalize(text)
    normalized_phrase = normalize(phrase)
    if not normalized_text or not normalized_phrase:
        return 0.0

    text_words = normalized_text.split()
    phrase_words = normalized_phrase.split()

    anchors = [word for word in PHRASE_ANCHORS if word in phrase_words]
    if anchors:
        candidates = _word_candidates(text_words)
        if not all(
            any(_word_matches(c, anchor) for c in candidates) for anchor in anchors
        ):
            return 0.0
    else:
        # Without a distinctive word to anchor on, demand that the whole utterance be
        # the command, so "the senate will cease operations review tomorrow" stays
        # conversation. Same rule covers "pause operations" and "enter standby mode".
        return _ratio(normalized_text, normalized_phrase)

    coverage = _coverage(text_words, phrase_words)

    # Below the gate, too little of the phrase is present to trust a character-level
    # score: "maximus" alone is 0.74 similar to "halt maximus".
    if coverage < MIN_COVERAGE_GATE:
        return coverage

    # A fragment of the phrase adrift in a longer sentence is conversation, not a command.
    if coverage < 1.0:
        precision = _precision(text_words, phrase_words)
        if precision < MIN_PRECISION_GATE:
            return coverage * precision

    return max(coverage, _best_window_ratio(text_words, normalized_phrase, len(phrase_words)))


def is_echo(text: str, spoken: list[str] | None = None, current: str | None = None) -> bool:
    """Whether `text` looks like Maximus's own speech returning through the microphone.

    `current` is whatever `say` is reading right now and is checked first. The
    microphone usually catches a clause mid-way, so each candidate is compared by
    containment, sliding-window similarity, and word overlap — Whisper rarely repeats
    the written line exactly.
    """
    if spoken is None:
        from utils import tts
        active, spoken = tts.echo_candidates()
        current = current or active
    candidates: list[str] = []
    if current:
        candidates.append(current)
    for sentence in spoken:
        if sentence and sentence not in candidates:
            candidates.append(sentence)

    text_words = normalize(text).split()
    if len(text_words) < MIN_ECHO_WORDS:
        return False

    heard = " ".join(text_words)
    for sentence in candidates:
        spoken_words = normalize(sentence).split()
        if not spoken_words:
            continue
        spoken_line = " ".join(spoken_words)

        if len(heard) >= MIN_ECHO_CONTAINMENT and (
            heard in spoken_line or spoken_line in heard
        ):
            return True

        if _best_window_ratio(spoken_words, heard, len(text_words)) >= ECHO_MATCH_RATIO:
            return True
        if _best_window_ratio(text_words, spoken_line, len(spoken_words)) >= ECHO_MATCH_RATIO:
            return True

        overlap = sum(
            1
            for word in text_words
            if any(
                _word_matches(word, target) or _word_matches(target, word)
                for target in spoken_words
            )
        )
        if len(text_words) == 1:
            if len(text_words[0]) >= MIN_SINGLE_ECHO_WORD and overlap == 1:
                return True
            continue
        if overlap / len(text_words) >= ECHO_WORD_OVERLAP:
            return True
    return False


def is_barge_in(text: str) -> bool:
    """A short spoken 'stop talking' that is not a full sleep command."""
    normalized = normalize(text)
    words = normalized.split()
    if not words:
        return False
    if normalized in {"stop", "enough", "wait", "hold on"}:
        return True
    if words[0] in {"stop", "wait"} and len(words) <= 3:
        return True
    phrase, _score = match_phrase(text, BARGE_IN_PHRASES)
    return phrase is not None


def decide_heard(
    text: str,
    *,
    active: bool,
    speaking: bool,
    current: str | None,
    recent: list[str],
    speech_confirmed: bool = False,
) -> tuple[str, str | None, float]:
    """Decide what a transcript is, echo-first.

    Returns `(action, matched phrase, score)` where action is one of
    `ECHO`, `ACTIVATE`, `DEACTIVATE`, `MUTE`, `BARGE_IN`, `SPEECH`, `STANDBY`, `NOISE`.

    Echo is applied before trigger matching: if the current TTS line contains the
    words, they are his voice coming back, not a command. While `say` is running,
    leftover non-echo transcripts are treated as echo too — Whisper hallucinates
    freely from speaker audio, and those lines share almost no words with the
    source yet still used to be sent to the LLM, which is the loop. Triggers also
    require a capture-time energy onset during playback or its acoustic tail.
    """
    if is_echo(text, recent, current=current):
        return ECHO, None, 0.0
    if speaking and not speech_confirmed:
        return ECHO, None, 0.0

    trigger, phrase, score = classify_trigger(
        text,
        check_activation=not active or speaking,
        check_deactivation=active,
        check_mute=True,
    )
    if trigger == MUTE:
        return MUTE, phrase, score
    if trigger == DEACTIVATE:
        return DEACTIVATE, phrase, score
    if trigger == ACTIVATE:
        return ACTIVATE, phrase, score

    if (speaking or active) and is_barge_in(text):
        return BARGE_IN, None, score
    if not active:
        return STANDBY, None, score
    if is_meaningful(text):
        return SPEECH, None, score
    return NOISE, None, score


def match_phrase(
    text: str, phrases: list[str], threshold: float = MATCH_THRESHOLD
) -> tuple[str | None, float]:
    """Return the best matching phrase and its score, or (None, score) if under threshold."""
    best_phrase = None
    best_score = 0.0

    for phrase in phrases:
        score = phrase_score(text, phrase)
        if score > best_score:
            best_phrase, best_score = phrase, score

    if best_score < threshold:
        return None, best_score
    return best_phrase, best_score


def classify_trigger(
    text: str,
    check_activation: bool = True,
    check_deactivation: bool = True,
    check_mute: bool = True,
    threshold: float = MATCH_THRESHOLD,
) -> tuple[str | None, str | None, float]:
    """Classify a transcript as activate, sleep, hard-mute, or none.

    Returns `(ACTIVATE | DEACTIVATE | MUTE | None, matched phrase, score)`. Mute wins a
    tie — it is the explicit kill switch. Sleep beats wake.
    """
    mute_phrase, mute_score = (
        match_phrase(text, MUTE_PHRASES, threshold) if check_mute else (None, 0.0)
    )
    deactivate_phrase, deactivate_score = (
        match_phrase(text, DEACTIVATION_PHRASES, threshold)
        if check_deactivation
        else (None, 0.0)
    )
    activate_phrase, activate_score = (
        match_phrase(text, ACTIVATION_PHRASES, threshold)
        if check_activation
        else (None, 0.0)
    )

    best = max(mute_score, deactivate_score, activate_score)
    if mute_phrase and mute_score >= best:
        return MUTE, mute_phrase, mute_score
    if deactivate_phrase and deactivate_score >= activate_score:
        return DEACTIVATE, deactivate_phrase, deactivate_score
    if activate_phrase:
        return ACTIVATE, activate_phrase, activate_score
    return None, None, best


def _rms(samples: array.array) -> float:
    if not samples:
        return 0.0
    return (sum(sample * sample for sample in samples) / len(samples)) ** 0.5


class EnergyVAD:
    """Cheap adaptive RMS gate with hysteresis and bounded endpoint delay."""

    def __init__(self, threshold=MIN_RMS_THRESHOLD):
        self.noise = threshold / NOISE_MULTIPLIER
        self.active = False
        self.peak = 0.0

    @property
    def threshold(self):
        return max(MIN_RMS_THRESHOLD, self.noise * NOISE_MULTIPLIER)

    def update(self, level):
        voiced = level >= self.threshold * (0.65 if self.active else 1.0)
        self.active = voiced
        if voiced:
            self.peak = max(self.peak, level)
        else:
            self.noise = 0.98 * self.noise + 0.02 * min(level, self.threshold)
        return voiced

    def endpoint_frames(self):
        seconds = SILENCE_HANGOVER_SECONDS if self.peak >= 2 * self.threshold else SOFT_ENDPOINT_SECONDS
        return round(seconds * 1000 / FRAME_MS)


class BargeGate:
    """Detect near-field energy onset over a learned speaker-output baseline.

    This is a heuristic, not acoustic echo cancellation. Transcript echo filtering
    remains mandatory. The first 100 ms of audible output establishes the level;
    startup silence and pauses cannot lower the baseline and self-trigger later.
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.baseline = 0.0
        self.frames = 0
        self.onset = 0

    def update(self, level, threshold):
        if self.frames < 10:
            if level >= threshold:
                self.frames += 1
            self.baseline = max(self.baseline, level)
            return False
        excess = level >= max(threshold * 2, self.baseline * BARGE_ENERGY_RATIO)
        self.onset = self.onset + 1 if excess else 0
        if not excess:
            self.baseline = max(self.baseline, level)
        return self.onset >= BARGE_ONSET_FRAMES


class VoiceListener:
    """Continuously transcribes microphone speech and reports triggers.

    Capture never waits for transcription. Trigger callbacks run on the decoder
    thread; ordinary speech goes to `on_speech` for the assistant's response loop.
    """

    def __init__(
        self,
        on_activate: Callable[[str], None],
        on_deactivate: Callable[[str], None],
        on_speech: Callable[[str], None],
        is_active: Callable[[], bool],
        whisper_repo: str | None = None,
        on_status: Callable[[str], None] | None = None,
        recently_spoken: Callable[[], list[str]] | None = None,
        currently_speaking: Callable[[], str | None] | None = None,
        is_speaking: Callable[[], bool] | None = None,
        on_interrupt: Callable[[], None] | None = None,
        on_mute: Callable[[str], None] | None = None,
        echo_guard_active: Callable[[], bool] | None = None,
        on_barge_in: Callable[[int], None] | None = None,
        is_generating: Callable[[], bool] | None = None,
        on_activity: Callable[[str, float], None] | None = None,
        playback_reference: Callable | None = None,
    ) -> None:
        self.on_activate = on_activate
        self.on_deactivate = on_deactivate
        self.on_mute = on_mute or (lambda _text: None)
        self.on_speech = on_speech
        self.is_active = is_active
        self.whisper_repo = resolve_whisper_repo(whisper_repo)
        self.on_status = on_status or (lambda message: None)
        self.recently_spoken = recently_spoken or (lambda: [])
        self.currently_speaking = currently_speaking or (lambda: None)
        self.is_speaking = is_speaking or (lambda: False)
        self.echo_guard_active = echo_guard_active or self.is_speaking
        # Instant barge-in: set cancel_generation_flag and kill `say`.
        self.on_interrupt = on_interrupt or (lambda: None)

        self.on_barge_in = on_barge_in or (lambda onset_ns: self.on_interrupt())
        self.on_activity = on_activity
        self.playback_reference = playback_reference
        self.is_generating = is_generating or (lambda: False)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._whisper: Any = None
        self._numpy: Any = None
        self._threshold = MIN_RMS_THRESHOLD
        self._decode_thread = None
        self._audio_queue = queue.Queue(maxsize=2)
        self._model_lock = threading.Lock()
        self._model = None
        self._loaded = False
        self._audio_generation = 0

    def load_model(self) -> None:
        """Pin and warm one MLX model; never load audio dependencies in silent mode."""
        if os.environ.get("MAXIMUS_SILENT") == "1":
            raise RuntimeError("Microphone is disabled in silent mode.")
        with self._model_lock:
            if self._loaded:
                return
            import mlx_whisper
            import mlx.core as mx
            import numpy
            self._whisper, self._numpy = mlx_whisper, numpy
            holder = importlib.import_module("mlx_whisper.transcribe").ModelHolder
            self._model = holder.get_model(self.whisper_repo, mx.float16)
            mx.eval(self._model.parameters())
            self._transcribe(numpy.zeros(SAMPLE_RATE, dtype=numpy.float32))
            self._loaded = True
        self.on_status(f"Whisper ready ({self.whisper_repo}).")

    def _transcribe(self, audio: Any) -> tuple[str, float]:
        """Transcribe audio, returning the text and Whisper's no-speech probability."""
        result = self._whisper.transcribe(
            audio,
            path_or_hf_repo=self.whisper_repo,
            language="en",
            fp16=True,
            condition_on_previous_text=False,
            temperature=0.0,
            word_timestamps=False,
            without_timestamps=True,
        )
        segments = result.get("segments") or []
        probabilities = [
            segment["no_speech_prob"] for segment in segments if "no_speech_prob" in segment
        ]
        no_speech = sum(probabilities) / len(probabilities) if probabilities else 0.0
        return str(result.get("text", "")).strip(), no_speech

    def start(self) -> bool:
        if os.environ.get("MAXIMUS_SILENT") == "1" or self.is_running():
            return False
        if self._decode_thread is not None and self._decode_thread.is_alive():
            return False
        self._stop.clear()
        self._audio_generation += 1
        self._audio_queue = queue.Queue(maxsize=2)
        self._decode_thread = threading.Thread(target=self._decode_loop, name="maximus-whisper", daemon=True)
        self._thread = threading.Thread(target=self._run, name="maximus-microphone", daemon=True)
        try:
            self._decode_thread.start()
            self._thread.start()
        except RuntimeError:
            self.stop()
            raise
        return True

    def stop(self) -> None:
        self._stop.set()
        self._audio_generation += 1
        while True:
            try:
                self._audio_queue.get_nowait()
            except queue.Empty:
                break

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def is_loaded(self) -> bool:
        return self._loaded

    def wait_until_stopped(self, timeout: float = 2.0) -> bool:
        """Wait for the microphone thread when called from a different thread."""
        if self._thread is None or self._thread is threading.current_thread():
            return not self.is_running()
        self._thread.join(timeout)
        return not self.is_running()

    def _calibrate(self, stream: Any) -> None:
        levels = []
        for _ in range(int(CALIBRATION_SECONDS * 1000 / FRAME_MS)):
            levels.append(_rms(self._read_frame(stream)))
        noise = sorted(levels)[len(levels) // 2] if levels else 0.0
        self._threshold = max(MIN_RMS_THRESHOLD, noise * NOISE_MULTIPLIER)

    @staticmethod
    def _read_frame(stream: Any) -> array.array:
        raw = stream.read(FRAME_SAMPLES, exception_on_overflow=False)
        samples = array.array("h")
        samples.frombytes(raw)
        return samples

    def _run(self) -> None:
        try:
            self._capture()
        except Exception:
            self.on_status("Microphone capture unavailable.")
        finally:
            self.stop()

    def _capture(self) -> None:
        import pyaudio

        audio_api = pyaudio.PyAudio()
        try:
            stream = audio_api.open(
                format=pyaudio.paInt16,
                channels=1,
                rate=SAMPLE_RATE,
                input=True,
                frames_per_buffer=FRAME_SAMPLES,
            )
        except Exception as e:
            audio_api.terminate()
            self.on_status(
                f"Microphone unavailable ({e}). Grant Microphone permission in "
                "System Settings > Privacy & Security > Microphone."
            )
            return

        try:
            self._calibrate(stream)
            self.on_status(f"Listening (noise gate {self._threshold:.0f}).")
            self._listen_loop(stream)
        finally:
            try:
                stream.close()
            finally:
                audio_api.terminate()

    def _submit_audio(self, samples, captured_speaking=False, captured_current=None,
                      interrupted=False, captured_recent=()):
        task = (samples, captured_speaking, captured_current, interrupted,
                self._audio_generation, tuple(captured_recent))
        try:
            self._audio_queue.put_nowait(task)
        except queue.Full:
            # Keep latency/memory bounded when decoding falls behind; never backlog
            # old commands for later execution after an interruption.
            try:
                self._audio_queue.get_nowait()
            except queue.Empty:
                pass
            self._audio_queue.put_nowait(task)

    def _decode_loop(self):
        while not self._stop.is_set():
            try:
                samples, speaking, current, interrupted, generation, recent = self._audio_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                self._handle_utterance(samples, captured_speaking=speaking,
                                       captured_current=current, interrupted=interrupted,
                                       generation=generation, captured_recent=recent)
            except Exception:
                self.on_status("Voice callback failed; listening continues.")

    def _listen_loop(self, stream: Any) -> None:
        utterance = array.array("h")
        preroll = collections.deque(maxlen=PRE_ROLL_FRAMES)
        vad, detector = EnergyVAD(self._threshold), StreamingVAD(self._threshold)
        silence_frames = speech_frames = 0
        captured_speaking, captured_current, interrupted = False, None, False
        captured_recent = collections.deque(maxlen=32)
        next_activity = 0.
        max_samples = int(MAX_UTTERANCE_SECONDS * SAMPLE_RATE)
        while not self._stop.is_set():
            try:
                frame = self._read_frame(stream)
            except Exception:
                self.on_status("Audio read failed; microphone capture stopped.")
                return
            level = _rms(frame)
            speaking = bool(self.is_speaking())
            guarded = speaking or bool(self.echo_guard_active())
            if not utterance and not guarded:
                captured_speaking, captured_current, interrupted = False, None, False
                captured_recent.clear()
            generating = self.is_generating()
            reference = self.playback_reference() if guarded and self.playback_reference else None
            onset = detector.feed(frame, playback=guarded, generating=generating, reference=reference)
            if self.on_activity and time.monotonic() >= next_activity:
                self.on_activity('speaking' if speaking else 'thinking' if generating else
                                 'listening' if self.is_active() else 'idle', min(1., level/4000))
                next_activity = time.monotonic() + .2
            if guarded:
                captured_speaking = True
                captured_current = self.currently_speaking() or captured_current
                for text in [*self.recently_spoken(), captured_current]:
                    if text and text not in captured_recent:
                        captured_recent.append(text)
            if onset is not None and not interrupted:
                self._audio_generation += 1
                while True:
                    try:
                        self._audio_queue.get_nowait()
                    except queue.Empty:
                        break
                self.on_barge_in(onset)
                interrupted = True
                utterance = array.array("h", (sample for old in preroll for sample in old))
                speech_frames = 0
            # The neural detector can hang on to silence for several frames.
            # Start the established 150/220 ms endpoint at the acoustic offset.
            voiced = vad.update(level) and detector.speech
            if voiced:
                if not utterance:
                    utterance.extend(sample for old in preroll for sample in old)
                utterance.extend(frame)
                speech_frames += 1
                silence_frames = 0
            elif utterance:
                utterance.extend(frame)
                silence_frames += 1
            preroll.append(frame)
            if not utterance or not (silence_frames >= vad.endpoint_frames() or len(utterance) >= max_samples):
                continue
            if speech_frames * FRAME_MS >= MIN_SPEECH_SECONDS * 1000:
                self._submit_audio(utterance, captured_speaking, captured_current,
                                   interrupted, tuple(captured_recent))
            utterance = array.array("h")
            silence_frames = speech_frames = 0
            captured_speaking, captured_current, interrupted = False, None, False
            captured_recent.clear()
            vad.peak = 0.0
            preroll.clear()

    def _handle_utterance(self, samples: array.array, *, captured_speaking=False,
                          captured_current=None, interrupted=False, generation=None,
                          captured_recent=()) -> None:
        if self._stop.is_set() or (generation is not None and generation != self._audio_generation):
            return
        if captured_speaking and not interrupted:
            # No independent vocal onset: do not even ask Whisper to invent text
            # from the speaker signal. This includes wake/sleep/mute hallucinations.
            return
        audio = self._numpy.frombuffer(samples.tobytes(), dtype=self._numpy.int16)
        audio = audio.astype(self._numpy.float32) / 32768.0

        try:
            text, no_speech = self._transcribe(audio)
        except Exception:
            self.on_status("Transcription failed; listening continues.")
            return

        if (self._stop.is_set() or (generation is not None and generation != self._audio_generation)
                or not text or no_speech > NO_SPEECH_THRESHOLD):
            return

        text = collapse_repeats(text)
        action, _phrase, score = decide_heard(
            text,
            active=self.is_active(),
            speaking=bool(captured_speaking or self.is_speaking() or self.echo_guard_active()),
            current=captured_current or self.currently_speaking(),
            recent=[*captured_recent, *self.recently_spoken()],
            speech_confirmed=interrupted,
        )

        if action == ECHO:
            self.on_status("(ignoring own voice from the speakers)")
        elif action == MUTE:
            self.on_interrupt()
            self.on_mute(text)
        elif action == DEACTIVATE:
            self.on_interrupt()
            self.on_deactivate(text)
        elif action == BARGE_IN:
            self.on_interrupt()
            self.on_status("(barge-in: speech cancelled)")
        elif action == ACTIVATE:
            if captured_speaking or self.is_speaking():
                self.on_interrupt()
            self.on_activate(text)
        elif action == STANDBY:
            if score >= STATUS_SCORE_FLOOR:
                # Near-miss diagnostics report the score only. Never the words: under
                # launchd every status line lands in logs/maximus_daemon.log.
                self.on_status(f"(standby, no wake phrase; best score {score:.2f})")
        elif action == SPEECH:
            # A new question while he is still generating (but the mouth has closed)
            # still has to cut the leftover tokens, or the two replies overlap.
            if self.is_speaking():
                self.on_interrupt()
            self.on_speech(text)
        else:
            self.on_status("(active, ignoring a noise burst)")
