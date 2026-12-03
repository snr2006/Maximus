"""Subprocess API with ownership tracking for bounded application shutdown."""

import os
import signal
import subprocess
import threading
import time

from subprocess import (PIPE, DEVNULL, STDOUT, CalledProcessError, CompletedProcess,
                        SubprocessError, TimeoutExpired)


CHILD_PROCESSES = []
_lock = threading.RLock()
_stopping = False
_reaper = None
_wake_reaper = threading.Event()


def _group_alive(process):
    if not process._owned_group:
        return False
    try:
        os.killpg(process.pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _reap():
    """Reap exited leaders even when no later process is spawned."""
    while True:
        _wake_reaper.wait(0.1)
        _wake_reaper.clear()
        with _lock:
            CHILD_PROCESSES[:] = [p for p in CHILD_PROCESSES
                                  if p.poll() is None or _group_alive(p)]
            if _stopping and not CHILD_PROCESSES:
                return


class Popen(subprocess.Popen):
    def __init__(self, *args, **kwargs):
        global _reaper
        # A private process group includes helpers spawned by brew/ollama/shells,
        # without ever signalling a pre-existing server or a launched GUI app.
        kwargs.setdefault("start_new_session", True)
        self._owned_group = kwargs["start_new_session"]
        with _lock:
            if _stopping:
                raise OSError("Maximus is shutting down")
            if _reaper is None or not _reaper.is_alive():
                _reaper = threading.Thread(target=_reap, name="maximus-child-reaper", daemon=True)
                _reaper.start()
            super().__init__(*args, **kwargs)
            CHILD_PROCESSES.append(self)
            _wake_reaper.set()


def run(*popenargs, input=None, capture_output=False, timeout=None, check=False, **kwargs):
    """The standard run contract, using only owned/tracked Popen instances."""
    if input is not None:
        if kwargs.get("stdin") is not None:
            raise ValueError("stdin and input arguments may not both be used")
        kwargs["stdin"] = PIPE
    if capture_output:
        if kwargs.get("stdout") is not None or kwargs.get("stderr") is not None:
            raise ValueError("stdout and stderr arguments may not be used with capture_output")
        kwargs.update(stdout=PIPE, stderr=PIPE)
    process = Popen(*popenargs, **kwargs)
    try:
        try:
            stdout, stderr = process.communicate(input, timeout=timeout)
        except BaseException:
            # The leader may already have exited while a helper holds its pipes.
            _signal(process, signal.SIGKILL, include_group=True)
            try:
                process.wait(timeout=0.2)
            except TimeoutExpired:
                pass  # The daemon reaper retains ownership until waitpid succeeds.
            raise
        result = CompletedProcess(process.args, process.returncode, stdout, stderr)
        if check:
            result.check_returncode()
        return result
    finally:
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                stream.close()
        _wake_reaper.set()


def _signal(process, sig, *, include_group=False):
    try:
        if process._owned_group and (include_group or process.poll() is None):
            os.killpg(process.pid, sig)
        elif process.poll() is None:
            if sig == signal.SIGTERM:
                process.terminate()
            else:
                process.kill()
    except (OSError, ProcessLookupError):
        pass


def kill_and_reap(process, timeout=0.5):
    """Kill only an owned worker group, including helpers after leader exit."""
    _signal(process, signal.SIGKILL, include_group=True)
    try:
        process.wait(timeout=timeout)
    except TimeoutExpired:
        return False  # The shared reaper retains ownership until waitpid succeeds.
    finally:
        _wake_reaper.set()
    with _lock:
        if process in CHILD_PROCESSES and not _group_alive(process):
            CHILD_PROCESSES.remove(process)
    return True


def terminate_children(timeout=0.3):
    """TERM all owned children together, then KILL stragglers; no per-child wait."""
    global _stopping
    with _lock:
        _stopping = True
        children = tuple(p for p in CHILD_PROCESSES if p.poll() is None or _group_alive(p))
    for process in children:
        _signal(process, signal.SIGTERM, include_group=True)
    deadline = time.monotonic() + timeout
    while any(p.poll() is None for p in children) and time.monotonic() < deadline:
        time.sleep(0.01)
    for process in children:
        # The group leader may exit on TERM before a runner/helper does.
        _signal(process, signal.SIGKILL, include_group=True)
        process.poll()
    # waitpid after KILL, with one shared budget rather than a wait per child.
    deadline = time.monotonic() + 0.1
    for process in children:
        try:
            process.wait(timeout=max(0, deadline - time.monotonic()))
        except TimeoutExpired:
            pass
    _wake_reaper.set()
