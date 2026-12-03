"""Bounded, disposable Python workers; never fall back to unsandboxed execution.

The macOS Seatbelt policy is installed by a trusted bootstrap before user code.
Python hooks are defense in depth, not the security boundary. Resource limits on
macOS are supplemented by an external RSS/footprint watchdog (10 ms sampling).
"""

import asyncio
import ctypes
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import threading
import time

from utils import processes

MAX_CODE_BYTES = 65536
MAX_OUTPUT_BYTES = 8192  # Each stream, including output from native extensions.
MAX_TIMEOUT = 30.0
MAX_MEMORY_MB = 512
POLL_INTERVAL = .01
MONITOR_GRACE_SAMPLES = 5  # Consecutive failed memory samples tolerated for a live worker.
_slots = threading.BoundedSemaphore(2)  # Shared across managers and asyncio loops.
_RUNNER = Path(__file__).with_name('_sandbox_runner.py')


class _Usage(ctypes.Structure):
    # Apple's <sys/resource.h>, rusage_info_v0 (RUSAGE_INFO_V0 = 0).
    _fields_ = [('uuid', ctypes.c_uint8 * 16)] + [
        (name, ctypes.c_uint64) for name in (
            'user_time', 'system_time', 'idle_wakeups', 'interrupt_wakeups',
            'pageins', 'wired', 'resident', 'footprint', 'started', 'exited')]


def _memory_reader():
    library = ctypes.CDLL('/usr/lib/libproc.dylib', use_errno=True)
    read = library.proc_pid_rusage
    read.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.POINTER(_Usage)]
    read.restype = ctypes.c_int

    def resident_bytes(pid):
        usage = _Usage()
        if read(pid, 0, ctypes.byref(usage)) != 0:
            raise OSError(ctypes.get_errno(), 'Cannot monitor sandbox memory')
        return max(usage.resident, usage.footprint)

    resident_bytes(os.getpid())  # Fail closed if the native monitor is unavailable.
    return resident_bytes


def _receipt(stdout='', stderr='', exit_code=None, timed_out=False, error=None):
    result = dict(stdout=stdout, stderr=stderr, exit_code=exit_code, timed_out=timed_out)
    if error:
        result['error'] = error
    return result


