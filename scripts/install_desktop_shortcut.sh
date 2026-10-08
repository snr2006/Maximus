#!/bin/bash
# A persistent Desktop entry for the native menu-bar app, including after full quit.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
SHORTCUT_PYTHON="${PROJECT_DIR}/.venv/bin/python"
if [[ ! -x "${SHORTCUT_PYTHON}" ]]; then
    SHORTCUT_PYTHON="/usr/bin/python3"
fi

"${SHORTCUT_PYTHON}" - "$@" <<'PY'
import argparse
import os
import plistlib
from pathlib import Path

parser = argparse.ArgumentParser(description="Add a Desktop shortcut to the installed native Maximus app.")
parser.add_argument("--app", type=Path, default=Path("/Applications/Maximus.app"))
parser.add_argument("--desktop", type=Path, default=Path.home() / "Desktop")
args = parser.parse_args()
try:
    app = args.app.expanduser().resolve(strict=True)
    with (app / "Contents" / "Info.plist").open("rb") as stream:
        config = plistlib.load(stream)
    executable = app / "Contents" / "MacOS" / "Maximus"
    if (config.get("CFBundleIdentifier") != "com.maximus.desktop"
            or not executable.is_file() or not os.access(executable, os.X_OK)):
        raise ValueError("The target is not the installed native Maximus app.")
    desktop = args.desktop.expanduser()
    desktop.mkdir(parents=True, exist_ok=True)
    for name in ("Maximus.app", "Open Maximus.app"):
        shortcut = desktop / name
        if shortcut.is_symlink() and shortcut.resolve() == app:
            print(f"Desktop shortcut ready: {shortcut}")
            break
        if shortcut.exists() or shortcut.is_symlink():
            continue  # Never replace an existing file, app or unrelated shortcut.
        shortcut.symlink_to(app, target_is_directory=True)
        print(f"Created native Desktop shortcut: {shortcut}")
        break
    else:
        raise ValueError("Both Desktop shortcut names are already occupied; existing items were preserved.")
except (OSError, ValueError, plistlib.InvalidFileException) as error:
    raise SystemExit(f"Could not create the Maximus shortcut: {error}") from None
PY
