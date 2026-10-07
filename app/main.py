import os
import queue
import subprocess
import sys
import threading
import time
from enum import Enum

# Match the daemon wrapper and standalone TTS defaults before importing the voice stack.
os.environ.setdefault("MAXIMUS_DUCK", "0")
SILENT_MODE = os.environ.get("MAXIMUS_SILENT") == "1" or "--silent" in sys.argv
if SILENT_MODE:
    os.environ["MAXIMUS_SILENT"] = "1"
    os.environ["MAXIMUS_TTS"] = "0"
    os.environ["MAXIMUS_DUCK"] = "0"

from core.assistant import MaximusAssistant
from models.llm import (
    GenerationCancelled,
    cancel_generation_flag,
    clear_cancellation,
    request_cancellation,
    unload_model,
)
from utils.ipc import TextIpcServer
from utils import tts
from utils.logging_config import setup_service_logging
from utils.features import start_feature_runtime, stop_feature_runtime
from voice.stt import ACTIVATE, DEACTIVATE, MUTE, classify_trigger, resolve_whisper_repo


INACTIVITY_TIMEOUT_MINUTES = 20
WARNING_GRACE_PERIOD_SECONDS = 60
ENABLE_VOICE_ALERT = False
IDLE_CHECK_INTERVAL_SECONDS = 30

ACTIVATION_REPLY = "Ready to help."
DEEP_SLEEP_REPLY = "Entering background standby."
MUTE_REPLY = "Microphone completely disabled."

# Set by scripts/start_background.sh. There is no terminal to prompt when running under
# launchd, so the idle timer frees the model and waits for a wake phrase instead of
# exiting. LaunchAgents now restart both clean and failed exits; standby keeps
# the existing socket available without restarting the process.
DAEMON_MODE = os.environ.get("MAXIMUS_DAEMON") == "1"

# Privacy: Python routes daemon output through the shared 10 MiB rotating handler
# with restart-lock recovery. Prompts are never printed; daemon and Incognito replies
# are withheld too. The default silent deployment disables microphone and TTS.
LOG_CONVERSATION = not DAEMON_MODE


class AssistantState(Enum):
    STANDBY = "standby"
    ACTIVE = "active"


_state = AssistantState.STANDBY
_state_lock = threading.Lock()

_last_activity_time = time.monotonic()
_idle_released = False
_activity_lock = threading.Lock()

# Set by start_voice() so deep_sleep() can discard speech captured before sleeping.
_speech_queue: "queue.Queue[str] | None" = None
_voice_listener = None
_ipc_server: TextIpcServer | None = None
_response_lock = threading.Lock()


def _drain_speech() -> None:
    if _speech_queue is None:
        return
    while True:
        try:
            _speech_queue.get_nowait()
        except queue.Empty:
            return


def get_state() -> AssistantState:
    with _state_lock:
        return _state


def set_state(state: AssistantState) -> None:
    global _state
    with _state_lock:
        _state = state


def is_active() -> bool:
    return get_state() is AssistantState.ACTIVE


def mark_activity() -> None:
    global _last_activity_time, _idle_released
    with _activity_lock:
        _last_activity_time = time.monotonic()
        _idle_released = False


def _last_activity() -> float:
    with _activity_lock:
        return _last_activity_time


def shut_down(reason: str) -> None:
    """Flush the model out of unified memory and end the process.

    The interactive idle timer uses this. Hard mute stops only microphone capture;
    ordinary sleep phrases go to `deep_sleep()` and keep listening.
    `os._exit` is the only reliable way out while the REPL is parked in input().
    """
    set_state(AssistantState.STANDBY)
    # Stop any in-flight generation first, so Ollama is idle when we ask it to unload.
    request_cancellation()
    tts.stop()
    print(f"\n[Maximus: {reason} Unloading AI model and shutting down.]", flush=True)
    freed = unload_model()
    print(
        f"[Maximus: model {'unloaded' if freed else 'unload request failed'}.]",
        flush=True,
    )
    os._exit(0)


