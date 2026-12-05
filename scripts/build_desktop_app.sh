#!/bin/bash
# Freeze the native chat client; the installed daemon and Ollama stay separate.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
BUILD_PYTHON="${PROJECT_DIR}/.venv/bin/python"
APP_PATH="${PROJECT_DIR}/dist/Maximus.app"
SPEC_PATH="${PROJECT_DIR}/build/desktop/Maximus.spec"
ICON_PATH="${PROJECT_DIR}/build/desktop/AppIcon.icns"

if [[ "$(uname -s)" != Darwin ]]; then
    echo "ERROR: Maximus.app must be built on macOS." >&2
    exit 1
fi
if [[ ! -x "${BUILD_PYTHON}" ]]; then
    echo "ERROR: create ${PROJECT_DIR}/.venv and install requirements-desktop.txt first." >&2
    exit 1
fi
if [[ ! -f "${PROJECT_DIR}/app/desktop.py" || ! -f "${PROJECT_DIR}/ui/templates/chat.html" ]]; then
    echo "ERROR: desktop entry point or chat resources are missing." >&2
    exit 1
fi
if ! "${BUILD_PYTHON}" -c 'import importlib.util, sys; sys.exit(any(importlib.util.find_spec(name) is None for name in ("PyInstaller", "webview", "fastapi", "uvicorn", "WebKit", "pynput", "ApplicationServices", "Quartz")))'; then
    echo "ERROR: run ${BUILD_PYTHON} -m pip install -r ${PROJECT_DIR}/requirements-desktop.txt first." >&2
    exit 1
fi

# Produce all ten native iconset sizes with sips, then compile AppIcon.icns with
# iconutil. The generator uses a code-drawn M tile, never private chat imagery.
"${BUILD_PYTHON}" "${SCRIPT_DIR}/generate_desktop_icon.py" --output "${ICON_PATH}"

# Build a single-process Cocoa .app with its own Python runtime. Collect only UI
# assets: no data/, logs/, credentials, model weights, or launchd files are copied.
# Cocoa and pynput's Darwin backends are selected dynamically. The pynput root
# imports both keyboard and mouse, even though Maximus observes only its hotkey.
# Other platforms/renderers and voice/ML packages remain excluded.
# Generate and annotate the spec BEFORE building so the native plist and icon
# is included in PyInstaller's resource seal and signing operation.
PYINSTALLER_CONFIG_DIR="${PROJECT_DIR}/build/desktop/cache" \
MAXIMUS_SILENT=1 MAXIMUS_TTS=0 MAXIMUS_DUCK=0 "${BUILD_PYTHON}" -m PyInstaller.utils.cliutils.makespec \
    --onedir --windowed \
    --name Maximus --osx-bundle-identifier com.maximus.desktop \
    --icon "${ICON_PATH}" \
    --specpath "${PROJECT_DIR}/build/desktop" \
    --paths "${PROJECT_DIR}" \
    --add-data "${PROJECT_DIR}/ui:ui" \
    --collect-data webview --copy-metadata pywebview \
    --hidden-import webview.platforms.cocoa \
    --hidden-import app.web_ui \
    --hidden-import pynput.keyboard._darwin \
    --hidden-import pynput.mouse._darwin \
    --hidden-import pynput._util.darwin \
    --hidden-import ApplicationServices --hidden-import Quartz \
    --copy-metadata pynput \
    --collect-submodules uvicorn \
    --collect-submodules pygments.lexers \
    --exclude-module PyQt5 --exclude-module PyQt6 \
    --exclude-module PySide2 --exclude-module PySide6 \
    --exclude-module gi --exclude-module clr --exclude-module pythonnet \
    --exclude-module tkinter --exclude-module wx --exclude-module cefpython3 \
    --exclude-module app.main --exclude-module core \
    --exclude-module pynput.keyboard._xorg --exclude-module pynput.keyboard._win32 \
    --exclude-module pynput.keyboard._uinput \
    --exclude-module pynput.mouse._xorg --exclude-module pynput.mouse._win32 \
    --exclude-module pynput.mouse._uinput \
    --exclude-module models --exclude-module mlx --exclude-module mlx_whisper \
    --exclude-module pyaudio --exclude-module scipy --exclude-module numpy \
    "${PROJECT_DIR}/app/desktop.py"

"${BUILD_PYTHON}" - "${SPEC_PATH}" <<'PY'
from pathlib import Path
import sys

spec = Path(sys.argv[1])
source = spec.read_text(encoding="utf-8")
anchor = "    bundle_identifier='com.maximus.desktop',\n"
if source.count(anchor) != 1:
    raise SystemExit("ERROR: unexpected generated BUNDLE spec; refusing to build.")
metadata = {
    "LSUIElement": False,
    "CFBundleDisplayName": "Maximus",
    "CFBundleName": "Maximus",
    "CFBundlePackageType": "APPL",
    "CFBundleExecutable": "Maximus",
    "CFBundleIconFile": "AppIcon.icns",
    "CFBundleShortVersionString": "1.2.2",
    "CFBundleVersion": "20261020.1",
    "NSHighResolutionCapable": True,
    # Asked only when a person starts "Calibrate Room Echo…"; the window never records.
    "NSMicrophoneUsageDescription": "Maximus uses the microphone only during a room echo calibration "
                                    "that you start from its menu.",
}
source = source.replace(anchor, anchor + f"    info_plist={metadata!r},\n")
compile(source, str(spec), "exec")
spec.write_text(source, encoding="utf-8")
PY

PYINSTALLER_CONFIG_DIR="${PROJECT_DIR}/build/desktop/cache" \
MAXIMUS_SILENT=1 MAXIMUS_TTS=0 MAXIMUS_DUCK=0 "${BUILD_PYTHON}" -m PyInstaller \
    --noconfirm --clean \
    --distpath "${PROJECT_DIR}/dist" \
    --workpath "${PROJECT_DIR}/build/desktop/work" \
    "${SPEC_PATH}"

# PyInstaller ad-hoc signs the generated executable, libraries, and app bundle.
# Verify its resource seal rather than modifying the signed bundle afterwards.
/usr/bin/plutil -lint "${APP_PATH}/Contents/Info.plist"
/usr/bin/codesign --verify --deep --strict "${APP_PATH}"
printf '\nBuilt: %s\n' "${APP_PATH}"
printf '%s\n' "Install: bash \"${SCRIPT_DIR}/install_desktop_app.sh\""
printf '%s\n' 'Launch: open "/Applications/Maximus.app"'
printf '%s\n' 'The installed Maximus daemon and local Ollama service remain required.'