class SandboxManager:
    def __init__(self, *, workspace_root=None):
        self._workspace_root = None
        if workspace_root is not None:
            root = Path(workspace_root).resolve()
            if not root.is_relative_to(Path(__file__).resolve().parent.parent):
                raise ValueError('Sandbox workspace must stay inside Maximus')
            root.mkdir(parents=True, exist_ok=True)
            self._workspace_root = root

    async def execute_python(self, code: str, timeout: float = 10.0,
                             max_memory_mb: int = 512) -> dict:
        """Run in-memory stdlib calculations with no host I/O or child processes.

        Errors are receipts. Cancellation propagates *after* owned-group SIGKILL,
        waitpid, descriptor closure and temporary-directory removal. No model,
        SQLite, voice, browser or general-purpose tool state is touched here.
        """
        if (not isinstance(code, str) or not code.strip()
                or len(code.encode('utf-8', errors='replace')) > MAX_CODE_BYTES
                or isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                or not math.isfinite(timeout) or not 0 < timeout <= MAX_TIMEOUT
                or type(max_memory_mb) is not int or not 32 <= max_memory_mb <= MAX_MEMORY_MB):
            return _receipt(stderr='Invalid sandbox input or limits.', error='invalid_request')
        if sys.platform != 'darwin':
            return _receipt(stderr='macOS isolation is required.', error='isolation_unavailable')
        if not _slots.acquire(blocking=False):
            return _receipt(stderr='Sandbox capacity is busy.', error='sandbox_busy')

        process = None
        streams = [bytearray(), bytearray()]
        error = None
        timed_out = False
        try:
            memory_usage = _memory_reader()
            with tempfile.TemporaryDirectory(prefix='maximus-sandbox-', dir=self._workspace_root) as temporary:
                workspace = Path(temporary).resolve()
                runner = workspace / 'runner.py'
                runner.write_bytes(_RUNNER.read_bytes())
                # Inputs remain in RAM, including Incognito fragments. The only
                # workspace file is this trusted, content-independent bootstrap.
                payload = json.dumps({'code': code, 'timeout': timeout,
                                      'memory_mb': max_memory_mb}).encode('utf-8')
                runner.chmod(0o600)
                # Execute the base interpreter, not a venv/site bootstrap. No
                # inherited credentials, HOME, PYTHONPATH, DYLD_* or open handles.
                command = [str(Path(sys.executable).resolve()), '-I', '-S', '-B', '-u', str(runner)]
                environment = {'PATH': '/usr/bin:/bin', 'LANG': 'C', 'LC_ALL': 'C',
                               'TZ': 'UTC', 'TMPDIR': str(workspace), 'MAXIMUS_SILENT': '1'}
                deadline = time.monotonic() + timeout
                process = processes.Popen(command, cwd=workspace, env=environment,
                    stdin=processes.PIPE, stdout=processes.PIPE, stderr=processes.PIPE,
                    close_fds=True, start_new_session=True)
                try:
                    pipes = (process.stdout, process.stderr)
                    for pipe in pipes:
                        os.set_blocking(pipe.fileno(), False)
                    os.set_blocking(process.stdin.fileno(), False)
                    sent = 0
                    sample_failures = 0

                    def drain():
                        for pipe, output in zip(pipes, streams):
                            try:
                                chunk = os.read(pipe.fileno(), MAX_OUTPUT_BYTES + 1)
                            except BlockingIOError:
                                continue
                            output.extend(chunk[:max(0, MAX_OUTPUT_BYTES + 1 - len(output))])
                        return any(len(output) > MAX_OUTPUT_BYTES for output in streams)

                    while True:
                        if not process.stdin.closed:
                            try:
                                sent += os.write(process.stdin.fileno(), payload[sent:sent + 16384])
                            except BlockingIOError:
                                pass
                            except BrokenPipeError:
                                process.stdin.close()
                            if sent == len(payload):
                                process.stdin.close()
                        if drain():
                            error = 'output_limit'
                            break
                        if process.poll() is not None:
                            # A final read collects the tail written just before exit.
                            if drain():
                                error = 'output_limit'
                            break
                        if time.monotonic() >= deadline:
                            timed_out, error = True, 'timeout'
                            break
                        try:
                            if memory_usage(process.pid) > max_memory_mb * 1024 * 1024:
                                error = 'memory_limit'
                                break
                            sample_failures = 0
                        except OSError:
                            # proc_pid_rusage also fails while a finished worker is exiting but not yet
                            # reapable. Fail closed only if sampling keeps failing for a live worker.
                            sample_failures += 1
                            if process.poll() is None and sample_failures >= MONITOR_GRACE_SAMPLES:
                                error = 'monitor_unavailable'
                                break
                        await asyncio.sleep(POLL_INTERVAL)
                finally:
                    # No await here: repeated task cancellation cannot interrupt
                    # the kill/wait/close sequence or leave a thread running code.
                    reaped = processes.kill_and_reap(process)
                    for pipe in (process.stdin, process.stdout, process.stderr):
                        pipe.close()
                    if not reaped:
                        error = 'cleanup_pending'
            stdout, stderr = (bytes(output[:MAX_OUTPUT_BYTES]).decode('utf-8', errors='replace')
                              for output in streams)
            if process.returncode == 78:
                error = 'isolation_unavailable'
            elif process.returncode == 79:
                error = 'memory_limit'
            elif process.returncode and not error:
                error = 'execution_failed'
            return _receipt(stdout, stderr, process.returncode, timed_out, error)
        except Exception:
            return _receipt(stderr='Sandbox could not start or complete safely.', error='sandbox_unavailable')
        finally:
            _slots.release()