def deep_sleep(acknowledgement: str | None = None) -> None:
    """Drop to STANDBY and free the model without ending the process.

    Sleep phrases take this path: the wake-word listener stays up. Hard mute is the
    exception — that goes through `hard_mute()` and stops only that listener.

    `acknowledgement` is spoken once the previous reply has been silenced but before the
    unload, which takes a second or two — otherwise the standby cue would arrive late.
    """
    # Abandon any in-flight generation so Ollama is idle before the unload.
    request_cancellation()
    # Cut the voice off mid-word: a quit phrase should silence him at once, not after he
    # finishes the sentence he was reading. This also drops sentences already queued.
    tts.stop()
    # request_cancellation() is complete before this point, so it is safe to clear the
    # flag for the acknowledgement. Otherwise Speaker deliberately suppresses it.
    clear_cancellation()
    if acknowledgement is not None:
        _announce(acknowledgement)
    set_state(AssistantState.STANDBY)
    _drain_speech()
    freed = unload_model()
    print(
        f"[Maximus: standby. Model {'unloaded' if freed else 'unload request failed'}; "
        "wake-word listener still active.]",
        flush=True,
    )
    mark_activity()


def hard_mute() -> None:
    """Speak the mute cue, unload the model, and stop only microphone capture."""
    request_cancellation()
    tts.stop()
    set_state(AssistantState.STANDBY)
    _drain_speech()
    clear_cancellation()
    _announce(MUTE_REPLY)
    # The confirmation has to finish leaving the speakers before capture is stopped.
    tts.wait_until_quiet(timeout=8.0)
    freed = unload_model()
    if _voice_listener is not None:
        _voice_listener.stop()
    print(
        f"[Maximus: hard mute. Model {'unloaded' if freed else 'unload request failed'}. "
        "Microphone off; text commands remain available.]",
        flush=True,
    )


def interrupt_speech() -> None:
    """True barge-in: abandon the in-flight reply and kill `say` this instant."""
    request_cancellation()
    tts.stop()


def _announce(reply: str) -> None:
    """Say a fixed line aloud and show it, without echoing what the user said."""
    if LOG_CONVERSATION:
        print(f"\nMaximus > {reply}", flush=True)
    if not SILENT_MODE:
        tts.speak(reply)


def on_activate(transcript: str) -> None:
    """`transcript` is accepted to match the listener callback, and intentionally unused:
    printing it would put the user's speech in the daemon log."""
    set_state(AssistantState.ACTIVE)
    # A previous deep sleep leaves the cancel flag set; clear it or the next reply dies.
    clear_cancellation()
    mark_activity()
    _announce(ACTIVATION_REPLY)


def on_deactivate(transcript: str) -> None:
    deep_sleep(DEEP_SLEEP_REPLY)


def on_mute(transcript: str) -> None:
    hard_mute()


def _warn_and_wait() -> bool:
    """Warn that Maximus is idle. Returns True if the user came back in time."""
    print(
        f"\n[Maximus: {INACTIVITY_TIMEOUT_MINUTES} minutes of inactivity detected. "
        f"Press Enter or type a command within {WARNING_GRACE_PERIOD_SECONDS} "
        "seconds to stay active.]",
        flush=True,
    )

    warned_at = time.monotonic()

    if ENABLE_VOICE_ALERT and not SILENT_MODE:
        subprocess.run(
            tts.build_say_command(
                "Maximus is idle. Shutting down in "
                f"{WARNING_GRACE_PERIOD_SECONDS} seconds unless resumed."
            )
        )

    while time.monotonic() - warned_at < WARNING_GRACE_PERIOD_SECONDS:
        if _last_activity() > warned_at:
            return True
        time.sleep(1)

    return _last_activity() > warned_at


def idle_release() -> None:
    """Free the model but keep listening. Used instead of exiting in daemon mode."""
    global _idle_released
    set_state(AssistantState.STANDBY)
    tts.stop()
    freed = unload_model()
    with _activity_lock:
        _idle_released = True
    print(
        f"\n[Maximus: idle for {INACTIVITY_TIMEOUT_MINUTES} minutes. Model "
        f"{'unloaded' if freed else 'unload request failed'}; back on standby. "
        "Say a wake phrase when you need me.]",
        flush=True,
    )


def _idle_watcher() -> None:
    timeout_seconds = INACTIVITY_TIMEOUT_MINUTES * 60

    while True:
        time.sleep(IDLE_CHECK_INTERVAL_SECONDS)

        if time.monotonic() - _last_activity() < timeout_seconds:
            continue

        if DAEMON_MODE:
            with _activity_lock:
                already_released = _idle_released
            if not already_released:
                idle_release()
            continue

        if _warn_and_wait():
            continue

        shut_down("No response received.")


