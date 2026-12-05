"""Bounded RAM-only session events, shared by IPC, voice and authenticated SSE."""
from collections import OrderedDict, deque
import copy
import json
import threading
import time
from contextvars import ContextVar

JOB_ID = ContextVar('swarm_job_id', default=None)

_sessions = OrderedDict()
_lock = threading.Lock()
_sequence = 0


def fit_text(value, limit=1800):
    """Longest prefix of ``value`` whose JSON (ASCII-escaped, as the event stream sends it) fits in ``limit`` bytes.

    Character counts are not byte counts here: one non-ASCII character can take up to 12 bytes once escaped, so
    a 1,800-character receipt in another script could exceed the event budget and make ``emit`` refuse it.
    """
    text = str(value)
    if len(json.dumps(text)) <= limit:
        return text
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if len(json.dumps(text[:middle] + '…')) <= limit:
            low = middle
        else:
            high = middle - 1
    return text[:low] + '…'


def emit(session_id, event, **payload):
    global _sequence
    if not isinstance(session_id, str) or not 1 <= len(session_id) <= 128:
        raise ValueError('Invalid event session')
    value = dict(event=event, **payload)
    if JOB_ID.get() is not None:
        value['job_id'] = JOB_ID.get()
    if len(json.dumps(value, allow_nan=False).encode()) > 3072:
        raise ValueError('Event exceeds payload budget')
    with _lock:
        now = time.monotonic()
        for key in list(_sessions):
            if now - _sessions[key][0] > 300:
                del _sessions[key]
        _sequence += 1
        value['id'] = _sequence
        queue = _sessions.pop(session_id, (now, deque(maxlen=24)))[1]
        queue.append(copy.deepcopy(value))
        _sessions[session_id] = (now, queue)
        while len(_sessions) > 32:
            _sessions.popitem(last=False)
    return value


def snapshot(session_id, after=0):
    if type(after) is not int or after < 0:
        raise ValueError('Invalid event cursor')
    with _lock:
        record = _sessions.get(session_id)
        if record is None or time.monotonic() - record[0] > 300:
            return {'events': []}
        result = []
        for event in record[1]:
            if event['id'] > after:
                candidate = result + [event]
                if len(json.dumps({'events': candidate}).encode()) > 3800:
                    break
                result = candidate
        return {'events': copy.deepcopy(result)}
