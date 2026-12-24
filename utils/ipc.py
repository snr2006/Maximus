"""Private, local IPC for sending text commands to the Maximus daemon."""

import errno
import fcntl
import json
import logging
import os
import re
import socket
import stat
import threading
import time
from collections.abc import Callable
from pathlib import Path


SOCKET_PATH = Path("/tmp/maximus.sock")
MAX_REQUEST_BYTES = 256 * 1024
MAX_FILE_BYTES = 5 * 1024 * 1024
FILE_REQUEST = b'{"operation": "pack_file"'          # the one request that may carry an attached file
MAX_FILE_REQUEST_BYTES = MAX_FILE_BYTES * 4 // 3 + MAX_REQUEST_BYTES
IO_TIMEOUT = 15.0
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_CONNECTIONS = 16
# A chat turn may stream for minutes on battery (see core.assistant.TURN_SECONDS). Connecting and sending keep the
# 15-second budget; only a session client waits this long for the reply.
CHAT_RESPONSE_TIMEOUT = 300.0
LOG = logging.getLogger("maximus.ipc")


PACK_TIMEOUT = 5400.0
PACK = re.compile(r'\b(finance|defen[cs]e|supply[ _-]chain)[ _-](?:swarm[ _-])?pack\b', re.I)
STRATEGY = re.compile(r'^\s*(?:(?:please|can you|could you|predict for me)\s+)*(?:forecast\b|predict\b|simulate\b|what[ -](?:happens |would happen )?if\b|(?:run|assess|evaluate|model|compare|analy[sz]e)\b.{0,90}\b(?:strategic|scenarios?|simulation|forecast|prediction)\b)', re.I)
PACK_COMMAND = re.compile(r'^\s*(?:(?:please|can you|could you)\s+)*(?:run|use|simulate|forecast|apply|assess|evaluate|model|compare)\b', re.I)


def select_pack(text):
    explicit = PACK.search(text)
    if explicit and (explicit.start() == len(text) - len(text.lstrip()) or PACK_COMMAND.match(text) or STRATEGY.match(text)):
        return explicit[1].lower().replace('defence','defense').replace('-', '_').replace(' ', '_')
    if not STRATEGY.search(text):
        return None
    if re.search(r'\b(?:suppliers?|supply|warehouses?|inventory|procurement|logistics|deliver(?:y|ies)|freight|shipping)\b', text, re.I):
        return 'supply_chain'
    if re.search(r'\b(?:geopolitical|defen[cs]e|threat intelligence|civil preparedness)\b', text, re.I):
        return 'defense'
    return 'finance'


