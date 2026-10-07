#!/bin/bash
# Install the signed native chat client into Applications; never open a browser.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
SOURCE_APP="${PROJECT_DIR}/dist/Maximus.app"
APPLICATIONS_DIR="${1:-/Applications}"
TARGET_APP="${APPLICATIONS_DIR}/Maximus.app"

if [[ "$(uname -s)" != Darwin || ! -d "${APPLICATIONS_DIR}" ]]; then
    echo "ERROR: supply an existing macOS Applications directory." >&2
    exit 1
fi
if [[ ! -d "${SOURCE_APP}" ]]; then
    echo "ERROR: run bash scripts/build_desktop_app.sh first." >&2
    exit 1
fi
if [[ "${SOURCE_APP}" -ef "${TARGET_APP}" ]]; then
    echo "ERROR: choose an installation directory outside the build output." >&2
    exit 1
fi
if [[ -e "${TARGET_APP}" || -L "${TARGET_APP}" ]]; then
    if [[ -L "${TARGET_APP}" ]] || [[ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "${TARGET_APP}/Contents/Info.plist" 2>/dev/null || true)" != com.maximus.desktop ]]; then
        echo "ERROR: refusing to replace an unrelated Maximus.app." >&2
        exit 1
    fi
fi
if [[ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "${SOURCE_APP}/Contents/Info.plist")" != com.maximus.desktop ]]; then
    echo "ERROR: build output is not the native Maximus client." >&2
    exit 1
fi
/usr/bin/codesign --verify --deep --strict "${SOURCE_APP}"

STAGING_DIR="$(/usr/bin/mktemp -d "${APPLICATIONS_DIR}/.maximus-install.XXXXXX")"
trap '/bin/rm -rf "${STAGING_DIR}"' EXIT
/usr/bin/ditto "${SOURCE_APP}" "${STAGING_DIR}/Maximus.app"
/usr/bin/codesign --verify --deep --strict "${STAGING_DIR}/Maximus.app"

# Copy and verify before replacing the installed version; restore it on failure.
if [[ -d "${TARGET_APP}" ]]; then
    /bin/mv "${TARGET_APP}" "${STAGING_DIR}/previous.app"
fi
if ! /bin/mv "${STAGING_DIR}/Maximus.app" "${TARGET_APP}"; then
    if [[ -d "${STAGING_DIR}/previous.app" ]]; then
        /bin/mv "${STAGING_DIR}/previous.app" "${TARGET_APP}"
    fi
    exit 1
fi
/usr/bin/codesign --verify --deep --strict "${TARGET_APP}"
printf 'Installed native app: %s\n' "${TARGET_APP}"
printf 'Launch: open "%s"\n' "${TARGET_APP}"
