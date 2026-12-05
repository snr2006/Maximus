import configparser
import difflib
import json
import logging
import os
import plistlib
import re
import shutil
from utils import processes as subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, quote_plus, urljoin, urlparse
from utils.network import run_http, open_url as http_open


OSASCRIPT_TIMEOUT = 10
OPEN_TIMEOUT = 15
INSTALL_TIMEOUT = 900
WEB_QUERY_TIMEOUT = 12
MAX_WEB_TEXT_CHARS = 6000
MAX_YOUTUBE_HTML_BYTES = 5 * 1024 * 1024
MAX_STATUS_CHARS = 1500
QUIT_SETTLE_SECONDS = 1.5
FOCUS_TIMEOUT_SECONDS = 3.0
FOCUS_POLL_SECONDS = 0.1

MEDIA_ACTIONS = ("play", "pause", "next", "previous")
MEDIA_PLAYERS = ("Spotify", "Music")
MEDIA_PLATFORMS = ("youtube", "youtube music", "spotify", "apple music")


def normalize_media_platform(platform: str) -> str | None:
    if not isinstance(platform, str):
        return None
    key = re.sub(r"[\s_-]+", " ", platform.strip().casefold())
    return {"youtube": "youtube", "youtube music": "youtube music", "youtubemusic": "youtube music",
            "spotify": "spotify", "apple music": "apple music", "applemusic": "apple music"}.get(key)

CLOSE_MODES = ("app", "window", "tab")

# Browsers whose AppleScript dictionary can close the active tab.
SAFARI_TAB_SCRIPT = 'tell application "{app}" to close current tab of front window'
CHROMIUM_TAB_SCRIPT = 'tell application "{app}" to close active tab of front window'
BROWSER_TAB_SCRIPTS = {
    "Safari": SAFARI_TAB_SCRIPT,
    "Google Chrome": CHROMIUM_TAB_SCRIPT,
    "Brave Browser": CHROMIUM_TAB_SCRIPT,
    "Microsoft Edge": CHROMIUM_TAB_SCRIPT,
    "Vivaldi": CHROMIUM_TAB_SCRIPT,
    "Chromium": CHROMIUM_TAB_SCRIPT,
}

DEFAULT_BROWSER = "Google Chrome"
LOG = logging.getLogger("maximus.browser")
# This is an execution policy, not a preference inherited from macOS or the LLM.
SUPPORTED_BROWSERS = (DEFAULT_BROWSER,)
BROWSER_ALIASES = {
    "browser", "webbrowser", "chrome", "googlechrome", "safari",
    "safaritechnologypreview", "firefox", "mozillafirefox",
    "brave", "bravebrowser", "edge", "microsoftedge", "vivaldi", "chromium",
    "opera", "operagx", "arc", "zen", "zenbrowser",
}
NEW_TAB_SCRIPT = 'tell application "{app}" to make new tab at end of tabs of front window'
NEW_WINDOW_SCRIPT = 'tell application "{app}" to make new window'

# Closing the frontmost window would kill Maximus' own session when it is one of these,
# so window mode refuses unless the user names the app explicitly.
TERMINAL_HOSTS = {
    "Terminal",
    "iTerm2",
    "Cursor",
    "Code",
    "Electron",
    "Ghostty",
    "Warp",
    "WezTerm",
    "kitty",
    "Alacritty",
    "Hyper",
}

FRONTMOST_APP_SCRIPT = (
    'ObjC.import("AppKit"); '
    "$.NSWorkspace.sharedWorkspace.frontmostApplication.localizedName.js"
)

# NX_KEYTYPE_* codes for the hardware media keys.
MEDIA_KEY_CODES = {"play": 16, "pause": 16, "next": 17, "previous": 18}

PLAYER_COMMANDS = {
    "play": "play",
    "pause": "pause",
    "next": "next track",
    "previous": "previous track",
}

MEDIA_KEY_SCRIPT = """
ObjC.import('Cocoa');
function press(code) {
    for (const down of [true, false]) {
        const flags = down ? 0xa00 : 0xb00;
        const data1 = (code << 16) | ((down ? 0xa : 0xb) << 8);
        const event = $.NSEvent.otherEventWithTypeLocationModifierFlagsTimestampWindowNumberContextSubtypeData1Data2(
            14, $.NSMakePoint(0, 0), flags, 0, 0, null, 8, data1, -1
        );
        $.CGEventPost(0, event.CGEvent);
    }
}
press(%d);
"""

BREW_TOKEN_PATTERN = re.compile(r"^[a-z0-9][a-z0-9@._+-]*$")
# A scheme like "javascript:" or "https:", but not a "host:port" like "localhost:3000".
URL_SCHEME_PATTERN = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:(?!\d)")
EXTRA_BIN_DIRS = ("/opt/homebrew/bin", "/usr/local/bin")
OPEN_BINARY = "/usr/bin/open"
OSASCRIPT_BINARY = "/usr/bin/osascript"
MDFIND_BINARY = "/usr/bin/mdfind"

# These are deliberately product URLs rather than search shortcuts: the normal app name
# becomes a useful browser experience even when the native client is not installed.
KNOWN_WEB_APPS = {
    "discord": "https://discord.com/app",
    "facebook": "https://www.facebook.com",
    "gmail": "https://mail.google.com",
    "googlecalendar": "https://calendar.google.com",
    "googledocs": "https://docs.google.com",
    "googledrive": "https://drive.google.com",
    "instagram": "https://www.instagram.com",
    "linkedin": "https://www.linkedin.com",
    "messenger": "https://www.messenger.com",
    "netflix": "https://www.netflix.com",
    "notion": "https://www.notion.so",
    "nykaa": "https://www.nykaa.com",
    "slack": "https://app.slack.com/client",
    "spotify": "https://open.spotify.com",
    "steam": "https://store.steampowered.com",
    "teams": "https://teams.microsoft.com",
    "telegram": "https://web.telegram.org",
    "whatsapp": "https://web.whatsapp.com",
    "youtube": "https://www.youtube.com",
    "youtubemusic": "https://music.youtube.com",
}


def _mac_app_directories() -> tuple[str, ...]:
    return ("/Applications", "/System/Applications", "/System/Applications/Utilities",
            os.path.expanduser("~/Applications"), "/System/Library/CoreServices")


def _scan_mac_apps() -> dict[str, str]:
    installed_apps = {}
    for directory in _mac_app_directories():
        try:
            for item in sorted(os.listdir(directory)):
                if item.casefold().endswith(".app") and os.path.isdir(os.path.join(directory, item)):
                    clean_name = item[:-4]
                    installed_apps.setdefault(clean_name.casefold(), clean_name)
        except OSError:
            continue  # An unavailable directory must not stop the other lookups.
    return installed_apps


