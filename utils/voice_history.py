"""Conservative say word progress and asynchronous, row-scoped voice history."""

import collections
import logging
import re
import threading

_ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]|\x1b\([A-Z]')
_HIGHLIGHT = re.compile(r'\x1b\[1m([^\x1b]*)\x1b')
_condition = threading.Condition()
_pending = collections.OrderedDict()
_worker = None


def notify_progress(callback, count, final):
    """A history consumer failure must not abandon audio/process cleanup."""
    if callback is None:
        return
    try:
        callback(count, final)
    except Exception:
        logging.getLogger(__name__).warning('Spoken history callback unavailable.')


def _persist():
    from utils.memory import update_voice_reply
    while True:
        with _condition:
            _condition.wait_for(lambda: bool(_pending))
            (session_id, message_id), (text, final) = _pending.popitem(last=False)
        try:
            update_voice_reply(session_id, message_id, text, final=final)
        except Exception:
            logging.getLogger(__name__).warning('Spoken history update unavailable; no unspoken reply was saved.')


def _schedule(session_id, message_id, text, final):
    global _worker
    with _condition:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_persist, name='maximus-spoken-history', daemon=True)
            try:
                _worker.start()
            except RuntimeError:
                logging.getLogger(__name__).warning('Spoken history worker unavailable.')
                return
        _pending[(session_id, message_id)] = (text, final)
        _condition.notify()


class SpokenProgress:
    """A highlighted word has started; only the prefix before it is confirmed.

    say's interactive output redraws a line with ANSI bold around the current word.
    Never infer a position from elapsed time or a plain, unhighlighted text echo.
    Unsupported output fails closed to completed clauses only.
    """
    def __init__(self, text, callback):
        self.text, self.callback = text, callback
        self.buffer = ''
        self.confirmed = 0
        self._lock = threading.Lock()
        self._frozen = False
        self._finished = False

    def freeze(self):
        """Latch the pre-interruption prefix without I/O or callback execution."""
        with self._lock:
            self._frozen = True

    def feed(self, text):
        with self._lock:
            if self._frozen or self._finished:
                return
        self.buffer = (self.buffer + text)[-max(4096, len(self.text) * 4):]
        for match in _HIGHLIGHT.finditer(self.buffer):
            line_start = max(self.buffer.rfind('\r', 0, match.start()), self.buffer.rfind('\n', 0, match.start())) + 1
            prefix = _ANSI.sub('', self.buffer[line_start:match.start()])
            # Only accept a full line-prefix match; repeated words cannot advance
            # the cursor accidentally, and malformed/control output cannot invent text.
            candidate = prefix + match[1]
            # Require a whole-word boundary: a malformed highlight in the middle
            # of a token must not confirm a partly spoken word.
            if (not match[1].strip() or not self.text.startswith(candidate)
                    or (prefix and not prefix[-1].isspace())):
                continue
            count = len(prefix.rstrip())
            with self._lock:
                if self._frozen or self._finished:
                    return
                if count <= self.confirmed:
                    continue
                self.confirmed = count
            # Parsing and callbacks never hold the short freeze lock.
            notify_progress(self.callback, count, False)

    def finish(self, success):
        with self._lock:
            if self._finished:
                return
            if success and not self._frozen:
                self.confirmed = len(self.text)
            self._finished = True
            count = self.confirmed
        notify_progress(self.callback, count, True)


class SpeechTurn:
    """Save only a contiguous confirmed prefix of one assistant voice reply."""
    def __init__(self):
        self.lock = threading.Lock()
        self.clauses = []
        self.counts = []
        self.done = []
        self.sealed = False
        self.target = None

    def clause(self, text):
        with self.lock:
            index = len(self.clauses)
            self.clauses.append(text)
            self.counts.append(0)
            self.done.append(False)
        def progress(count, done):
            with self.lock:
                # A delayed worker/PTY callback cannot resurrect a finalized tail.
                if self.done[index]:
                    return
                self.counts[index] = max(self.counts[index], min(len(text), count))
                self.done[index] = self.done[index] or done
                self._publish()
        return progress

    def bind(self, session_id, message_id):
        with self.lock:
            self.target = (session_id, message_id)
            self._publish()

    def seal(self):
        with self.lock:
            self.sealed = True
            self._publish()

    def _publish(self):
        if self.target is None:
            return
        parts = []
        for text, count in zip(self.clauses, self.counts):
            parts.append(text[:count].rstrip())
            if count < len(text):
                break
        _schedule(*self.target, ' '.join(part for part in parts if part),
                  self.sealed and all(self.done))
