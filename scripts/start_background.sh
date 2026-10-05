#!/bin/bash
# Launch Maximus as a silent background daemon by default.
#
# Started by the launchd agent com.maximus.assistant (see install_autostart.sh), but it
# can also be run by hand to reproduce exactly what the daemon does.

set -u

# The project directory is the parent of scripts/, resolved from this file so the daemon
# works no matter where it is invoked from.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_DIR}" || exit 1

# launchd hands over a minimal PATH, so the macOS automation tools (osascript, open, say)
# and Homebrew binaries have to be put back.
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

# Tells app/main.py there is no terminal to prompt: the idle timer frees the model and
# returns to standby instead of exiting the process.
export MAXIMUS_DAEMON=1
export MAXIMUS_SILENT="${MAXIMUS_SILENT:-1}"
if [ "${MAXIMUS_SILENT}" = "1" ]; then
    export MAXIMUS_TTS=0
    export MAXIMUS_DUCK=0
fi

# Python owns the rotating log. Never hold a shell append descriptor across rollover.

VENV_PYTHON="${PROJECT_DIR}/.venv/bin/python3"
if [ ! -x "${VENV_PYTHON}" ]; then
    echo "ERROR: no virtualenv at ${PROJECT_DIR}/.venv"
    echo "       Create it with:"
    echo "         brew install portaudio"
    echo "         python3 -m venv .venv"
    echo "         .venv/bin/pip install -r requirements.txt"
    exit 1
fi

# shellcheck disable=SC1091
source "${PROJECT_DIR}/.venv/bin/activate"

# Explicitly default off, including when launched by Finder/launchd with a minimal env.
# Opting in with 1 only pauses/resumes Spotify or Music; no system-volume code exists.
export MAXIMUS_DUCK="${MAXIMUS_DUCK:-0}"

# At login this script can win the race against Ollama's own launchd service, so give the
# API a moment. Maximus survives without it (falling back to offline replies), but waiting
# avoids a confusing first exchange.
if [ "${MAXIMUS_SILENT}" != "1" ]; then
    echo "Waiting for Ollama on 127.0.0.1:11434..."
    for _ in $(seq 1 30); do
        if curl -fsS --max-time 2 http://127.0.0.1:11434/ >/dev/null 2>&1; then
            echo "Ollama is up."
            break
        fi
        sleep 2
    done
fi

if [ "${MAXIMUS_SILENT}" = "1" ]; then
    echo "Starting silent daemon: microphone and TTS disabled."
    exec python3 -u -m app.main --silent
else
    exec python3 -u -m app.main --voice
fi