def resolve_mac_app(user_query: str) -> str:
    """Resolve actual installed bundle names afresh; never fuzzy-match a website."""
    if not isinstance(user_query, str) or not user_query.strip():
        return user_query
    query = user_query.strip()
    if query.casefold().endswith(".app"):
        query = query[:-4].strip()
    installed_apps = _scan_mac_apps()
    query_lower = query.casefold()
    if query_lower in installed_apps:
        return installed_apps[query_lower]
    aliases = {"camera": "Photo Booth", "settings": "System Settings",
               "code": "Visual Studio Code", "vscode": "Visual Studio Code"}
    if query_lower in aliases:
        return installed_apps.get(aliases[query_lower].casefold(), aliases[query_lower])
    # Brand-only web requests and URL/domain strings are not app misspellings.
    if (_normalise_web_app_name(query) in KNOWN_WEB_APPS or _website_app_query(query)):
        return user_query
    matches = difflib.get_close_matches(query_lower, installed_apps, n=1, cutoff=0.5)
    return installed_apps[matches[0]] if matches else user_query


def _website_app_query(query: str) -> bool:
    return bool(URL_SCHEME_PATTERN.match(query) or query.startswith("//")
                or re.search(r"\b(?:website|web\s*site|online portal)\b", query, re.I)
                or (not query.casefold().endswith(".app") and
                    re.match(r"^(?:[^\s/?#]+\.)+[a-z]{2,63}(?::\d+)?(?:[/?#]|$)", query, re.I)))


def app_launch_hint(request: str) -> tuple[str, str, bool] | None:
    """Disambiguate an explicit launch only; knowledge/media/research stay untouched."""
    match = re.match(r"(open|launch|go to|visit|browse)\s+(.+)$", request.strip(), re.I)
    if not match:
        return None
    target = match[2].strip()
    if len(target) > 1 and (target[0], target[-1]) in {('"', '"'), ("'", "'"), ('`', '`')}:
        target = target[1:-1].strip()
    # Existing path/file handling belongs to open_target, including .app paths.
    if target.startswith(("/", "~", "./", "../")) and not target.startswith("//"):
        return None
    try:
        if Path(target).exists():
            return None
    except (OSError, ValueError):
        pass
    if _website_app_query(target):
        target = re.sub(r"\s+(?:website|web\s*site|online portal)[.!?]*$", "", target, flags=re.I)
        return "website", target, False
    native = bool(match[1].casefold() == "launch" or
                  re.search(r"\s+(?:app|application|desktop(?: app| software)?)[.!?]*$", target, re.I))
    if native:
        target = re.sub(r"\s+(?:app|application|desktop(?: app| software)?)[.!?]*$", "", target, flags=re.I)
        return "native", target, True
    key = _normalise_web_app_name(target)
    if key in KNOWN_WEB_APPS:
        # Dual desktop/web products retain their existing native exact-match path.
        web_only = {"nykaa", "youtube", "youtubemusic", "gmail", "googlecalendar", "googledocs",
                    "googledrive", "facebook", "instagram", "linkedin", "netflix", "messenger"}
        if key not in web_only and target.casefold() in _scan_mac_apps():
            return "native", target, False
        return "website", target, False
    resolved = resolve_mac_app(target)
    if (key in BROWSER_ALIASES or key in {"camera", "settings", "code", "vscode"}
            or resolved != target or target.casefold().removesuffix(".app") in _scan_mac_apps()):
        return "native", target, False
    return None


def control_mac_system(action: str) -> str:
    """Supported environment controls only; preserve the permanent volume lock."""
    if not isinstance(action, str):
        return "Error: enter a supported system action."
    action = action.strip().casefold()
    if "volume" in action or action in {"mute", "unmute"}:
        return "Error: master-volume changes are disabled. Use the Mac's volume controls manually."
    scripts = {
        "dark_mode": 'tell application "System Events" to tell appearance preferences to set dark mode to true',
        "light_mode": 'tell application "System Events" to tell appearance preferences to set dark mode to false',
        "toggle_dark_mode": ('tell application "System Events"\n'
                             'tell appearance preferences to set dark mode to not (dark mode)\nend tell'),
        "sleep": 'tell application "System Events" to sleep',
    }
    if action not in scripts:
        return "Error: unsupported system action."
    try:
        result = _osascript(scripts[action])
    except OSError:
        return "Error: macOS system automation is unavailable."
    if result.returncode != 0:
        return "Error: macOS could not complete the system action. " + _clean_output(result)
    return {"dark_mode": "Success: Dark mode enabled.", "light_mode": "Success: Light mode enabled.",
            "toggle_dark_mode": "Success: Appearance mode toggled.", "sleep": "Success: Mac sleep requested."}[action]


def _osascript(script: str, language: str = "AppleScript") -> subprocess.CompletedProcess[str]:
    args = [OSASCRIPT_BINARY, "-l", language, "-e", script]
    try:
        return subprocess.run(
            args, capture_output=True, text=True, timeout=OSASCRIPT_TIMEOUT
        )
    except subprocess.TimeoutExpired:
        # Usually a blocked TCC prompt: macOS makes osascript wait instead of failing when
        # the terminal lacks Automation or Accessibility permission.
        return subprocess.CompletedProcess(
            args,
            returncode=124,
            stdout="",
            stderr=(
                f"osascript timed out after {OSASCRIPT_TIMEOUT}s. Grant your terminal app "
                "permission in System Settings > Privacy & Security > Automation "
                "(and Accessibility for keystrokes), then try again."
            ),
        )


