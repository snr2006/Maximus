#!/usr/bin/env python3
"""Send a silent text command to the running Maximus daemon.

Usage:
    ./scripts/text_mode.py "Open Google Chrome"
    ./scripts/text_mode.py              # interactive prompt
"""

import argparse
import sys

from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from utils.ipc import SOCKET_PATH, exchange, send_session_command
from utils.ipc import select_pack, PACK_TIMEOUT, CHAT_RESPONSE_TIMEOUT



def send(command: str, session_id: str | None = None) -> str:
    if session_id:
        return send_session_command(command.strip(), session_id, SOCKET_PATH)
    encoded = command.strip().encode("utf-8") + b"\n"
    if len(encoded) >= 65535:
        raise RuntimeError("Text command is too large.")
    if select_pack(command):
        return exchange(encoded, SOCKET_PATH, response_timeout=PACK_TIMEOUT+60).decode("utf-8", errors="replace")
    # A plain line is a whole chat turn, so it waits as long as a session turn does (see CHAT_RESPONSE_TIMEOUT).
    return exchange(encoded, SOCKET_PATH, response_timeout=CHAT_RESPONSE_TIMEOUT).decode("utf-8", errors="replace")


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
