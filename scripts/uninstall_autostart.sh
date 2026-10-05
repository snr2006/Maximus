#!/bin/bash
# Stop and remove all three local Maximus LaunchAgents; preserve data and logs.
set -eu
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
exec "${PROJECT_DIR}/.venv/bin/python3" "${SCRIPT_DIR}/install_local_services.py" --uninstall