class TextIpcServer:
    """One-line UTF-8 request/response server over a user-only Unix socket."""

    def __init__(self, handler: Callable[[str], str], path: Path = SOCKET_PATH,
                 *, session_handler: Callable[..., str] | None = None) -> None:
        self.handler = handler
        self.session_handler = session_handler
        self.path = path
        self._socket: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock_fd: int | None = None
        self._socket_identity: tuple[int, int] | None = None
        self._lifecycle_lock = threading.RLock()
        self._connections: set[socket.socket] = set()

    def start(self) -> None:
        with self._lifecycle_lock:
            if self._thread is not None and self._thread.is_alive():
                if self._stop.is_set():
                    raise RuntimeError("IPC server is still stopping.")
                return
            self._claim_lock()
            self._stop = threading.Event()
            try:
                self._bind_listener()
                self._thread = threading.Thread(target=self._serve, daemon=True)
                self._thread.start()
            except BaseException:
                self.stop(timeout=0)
                raise

    def _claim_lock(self) -> None:
        path = str(self.path) + ".lock"
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                raise RuntimeError("IPC lock is not a regular file owned by this user.")
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            os.close(fd)
            raise RuntimeError(f"Another Maximus server owns {self.path}.") from None
        self._lock_fd = fd

    def _release_lock(self) -> None:
        if self._lock_fd is not None:
            os.close(self._lock_fd)
            self._lock_fd = None

    def _bind_listener(self) -> None:
        with self._lifecycle_lock:
            if self._stop.is_set():
                raise RuntimeError("IPC server is stopping.")
            self._create_listener()

    def _create_listener(self) -> None:
        self._remove_stale_socket()
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            for attempt in range(3):
                try:
                    listener.bind(str(self.path))
                    info = self.path.lstat()
                    self._socket_identity = (info.st_dev, info.st_ino)
                    break
                except OSError:
                    if attempt == 2:
                        raise
                    # A dead file can appear between the startup probe and bind,
                    # especially after sleep/wake. Re-check, unlink, and re-bind.
                    self._remove_stale_socket()
            os.chmod(self.path, 0o600)
            listener.listen()
            listener.settimeout(0.5)
        except BaseException:
            listener.close()
            self._unlink_socket()
            raise
        self._socket = listener

    def stop(self, timeout: float = 0.2) -> None:
        with self._lifecycle_lock:
            self._stop.set()
            if self._socket is not None:
                try:
                    close_connection(self._socket)
                except OSError:
                    pass
            self._socket = None
            for connection in tuple(self._connections):
                close_connection(connection)
            self._connections.clear()
            self._unlink_socket()
            self._release_lock()
            thread = self._thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=timeout)

    def _remove_stale_socket(self) -> None:
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
            raise RuntimeError(f"Refusing to replace non-socket path: {self.path}")

        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(0.5)
        try:
            probe.connect(str(self.path))
        except OSError as error:
            if error.errno not in {errno.ECONNREFUSED, errno.ENOENT}:
                raise RuntimeError(f"Cannot use IPC socket {self.path}: {error}") from error
        else:
            raise RuntimeError(f"Maximus IPC socket is already active at {self.path}")
        finally:
            probe.close()
        # Explicit cleanup is scoped to this owned, dead Unix socket. Never unlink
        # a live listener, another user's socket, symlink, or ordinary /tmp file.
        try:
            current = self.path.lstat()
            if (current.st_dev, current.st_ino) == (info.st_dev, info.st_ino):
                os.unlink(self.path)
        except FileNotFoundError:
            pass

    def _unlink_socket(self) -> None:
        try:
            info = self.path.lstat()
            if (info.st_dev, info.st_ino) == self._socket_identity:
                os.unlink(self.path)
        except FileNotFoundError:
            pass
        except OSError:
            LOG.warning("Could not remove owned IPC socket; cleanup will retry on startup")

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                listener = self._socket
                if listener is None:
                    self._bind_listener()
                    listener = self._socket
                # An open Unix listener survives removal of its pathname. Without
                # this check it can keep timing out forever while every new client
                # fails to connect. Re-use the same guarded recovery path; an
                # unrelated replacement is never removed by _unlink_socket().
                info = self.path.lstat()
                if (info.st_dev, info.st_ino) != self._socket_identity:
                    raise RuntimeError("IPC listener path was replaced.")
                connection, _address = listener.accept()
            except TimeoutError:
                continue
            except (OSError, RuntimeError) as error:
                if self._stop.is_set():
                    break
                LOG.warning("IPC listener interrupted (%s); recovering", type(error).__name__)
                if isinstance(error, OSError) and error.errno in {errno.EINTR, errno.EAGAIN, errno.ECONNABORTED}:
                    continue
                with self._lifecycle_lock:
                    if self._stop.is_set():
                        break
                    if self._socket is not None:
                        self._socket.close()
                        self._socket = None
                    self._unlink_socket()
                self._stop.wait(0.25)
                continue
            with self._lifecycle_lock:
                if self._stop.is_set() or len(self._connections) >= MAX_CONNECTIONS:
                    connection.close()
                    continue
                self._connections.add(connection)
            try:
                threading.Thread(target=self._connection_worker, args=(connection, self._stop),
                                 name="maximus-ipc-request", daemon=True).start()
            except RuntimeError:
                close_connection(connection)
                with self._lifecycle_lock:
                    self._connections.discard(connection)
                LOG.warning("IPC request worker unavailable")

    def _connection_worker(self, connection, stop_event):
        try:
            self._handle_connection(connection, stop_event)
        finally:
            with self._lifecycle_lock:
                self._connections.discard(connection)

    def _handle_connection(self, connection: socket.socket, stop_event=None) -> None:
        stop_event = self._stop if stop_event is None else stop_event
        with connection:
            structured = False
            try:
                connection.settimeout(IO_TIMEOUT)
                request = self._read_request(connection)
                if stop_event.is_set():
                    return
                structured = request.startswith("{")
                if not request:
                    response = "Error: empty text command."
                elif structured:
                    payload = json.loads(request)
                    if isinstance(payload, dict) and payload.get('operation', '').startswith('swarm_job_'):
                        from core.swarm_jobs import handle_job
                        try:
                            answer = handle_job(payload)
                        except LookupError:
                            answer = {'error': 'Unknown job for this session', 'status': 404}
                        except (ValueError, TypeError, OSError, KeyError, RecursionError):
                            answer = {'error': 'Invalid job request or unavailable dataset', 'status': 422}
                        connection.sendall(json.dumps(answer, allow_nan=False).encode())
                        return
                    if isinstance(payload, dict) and str(payload.get('operation', '')).startswith('stress_'):
                        from core.stress import StressError
                        from core.swarm_jobs import handle_stress
                        try:
                            answer = handle_stress(payload)
                        except PermissionError as error:
                            answer = {'error': str(error), 'status': 403}
                        except LookupError:
                            answer = {'error': 'Unknown comparison for this session', 'status': 404}
                        except StressError as error:
                            answer = {'error': str(error), 'code': error.code, 'status': 422}
                        except (ValueError, TypeError, OSError, KeyError, RecursionError):
                            answer = {'error': 'Invalid comparison request', 'status': 422}
                        connection.sendall(json.dumps(answer, allow_nan=False).encode())
                        return
                    if isinstance(payload, dict) and str(payload.get('operation', '')).startswith('lead_'):
                        from core.lead_persona import LeadError
                        from core.swarm_jobs import handle_lead
                        try:
                            answer = handle_lead(payload)
                        except LookupError:
                            answer = {'error': 'Unknown simulation for this session', 'status': 404}
                        except LeadError as error:
                            answer = {'error': str(error), 'code': error.code, 'status': 422}
                        except (ValueError, TypeError, OSError, KeyError, RecursionError):
                            answer = {'error': 'Invalid simulation request', 'status': 422}
                        connection.sendall(json.dumps(answer, allow_nan=False).encode())
                        return
                    if isinstance(payload, dict) and str(payload.get('operation', '')).startswith('pack_'):
                        from core.swarm_jobs import handle_pack
                        from utils.seed_readers import SeedError
                        try:
                            answer = handle_pack(payload)
                        except SeedError as error:
                            answer = {'error': str(error), 'status': 422}
                        except LookupError:
                            answer = {'error': 'That run is no longer available', 'status': 404}
                        except (ValueError, TypeError, OSError, KeyError, RecursionError):
                            answer = {'error': 'Invalid pack request', 'status': 422}
                        connection.sendall(json.dumps(answer, allow_nan=False).encode())
                        return
                    if isinstance(payload, dict) and str(payload.get('operation', '')).startswith('watch_'):
                        from core.watchlist import WatchError, handle_watch
                        try:
                            answer = handle_watch(payload)
                        except PermissionError as error:
                            answer = {'error': str(error), 'status': 403}
                        except LookupError:
                            answer = {'error': 'Unknown watch or session', 'status': 404}
                        except WatchError as error:
                            answer = {'error': str(error), 'status': 422}
                        except (ValueError, TypeError, OSError, KeyError, RecursionError):
                            answer = {'error': 'Invalid watch request', 'status': 422}
                        connection.sendall(json.dumps(answer, allow_nan=False).encode())
                        return
                    if isinstance(payload, dict) and str(payload.get('operation', '')).startswith('credibility_'):
                        from core.outcomes import handle_credibility
                        try:
                            answer = handle_credibility(payload)
                        except LookupError:
                            answer = {'error': 'Unknown session, persona or replay', 'status': 404}
                        except (ValueError, TypeError, OSError, KeyError, RecursionError):
                            answer = {'error': 'Invalid credibility request', 'status': 422}
                        connection.sendall(json.dumps(answer, allow_nan=False).encode())
                        return
                    if isinstance(payload, dict) and payload.get('operation') in ('action_events', 'confirm_action'):
                        from core.events import snapshot, emit, fit_text
                        from utils.dispatch_gate import DISPATCH_OWNER
                        from utils.tools import confirm_tool_call
                        sid = payload.get('session_id')
                        if not isinstance(sid, str) or not 1 <= len(sid) <= 128:
                            raise ValueError('Invalid confirmation session')
                        owner = DISPATCH_OWNER.set(sid)
                        try:
                            if payload['operation'] == 'action_events':
                                answer = snapshot(sid, payload.get('after', 0))
                            else:
                                from utils.tool_runtime import run_tool
                                answer = {'result': run_tool(lambda: confirm_tool_call(payload.get('confirmation_token')), 'confirm_action')}
                                # The action has already run: a notification problem must never turn its
                                # receipt into an error that invites the user to run it a second time.
                                try:
                                    emit(sid, 'action_result', result=fit_text(answer['result'], 1800))
                                except ValueError:
                                    LOG.warning('Confirmed action receipt was not published to the event stream')
                        finally:
                            DISPATCH_OWNER.reset(owner)
                        connection.sendall(json.dumps(answer).encode())
                        return
                    if isinstance(payload, dict) and payload.get("operation") in ("replay_publish", "replay_snapshot"):
                        from core.replay_telemetry import publish, snapshot
                        if payload['operation'] == 'replay_publish':
                            publish(payload.get('metrics'))
                            telemetry = {'ok': True}
                        else:
                            telemetry = snapshot()
                        connection.sendall(json.dumps(telemetry, allow_nan=False).encode())
                        return
                    if isinstance(payload, dict) and payload.get("operation") in ("swarm_snapshot", "swarm_publish"):
                        from core.swarm import snapshot, publish, telemetry_state
                        sid = payload.get("session_id")
                        if not isinstance(sid, str) or not 1 <= len(sid) <= 128:
                            raise ValueError("Invalid session ID")
                        if payload["operation"] == "swarm_publish":
                            metrics = payload.get("metrics")
                            allowed = {"state","active","completed","failed","total","progress","aligned","inference_lanes"}
                            if (not isinstance(metrics, dict) or set(metrics) - allowed
                                    or not {"state","active","completed","total","progress"} <= metrics.keys()):
                                raise ValueError("Expected aggregate swarm metrics")
                            clean = telemetry_state(metrics)
                            if (clean["completed"] + clean["active"] > clean["total"]
                                    or clean.get("aligned", 0) > clean["completed"]):
                                raise ValueError("Inconsistent swarm counters")
                            publish(sid, clean)
                            connection.sendall(b'{"ok":true}')
                            return
                        connection.settimeout(IO_TIMEOUT)
                        connection.sendall(json.dumps(snapshot(sid)).encode())
                        return
                    if not isinstance(payload, dict) or payload.get("modality") != "text":
                        raise ValueError("The text socket accepts modality=text only.")
                    command, session_id = payload.get("command"), payload.get("session_id")
                    if not isinstance(session_id, str) or not session_id:
                        raise ValueError("session_id is required")
                    incognito = payload.get("incognito", False)
                    if not isinstance(incognito, bool):
                        raise ValueError("incognito must be a boolean")
                    if not isinstance(command, str) or not command.strip():
                        raise ValueError("command must be nonempty text")
                    if self.session_handler is None:
                        raise RuntimeError("Daemon does not support chat sessions; restart it.")
                    if not incognito and "history" in payload:
                        raise ValueError("Temporary history requires incognito=true.")
                    if incognito and payload.get("vote_held") is True:
                        from utils import pack_ledger
                        pack_ledger.told.add(session_id)       # known to the page, forgotten by a restarted service
                    from utils.dispatch_gate import DISPATCH_OWNER
                    from core.pipeline import STOPPING
                    owner = DISPATCH_OWNER.set(session_id)
                    stop_marker = STOPPING.set(stop_event.is_set)
                    try:
                        data_options = {key: payload[key] for key in
                            ('structured_data', 'source_path', 'provider', 'as_of', 'execution_mode') if key in payload}
                        reply = (self.session_handler(command.strip(), session_id, incognito=True,
                                                   history=payload.get("history", []), **data_options)
                             if incognito else self.session_handler(command.strip(), session_id, **data_options))
                    finally:
                        STOPPING.reset(stop_marker)
                        DISPATCH_OWNER.reset(owner)
                    response = json.dumps({"session_id": session_id, "response": reply, "incognito": incognito})
                else:
                    response = self.handler(request)
                if not isinstance(response, str):
                    raise ValueError("Daemon handler returned an invalid reply.")
            except Exception as error:
                response = (json.dumps({"error": str(error)}) if structured else
                            f"Error processing text command: {error}")
            try:
                if stop_event.is_set():
                    return
                connection.settimeout(IO_TIMEOUT)
                connection.sendall(response.encode("utf-8", errors="replace"))
            except OSError:
                pass  # The client may have disconnected during generation/reload.

    @staticmethod
    def _read_request(connection: socket.socket) -> str:
        chunks: list[bytes] = []
        received = 0
        deadline = time.monotonic() + IO_TIMEOUT
        limit = MAX_REQUEST_BYTES
        while received < limit:
            connection.settimeout(remaining(deadline))
            chunk = connection.recv(min(4096 if limit == MAX_REQUEST_BYTES else 262144, limit - received))
            if not chunk:
                break
            chunks.append(chunk)
            received += len(chunk)
            if b"\n" in chunk:
                break
            if len(chunks) == 1 and chunk.startswith(FILE_REQUEST):
                limit = MAX_FILE_REQUEST_BYTES
        if received >= limit:
            raise ValueError("text command is too large")
        return b"".join(chunks).split(b"\n", 1)[0].decode("utf-8", errors="replace").strip()


def remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError("Maximus IPC timed out; the request was not retried.")
    return seconds


def close_connection(connection):
    try:
        connection.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        connection.close()
    except OSError:
        pass


def read_response(connection, deadline=None):
    """Bound the entire response, including slow-drip peers (15 seconds unless the caller sets a deadline)."""
    deadline = time.monotonic() + IO_TIMEOUT if deadline is None else deadline
    chunks = []
    received = 0
    while True:
        connection.settimeout(remaining(deadline))
        chunk = connection.recv(65536)
        if not chunk:
            return b"".join(chunks)
        received += len(chunk)
        if received > MAX_RESPONSE_BYTES:
            raise ValueError("Daemon response is too large.")
        chunks.append(chunk)


def exchange(encoded: bytes, path: Path = SOCKET_PATH, *, response_timeout=None) -> bytes:
    """One connect/send/read budget; transport failure never replays an action."""
    deadline = time.monotonic() + IO_TIMEOUT
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        try:
            connection.settimeout(remaining(deadline))
            connection.connect(str(path))
        except FileNotFoundError as error:
            raise RuntimeError("Maximus daemon is not running (socket unavailable).") from error
        except OSError as error:
            raise RuntimeError("Maximus daemon is unavailable. Restart com.maximus.assistant.") from error
        try:
            connection.settimeout(remaining(deadline))
            connection.sendall(encoded)
            return read_response(connection, deadline if response_timeout is None else time.monotonic()+response_timeout)
        except (OSError, ValueError) as error:
            raise RuntimeError(
                "Maximus IPC failed or timed out; the request was not retried and may still finish."
            ) from error


