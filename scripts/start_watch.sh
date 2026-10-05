#!/bin/bash
set -eu
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_DIR}"
export MAXIMUS_SILENT=1 MAXIMUS_TTS=0 MAXIMUS_DUCK=0
exec "${PROJECT_DIR}/.venv/bin/python3" -u -m scripts.dev_watch