class _ReplyVoice:
    """Speaks a reply aloud clause by clause while the rest is still generating.

    Clause boundaries allow streaming before the reply is complete. SentenceStream
    keeps a little lookahead so short honorifics stay with the surrounding clause.
    """

    def __init__(self) -> None:
        self._sentences = tts.SentenceStream()

    def feed(self, fragment: str) -> None:
        # The listener thread may have cancelled between chunks. Checking here as well
        # as in query_ollama closes the gap where a sentence completes just as the user
        # says "shut down" and would otherwise still be queued.
        if cancel_generation_flag.is_set():
            return
        for sentence in self._sentences.feed(fragment):
            tts.speak(sentence)

    def finish(self) -> None:
        """Speak the trailing text, for replies not ending in punctuation."""
        if cancel_generation_flag.is_set():
            return
        for sentence in self._sentences.flush():
            tts.speak(sentence)


def _respond(assistant: MaximusAssistant, text: str, source: str = "voice",
             session_id: str | None = None, *, incognito: bool = False,
             history: list[dict] | None = None) -> str | None:
    """Process one request; text requests are deliberately never sent to TTS."""
    with _response_lock:
        mark_activity()
        if source == "text":
            # A previous microphone mute/sleep cancelled a voice generation. Text IPC
            # is independent and must work while the microphone is disabled.
            clear_cancellation()
        voice = _ReplyVoice() if source != "text" and not SILENT_MODE and tts.available() else None

        try:
            options = {"incognito": True, "history": history} if incognito else {}
            reply = assistant.process_input(text, on_text=voice.feed if voice else None,
                                            session_id=session_id, modality=source, **options)
        except GenerationCancelled:
            # Deep sleep or hard mute cancelled this request on the listener thread.
            return "Request cancelled." if source == "text" else None

        if voice is not None:
            voice.finish()

        if reply is not None and LOG_CONVERSATION and not incognito:
            print(f"\nMaximus > {reply}", flush=True)

        mark_activity()
        return reply


def _enable_microphone() -> str:
    if SILENT_MODE:
        return "Microphone is disabled by MAXIMUS_SILENT=1. Text chats remain available."
    if _voice_listener is None:
        return "Microphone control is unavailable outside voice mode."
    if _voice_listener.is_running():
        return "Microphone is already enabled."
    _voice_listener.wait_until_stopped()
    try:
        if not _voice_listener.is_loaded():
            _voice_listener.load_model()
        if not _voice_listener.start():
            return "Microphone is still stopping; please try again."
    except Exception as error:
        return f"Could not enable microphone: {error}"
    clear_cancellation()
    set_state(AssistantState.STANDBY)
    return "Microphone enabled. Say a wake phrase when you are ready."


def _handle_daemon_text(assistant: MaximusAssistant, text: str, session_id: str | None = None,
                        *, incognito: bool = False, history: list[dict] | None = None) -> str:
    normalized = " ".join(text.lower().split())
    if session_id is None and normalized in {"enable microphone", "enable mic", "start listening"}:
        return _enable_microphone()
    return _respond(assistant, text, source="text", session_id=session_id,
                    incognito=incognito, history=history) or "(no response)"


def _banner(mode: str) -> None:
    print("=" * 50)
    print("🤖 MAXIMUS v0.17")
    print("=" * 50)
    print(f"[Mode: {mode}{' (daemon)' if DAEMON_MODE else ''}]")
    if tts.available():
        device = f" → {tts.AUDIO_DEVICE}" if tts.AUDIO_DEVICE else ""
        print(f"[Voice output on ({tts.VOICE}{device}). Set MAXIMUS_TTS=0 to silence.]")
        media_pause = "on (Spotify/Music only)" if tts.DUCK_ENABLED else "off"
        print(f"[Audio policy: master-volume changes disabled; media pause/resume {media_pause}.]", flush=True)
    else:
        print("[Voice output off.]")
    if not LOG_CONVERSATION:
        print("[Quiet logs: transcripts and replies are not written to the daemon log.]")
    outcome = "returns to standby" if DAEMON_MODE else "shuts down"
    print(
        f"[Idle optimizer on: after {INACTIVITY_TIMEOUT_MINUTES} minutes of inactivity "
        f"the model unloads and Maximus {outcome}.]"
    )


def start_text() -> None:
    assistant = MaximusAssistant()
    set_state(AssistantState.ACTIVE)
    _banner("text")

    threading.Thread(target=_idle_watcher, daemon=True).start()

    while True:
        try:
            user = input("\nYou > ")
        except (EOFError, KeyboardInterrupt):
            print("\nMaximus > Goodbye!")
            break

        mark_activity()

        if not user.strip():
            continue

        if user.strip().lower() == "exit":
            print("\nMaximus > Goodbye!")
            break

        asleep = not is_active()
        trigger, _, _ = classify_trigger(
            user,
            check_activation=asleep,
            check_deactivation=not asleep,
            check_mute=True,
        )

        if trigger == MUTE:
            on_mute(user)
            return

        if trigger == DEACTIVATE:
            on_deactivate(user)
            continue

        if trigger == ACTIVATE:
            on_activate(user)
            continue

        if asleep:
            # Deep sleep applies to typed input too, so the state machine means the
            # same thing in both modes. `exit` still quits the interactive session.
            print(
                "\n[Maximus is in deep sleep. Say or type a wake phrase such as "
                "'maximus online' to resume, or 'exit' to quit.]",
                flush=True,
            )
            continue

        _respond(assistant, user, source="text")