def _find_binary(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for directory in EXTRA_BIN_DIRS:
        candidate = os.path.join(directory, name)
        if os.access(candidate, os.X_OK):
            return candidate
    return None


def _clean_output(result: subprocess.CompletedProcess[str]) -> str:
    output = "\n".join(part.strip() for part in (result.stdout, result.stderr) if part.strip())
    if len(output) > MAX_STATUS_CHARS:
        output = "...\n" + output[-MAX_STATUS_CHARS:]
    return output or "(no output)"


def _running_player() -> str | None:
    for player in MEDIA_PLAYERS:
        result = _osascript(f'application "{player}" is running')
        if result.stdout.strip() == "true":
            return player
    return None


def control_media(action: str) -> str:
    action = action.strip().lower()
    # Permanent preference: even a stale tool call must never change master volume.
    if action in ("volume_up", "volume_down"):
        return "Error: master-volume changes are disabled. Use the Mac's volume controls manually."
    if action not in MEDIA_ACTIONS:
        return f"Error: unknown media action '{action}'. Use one of: {', '.join(MEDIA_ACTIONS)}."

    player = _running_player()
    if player:
        result = _osascript(f'tell application "{player}" to {PLAYER_COMMANDS[action]}')
        if result.returncode != 0:
            return f"Error controlling {player}: {_clean_output(result)}"
        return f"Sent '{action}' to {player}."

    # No scriptable player running: send a hardware media key, which reaches whatever
    # is "Now Playing" (e.g. YouTube Music in a browser). Play and pause both toggle.
    result = _osascript(MEDIA_KEY_SCRIPT % MEDIA_KEY_CODES[action], language="JavaScript")
    if result.returncode != 0:
        return (
            f"Error sending media key: {_clean_output(result)}. "
            "The terminal app may need Accessibility permission "
            "(System Settings > Privacy & Security > Accessibility)."
        )
    toggle_note = " (play/pause toggle)" if action in ("play", "pause") else ""
    return f"Sent the '{action}' media key{toggle_note} to the current Now Playing app."


@dataclass(frozen=True)
class AudioDuckState:
    """The player paused for TTS. System volume is never captured or changed."""

    action: str
    player: str | None = None


def _player_state(player: str) -> str:
    result = _osascript(f'tell application "{player}" to get player state as string')
    if result.returncode != 0:
        return ""
    return result.stdout.strip().lower()


def _playing_media_player() -> str | None:
    """Spotify or Music if it is running *and* actually playing, else None."""
    for player in MEDIA_PLAYERS:
        if not _is_running(player):
            continue
        if _player_state(player) == "playing":
            return player
    return None


def duck_background_audio() -> AudioDuckState:
    """Pause actively playing Spotify/Music without touching master volume.

    Per user preference, TTS must never capture, reduce, or restore system volume.
    No playing supported player, or a failed pause, simply leaves audio alone.
    """
    player = _playing_media_player()
    if player:
        result = _osascript(f'tell application "{player}" to pause')
        if result.returncode == 0:
            return AudioDuckState(action="pause", player=player)

    return AudioDuckState(action="none")


def restore_background_audio(state: AudioDuckState | None) -> None:
    """Resume only the player we paused; ignore all other states, including volume."""
    if state is not None and state.action == "pause" and state.player in MEDIA_PLAYERS:
        _osascript(f'tell application "{state.player}" to play')


def _open_with_system(app_name: str) -> str | None:
    """Launch an application with LaunchServices, returning an error when it fails."""
    try:
        result = subprocess.run(
            [OPEN_BINARY, "-a", app_name], capture_output=True, text=True, timeout=OPEN_TIMEOUT, check=False
        )
    except subprocess.TimeoutExpired:
        return f"Error: opening '{app_name}' timed out."

    if result.returncode != 0:
        return (
            f"Error: couldn't open '{app_name}'. It may not be installed "
            f"(try install_or_update_app). Details: {_clean_output(result)}"
        )
    return None


def _find_local_application(app_name: str) -> Path | None:
    """Ask Spotlight for an exact application bundle after ``open -a`` misses.

    LaunchServices is normally the quickest and most complete local lookup. Spotlight
    covers applications that have not yet been registered with it, such as an app in a
    user-managed Applications directory. A failure to query Spotlight is intentionally
    treated as a miss; it must never prevent the web fallback from running.
    """
    escaped_name = app_name.replace("'", "\\'")
    query = (
        "kMDItemContentType == 'com.apple.application-bundle' "
        f"&& kMDItemDisplayName == '{escaped_name}'cd"
    )
    try:
        result = subprocess.run(
            [MDFIND_BINARY, query], capture_output=True, text=True, timeout=OPEN_TIMEOUT
        )
    except (OSError, subprocess.TimeoutExpired):
        return None

    if result.returncode != 0:
        return None
    for line in result.stdout.splitlines():
        candidate = Path(line.strip())
        if candidate.suffix.lower() == ".app":
            return candidate
    return None


def _open_application_bundle(path: Path) -> str | None:
    """Open a Spotlight-discovered application bundle without shell interpolation."""
    try:
        result = subprocess.run(
            [OPEN_BINARY, str(path)], capture_output=True, text=True, timeout=OPEN_TIMEOUT
        )
    except subprocess.TimeoutExpired:
        return f"Error: opening '{path}' timed out."
    if result.returncode != 0:
        return f"Error opening '{path}': {_clean_output(result)}"
    return None


def _web_url(url: str) -> tuple[str, str | None]:
    """Normalize names/domains into a safe, complete HTTP(S) Chrome address."""
    if not isinstance(url, str):
        return "", "Error: enter a website name or address."
    url = url.strip()
    if len(url) > 1 and (url[0], url[-1]) in {('"', '"'), ("'", "'"), ('`', '`'), ('<', '>')}:
        url = url[1:-1].strip()
    if not url:
        return url, "Error: no URL given."
    if any(ord(char) < 32 or ord(char) == 127 for char in url):
        return url, "Error: enter a valid website address."
    if url.startswith("//"):
        url = "https:" + url
    elif not URL_SCHEME_PATTERN.match(url):
        address = re.fullmatch(r"([^/?#]+)(.*)", url)
        if not address:
            return url, "Error: enter a website name or address."
        authority, tail = address.groups()
        mapped = KNOWN_WEB_APPS.get(re.sub(r"[^a-z0-9]+", "", authority.casefold()))
        if mapped and "." not in authority and ":" not in authority:
            base = urlparse(mapped)._replace(path="").geturl() if tail.startswith("/") else mapped
            url = base.rstrip("/") + tail
        else:
            if "." not in authority and ":" not in authority and authority != "localhost":
                if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,62}", authority):
                    return url, "Error: enter a website name or address."
                authority = "www." + authority + ".com"
            url = "https://" + authority + tail
    try:
        parsed = urlparse(url)
        host, port = parsed.hostname, parsed.port
        if parsed.scheme not in ("http", "https") or not host or parsed.username or parsed.password:
            raise ValueError("Invalid web address")
        if ":" in host:
            authority = "[" + host + "]"  # urlparse validates bracketed IPv6.
        else:
            host = host.rstrip(".").encode("idna").decode("ascii").lower()
            if len(host) > 253 or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                                      for part in host.split(".")):
                raise ValueError("Invalid hostname")
            authority = host
        if port is not None:
            if not port:
                raise ValueError("Invalid port")
            authority += f":{port}"
        # Keep existing escapes; encode spaces/quotes/backslashes before AppleScript.
        safe = "/%:@!$&'()*+,;=-._~"
        url = parsed._replace(netloc=authority, path=quote(parsed.path, safe=safe),
                              params=quote(parsed.params, safe=safe),
                              query=quote(parsed.query, safe=safe + "?"),
                              fragment=quote(parsed.fragment, safe=safe + "?")).geturl()
        url = re.sub(r"%(?![a-fA-F0-9]{2})", "%25", url)
    except (ValueError, UnicodeError):
        return url, "Error: enter a valid http(s) website address."
    return url, None


