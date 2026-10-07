"""Private, local IPC for sending text commands to the Maximus daemon."""

import errno
import fcntl
import json
import logging
import os
import socket
import stat
import threading
from collections.abc import Callable
from pathlib import Path


SOCKET_PATH = Path("/tmp/maximus.sock")
MAX_REQUEST_BYTES = 256 * 1024
LOG = logging.getLogger("maximus.ipc")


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

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._claim_lock()
        self._stop.clear()
        try:
            self._bind_listener()
        except BaseException:
            self._release_lock()
            raise
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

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
            raise
        info = self.path.lstat()
        self._socket_identity = (info.st_dev, info.st_ino)
        self._socket = listener

    def stop(self) -> None:
        with self._lifecycle_lock:
            self._stop.set()
            if self._socket is not None:
                try:
                    self._socket.close()
                except OSError:
                    pass
            self._socket = None
            self._unlink_socket()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)
        self._release_lock()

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
            threading.Thread(target=self._handle_connection, args=(connection,), daemon=True).start()

    def _handle_connection(self, connection: socket.socket) -> None:
        with connection:
            structured = False
            try:
                connection.settimeout(10)
                request = self._read_request(connection)
                structured = request.startswith("{")
                if not request:
                    response = "Error: empty text command."
                elif structured:
                    payload = json.loads(request)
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
                    reply = (self.session_handler(command.strip(), session_id, incognito=True,
                                                   history=payload.get("history", []))
                             if incognito else self.session_handler(command.strip(), session_id))
                    response = json.dumps({"session_id": session_id, "response": reply, "incognito": incognito})
                else:
                    response = self.handler(request)
            except Exception as error:
                response = (json.dumps({"error": str(error)}) if structured else
                            f"Error processing text command: {error}")
            try:
                connection.sendall(response.encode("utf-8", errors="replace"))
            except OSError:
                pass  # The client may have disconnected during generation/reload.

    @staticmethod
    def _read_request(connection: socket.socket) -> str:
        chunks: list[bytes] = []
        received = 0
        while received < MAX_REQUEST_BYTES:
            chunk = connection.recv(min(4096, MAX_REQUEST_BYTES - received))
            if not chunk:
                break
            chunks.append(chunk)
            received += len(chunk)
            if b"\n" in chunk:
                break
        if received >= MAX_REQUEST_BYTES:
            raise ValueError("text command is too large")
        return b"".join(chunks).split(b"\n", 1)[0].decode("utf-8", errors="replace").strip()


def _session_request(payload: dict, path: Path) -> str:
    """Send a multiline-safe JSON text request. Never start a voice/TTS pipeline."""
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
    if len(encoded) >= MAX_REQUEST_BYTES:
        raise ValueError("text command is too large")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(1200)
        try:
            connection.connect(str(path))
        except OSError as error:
            raise RuntimeError("Maximus daemon is unavailable. Restart com.maximus.assistant.") from error
        connection.sendall(encoded)
        chunks = []
        while chunk := connection.recv(65536):
            chunks.append(chunk)
    try:
        result = json.loads(b"".join(chunks))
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
    return result["response"]


def send_session_command(command: str, session_id: str, path: Path = SOCKET_PATH,
                         *, incognito: bool = False, history: list[dict] | None = None) -> str:
    payload = {"command": command, "modality": "text", "session_id": session_id, "incognito": incognito}
    if incognito:
        payload["history"] = history or []
    elif history is not None:
        raise ValueError("Temporary history requires incognito=true.")
    return _session_request(payload, path)
