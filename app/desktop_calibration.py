"""Start the explicit room echo calibration from the desktop window (Phase 32).

The desktop process stays silent (``MAXIMUS_SILENT=1``) and never imports the audio
stack. When a person chooses "Calibrate Room Echo…", one foreground child runs
``python -m voice.room_calibration run`` with the project's interpreter; it plays
sound and listens only for that session, reports JSON progress lines that are shown
in the window, and exits. Nothing here runs at launch, on a daemon restart or when
the HUD opens.
"""
import json
import logging
import os
from pathlib import Path
import signal
import threading

from utils import processes as subprocess

LOG = logging.getLogger("maximus.desktop")
# The child must be able to speak and listen; the LaunchAgents and this window keep
# their silent environment. Frozen-runtime variables would break the venv interpreter.
REMOVED_PREFIXES = ("PYTHON", "_PYI", "_MEI", "DYLD_")
REMOVED_NAMES = ("MAXIMUS_SILENT", "MAXIMUS_TTS")
MAX_LINE = 1 << 20
CANCEL_GRACE_SECONDS = 5.0


def child_environment(environ):
    env = {name: value for name, value in environ.items()
           if name not in REMOVED_NAMES and not name.startswith(REMOVED_PREFIXES)}
    env["MAXIMUS_DUCK"] = "0"
    return env


def summarize(event):
    """Only short display fields cross into the page; the full report stays in the child."""
    if not isinstance(event, dict):
        return None
    kind = event.get("event")
    if kind == "step":
        fields = ("step", "message", "trial", "of")
    elif kind == "trial":
        fields = ("phase", "index", "usable", "outcome", "reason")
    elif kind == "result":
        fields = ("status", "condition", "message", "saved")
    else:
        return None
    summary = {"event": kind}
    for name in fields:
        value = event.get(name)
        if isinstance(value, (str, int, float, bool)) or value is None:
            summary[name] = value[:300] if isinstance(value, str) else value
    return summary


class EchoCalibrationLauncher:
    """At most one calibration child at a time; cancellable from the menu or the window."""

    def __init__(self, root, notify, *, popen=None, environ=None):
        self.root = Path(root)
        self.notify = notify
        self.popen = popen or subprocess.Popen
        self.environ = os.environ if environ is None else environ
        self.process = None
        self.lock = threading.Lock()

    @property
    def python(self):
        return self.root / ".venv" / "bin" / "python"

    def command(self, mode="run", *, incognito=False):
        args = [str(self.python), "-m", "voice.room_calibration", mode]
        if mode == "run":
            args.append("--progress")
            args.append("--incognito" if incognito else "--save")
        return args

    def running(self):
        with self.lock:
            return self.process is not None and self.process.poll() is None

    def _notify(self, event):
        try:
            self.notify(event)
        except Exception:
            LOG.warning("Calibration status could not be shown")

    def start(self, *, incognito=False):
        with self.lock:
            if self.process is not None and self.process.poll() is None:
                busy = True
            else:
                busy = False
                if not self.python.is_file():
                    self._notify({"event": "result", "status": "error", "condition": "interpreter_missing",
                                  "message": "The Maximus Python environment is missing.", "saved": False})
                    return False
                try:
                    process = self.popen(self.command("run", incognito=incognito), cwd=str(self.root),
                                         env=child_environment(self.environ), stdin=subprocess.DEVNULL,
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                         start_new_session=True)
                except OSError:
                    self._notify({"event": "result", "status": "error", "condition": "launch_failed",
                                  "message": "Calibration could not be started.", "saved": False})
                    return False
                self.process = process
        if busy:
            self._notify({"event": "step", "step": "busy", "message": "A room echo calibration is already running."})
            return False
        self._notify({"event": "step", "step": "starting", "message": "Starting room echo calibration…"})
        threading.Thread(target=self._relay, args=(process,), name="maximus-echo-calibration",
                         daemon=True).start()
        return True

    def _relay(self, process):
        result = None
        try:
            while True:
                line = process.stdout.readline(MAX_LINE)
                if not line:
                    break
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                summary = summarize(event)
                if summary is None:
                    continue
                if summary["event"] == "result":
                    result = summary
                self._notify(summary)
        except (OSError, ValueError):
            LOG.warning("Calibration progress stream ended unexpectedly")
        finally:
            try:
                process.stdout.close()
            except (OSError, AttributeError):
                pass
            try:
                code = process.wait(timeout=CANCEL_GRACE_SECONDS + 5)
            except subprocess.TimeoutExpired:
                self._kill(process)
                code = None
            with self.lock:
                if self.process is process:
                    self.process = None
            if result is None:
                self._notify({"event": "result", "status": "error", "condition": "ended",
                              "message": f"Calibration ended without a result (exit {code}). Nothing was changed.",
                              "saved": False})

    @staticmethod
    def _kill(process):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass

    def cancel(self):
        """Ask the child to stop; it releases the microphone and speech and reports 'cancelled'."""
        with self.lock:
            process = self.process
        if process is None or process.poll() is not None:
            return False
        try:
            os.killpg(process.pid, signal.SIGINT)
        except (OSError, ProcessLookupError):
            return False
        timer = threading.Timer(CANCEL_GRACE_SECONDS, lambda: process.poll() is None and self._kill(process))
        timer.daemon = True
        timer.start()
        return True

    def preflight(self, timeout=60.0):
        """Run the child's ``status`` command (no recording) in the calibration environment."""
        command = self.command("status")
        report = {"command": command[1:], "interpreter": str(self.python),
                  "interpreter_present": self.python.is_file(),
                  "parent_environment": {name: self.environ.get(name)
                                         for name in ("MAXIMUS_SILENT", "MAXIMUS_TTS", "MAXIMUS_DUCK")}}
        if not report["interpreter_present"]:
            report["status"] = "interpreter_missing"
            return report
        try:
            completed = subprocess.run(command, cwd=str(self.root), env=child_environment(self.environ),
                                       stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
        except (OSError, subprocess.SubprocessError) as error:
            report["status"] = f"failed ({type(error).__name__})"
            return report
        report["returncode"] = completed.returncode
        try:
            report["child"] = json.loads(completed.stdout)
        except ValueError:
            report["child"] = None
        report["status"] = "ok" if completed.returncode == 0 and isinstance(report["child"], dict) else "failed"
        return report