def _resolve_website(query: str) -> tuple[str, str | None]:
    """Use explicit domains/known brands, and search when a domain is unclear."""
    search_url = "https://www.google.com/search?q=" + quote(query, safe="")
    if query.startswith(("/", "~", "./", "../")) and not query.startswith("//"):
        return "", "Error: enter a website address or search terms, not a local path."
    explicit_url = bool(URL_SCHEME_PATTERN.match(query) or query.startswith("//"))
    if explicit_url:
        try:
            parsed = urlparse("https:" + query if query.startswith("//") else query)
            if parsed.scheme.lower() not in ("http", "https"):
                return "", "Error: enter an http(s) website address."
            # Never send embedded credentials to a search engine as fallback data.
            if parsed.username is not None or parsed.password is not None:
                return "", "Error: enter a website address without embedded credentials."
        except ValueError:
            return search_url, None

    brand = re.sub(r"\s+(?:website|site|homepage|portal)$", "", query, flags=re.I)
    brand_key = re.sub(r"[\s_-]+", "", brand.strip().casefold())
    if not explicit_url and brand_key in KNOWN_WEB_APPS:
        return KNOWN_WEB_APPS[brand_key], None

    # Validate domain/TLD syntax without guessing unknown brand suffixes or doing
    # a network lookup. _web_url also preserves valid paths/queries/IDNA escapes.
    try:
        candidate = query if explicit_url else "https://" + query
        parsed = urlparse("https:" + candidate if candidate.startswith("//") else candidate)
        if parsed.username is not None or parsed.password is not None:
            return "", "Error: enter a website address without embedded credentials."
        host = (parsed.hostname or "").rstrip(".").encode("idna").decode("ascii")
        domain = bool(re.fullmatch(
            r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
            r"(?:[a-z]{2,63}|xn--[a-z0-9-]{2,59})", host, re.I))
    except (ValueError, UnicodeError):
        return search_url, None
    local_address = bool(re.match(
        r"^(?:localhost|\d{1,3}(?:\.\d{1,3}){3})(?::\d+)?(?:[/?#]|$)", query, re.I))
    known_path = (not explicit_url and "/" in query
                  and query.split("/", 1)[0].casefold() in KNOWN_WEB_APPS)
    if explicit_url or domain or local_address or known_path:
        target, error = _web_url(query)
        if error:
            return search_url, None
        if domain:
            target = urlparse(target)._replace(scheme="https").geturl()
        return target, None
    return search_url, None


def _resolve_youtube_video_id(query: str) -> str | None:
    return run_http(lambda: _youtube_video_id(query), timeout=WEB_QUERY_TIMEOUT)


def _youtube_video_id(query: str) -> str | None:
    """Resolve search HTML in Python; no browser, page JavaScript, or audio."""
    encoded_query = urllib.parse.quote(query, safe="")
    url = f"https://www.youtube.com/results?search_query={encoded_query}"
    request = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en-US,en;q=0.9"},
    )
    with http_open(urllib.request.urlopen, request, timeout=WEB_QUERY_TIMEOUT) as response:
        source = response.read(MAX_YOUTUBE_HTML_BYTES + 1)
    if len(source) > MAX_YOUTUBE_HTML_BYTES:
        raise ValueError("YouTube search response exceeded its size limit")
    html = source.decode("utf-8", errors="replace")
    # Requested watch-link extraction; validate IDs before constructing a URL.
    video_ids = re.findall(r"watch\?v=(\S{11})", html)
    if video_ids:
        # The broad pattern also captures a prefix of an overlong malformed ID.
        # Enforce the alphabet and end boundary while preserving result order.
        video_ids = re.findall(r"watch\?v=([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])", html)
    if not video_ids:
        # Embedded result data can contain IDs without rendered watch links.
        video_ids = re.findall(r'"videoRenderer"\s*:\s*\{\s*"videoId"\s*:\s*"([A-Za-z0-9_-]{11})"', html)
    return video_ids[0] if video_ids else None


def play_youtube_media(query: str, platform: str = "youtube") -> str:
    """Resolve the first video before opening it directly in Google Chrome."""
    if not isinstance(query, str) or not query.strip() or any(ord(char) < 32 or ord(char) == 127 for char in query):
        return "Error: enter a valid song or video query."
    platform = normalize_media_platform(platform)
    if platform not in {"youtube", "youtube music"}:
        return "Error: choose YouTube or YouTube Music for video-ID playback."
    try:
        video_id = _resolve_youtube_video_id(query.strip())
        if video_id is None:
            return "Error: Could not find any YouTube videos for that request."
        host = "music.youtube.com" if platform == "youtube music" else "www.youtube.com"
        first_video_url = f"https://{host}/watch?v={video_id}"
        applescript = (
            'tell application "Google Chrome"\n'
            'activate\n'
            f'open location {_applescript_string(first_video_url)}\n'
            'end tell'
        )
        try:
            result = subprocess.run(
                [OSASCRIPT_BINARY, "-e", applescript], capture_output=True, text=True,
                timeout=OSASCRIPT_TIMEOUT, check=True,
            )
            accepted = result.returncode == 0
        except Exception:
            accepted = False
        if not accepted:
            # Daemon Automation restrictions must not reintroduce DOM injection
            # or a system-default browser. Launch the same direct video in Chrome.
            LOG.info("YouTube direct opening using Chrome LaunchServices fallback")
            result = subprocess.run(
                [OPEN_BINARY, "-a", DEFAULT_BROWSER, first_video_url], capture_output=True,
                text=True, timeout=OPEN_TIMEOUT, check=False,
            )
            accepted = result.returncode == 0
        if not accepted:
            return "Error: I couldn't open Google Chrome right now."
        LOG.info("YouTube direct-video playback request accepted")
        return "Success: Opened the first matching YouTube video directly in Google Chrome and requested playback."
    except Exception as failure:
        if isinstance(failure, urllib.error.HTTPError):
            failure.close()
        # Keep network/HTTP/parser/subprocess failures out of daemon crash paths
        # and avoid logging prompts, URLs, response bodies, or raw exception text.
        LOG.info("YouTube media request unavailable (%s)", type(failure).__name__)
        return "Error: I couldn't play YouTube media right now. Please try again."


def play_media(query: str, platform: str) -> str:
    """Named-content router; return structured evidence for a conversational reply."""
    selected = normalize_media_platform(platform)
    if not isinstance(query, str) or not query.strip() or any(ord(char) < 32 or ord(char) == 127 for char in query):
        return "Error: enter a valid song or video query."
    query = query.strip()
    if selected is None:
        return "Error: choose youtube, youtube music, spotify, or apple music."
    action = "playback_requested" if selected in {"youtube", "youtube music"} else "search_opened"
    try:
        if selected in {"youtube", "youtube music"}:
            detail = play_youtube_media(query, selected)
        else:
            encoded_query = urllib.parse.quote(query, safe="")
            if selected == "spotify":
                args = [OPEN_BINARY, f"spotify:search:{encoded_query}"]
            else:
                args = [OPEN_BINARY, "-a", "Music", f"music://music.apple.com/search?term={encoded_query}"]
            result = subprocess.run(args, capture_output=True, text=True, timeout=OPEN_TIMEOUT, check=False)
            detail = ("Success: Opened native media search." if result.returncode == 0
                      else "Error: The requested media app could not open that search.")
        status = "error" if detail.startswith("Error") else "success"
    except Exception as failure:
        LOG.info("Native media search unavailable (%s)", type(failure).__name__)
        status, detail = "error", "Error: The requested media app could not open that search."
    # No actual-playing claim: native URIs open searches, and direct watch URLs
    # request playback without proving that browser policy allowed audio to start.
    return json.dumps({"status": status, "action": action, "query": query,
                       "platform": selected, "detail": detail}, ensure_ascii=False)


