#!/usr/bin/env python3
"""Send a silent text command to the running Maximus daemon.

Usage:
    ./scripts/text_mode.py "Open Google Chrome"
    ./scripts/text_mode.py              # interactive prompt
"""

import socket
import json
import argparse
import sys

from pathlib import Path


SOCKET_PATH = Path("/tmp/maximus.sock")


def send(command: str, session_id: str | None = None) -> str:
    request = (json.dumps({"command": command.strip(), "modality": "text", "session_id": session_id})
               if session_id else command.strip())
    if len(request.encode("utf-8")) >= 65535:
        raise RuntimeError("Text command is too large.")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(1200)
        try:
            connection.connect(str(SOCKET_PATH))
        except FileNotFoundError as error:
            raise RuntimeError("Maximus daemon is not running (socket unavailable).") from error
        connection.sendall(request.encode("utf-8") + b"\n")
        chunks: list[bytes] = []
        while chunk := connection.recv(4096):
            chunks.append(chunk)
    reply = b"".join(chunks).decode("utf-8", errors="replace")
    if session_id:
        try:
            result = json.loads(reply)
        except ValueError as error:
            raise RuntimeError("Daemon needs a session-aware restart.") from error
        if "error" in result:
            raise RuntimeError(result["error"])
        return result["response"]
    return reply


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", help="Use an existing chat session ID")
    parser.add_argument("command", nargs="*")
    args = parser.parse_args()
    if args.command:
        print(send(" ".join(args.command), args.session))
        return 0

    print("Maximus text mode. Type 'exit' to close this client.")
    while True:
        try:
            command = input("You > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if command.lower() in {"exit", "quit"}:
            return 0
        if command:
            print(f"Maximus > {send(command, args.session)}")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        raise SystemExit(1)
