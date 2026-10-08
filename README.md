# MAXIMUS

A local, private AI assistant for macOS, created by **Snehith Reddy**.
Maximus chats through a local LLM (Ollama),
remembers conversations in SQLite, and can call tools to inspect your Mac, run safe
terminal commands, control media playback, open apps and websites, close apps,
windows and browser tabs, and install or update apps. Open **Maximus.app from
Applications** for its floating native chat, macOS window controls and Dock icon.
Use **Cmd + Option + M** to summon/hide it; conversations and tools remain silent.
The browser interface at `127.0.0.1:8000` is optional. Optional voice mode listens for spoken wake and sleep phrases with local speech-to-text. Maximus
unloads the model so your RAM goes back to you — either when you leave it idle or when you tell it to stand down.

Maximus uses a neutral, concise and factual persona, without honorifics or character
roleplay. New feature scripts load inside the daemon without resetting active LLM
context; each successful integration immediately updates the project architecture record.

## Maximus identity

Maximus knows **Snehith Reddy created and built this assistant**. `core/identity.py`
defines that authoritative application identity independently of chat history and the
editable personal fact bank. Every LLM request includes it. Direct questions such as
**“who created you?”**, **“who built Maximus?”**, and **“who are you?”** use reliable local
answers, including when Ollama is offline. The screenshot's correction,
**“no i created you snehith reddy?”**, is also recognized.

The identity survives new chats, chat deletion, personal-memory deletion, and daemon
restarts because it is part of the application. Prior incorrect Anthropic replies remain
in historical chats, but cannot override the configured identity in new answers. Maximus
distinguishes its creator from its configured `qwen2.5:14b` language-model backend, served
locally by Ollama. Web and terminal identity replies stay silent.

```bash
.venv/bin/python -m unittest tests.test_identity
```

## Requirements

