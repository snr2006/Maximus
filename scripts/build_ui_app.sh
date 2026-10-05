#!/bin/bash
# Build a native Dock app for the existing, silent text IPC client.
# Run from anywhere with: bash /path/to/Maximus/scripts/build_ui_app.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
APP_PATH="${PROJECT_DIR}/MaximusUI.app"

chmod +x "${SCRIPT_DIR}/build_ui_app.sh"
if [[ "$(uname -s)" != Darwin || ! -x /usr/bin/osacompile ]]; then
    echo "ERROR: building MaximusUI requires macOS and /usr/bin/osacompile." >&2
    exit 1
fi
if [[ ! -f "${SCRIPT_DIR}/text_mode.py" ]]; then
    echo "ERROR: missing ${SCRIPT_DIR}/text_mode.py" >&2
    exit 1
fi

# Finder does not inherit the terminal's PATH. Save a working absolute interpreter.
if [[ -x "${PROJECT_DIR}/.venv/bin/python3" ]]; then
    UI_PYTHON="${PROJECT_DIR}/.venv/bin/python3"
else
    UI_PYTHON="$(command -v python3 || true)"
fi
if [[ -z "${UI_PYTHON}" || ! -x "${UI_PYTHON}" ]]; then
    echo "ERROR: install Python 3 before building MaximusUI." >&2
    exit 1
fi
UI_PYTHON="$("${UI_PYTHON}" -c 'import os, sys; print(os.path.abspath(sys.executable))')"

/usr/bin/osacompile -s -o "${APP_PATH}" <<'APPLESCRIPT'
property projectDirectory : ""
property pythonExecutable : ""
property requestDirectory : ""

on run
    -- A compiled stay-open app can persist properties when it exits.
    set requestDirectory to ""
    try
        my configure(POSIX path of (path to resource "project-path"), POSIX path of (path to resource "python-path"))
        my promptForCommand()
    on error errorMessage number errorNumber
        if errorNumber is not -128 then display notification errorMessage with title "Maximus"
        quit
    end try
end run

on configure(projectFile, pythonFile)
    set projectDirectory to read (POSIX file projectFile) as «class utf8»
    set pythonExecutable to read (POSIX file pythonFile) as «class utf8»
end configure

on reopen
    if requestDirectory is not "" then
        display notification "Your command is still running. I will notify you when it finishes." with title "Maximus"
        return
    end if
    run me
end reopen

on promptForCommand()
    activate
    set userInput to text returned of (display dialog "How can I assist you, Sire?" default answer "" with title "Maximus" buttons {"Cancel", "Send"} default button "Send" cancel button "Cancel")
    if not my startRequest(userInput) then quit
end promptForCommand

on containsText(userInput)
    set hasContent to false
    repeat with inputCharacter in characters of userInput
        if (contents of inputCharacter) is not in {space, tab, return, linefeed} then set hasContent to true
    end repeat
    return hasContent
end containsText

on startRequest(userInput)
    -- The IPC protocol accepts one line per request. Do not silently lose pasted lines.
    if not my containsText(userInput) then return false
    if userInput contains return or userInput contains linefeed then error "Please enter one command on a single line."
    if requestDirectory is not "" then error "A command is already running."

    set requestDirectory to do shell script "/usr/bin/mktemp -d -t com.maximus.ui"
    set clientCommand to "cd " & quoted form of projectDirectory & " && " & quoted form of pythonExecutable & " " & quoted form of (projectDirectory & "/scripts/text_mode.py") & " " & quoted form of userInput
    -- Only fixed shell syntax is executable. Both paths and input are quoted as data.
    -- Redirect every inherited stream so do shell script returns immediately.
    set workerCommand to "(" & clientCommand & ") > " & quoted form of (requestDirectory & "/output") & " 2> " & quoted form of (requestDirectory & "/error") & "; /usr/bin/printf '%s' \"$?\" > " & quoted form of (requestDirectory & "/done")
    do shell script "umask 077; /usr/bin/nohup /bin/sh -c " & quoted form of workerCommand & " </dev/null >/dev/null 2>&1 &"
    return true
end startRequest

on requestFinished()
    if requestDirectory is "" then return false
    -- The status file is written last, after stdout and stderr have closed.
    return (do shell script "if test -s " & quoted form of (requestDirectory & "/done") & "; then /usr/bin/printf yes; fi") is "yes"
end requestFinished

on collectOutput()
    set exitStatus to read (POSIX file (requestDirectory & "/done")) as «class utf8»
    set output to my readOutputFile(requestDirectory & "/output")
    if exitStatus is not "0" then
        set errorOutput to my readOutputFile(requestDirectory & "/error")
        if my containsText(errorOutput) then set output to errorOutput
        if not my containsText(output) then set output to "The text client failed (exit " & exitStatus & ")."
    else if not my containsText(output) then
        set output to "Maximus returned no text."
    end if
    my cleanRequest()
    return output
end collectOutput

on readOutputFile(filePath)
    try
        return read (POSIX file filePath) as «class utf8»
    on error errorMessage number errorNumber
        -- AppleScript raises EOF when reading an empty stdout/stderr file.
        if errorNumber is -39 then return ""
        error errorMessage number errorNumber
    end try
end readOutputFile

on idle
    try
        if my requestFinished() then
            set output to my collectOutput()
            display notification output with title "Maximus"
            quit
        end if
    on error errorMessage
        display notification errorMessage with title "Maximus"
        quit
    end try
    return 1
end idle

on cleanRequest()
    if requestDirectory is "" then return
    -- Remove only this request's three files, never a recursively selected directory.
    do shell script "/bin/rm -f " & quoted form of (requestDirectory & "/output") & " " & quoted form of (requestDirectory & "/error") & " " & quoted form of (requestDirectory & "/done") & "; /bin/rmdir " & quoted form of requestDirectory
    set requestDirectory to ""
end cleanRequest

on quit
    try
        my cleanRequest()
    end try
    continue quit
end quit
APPLESCRIPT

# Keep machine-specific paths in UTF-8 resources rather than interpolating code.
# The bundle can be moved to ~/Applications; rebuild if the project/Python moves.
printf '%s' "${PROJECT_DIR}" > "${APP_PATH}/Contents/Resources/project-path"
printf '%s' "${UI_PYTHON}" > "${APP_PATH}/Contents/Resources/python-path"
/usr/libexec/PlistBuddy -c 'Set :CFBundleIdentifier com.maximus.ui' "${APP_PATH}/Contents/Info.plist" 2>/dev/null ||
    /usr/libexec/PlistBuddy -c 'Add :CFBundleIdentifier string com.maximus.ui' "${APP_PATH}/Contents/Info.plist"
/usr/libexec/PlistBuddy -c 'Set :CFBundleName Maximus' "${APP_PATH}/Contents/Info.plist"
/usr/bin/plutil -lint "${APP_PATH}/Contents/Info.plist"
# osacompile signs its initial bundle; seal it again after adding our resources.
/usr/bin/codesign --force --sign - "${APP_PATH}"

printf '\nBuilt: %s\n' "${APP_PATH}"
printf '%s\n' 'Drag MaximusUI.app from Finder onto the Dock, then click it to send a command.'
printf '%s\n' 'The Maximus daemon must be running. Allow MaximusUI notifications in System Settings.'
