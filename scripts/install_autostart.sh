#!/bin/bash
# Install the silent daemon/web jobs; feature watching runs inside the daemon.
set -eu
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
exec "${PROJECT_DIR}/.venv/bin/python3" "${SCRIPT_DIR}/install_local_services.py" "$@"
