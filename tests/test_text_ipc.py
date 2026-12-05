"""Stdlib-only integration check for Phase 9's Unix-socket text transport."""

import socket
import stat
import tempfile
from pathlib import Path

from utils.ipc import TextIpcServer


def request(path: Path, text: str) -> str:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.connect(str(path))
        connection.sendall(text.encode("utf-8") + b"\n")
        chunks: list[bytes] = []
        while chunk := connection.recv(4096):
            chunks.append(chunk)
    return b"".join(chunks).decode("utf-8")


def main() -> int:
    # The audit supplies a short, project-local TMPDIR for Unix-domain sockets.
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "maximus.sock"
        received: list[str] = []
        server = TextIpcServer(lambda text: received.append(text) or f"done: {text}", path)
        server.start()
        try:
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
            assert request(path, "open google chrome") == "done: open google chrome"
            assert received == ["open google chrome"]
        finally:
            server.stop()
        assert not path.exists()

    print("text IPC: all checks passed")
    return 0


def load_tests(loader, tests, pattern):
    """Also run these script checks under `unittest discover` (see tests/script_checks.py)."""
    from tests.script_checks import suite
    return suite(main, __name__)


if __name__ == "__main__":
    raise SystemExit(main())
