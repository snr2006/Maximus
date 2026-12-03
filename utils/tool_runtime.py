"""Bounded, context-preserving dispatch for untrusted tool implementations."""

import contextvars
import json
import threading
import time

TOOL_TIMEOUT = 60.0
# Preserve the existing three-provider installation fallback's 900s/provider budget.
INSTALL_TOOL_TIMEOUT = 2760.0
_slot = threading.BoundedSemaphore(1)


def tool_error(code, message, *, pending=False):
    return json.dumps({'status': 'error', 'error': {'code': code, 'message': message},
                       'execution_pending': pending})


def run_tool(operation, name, cancelled=None):
    if not _slot.acquire(blocking=False):
        return tool_error('tool_busy', 'An earlier tool is still running; no new action was started.', pending=True)
    completed = threading.Event()
    result = []
    context = contextvars.copy_context()

    def work():
        try:
            value = operation()
            if not isinstance(value, str):
                value = tool_error('invalid_result', 'Tool returned an invalid result.')
            elif value.lstrip().casefold().startswith(('error', 'failed')):
                value = tool_error('tool_failed', value)
            result.append(value)
        except BaseException as error:
            # SystemExit from a plugin is data, not permission to exit the daemon.
            result.append(tool_error(type(error).__name__, 'Tool execution failed; no success was confirmed.'))
        finally:
            _slot.release()
            completed.set()

    try:
        threading.Thread(target=lambda: context.run(work), name='maximus-tool', daemon=True).start()
    except RuntimeError:
        _slot.release()
        return tool_error('worker_unavailable', 'Tool could not start.')
    timeout = INSTALL_TOOL_TIMEOUT if name == 'install_or_update_app' else TOOL_TIMEOUT
    deadline = time.monotonic() + timeout
    while not completed.wait(min(0.02, max(0, deadline - time.monotonic())) if cancelled else timeout):
        if cancelled is not None and cancelled():
            return tool_error('tool_interrupted', 'Tool may still finish; do not retry automatically.', pending=True)
        if time.monotonic() < deadline:
            continue
        # Python cannot safely kill an arbitrary thread. Retain its slot until it
        # exits; the caller must not replay actions whose outcome is unknown.
        return tool_error('tool_timeout', 'Tool timed out and may still finish; do not retry automatically.', pending=True)
    return result[0]
