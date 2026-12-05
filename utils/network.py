"""Wall-clock HTTP budgets, including DNS, headers and slow streaming bodies."""

import contextvars
import socket
import threading
import time


HTTP_TIMEOUT = 15.0
_budget = contextvars.ContextVar("maximus_http_budget", default=None)
_slots = threading.BoundedSemaphore(4)


class BudgetExceeded(TimeoutError):
    """The whole-request wall-clock budget ran out (as opposed to the HTTP workers being busy)."""


def request_expired():
    budget = _budget.get()
    return budget is not None and time.monotonic() >= budget[0]


def open_url(opener, request, timeout=HTTP_TIMEOUT, *, ceiling=HTTP_TIMEOUT):
    """``timeout`` is the socket inactivity limit; ``ceiling`` caps it (15 s unless a caller owns a longer budget)."""
    budget = _budget.get()
    if budget is not None:
        if time.monotonic() >= budget[0]:
            raise BudgetExceeded("HTTP request exceeded its time budget")
    response = opener(request, timeout=min(timeout, ceiling))
    if budget is not None:
        with budget[2]:
            budget[1].append(response)
        if request_expired():
            response.close()
            raise BudgetExceeded("HTTP request exceeded its time budget")
    return response


def run_http(operation, timeout=HTTP_TIMEOUT, *, ceiling=HTTP_TIMEOUT):
    """No network work on the caller's thread; a stalled peer cannot extend budget.

    Every request is bounded by 15 seconds of wall clock unless the caller passes a larger ``ceiling`` for work it
    owns end to end (local model generation streams for longer than any web request may take).
    """
    timeout = min(timeout, ceiling)
    if not _slots.acquire(blocking=False):
        raise TimeoutError("HTTP workers are busy; please try again shortly")
    budget = (time.monotonic() + timeout, [], threading.Lock())
    completed = threading.Event()
    result = []
    context = contextvars.copy_context()

    def work():
        token = _budget.set(budget)
        try:
            result.append((True, operation()))
        except BaseException as error:
            result.append((False, error))
        finally:
            _budget.reset(token)
            _slots.release()
            completed.set()

    try:
        threading.Thread(target=lambda: context.run(work), name="maximus-http", daemon=True).start()
    except RuntimeError:
        _slots.release()
        raise
    if not completed.wait(max(0, budget[0] - time.monotonic())):
        # Do not close a buffered reader while its read lock is held by another
        # thread. Shutting down the underlying socket wakes it without that lock.
        with budget[2]:
            responses = tuple(budget[1])
        for response in responses:
            try:
                response.fp.raw._sock.shutdown(socket.SHUT_RDWR)
            except (AttributeError, OSError):
                pass
        raise BudgetExceeded(f"HTTP request exceeded {timeout:g} seconds; it was not retried")
    success, value = result[0]
    if not success:
        raise value
    return value
