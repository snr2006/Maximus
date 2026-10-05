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
import os
import re
import threading
import time
from typing import Any, Callable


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
# much more willing to call a transcript an echo, and while the mouth is open only a
# barge-in / sleep phrase is allowed through.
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
FRAME_MS = 30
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
MIN_SPEECH_SECONDS = 0.3
# 16 complete 30 ms frames: shorter turn-taking delay, with a pause for word endings.
SILENCE_HANGOVER_SECONDS = 0.48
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


def is_echo(text: str, spoken: list[str], current: str | None = None) -> bool:
    """Whether `text` looks like Maximus's own speech returning through the microphone.

    `current` is whatever `say` is reading right now and is checked first. The
    microphone usually catches a clause mid-way, so each candidate is compared by
    containment, sliding-window similarity, and word overlap — Whisper rarely repeats
    the written line exactly.
    """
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
) -> tuple[str, str | None, float]:
    """Decide what a transcript is, echo-first.

    Returns `(action, matched phrase, score)` where action is one of
    `ECHO`, `ACTIVATE`, `DEACTIVATE`, `MUTE`, `BARGE_IN`, `SPEECH`, `STANDBY`, `NOISE`.

    Echo is applied before trigger matching: if the current TTS line contains the
    words, they are his voice coming back, not a command. While `say` is running,
    leftover non-echo transcripts are treated as echo too — Whisper hallucinates
    freely from speaker audio, and those lines share almost no words with the
    source yet still used to be sent to the LLM, which is the loop.
    """
    if is_echo(text, recent, current=current):
        return ECHO, None, 0.0

    trigger, phrase, score = classify_trigger(
        text,
        check_activation=not active,
        check_deactivation=active,
        check_mute=True,
    )
    if trigger == MUTE:
        return MUTE, phrase, score
    if trigger == DEACTIVATE:
        return DEACTIVATE, phrase, score
    if trigger == ACTIVATE:
        return ACTIVATE, phrase, score

    if speaking and is_barge_in(text):
        return BARGE_IN, None, score
    if speaking:
        return ECHO, None, score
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


class VoiceListener:
    """Continuously transcribes microphone speech and reports triggers.

    Trigger callbacks run on the listener thread and must return quickly. Ordinary
    speech goes to `on_speech`, which should hand the text off to another thread so
    listening continues while the LLM generates.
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
        # Instant barge-in: set cancel_generation_flag and kill `say`.
        self.on_interrupt = on_interrupt or (lambda: None)

        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._whisper: Any = None
        self._numpy: Any = None
        self._threshold = MIN_RMS_THRESHOLD

    def load_model(self) -> None:
        """Import the audio stack and warm up Whisper so the first utterance isn't slow."""
        import mlx_whisper
        import numpy

        self._whisper = mlx_whisper
        self._numpy = numpy
        # Warm on a 16 kHz float32 numpy array so the first real utterance is
        # fast and so mlx-whisper never needs ffmpeg.
        self._transcribe(numpy.zeros(SAMPLE_RATE, dtype=numpy.float32))
        self.on_status(f"Whisper ready ({self.whisper_repo}).")

    def _transcribe(self, audio: Any) -> tuple[str, float]:
        """Transcribe audio, returning the text and Whisper's no-speech probability."""
        result = self._whisper.transcribe(
            audio,
            path_or_hf_repo=self.whisper_repo,
            language="en",
            fp16=True,
            condition_on_previous_text=False,
        )
        segments = result.get("segments") or []
        probabilities = [
            segment["no_speech_prob"] for segment in segments if "no_speech_prob" in segment
        ]
        no_speech = sum(probabilities) / len(probabilities) if probabilities else 0.0
        return str(result.get("text", "")).strip(), no_speech

    def start(self) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def is_loaded(self) -> bool:
        return self._whisper is not None and self._numpy is not None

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
            stream.close()
            audio_api.terminate()

    def _listen_loop(self, stream: Any) -> None:
        utterance = array.array("h")
        silence_frames = 0
        hangover_frames = int(SILENCE_HANGOVER_SECONDS * 1000 / FRAME_MS)
        max_samples = int(MAX_UTTERANCE_SECONDS * SAMPLE_RATE)

        while not self._stop.is_set():
            try:
                frame = self._read_frame(stream)
            except Exception as e:
                self.on_status(f"Audio read failed: {e}")
                return

            speaking = _rms(frame) >= self._threshold

            if speaking:
                utterance.extend(frame)
                silence_frames = 0
            elif utterance:
                utterance.extend(frame)
                silence_frames += 1

            finished = utterance and (
                silence_frames >= hangover_frames or len(utterance) >= max_samples
            )
            if not finished:
                continue

            captured, utterance, silence_frames = utterance, array.array("h"), 0

            if len(captured) < MIN_SPEECH_SECONDS * SAMPLE_RATE:
                continue

            self._handle_utterance(captured)

    def _handle_utterance(self, samples: array.array) -> None:
        audio = self._numpy.frombuffer(samples.tobytes(), dtype=self._numpy.int16)
        audio = audio.astype(self._numpy.float32) / 32768.0

        try:
            text, no_speech = self._transcribe(audio)
        except Exception as e:
            self.on_status(f"Transcription failed: {e}")
            return

        if not text or no_speech > NO_SPEECH_THRESHOLD:
            return

        text = collapse_repeats(text)
        action, _phrase, score = decide_heard(
            text,
            active=self.is_active(),
            speaking=bool(self.is_speaking() or self.currently_speaking()),
            current=self.currently_speaking(),
            recent=self.recently_spoken(),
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