def _whisper_repo_from_argv(argv: list[str]) -> str | None:
    """Read `--whisper-repo` / `--model` so the Whisper checkpoint can be A/B tested."""
    for index, argument in enumerate(argv):
        if argument in ("--whisper-repo", "--model") and index + 1 < len(argv):
            return argv[index + 1]
        if argument.startswith("--whisper-repo="):
            return argument.split("=", 1)[1]
        if argument.startswith("--model="):
            return argument.split("=", 1)[1]
    return None


def start_voice() -> None:
    global _speech_queue, _voice_listener, _ipc_server
    from voice.stt import ACTIVATION_PHRASES, VoiceListener

    assistant = MaximusAssistant()
    set_state(AssistantState.STANDBY)
    _banner("voice")

    speech: queue.Queue[str] = queue.Queue()
    _speech_queue = speech
    whisper_repo = resolve_whisper_repo(_whisper_repo_from_argv(sys.argv))
    _voice_listener = VoiceListener(
        on_activate=on_activate,
        on_deactivate=on_deactivate,
        on_speech=speech.put,
        is_active=is_active,
        whisper_repo=whisper_repo,
        on_status=lambda message: print(f"[voice] {message}", flush=True),
        recently_spoken=tts.recently_spoken,
        currently_speaking=tts.currently_speaking,
        is_speaking=tts.is_speaking,
        on_interrupt=interrupt_speech,
        on_mute=on_mute,
    )

    _ipc_server = TextIpcServer(lambda text: _handle_daemon_text(assistant, text),
        session_handler=lambda text, session, **options: _handle_daemon_text(assistant, text, session, **options))
    try:
        _ipc_server.start()
        print("[text] Listening on /tmp/maximus.sock (silent responses).", flush=True)
    except RuntimeError as error:
        print(f"[text] IPC unavailable: {error}", flush=True)

    print(f"[voice] Loading Whisper ({whisper_repo})...", flush=True)
    try:
        _voice_listener.load_model()
    except ImportError as e:
        print(
            f"[voice] Missing audio dependencies ({e}).\n"
            "        Install them with: .venv/bin/pip install -r requirements.txt",
            flush=True,
        )
    else:
        print(
            f"[voice] Standby. Say something like '{ACTIVATION_PHRASES[0]}' to wake me.",
            flush=True,
        )
        _voice_listener.start()
    threading.Thread(target=_idle_watcher, daemon=True).start()

    while True:
        try:
            text = speech.get()
        except KeyboardInterrupt:
            print("\nMaximus > Goodbye!")
            break

        # The transcript is deliberately not printed. Under launchd this loop's stdout is
        # a log file, and writing speech there would build a record of the room.
        _respond(assistant, text)


def start_silent_daemon() -> None:
    """Serve chat IPC without initializing microphone capture or speech output."""
    global _ipc_server
    import signal

    assistant = MaximusAssistant()
    _banner("silent text")
    stopped = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopped.set())
    _ipc_server = TextIpcServer(lambda text: _handle_daemon_text(assistant, text),
        session_handler=lambda text, session, **options: _handle_daemon_text(assistant, text, session, **options))
    _ipc_server.start()
    print("[text] Listening on /tmp/maximus.sock; microphone and TTS disabled.", flush=True)
    threading.Thread(target=_idle_watcher, daemon=True).start()
    try:
        stopped.wait()
    finally:
        request_cancellation()
        _ipc_server.stop()


def start() -> None:
    # Any path that sets the cancel flag also kills audio, even if it forgets tts.stop().
    tts.bind_cancel_flag(cancel_generation_flag)
    start_feature_runtime()
    try:
        if SILENT_MODE and DAEMON_MODE:
            start_silent_daemon()
        elif "--voice" in sys.argv and not SILENT_MODE:
            start_voice()
        else:
            start_text()
    finally:
        stop_feature_runtime()


if __name__ == "__main__":
    if DAEMON_MODE:
        setup_service_logging("assistant")
    start()