- macOS (Apple Silicon recommended, 16 GB RAM for `qwen2.5:14b`)
- Python 3.10+ (the CLI uses the standard library; the web UI needs the packages below)
- [Ollama](https://ollama.com):

```bash
brew install ollama
brew services start ollama
ollama pull qwen2.5:14b
```

Optional:
- [Homebrew](https://brew.sh) — for installing/updating apps as Homebrew casks.
- `brew install mas` — for installing/updating Mac App Store apps (you must be signed in
  to the App Store).

For the local web UI and hot-reload watcher:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-web.txt
```

For optional voice mode (`--voice`), also install:

```bash
brew install portaudio          # pyaudio needs this C library
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

That venv is about 1.2 GB (it pulls in mlx and torch) and shouldn't be committed.
The standalone text CLI needs no Python packages. The web UI uses the smaller
`requirements-web.txt` set; voice packages are optional for the silent daemon.

## GitHub source backup

Private repository: [snr2006/Maximus](https://github.com/snr2006/Maximus).
The local `main` branch tracks `origin/main`.

```bash
gh repo clone snr2006/Maximus
cd Maximus
```

The Git repository contains source code, tests, UI assets, requirements, and project
documentation. `.gitignore` keeps conversation/fact databases and backups (`data/`),
logs, virtual environments, secret files, generated LaunchAgents/Dock apps, editor
settings, and local chat screenshots on this Mac. GitHub provides a source-code backup;
it does not back up personal conversations or installed Ollama models.

After cloning on another Mac, create `.venv` and install `requirements-web.txt` using
the commands above, install/pull Ollama's configured model, and run
`bash scripts/install_autostart.sh`. The installer regenerates service paths for the
new checkout. Build the optional Dock launcher with `bash scripts/build_ui_app.sh`.
Maximus creates fresh local memory databases on first startup.

For later source updates, review `git status`, commit the intended changes, and
push to the private repository. Keep personal databases and credentials excluded.

```bash
git status
git add <intended source files>
git commit -m "Describe the source changes"
git push origin main
```

## Run

Open **Applications → Maximus**, or run:

```bash
open "/Applications/Maximus.app"
```

Maximus appears in the Dock with its own icon. Click the Dock icon or choose
**Maximus → Show Maximus** to bring its window forward. **Cmd + Option + M** also
summons it; pressing the shortcut while it is focused hides it. Browser access is optional.

After **Quit Completely**, double-click **Maximus on your Desktop** to reopen the native
app and restore its stopped Maximus services. This shortcut remains available when the
app and global hotkey are no longer running. It points to the installed app,
opens no browser or Terminal window, and keeps working after the app is reinstalled
at the same Applications path. To recreate it:

```bash
bash scripts/install_desktop_shortcut.sh
```

For terminal mode, from this directory (`Maximus/`):

```bash
python3 -m app.main              # text mode (standard library only)
.venv/bin/python -m app.main --voice   # voice mode
```

Or start the silent daemon and web UI automatically at login — see
[Auto-start (background daemon) mode](#auto-start-background-daemon-mode).

Built-in commands: `help`, `time`, `date`, `clear`, `exit`, and direct identity/creator
questions. Other requests go to the LLM.

Examples:

```
You > how is my system doing?
You > how long has my mac been up?
You > list the files in ~/Desktop
You > skip this song / pause the music
You > open Google Chrome
You > search the internet for Python documentation
You > play some lofi on youtube music
You > close this tab
You > quit Chrome
You > install visual-studio-code
You > update all my apps
```

Local tasks work without Wi-Fi. Refused Ollama connections trigger a bounded, silent
auto-revive and one retry; unavailable web tools return a friendly local alternative.

## Native desktop assistant

Maximus has a native **1000 × 800** resizable floating macOS chat window with the
standard red, yellow and green title-bar controls, a custom **M** application icon,
and Dock access. Its sessions, theme, 800px chat column and strict Incognito controls
match the web interface. **pywebview alone owns the main-thread Cocoa event loop**;
there is no rumps or pystray runtime. FastAPI and the permission-aware pynput hotkey
supervisor run in background daemon threads. FastAPI binds `127.0.0.1:8001`, leaving
the web LaunchAgent's independent port 8000 available. Both interfaces share the
existing saved DB and Unix IPC; an already verified server can be reused.

The red close control and header hide button **hide** the window. The WebKit page,
active requests and private RAM context remain alive. Yellow minimizes; green uses
the normal native window behavior. The window remains above other apps when shown.
Click its Dock icon or use **Maximus → Show Maximus** to restore a hidden window.

The native application menu contains **Show Maximus**, **Restart Daemon**, and
**Quit Completely**. Restart leaves the chat page intact. Complete quit (also Cmd+Q)
unloads the exact Maximus assistant/web KeepAlive jobs, stops the hotkey and closes
the client. Installed plists and shared Ollama remain intact. Reopening restores
verified silent jobs if they are unloaded; existing loaded jobs are left untouched.
Desktop controls never manually unlink the Unix socket.

**Global shortcut:** Cmd + Option + M. Allow **Maximus** in System Settings → Privacy &
Security → **Accessibility** and **Input Monitoring**. The listener starts automatically
after permission is granted; Dock and menu access work without these permissions.
The shortcut is listen-only: no keys are suppressed, injected or logged. It retains
only modifier state and the physical M key, handling Option+M's “µ” translation.
Cocoa work is dispatched to the main thread with asynchronous input focus. Hiding
or summoning does not reload the page or restart the daemon.

Install the desktop dependencies and run from source:

```bash
cd /Applications/MAXIMUS/Maximus
.venv/bin/python -m pip install -r requirements-desktop.txt
.venv/bin/python -m app.desktop
```

Rebuild and install the native client, then launch it:

```bash
bash scripts/install_desktop_app.sh
open "/Applications/Maximus.app"
```

The installed app is **`/Applications/Maximus.app`**. The installer verifies the bundle
signature before replacing an earlier native client and refuses an unrelated app with
the same name. Use `bash scripts/install_desktop_app.sh "$HOME/Applications"` for a
user-only Applications directory that already exists. The installer rebuilds current source
by default; `--skip-build` installs an already verified native-controls bundle. Before
signing, the build sets `LSUIElement=false` and `CFBundleIconFile=AppIcon.icns` in its
standard `Contents/Info.plist`. A code-drawn icon is resized into all ten macOS iconset
sizes with `sips` and compiled using `iconutil` into `Contents/Resources/AppIcon.icns`.
The app renders the local UI inside its own Cocoa/WebKit window; the internal loopback
address is an implementation detail, and startup never opens Chrome or Safari. The
external-link bridge uses `run_js` directly, retaining the strict CSP without `unsafe-eval`.
The installed 1.2.0 client passes signature/resource and launch checks. All 303 Python
regressions and nine frontend checks pass; native HTTP-to-Unix Incognito verification
leaves saved row counts unchanged. Lifecycle, hotkey, recovery and OS/media behavior
are tested with mocks or guarded fake executables, without audio or system controls.
Native controls are configured in Cocoa's synchronous pre-show hook. A narrow
pywebview delegate extension preserves restoration behavior and handles Dock reopen
and complete quit without introducing another GUI loop.

`Maximus.app` bundles its Python, Cocoa/WebKit dependencies, and local HTML/CSS/JS.
The client can run without activating `.venv`; the installed background assistant,
local Ollama model, and Google Chrome for internet tools remain required. The build
contains no conversations, credentials, model weights, or runtime logs. Private DB/log
files remain in the existing installation. The app is ad-hoc signed for local use;
distribution signing/notarization is not included. `pynput` supplies the background
Darwin chord listener. The older `MaximusUI.app` Dock
notification launcher remains available.

The signed native executable changes its working directory to the validated project
root before launching workers or the GUI. The packaged client defaults to
`/Applications/MAXIMUS/Maximus` for mutable files.
For an installation in another directory, set `MAXIMUS_PROJECT_ROOT` when launching
its executable. Reinstall the LaunchAgents from that checkout as usual. An occupied
port belonging to a different server is rejected; `--port <number>` selects another
IPv4 loopback port. `--port 8000` attaches to the existing web service when it is running;
the separate default 8001 is recommended to avoid startup/LaunchAgent port races.
Headless packaging checks can run without opening a window:

```bash
dist/Maximus.app/Contents/MacOS/Maximus --self-test
.venv/bin/python -m unittest tests.test_desktop tests.test_desktop_hotkey tests.test_desktop_services tests.test_desktop_packaging
```

Desktop theme and saved-session selection persist in the native WebKit profile.
Incognito content stays in page RAM and follows the unchanged amnesia rules below.
Clicked external HTTP links open explicitly in Chrome. Native media launches and
the three-tier tool router continue through the daemon's existing execution paths.

## Google Chrome browser lock

**Google Chrome is Maximus's exclusive browser for all website, search, and online
information tasks**, across web chat, terminal text, and optional voice mode.
Requests follow three intent tiers, enforced by both the prompt and the shared assistant:

1. **Local knowledge:** general questions, coding, stable facts, and advice use the local
   model without browser tools.
2. **Direct launch/media:** explicit websites use `open_url`; named songs/videos use
   `play_media(query, platform)` with the platform the user requested (default YouTube).
   Known brands open their mapped sites: `nykaa` opens
   `https://www.nykaa.com`, and `steam` opens `https://store.steampowered.com`.
   Domains open directly with HTTPS. Ambiguous portals such as `exams mlrit`, unknown
   brands, and malformed HTTP addresses fall back to an encoded Google search.
3. **Research/site reading:** explicit internet searches, heavy research, live/current
   data, and website reading use `search_web` or `fetch_web_info` with fresh page data.

Existing system-status, shell, native-app/file, closing, installation, and memory tools
remain available. Bare play/resume/pause/next/previous uses the existing current-player
controls; a named song/video uses the media launcher. `smart_open(query, intent)` remains
compatible with existing callers; `open_url` now also accepts optional music/video intent.
No domain is guessed for an unknown brand.
Spaces, Unicode, and special characters are URL-encoded once. Domain validation is
syntactic; it does not claim the domain exists. Explicit local HTTP URLs remain usable.

The website opener executes `/usr/bin/open -a "Google Chrome" <target>` with a bounded
timeout and checked return status, avoiding Apple-event permission prompts for opening.
`open_url` defaults to website intent for existing one-argument calls. Page reading uses
Chrome's existing native HTML snapshot mechanism. Accepted intent/status and low-level diagnostics stay
in service logs without URLs or prompts. A success reply requires an accepted open
request; an unavailable Chrome returns a short failure message. YouTube and YouTube Music
use `play_youtube_media(query, platform)`: Python's `urllib.request` fetches YouTube search HTML,
and regex extracts the first valid 11-character video ID from watch links, with an
embedded video-result-data fallback. Fetching has a 12-second timeout and 5 MiB response
limit; the response is closed before launching Chrome. This narrowly scoped media lookup
is the approved exception to Chrome-based online fetching; research/page-reading tools
still use Chrome.
IDs must end after exactly 11 allowed characters; malformed longer IDs are skipped
while preserving the order of valid results.

The backend opens `https://www.youtube.com/watch?v=<resolved ID>` for YouTube or
`https://music.youtube.com/watch?v=<resolved ID>` for YouTube Music using Chrome
activate/open-location AppleScript with a checked return status and timeout. Daemon
Automation denial uses the same direct URL through explicit Chrome LaunchServices.
There is no DOM injection, search-result clicking, two-second delay, or dependency on
**Allow JavaScript from Apple Events**. No-results, network/parser errors, and failed
launches return concise failures without crashing the daemon or exposing raw diagnostics.
Accepted openings return a direct-video playback-request receipt; browser autoplay
policy, consent/age gates, unavailable videos, or future HTML changes can still prevent
playback. Regex extraction cannot guarantee 100% reliability or confirm audible playback.
Maximus does not change Chrome/macOS permissions automatically.

`play_media` requires both a content `query` and a `platform`: `youtube`, `youtube music`,
`spotify`, or `apple music`. Explicit platform requests take priority over model guesses
and saved preferences; only unspecified requests default to YouTube. Spotify opens
`spotify:search:<encoded query>` in the native app. Apple Music opens
`music://music.apple.com/search?term=<encoded query>` explicitly in Music. These native
routes open search results; they do not automatically select a track or prove playback.
The appropriate app/account must be available. Unsupported platforms and launch failures
produce friendly failures without changing platforms or crashing the daemon.
The system prompt and tool registry enforce the same rule. Saved Safari preferences,
older browser arguments, and requests to launch another browser are redirected to Chrome.
No fallback launches another browser. Maximus does not change the Mac's default browser.

`search_web(query)` searches Google in Chrome; `fetch_web_info(url)` opens its own Chrome
tab and reads a bounded HTML snapshot using Chrome's native **save as only HTML** command.
The snapshot includes page text and up to eight source links, preferring main content.
Temporary HTML is removed after parsing, and scripts/styles are ignored. This works
without enabling **Allow JavaScript from Apple Events**. Pages with only dynamic content,
PDFs, consent screens, or blocked downloads may not provide readable HTML. A saved HTML
snapshot does not include every change made by page JavaScript after loading.

Web shortcuts (`.webloc`/`.url`) and local HTML files also open through Chrome. Ordinary
local documents/folders still use their native apps. Existing tabs in other browsers
can still be closed. `utils/tools.py` holds the registry; this project has no `tools/`
directory. The Ollama API remains a local IPv4 loopback HTTP connection.

Regression checks (mocked browser/audio calls):

```bash
.venv/bin/python -m unittest tests.test_chrome_browser
.venv/bin/python -m unittest tests.test_intent_tiers tests.test_safe_autoplay tests.test_smart_router
.venv/bin/python -m tests.test_mac_automation
```

## Optional browser chat and shared session memory (Phase 16)

Use **Applications → Maximus** for the desktop application. For optional browser access,
run `bash scripts/install_autostart.sh`, then open [Maximus Local Chat](http://127.0.0.1:8000).
The assistant and web services are installed on this Mac; the existing Ollama service
is also running, with `qwen2.5:14b` generation verified through the silent socket.
The dark, responsive UI has **New chat**, session selection and per-chat deletion,
scrollable history, markdown, syntax-highlighted code blocks, and **Copy code** buttons.
Enter sends; Shift + Enter inserts a newline; Cmd/Ctrl + K creates a chat. Mobile screens
have a collapsible sidebar. Titles come from each chat's first message, and recent
activity moves the chat to the top. Your selected session survives a page refresh.

The main chat column, conversation, message list, and composer share an **800px maximum width**,
centered in the available space, with readable **16px** body/input/textarea text and native macOS typography. Frosted
sidebar/header/input surfaces, soft message shadows, tactile buttons, and brief message
entrances give the interface subtle depth. Reduced-motion preferences disable animation.
All five chat layers use `max-width: 800px !important`, `width: 100% !important`, and
`margin: 0 auto !important` so ordinary component rules cannot stretch them.
The page fills a fixed, non-scrolling viewport; only the conversation/sidebar scroll.
The viewport meta sets `initial-scale=1.0`, `maximum-scale=1.0`, and `user-scalable=no`,
with automatic text-size adjustment disabled. Mobile dynamic viewport height caps the
layout to keep its input visible. Browsers may retain manual page zoom or accessibility
zoom overrides; the viewport tag does not change those browser settings.

Use **Theme: Dark / Light** in the sidebar to switch between the deep dark palette and
an airy light palette, including syntax highlighting. The choice is saved locally as
`maximus.theme` and applied by a small local script before CSS loads, preventing a theme
flash on refresh. Dark is the default. This preference stores no conversation content.
Theme changes also synchronize between open Maximus tabs. Refresh your browser tab
after HTML/CSS/JS updates; these frontend assets do not require a service restart.
On mobile, the collapsed sidebar stays out of the keyboard tab order; opening it moves
focus into its controls, and Escape returns focus to the menu button.

Web requests send newline-framed JSON to `/tmp/maximus.sock`:

```json
{"command": "time", "modality": "text", "session_id": "<active session ID>"}
```

The daemon owns generation and persistence. Every web request bypasses TTS, including
built-in commands and fallback responses. Text requests cannot enable the speech pipeline.
The installed daemon also sets `MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`, and `MAXIMUS_DUCK=0`:
no microphone capture, speech output, startup cue, or idle voice alert. Optional manual
voice runs remain available through `--voice` outside this silent deployment.

SQLite `data/maximus_memory.db` now holds `sessions` (`session_id`, `title`, `created_at`,
`updated_at`) and `messages` (`id`, `session_id`, `role`, `content`, `timestamp`, `modality`).
Foreign keys cascade deletions. LLM history is limited to six messages **from the active
session**. The separate durable fact bank is still shared across sessions; deleting a
chat does not delete saved facts. Legacy history was migrated once, preserving all 297
messages and timestamps in **Previous conversations**. Old rows have no modality metadata
and are labelled `text`. Unscoped terminal/voice requests use **Terminal & voice**.
A pre-migration backup is retained in `data/backups/`; deleting chats does not erase it.

`utils/memory.py` provides `create_session`, `get_all_sessions`, `get_session_messages`,
`add_message`, and `delete_session`. `memory/db.py` retains the old helper API for callers.
The existing Dock client still works; target a web session from the terminal with:

```bash
.venv/bin/python3 scripts/text_mode.py --session <session-id> "time"
```

All UI assets, markdown rendering, and highlighting are local; there are no CDN requests.
The server binds only to `127.0.0.1:8000`, checks Host and Origin, and requires a page token
for API access. Raw HTML in markdown is disabled. The UI shows daemon/reload failures
without retrying commands automatically, because a command may already have run.
After a web service restart, refresh the page to obtain its new token.

### Incognito Mode

Turn on **Incognito Mode** in the sidebar to start a separate temporary chat. Its
messages stay in the page's RAM; no session, prompt, response, title, or timestamp is
written to SQLite or browser storage. **Strict amnesia:** Maximus does not retrieve
saved conversations or personal facts. Saved chats are hidden and unused while the
switch is on; delayed saved-history loads cannot replace the private view. **New chat** while
Incognito is active clears the temporary conversation and starts another private chat.
Turning the switch off, refreshing, or closing the page clears it. Turning it off restores
the selected saved chat and normal SQLite history/storage; temporary messages are never
copied into that chat. Late replies to a cleared temporary chat are discarded.

Each private request includes `incognito: true`, an `incognito-<UUID>` session ID, and
bounded RAM history. The daemon uses up to six messages with a 12,000-character limit
on prior context, so an assistant restart does not lose the open page's context.
A web server restart requires a refresh, which clears the private conversation.
Personal fact recall and saving are disabled during Incognito chats. Creator identity
and the Chrome-only browser policy still apply. Files or browser history produced by
explicit tool actions follow those tools' normal behavior.

Normal requests explicitly send `incognito: false` (also the backend default). Incognito
requests skip SQLite retrieval and storage helpers altogether; only the current page's
temporary history is passed to the model. Native/system/browser/media tools retain their
normal execution paths in both modes. Frontend race regressions can be run with
`node tests/test_incognito_frontend.js` using Node.js, without npm packages.

### Offline-First routing and Ollama auto-revive

Local inference, app launches, system/shell controls, current-player controls, files,
and local feature tools do not depend on internet connectivity. Requested internet
searches, site reading/opening, named online media and installations use a numeric-IP
TCP check with a 1.5-second limit; offline requests get a friendly local-alternative
reply. The probe runs only for permitted online tools, once per request. Existing
intent and Incognito guards run first. Legacy app openers try their native launch
without a probe; an online fallback is gated separately. Ordinary local files and
HTML stay available offline, while internet shortcuts follow the web gate. Local
tools retain their existing handlers.

If the initial local Ollama connection is refused, Maximus attempts one silent server
launch bound to IPv4 loopback, waits two cancellable seconds and retries once. A process
and cooldown guard prevent launch storms. It never replays partial streams or executed
actions, and does not revive during idle model unload. If recovery fails, it returns the
requested clean service-unavailable status instead of raw connection errors. Other
model errors also produce a clean UI response. Core generated replies remain neutral.

Recovery tests mock server spawning and connectivity; they do not stop Ollama, switch
Wi-Fi, launch media or produce audio. Physical Wi-Fi switching is not part of the
automated acceptance checks. The numeric-IP probe is a bounded connectivity signal,
not a guarantee that a particular internet service is reachable.

### Network and sleep recovery

Use the explicit `127.0.0.1` address above; the web server accepts that Host only.
Ollama requests use `http://127.0.0.1:11434/api/chat` and bypass system proxies, avoiding
DNS/proxy changes during network transitions. Interrupted or incomplete generation
returns an offline error and releases generation state for the next request.

The daemon removes owned dead socket files and retries binding `/tmp/maximus.sock`.
An ownership lock prevents another daemon from unlinking a live listener. Unexpected
accept failures and a removed socket pathname reopen the listener instead of ending
the serving thread. An unrelated replacement file is preserved. Web/desktop requests
reach the daemon through this user-only Unix socket, independently of Wi-Fi, DNS,
or system proxies; the existing path is retained for CLI/Dock compatibility. Requests
are not replayed automatically, since a tool may already have executed.

For a manual web server (stop the installed web job first to free port 8000):

```bash
.venv/bin/python3 -m app.web_ui
```

## In-process feature hot reload (Phase 17)

The daemon automatically watches **`features/*.py`** for additions, edits, atomic
editor saves and deletions. `scripts/dev_watch.py` uses watchdog's portable polling
observer, a **0.3-second** save debounce and a **one-second** digest recovery scan.
Without watchdog, the same lightweight digest scan works using the standard library.
No feature change runs `launchctl`, cancels generation, unloads Ollama or restarts a
service. The former `com.maximus.dev-watch` restart job is retired by the installer.

Each feature exports a `FEATURE` dictionary and a synchronous handler. For example:

```python
# features/greeting.py

def greet(name):
    return f"Hello, {name}."

FEATURE = {
    "name": "greet",
    "description": "Return a neutral greeting for the supplied name.",
    "parameters": {
        "type": "object",
        "properties": {"name": {"type": "string"}},
        "required": ["name"],
        "additionalProperties": False,
    },
    "handler": greet,
    "scope": "local",
    "incognito_safe": True,
}
```

Save the file and ask Maximus to use the capability. An explicit
`Use greet with name Alex` request requires a fresh feature-tool result before answering.
The included `text_stats` feature counts supplied characters, words and lines locally. Handlers may return text or a
JSON-serializable value. These are trusted local Python scripts: imports must define
capabilities without starting tasks, changing core globals or reading personal data.
See [the feature contract](features/README.md) for scopes and privacy declarations.

Modules load into fresh, isolated globals. Schema/import errors keep the last working
version; deleted modules disappear from future requests. Each LLM request pins its
schema and handler snapshot across every tool round, so an in-flight request can finish
on its original version. Conversation history, private RAM context, cancellation flags
and model state are untouched. Existing built-in tools cannot be replaced by a feature.
Tier-1 requests exclude browser features; direct launches and research require their
respective scopes. Incognito excludes features by default and always excludes personal
memory features, even if the model invents a call.

Before publishing every successful add, update or removal, the manager atomically
updates the **Live feature architecture** section of `docs/PROJECT_STATE.md` with the
active modules, tool names, scopes, privacy declarations and source hashes. If that
write fails, the old registry stays active and the next scan retries. Feature metadata,
tool output and saved messages cannot override the neutral core persona or identity.

Hot reload applies to self-contained, top-level feature scripts. Core daemon, shared
helper and web-server changes still require explicit maintenance reloads. HTML/CSS/JS
changes need a browser refresh. Rebuild and reopen the bundled native client after
changes to its desktop/web/UI source; daemon feature changes need no client rebuild.
Installing this framework into an older running daemon requires an initial maintenance
reload; subsequent feature integrations happen in place. It is active on this Mac:
live add/update/invalid-save/delete checks retained the daemon PID and socket, kept an
active request on its old version, and gave the next request the new handler while
preserving private RAM context. SQLite counts did not change. All **178** Python
regressions and **nine** frontend checks pass, with zero audio/TTS output.

Silent regression checks (media, speech and GUI actions are mocked):

```bash
.venv/bin/pip install -r requirements-dev.txt
MAXIMUS_SILENT=1 MAXIMUS_TTS=0 MAXIMUS_DUCK=0 .venv/bin/python -m unittest discover -s tests -q
node --test tests/test_incognito_frontend.js
```

## Log rotation (Phase 12)

Python owns the rotating daemon and web logs: `logs/maximus_daemon.log` and
`logs/com.maximus.web.err.log`. In-process feature watcher diagnostics use the daemon
handler. `logs/com.maximus.dev-watch.err.log` is retained as a historical log of the
retired watcher service.
Active logs rotate at **10 MiB (10,485,760 bytes)** and keeps **three backups** (`.1`–`.3`).
Logging, Python prints, and tracebacks share the same rotating handler. Chat transcripts
are disabled in the silent deployment; Incognito replies are also excluded if optional
conversation logging is enabled.

The shared `RotatingFileHandler` opens logs lazily and uses a user-only `.lock` sidecar
to coordinate overlapping restarts. It reopens the current log if another writer rotated
it. A busy or temporarily inaccessible file does not block service startup or chat:
up to **64 records** wait in RAM and retry on the next log event; older queued records
are dropped if the queue fills. Rotation/write errors never recurse through stderr or
append past a failed rollover. Active logs and backups remain user-only (`0600`).

LaunchAgent stdout/stderr point to `/dev/null` so launchd cannot keep writing to an old
file after rotation. Old `.out.log` files are historical and no longer receive output.
After changing the logging configuration or wrappers, run
`bash scripts/install_autostart.sh` to regenerate and reload both service agents.

## Dock app — native text mode (Phase 13)

Build the native macOS app once, from this directory:

```bash
bash scripts/build_ui_app.sh
```

The script marks itself executable and compiles `MaximusUI.app` directly into the
project root with macOS `osacompile`. In Finder, drag **MaximusUI.app** onto the
application side of the Dock. Click it to open the native **Maximus** dialog:
**“How can I help?”** Enter a single-line command and choose **Send**.
The dialog closes, `scripts/text_mode.py` runs in the background, and its final reply
appears as a native **Maximus** notification. No terminal window opens and text replies
are silent. Cancel or a blank entry closes the app without submitting a command.

The existing Maximus daemon must be running; see
[Auto-start (background daemon) mode](#auto-start-background-daemon-mode).
The Dock app connects to its `/tmp/maximus.sock` endpoint, including while the microphone
is muted. Connection failures appear as notifications. While a request is running,
clicking the Dock icon again reports that it is still processing; after completion,
click again to send another command.

Allow notifications for **MaximusUI / Maximus** in **System Settings → Notifications**
if macOS prompts or no banner appears. Focus settings can suppress banners, and macOS
may shorten long responses. The app uses the existing Python installation (preferring
`.venv/bin/python3`) and requires no additional packages. You may move the app bundle
to `~/Applications`; it retains the project and Python paths captured at build time.
Rebuild and replace the Dock shortcut if you move the project or its Python installation.

For verification, `python3 -m unittest tests.test_ui_app` compiles a temporary app and
tests its background worker against an isolated socket without opening dialogs or
contacting the live daemon. Native dialog and notification delivery still require a
manual desktop check; the development session lacked Computer Use permission.

## How it works

```
app/main.py              CLI / silent daemon / optional voice, state and idle optimizer
app/web_ui.py            Loopback FastAPI + Jinja2 session chat and local markdown renderer
app/desktop.py           Main-thread framed Cocoa chat window, background loopback web server
app/desktop_hotkey.py    Listen-only background hotkey and retained native-window lifecycle
app/desktop_services.py  Silent LaunchAgent restoration, restart and complete quit workers
ui/templates/chat.html   Responsive dark web interface
ui/static/              Local browser JS/CSS assets
core/assistant.py        MaximusAssistant: commands → LLM + tool-calling loop → SQLite
core/commands.py         Built-in commands
models/llm.py            SYSTEM_PROMPT, streaming query_ollama(), unload_model()
utils/tools.py           Tool schemas (AVAILABLE_TOOLS), system tools, execute_tool_call()
utils/mac_automation.py  Dynamic app scanner, native/system tools, media, URLs and installation
voice/stt.py             Mic capture, Whisper STT, fuzzy wake/sleep matching
utils/memory.py          Session CRUD, isolated history, and legacy migration
memory/db.py             SQLite connection and backwards-compatible memory API
utils/ipc.py             Silent text-command socket for the running daemon
core/persona.py          Neutral persona and conservative final-reply address cleanup
utils/features.py        Versioned imports, pinned tool snapshots and atomic state records
features/                Hot-loaded feature scripts with FEATURE manifests
scripts/                 Silent daemon/web LaunchAgent wrappers and installers
scripts/dev_watch.py     In-process feature watcher; no service restarts
scripts/text_mode.py     Text IPC client used by the Dock app
scripts/build_ui_app.sh  Native AppleScript app compiler (macOS only)
scripts/build_desktop_app.sh  Signed PyInstaller native chat client and standard plist
scripts/generate_desktop_icon.py  Original PNG drawing, sips/iconutil native ICNS builder
scripts/install_desktop_app.sh  Guarded native app rebuild/install with rollback
scripts/install_desktop_shortcut.sh  Persistent Desktop shortcut to installed app
dist/Maximus.app/        Generated standalone chat client; private files stay outside
MaximusUI.app/           Generated Dock launcher; rebuild when project paths change
tests/test_triggers.py   Fuzzy matching corpus
tests/test_ui_app.py     Compiled Dock app + isolated IPC integration checks
logs/                    Daemon logs (created on first daemon run)
docs/PROJECT_STATE.md    Project save state and roadmap
```

**Tool-calling loop:** each user message is saved, then sent to Ollama with the recent
history (at most **6 saved messages from the selected session**) and the tool schemas. System instructions,
relevant persistent facts, and the current request's tool calls/results are retained
across tool rounds; the SQLite history itself is not deleted or trimmed. Chat requests
use `num_ctx: 4096` and `temperature: 0.1` for both routing and final replies.
If the model replies with `tool_calls`, Maximus runs each
one via `execute_tool_call()`, appends the results as `{"role": "tool", ...}` messages,
and asks the model again (up to 5 rounds). Replies are buffered before delivery, including
optional voice: tool-call preambles cannot announce actions before execution. An explicit
action request or recognizable completion claim without a current-turn action result
gets one tool-invocation retry, then a truthful failure if no action was confirmed.
Prior messages and unrelated tool receipts cannot satisfy this check. A research request
requires a search/reading result, and a named-media request requires its launch tool;
opening a local app cannot confirm named-song playback. Browser schemas are filtered by
the current intent tier, and unadvertised browser calls are blocked at dispatch. Native
tools retain their existing implementations and availability. Genuine
questions for missing targets are allowed. Every tool batch gets another generation pass,
including a final pass without tools after the fifth batch. The final model reply is
preserved when it agrees with execution evidence; raw JSON, `Success:`/`Error:` receipts,
wrong-platform claims, and unverified playback claims are replaced with natural wording.
An empty, whitespace-only, or `(no response)` final reply after successful execution uses
`Done. I've taken care of that.` Failed or unconfirmed actions keep a truthful
friendly failure instead. A model disconnect after execution retains a natural confirmation
of the actual launch/search. Verified
replies are then saved and delivered through the usual saved/Incognito pipeline.

### Universal Dynamic App Scanner

Use **“open visual studio”**, **“open camera”**, **“open settings”**, or
**“launch Discord”** for local desktop software. `open_mac_app(app_name)` scans actual
`.app` directories on every request: `/Applications`, `/System/Applications`, its
Utilities folder, `~/Applications`, and CoreServices for Finder. It checks exact names,
then camera/settings/code/vscode aliases, then installed-app fuzzy matches (cutoff 0.5).
It sees new/removed apps immediately; no catalog cache or large app-name map is maintained.
Inaccessible directories and ordinary files named `.app` are skipped.

The opener uses explicit `/usr/bin/open -a`, exact Spotlight fallback and existing
foreground checks. It returns a truthful error when a desktop app cannot be launched,
without replacing it with a website. Existing `open_app` and `open_target` APIs remain
compatible; files and folders keep their original path handling. Browser names always
force Google Chrome, including fuzzy matches.

Use **“open nykaa”**, **“open youtube”**, or **“open Steam website”** for online sites:
these use `open_url` in Chrome and are excluded from app fuzzy matching. Explicit
**launch/app/desktop** wording selects software; **website/URL** wording selects the
web even if its desktop client is installed. Installed dual desktop/web products retain
native exact matching when opened by name. The assistant corrects app/site tool mix-ups
before execution. Knowledge stays Tier 1; internet research and site reading stay Tier 3.
Named songs and videos continue through the existing platform-aware `play_media` tool.

`control_mac_system(action)` handles explicitly requested `dark_mode`, `light_mode`,
`toggle_dark_mode`, and `sleep` with fixed AppleScript. Mac sleep is separate from
Maximus standby. The tool is advertised and accepted only for an explicit current
request; tutorials and saved context cannot trigger it, and the current request controls
the action even if the model supplies a different argument. Automation/permission errors
stay nonfatal. **System-volume changes remain disabled**, including invented volume/mute calls; use macOS volume controls.
No appearance, sleep, media or audio action was executed during verification.

Checks: **197 Python regressions**, **nine frontend privacy checks**, standalone
mocked automation, and compile-only verification of the four system scripts pass.
Nine real Ollama routing checks also pass with every tool action intercepted. The
silent daemon was restarted, and the live web-to-Unix Incognito check stored no data.
The native window, Unix IPC, Incognito amnesia, hot reload, neutral persona, YouTube
backend and rotating logs remain intact. No dependency or database migration is required.

### Tools

| Tool | What it does |
|------|--------------|
| `get_system_status` | CPU usage, RAM usage, battery state (via `top`, `sysctl`, `pmset`) |
| `run_shell_command` | Runs an allowlisted, read-only command without a shell |
| `control_media` | `play`, `pause`, `next`, `previous`; master-volume actions are disabled |
| `play_media` | Named content with required query/platform; direct YouTube/YouTube Music links or native Spotify/Music searches |
| `smart_open` | Compatibility router for direct sites and backend-resolved YouTube watch links |
| `open_target` | Opens an app/local path/URL; every web/browser path uses Chrome |
| `open_mac_app` | Live installed-app exact/alias/fuzzy resolution; native-only launch with no website fallback |
| `control_mac_system` | Explicit dark/light/toggle appearance or Mac sleep; system volume remains disabled |
| `open_app` | Launches a local app; browser names and web fallbacks exclusively use Chrome |
| `open_url` | Tier-2 websites; legacy optional music/video intent remains compatible |
| `open_new_tab` | Opens a blank Google Chrome tab |
| `search_web` | Tier-3 Google research through Chrome with a bounded HTML snapshot |
| `fetch_web_info` | Tier-3 page text/source links from its own Google Chrome tab |
| `remember_fact` | Saves an important user fact in the shared memory bank |
| `recall_facts` | Retrieves relevant saved facts |
| `close_app_or_window` | Quits an app, closes a window, or closes the active browser tab |
| `install_or_update_app` | Installs/updates apps via `brew --cask` or `mas` |

**`run_shell_command`** only allows: `cal`, `date`, `df`, `hostname`, `ls`, `pwd`,
`sw_vers`, `uname`, `uptime`, `whoami`. Commands are split with `shlex` and run without
a shell, so pipes, `;`, and redirects are not interpreted. Output is capped at 4000
characters with a 10-second timeout. To allow more commands, edit `SAFE_COMMANDS` in
`utils/tools.py`.

**`control_media`**: if Spotify or Apple Music is running, it's controlled directly over
AppleScript. Otherwise Maximus sends a hardware media key, which reaches whatever is
"Now Playing" (e.g. YouTube Music in a browser); there, play and pause both toggle.
Media keys may require Accessibility permission for your terminal app (System Settings →
Privacy & Security → Accessibility). Master-volume modification is hard-disabled;
use the MacBook's volume controls manually.

**`open_url`** rejects anything that isn't `http`/`https` (e.g. `file:`, `javascript:`).
Known brands use explicit mappings; unknown names are Google searches (`example` →
Google results), and public domains get `https://`. Malformed HTTP addresses fall back
to Google; invalid schemes, local paths, and embedded credentials remain rejected.
Website intent uses the same explicit Chrome LaunchServices invocation as `smart_open`;
music/video intent uses the backend video resolver described above.
Invalid URL schemes and credentials are rejected before any browser command executes.

**`open_new_tab(browser="Google Chrome")`** opens an empty Chrome tab and activates
Chrome. Older calls naming Safari or another recognized browser are forced to Chrome;
the current schema permits only Google Chrome. It uses Chrome's native `make new tab`
or `make new window` commands. A permission failure returns an error. Use `open_url`
when you want a specific page.

**`close_app_or_window(target, mode="app", force=False)`**:
- `mode="app"` asks the app to quit over AppleScript, then checks whether it actually
  did. If it's still running (usually an unsaved-changes dialog), Maximus says so rather
  than killing it. `force=True` uses `killall`, which discards unsaved work, and the
  model is told to use it only when you explicitly ask to force quit.
- `mode="window"` closes the front window: `close front window` for AppleScript-aware
  apps, otherwise Command-W via System Events (needs Accessibility permission). With no
  `target` it acts on the frontmost app, but **refuses when that's a terminal or editor**
  (see `TERMINAL_HOSTS`) so Maximus can't close the window it's running in. Name the app
  to override.
- `mode="tab"` closes the active tab in Safari, Google Chrome, Brave Browser, Microsoft
  Edge, Vivaldi, or Chromium. With no `target` it uses the frontmost browser, or the
  first running one.
- App names containing quotes, backslashes, or newlines are rejected, since the name is
  interpolated into an AppleScript string.

## Voice mode and the wake/sleep state machine

`AssistantState` (in `app/main.py`) is either `STANDBY` or `ACTIVE`. Text mode starts
`ACTIVE`; voice mode starts in `STANDBY` and only listens for wake phrases.

```
STANDBY  --(activation phrase heard)-->  ACTIVE   "Ready to help."
ACTIVE   --(ordinary speech)---------->  sent to the LLM
ACTIVE   --(sleep phrase)------------->  "Entering background standby.",
                                         unloads the model, returns to STANDBY —
                                         the wake-word listener stays alive
any     --(hard mute phrase)---------->  "Microphone completely disabled.",
                                         unloads the model, stops microphone capture —
                                         the daemon and Dock text commands stay available
```

### Sleep vs hard mute

A **sleep** phrase (`stand down maximus`, `cease operations`, `take a break maximus`,
`enter standby mode`, …) puts Maximus into **standby**: generation is cancelled, he
speaks **"Entering background standby."**, the ~9 GB model is flushed, and the
state drops to `STANDBY`. The process stays alive, so a wake phrase brings him back.

**Hard mute** disables microphone capture. Phrases like `maximus mute`, `kill microphone`,
`go deaf maximus`, or `cut the mic` speak **"Microphone completely disabled."**,
wait until that line has been said, unload the model, and stop the microphone listener.
The daemon stays alive for silent text commands. Submit **`enable microphone`** through
the Dock app to restart listening in standby, or use the text client:

```bash
./scripts/text_mode.py "enable microphone"
```

Typed input follows the same rules. `exit` still ends the interactive REPL without
needing a mute phrase.

`deep_sleep()` still calls `clear_cancellation()` on the way back up — a sleep leaves
the cancel flag set, and without clearing it the next reply would be killed before its
first chunk.

While `ACTIVE`, transcripts that are pure punctuation or shorter than three letters are
dropped instead of being sent to the LLM — short room noise otherwise transcribes as `!`
or `...` and earns a full reply. Real short commands like `yes`, `stop`, and `play` pass.

`voice/stt.py` captures microphone audio with `pyaudio` at 16 kHz and transcribes each
utterance locally with `mlx-whisper` (`mlx-community/whisper-small.en-mlx` by default).
A simple energy gate, calibrated against room noise at startup, decides when you're
speaking and waits for **0.48 s of silence** (16 audio frames, reduced from 0.8 s in
Phase 14) before transcribing. Further speech resets that timer, keeping short pauses
within the utterance. Audio is passed to Whisper as a numpy array, so **ffmpeg is not
required**. Real-world endpoint timing still depends on room noise and speaking pace.

Phase 10 upgraded the checkpoint from `whisper-base.en-mlx` to `whisper-small.en-mlx`
so wake phrases survive Whisper more often. `small.en` is the default on this 16 GB
Mac because it still leaves room for `qwen2.5:14b` when Maximus is `ACTIVE`. Override
it without editing code:

```bash
MAXIMUS_WHISPER_REPO=mlx-community/whisper-medium.en-mlx .venv/bin/python -m app.main --voice
.venv/bin/python -m app.main --voice --whisper-repo mlx-community/whisper-medium.en-mlx
```

The listener runs on its own thread and keeps listening while the LLM generates, so you
can interrupt a reply in progress. Ordinary speech goes onto a queue for the main thread;
only the trigger callbacks run on the listener thread.

### Fuzzy trigger matching

Whisper mishears things, and people trail off, so triggers are never compared with `==`.
`phrase_score()` in `voice/stt.py` scores a transcript against each phrase from 0 to 1
using the standard library's `difflib` (no extra packages), and anything at or above
`MATCH_THRESHOLD` (0.65) fires. The score is the best of:

- **Word coverage** — the fraction of the phrase's words present in the transcript, where
  each word matches exactly, by prefix (`max` → `maximus`, `onli` → `online`), or by
  `SequenceMatcher` ratio ≥ 0.80 (`maximum` → `maximus`). Adjacent transcript words are
  also joined before comparing, so `max emus` still matches `maximus`.
- **Best window ratio** — character similarity over sliding word windows, so a phrase
  buried in a longer sentence still scores well.

Three rules keep false positives away, all found by testing:

- **Anchor word.** If a phrase contains "maximus", the transcript must contain something
  matching "maximus", or the score is 0. Without this, "please stand down from the
  podium" triggers a shutdown.
- **Coverage gate.** Below 60% word coverage the character score is ignored, because
  "maximus" alone is 0.74 similar to "halt maximus" and would otherwise shut Maximus down.
- **Precision gate.** When a phrase is only partly present, it must also account for at
  least half the words actually spoken. Coverage asks "how much of the trigger is here?";
  precision asks "how much of what was said is the trigger?" A command is mostly trigger
  ("down maximus" → 1.0), while "what does maximus mean in latin" is mostly other words
  (0.33) — and that sentence covers two thirds of "listen in maximus", so without this
  rule it would wake him at the current threshold.
- Phrases without a distinctive word (`cease operations`, `pause operations`,
  `enter standby mode`, `stand down now`) must match the whole utterance closely.
  Otherwise "the senate will cease operations review tomorrow" would trigger them.
- Distinctive words (`maximus`, `mic`/`mike`/`microphone`, `audio`, `deaf`,
  `listening`) must be heard back if they appear in the trigger. That is what stops
  "cut the cake" matching "cut the mic".

> Lowering the threshold does **not** make secondary phrases more reliable: on clean text
> `wake up maximus` and `listen in maximus` already score a perfect 1.000, exactly like
> `maximus online`. When a wake phrase was missed it was almost always Whisper mangling
> the audio. Phase 10 moved that lever: the default model is now `whisper-small.en-mlx`,
> and `MATCH_THRESHOLD` stays at **0.65** with the precision gate. Raising it would only
> hide remaining mishears; lowering it reintroduces `"what does maximus mean in latin"`.

Activation phrases are only checked in `STANDBY` and sleep phrases only in `ACTIVE`.
Hard mute is checked in both. On a tie, mute wins, then sleep, then wake.

**Activation:** `maximus online`, `wake up maximus`, `listen in maximus`, `maximus are
you there`, `arouse maximus`, `maximus status report`, `eyes open maximus`, `maximus to
my side`, `system start maximus`, `maximus report for duty`, `maximus begin processing`,
`at attention maximus`, `initialize maximus`

**Sleep (unload + STANDBY, listener stays up):** `stand down maximus`, `halt maximus`,
`that's enough maximus`, `maximus sleep`, `cease operations`, `maximus power down`,
`dismissed maximus`, `maximus clear memory`, `terminate session maximus`, `go dark
maximus`, `maximus flush ram`, `shut down maximus`, `end of line maximus`, `maximus
deactivate`, `retire maximus`, `maximus sign off`, `go to sleep maximus`,
`take a break maximus`, `rest now maximus`, `enter standby mode`, `pause operations`,
`maximus standby`, `hibernate maximus`, `take five maximus`, `stand down now`

**Hard mute (unload + process exit, mic off):** `mute microphone`,
`stop listening completely`, `kill microphone`, `maximus mute`, `go deaf maximus`,
`cut the mic`, `disable audio`, `shut down listening`, `total silence maximus`,
`terminate audio`, `turn off microphone`, `maximus go deaf`, `kill audio`

> "maximus clear memory" and "maximus flush ram" free the **model's** memory and drop to
> standby. They do not erase your conversation history in SQLite, which survives restarts.

Sleep and mute phrases also work typed into text mode.

Check the matcher against its corpus of clipped, misheard, and near-miss phrases:

```bash
python3 -m tests.test_triggers
```

### Interrupting a reply

`query_ollama` streams (`stream=True`) and checks `cancel_generation_flag` between
chunks. When the listener hears a deactivation phrase mid-reply it sets that flag; the
stream stops, the half-finished sentence is discarded (never printed or saved) and
`GenerationCancelled` is raised, then Maximus acknowledges, unloads the model and drops to
standby. `request_cancellation()` waits briefly for the generation to actually stop so
Ollama is idle before the unload. Because the flag is checked per chunk, cancelling is
near instant once tokens are flowing, but if the model is still loading it takes effect
when the first chunk arrives. Speech stops at the same moment — see below.

## Spoken replies (text-to-speech)

Maximus talks back through the macOS `say` command using the British `Daniel` voice. It's
an OS service with locally installed voices, so nothing is sent anywhere, and it needs no
pip packages. This optional voice setting does not add role styling: the core persona
remains neutral. The installed daemon stays silent.

Replies are spoken **a clause at a time while the rest is still being generated**.
`query_ollama` supports an `on_text` callback, but the assistant now buffers LLM replies
until action verification completes. Optional voice receives only the verified reply;
it no longer speaks unverified model tokens while a tool decision is pending.
`SentenceStream` in `utils/tts.py` recognizes
clause boundaries at `.` `?` `!` `,` `:` `;` or a newline, and `Speaker` plays the chunks
in order on a worker thread. Phase 14 keeps one completed clause pending until the
following text has at least **12 characters and 3 words**. Short trailing fragments
such as "Okay." or "as requested." join that pending clause, even when
they arrive in separate tokens, so they do not cause an isolated `say` invocation.
Leading "Okay," stays with the following clause. This small lookahead trades a little
buffering for continuous speech when processing the verified reply.
`flush()` releases the final combined chunk, preserving standalone short replies like
"Yes.". Comma-split requires a following letter, and punctuation at a token's right
edge remains buffered, so `1,000` and token-split `21.22%` stay intact.

Regression checks: `python3 -m unittest tests.test_responsiveness`,
`python3 -m tests.test_voice_loop`, and `python3 -m tests.test_triggers`.
These use synthetic audio and mocked Ollama responses; live end-to-end latency has
not been benchmarked for Phase 14. Restart a running daemon to load these code changes
(see the restart command under auto-start mode).

Before speaking, `speakable()` strips markdown, emoji, and code ticks, so you hear
"Task complete" rather than "star star Task complete star star".

**Interruption / barge-in.** `"stop"`, `"hold on"`, `"that's enough"`, or a sleep phrase
sets `cancel_generation_flag` and calls `tts.stop()` on the listener thread. `stop()`
SIGKILLs the `say` process group and flushes the queue, so audio dies mid-word. `"stop"`
cancels and stays awake; a sleep phrase then deep-sleeps. The worker also polls the
cancel flag every 50 ms, so a missed `tts.stop()` still cuts the voice.

**Master-volume lock and optional media pause.** All master-volume modification is
**permanently hard-disabled per user preference**, including explicit `volume_up` /
`volume_down` tool requests. No master-volume AppleScript remains in the application.
The volume stays where you set it, including changes you make while Maximus is speaking.
Use the MacBook's volume controls manually.

`MAXIMUS_DUCK` defaults to **`0`** in Python and the launch wrapper, and the generated
LaunchAgent explicitly sets it to `0`. Only an explicit **`1`** opts into pausing
actively playing Spotify or Apple Music; the paused player resumes when the queue
drains or `stop()` interrupts. No supported player or a failed pause is a no-op.
Even with this opt-in, there is no master-volume capture, reduction, or restoration.
`say` only receives voice/device options, with `--` before the speech text; inline
speech-control directives are stripped so text cannot introduce volume options.

Verified on this Mac (2026-10-04): after a SIGKILL and daemon reload with ducking off,
master volume stayed **31% before, during, and after** real TTS playback and interruption.
Regression checks: `python3 -m unittest tests.test_volume_lock`,
`python3 -m tests.test_mac_automation`, and `python3 -m tests.test_voice_loop`.

**Output device.** `say` can be pinned to a specific speaker or headset with
`MAXIMUS_AUDIO_DEVICE` (a device ID or name substring; `say -a '?'` lists them).

```bash
MAXIMUS_TTS=0 python3 -m app.main              # silent
MAXIMUS_TTS_VOICE=Serena python3 -m app.main --voice   # another voice (`say -v '?'` lists them)
MAXIMUS_AUDIO_DEVICE=2 python3 -m app.main --voice   # `say -a 2`
MAXIMUS_DUCK=0 python3 -m app.main --voice     # default: leave background media alone
MAXIMUS_DUCK=1 python3 -m app.main --voice     # opt in to Spotify/Music pause only
```

### He ignores his own voice

The microphone hears the speakers. `tts.currently_speaking()` exposes the exact string
`say` is reading, and `is_echo()` matches transcripts against it first (containment,
window similarity, word overlap) before any trigger check. A pickup of the current line
is dropped even if it happens to look like "shut down maximus".

Whisper also hallucinates freely from speaker audio (`GIF stitch strokes Silence` was a
real field transcript). Those lines share almost no words with the source, so a
similarity filter alone cannot catch them — and sending them to the LLM is what caused
the echo loop. While `say` is running, leftover non-echo transcripts are treated as echo
too. The only things that get through mid-speech are a barge-in (`stop`, `hold on`) or a
sleep phrase that is *not* part of the current line.

```bash
python3 -m tests.test_voice_loop
```

## Privacy

- **The model is local.** Ollama runs on your Mac; no prompt or reply leaves it.
- **Speech recognition is local.** MLX-Whisper runs on-device.
- **Speech output is local.** `say` is an OS service with installed voices.
- **Nothing you say is ever printed.** Transcripts are passed to callbacks and dropped.
  Near-miss diagnostics report a score only (`(standby, no wake phrase; best score
  0.50)`), never the words. This matters because under `launchd` everything on stdout is
  appended to `logs/maximus_daemon.log`, where a transcript would become a permanent
  record of the room.
- **In daemon mode, replies aren't logged either** (`LOG_CONVERSATION = not DAEMON_MODE`),
  and silent web replies are returned only to the requesting chat. Interactive replies
  print normally —
  that's your terminal, not a log file.
- **Conversation history *is* stored**, in `data/maximus_memory.db`, because recall across
  turns depends on it. Delete individual chats in the web UI. To erase all chat history,
  close the native client and stop both services, then remove the database, its WAL files
  and retained backups,
  then reinstall the services:

  ```bash
  bash scripts/uninstall_autostart.sh
  rm -f data/maximus_memory.db data/maximus_memory.db-wal data/maximus_memory.db-shm
  rm -f data/backups/maximus_memory-before-sessions-*.db
  bash scripts/install_autostart.sh
  ```

## Auto-start (background daemon) mode

The installer starts two LaunchAgents at login, with no terminal window:

```bash
bash scripts/install_autostart.sh      # install and start both now
bash scripts/uninstall_autostart.sh    # stop both and remove their login agents
```

`scripts/install_local_services.py` generates reviewable plist copies in
`config/launchagents/` and installs them into `~/Library/LaunchAgents/` using
`launchctl bootstrap` and `kickstart`. Labels are `com.maximus.assistant`,
`com.maximus.web`. The legacy `com.maximus.dev-watch` job and plist are removed.
Feature watching starts inside the assistant. Every installed service explicitly
sets the silent environment. Moving the project requires running the installer again.
The uninstaller preserves SQLite data, backups, and logs.

Useful commands:

```bash
launchctl print gui/$(id -u)/com.maximus.assistant
launchctl print gui/$(id -u)/com.maximus.web
launchctl kickstart -k gui/$(id -u)/com.maximus.assistant
tail -f logs/maximus_daemon.log
tail -f logs/com.maximus.web.err.log
```

`scripts/start_background.sh` restores PATH, selects `.venv`, and immediately starts
the silent IPC daemon even when Ollama is unavailable. Optional voice startup retains
the old wait for Ollama. `start_web.sh` starts the web UI separately; the feature
watcher runs within the daemon. No microphone permission is required in this setup.

`KeepAlive=true` restarts both clean and failed exits. No service uses a `NetworkState`
dependency, so a Wi-Fi transition cannot gate its availability. Use `launchctl bootout`
or the uninstall script to deliberately stop an installed job.
`ThrottleInterval=3` limits crash loops. The daemon idle timer unloads the LLM after
20 minutes and keeps the socket available for the next text message.

For an explicit manual voice run, use `.venv/bin/python3 -m app.main --voice`; existing
microphone permission requirements and voice behavior below apply to that optional mode.

## Auto-idle RAM optimizer

`qwen2.5:14b` holds about 9 GB of unified memory while loaded, so Maximus gives it back
when you walk away. A daemon thread checks every 30 seconds; after
`INACTIVITY_TIMEOUT_MINUTES` of no input it prints (and optionally speaks) a warning,
waits `WARNING_GRACE_PERIOD_SECONDS`, and if you don't respond it calls
`unload_model()` and exits. Pressing Enter or typing anything cancels it and resets the
timer. Time spent waiting for a reply counts as activity, not idle time.

Constants at the top of `app/main.py`:

| Constant | Default | Meaning |
|----------|---------|---------|
| `INACTIVITY_TIMEOUT_MINUTES` | `20` | Idle time before the warning |
| `WARNING_GRACE_PERIOD_SECONDS` | `60` | Time to cancel the shutdown |
| `ENABLE_VOICE_ALERT` | `False` | Speak the warning aloud with `say` |
| `IDLE_CHECK_INTERVAL_SECONDS` | `30` | How often idle time is checked |

`unload_model(model=MODEL)` in `models/llm.py` posts `keep_alive: 0` to Ollama to expire
the model immediately. It never raises: if Ollama isn't reachable it just returns `False`.

**`install_or_update_app(app_name, source="auto", action="install")`**:
- `source="auto"` tries a Homebrew cask first, then the Mac App Store via `mas`. Numeric
  names are treated as App Store IDs.
- Homebrew: the name is normalized to a cask token (`Visual Studio Code` →
  `visual-studio-code`) and checked with `brew info --cask`. If it doesn't exist, similar
  casks from `brew search` are returned so the model can retry.
- Mac App Store: needs an exact app name match from `mas search`, or a numeric ID.
- `action="update"` runs `brew upgrade --cask <name>` / `mas upgrade <id>`;
  `app_name="all"` updates everything.
- Runs non-interactively with a 15-minute timeout. Casks that need a `sudo` password will
  fail; install those manually.

## Configuration

- Model / endpoint / generation settings: `MODEL`, `OLLAMA_URL`, and
  `GENERATION_OPTIONS` (`num_ctx=4096`, `temperature=0.1`) in `models/llm.py`
- Saved history length / max tool rounds: `HISTORY_LIMIT=6` / `MAX_TOOL_ROUNDS`
  in `core/assistant.py`
- Neutral persona and final-reply cleanup: `core/persona.py`
- Clarification rules, tool guidance and final replies: `CLARIFICATION_PROMPT` /
  `TOOL_PROMPT` / `FINAL_REPLY_PROMPT` in `models/llm.py`
- Shell allowlist: `SAFE_COMMANDS` in `utils/tools.py`
- Live app directories, aliases, fuzzy matching and fixed system controls: `utils/mac_automation.py`
- Timeouts, browser and terminal lists: top of `utils/mac_automation.py`
- Idle timer, voice alert, conversation logging: top of `app/main.py`
- Wake/sleep phrases, match threshold (0.65), echo filter, Whisper model, audio gating
  (`SILENCE_HANGOVER_SECONDS=0.48`):
  top of `voice/stt.py` (or `MAXIMUS_WHISPER_REPO` / `--whisper-repo`)
- Voice, enable switch, echo memory, media pause/resume, output device: top of `utils/tts.py`
  (or `MAXIMUS_TTS`, `MAXIMUS_TTS_VOICE`, `MAXIMUS_AUDIO_DEVICE`, `MAXIMUS_DUCK`)
- Clause pacing: `MIN_CLAUSE_CHARACTERS=12` / `MIN_CLAUSE_WORDS=3` in `utils/tts.py`
- Silent runtime policy: `MAXIMUS_SILENT=1` disables microphone/TTS; text chat always bypasses TTS
- Daemon/web labels, plist options, `PATH`: `scripts/install_local_services.py`
- Feature manifest/import policy and snapshots: `utils/features.py` and `features/README.md`
- Feature watch debounce and recovery scan: `scripts/dev_watch.py`
- Local web port/binding: `app/web_ui.py` (`127.0.0.1:8000`)

## Asking before acting

Maximus is told to verify ambiguous requests instead of guessing, because a wrong
assumption now costs a real action on your Mac rather than a wasted sentence:

```
You > Play Bohemian Rhapsody.
Maximus > I've opened Bohemian Rhapsody on YouTube for you.

You > Play 500 Miles on Spotify.
Maximus > I've opened a search for 500 Miles in Spotify for you.

You > What is my CPU and RAM usage right now?
Maximus > Currently, your CPU usage is 21.22% ... battery is at 79%, discharging ...
```

Unambiguous requests are acted on immediately. Named media defaults to YouTube without
asking for a platform, and an explicit platform is respected. Clarifying questions are
reserved for genuinely missing targets. See `CLARIFICATION_PROMPT` in
`models/llm.py`.

## Roadmap

See [`docs/PROJECT_STATE.md`](docs/PROJECT_STATE.md). Phase 16 (local web chat and
session memory), Phase 17 (in-process feature hot reload), and Phase 12 (log rotation) are implemented,
along with network/socket recovery and RAM-only Incognito chats. The default login
services are strictly silent. Phase 14 pacing regressions and the master-volume lock
remain in place for optional voice runs. Next development work is configurable retention
for saved sessions and a separate, explicit policy for durable personal facts.
Strict Incognito amnesia, restart-safe rotation, Wi-Fi-independent IPC recovery, and
the native macOS desktop client, framed controls/Dock icon, bounded Ollama auto-revive,
Offline-First router, dynamic app scanner and app/site routing are complete.
Manual voice latency and native Dock notification acceptance remain
optional follow-ups outside silent operation.

## Documentation maintenance

Every completed change must include an update to this README whenever it affects
user-facing behavior, setup, configuration, commands, architecture, or the roadmap.
`docs/PROJECT_STATE.md` remains the detailed implementation save state.