def exchange_command(encoded, command, path=SOCKET_PATH):
    # Interactive predictions are bounded; heavy work returns a background job ID. A text turn waits for its reply.
    return exchange(encoded, path, response_timeout=CHAT_RESPONSE_TIMEOUT)


def _session_request(payload: dict, path: Path) -> str:
    """Send a multiline-safe JSON text request. Never start a voice/TTS pipeline."""
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
    if len(encoded) >= MAX_REQUEST_BYTES:
        raise ValueError("text command is too large")
    body = exchange_command(encoded, payload['command'], path)
    try:
        result = json.loads(body)
    except (ValueError, UnicodeDecodeError) as error:
        raise RuntimeError("Daemon stopped before replying, or needs a session-aware restart.") from error
    if not isinstance(result, dict):
        raise RuntimeError("Daemon returned an invalid reply.")
    if "error" in result:
        raise RuntimeError(result["error"])
    if result.get("session_id") != payload["session_id"]:
        raise RuntimeError("Daemon returned a different chat session.")
    if payload.get("incognito") and result.get("incognito") is not True:
        raise RuntimeError("Daemon must be restarted before using Incognito Mode.")
    if not isinstance(result.get("response"), str):
        raise RuntimeError("Daemon returned an invalid reply.")
    return result["response"]


def send_session_command(command: str, session_id: str, path: Path = SOCKET_PATH,
                         *, incognito: bool = False, history: list[dict] | None = None, **data_options) -> str:
    payload = {"command": command, "modality": "text", "session_id": session_id, "incognito": incognito}
    if incognito:
        payload["history"] = history or []
    elif history is not None:
        raise ValueError("Temporary history requires incognito=true.")
    allowed = {'structured_data', 'source_path', 'provider', 'as_of', 'execution_mode', 'vote_held'}
    if set(data_options) - allowed:
        raise ValueError('Unknown data envelope option')
    payload.update(data_options)
    return _session_request(payload, path)
