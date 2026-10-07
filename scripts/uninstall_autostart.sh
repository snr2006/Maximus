#!/bin/bash
# Remove daemon/web and legacy watcher jobs; preserve local data and logs.
set -eu
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
exec "${PROJECT_DIR}/.venv/bin/python3" "${SCRIPT_DIR}/install_local_services.py" --uninstall