def smart_open(query: str, intent: str) -> str:
    """Compatibility intent router: direct sites and backend-resolved YouTube media."""
    if intent not in ("music", "video", "website"):
        return "Error: choose music, video, or website intent."
    if not isinstance(query, str):
        return "Error: enter a search query or website address."
    query = query.strip()
    if len(query) > 1 and (query[0], query[-1]) in {('"', '"'), ("'", "'"), ('`', '`'), ('<', '>')}:
        query = query[1:-1].strip()
    if not query or any(ord(char) < 32 or ord(char) == 127 for char in query):
        return "Error: enter a valid search query or website address."

    if intent in ("music", "video"):
        return play_youtube_media(query)
    target, error = _resolve_website(query)
    if error:
        return error
    description = "Google search results" if target.startswith("https://www.google.com/search?") else target

    try:
        result = subprocess.run(
            ["/usr/bin/open", "-a", "Google Chrome", target], capture_output=True, text=True,
            timeout=OPEN_TIMEOUT, check=False,
        )
        if result.returncode == 0:
            LOG.info("Chrome smart-open request accepted (intent=%s)", intent)
            return f"Success: Opened {description} in Google Chrome."
        LOG.warning("Chrome LaunchServices open failed (code %s)", result.returncode)
    except (OSError, subprocess.TimeoutExpired) as failure:
        LOG.warning("Chrome LaunchServices unavailable (%s)", type(failure).__name__)
    return "Error: I couldn't open Google Chrome right now."


def open_url(url: str, intent: str = "website") -> str:
    """Tier-2 website/media entry point; old one-argument URL calls remain valid."""
    return smart_open(url, intent)


def _applescript_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


