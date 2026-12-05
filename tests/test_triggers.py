"""Corpus test for fuzzy wake/sleep matching.

Run with the system Python (no audio dependencies needed):
    python3 -m tests.test_triggers
"""

import os
import sys
from unittest.mock import patch

from voice.stt import (
    ACTIVATE,
    ACTIVATION_PHRASES,
    DEACTIVATE,
    DEACTIVATION_PHRASES,
    DEFAULT_WHISPER_REPO,
    MATCH_THRESHOLD,
    MUTE,
    MUTE_PHRASES,
    SAMPLE_RATE,
    classify_trigger,
    resolve_whisper_repo,
)


# Imperfect audio: clipped words, Whisper mishearings, filler, extra context.
SHOULD_ACTIVATE = [
    "maximus online",
    "Maximus Online.",
    "maximus onli",
    "maximus on line",
    "hey maximus online please",
    "wake up max",
    "wake up maximus",
    "wake up maximum",
    "wake up max emus",
    "listen in maximus",
    "listen in maximus.",
    "maximus are you there",
    "maximus are you there?",
    "maximus r you there",
    "arouse maximus",
    "a rouse maximus",
    "maximus status report",
    "maximus status repor",
    "eyes open maximus",
    "eyes open maximus now",
    "maximus to my side",
    "system start maximus",
    "system start maximus.",
    "maximus report for duty",
    "maximus report for dooty",
    "maximus begin processing",
    "at attention maximus",
    "initialize maximus",
    "initialise maximus",
    "initialize maximus please",
]

SHOULD_DEACTIVATE = [
    "stand down maximus",
    "stand down maximus.",
    "stand down max",
    "down maximus",
    "halt maximus",
    "halt maximum",
    "that's enough maximus",
    "that is enough maximus",
    "thats enough maximus",
    "maximus sleep",
    "maximus sleep now",
    "cease operations",
    "cease operation",
    "maximus power down",
    "maximus powerdown",
    "dismissed maximus",
    "dismiss maximus",
    "maximus clear memory",
    "maximus clear memry",
    "terminate session maximus",
    "go dark maximus",
    "maximus flush ram",
    "maximus flush the ram",
    "shut down maximus",
    "shutdown maximus",
    "end of line maximus",
    "maximus deactivate",
    "maximus deactivate now",
    "retire maximus",
    "maximus sign off",
    "maximus signoff",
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

SHOULD_MUTE = [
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
    "mute the microphone",
    "go deaf maximum",
    "cut the mike",
]

# Must never fire a state change.
SHOULD_IGNORE = [
    "maximus",
    "maximus?",
    "hey maximus",
    "what time is it",
    "open the calculator app",
    "how is my system doing",
    "play some lofi on youtube music",
    "please stand down from the podium",
    "the senate will cease operations review tomorrow",
    "tell me about the film gladiator",
    "what does maximus mean in latin",
    "maximus what is the weather like",
    "can you clear the kitchen table",
    "i need to power down my laptop later",
    "remind me to sign off the invoice",
    "lets talk about line endings",
    "maximus tell me a joke",
    "turn the volume down",
    "close this tab",
    "thanks maximus",
    "mute the television",
    "turn off the lights",
    "pause the movie",
    "take a break from work",
    "hibernate the laptop",
    "cut the cake",
]


def main() -> int:
    failures: list[str] = []

    for text in SHOULD_ACTIVATE:
        trigger, phrase, score = classify_trigger(text, check_deactivation=False)
        if trigger != ACTIVATE:
            failures.append(f"ACTIVATE missed: {text!r} (best {score:.2f})")

    for text in SHOULD_DEACTIVATE:
        trigger, phrase, score = classify_trigger(text, check_activation=False, check_mute=False)
        if trigger != DEACTIVATE:
            failures.append(f"DEACTIVATE missed: {text!r} (best {score:.2f})")

    for text in SHOULD_MUTE:
        trigger, phrase, score = classify_trigger(
            text, check_activation=False, check_deactivation=False
        )
        if trigger != MUTE:
            failures.append(f"MUTE missed: {text!r} (best {score:.2f})")

    for text in SHOULD_IGNORE:
        trigger, phrase, score = classify_trigger(text)
        if trigger is not None:
            failures.append(f"False positive: {text!r} -> {trigger} {phrase!r} {score:.2f}")

    # Every listed phrase must match itself exactly.
    for phrase in ACTIVATION_PHRASES:
        if classify_trigger(phrase, check_deactivation=False)[0] != ACTIVATE:
            failures.append(f"Activation phrase does not match itself: {phrase!r}")
    for phrase in DEACTIVATION_PHRASES:
        if classify_trigger(phrase, check_activation=False, check_mute=False)[0] != DEACTIVATE:
            failures.append(f"Deactivation phrase does not match itself: {phrase!r}")
    for phrase in MUTE_PHRASES:
        if classify_trigger(phrase, check_activation=False, check_deactivation=False)[0] != MUTE:
            failures.append(f"Mute phrase does not match itself: {phrase!r}")

    if MATCH_THRESHOLD != 0.65:
        failures.append(f"MATCH_THRESHOLD should stay 0.65, got {MATCH_THRESHOLD}")
    if SAMPLE_RATE != 16000:
        failures.append(f"SAMPLE_RATE must stay 16 kHz, got {SAMPLE_RATE}")
    if DEFAULT_WHISPER_REPO != "mlx-community/whisper-small.en-mlx":
        failures.append(f"Unexpected default Whisper repo: {DEFAULT_WHISPER_REPO!r}")
    if resolve_whisper_repo("mlx-community/whisper-medium.en-mlx") != (
        "mlx-community/whisper-medium.en-mlx"
    ):
        failures.append("resolve_whisper_repo() ignored an explicit override")
    with patch.dict(
        os.environ, {"MAXIMUS_WHISPER_REPO": "mlx-community/whisper-medium.en-mlx"}
    ):
        if resolve_whisper_repo() != "mlx-community/whisper-medium.en-mlx":
            failures.append("resolve_whisper_repo() ignored MAXIMUS_WHISPER_REPO")

    total = (
        len(SHOULD_ACTIVATE)
        + len(SHOULD_DEACTIVATE)
        + len(SHOULD_MUTE)
        + len(SHOULD_IGNORE)
        + len(ACTIVATION_PHRASES)
        + len(DEACTIVATION_PHRASES)
        + len(MUTE_PHRASES)
        + 5
    )
    print(f"threshold {MATCH_THRESHOLD}: {total - len(failures)}/{total} cases passed")
    for failure in failures:
        print("  FAIL", failure)

    return 1 if failures else 0


def load_tests(loader, tests, pattern):
    """Also run these script checks under `unittest discover` (see tests/script_checks.py)."""
    from tests.script_checks import suite
    return suite(main, __name__)


if __name__ == "__main__":
    sys.exit(main())
