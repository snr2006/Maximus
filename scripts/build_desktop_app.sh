#!/bin/bash
# Freeze the native chat client; the installed daemon and Ollama stay separate.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
BUILD_PYTHON="${PROJECT_DIR}/.venv/bin/python"
APP_PATH="${PROJECT_DIR}/dist/Maximus.app"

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
if ! "${BUILD_PYTHON}" -c 'import importlib.util, sys; sys.exit(any(importlib.util.find_spec(name) is None for name in ("PyInstaller", "webview", "fastapi", "uvicorn", "WebKit")))'; then
    echo "ERROR: run ${BUILD_PYTHON} -m pip install -r ${PROJECT_DIR}/requirements-desktop.txt first." >&2
    exit 1
fi

# Build a single-process Cocoa .app with its own Python runtime. Collect only UI
# assets: no data/, logs/, credentials, model weights, or launchd files are copied.
# Cocoa is selected dynamically by pywebview; Uvicorn protocols and Pygments
# lexers also need their runtime imports. Other renderers and voice/ML packages
# are excluded even when they happen to be installed in the build environment.
PYINSTALLER_CONFIG_DIR="${PROJECT_DIR}/build/desktop/cache" \
MAXIMUS_SILENT=1 MAXIMUS_TTS=0 MAXIMUS_DUCK=0 "${BUILD_PYTHON}" -m PyInstaller \
    --noconfirm --clean --onedir --windowed \
    --name Maximus --osx-bundle-identifier com.maximus.desktop \
    --distpath "${PROJECT_DIR}/dist" \
    --workpath "${PROJECT_DIR}/build/desktop/work" \
    --specpath "${PROJECT_DIR}/build/desktop" \
    --paths "${PROJECT_DIR}" \
    --add-data "${PROJECT_DIR}/ui:ui" \
    --collect-data webview --copy-metadata pywebview \
    --hidden-import webview.platforms.cocoa \
    --hidden-import app.web_ui \
    --collect-submodules uvicorn \
    --collect-submodules pygments.lexers \
    --exclude-module PyQt5 --exclude-module PyQt6 \
    --exclude-module PySide2 --exclude-module PySide6 \
    --exclude-module gi --exclude-module clr --exclude-module pythonnet \
    --exclude-module tkinter --exclude-module wx --exclude-module cefpython3 \
    --exclude-module app.main --exclude-module core.assistant \
    --exclude-module models --exclude-module mlx --exclude-module mlx_whisper \
    --exclude-module pyaudio --exclude-module scipy --exclude-module numpy \
    "${PROJECT_DIR}/app/desktop.py"

# PyInstaller ad-hoc signs the generated executable, libraries, and app bundle.
# Verify its resource seal rather than modifying the signed bundle afterwards.
/usr/bin/plutil -lint "${APP_PATH}/Contents/Info.plist"
/usr/bin/codesign --verify --deep --strict "${APP_PATH}"
printf '\nBuilt: %s\n' "${APP_PATH}"
printf '%s\n' "Install: bash \"${SCRIPT_DIR}/install_desktop_app.sh\""
printf '%s\n' 'Launch: open "/Applications/Maximus.app"'
printf '%s\n' 'The installed Maximus daemon and local Ollama service remain required.'