class _ChromePageText(HTMLParser):
    """Extract bounded text/links from Chrome's saved HTML without executing it."""

    VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
    SKIP_TAGS = {"script", "style", "noscript", "template", "svg"}

    def __init__(self, url: str):
        super().__init__(convert_charrefs=True)
        self.url = url
        self.stack: list[tuple[str, bool, bool]] = []
        self.text = ""
        self.main_text = ""
        self.title = ""
        self.links: list[dict[str, str]] = []
        self.main_links: list[dict[str, str]] = []
        self.active_link: dict[str, str] | None = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        skip = bool(self.stack and self.stack[-1][1]) or tag in self.SKIP_TAGS
        skip |= "hidden" in attributes or (attributes.get("aria-hidden") or "").lower() == "true"
        skip |= bool(re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", attributes.get("style") or "", re.I))
        main = tag == "main" or attributes.get("role") == "main" or bool(self.stack and self.stack[-1][2])
        if tag not in self.VOID_TAGS:
            self.stack.append((tag, skip, main))
        if tag == "a" and not skip and len(self.links) < 64:
            href = urljoin(self.url, attributes.get("href") or "")
            if href.startswith(("http://", "https://")) and len(href) <= 500:
                self.active_link = {"title": "", "url": href}
                self.links.append(self.active_link)
                if main:
                    self.main_links.append(self.active_link)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "a":
            self.active_link = None
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if self.stack and self.stack[-1][1]:
            return
        tags = {tag for tag, _, _ in self.stack}
        text = " ".join(data.split())
        if "title" in tags:
            self.title = (self.title + " " + text).strip()[:300]
        elif "head" not in tags and text:
            self.text = (self.text + " " + text).strip()[:MAX_WEB_TEXT_CHARS]
            if self.stack and self.stack[-1][2]:
                self.main_text = (self.main_text + " " + text).strip()[:MAX_WEB_TEXT_CHARS]
            if self.active_link is not None:
                self.active_link["title"] = (self.active_link["title"] + " " + text).strip()[:80]


def _saved_chrome_snapshot(window_id: str, tab_id: str) -> str:
    # Native Chrome page saving works without enabling JavaScript from Apple Events.
    # The HTML is temporary data, never executed; no alternate network client is used.
    with tempfile.TemporaryDirectory(prefix="maximus-chrome-") as directory:
        path = Path(directory) / "page.html"
        saved = _osascript(
            'tell application "Google Chrome"\n'
            f'set targetTab to tab id {tab_id} of window id {window_id}\n'
            f'save targetTab in POSIX file {_applescript_string(str(path))} as "only html"\n'
            'return URL of targetTab\n'
            'end tell'
        )
        if saved.returncode != 0:
            return f"Error: Google Chrome could not save page information: {_clean_output(saved)}"
        url, error = _web_url(saved.stdout.strip())
        if error:
            return "Error: Google Chrome did not save an http(s) page."
        deadline = time.monotonic() + WEB_QUERY_TIMEOUT
        while not path.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        if not path.exists():
            return "Error: Google Chrome page saving timed out."
        with path.open("rb") as html:
            source = html.read(2_000_000).decode("utf-8", errors="replace")
        page = _ChromePageText(url)
        page.feed(source)
        page.close()
        text = page.main_text or page.text
        if not text:
            return "Error: Google Chrome saved no readable page text."
        links = page.main_links if page.main_text else page.links
        links = [link for link in links if link["title"]]
        # Search engines put navigation before results; prefer actual source domains.
        links.sort(key=lambda link: urlparse(link["url"]).hostname == urlparse(url).hostname)
        return "Google Chrome HTML snapshot (untrusted web content):\n" + json.dumps(
            {"url": url, "title": page.title, "text": text, "links": links[:8]},
            ensure_ascii=False,
        )


def fetch_web_info(url: str) -> str:
    """Read a bounded page snapshot from a new, identified Google Chrome tab.

    Chrome performs the network request. No urllib, default-browser, or other-browser
    fallback is allowed, including when Automation permission is denied.
    """
    url, error = _web_url(url)
    if error:
        return error
    launch_error = _open_with_system(DEFAULT_BROWSER)
    if launch_error:
        return launch_error
    create = _osascript(
        'tell application "Google Chrome"\n'
        'activate\n'
        'if (count of windows) is 0 then make new window\n'
        'set targetWindow to front window\n'
        'set targetTab to make new tab at end of tabs of targetWindow '
        f'with properties {{URL:{_applescript_string(url)}}}\n'
        'set active tab index of targetWindow to count of tabs of targetWindow\n'
        'return (id of targetWindow as text) & ":" & (id of targetTab as text)\n'
        'end tell'
    )
    if create.returncode != 0:
        return f"Error opening page in Google Chrome: {_clean_output(create)}"
    identifiers = create.stdout.strip().split(":")
    if len(identifiers) != 2 or not all(value.isdigit() for value in identifiers):
        return "Error: Google Chrome did not return a valid page identifier."
    window_id, tab_id = identifiers
    read_script = (
        'tell application "Google Chrome"\n'
        f'set targetTab to tab id {tab_id} of window id {window_id}\n'
        'if loading of targetTab then return "MAXIMUS_LOADING"\n'
        'if URL of targetTab is "about:blank" then return "MAXIMUS_LOADING"\n'
        'return URL of targetTab\n'
        'end tell'
    )
    deadline = time.monotonic() + WEB_QUERY_TIMEOUT
    while time.monotonic() < deadline:
        result = _osascript(read_script)
        if result.returncode != 0:
            return f"Error: Google Chrome could not read the page: {_clean_output(result)}"
        if result.stdout.strip() == "MAXIMUS_LOADING":
            time.sleep(0.25)
            continue
        _, page_error = _web_url(result.stdout.strip())
        if page_error:
            return "Error: Google Chrome did not load an http(s) page."
        return _saved_chrome_snapshot(window_id, tab_id)
    return f"Error: Google Chrome page loading timed out after {WEB_QUERY_TIMEOUT}s."


def search_web(query: str) -> str:
    """Search through Chrome and return its saved HTML search results."""
    query = query.strip()
    if not query:
        return "Error: no search query given."
    return fetch_web_info("https://www.google.com/search?q=" + quote_plus(query))


# Opening one of these runs code or installs something (Terminal runs .command/.tool/.terminal files and bare
# executables; Installer, Java, System Settings and Automator take the others). An unconfirmed tool call may only
# display a document, folder or application, so these are refused and left for the user to open in Finder.
RUNNABLE_SUFFIXES = frozenset({
    ".command", ".tool", ".terminal", ".sh", ".bash", ".zsh", ".csh", ".tcsh", ".ksh", ".jar",
    ".pkg", ".mpkg", ".mobileconfig", ".prefpane", ".saver", ".workflow", ".fileloc", ".inetloc",
})


def _runnable_file(path: Path) -> bool:
    if not path.is_file():
        return False
    suffix = path.suffix.lower()
    return suffix in RUNNABLE_SUFFIXES or (not suffix and os.access(path, os.X_OK))


def _open_path(path: Path) -> str:
    """Open an existing file or folder without involving a shell."""
    suffix = path.suffix.lower()
    if _runnable_file(path):
        return (f"Error: '{path.name}' is a script, installer or other runnable file. Maximus does not run those; "
                "open it yourself in Finder if you trust it.")
    if path.is_file() and suffix in (".webloc", ".url"):
        try:
            if suffix == ".webloc":
                with path.open("rb") as shortcut:
                    url = plistlib.load(shortcut)["URL"]
            else:
                shortcut = configparser.ConfigParser(interpolation=None)
                shortcut.read(path, encoding="utf-8-sig")
                url = shortcut["InternetShortcut"]["URL"]
            return open_url(url)
        except (OSError, ValueError, KeyError, TypeError, configparser.Error) as error:
            return f"Error reading web shortcut '{path}': {error}"
    if suffix == ".app" and _is_browser_name(path.stem):
        return open_app(DEFAULT_BROWSER)
    args = [OPEN_BINARY, str(path)]
    if path.is_file() and suffix in (".html", ".htm", ".xhtml", ".mhtml", ".mht"):
        args = [OPEN_BINARY, "-a", DEFAULT_BROWSER, str(path)]
    try:
        result = subprocess.run(
            args, capture_output=True, text=True, timeout=OPEN_TIMEOUT
        )
    except subprocess.TimeoutExpired:
        return f"Error: opening '{path}' timed out."
    if result.returncode != 0:
        return f"Error opening '{path}': {_clean_output(result)}"
    kind = "folder" if path.is_dir() else "file"
    return f"Opened {kind}: {path}"


def _looks_like_path(target: str) -> bool:
    return target.startswith(("~", "/", "./", "../")) or "/" in target


def open_target(target: str) -> str:
    """Open an http(s) URL, existing local file/folder, or installed app by name.

    Path-looking missing targets are errors rather than being silently treated as an app;
    this prevents a typo such as ``~/Downlaods`` from launching an unrelated application.
    """
    target = target.strip()
    if not target:
        return "Error: no target given."

    if URL_SCHEME_PATTERN.match(target) or target.startswith("//"):
        return open_url(target)

    candidate = Path(target).expanduser()
    if candidate.exists():
        try:
            return _open_path(candidate.resolve())
        except OSError as error:
            return f"Error resolving '{target}': {error}"
    if _is_browser_name(target) or target.casefold().endswith(".app"):
        return open_app(target)
    authority = re.split(r"[/?#]", target, maxsplit=1)[0]
    if (not target.startswith(("~", "/", "./", "../"))
            and ("." in authority or re.search(r":\d+$", authority)
                 or (authority != target and _normalise_web_app_name(authority) in KNOWN_WEB_APPS))):
        return open_url(target)
    if _looks_like_path(target):
        return f"Error: file or folder not found: {candidate}"

    return open_app(target)


def _app_name_error(app_name: str) -> str | None:
    """AppleScript app names are interpolated into a quoted string, so reject the
    characters that could break out of it."""
    if not app_name:
        return "Error: no app name given."
    if any(char in app_name for char in '"\\\n\r'):
        return f"Error: '{app_name}' isn't a valid app name."
    return None


def _is_running(app_name: str) -> bool:
    # `is running` is answered by AppleScript itself, so it neither launches the app
    # nor needs Automation permission.
    return _osascript(f'application "{app_name}" is running').stdout.strip() == "true"


def _frontmost_app() -> str | None:
    result = _osascript(FRONTMOST_APP_SCRIPT, language="JavaScript")
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def _activation_error(app_name: str, result: subprocess.CompletedProcess[str]) -> str:
    details = _clean_output(result)
    permission_signals = (
        "not authorized",
        "not permitted",
        "not allowed",
        "automation",
        "accessibility",
        "permission",
        "system events",
        "-1743",
    )
    if result.returncode == 124 or any(signal in details.lower() for signal in permission_signals):
        return (
            f"Error: failed to activate {app_name} due to macOS Automation or "
            "Accessibility permissions. Grant the daemon/terminal permission in System "
            f"Settings > Privacy & Security > Automation. Details: {details}"
        )
    return f"Error: failed to activate {app_name}: {details}"


def _activate_and_verify(app_name: str) -> str | None:
    """Activate an app explicitly and prove it is the foreground application."""
    result = _osascript(f'tell application "{app_name}" to activate')
    if result.returncode != 0:
        return _activation_error(app_name, result)

    deadline = time.monotonic() + FOCUS_TIMEOUT_SECONDS
    last_frontmost: str | None = None
    while time.monotonic() < deadline:
        last_frontmost = _frontmost_app()
        if last_frontmost and last_frontmost.casefold() == app_name.casefold():
            return None
        time.sleep(FOCUS_POLL_SECONDS)

    if last_frontmost is None:
        return (
            f"Error: failed to confirm that {app_name} reached the foreground. macOS may "
            "be blocking app activation; check Automation and Accessibility permissions."
        )
    return (
        f"Error: failed to activate {app_name}; {last_frontmost} remained in the foreground."
    )


def _activate_with_open_fallback(app_name: str) -> str | None:
    """Focus an app, retrying LaunchServices + AppleScript once if focus fails."""
    first_error = _activate_and_verify(app_name)
    if first_error is None:
        return None

    # A background LaunchServices launch can finish after the first activation request.
    # Retry the exact open-then-activate sequence before reporting a failed focus.
    launch_error = _open_with_system(app_name)
    if launch_error is not None:
        return launch_error
    second_error = _activate_and_verify(app_name)
    return second_error or None


def _normalise_web_app_name(app_name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", app_name.casefold())


def _is_browser_name(app_name: str) -> bool:
    if app_name.casefold().endswith(".app"):
        app_name = app_name[:-4]
    return _normalise_web_app_name(app_name) in BROWSER_ALIASES


def _open_web_fallback(app_name: str, local_error: str) -> str:
    """Finish an app-open request in the browser after all local lookup paths miss."""
    url = KNOWN_WEB_APPS.get(_normalise_web_app_name(app_name))
    if url:
        result = open_url(url)
        if not result.startswith("Error:"):
            return f"Opened {app_name} in Google Chrome via its web service."
        return f"Error: local and mapped-web opening failed for '{app_name}'. {result}"

    search_url = "https://www.google.com/search?q=" + quote_plus(app_name)
    result = open_url(search_url)
    if not result.startswith("Error:"):
        return f"Opened a Google Chrome web search for {app_name}."
    return f"Error: local opening and web search failed for '{app_name}'. {local_error} {result}"


def open_mac_app(app_name: str) -> str:
    """Fuzzy-resolve local software without ever falling back to an online site."""
    if not isinstance(app_name, str):
        return "Error: enter a local application name."
    app_name = app_name.strip()
    error = _app_name_error(app_name)
    if error:
        return error
    if _website_app_query(app_name):
        return "Error: this is a website request; use open_url in Google Chrome."
    resolved_app = resolve_mac_app(app_name)
    if _is_browser_name(app_name) or _is_browser_name(resolved_app):
        resolved_app = DEFAULT_BROWSER
    # Keep LaunchServices, exact Spotlight lookup and foreground verification.
    try:
        result = open_app(resolved_app, local_only=True)
    except OSError:
        return "Error: local application automation is unavailable."
    prefix = "Opened and activated "
    if result.startswith(prefix):
        actual_name = result[len(prefix):].removesuffix(".")
        return f"Success: Opened {actual_name}."
    return result


def open_app(app_name: str, *, local_only: bool = False) -> str:
    """Open locally first, then transparently use a mapped site or web search.

    This is the terminal point for ordinary app requests: callers never need to decide
    whether a local miss should be retried in a browser.
    """
    app_name = app_name.strip()
    name_error = _app_name_error(app_name)
    if name_error:
        return name_error

    if _is_browser_name(app_name):
        launch_error = _open_with_system(DEFAULT_BROWSER)
        if launch_error:
            return launch_error
        focus_error = _activate_with_open_fallback(DEFAULT_BROWSER)
        return focus_error or f"Opened and activated {DEFAULT_BROWSER}."

    launch_error = _open_with_system(app_name)
    if launch_error is None:
        focus_error = _activate_with_open_fallback(app_name)
        if focus_error is None:
            return f"Opened and activated {app_name}."
        local_error = focus_error
    else:
        # `open -a` is the primary local lookup. If it misses, ask Spotlight before
        # considering the web. This also avoids treating a nonstandard app bundle as
        # unavailable merely because LaunchServices has not indexed it yet.
        bundle = _find_local_application(app_name)
        if bundle is not None:
            bundle_error = _open_application_bundle(bundle)
            if bundle_error is None:
                resolved_name = bundle.stem
                focus_error = _activate_and_verify(resolved_name)
                if focus_error is None:
                    return f"Opened and activated {resolved_name}."
                local_error = focus_error
            else:
                local_error = bundle_error
        else:
            local_error = launch_error

    return local_error if local_only else _open_web_fallback(app_name, local_error)


def _quit_app(target: str, force: bool) -> str:
    if not _is_running(target):
        return f"{target} isn't running, so there was nothing to quit."

    if force:
        result = subprocess.run(
            ["killall", target], capture_output=True, text=True, timeout=OPEN_TIMEOUT
        )
        if result.returncode != 0:
            return f"Error force quitting {target}: {_clean_output(result)}"
        return f"Force quit {target} (unsaved changes were discarded)."

    result = _osascript(f'tell application "{target}" to quit')
    if result.returncode != 0:
        return f"Error quitting {target}: {_clean_output(result)}"

    time.sleep(QUIT_SETTLE_SECONDS)
    if _is_running(target):
        return (
            f"Asked {target} to quit, but it's still running — it's probably showing a "
            "save or confirmation dialog. Ask me to force quit it to close it anyway."
        )
    return f"Quit {target}."


def _close_window(target: str) -> str:
    if target:
        if not _is_running(target):
            return f"{target} isn't running, so it has no windows to close."
        # Scriptable apps close their own window without needing Accessibility permission.
        result = _osascript(f'tell application "{target}" to close front window')
        if result.returncode == 0:
            return f"Closed the front window of {target}."
        activate = _osascript(f'tell application "{target}" to activate')
        if activate.returncode != 0:
            return f"Error bringing {target} to the front: {_clean_output(activate)}"
    else:
        target = _frontmost_app() or ""
        if not target:
            return "Error: couldn't tell which app is in front."
        if target in TERMINAL_HOSTS:
            return (
                f"Refusing to close the front window of {target}, which is running Maximus "
                "right now. Name the app whose window should close instead."
            )

    keystroke = _osascript(
        'tell application "System Events" to keystroke "w" using {command down}'
    )
    if keystroke.returncode != 0:
        message = f"Error closing the window of {target}: {_clean_output(keystroke)}"
        if "keystrokes" in keystroke.stderr:
            message += (
                "\nTo close windows of apps that aren't AppleScript-aware, add your "
                "terminal app to System Settings > Privacy & Security > Accessibility."
            )
        return message
    return f"Sent Command-W to {target} to close its front window."


def _close_tab(target: str) -> str:
    if target:
        match = next(
            (name for name in BROWSER_TAB_SCRIPTS if name.lower() == target.lower()), None
        )
        if match is None:
            return (
                f"Error: closing tabs isn't supported in '{target}'. Supported browsers: "
                f"{', '.join(BROWSER_TAB_SCRIPTS)}."
            )
        browser = match
        if not _is_running(browser):
            return f"{browser} isn't running."
    else:
        frontmost = _frontmost_app()
        if frontmost in BROWSER_TAB_SCRIPTS:
            browser = frontmost
        else:
            browser = next(
                (name for name in BROWSER_TAB_SCRIPTS if _is_running(name)), ""
            )
        if not browser:
            return (
                "No supported browser is running. Supported browsers: "
                f"{', '.join(BROWSER_TAB_SCRIPTS)}."
            )

    result = _osascript(BROWSER_TAB_SCRIPTS[browser].format(app=browser))
    if result.returncode != 0:
        return f"Error closing the active tab in {browser}: {_clean_output(result)}"
    return f"Closed the active tab in {browser}."


def open_new_tab(browser: str = DEFAULT_BROWSER) -> str:
    """Open a Chrome tab, overriding obsolete calls that named another browser."""
    browser = browser.strip() or DEFAULT_BROWSER

    name_error = _app_name_error(browser)
    if name_error:
        return name_error

    if not _is_browser_name(browser):
        return (
            f"Error: '{browser}' isn't a supported browser. Supported: "
            f"{', '.join(SUPPORTED_BROWSERS)}."
        )
    browser = DEFAULT_BROWSER

    if not _is_running(browser):
        launched = open_app(browser)
        if launched.startswith("Error"):
            return launched
        return f"Opened {browser} with a new window."

    # Scripting the browser directly is more reliable than Command-T, which lands on
    # whichever app happens to be frontmost, and it needs no Accessibility permission.
    result = _osascript(NEW_TAB_SCRIPT.format(app=browser))
    if result.returncode != 0:
        # Most likely no window is open, so there are no tabs to append to.
        window = _osascript(NEW_WINDOW_SCRIPT.format(app=browser))
        if window.returncode == 0:
            focus_error = _activate_with_open_fallback(browser)
            if focus_error is not None:
                return focus_error
            return f"Opened a new {browser} window."

        return f"Error opening a new tab in Google Chrome: {_clean_output(window)}"

    focus_error = _activate_with_open_fallback(browser)
    if focus_error is not None:
        return focus_error
    return f"New tab opened in {browser}."


def close_app_or_window(target: str = "", mode: str = "app", force: bool = False) -> str:
    mode = mode.strip().lower()
    target = target.strip()

    if mode not in CLOSE_MODES:
        return f"Error: unknown mode '{mode}'. Use one of: {', '.join(CLOSE_MODES)}."

    if target:
        name_error = _app_name_error(target)
        if name_error:
            return name_error
    elif mode == "app":
        return "Error: name the app to quit."

    if mode == "app":
        return _quit_app(target, force)
    if mode == "window":
        return _close_window(target)
    return _close_tab(target)


def _run_package_command(args: list[str]) -> tuple[bool, str]:
    env = {**os.environ, "NONINTERACTIVE": "1", "HOMEBREW_NO_ENV_HINTS": "1"}
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=INSTALL_TIMEOUT,
            stdin=subprocess.DEVNULL,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return False, f"timed out after {INSTALL_TIMEOUT}s"
    return result.returncode == 0, _clean_output(result)


def _brew_install_or_update(brew: str, app_name: str, action: str) -> tuple[bool, str]:
    token = app_name.strip().lower().replace(" ", "-")
    if action == "update" and token == "all":
        ok, output = _run_package_command([brew, "upgrade", "--cask"])
        return ok, f"brew upgrade --cask: {output}"

    if not BREW_TOKEN_PATTERN.match(token):
        return False, f"Homebrew cask token '{app_name}' is invalid"

    # Search records the attempted discovery tier for diagnostics; info is the
    # authoritative exact-match check before an install command is allowed.
    _, matches = _run_package_command([brew, "search", "--casks", token])
    ok, info = _run_package_command([brew, "info", "--cask", token])
    if not ok:
        return False, (
            f"no Homebrew cask named '{token}' "
            f"(search results: {matches}; info: {info})"
        )

    command = ["upgrade" if action == "update" else "install", "--cask", token]
    ok, output = _run_package_command([brew, *command])
    return ok, f"brew {' '.join(command)}: {output}"


def _mas_find_app_id(mas: str, app_name: str) -> str | None:
    if app_name.isdigit():
        return app_name

    ok, output = _run_package_command([mas, "search", app_name])
    if not ok:
        return None
    for line in output.splitlines():
        match = re.match(r"^\s*(\d+)\s+(.+?)\s+\(", line)
        if match and match.group(2).strip().lower() == app_name.lower():
            return match.group(1)
    return None


def _mas_install_or_update(mas: str, app_name: str, action: str) -> tuple[bool, str]:
    if action == "update" and app_name.strip().lower() == "all":
        ok, output = _run_package_command([mas, "upgrade"])
        return ok, f"mas upgrade: {output}"

    app_id = _mas_find_app_id(mas, app_name.strip())
    if app_id is None:
        return False, f"no exact Mac App Store match for '{app_name}'"

    command = ["upgrade" if action == "update" else "install", app_id]
    ok, output = _run_package_command([mas, *command])
    return ok, f"mas {' '.join(command)}: {output}"


def _verify_web_macos_installer(app_name: str) -> tuple[bool, str]:
    """Perform a bounded web check for a direct macOS installer without executing it.

    Downloading and running arbitrary DMGs/PKGs would turn a search result into an
    unreviewed remote-code execution path. This tier only verifies that such a package
    appears discoverable; the browser can then be used for the user-reviewed download.
    """
    query = quote_plus(f"{app_name} macOS download DMG PKG")
    search_url = f"https://www.google.com/search?q={query}"
    result = fetch_web_info(search_url)
    if result.startswith("Error:"):
        return False, result
    body = result.casefold()

    # Do not search for phrases already present in ``query``: a search engine echoing
    # the query is not evidence that an installer exists.
    installer_markers = (".dmg", ".pkg", "download for mac", "mac installer", "macintosh installer")
    if any(marker in body for marker in installer_markers):
        return True, f"potential macOS DMG/PKG download located via {search_url}"
    return False, "no direct macOS DMG/PKG download was found in the web package query"


def install_or_update_app(app_name: str, source: str = "auto", action: str = "install") -> str:
    source = source.strip().lower()
    action = action.strip().lower()

    if not app_name.strip():
        return "Error: no app name given."
    if source not in ("auto", "brew", "mas"):
        return f"Error: unknown source '{source}'. Use 'auto', 'brew', or 'mas'."
    if action not in ("install", "update"):
        return f"Error: unknown action '{action}'. Use 'install' or 'update'."

    # ``source`` remains accepted for backward compatibility, but auto-recovery is
    # intentionally exhaustive even when a caller expressed a preference. A source is
    # a first-choice hint, never permission to stop before the other safe tiers run.
    del source
    app_name = app_name.strip()
    diagnostics: list[str] = []
    brew = _find_binary("brew")
    mas = _find_binary("mas")

    if brew:
        ok, detail = _brew_install_or_update(brew, app_name, action)
        if ok:
            return f"Success: {detail}"
        diagnostics.append(f"Homebrew: {detail}")
    else:
        diagnostics.append("Homebrew: brew is not installed")

    if mas:
        ok, detail = _mas_install_or_update(mas, app_name, action)
        if ok:
            return f"Success: {detail}"
        diagnostics.append(f"Mac App Store: {detail}")
    else:
        diagnostics.append("Mac App Store: mas is not installed")

    # Updating every installed app has no individual downloadable package to verify.
    # It has still exhausted the only applicable package-manager tiers.
    if action == "update" and app_name.casefold() == "all":
        return "Error: exhausted Homebrew and Mac App Store update checks. " + "; ".join(diagnostics)

    found_on_web, web_detail = _verify_web_macos_installer(app_name)
    if found_on_web:
        return (
            f"Web package check found a potential direct macOS installer for {app_name}. "
            f"{web_detail}. It was not downloaded or executed automatically."
        )

    # Keep this final diagnostic stable: the LLM can accurately tell the user that every
    # automated installation route was exhausted, without exposing intermediate failures.
    return (
        "Error: Exhausted Homebrew, Mac App Store, and web package checks. "
        f"{app_name} is not available for automated CLI installation."
    )
