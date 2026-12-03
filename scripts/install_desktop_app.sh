#!/bin/bash
# Install the signed native chat client into Applications; never open a browser.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
SOURCE_APP="${PROJECT_DIR}/dist/Maximus.app"
APPLICATIONS_DIR="/Applications"
APPLICATIONS_DIR_SET=false
SKIP_BUILD=false

for argument in "$@"; do
    case "${argument}" in
        --skip-build) SKIP_BUILD=true ;;
        --help|-h)
            printf 'Usage: bash %s [--skip-build] [existing Applications directory]\n' "$0"
            printf '%s\n' 'Rebuilds current source and native icon before installing; --skip-build requires a verified native-controls bundle.'
            exit 0
            ;;
        --*)
            echo "ERROR: unknown option ${argument}." >&2
            exit 1
            ;;
        *)
            if [[ "${APPLICATIONS_DIR_SET}" == true ]]; then
                echo "ERROR: supply only one Applications directory." >&2
                exit 1
            fi
            APPLICATIONS_DIR="${argument}"
            APPLICATIONS_DIR_SET=true
            ;;
    esac
done

TARGET_APP="${APPLICATIONS_DIR}/Maximus.app"

if [[ "$(uname -s)" != Darwin || ! -d "${APPLICATIONS_DIR}" ]]; then
    echo "ERROR: supply an existing macOS Applications directory." >&2
    exit 1
fi
# Reject unsafe targets before spending time building, and check again before
# replacement in case the destination changed while PyInstaller was running.
validate_target() {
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
}

validate_target
if [[ "${SKIP_BUILD}" == false ]]; then
    # The build constructs standard Info.plist metadata and renders AppIcon.icns
    # with generate_desktop_icon.py's sips/iconutil pipeline BEFORE code signing.
    bash "${SCRIPT_DIR}/build_desktop_app.sh"
fi

if [[ ! -d "${SOURCE_APP}" || -L "${SOURCE_APP}" ]]; then
    echo "ERROR: a real built Maximus.app is required; omit --skip-build to rebuild." >&2
    exit 1
fi
if [[ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "${SOURCE_APP}/Contents/Info.plist")" != com.maximus.desktop ]]; then
    echo "ERROR: build output is not the native Maximus client." >&2
    exit 1
fi
if [[ "$(/usr/libexec/PlistBuddy -c 'Print :LSUIElement' "${SOURCE_APP}/Contents/Info.plist" 2>/dev/null || true)" != false ]]; then
    echo "ERROR: build output is not the updated native-controls app; rebuild without --skip-build." >&2
    exit 1
fi
if [[ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundlePackageType' "${SOURCE_APP}/Contents/Info.plist" 2>/dev/null || true)" != APPL ||
      "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "${SOURCE_APP}/Contents/Info.plist" 2>/dev/null || true)" != Maximus ||
      ! -x "${SOURCE_APP}/Contents/MacOS/Maximus" ]]; then
    echo "ERROR: build output has no standard native application entry point; rebuild without --skip-build." >&2
    exit 1
fi
ICON_FILE="${SOURCE_APP}/Contents/Resources/AppIcon.icns"
if [[ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIconFile' "${SOURCE_APP}/Contents/Info.plist" 2>/dev/null || true)" != AppIcon.icns ||
      ! -f "${ICON_FILE}" || -L "${ICON_FILE}" ||
      "$(/usr/bin/head -c 4 "${ICON_FILE}" 2>/dev/null || true)" != icns ]]; then
    echo "ERROR: build output has no native AppIcon.icns; rebuild without --skip-build." >&2
    exit 1
fi
/usr/bin/codesign --verify --deep --strict "${SOURCE_APP}"
validate_target

STAGING_DIR="$(/usr/bin/mktemp -d "${APPLICATIONS_DIR}/.maximus-install.XXXXXX")"
trap '/bin/rm -rf "${STAGING_DIR}"' EXIT
/usr/bin/ditto "${SOURCE_APP}" "${STAGING_DIR}/Maximus.app"
/usr/bin/codesign --verify --deep --strict "${STAGING_DIR}/Maximus.app"
validate_target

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
if ! /usr/bin/codesign --verify --deep --strict "${TARGET_APP}"; then
    /bin/rm -rf "${TARGET_APP}"
    if [[ -d "${STAGING_DIR}/previous.app" ]]; then
        /bin/mv "${STAGING_DIR}/previous.app" "${TARGET_APP}"
    fi
    exit 1
fi
printf 'Installed native app: %s\n' "${TARGET_APP}"
printf 'Launch: open "%s"\n' "${TARGET_APP}"
printf '%s\n' 'After finishing active chats, Quit Completely and reopen to load the update.'
