> This is the full, phase-by-phase documentation that used to be the main README. For a quick overview, see the [project README](../README.md).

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

Maximus keeps generated text concise and factual. Optional spoken acknowledgments
use a deep male local voice (Tom preferred, with installed-voice fallback) and the existing
“Boss”/“Sire” acknowledgments; silent text replies retain the
neutral core persona. New feature scripts load inside the daemon without resetting active LLM
context; each successful integration immediately updates the project architecture record.

## Current release — Maximus Core v1.0 (text-first, voice deferred)

**Text-first release, December 8, 2026.** v1.0 ships as a text app: you type in the installed window (or the optional
browser interface), a local model served by Ollama (`qwen2.5:14b`) answers on this Mac, and the **MULTIVERSE MONITOR**
tools run locally. On December 8 the owner decided to "ship Maximus as a text-first app for now", so **voice acceptance
is deferred by the owner's decision, not passed**, and this is not a 36-of-36 release. The voice code is unchanged and
off by default: both background services run with `MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0` and `MAXIMUS_DUCK=0`, and neither
the app nor the services open the microphone. Optional voice mode is still a separate Terminal command (see [Run](#run)).
Its record at the deferral: room runs 1–4 failed and room run 5 (December 8) passed and saved a calibration for the
MacBook Air speakers and microphone; the 100 ms interruption bound passes only as the owner redefined it on December 7
(Maximus's side within 34 ms p95); under the original wording it fails, because Ollama frees the interrupted request's
slot 205 / 221 ms (p50 / p95) after your voice on AC and 517 / 556 ms on battery; and the wake phrase → question →
sleep phrase path was never confirmed on the microphone.

**Checked on the installed app (December 8).** The non-voice subsystems of the historical tally (inference, GraphRAG,
macOS bridge, swarm, HUD and daemon, six checks each) read **30 of 30**; the six voice checks are deferred, not counted.
Every check below used Incognito, so nothing was saved:

- **Chat:** a normal question was answered in 22.4 s from a cold model ("The capital of Japan is Tokyo."), and in 16–20 s
  while a Stress Test or a background prediction was running.
- **Responsive while working:** during an answer the page never froze for more than 100 ms (frame gap p95 18 ms, worst
  68 ms) and `/health` answered within 5 ms. The message box is locked until the answer arrives, by design.
- **Multiverse Monitor:** a live **Stress Test** (Supply chain pack, one shock: supplier delay of 10 more days)
  returned its result in 44 minutes (2,624 s), and in 52 minutes (3,105 s) when a background prediction shared the
  model; opening a cell's details took 0.9 s, and **Cancel** stopped a full-sample run in 120 ms. The other three
  drawers showed their private Incognito states correctly.
- **Background prediction:** acknowledged in under 0.25 s, and chat kept answering (16–18 s) while it ran. The page's
  handling of a finished result was checked with test job data; a live result reaching a visible page was not
  observed, because the page was hidden each time a live job finished.
- **Repair 14:** at the window's default size an opened **Stress Test** drawer pushed the conversation and the message
  box off the window and its shock fields overlapped; the monitor now scrolls inside itself (regression-tested).
- **Tests:** the full silent suite passed 944/944 (231.6 s, 0 skips); swarm 48/48; HUD render audit OK.

Limits of this release: the **Stress Test** sample needs about 4 hours of live model time on this Mac (about 20 minutes
per 256-persona branch), twice the 2-hour limit, so packs that cannot finish live use the labelled deterministic
reference; a one-pack, one-shock comparison took 44–52 minutes here. Its progress line counts finished branches only. In
Incognito a background prediction's result is kept in RAM for five minutes after it finishes, so keep the window open
(not hidden, screen unlocked) until it appears; in a saved chat the result is saved to the chat.

**New after v1.0: Lead Persona.** In **MULTIVERSE MONITOR → Lead Persona** one persona of a pack drafts a proposal for
your brief and the other 255 personas of that pack review it; see [Lead Persona simulation](#lead-persona-simulation).

**Cmd + Option + M** works only after you allow Maximus under System Settings → Privacy & Security →
Accessibility and Input Monitoring; the Dock icon, the **Maximus** menu and the Desktop shortcut work without it.
Details: [v1.0 text-first release in docs/PROJECT_STATE.md](PROJECT_STATE.md#v10-text-first-release--voice-acceptance-deferred-by-the-owner-december-8-2026).
See [Phase 32 and the whole-product audit](#phase-32-and-the-whole-product-audit). The signed native client
is installed at `/Applications/Maximus.app`. The assistant and web LaunchAgents
run silently, and local Ollama serves `qwen2.5:14b`. At the December 3 release check the
browser HUD returned all 12 assets and passed dark and light layout checks at three viewport sizes.
During an active 256-persona job, five private creator-identity queries took
**0.19–0.74 ms** round trip. [Open the local HUD](http://127.0.0.1:8000).
[Release verification and native performance measurements](PROJECT_STATE.md#december-3-release-verification)

The repository's `AGENTS.md` contains the requested hardware and subsystem blueprint.
`CLAUDE.md` points to it through `@AGENTS.md`. Its verification commands use this
checkout's Python unittest suite and JavaScript rendering checks. The blueprint now names
the real flat layout (`core/`, `memory/`, `voice/`, `utils/`, `ui/`). It still describes
the Hermes model, while the runtime model is selected through `LLM_MODEL`.

### Strategic conversations and local replay

**Unified Maximus ↔ Swarm bridge.** Chat, voice, authenticated
HTTP and Unix IPC normalize inputs into `MaximusDataEnvelope`. Forecast/scenario
requests and attached observations select a 256-persona industry pack. Ordinary
tasks bypass pack loading and swarm execution. Global chat locks cover admission
only; ongoing simulations cannot hold them while another request runs.

`/api/chat` and the session message route accept optional `structured_data`
(flat JSON observations, a `records` array, or CSV text), `source_path` (a CSV/JSON
file inside this repository), `provider` (an explicit finance/weather request),
`as_of` (timezone-aware evidence cutoff), and the boolean `background_prediction`.
The earlier `execution_mode` field remains supported. Supplying conflicting modes
returns HTTP 422. Inputs are capped at 128 rows / 64 KiB. Pasted datasets are
parsed before a worker sees the question. The cutoff applies to every row, and
outcome, target and private fields are excluded from the worker brief.
Saved operational observations enter the async graph writer's immediate overlay.
Workers see only explicitly marked operational graph evidence, never saved
personal facts or private chat history. Incognito builds its graph in RAM and
closes it after each prediction. Its verified replay trace also stays in RAM.

Inline swarm inference has a **four-second execution budget**, followed by bounded
trace verification/formatting. Explicit provider fetching has its own five-second
network budget. If inference is offline, busy, incomplete or over its deadline,
Maximus returns a **labeled deterministic baseline**, using the same seeded
reference predictors as historical replay. Numeric forecasts disclose the selected
signal, predictor spread and directional disagreement. Absent observations produce
an uncertain assessment. Forecast accuracy and credibility updates require an
observed outcome. Each assessment includes a verified replay ID, dissent and
provenance. A temporary ID identifies an in-memory trace.

With the dropdown on Chat, select **Full prediction (slow)**, include “in the background” in a forecast, or
POST to `/api/swarm/jobs` with the same session/input fields. At most two background
workers run, with eight active/queued jobs total and 32 retained results. A finished
result expires five minutes after its terminal update. A background run gets up to
90 minutes for local inference before the same fallback.
GET `/api/swarm/jobs/{id}` and `/{id}/result`, or DELETE `/{id}`, with `session_id`
and `incognito` query parameters for status, result or cancellation. The Unix
operations are `swarm_job_submit`, `swarm_job_status`, `swarm_job_result`, and
`swarm_job_cancel`. Results require the originating session and privacy mode.
The HUD receives job completion and consensus dissent over session SSE. A live
forecast shows its outcome as pending. Historical replay plots the actual error.

Foreground model admission takes priority over background inference. An occupied
swarm lane closes its owned HTTP socket, releases admission, then resumes after the
foreground request. This bounds Maximus-side contention; local model computation
and Ollama's internal scheduler still determine answer latency.

Ask “Forecast the effect of a one-day warehouse delay using the supply chain pack”
in the Command Center, the text client or an explicitly enabled voice session.
Maximus retrieves local evidence, runs the selected 256-persona pack, verifies
its ballots against the trace, and streams the assessment with its replay ID.
Finance and defense packs use the same workflow. Saved chats enqueue the
assessment and its industry relation in GraphRAG. Incognito keeps its context
and trace in RAM and omits saved evidence. The HUD shows the current stage.

Ordinary questions also retrieve local graph evidence within a bounded context.
The dispatcher validates tool arguments. Sleep, appearance changes, closing apps
or windows, and installations require confirmation in the originating chat.
Select **Confirm action** in the HUD or say **Confirm pending action** when
there is one outstanding request. Confirmations expire after 60 seconds.

Set `LLM_MODEL` to an installed Ollama tag. A missing primary tag falls back to
an available local 14B model. `MAXIMUS_HERMES_MODEL` identifies a custom Hermes
tag. Chat and swarm share memory admission for 4,096-token contexts. The voice
pipeline uses local Silero, WebRTC, or calibrated energy detection in that
order. The project virtual environment used for this audit has the optional
macOS arm64 package `webrtcvad-wheels==2.0.14.post1`.

In explicit voice mode, Maximus compares microphone frames with a local
4 kHz reference synthesized from the active voice and clause. It keeps that
reference in RAM for playback and the 500 ms echo tail. The voice process
services macOS audio callbacks while the assistant generates a reply. When
the native reference is unavailable, the detector uses the measured playback
level. Silent background sessions never start the renderer.

On this Mac Hermes 4 14B Q4_K_M produced a validated tool call using local
weights. The Qwen 14B supply-chain run returned 256 valid ballots and a
byte-identical recorded replay. The native timing checks cover speech onset,
model cancellation and WebKit frame delivery under load. [November 16 measurements](PROJECT_STATE.md#production-readiness-verification)

On November 15, 2026, all **525 tests** passed, followed by the local model probe, signed
installation, silent daemon restart, live socket-to-WebGL checks and process cleanup
verification. The scorecard includes interruption timing, context size, frame pacing
and daemon memory. [End-to-end audit results](PROJECT_STATE.md#current-status)

**Phase 25: Autonomous Self-Optimization & Hyper-Refinement (2026-11-13).**
Live swarm inference now uses shared adaptive admission between one and four requests,
with bounded native memory/CPU/thermal probes, immediate downward adjustment on sampled
pressure above 85%, and gradual recovery. Graph context automatically compresses older
nodes into deterministic summaries and compact vectors while retaining the temporal archive.
The HUD has 256 aggregate agent particles and a bounded, curved Multiverse divergence
trace. Core v1.0 remains feature complete; background operation remains strictly silent.
Phase 25 validation and deployment results are recorded below and in the project save state.

**Phase 24: Commercial Export, Industry Swarm Packs & HUD Polish (2026-11-13).**
Maximus Core is **v1.0 Feature Complete** for the local orchestration, deterministic
replay and commercial packaging scope. Three validated 256-agent industry packs cover
finance, defense/resilience and supply chain operations. Explicit live pack runs return
structured consensus; replay packs use the existing sandboxed reference predictors.
The new export engine produces private, self-contained Markdown and HTML executive
reports. The Command Center now uses a restrained dark/light palette, clearer hierarchy
and a dedicated predicted/historical/Divergence Delta panel. Existing chat controls,
Incognito, silent operation and the single WebGL render loop are preserved.

**Phase 24 validation:** all **494 Python tests pass** (20 new pack/export cases).
The required full-suite → signed desktop installation → assistant kickstart sequence
succeeded. All 11 privacy checks, headless WebGL lifecycle checks, HTML desktop/mobile/print
checks and the installed native self-test pass. Live acceptance verified a 256-agent
finance replay/Nexus run, 11/11 socket metrics, authenticated SSE, matching installed HUD
assets and 256 valid synthetic live-pack assessments. Workers were reaped and workspaces
removed. Both background services remain silent/TTS/duck **1/0/0**. No new dependency or sudo.
This core milestone does not claim live-model forecast calibration, real-room voice
acceptance or completion of the broader provenance-aware ingestion roadmap.

**Phase 23: Deterministic Backtesting, Nexus Branching, and Swarm Evolution (2026-11-13).**
Chronological replay now supports up to eight independent hypothetical timelines,
point-in-time credibility weighting, and live Divergence Delta updates through the
existing Unix socket and authenticated HUD stream. Each timeline schedules 256 logical
reference agents in bounded sandbox batches. Only baseline outcomes train the separate
SQLite credibility ledger; future training evidence cannot weight an earlier replay.
JSON/Markdown Evolution & Accuracy Reports include branch comparisons and persona scores.
Historical forks isolate the source graph. Phase 23 validated the temporal graph
and ingestion foundations. Continuous ingestion remains roadmap work. Its **474 Python tests passed**, including 37 replay cases. The required
full-suite → signed desktop installation → assistant kickstart sequence succeeded.
The installed native self-test, all 11 frontend privacy checks and WebGL lifecycle checks
pass. Assistant and web services run with silent/TTS/duck **1/0/0**. A live 256-agent
Nexus run delivered all 11 telemetry packets through the owned mode-0600 socket and
its authenticated SSE stream; workers were reaped and workspaces removed.
The synthetic [Evolution & Accuracy Report](../data/reports/replay-01a584fdff34977be751fdc1456774d2582bbd19dcff8633f2e1864f67053dad/report.md)
uses a separate demo credibility database under `data/reports/`.

**Phase 21: User-Space Sandboxed Agent Execution Mesh (2026-11-12).** Swarm workers
can request isolated Python calculations, inline-data filtering and simulations, then
return structured execution receipts for final reconciliation. Each worker has a
disposable workspace, a clean environment, native macOS filesystem/network/process
restrictions, resource limits and external memory/timeout monitoring. Inputs and results
stay in RAM; only the trusted runner is written to the temporary workspace. No sudo,
Docker, new package or persistent execution service is required. All **437 Python tests
pass**, including 25 new sandbox cases. The required test → signed app installation →
assistant kickstart sequence succeeded. Live mode-0600 Unix telemetry, the installed
native self-test, all 11 frontend privacy checks and WebGL lifecycle checks also pass.
The restarted assistant retains silent/TTS/duck settings **1/0/0**.

**Previous voice deployment — 2026-11-12.** Additional voice process-safety fixes contain failed history
callbacks and release owned process groups on playback errors and after leader exit.
All **412 Python tests pass**, including 28 discoverable voice-loop cases. Four new
cleanup/reaping regressions use silent Python child fixtures. The full unittest → signed
desktop installation → assistant kickstart sequence completed successfully. The missing
assistant job was loaded from its existing silent plist before kickstart succeeded.
All 11 frontend privacy checks, headless WebGL lifecycle checks, the installed native
self-test and live mode-0600 Unix telemetry pass; silent/TTS/duck settings remain **1/0/0**.
The user explicitly allowed test temporary files, app installation and service runtime
files as exceptions to project-only writes. No sudo was used; source edits stayed in
Maximus. An earlier project-only build guard correctly denied the native icon tool's
system-temp write before those exceptions were authorized.

**Previous deployment — 2026-11-11:** The Voice System Upgrade adds deep male voice selection,
strict acoustic-feedback gating and frozen interruption history. **408 Python tests**,
all 11 frontend Incognito checks, headless Chrome HUD checks, and the installed app's
self-test passed. The requested test → desktop install → assistant kickstart sequence
completed successfully again during follow-up review. The initial deployment restored
the previously unregistered assistant from its existing silent plist. Live Unix telemetry and silent 1/0/0
service settings were verified. Authenticated SSE was verified in Phase 20. These are
recorded deployment results, not a
continuous service-health monitor.

| Completed phase | Available behavior |
| --- | --- |
| 18 — Memory management | Configurable 30-day saved-session retention; explicit durable-fact policy; list and forget fact tools. |
| 18.5 — Backend stabilization | Bounded IPC deadlines, serialized SQLite writes, tracked child cleanup and contained tool failures. |
| 19 — Voice pipeline, upgraded November 11 | Optional warm Whisper STT, adaptive energy VAD, 150/220 ms endpoint decisions, deep male voice fallback, 500 ms echo tail, immediate interruption and frozen spoken-history prefixes. |
| 20 — Swarm orchestrator | Bounded asyncio task dispatch, ordered draft aggregation, cancellation and live session-isolated HUD progress. |
| 21 — Sandboxed execution mesh | Isolated standard-library Python calculations, bounded JSON receipts, native host-access restrictions and owned-process cleanup. |
| 24 — Commercial core packaging | Three 256-agent industry packs, executive Markdown/HTML exports and a polished scenario-monitor HUD. |
| 23 — Deterministic multiverse replay | Temporal CSV/JSON and graph snapshots, 256 sandboxed agents, Nexus branches, SQLite credibility, live accuracy drift and local evolution reports. |

The swarm supports 256 scheduled tasks. The local Qwen 14B supply-chain benchmark
completed 0.152 personas per second across a full pack. Wake-to-audible latency
on a physical microphone remains unmeasured.

Background services default to **`MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`,
`MAXIMUS_DUCK=0`**. Saved-chat retrieval remains **six messages per session**. RAM-only
Incognito, Offline-First routing, strict Chrome browser routing, the Universal App
Scanner and the WebGL HUD lifecycle remain in place.

See [memory controls](#session-retention-and-durable-fact-policy-phase-18),
[backend stability](#backend-stability-phase-185),
[swarm behavior](#swarm-reasoning-and-live-progress-phase-20),
[sandbox execution](#phase-21-user-space-sandboxed-agent-execution-mesh),
[deterministic replay](#phase-23-deterministic-backtesting--replay-engine), and
[industry packs and exports](#phase-24-commercial-packaging--core-v10-feature-complete), and
[remaining roadmap work](#roadmap).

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
- Python 3.11+ (Phase 20 SSE uses `asyncio.timeout`; the web UI needs the packages below)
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

Repository: [snr2006/Maximus](https://github.com/snr2006/Maximus).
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
push to the repository. Keep personal databases and credentials excluded.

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

Voice mode is optional and outside the v1.0 acceptance (voice is deferred by the owner's decision of December 8;
the app and its services keep voice off). Voice mode and the installed app's silent background service cannot run at the same time
(both own the same daemon lock). With the app installed, choose **Maximus → Quit Completely**
first, then start voice mode; otherwise it prints "Maximus daemon is already running." and
exits. Press Control-C to end voice mode, then reopen Maximus from Applications or the Desktop
shortcut to bring the app and its services back.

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
and Dock access. Its sessions, theme, spatial HUD and strict Incognito controls
match the web interface. **pywebview alone owns the main-thread Cocoa event loop**;
there is no rumps or pystray runtime. FastAPI and the permission-aware pynput hotkey
supervisor run in background daemon threads. FastAPI binds `127.0.0.1:8001`, leaving
the web LaunchAgent's independent port 8000 available. Both interfaces share the
existing saved DB and Unix IPC; an already verified server can be reused.

The red close control and header hide button **hide** the window. The WebKit page,
active requests and private RAM context remain alive. Yellow minimizes; green uses
the normal native window behavior. It is an ordinary window: other apps can cover it.
Click its Dock icon or use **Maximus → Show Maximus** to restore a hidden window.

The native application menu contains **Show Maximus**, **Restart Daemon**, and
**Quit Completely**. Restart leaves the chat page intact. Complete quit (also Cmd+Q)
unloads the exact Maximus assistant/web KeepAlive jobs, stops the hotkey and closes
the client. Installed plists and independently running Ollama remain intact; an Ollama
server spawned by Maximus is owned by the daemon and terminated with it. Reopening restores
verified silent jobs if they are unloaded; existing loaded jobs are left untouched.
Desktop controls never manually unlink the Unix socket.

**Graceful Signal Shutdown / Thread Safety & Freeze Fix (1.2.1):** SIGINT, SIGTERM
and SIGHUP use one bounded cleanup path in the desktop, daemon and optional web
service. macOS termination is accepted immediately instead of being cancelled while
launchctl runs. Cmd+Q and the explicit Quit Completely menu retain service unloading;
the red close button still hides. Shutdown closes accepted IPC connections, removes
only the daemon's owned socket, cancels generation, stops listeners/watchers and sends
TERM to tracked child process groups, then KILL to remaining helpers. A final 0.8-second
exit deadline prevents stuck third-party threads from vetoing termination. Pre-existing
Ollama services and unrelated processes are never selected for cleanup.

The native window opens a short startup screen while daemon workers restore services
and check the local server. Network/LLM calls, link launches and bridge JavaScript run
off the Cocoa thread. HTTP calls have a **15-second total budget** (including slow
headers/bodies; existing shorter checks stay shorter), and IPC request/response reads
have **15-second total deadlines**, replacing the old 20-minute response wait. Local
model generation is the exception: it may take 90 seconds to its first token, 15 seconds
between tokens, 150 seconds per generation and 240 seconds per turn, so a chat turn or a
confirmed action waits up to **300 seconds** for its reply. A long request can time out
before its tool finishes; it is never automatically replayed.
Concurrent chat/deletion attempts report busy instead of queuing behind a lock; the
IPC server caps accepted clients at 16. Existing Unix JSON/plain-text formats and
`/tmp/maximus.sock` stay unchanged—no migration to `/tmp/maximus_ipc.sock`. Startup
still removes only owned stale sockets and refuses live sockets, symlinks or ordinary
files. The HUD, real-time app scanner and Offline-First routing are unchanged.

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
The 1.2.1 stability update passes 315 Python regressions, nine frontend privacy
checks and the isolated 3D HUD browser suite. Signal tests use temporary sockets and
owned test children, including stalled reads and a stuck non-daemon thread.
`tests/check_native_shutdown.py` exercises isolated hidden Cocoa windows with a
temporary database/profile and no real service or hotkey actions. All three signals
and native termination exited with status 0 in 0.05–0.10 seconds on this Mac; this
does not perform or certify an actual macOS restart. Lifecycle, hotkey, recovery and OS/media behavior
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

The **Stitch-inspired 3D HUD** uses a cyan/emerald grid, frosted panels, corner-bracket
message cards, and an **Execute** command dock. The header spans the available window;
conversation and composer use a centered **1040px maximum width**, with readable
**16px** body/input/textarea text and local system fonts. The header's draggable
particle sphere now uses the supplied **Three.js r125** scene: 750 particles,
a wireframe nucleus, two tilted orbital rings and satellites. It fits an 80px header
slot at the native **1000×800** size, shrinks to 52px on smaller screens, and hides
below 421px. Its canvas cannot overlap the chat, input or status badges; drag events
stay on the core. The dark base is `#080C10`, with cyan `#00F0FF` and emerald
`#00FF66`. Light mode keeps a dark well behind the glowing core for contrast.

One render loop caps drawing at **30 fps**, requests a low-power context, bounds the
pixel ratio to 1.5 and caps the drawing buffer at 240px per side. Rendering pauses
when the page/core is hidden, the window loses focus, or reduced motion is enabled.
The prior local Canvas drawing is a static, draggable fallback when WebGL/Three.js is
unavailable or the GPU context is lost; GPU failure cannot stop chat. On final page
unload, textures, geometry, materials and renderer resources are disposed. A cached
page can resume its retained renderer without creating a second loop.

The runtime and MIT license are bundled in `ui/static/vendor/` (source and hash are
recorded there). A small local shim predeclares r125's generator-runtime variable,
avoiding its eval fallback under the existing strict CSP. There are no runtime CDN
requests, external fonts, Tailwind runtime, or additional Python/npm application
packages. Mock telemetry, sample conversations and unsupported microphone/security
claims remain omitted. Existing chat/session/Incognito/keyboard/copy handlers,
`#chat-input`, `#send-btn`, `#chat-log`, `#incognito-toggle`, and HTTP → Unix transport
are unchanged by this 3D integration. Native hotkey focus supports both input IDs.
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
The 2026-10-14 3D HUD build is installed at `/Applications/Maximus.app`; relaunch the
native client to load it. Its currently retained page is not automatically reloaded.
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

### Session retention and durable fact policy (Phase 18)

`SESSION_RETENTION_DAYS = 30` in `utils/memory.py` controls saved-chat retention.
Set it to a non-negative whole number of days; `0` disables automatic pruning.
Changes take effect on the next assistant startup. Once per startup (silent daemon,
voice, or terminal), a background worker deletes sessions whose `updated_at` is
strictly older than the UTC cutoff, including their cascading messages. Recent
activity preserves a session regardless of its creation date. This is startup cleanup,
not a periodic timer. The worker shares the response lock so it cannot delete a session
mid-turn, and cleanup failures leave the assistant running. Legacy timestamp formats
are supported. The six-message LLM context limit is unchanged.

Durable personal facts live separately in `data/memory_bank.db` and never expire with
sessions. The LLM is instructed to save only facts explicitly stated as permanent
preferences or traits, rather than inferring permanence from casual conversation.
For corrections, it must remove old facts before saving their replacements.

- Ask **“What do you know about me?”** to use `list_all_facts()`: every stored fact,
  with its stable ID, category, key, and exact value, without the search-result limit.
- Ask **“Forget fact 3”** to use `forget_fact(3)` for exactly that ID, or **“Forget my
  preferred editor”** for a matching keyword. Keywords match literal substrings in
  category, key, or value (case-insensitive using SQLite's built-in ASCII folding);
  all matches are deleted. `%` and `_` are literal characters, not wildcards.
  Numeric text is always an ID; empty selectors are rejected. Prefer an ID for one
  specific fact. Results report the deleted count or no matches.
- `recall_facts` still returns up to five relevant facts. Deleting facts does not
  erase saved chat messages or backups. Chat deletion/pruning does not erase facts
  or retained backups. All four personal-memory tools are disabled in Incognito.

Existing fact IDs and foreign-key cascades are reused; no schema migration or new
dependency is required. These controls apply to the live databases, not secure erasure
of SQLite free pages or historical backups.

```bash
.venv/bin/python -m unittest tests.test_retention tests.test_sessions tests.test_incognito
```

### Backend stability (Phase 18.5)

The Unix transport retains `/tmp/maximus.sock`; there is no active
`/tmp/maximus_ipc.sock` transport or new alias. Session and terminal clients share a
15-second connect/send/read budget (a chat turn or confirmation waits up to 300 seconds
for its reply), validate replies, and never retry uncertain actions. Server reads and sends have bounded timeouts. Failed thread startup releases
the socket, connection slot and listener lock. Existing user-only permissions and
inode-safe cleanup remain in place.

Session and fact writes use separate process-local locks with five-second acquisition
limits and `BEGIN IMMEDIATE` transactions. SQLite also has a five-second busy timeout
for contention with other processes. Connections are opened, used and closed in the
same operation/thread, so `check_same_thread=True` remains enabled; none are shared
across threads. External database locks can still cause a bounded, recoverable error.
Fact-search context uses at most 2,000 characters of a long request; the full chat
message and six-message context limit remain unchanged.

Tool dispatch runs on one daemon worker at a time, retaining the request's feature
snapshot and Offline-First policy. Exceptions, malformed results and timeouts become
JSON error receipts for the model; errors cannot become a “Done” success. Ordinary
tools have a 60-second outer budget; app installation retains its existing provider
timeouts within a 2,760-second outer budget. A timed-out Python tool cannot be forcibly
stopped safely: its execution slot stays reserved until it returns, and further tool
actions in that turn are suppressed. The reply says the earlier action may still
complete. The client transport deadline (15 seconds, or 300 seconds for a chat turn)
remains independent.

Owned child processes have a daemon reaper, and private process groups remain tracked
when a launcher exits before its helpers. Shutdown signals those groups and reaps
direct children with shared bounded waits; unrelated apps and pre-existing Ollama are
not selected. Terminal `clear` uses an escape sequence, without spawning a shell.
Desktop bridge/page-close races are contained. All application-created background
threads are daemons; the existing sub-second shutdown fallback remains.

```bash
.venv/bin/python -m unittest discover -s tests -q
```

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
Personal fact recall, listing, saving, and deletion are disabled during Incognito chats. Creator identity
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
See [the feature contract](../features/README.md) for scopes and privacy declarations.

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

Optional HUD browser regression check (requires Playwright available to Node and
an installed Chrome; it uses a temporary profile, synthetic API replies and no real
chat database or daemon):

```bash
NODE_PATH=/path/to/node_modules node tests/test_hud_browser.js
```

Set `MAXIMUS_TEST_CHROME` if Chrome is installed at a different executable path.
The check covers rendering/fallback, motion limits, control hit testing, responsive
layout and chat/Incognito controls. Screenshots go to ignored `build/hud-three-*.png`.
Native Cocoa frame pacing still needs a real-window acceptance check; browser timing
numbers are not a native GPU/CPU performance guarantee.

## How it works

```
app/main.py              CLI / silent daemon / optional voice, state and idle optimizer
app/web_ui.py            Loopback FastAPI + Jinja2 session chat and local markdown renderer
app/desktop.py           Main-thread framed Cocoa chat window, background loopback web server
app/desktop_hotkey.py    Listen-only background hotkey and retained native-window lifecycle
app/desktop_services.py  Silent LaunchAgent restoration, restart and complete quit workers
ui/templates/chat.html   Responsive spatial HUD and chat controls
ui/static/              Local chat/theme JS/CSS, hologram scene/lifecycle and vendored Three.js
core/assistant.py        MaximusAssistant: commands → LLM + tool-calling loop → SQLite
core/daemon.py           Shared daemon signal lifecycle and background session retention
core/swarm.py            Adaptive live inference, bounded workers, industry simulations and telemetry
core/hardware.py         On-demand macOS pressure/thermal probes and shared 1–4 request admission
core/swarm_packs.py      Strict, immutable snapshots of the three 256-agent industry templates
core/backtest.py         Temporal replay, Nexus branches, scoring and credibility weighting
core/credibility.py      Point-in-time evidence and per-persona credibility scores
utils/export.py         Atomic local Markdown/HTML executive reports
data/personas/          Three versioned industry pack JSON files (only public data/ exception)
utils/lifecycle.py       Bounded signal/Cocoa termination and final exit deadline
utils/processes.py       Owned child-process/group tracking and shutdown
utils/tool_runtime.py    Context-preserving daemon tool dispatch and structured failures
utils/network.py         Daemon HTTP workers and total request deadlines
core/commands.py         Built-in commands
models/llm.py            SYSTEM_PROMPT, streaming query_ollama(), unload_model()
utils/tools.py           Tool schemas (AVAILABLE_TOOLS), system tools, execute_tool_call()
utils/mac_automation.py  Dynamic app scanner, native/system tools, media, URLs and installation
voice/stt.py             Continuous PCM capture, adaptive energy VAD, warm Whisper and wake matching
utils/tts.py             Deep male voice fallback, playback/tail echo context and immediate cancellation
utils/voice_history.py   Conservative confirmed-speech prefixes and asynchronous history writes
utils/memory.py          Session CRUD, retention, isolated history, and durable-fact helpers
memory/db.py             SQLite connection and backwards-compatible memory API
memory/memory_manager.py Durable fact bank: save, search, list all, and explicit deletion
utils/ipc.py             Bounded Unix text-command transport and read-only swarm snapshots
ui/static/swarm.js       Authenticated progress stream and HUD badge lifecycle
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
tests/test_swarm.py      Scheduler concurrency, aggregation, cancellation, Unix/SSE telemetry
tests/test_voice_auto.py Synthetic PCM endpointing and TTS interruption without audio hardware
tests/test_voice_loop.py Synthetic voice inventory, feedback loops, tail/capture races and frozen SQLite prefixes
tests/test_voice_realtime.py  Voice timing, cancellation and warm-model regression checks
tests/test_voice_history.py   Confirmed-prefix persistence and interrupted voice history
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
| `remember_fact` | Saves an explicitly permanent preference or trait in the durable bank |
| `recall_facts` | Retrieves relevant saved facts |
| `list_all_facts` | Lists every durable fact with its stable ID and exact value |
| `forget_fact` | Deletes durable facts by exact ID or literal keyword upon request |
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
Phase 19 uses **10 ms frames** with an adaptive RMS/noise gate, hysteresis, and 80 ms
of pre-roll. Clear speech ends after **150 ms of silence**; soft/noisy endings receive
220 ms. Speech resets the endpoint timer. Audio is passed directly as a numpy array;
**ffmpeg is not required**. Shorter endpoints can split deliberate pauses and need
real-room tuning. Capture and decoding run on separate daemon threads, so Whisper
never blocks microphone reads. The two-item audio queue drops the oldest queued
segment if decoding falls behind rather than replaying a long backlog.

The selected MLX model is pinned, materialized in unified memory and warmed once per
listener. Decoding uses FP16, English, temperature zero without multi-temperature
retries, no word timestamps, and no previous-transcript conditioning. Weights stay
resident across standby/mute while the listener object lives. Silent mode blocks
model loading and microphone startup entirely.

Phase 10 upgraded the checkpoint from `whisper-base.en-mlx` to `whisper-small.en-mlx`
so wake phrases survive Whisper more often. `small.en` is the default on this 16 GB
Mac because it still leaves room for `qwen2.5:14b` when Maximus is `ACTIVE`. Override
it without editing code:

```bash
MAXIMUS_WHISPER_REPO=mlx-community/whisper-medium.en-mlx .venv/bin/python -m app.main --voice
.venv/bin/python -m app.main --voice --whisper-repo mlx-community/whisper-medium.en-mlx
```

Capture continues while Whisper, the LLM, tools, and TTS run. Trigger callbacks run on
the decoder worker; ordinary speech enters a bounded two-command queue for the response
loop. Stop/mute invalidates in-flight decoding, and interruption drops queued commands.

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

Activation phrases are checked in `STANDBY` and during speech; sleep phrases only in `ACTIVE`.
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

**Hard mute (unload + mic off, text service stays alive):** `mute microphone`,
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

`query_ollama` streams with bounded waits: 90 seconds to the first token, at most 15 seconds
of silence once the reply streams, 150 seconds per generation and 240 seconds per turn; a
timeout gets its own reply instead of "Ollama is unreachable". Cancellation now
uses an epoch as well as the flag: clearing the flag for a new turn cannot revive an
old stream or speech buffer. The barge-in path calls `request_cancellation(wait_seconds=0)`,
shuts down the active response socket to wake a blocked read, and immediately signals
TTS. It never waits for LLM generation or child reaping. Voice waits on tools are
interruptible too; an already executing tool may still finish and retains its Phase
18.5 execution slot, preventing overlapping/replayed actions.

## Spoken replies (text-to-speech)

Maximus talks back through the macOS `say` command, requesting **Tom** by default.
`get_deep_male_voice()` parses `say -v '?'` and prefers installed Tom, Oliver, Alex,
Daniel, Rishi, Fred, Ralph, then Bruce. `MAXIMUS_TTS_VOICE` is read for each queued
clause, so an installed user override takes precedence, including voices outside that
list. Localized/enhanced names are preserved. The inventory is cached for the process;
restart optional voice mode after installing new voices. If discovery fails or no
recognized male fallback is installed, the clause stays silent. This order reflects
voice preferences: macOS's listing provides no measured pitch/gender metadata. On this
Mac, the November 11 metadata check resolves the default to **Daniel (English (UK))**
because Tom, Oliver and Alex are absent. No voice is downloaded or previewed.

Speech remains local and needs no additional pip packages. Voice selection is lazy;
silent background startup performs no voice discovery or playback. Wake feedback is
“At your service, Sire.” and an accepted spoken request
queues “On it, Boss.” immediately, before model/tool work. These are acknowledgments,
not claims that an action succeeded. Text/system prompts remain neutral, and the
installed daemon stays strictly silent (`MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`).
The optional idle voice alert also uses this guarded speaker; it remains disabled by default.

Acknowledgment speech starts while generation/tools continue. `SentenceStream(fast_start=True)`
releases the first complete 3–4-word phrase without waiting for the following sentence.
The assistant still buffers generated action prose until verification, then streams
verified clauses to the speaker queue. Raw unverified LLM tokens are not spoken;
this preserves truthful Chrome/tool receipts while giving immediate conversational feedback.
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
The discoverable `tests.test_voice_loop` suite also verifies runtime voice changes between
queued clauses and rejects isolated energy spikes before they can authorize a transcript.
Phase 19 adds `python3 -m unittest tests.test_voice_realtime`: synthetic endpoint,
concurrent capture, warm-model, immediate feedback, cancellation-epoch and silent-mode
checks. Guarded fake-say tests enforce a stop-call time under 50 ms. **Sub-second
wake-to-audible-speech is a target, not a measured hardware guarantee**: it includes
endpointing, Whisper decode and native `say` startup. No real microphone/end-to-end
benchmark is claimed by these tests.

Before speaking, `speakable()` strips markdown, emoji, and code ticks, so you hear
"Task complete" rather than "star star Task complete star star".

**Interruption / barge-in.** `"stop"`, `"hold on"`, `"that's enough"`, or a sleep phrase
sets cancellation and calls `tts.stop()` without waiting. `stop()` SIGKILLs the `say`
process group and invalidates/clears queued clauses; Phase 18.5's reaper collects the
child off the capture thread. “Stop” works while active even between spoken clauses.
The worker checks cancellation every 10 ms. Optional media restoration happens on
the speaker worker, never in the hot interruption path.
History callback exceptions are contained so they cannot terminate that worker or skip
cleanup. An unexpected playback wait error kills the owned group and finalizes history
conservatively. Group cleanup also reaches surviving helpers after the leader exits;
the existing ownership registry/reaper collects children without waiting on capture.

An energy surge above a learned TTS baseline can interrupt before transcription:
100 ms of audible output establishes the speaker-output baseline, then two 10 ms onset frames trigger
interruption. This heuristic is **not acoustic echo cancellation**; quiet overlapping
speech may be missed and sudden speaker/noise changes may interrupt unnecessarily.
Startup silence and speaker pauses do not decay the learned baseline. It remains active
through the 500 ms playback tail so trailing audio cannot become a new command.
Keyword recognition still depends on Whisper, so the <50 ms target refers to signaling
`SIGKILL` after detection, not recognizing an arbitrary spoken phrase within 50 ms.

**Interrupted spoken history.** Live voice replies initially save an empty assistant
row, not the unspoken generated answer. `say --interactive=bold` runs through a private
PTY to report word highlighting in memory; none of that text goes into service logs.
Only the prefix before the highlighted word is confirmed. The word currently in progress
is omitted on interruption; a successful, uninterrupted clause exit confirms its full text.
Interruption freezes confirmation immediately, before signaling the process group.
Late PTY output, a late success result, or stale callbacks cannot extend that prefix.
A daemon
history writer updates that exact voice row using the existing SQLite write lock.
Abandoned clause callbacks run on the speaker worker, keeping SQLite scheduling off
the capture/kill path. Queued clauses and conversational acknowledgment padding never
enter answer history. Echo candidates retain full attempted speech only in bounded RAM;
that separate filter buffer is never persisted as spoken history.
Empty final replies are removed; deleted sessions are never recreated. Incognito never
binds a history writer. The six-message retrieval limit is unchanged.

This uses synthesizer progress, not a recording of what the listener heard. If the
native progress format is unavailable/unrecognized, it conservatively retains completed
clauses only. Database contention may delay saving the latest confirmed prefix, but
unspoken generated suffixes are never committed by this voice path. Synthetic tests
cover partial words, cancellation, row/session isolation, and a real **non-audio** child
emitting progress markers; native word highlighting still needs live acceptance.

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
is dropped even if it happens to look like "shut down maximus". The waveform reference starts when
`say` prints its first spoken-word highlight, not when it launches (it sounds about a second later). To tune echo rejection for
your room and speakers, run the explicit [room echo calibration](#calibrating-room-echo).

Whisper also hallucinates freely from speaker audio (`GIF stitch strokes Silence` was a
real field transcript). Those lines share almost no words with the source, so a
similarity filter alone cannot catch them — and sending them to the LLM is what caused
the echo loop. During `say` and for **500 ms after completion or interruption**, every
transcript needs an independent energy onset before it can become a command, including
wake, stop, sleep and mute phrases. Speaker-only capture is discarded before Whisper.
Echo matching still runs first even after an onset. Capture records playback that starts
mid-utterance and all observed clauses, retaining that snapshot through delayed decoding.
The separate 20-second/32-clause recent-text buffer covers recognition lag, with expiry
measured from playback completion. Confirmed ordinary speech may start a fresh turn;
unconfirmed background transcripts cannot trigger wake acknowledgments or tool actions.

```bash
python3 -m unittest tests.test_voice_loop tests.test_voice_history -q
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
Stop the installed services first (**Maximus → Quit Completely**): voice mode refuses to start
while the silent daemon holds its lock, and reopening the app afterwards restores the services.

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
- Saved-session retention: `SESSION_RETENTION_DAYS=30` in `utils/memory.py` (`0` disables);
  applied once in the background at assistant startup. Durable facts are excluded.
- Durable fact policy: `MEMORY_PROMPT` in `models/llm.py`; explicit list/delete tools
  in `utils/tools.py`, backed by `memory/memory_manager.py`
- Neutral persona and final-reply cleanup: `core/persona.py`
- Clarification rules, tool guidance and final replies: `CLARIFICATION_PROMPT` /
  `TOOL_PROMPT` / `FINAL_REPLY_PROMPT` in `models/llm.py`
- Shell allowlist: `SAFE_COMMANDS` in `utils/tools.py`
- Live app directories, aliases, fuzzy matching and fixed system controls: `utils/mac_automation.py`
- Timeouts, browser and terminal lists: top of `utils/mac_automation.py`
- Idle timer, voice alert, conversation logging: top of `app/main.py`
- Wake/sleep phrases, match threshold (0.65), echo filter, Whisper model, audio gating
  (`FRAME_MS=10`, `SILENCE_HANGOVER_SECONDS=0.15`, soft endpoint 0.22 s):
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

Consequential actions require a session-bound confirmation. Named media defaults to YouTube without
asking for a platform, and an explicit platform is respected. Clarifying questions are
reserved for genuinely missing targets. See `CLARIFICATION_PROMPT` in
`models/llm.py`.

## Swarm reasoning and live progress (Phase 20)

Implemented and deployed: **384 Python tests pass**, plus frontend privacy and headless
HUD checks with live synthetic telemetry. The native installer, assistant restart and
web-service reload succeeded; live Unix/SSE and the installed app self-test pass.
Background services retain `MAXIMUS_SILENT=1` and TTS disabled.

Long local reasoning requests (at least 1,200 characters beginning with analyze,
compare, explain, design, plan, review or summarize) use `core/swarm.py`. The dispatcher
splits the current prompt at nearby paragraph/sentence boundaries and collects ordered
draft observations and optional isolated calculation receipts. The existing assistant reconciles those drafts against
the full original request and its unchanged six-message context to produce one answer.
Short requests, Chrome launches and online research retain their existing routes.
Workers receive no saved history, durable facts or host tool access; all host actions remain on
the existing verified single-turn tool path. Incognito remains RAM-only.

The native asyncio scheduler supports **256 simultaneous stateless worker tasks**.
Actual local Ollama inference defaults to **two concurrent requests**, with a six-second
analysis deadline, bounded responses and cancellation cleanup. Partial or unavailable
analysis falls back to the normal reply; the deadline is additional analysis time, not
a faster-response guarantee. Defaults live in `core/swarm.py`; injected async workers
can use a different concurrency up to 256. Phase 21 adds at most two disposable Python
workers across the daemon; ordinary text analysis still needs no child process.

The HUD header displays active workers, execution state and percentage of successful
analysis drafts. This is preparation for final reconciliation, not a claim that models
agree. Token-protected SSE reads short `swarm_snapshot` exchanges over the existing
`/tmp/maximus.sock` every 250 ms while a chat is busy. Metadata contains no prompts,
facts or results; it is isolated by session, expires after 60 seconds and is capped at
64 entries. Browser streams abort when hidden/leaving the page and resume on return.
The WebGL renderer, socket ownership/timeouts and silent deployment remain intact.

`tests/test_swarm.py` exercises 256 simultaneous synthetic workers, ordered aggregation,
timeouts, cancellation, fallback, real Unix telemetry and SSE authentication/framing.
`tests/test_voice_auto.py` feeds synthetic PCM through capture endpointing and checks
Daniel phrase buffering and interruption without a microphone, model or audible output.

## Phase 21: User-Space Sandboxed Agent Execution Mesh

`utils/sandbox.py` exposes:

```python
from utils.sandbox import SandboxManager

receipt = await SandboxManager().execute_python(code, timeout=10.0, max_memory_mb=512)
# {"stdout": "...", "stderr": "...", "exit_code": 0, "timed_out": False}
```

Non-success receipts also include `error`. Timeouts and memory/output violations kill
the owned process group with SIGKILL. Cancellation propagates after killing/reaping the
worker, closing its descriptors and removing its `TemporaryDirectory`. The existing
Phase 18.5 process registry also owns these children during daemon shutdown.

The trusted bootstrap starts a clean base interpreter with `-I -S -B`, applies
`resource.setrlimit`, installs a deny-by-default macOS Seatbelt policy, and only then
executes code received through stdin. No HOME, API keys, inherited handles, site packages
or user Python paths enter the worker. Network sockets (including Unix IPC), child
processes, host signals, Mach services and filesystem writes are disabled. Read access
is limited to the trusted workspace, Python standard library and required system
libraries. These workers are for in-memory calculations, not host automation or package
installation. Python socket blocking/audit hooks provide friendly errors; they are
[not the isolation boundary](https://docs.python.org/3.14/library/sys.html#sys.addaudithook).
Explicit process-info/sysctl/IOKit/NVRAM denies also close macOS operation families that
do not inherit the default deny rule; native process-argument/environment probes use
fake-credential peer fixtures to verify this boundary.

Limits: 64 KiB code, 8 KiB per output stream, two global execution slots, 32–512 MiB
memory (512 MiB default), and at most 30 seconds per direct call (10 seconds default).
CPU, descriptors, file size and core dumps use hard rlimits. Darwin rejects or treats
some memory rlimits as advisory, so a required parent-side native RSS/footprint monitor
checks every 10 ms and kills over-budget workers. Memory can overshoot between samples;
this is bounded user-space execution, not a VM-level hard memory guarantee. The native
Seatbelt API is deprecated; unsupported systems or failed policy/monitor initialization
return errors without running user code. There is no unisolated fallback.

Swarm models may return exactly `{"tool":"execute_python","code":"..."}` for a
calculation; code fences and ordinary observations do not trigger execution. A swarm
run permits four calculations, retains its existing six-second overall deadline, and
reserves time for timeout receipts. Receipt JSON stays valid under aggregation limits.
The final assistant checks errors and exit status and treats generated code/results as
untrusted calculations, never evidence of a host action or proof of numeric correctness.
Incognito inputs/results are not written to disk or saved memory. The six-message memory
window, voice cancellation, Chrome routing, `/tmp/maximus.sock`, HUD lifecycle and silent
background defaults are unchanged.

`tests/test_sandbox.py` runs real disposable children for math/filtering/simulation,
environment and filesystem isolation, native socket/process bypass attempts, memory and
timeout kills, output floods, cancellation, reaping and structured swarm failure receipts.

## Phase 23: Deterministic Backtesting & Replay Engine

Run the included **synthetic** fixture without a model, microphone, browser or live data:

```bash
.venv/bin/python -m core.backtest tests/fixtures/backtest_synthetic.json --features signal --signal signal --seed 17
```

The command prints paths to `data/reports/replay-<content hash>/report.json` and
`report.md`. Both formats publish together via an atomic directory rename; identical
inputs, point-in-time training evidence and configuration produce identical reports on the same Python runtime. Existing
reports are checked rather than overwritten. Reports contain outcomes and predictions,
so they remain local, private runtime data excluded from Git.

CSV headers or JSON records must supply `timestamp`, explicitly selected feature columns,
`actual`, and `outcome_timestamp`. JSON also accepts `{"records":[...]}`. Timestamps need
explicit timezones and normalize to UTC. `timestamp` is the decision time when the
features were available; `outcome_timestamp` must be strictly later. Unsorted input is
sorted; duplicate decision times, missing columns, nested feature values and non-finite
numbers are rejected. Null actuals are unscored. Do not put future-derived values into
selected features: availability must be truthful at the data source. The engine does
not infer whether a mislabeled feature already contains an answer.

```python
from core.backtest import AgentSpec, ReplayEngine

engine = ReplayEngine(seed=17)  # 256 reference agents; regression by default
result = await engine.run(
    "data/history.json", feature_columns=["signal"], signal_field="signal"
)
# For named columns: timestamp_column="observed_at", outcome_column="target",
# outcome_timestamp_column="target_available_at".
```

`DataIngestionEngine.load()` separates targets from immutable feature records. Agents
receive no complete feed, source path, future target timestamp, live graph handle or
saved chat context. A tick's view contains selected current observations, a bounded
past window and its graph snapshot. Explicit future ISO timestamps inside that view
are rejected. Seeds depend only on the configured seed, current decision time and agent
index, never future row counts, outcomes or dataset hashes. Previous outcomes enter the
baseline graph only when their availability timestamp has arrived. Each forecast freezes
before scoring; metrics are released at outcome availability. After the last decision,
the replay clock advances through remaining outcome times without invoking any agents.

Nexus branching is available before a run or while awaiting it:

```python
engine.inject_counterfactual({"features": {"signal": 30}}, tick=1)
# tick is a zero-based decision index, or an exact timezone-qualified decision timestamp.
# Optional graph_nodes: [{"id": "scenario-signal", "properties": {"signal": 30}}]
```

The equivalent CLI option is `--inject 1 '{"features":{"signal":30}}'`. Up to eight
independent branches fork the baseline just before their chosen tick. Earlier predictions
are shared unchanged. Feature overrides affect that observation and subsequent history;
graph node versions persist in the branch. Later supplied observations remain historical
inputs, not a causal simulation of how the hypothetical event would change the world.
A running engine accepts injections only for ticks that have not started. Target
fields, unselected features, future timestamps and oversized events are rejected.
Post-fork historical outcomes are withheld from the alternative agents' graph context.
Branch accuracy compares against a **historical reference**, since actual alternative
outcomes are unknown; branch scores never train agent credibility.

`GraphMemory` stores node/edge versions and tombstones in `data/graph_memory.db`, with
both `observed_at` and `available_at`. Snapshot queries filter both times before selecting
the latest version. A correction recorded later cannot appear in an earlier snapshot.
`fork()` freezes a consistent database revision into a private in-memory branch;
`fork(as_of=...)` and `rollback_to(...)` support temporal snapshots/rewinds. Destructive
rewinds are prohibited on the persistent database. Nested `savepoint()` contexts always
roll back speculative changes. `savepoint(commit=True)` retains successful ticks only
on in-memory branches and rolls back errors/cancellation. Replay never holds a live
graph write lock during agent execution and does not create a live database just to run the synthetic fixture.

The existing `SwarmOrchestrator` schedules 256 logical agents. Groups of 16 run through
the Phase 21 sandbox, with at most two physical workers active. Workspaces live under
`build/replay-workers/`, are removed after execution and contain no feed payloads. The
same native host-file/network restrictions, memory watchdog and owned SIGKILL/reaping
apply. Current strategies are `last`, seeded bootstrap `mean`, one-observation `trend`,
classification `majority`, and `graph` (a selected node's signal property). Configure
them with `AgentSpec(strategy, window, confidence, graph_node, persona)` and `ReplayEngine(agents=...)`.
Classification uses string labels up to 64 characters. These are versioned reference
predictors, not live LLM forecasts or arbitrary strategy scripts; configured confidence
is not calibrated probability of correctness.

Consensus weights multiply configured confidence by the persona's credibility, with a
stable lexical tie-break for classifications. `data/agent_credibility.db` stores immutable
`agent_evidence` and an `agent_credibility` aggregate with `agent_credibility_score`.
Each run freezes evidence whose outcomes were available by its first decision; the
latest global aggregate is never used for historical weighting. Later runs can use
matured training evidence. Same-runtime replay with the same frozen training evidence
is deterministic, and repeated identical observation/target samples do not train twice.
Persona identities include the versioned strategy, index, mode, signal field and seed.
For isolated experiments, pass `credibility_path="data/reports/experiment-credibility.db"`
to `ReplayEngine`; the live synthetic verification uses this separation.

Classification quality is 1 for correct and 0 for wrong. Regression quality is
`1 / (1 + abs(predicted - actual) / max(1, abs(actual)))`. Credibility is
`(1 + sum(quality)) / (2 + samples)`, with two neutral prior samples. Good results
promote weights; poor results demote them. Abstentions and missing targets do not train.
Reports show starting and projected post-run scores; persistent aggregates may also
include later evidence excluded from this historical evaluation. Evidence writes occur
in one short transaction after inference and roll back if report publication fails.

The Butterfly Effect HUD receives compact prediction/actual/delta packets via
`replay_publish` on the existing owned mode-0600 `/tmp/maximus.sock`. Read-only
`replay_snapshot` feeds authenticated `/api/replay` SSE. Regression delta is predicted
minus actual; classification delta is 0/1 mismatch. The ticker displays the delta;
normalized error changes the existing WebGL rings' color and radius, with a canvas
fallback. This shares the existing render loop and honors hidden-page/reduced-motion
behavior. Metrics live in RAM for at most 60 seconds, contain no feed paths or prompts,
and never dispatch chat, model or voice actions. Each socket exchange has a 250 ms
budget; an unavailable HUD disables further delivery without affecting scoring.
Use `--no-telemetry` to run without HUD updates. CLI output reports delivery counts.

Zero-confidence or missing predictions abstain. Reports include participation and labeled
coverage, regression MAE/RMSE/bias or classification accuracy, overall accuracy including
abstentions, Brier score and confusion matrix. Divergence is weighted standard deviation
for regression and one minus winning vote share for classification. JSON also includes
all ordered agent forecasts, frozen credibility weights, branch prediction deltas and
dataset/graph/predictor hashes for reproducibility.

Bounds: 16 MiB feeds, 10,000 parsed rows, 512 replay ticks, 1–256 agents, default 32-row
history/64-node graph view, 40 KiB context and 16 MiB reports. Defaults are 10 seconds per
tick and 120 seconds per run. Failed or timed-out workers abort the run and publish no
partial accuracy report. Cancellation rolls back the branch and drains/reaps all workers.
New replay feeds, graph writes, fixtures, scratch directories and reports stay inside
Maximus. Existing test-temp/install/service-runtime exceptions apply only to the required
regression/deployment commands. Silent background settings remain `1/0/0`.

`tests/test_backtest.py` covers future-data perturbations, delayed graph corrections,
snapshot/rollback, source-graph isolation, 256-agent Nexus repeatability, live injection,
branch contamination, future-trained weight exclusion, idempotent evidence, report
failure rollback, authenticated SSE, real Unix streaming and sandbox cancellation/reaping.

## Phase 24: Commercial Packaging — Core v1.0 Feature Complete

The Core v1.0 milestone packages the existing local assistant, bounded swarm, sandbox,
temporal replay and scenario HUD. The native desktop wrapper keeps its existing bundle
version; the core milestone is not a downgrade of that wrapper.

### Industry swarm packs

| Pack | Analytical roles | Allocation |
| --- | --- | --- |
| `finance` | Quants, Risk Managers, Macro Economists, Compliance Analysts | 64 each |
| `defense` | Red Teamers, Threat Intelligence, Geopolitical Analysts | 86 / 85 / 85 |
| `supply_chain` | Logistics, Climate Risk, Procurement | 86 / 85 / 85 |

Templates live in `data/personas/finance_pack.json`, `defense_pack.json` and
`supply_chain_pack.json`. Each explicitly defines 256 unique IDs, role mandates,
focus areas and regression/classification reference-predictor settings. The loader
accepts a pack ID, its filename or its exact project-local path. Each load validates
schema, count, duplicate IDs/JSON keys, known predictors, finite confidence, size and
path boundaries, then returns an immutable snapshot and content fingerprint. Reloading
picks up valid edits for the next run without changing an active configuration.
Only these three templates are included in source control; all other `data/` content,
including reports, exports and private databases, remains ignored.

```python
from core.swarm import SwarmOrchestrator
from utils.export import export_report

pack = SwarmOrchestrator.load_pack("finance")  # Metadata only; no inference or writes.
swarm = SwarmOrchestrator(timeout=300)          # Default: two concurrent model requests.
result = await swarm.run_pack(
    "Assess the proposed operating plan using the supplied evidence: ...", "finance"
)
paths = export_report(result, title="Operating Plan Review")  # Explicit local export.
```

`run_pack()` is an explicit API; ordinary chat keeps the existing Phase 20 dispatch.
The full supplied brief (up to 12,000 characters) and one role are sent to each worker;
no saved facts/history or host tools are provided. Pack ballots cannot dispatch tools.
Outputs contain support/oppose/uncertain positions, stated confidence, rationale and
issues. Confidence-weighted voting has a deterministic tie rule; invalid, missing or
zero-confidence ballots abstain. Returned coverage and complete/partial/timed-out/failed
status remain explicit. Results stay in RAM until an export is requested. For private
work set `incognito=True`; the export engine rejects private results.

The ordinary six-second scheduler default is preserved. A full 256-role model run needs
an explicitly chosen larger deadline, such as the example above, and may still time out
on local hardware. Live consensus measures agreement across analytical perspectives,
not measured accuracy or professional qualification. No live-model throughput claim is
made by the synthetic tests.

Replay can use the same pack's reference-predictor configuration:

```bash
.venv/bin/python -m core.backtest tests/fixtures/backtest_synthetic.json --features signal --signal signal --pack finance --seed 17
```

Or pass `pack="finance"` to `ReplayEngine`. Packs define all 256 agents and cannot be
combined with an explicit `agents` list or another agent count. Only IDs and bounded
numeric strategy settings enter the Phase 21 workers; role prose never enters temporal
agent views. Replay reports record the pack fingerprint/allocation. These fixed
reference strategies retain Phase 23 temporal isolation and are not industry-trained
forecasting models. Use a separate `credibility_path` for synthetic experiments.

### Executive report export

```bash
.venv/bin/python -m utils.export data/reports/replay-<hash>/report.json --title "Scenario Performance Review"
# Add --format md or --format html for one format; default is both.
```

`ExportEngine().export(...)` and `export_report(...)` accept a live `run_pack()` result,
a replay result envelope, a raw Phase 23 report dict, or a project-local JSON file.
Options include `title`, `audience`, `classification`, `formats` and `output_dir`
(which must stay below `data/exports/`). Returned keys are `md_path` and/or `html_path`.
The engine does not invoke a model or invent an executive conclusion. It presents
source metrics, participation, live role assessments or historical tick results,
Nexus caveats, credibility changes and provenance in a consistent executive format.
Live consensus totals are checked against the supplied assessments. Missing outcomes,
abstentions and partial runs remain visible; counterfactual comparisons are explicitly
historical references rather than observed alternative-world outcomes.

Exports are deterministic for the same input/options and implementation, stored in
`data/exports/export-<hash>/` with mode-0600 files and a mode-0700 report directory.
Both formats publish together by atomic rename. Existing matching files are reused;
tampered files, unsafe paths/symlinks and unsupported formats fail without overwriting.
Inputs are limited to 16 MiB and each rendered format to 8 MiB. Untrusted content is
escaped for both formats. HTML uses inline local CSS, semantic tables, responsive and
print styles, no scripts/assets/network calls, and a restrictive content policy.
Incognito input and envelopes are rejected before any export is created.

Local verification examples (synthetic data, excluded from Git):
[finance replay HTML](../data/exports/export-9d609a013a4a96b8c0bec7c5ab1bedc71a0a372e951063a997da1425eba6e725/report.html),
[finance replay Markdown](../data/exports/export-9d609a013a4a96b8c0bec7c5ab1bedc71a0a372e951063a997da1425eba6e725/report.md), and
[live supply-chain fixture HTML](../data/exports/export-e50aec4ed46a97ca7c050572743a0b847b7f0b3b93d965c1e75d2459c242a0d1/report.html).

### Executive HUD

The Command Center retains every chat/control ID and its existing authenticated IPC/SSE
paths. A separate scenario panel labels Predicted, Historical and Divergence Delta,
with compact numeric formatting, accessible status updates and full-value tooltips.
Pending outcomes remain pending. Swarm progress has its own status strip. Dark/light
palettes, spacing and mobile layouts are refined; the WebGL ring drift behavior,
reduced motion, hidden-page cleanup, GPU-loss fallback and one render loop remain.

`tests/test_export_packs.py` exercises pack validation/reload, 256-role bounded scheduling,
invalid ballots/tool denial, cancellation/deadlines, replay mapping, safe exports,
private guards, provenance, idempotence and atomic failures. The optional
`tests/check_export_browser.js` verifies HTML at desktop/mobile/print sizes without
remote requests; the existing HUD and privacy browser checks cover the polished UI.

## Phase 25: Autonomous Self-Optimization & Hyper-Refinement

`core/hardware.py` samples only during live inference. It reads `sysctl`, `vm_stat`,
query-only `memory_pressure -Q`, and `pmset -g therm`; when pmset lacks Apple Silicon
thermal counters it uses the public `NSProcessInfo.thermalState` API. It uses the greater
of resident occupancy (with free/inactive/speculative pages reclaimable) and the native
pressure query. CPU load is the one-minute runnable load divided by logical CPU count;
thermal severity is an OS signal, not a temperature measurement. Every command has a
350 ms deadline and uses the owned process wrapper. Cancellation waits for bounded probe
cleanup. No sudo, persistent sampler thread, stress command or model restart is used.

Default live `SwarmOrchestrator` and `run_pack()` calls share a process-wide admission
gate across concurrent runs. Pressure **above 85%**, rising swapouts, serious thermal
state or very high CPU load reduces new admission to **one request** on the next sample.
Moderate pressure caps it at two. Recovery requires three healthy samples per added lane,
up to four, with roughly 2 GiB of reclaimable headroom per lane. Samples run approximately
once per second; active requests drain without being cancelled. Unavailable required
counters choose one lane. Sampling is bounded but does not provide hard real-time guarantees.
Custom workers retain their explicit concurrency; deterministic replay keeps its two
physical sandbox workers and its existing 256 logical agents.

`OLLAMA_NUM_PARALLEL`, when provided to Maximus, acts as an additional ceiling (1–4).
**Ollama reads its own parallelism configuration at server startup.** Dynamic admission
does not rewrite a running server's environment, release its already allocated KV cache,
or force four actual GPU lanes on a server configured for fewer. Configure that shared
server separately for the desired maximum; Maximus never restarts it during inference.
See the [official Ollama concurrency documentation](https://github.com/ollama/ollama/blob/main/docs/faq.mdx).
Long local worker prompts are explicitly marked and shortened to a conservative UTF-8
budget, reserving the fixed system prompt, wrappers and output inside the existing 4096
context allocation. Missing text must not be inferred.

`GraphMemory.snapshot()` automatically applies a **2048-byte graph context budget**;
`prune(as_of, byte_budget=..., protected_ids=..., property_keys=...)` exposes the same
routine explicitly. Recent nodes remain readable, and older overflow becomes at most
three namespace clusters with extractive excerpts and **32-dimensional signed hash
vectors**. These deterministic quantized vectors do not require an embedding model and
are not learned semantic embeddings. Compression is lossy and disclosed in its metadata.
Required predictor identities and signal values are protected; irreducibly oversized
mandatory inputs are rejected before inference. Source `graph_versions` are never deleted
by pruning, so historical snapshots and Nexus rollback remain possible.

SQLite `graph_context_cache(cache_key, cutoff_us, payload)` holds at most 32 derived
contexts. Writes invalidate it; savepoints roll back speculative summaries; explicit
RAM time travel clears it. Cache identity includes the source revision, cutoff and budgets.
Nodes, edges and even text going into vectors are validated against the replay cutoff
before summarization. Future versions, outcomes and wall-clock access statistics cannot
influence selection. Graph rows stream through bounded accumulators rather than a full
payload `fetchall()`. Very wide replay observations/history are projected to the selected
signal with an explicit omission manifest; all signal history remains intact. Default
small workloads retain their forecasts. The existing 40 KB replay transport guard remains;
reference predictors do not invoke the language model. These safeguards prevent oversized
context dispatch; they cannot promise every possible workload succeeds or every model's
external server remains error-free.

The Command Center renders **256 reusable particle positions**, driven by aggregate
completed/active/aligned counts. They visualize aggregate progress, not individual agent
identities or independently verified votes. A 48-outcome cubic Bézier trace shows normalized
prediction error, blue for alignment, orange/red for divergence, resetting by run/timeline.
Historical predicted/actual/delta values remain separate and pending outcomes stay pending.
SSE buffers are capped at 8 KiB, server payloads contain only bounded metadata, GPU geometry
and textures are reused, and readers/observers are released on shutdown. No extra animation
loop, full-screen bloom, remote asset or private conversation data is added.

Active work targets **60 fps**, with 30 fps idle/economy pacing after sustained missed
frames or expensive rendering. Reduced-motion, hidden/unfocused-page pause, bounded Retina
resolution, GPU-loss fallback and existing chat controls remain intact. Frame pacing is a
target, not a universal guarantee of native 60 fps or zero GPU load. Repeat-run allocation,
cancellation and GPU-object checks measure retention; they cannot prove the absence of
all leaks in the OS, model server or third-party WebKit/Chrome drivers.

`tests/test_optimization.py` covers native counter parsing, memory/thermal/swap policy,
shared admission and cancellation, prompt/context boundaries, future-data exclusion,
non-destructive compression, cache rollback/bounds, repeated allocations, Nexus signal
preservation and IPC payload limits. `tests/test_optimization_frontend.js` checks malformed
payloads and a 5,000-update bounded trail; the expanded browser check verifies the 256
particle buffer, stable GPU object counts, responsive controls and lifecycle behavior.

The November 13 Phase 25 regression run passed all 516 tests. The signed desktop install
and assistant kickstart both succeeded. The November 15 audit extends the same suite.

## Phase 26: Held-Out Evaluation & Confidence Calibration

`core/evaluation.py` measures replay forecasts on data they were not tuned on. It splits a
versioned dataset by time into a calibration window and a later, held-out evaluation
window. It fits a calibration map on the calibration window only, freezes it, and scores
the held-out window against naive baselines. It does **not** change live chat, the HUD,
`core/pipeline.py` or the confidence they display, which stays an uncalibrated heuristic.

Run the bundled **synthetic** fixtures (no model, microphone, browser or network):

```bash
.venv/bin/python -m core.evaluation --dataset tests/fixtures/evaluation_synthetic_regression.csv \
  --features signal,aux --mode regression --seed 0
.venv/bin/python -m core.evaluation --dataset tests/fixtures/evaluation_synthetic_classification.json \
  --features regime,volume --mode classification --seed 0
```

Options: `--pack finance|defense|supply_chain`, `--signal NAME` (default: first feature),
`--calibration-fraction 0.6`, `--embargo-hours H`, `--folds K` (1–8 expanding walk-forward
folds), `--output-dir DIR` and `--timestamp-column` / `--outcome-column` /
`--outcome-timestamp-column` for renamed columns. Any validation failure exits with status 2
and a single `evaluation: error: …` line on stderr. The CLI never opens a browser, speaks or
touches audio.

**Real data.** No real dataset ships with Maximus, and no real-world result is claimed.
Put your own CSV/JSON inside the project (for example `data/history.csv`; `data/` is
excluded from Git), using the Phase 23 columns, then run the module directly, or use the
Phase 27 benchmark CLI below, which accepts a file from any directory:

```bash
.venv/bin/python -m core.evaluation --dataset data/history.csv --features signal \
  --mode regression --calibration-fraction 0.6 --embargo-hours 24 --folds 3
```

**Dataset versioning.** The manifest records the SHA-256 of the raw file bytes, row count,
feature/timestamp/outcome columns, mode and first/last decision times. `dataset_version`
is the first 16 hex characters of a SHA-256 over that canonical manifest, so changing one
byte of the file changes the version. Parsing reuses `DataIngestionEngine.load()` unchanged.

**Leakage rules.**

- Rows are ordered by decision time and never shuffled.
- Every calibration outcome must be available strictly before the first evaluation
  decision. Any embargo is skipped in addition. Evaluation rows decided earlier are
  purged and counted in the report.
- Each window needs at least 20 labeled rows; otherwise the split raises `ValueError`.
- Walk-forward folds expand: fold *k* calibrates on every row before its block.
- Replays run through the existing `ReplayEngine`. Each fold uses a disposable credibility
  ledger inside a `TemporaryDirectory` and an empty in-memory graph. The calibration replay
  records evidence. The evaluation replay freezes credibility at its first decision, which
  is the end of the calibration window. `data/agent_credibility.db` is never opened.
- Baselines use only labels whose outcome time is strictly earlier than the predicted tick.

**Report fields.** Classification uses histogram binning of `consensus_confidence`: 10
equal-width bins, Laplace-smoothed `(correct + 1) / (n + 2)`, and empty bins fall back to
smoothed global accuracy. It reports accuracy, multi-class Brier score from raw
`probabilities`, raw and calibrated top-label Brier score, ECE and maximum calibration
error, plus raw and calibrated reliability tables. Regression uses split-conformal
intervals: the `ceil((n + 1) × level)`-th smallest absolute calibration residual, clamped
to *n*, at nominal levels 0.5, 0.8 and 0.9. It reports empirical coverage, mean width, MAE,
RMSE and bias. Baselines are persistence (last known target or label) and the calibration
window's mean or majority class. Skill is `1 − swarm/baseline` for MAE, RMSE and Brier
score, and a difference for accuracy. When a baseline metric is 0, skill is `null`. Results
appear for each fold and pooled across folds.

**Determinism and output.** The same dataset bytes, seed and parameters produce a
byte-identical `report.json` and `report.md` with the same `report_sha256`. Timings, peak
RSS, the Python version and the source path go in an unhashed `runtime.json`. The three
files publish atomically to `data/reports/evaluation-<report_sha256>/` through the shared
helper used by replay reports. The 16 MiB cap still applies. An explicit `--output-dir`
may point outside the project; inside it, reports must stay under `data/reports/` or
`build/`. `python -m utils.export <report.json>` renders an executive Markdown/HTML view.

**Limitations.** Calibration applies only to the dataset version and window evaluated.
It is not a general guarantee. Synthetic fixtures do not establish real-world accuracy.
Each window replays from an empty agent history, so the first evaluation ticks lack
calibration-window history. The 512-tick replay limit applies to each window. Reference
agents are deterministic predictors, not live LLM forecasts.

## Phase 27: Real-Dataset Benchmark CLI and HUD Reliability Drawer

Phase 27 turns the Phase 26 evaluator into something you can point at your own history and
read in the HUD. It adds `scripts/run_real_benchmark.py`, two read-only report endpoints and
a **Calibration & Reliability** drawer inside MULTIVERSE MONITOR. Live chat confidence is
unchanged and stays an uncalibrated heuristic. No real dataset ships with Maximus: every
result bundled with this repository comes from synthetic fixtures.

### Benchmark CLI

Run it from any working directory with the project interpreter and a local `.csv` or `.json`
file anywhere on disk (relative paths resolve against your current directory):

```bash
/Applications/MAXIMUS/Maximus/.venv/bin/python /Applications/MAXIMUS/Maximus/scripts/run_real_benchmark.py \
  ~/Documents/history.csv --pack finance --task regression --seed 7 --features signal,aux \
  --calibration-fraction 0.6 --embargo-hours 24 --folds 3
```

`--pack finance|defense|supply_chain`, `--task regression|classification`, `--seed N` (an explicit
integer, `0 <= N < 2**63`) and `--features COL[,COL...]` are required. Optional: `--signal COL`
(default: the first feature), `--calibration-fraction` (0.6), `--embargo-hours` (0),
`--folds` (1), `--output-dir DIR` (default: this repository's `data/reports/`, resolved from
the script location, so the working directory does not matter) and
`--timestamp-column` / `--outcome-column` / `--outcome-timestamp-column` for renamed columns.
Every run uses exactly the pack's **256 personas**; the CLI refuses to publish if the report
does not say so.

**Input.** CSV needs a header row with the timestamp column, every feature column, the outcome
column and the outcome-timestamp column (defaults `timestamp`, `actual`, `outcome_timestamp`):

```csv
timestamp,signal,aux,actual,outcome_timestamp
2021-01-04T00:00:00Z,100.0,0.482,101.732,2021-01-05T00:00:00Z
2021-01-05T00:00:00Z,101.732,0.229,102.994,2021-01-06T00:00:00Z
```

JSON is an array of objects with the same keys (or an object whose `records` key holds that array):
`[{"timestamp": "2021-01-04T00:00:00Z", "signal": 100.0, "aux": 0.482, "actual": 101.732,
"outcome_timestamp": "2021-01-05T00:00:00Z"}, ...]`. Classification outcomes and signals are
labels of up to 64 characters; regression values are finite numbers. The file may be at most
16 MiB.

**Validation (all in memory, before anything is written).**

- Decision and outcome times need an explicit timezone (ISO-8601, `Z` or an offset).
- Decision timestamps must be **strictly increasing in file order**. The CLI never sorts,
  fills or drops rows, and rejects duplicates, naming the first offending row.
- Each `outcome_timestamp` must be strictly later than its own decision time.
- The chronological split needs at least **20 labeled calibration rows and 20 labeled
  evaluation rows** per fold after any embargo purge, and each window may hold at most 512
  rows (use more `--folds` for longer histories).
- Task-incompatible values, missing columns, unknown packs and out-of-range arguments fail the same way.

A failure prints one `benchmark: invalid input: ...` line naming the row or column and exits
with status 2. An evaluation failure prints `benchmark: evaluation failed: ...` and exits 1.
Success prints a compact summary (dataset version and SHA-256, folds, held-out metrics,
baseline skill, `report_id`) and exits 0.

**Isolation and publication.** The input bytes are copied into a per-run `TemporaryDirectory`
under `build/benchmark-inputs/`, and every fold uses a disposable credibility ledger. The run
never initialises user memory or GraphRAG and never opens `data/agent_credibility.db`. Nothing
is created until validation succeeds. Reports publish atomically as
`<output-dir>/evaluation-<report_sha256>/{report.json,report.md,runtime.json}`: a partial run
is never listed, an identical rerun reuses the existing directory, and two identical
concurrent runs converge on it without overwriting. `report_sha256` is a function of the
dataset bytes, seed, pack and parameters only; timings, RSS and the source path live in the
unhashed `runtime.json`.

### Report endpoints

Both routes use the normal token, loopback and Origin checks and send `Cache-Control: no-store`:

- `GET /api/evaluation/reports` returns HTTP 200 and a JSON array of summaries (opaque
  `report_id`, task, dataset version/SHA, held-out size, evaluation dates, pack, seed, persona
  count). Order is stable: newest evaluation window first, then `report_id`. A missing or empty
  directory returns `[]`, and one corrupt report never breaks the list.
- `GET /api/evaluation/reports/{report_id}` returns the canonical report JSON. An unknown,
  malformed, traversal, absolute, encoded or symlinked ID, or an unreadable report, returns
  the same generic `404 {"detail": "Report not found."}` with no path or parser detail.
- **Incognito** (`?incognito=true`, or a valid `incognito-<uuid>` `session_id`) returns `200 []`
  from both routes before any directory or cache access.

Only `data/reports/evaluation-<64 hex>/report.json` is read. The reader (stdlib-only
`utils/evaluation_reports.py`, so the signed desktop bundle can serve it) opens everything
relative to a pinned directory descriptor with `O_NOFOLLOW`, requires a regular file, and
accepts a report only if its canonical bytes hash to its ID. Bounds: 4 MiB per report; a
listing scans at most 4,096 directory entries, parses at most 200 reports and reads at most
64 MiB in total. The installed desktop app points the reader at the installation's
`data/reports`, and `Maximus --self-test` reports and checks that path.

### HUD drawer

**Calibration & Reliability** is collapsed by default and loads nothing until opened; selecting a
report loads its detail. It handles loading, no-reports and failure states and is keyboard
operable. It renders text only (no markup from reports) and uses no CDN.

- Classification: reliability bins (count, confidence, observed frequency) for raw and
  calibrated confidence, ECE, MCE, Brier score and accuracy.
- Regression: nominal coverage, empirical coverage and mean interval width.
- Baseline comparisons and skill, using the report's own names and direction (positive means the
  swarm beat that baseline). Missing values read **Unavailable**; a valid zero stays `0`.
- Scope: dataset version and SHA-256, held-out size and date range, features and pack.
- Every report carries this exact disclaimer: *These results apply only to the historical dataset
  and evaluation window shown. They do not establish reliability on other datasets or future
  outcomes.*
- Entering Incognito clears the drawer and cancels or invalidates pending requests at once; a
  late response never repaints or replaces a newer selection, and nothing loads again until
  you leave Incognito.

### Verification

The full silent run passed **613 tests in 193.0 seconds with no skips or warnings** (594 from
Phase 26, 18 in `tests/test_real_benchmark.py` and one new sandbox regression). The new tests
cover CLI validation, byte-identical reruns, 256 personas, ledger isolation, the report API
(traversal, symlinks, FIFOs, oversized and corrupt reports, auth, Incognito), stale-selection
and Incognito behavior in headless Chrome, and an import check that `app.web_ui` needs no
`core` package.

A synthetic fixture, `tests/fixtures/evaluation_synthetic_regression.csv` (64 rows, version
`7ff77258344aaac3`), run twice with `--pack finance --task regression --seed 7 --features
signal,aux` into separate directories produced the same `report_sha256`
`645e870f1f4abe9d63b3ea4bfd30c1c1bd79ed51ae7d09e48e8cb05c04532b0b` and byte-identical
`report.json` and `report.md`. Combined RSS of the assistant, web service and benchmark
(including sandbox workers) peaked at 149.4 MiB. **These numbers describe synthetic fixtures
only and say nothing about real-world accuracy.**

## Phase 28: Provenance-Aware Watchlists and Threshold-Triggered Briefings

Phase 28 lets you point Maximus at a **local CSV or JSON file** that something else keeps
appending to, state a rule, and get a replay-linked briefing when the rule fires. It reads
only the exact file you approve, never fetches anything from the network and never scrapes.
**A fresh installation has zero watches: nothing is polled and no database exists until you
approve your first one.** Persona credibility updates are not part of this phase; briefings
show the existing prior weights and say so.

```
approved local file -> bounded read -> provenance validation -> delta ingestion
  (AsyncGraphWriter) -> rule crossing -> admitted 256-persona simulation
  -> replay-linked briefing over Unix IPC + authenticated SSE -> MULTIVERSE MONITOR
```

### Feed format

Each observation is one row with two **timezone-aware** ISO-8601 timestamps and one numeric
metric. A missing or naive timestamp, `observed_at` later than `available_at`, or a
non-finite value (`nan`, `inf`, `1e400`, booleans, text) rejects the whole poll with a named
row; nothing is skipped or guessed. Extra columns or keys are ignored.

```csv
observed_at,available_at,price
2026-12-04T09:00:00Z,2026-12-04T09:00:05Z,92.4
2026-12-04T09:05:00+05:30,2026-12-04T09:05:03+05:30,101.2
```

```json
[{"observed_at": "2026-12-04T09:00:00Z", "available_at": "2026-12-04T09:00:05Z", "price": 92.4}]
```

JSON may also be `{"records": [...]}`. CSV must end with a newline: a file that stops
mid-row is reported as `feed_incomplete` and re-read on the next poll, so a writer that is
still appending never produces a half row. Ordinary atomic rewrites (write a temporary file,
rename it over the original) are followed. A symbolic link, FIFO, device, directory or a
parent directory swapped for a link is never read and shows as `feed_redirected`; URLs and
directory scans are rejected. Observations are ordered by `observed_at`; two rows for the
same instant collapse if identical and are a `feed_invalid` conflict if they differ.

### Time and re-arming semantics

- The clock is UTC. A row is visible only when `available_at <= now`; a row available in the
  future simply stays eligible for a later poll. Equality at the cutoff is visible.
- Approving a watch **adopts the rows already visible as history**: no backlog of old
  crossings is launched, and the newest adopted row is the baseline. On an empty file the
  first eligible row is the baseline.
- `cross_up` fires when `previous < threshold <= current`; `cross_down` when
  `previous > threshold >= current`; `delta` when `abs(current - previous) >= delta`
  (delta must be positive). Staying on the same side fires nothing more; the rule re-arms
  the moment the value leaves the threshold. Each distinct consecutive pair is evaluated once.
- A **late arrival** (observed before the newest row already evaluated, but only now
  available) is ingested as evidence and never evaluated, so an issued briefing is never
  rewritten by later history. A changed value for an instant already seen is counted as a
  conflict and ignored.
- Each trigger has a stable identity (a SHA-256 of the watch, rule and the two observations),
  so polls, reconnects, retries and restarts converge on exactly one briefing.

### The briefing

A briefing carries the feed name and SHA-256 prefix, the metric, the rule text and the two
observations with their `observed_at`, `available_at` and values, the pack and seed, the
`replay_id`, the credibility-weighted consensus (position, weighted share, weighted votes), the
top dissenting persona with a short rationale (or an explicit "no dissent"), and the weights
used (`prior`, or `history` with their range and cutoff). The simulation input contains no
random identifiers, so the same window, feed digest, pack, seed and chat session reproduce
the same `replay_id`. The `source` field says whether the run was `live_seeded` or the
labelled `deterministic_baseline` fallback the pipeline uses when local inference is
unavailable, incomplete or past its background deadline. Briefings are not written to the
saved chat.

### Working example

1. Create a file you control, for example `~/data/price.csv`:

   ```csv
   observed_at,available_at,price
   2026-12-04T09:00:00Z,2026-12-04T09:00:05Z,92.4
   ```

2. In the HUD open **MULTIVERSE MONITOR > Watchlist & Briefings** in a saved chat and enter
   the absolute path, metric `price`, pack **Finance**, an integer seed such as `7`, the rule
   **Rises to or above** `100`, tick **I approve Maximus reading this exact file** and press
   **Approve and watch**. The preview shows the exact file and rule first. The existing row
   becomes the baseline.
3. Append an observation (end the line with a newline):

   ```bash
   printf '2026-12-04T09:05:00Z,2026-12-04T09:05:03Z,101.2\n' >> ~/data/price.csv
   ```

4. Within one 30-second poll the watch shows **Simulating**, then a briefing card appears
   (`price: 92.4 -> 101.2 - price rises to or above 100`) with the consensus, the top dissent
   and the replay ID. A badge on the drawer header counts briefings while it is collapsed.
5. Press **Disable** (or **Remove**) to stop it. Disabled watches are not polled.

The same flow over the local API (the token is embedded in the page; every route needs it):

```bash
TOKEN=$(curl -s http://127.0.0.1:8000/ | sed -n 's/.*name="maximus-token" content="\([^"]*\)".*/\1/p')
SID=$(curl -s -H "X-Maximus-Token: $TOKEN" http://127.0.0.1:8000/api/sessions | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["session_id"])')
curl -s -X POST http://127.0.0.1:8000/api/watches -H "X-Maximus-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d "{\"session_id\":\"$SID\",\"path\":\"$HOME/data/price.csv\",\"metric\":\"price\",\"pack\":\"finance\",\"seed\":7,\"rule\":{\"kind\":\"cross_up\",\"value\":100},\"approved\":true}"
curl -s -H "X-Maximus-Token: $TOKEN" "http://127.0.0.1:8000/api/watches?session_id=$SID"
curl -s -N -H "X-Maximus-Token: $TOKEN" "http://127.0.0.1:8000/api/sessions/$SID/watchlist?after=0"   # SSE
curl -s -X PATCH http://127.0.0.1:8000/api/watches/WATCH_ID -H "X-Maximus-Token: $TOKEN" -H 'Content-Type: application/json' -d "{\"session_id\":\"$SID\",\"state\":\"disabled\"}"
curl -s -X DELETE -H "X-Maximus-Token: $TOKEN" "http://127.0.0.1:8000/api/watches/WATCH_ID?session_id=$SID"
```

`approved` must be exactly `true`, unknown fields are rejected, and a watch belongs to the
chat that created it: another chat cannot list, change or see its briefings.

### States in the HUD

Each watch is labelled **Active**, **Simulating**, **Deferred** (with the reason: you are
using Maximus, memory headroom, earlier simulations, or a busy queue), **Catching up**,
**Disabled**, or **Feed unavailable** (with the feed status), and the panel shows empty and
service-unavailable messages of its own. Feed-derived text is rendered as text, never markup.

### Startup, restart and bounds

- The daemon runs one low-cost scheduler thread (poll every 30 s, first poll after 5 s). It
  reuses the background-job admission, the hardware memory budget and foreground
  preemption: while you are talking to Maximus, triggers wait (bounded) and are dispatched
  afterwards. There is no thread or model call per persona or per feed.
- State lives in `data/watchlist.db` (created at your first approval, never committed). The
  cursor advances only in the same transaction that stores the new observations and
  triggers, after the graph write is confirmed. If the daemon stops between detection and
  publication, interrupted triggers return to pending and finish exactly once on restart.
- Limits: 1 MiB and 5,000 rows per feed, 256 new observations per tick, 16 watches (8 per
  chat), 2 simulations in flight, 8 pending triggers per watch, 3 attempts per trigger
  (then an explicit "could not be verified" briefing), the 8 latest rows as the simulation
  window, 200 kept briefings per chat, and SSE frames under the 4,096-byte telemetry limit.

### Incognito

Watches cannot be created, changed or removed in Incognito Mode, and nothing is delivered.
The HUD clears the panel at once, aborts its requests, ignores late responses and makes no
watch request until you leave Incognito. The daemon and web layer answer a private session
before any store lookup or feed access, so a private session causes no feed read, SQLite
write, GraphRAG write, replay persistence or export. Other chats are unaffected.

### Verification

The full silent run passed **670 tests in 218.8 seconds with no skips or warnings** (613
from Phase 27, 56 in `tests/test_watchlist.py` and one desktop self-test case). The new tests
cover CSV and JSON parsing, approval and path safety, redirects and atomic replacement,
partial and hostile input, every timestamp edge, the crossing and re-arm rules, graph ingest
failures, failed commits, restart recovery, deduplication, a real 256-persona run through
`SwarmJobs` and the pipeline, byte-identical replays in independent roots, foreground
deferral, bounded work, the scheduler, the IPC and HTTP boundaries, Incognito isolation, the
desktop-bundle import check, and a headless-Chrome run against an isolated real server that
shows a fixture-triggered briefing arriving over authenticated SSE.

Isolated fixture smoke (real scheduler, `SwarmJobs`, pipeline and 256-persona swarm; ballots
come from an injected worker, 32 lanes of 0.4 s each, so **no language model ran**; finance
pack, seed 7, `cross_up` 100): the baseline row (90.0) produced no trigger; appending
101.0 was detected 0.08 s after the poll and a 256-persona run finished in 3.4 s with a
verified replay and a support consensus (75.4 % weighted share, weights = prior 0.5) and a
dissent from `finance-compliance-003`. Further polls and two SSE reconnects still showed
one briefing. A held foreground slot deferred the next crossing (`foreground_active`, no job
started) and releasing it dispatched it. Foreground HTTP and IPC requests stayed responsive
during the run (HTTP p95 under 5 ms, IPC p95 1.4 ms, worst single request 13.5 ms, versus a
7 ms p95 when idle). Combined RSS of the installed assistant (42.7 MiB), installed web
service (61.8 MiB) and the isolated process hosting the fixture (90.8 MiB) peaked at
**195.3 MiB**, sampled every 0.5 s over 32 s; the isolated process contains both daemon-side
and web-side parts, so the sum is an upper bound. With a real local model the 256 personas
share two inference lanes, so a real run is much slower and may fall back to the labelled
baseline. **These figures describe a synthetic fixture and say nothing about real feeds or
forecast accuracy.**

## Phase 29: Leakage-Safe Credibility Evolution and Regime Diagnostics

Phase 29 lets a live decision earn (or lose) credibility from a **real outcome that you resolve
explicitly**, and lets the next decision use only what the system knew when it was made. Nothing
is inferred: a persona is scored only against the forecast target that its own decision froze at
decision time, using an outcome you supply. **A fresh installation has no credibility store; it is
created by the first successful resolution and never by a read, the HUD, or a decision.**

```
decision with a frozen target (job route `forecast` or a watch `horizon_seconds`)
  -> immutable replay (target, regime and decision time in the hash-protected provenance)
  -> you resolve it:  scripts/resolve_outcome.py resolve ...   (append-only, one transaction)
  -> per-persona hit/miss evidence (live tables, separate from backtest evidence)
  -> later decisions: reliability multiplier from evidence accepted at or before their cutoff
  -> read-only diagnostics: /api/credibility/* and MULTIVERSE MONITOR > Persona Reliability
```

### Two scales, kept apart

* **Legacy credibility score**: 0 to 1, **0.5 is neutral** (no backtest evidence). It comes only
  from backtests and held-out evaluations (`agent_evidence`) and is unchanged.
* **Reliability multiplier**: **0.5 to 1.5, 1.0 is neutral**. It comes only from outcomes you
  resolved on live decisions (`live_evidence`). No evidence means exactly 1.0 and the replay is
  byte-identical to a Phase 28 replay. A *measured* neutral (a persona that is right half the
  time) also shows 1.0, but diagnostics label it `measured`, never `none`.

A persona's vote is `credibility score x reliability multiplier x confidence`, applied once. The
backtest consensus still rejects weights above 1.0; the multiplier is validated separately.

### The weight formula and defaults

```
age      = decision cutoff - outcome observed_at            (microsecond integers)
w        = 0.5 ** (age / 90 days)                           exponential decay toward neutral
shrunk   = (sum(w * hit) + 10 * 0.5) / (sum(w) + 10)        10 neutral pseudo-observations
multiplier = clamp(0.5 + shrunk, 0.5, 1.5)
```

A regime estimate is **pooled toward the persona's own rate** (5 pseudo-observations at that
rate), so a regime's samples are never counted on top of the persona-wide ones. A regime with no
evidence uses the persona-wide value and reports `evidence: none`. Evidence older than 8
half-lives is not read; at most 100,000 rows are read per decision (about 0.22 s at that cap).
Constants live in `core/credibility.py`.

### What a decision freezes, and what can be scored

A decision is scorable only if it **fixed its target when it was made**. Two ways to do that:

* **Job route** (`POST /api/swarm/jobs`): add a `forecast` object (background predictions only;
  chat messages reject it with 422, and it is refused in Incognito Mode).
* **Watches**: an optional `horizon_seconds` (60 to 2,592,000) on a `cross_up` or `cross_down`
  watch. The decision then forecasts that the crossing *still holds* at the horizon
  (`at_or_above` the level for `cross_up`, `at_or_below` for `cross_down`).

```json
{"metric": "price", "comparison": "at_or_above", "threshold": 100,
 "evaluate_at": "2026-12-05T09:00:00Z", "window_seconds": 3600, "unit": "USD", "regime": "rising-calm"}
```

| Field | Rule |
| --- | --- |
| `metric` | letter first, up to 32 letters, digits or underscores |
| `comparison` | `above`, `at_or_above`, `below`, `at_or_below` |
| `threshold` | finite number |
| `evaluate_at` | ISO-8601 with timezone, after the decision and within 366 days |
| `window_seconds` | 0 to 2,592,000 (default 3600): how long after `evaluate_at` an outcome may be observed |
| `unit`, `regime` | optional; `regime` must be one of the labels below, otherwise it is derived |

The target and the regime are written into the **hash-protected provenance of the replay**, so
they cannot be changed afterwards, and every persona sees the target in its brief
(*"Answer support for yes, oppose for no, uncertain to abstain"*). Scoring is directional: a
persona that voted `support` is right if the outcome satisfies the target, `oppose` is right if
it does not. **`uncertain`, unavailable and invalid ballots are skipped, never scored as
misses**, and consensus agreement creates no evidence by itself.

Never scored: fallback `deterministic_baseline` replays, counterfactual targets, Incognito
decisions, comparison observations, corrupt or unverifiable traces, and any older replay that
never fixed a target (those stay in the ledger untouched and show as **unscorable**).

**Regimes** are a bounded label computed from the decision's own observations (the last eight
at or before the cutoff): `unknown`, `flat-calm`, `rising-calm`, `rising-volatile`,
`falling-calm`, `falling-volatile`, `ranging-calm`, `ranging-volatile`. `unknown` is valid
(fewer than three numeric observations). The label never depends on the later result.

### Resolving an outcome

```bash
.venv/bin/python scripts/resolve_outcome.py resolve REPLAY_ID \
  --metric price --value 104.2 \
  --observed-at 2026-12-05T09:00:30Z --available-at 2026-12-05T09:01:10Z \
  --source close-feed [--unit USD] [--evidence-sha256 HEX64]
.venv/bin/python scripts/resolve_outcome.py status REPLAY_ID
```

`REPLAY_ID` is the 64-character ID at the end of the prediction reply (or on a watch
briefing). Required fields: `--metric` (must equal the target's), `--value`, `--observed-at`
(when the value was observed), `--available-at` (when it became knowable) and `--source` (a
short label, not a path or URL). Timestamps need a timezone. Output is one line of JSON with
no raw payloads. Exit status: `0` recorded, duplicate or status; `2` rejected; `3` conflict;
`1` unexpected. `--ledger` and `--credibility` point at relocated stores inside the project;
a rejected request never creates the credibility store.

**Eligibility rules** (all in integer microseconds, checked before anything is written):

| Rule | Outcome |
| --- | --- |
| the decision's time is `max(cutoff, real time it was made)` and must not be after acceptance | `order` |
| `observed_at` is **strictly after** the decision (a decision never consumes its own outcome) | `order` |
| `observed_at <= available_at` | `order` |
| `available_at <= accepted` (a future-dated outcome is rejected) | `future_dated` |
| `observed_at` lies in `[evaluate_at, evaluate_at + window_seconds]` | `order` |
| metric and unit match the target | `incompatible` |
| finite value, valid timestamps and a short source label | `invalid_outcome` |

Acceptance time is the real clock when you resolve. A later decision uses a resolution only if
`accepted <= its cutoff` (**inclusive**), so a late import never changes what a replay says it
knew, and evidence observed but not yet accepted is invisible until it is accepted.

**Retries and conflicts.** A resolution is one atomic transaction (the resolution and every
persona's evidence together; nothing is held across inference). Repeating the same outcome is
`duplicate` and changes nothing. A *different* outcome for the same decision is a `conflict`
(exit 3): the accepted one is never overwritten. Concurrent duplicates record exactly once.
A resolution is append-only; the replay itself is never modified.

### Diagnostics (read-only)

All three routes need the page token (`X-Maximus-Token`), a saved chat's `session_id`, and answer
`{"private": true, ...}` with no store access at all for Incognito (`incognito=true` or an
Incognito session). An unknown session is 404, bad parameters are 422. They never create a
file: with no credibility store they report `evidence: none` for every persona.

| Route | Purpose |
| --- | --- |
| `GET /api/credibility/personas?session_id&pack&cutoff&regime&sort&limit&offset` | one page of a pack's personas |
| `GET /api/credibility/personas/{persona_id}?session_id&pack&cutoff` | one persona: persona-wide and all 8 regimes |
| `GET /api/credibility/replays/{replay_id}?session_id` | where one decision stands |

`pack` is `finance`, `defense` or `supply_chain`; `cutoff` (optional ISO time with timezone,
never in the future) asks what was known then; `regime` filters to one label; `sort` is `id`
(default), `multiplier_desc`, `multiplier_asc` or `samples`, always tie-broken by persona ID;
`limit` is 1 to 100 (default 50) and `offset` 0 to 256. Pages are bounded (256 personas per
pack) and ordering is stable.

A persona row carries `persona_id`, `role`, `evidence` (`none` or `measured`), `samples` (eligible
sample count), `effective_samples`, `multiplier`, `hit_rate` (the shrunk rate, 0 to 1, 0.5 neutral),
and `latest_resolution_at`. The envelope adds `cutoff`, `pack {id, sha256}` (the pack version
that evidence is keyed to), `regime`, `scale {multiplier: 0.5..1.5 neutral 1.0, hit_rate: 0..1
neutral 0.5}`, `model` (half-life, strengths and formula), `eligible_samples`,
`latest_resolution_at`, `total`, `offset`, `limit` and `next_offset`. `state` is `ok` or
`unavailable` (the store could not be read: neutral defaults are shown and labelled, never as
evidence). A replay reports `state`: `resolved`, `unresolved`, `unscorable`, `ineligible`,
`corrupt` or `unavailable`, its pack, cutoff, regime, when an outcome is due, and the weights it
**actually used** (`credibility` on the 0.5 scale, `reliability` on the 1.0 scale, each with its
basis and cutoff), read from the stored replay, so an old replay always shows its original
weights. No source label, evidence digest, raw outcome value or file path is ever returned, and a
replay lookup never returns another chat's briefing content.

The same data is available over daemon IPC (`credibility_personas`, `credibility_persona`,
`credibility_replay`; 404 unknown, 422 invalid, private answered first).

### HUD: MULTIVERSE MONITOR > Persona Reliability

A read-only drawer: pick a pack, regime, order and optional "as of" time, page through the 256
personas, open one for its persona-wide value and an 8-row regime table, and look up a replay ID
(a watch briefing card has an **Inspect reliability** button). States are honest: *no resolved
outcomes yet* (every persona is 1.000 neutral and says "no evidence"), *no regime evidence* (the
persona-wide value is shown and labelled), *unresolved*, *unscorable*, *unavailable* and *error*.
In Incognito the drawer decides before any request, clears at once, aborts anything in flight,
disables its controls and discards late responses; nothing is stored in the browser.

### The briefing shows its weight basis

A watch briefing now carries `reliability {basis, min, max, regime}` (`neutral` or
`live_resolved`, on the 1.0 scale) next to the existing `weights` (the 0.5-scale score), and
`forecast {state: scorable | unscorable}`. The replay's provenance records the multipliers'
cutoff, sample count and half-life.

### Storage and bounds

`data/agent_credibility.db` gains two append-only tables, `live_resolutions` and
`live_evidence`, created by the first resolution (a pre-Phase-29 database is migrated additively;
a foreign database is refused untouched). Backtest and held-out evidence stay in
`agent_evidence`; a backtest or evaluation never writes live evidence and never reads it.
Cutoff queries use indexes `(pack, accepted)` and `(pack, persona, accepted)`, are ordered
deterministically and capped at 100,000 rows; there is one bounded read per decision and no
per-persona history scan. No write transaction spans inference or an IPC wait.
`verify_integrity()` detects a resolution whose evidence count differs from what it recorded.

### Older replays

A replay recorded before Phase 29 (or without a target) is preserved byte for byte and shown as
**unscorable**; no target is ever invented for it. With no live evidence and no target a Phase 29
decision produces the same replay ID as Phase 28 (checked against the Phase 28 commit).

### Working example: decision, explicit outcome, diagnostics, next decision

This is the output of the isolated fixture smoke (real clock, real HTTP routes, daemon IPC,
`SwarmJobs`, the pipeline, a 256-persona finance swarm and the documented CLI; ballots come
from an injected deterministic worker, so **no language model ran**). All state lived in a
temporary directory that was deleted afterwards.

1. **Fresh install.** `GET /api/credibility/personas?session_id=...&pack=finance` answered 200
   with `evidence: none`, 0 eligible samples and every persona at multiplier **1.0**; the
   credibility store did not exist afterwards.
2. **Decision A** (`POST /api/swarm/jobs` with
   `forecast = {metric: price, comparison: at_or_above, threshold: 100, evaluate_at: +5 s, window_seconds: 120}`):
   frozen cutoff `2026-12-04T06:43:54.763792Z`, regime `rising-volatile` (derived from the three
   observations 90, 95, 101), 256 personas voted with the neutral multiplier (basis `neutral`,
   1.0 to 1.0), and the store still did not exist. The reply ended with the replay ID
   `c3740fd82fb4f8c7e7bc0a4ef3e5c9e1e6262a91821529168991d3f8b515ef88`.
   `GET /api/credibility/replays/<id>` said `unresolved`.
3. **Resolve it** once the real clock passed `evaluate_at` (timestamps rounded here):

   ```bash
   .venv/bin/python scripts/resolve_outcome.py resolve c3740fd8...ef88 \
     --metric price --value 104.2 --observed-at 2026-12-04T06:44:00.4Z \
     --available-at 2026-12-04T06:44:00.9Z --source smoke-close-feed
   ```

   Exit 0: `{"status": "recorded", "truth": true, "scored": 256, "skipped": {"abstained": 0,
   "invalid": 0, "unavailable": 0}, "regime": "rising-volatile", "accepted_at":
   "2026-12-04T06:44:00.917898Z", ...}`. Repeating the command: exit 0, `duplicate`, nothing
   changed. The same decision with `--value 50`: **exit 3, `conflict`**, nothing overwritten. The
   replay now read `resolved`, and its stored bytes were identical before and after (the ledger
   still verified it).
4. **Diagnostics.** 256 eligible samples; `finance-compliance-001` (it had voted support, and the
   target held): persona-wide `hit_rate` 0.5455 and multiplier **1.0455**, which is
   `(1 + 10 x 0.5) / (1 + 10)`; in regime `rising-volatile` 1 sample and multiplier **1.1212**
   (`pooled toward its own rate, (1 + 5 x 0.5455) / (1 + 5)`); the other seven regimes
   `evidence: none` and showed the persona-wide value. Asking **as of decision A's cutoff** gave
   `evidence: none`, 0 samples, because the outcome was accepted after that moment.
5. **Decision B** (same forecast, `as_of` now, which is after the acceptance time): basis
   `live_resolved`, 256 personas with evidence, multipliers **0.8788 to 1.1212**, regime
   `rising-volatile`. A persona that had been right voted `0.5 x 1.1212 x 0.75 = 0.4205`; one that
   had been wrong voted `0.5 x 0.8788 x 0.75 = 0.3295` (the product check held, applied once).
   Weighted support came to 67.14 % instead of 66.80 % with neutral weights. The consensus
   position stayed `support`, and its recorded weighted votes matched the per-persona weights.
   Decision A's replay was still byte-identical afterwards and still reported its original
   neutral weights.
6. **HUD.** Headless Chrome against that isolated server opened *Persona Reliability*, showed
   the persona-wide and regime breakdown, looked up replay A (*Resolved*), and logged no errors.

During the two runs (about 3.4 s each) foreground HTTP stayed responsive: `/health` p95
3.6 ms, `/api/sessions` p95 3.7 ms and the diagnostics page p95 13.2 ms (idle: 3.2, 3.8 and
8.0 ms). Combined RSS of the installed assistant (42.75 MiB), installed web service (62.31 MiB)
and the isolated process hosting the fixture (89.19 MiB) peaked at **194.25 MiB**, sampled every
0.5 s over 11.4 s; the isolated process holds both daemon-side and web-side parts, so the sum
is an upper bound. **These figures describe a synthetic fixture and say nothing about real
feeds, real outcomes or forecast accuracy.** With a real local model the personas share two
inference lanes, so a real run is much slower.

### Verification

The full silent run passed **752 tests in 163.4 seconds with no skips or warnings** (670 from
Phase 28, 72 in `tests/test_credibility_live.py`, eight watch-horizon cases in
`tests/test_watchlist.py`, one backtest case and one desktop asset case). The new tests cover
the multiplier math, decay, floors, ceilings and sparse regularization, regime assignment,
the frozen target, every eligibility boundary (exact cutoff, late import, future-dated,
self-consumption, window), duplicate and conflicting resolutions, concurrent duplicates,
partial-write rollback, a killed writer, bounded reads at 100,000 rows, byte-identical
decisions in independent roots, the Phase 28 golden replay ID, backtest and evaluation
isolation from live evidence, the CLI exit codes, the IPC and HTTP boundaries, Incognito
decided before any store access, a fresh install that creates no file, the desktop-bundle
import check, and a headless-Chrome run of the drawer. All of it uses temporary directories,
`:memory:` stores or injected clocks, and a guard fails any test that opens the real
credibility store before SQLite can open it.

## Phase 30: Multi-Pack Counterfactual Stress Testing and Executive Report Export

Phase 30 answers one question: *if this operational baseline changed in this specific, hypothetical
way, how would the finance, defense and supply-chain packs respond, and where do they disagree?*
You define a baseline and one to four shocks in **MULTIVERSE MONITOR > Stress Test**, the three packs
(each with its own 256 personas) answer the same question for the baseline and for every shock, and
you inspect what changed inside each pack. **Nothing here is evidence.** A hypothetical run never
becomes live credibility evidence, never resolves an outcome, never writes a saved chat, advances a
watch or reaches the live graph, and every export says: *These are hypothetical scenario
comparisons. Actual outcomes are unknown.*

```
baseline (frozen) ─┬─> pack 1 baseline ─> shock A ─> shock B ...   (one pack at a time, one branch at a time)
                   ├─> pack 2 baseline ─> shock A ─> shock B ...
                   └─> pack 3 baseline ─> shock A ─> shock B ...
every branch of a pack: same 256 personas, same frozen weights and cutoff, same random draw per persona
matrix: pack x scenario  ->  support-share change (pp), consensus flip, participation, personas changed
export: the same immutable comparison -> report.md + report.html (explicit, deterministic, offline)
```

### A working example (HUD)

1. Open a chat, then **Stress Test > Load sample**. The sample fills:

   ```
   baseline (oldest first, each row has a timestamp)
     lead_time_days 4.0 4.2 4.1 4.4 4.3 4.5      unit_cost 100 101 100.5 102 101.5 102     capacity 900 910 905 900 895 900
   units          {"lead_time_days": "days", "unit_cost": "USD", "capacity": "units_wk"}
   headline metric lead_time_days        seed 7        execution: Live seeded        packs: all three
   shock supplier-delay      lead_time_days  add             10       days      (4.5 -> 14.5 days)
   shock procurement-cost    unit_cost       percent_change  15       percent   (102 -> 117.3 USD)
   shock control             lead_time_days  add             0        days      (a no-op)
   ```

2. **Run comparison.** Progress reads `Branch n of 12` (3 packs x (1 baseline + 3 shocks)); **Cancel**
   stops it between and during branches.
3. Read the matrix (packs down, scenarios across; each cell shows the scenario support share and
   the change in percentage points against that pack's own baseline). Press Enter on a cell for the
   bounded detail: personas changed, position transitions (for example `oppose -> support: 31`) and
   the first 64 changed personas. The panel also shows the cutoff, seed, execution source, the
   changed inputs with their units, material disagreement between packs, and any missing data.
4. **Export this comparison** writes `data/exports/export-<64 hex>/report.md` and `report.html`.
   Exporting again keeps the same reference and the same bytes.

The **control** shock proves the pairing: its baseline and scenario briefs are byte-identical, so
every persona votes exactly as it did in the baseline and the change is `0.0 pp` with `0 of 256`
personas changed.

### Shock syntax and units

A shock is data, never code. Each change names a metric from the baseline, an operation from a
fixed allowlist, a number and a unit. Everything else is refused.

| Operation | Unit you must give | Meaning |
| --- | --- | --- |
| `add` | the metric's own unit | `current + value` |
| `set` | the metric's own unit | `value` |
| `scale` | `ratio` (0 to 1000) | `current x value` (1.2 means 120% of the current value) |
| `percent_change` | `percent` (-100 to 1000) | `current x (1 + value / 100)` (20 means +20%, **not** 20 percentage points) |

`ratio` and `percent` are reserved and cannot be a baseline metric's unit. A bare `%`, a mismatched
unit, an unknown metric, a duplicate shock id or metric, a non-finite number, a cutoff in the
future, a baseline row after the cutoff, or a row carrying a target or outcome field is refused with
a stable code (`ambiguous_percentage`, `incompatible_unit`, `unknown_metric`, `duplicate_id`,
`future_evidence`, `invalid_request`, `too_large`, `invalid_operation`, `invalid_unit`). Changes apply
to the latest observation only.

**Limits.** 1 to 3 packs, 1 to 4 shocks, 1 to 4 changes per shock (one per metric), 1 to 24 baseline
rows, 1 to 8 metrics, labels up to 80 characters, request up to 48 KiB, a result up to 512 KiB, 64
changed personas per cell detail, eight pending jobs, two workers, a finished comparison readable for
one hour (five minutes in Incognito Mode).

### What the matrix means

| Number | Definition |
| --- | --- |
| support share | weighted support votes / all weighted votes of the branch (support + oppose + uncertain) |
| change (pp) | (scenario support share - baseline support share) x 100, always the support position |
| consensus | the position with the most weighted votes; an exact tie reports `uncertain` (tied) |
| flipped | the consensus position differs; **reversed** means support and oppose swapped |
| personas changed | personas with a valid ballot on **both** sides whose position differs / personas with a valid ballot on both sides |
| participation | personas with a valid, positively weighted ballot / 256 |

An abstention is a valid `uncertain` ballot; a missing ballot (invalid or unavailable) is not a
ballot and never counts as a vote or as a change. A cell where any ballot is missing is `partial`;
a cell whose branch failed, carried no weight, or differs in pack version, units, signal, cutoff,
ballot source or random stream is `failed` or `incomparable` and shows `n/a`, **never zero change**.
Personas are matched by id **within a pack only**. Two packs *materially disagree* about a scenario
when one flips and another does not, or when their changes differ by 10 percentage points or more.

### Execution sources and deterministic replay

Every comparison names where its ballots came from, and the branches of one pack never mix sources:
`live_model` (the local model), `recorded` (replayed from the comparison ledger, nothing run),
`injected_worker` (a test worker) and `deterministic_reference` (a seeded reference forecaster used
when the local model is unavailable, too slow or incomplete; the downgrade is listed with its
reason). The reference forecasts the headline metric from its own history only, so a shock to a
*different* metric does not move it; live and injected-worker ballots see every changed input.

The random draw of a persona is separate from the scenario: every branch of a pack shares one
stream (`stress-v1`), so the only difference between two branches is the input. Identical request
(cutoff, seed, packs, signal, units, baseline, shock ids, labels and changes) and the same ballot
source give the same `comparison_id`, the same matrix and byte-identical files. Re-running a
`live_seeded` comparison with `Recorded runs only` replays the stored branches; a branch that was
never recorded is a failed cell. Branch traces go to a separate `data/stress_replay.db` (created
by the first comparison, never by the HUD opening) with `provenance.hypothetical`; the resolver
refuses them (`hypothetical`) even when their replay id is supplied directly.

### Frozen inputs, Incognito and exports

Per pack, the baseline, pack version, regime, legacy credibility scores, reliability multipliers (read
read-only at the cutoff, so later resolutions never change a finished comparison), cutoff and
simulation configuration are frozen before the first branch. In **Incognito Mode** a comparison
runs entirely in RAM (no credibility store is read, no ledger is created) and **cannot be
exported**: the web layer answers 403 before any daemon call, the daemon refuses it on the job's
own privacy, and the exporter refuses it before any file system access. Leaving Incognito, changing
chats or refreshing clears the panel and releases the private result.

Exports reuse the existing exporter: deterministic Markdown and standalone offline HTML (no script,
no external resource, locked-down content policy), user text escaped, published atomically inside
`data/exports` and idempotent under concurrent identical requests. They exclude timings, job ids
and absolute paths.

### Measured on a fixture, and what that does not show

An isolated run (two real processes, the daemon role and the web role, the actual HUD in headless
Chrome, every store a temporary one) used an injected ballot worker, seed 7, three packs and four
shocks: 3 baselines and 12 scenario branches, 15 unique traces of 256 personas, each pack's baseline
executed once and reused. Finance under the *Lead time 40 days* shock moved from 67.6 % to 66.0 %
support (-1.6 pp, no flip) with 124 of 256 matched personas changed; the no-op control read `0.0 pp`,
`0 of 256`. Running the identical request twice and exporting each gave the same reference and
byte-identical files (`report.md` sha256 `1f444ecf...`, `report.html` sha256 `5efd5f33...`). A second
run through the real HTTP and daemon boundary with every pack forced to the reference forecaster
labelled `deterministic_reference` for all three packs, listed three downgrades and moved support
by -27.0, -26.6 and -27.0 pp for a +10 day delay, with the no-op still exactly zero. While the first
comparison ran (about 4 s each), foreground `/health` answered 324 requests with a p95 of 1.96 ms
(median 0.95 ms, max 3.29 ms); the daemon and web processes together peaked at 118.3 MiB RSS
(daemon 50.2, web 68.1; the browser is not counted), and the installed assistant and web service sit at
42.52 and 61.56 MiB. **These numbers describe a synthetic worker whose ballots are a hash of the
brief; they say nothing about how the real model, real feeds or real outcomes behave, and a
comparison with the local model (256 personas x 4 branches x 3 packs sharing two inference lanes)
was not run.**

### Verification

The full silent run passed **805 tests in 211.9 seconds with no skips or warnings** (752 from
Phase 29, 52 in `tests/test_stress.py` including the duplicate-timestamp regression, one desktop
asset case). The new tests cover the request contract (ambiguous percentages, units, unknown
metrics, duplicate ids, non-finite numbers, size, future evidence, reserved row fields, hostile
text as data), a hand-calculated matrix (consensus reversal, ties, missing ballots, zero
participation, incompatible units, a failed cell never read as zero), three packs with one
baseline each and matched random draws, exact transformations, a no-op with zero divergence,
frozen cutoff-correct weights that later resolutions cannot change, recorded replay, fallback,
cancellation, bounded progress and queue, ownership and token/origin checks, 403 and 404 mapping,
Incognito refusal before any I/O and RAM-only runs, the exporter (deterministic bytes, escaped
labels, offline HTML, atomic and concurrent-safe publishing, confinement, refusal of malformed
or tampered inputs), the resolver refusing a hypothetical trace even when it is planted in the live
ledger, the web process importing no `core`, and a headless-Chrome test of the actual drawer that
checks every displayed number against both exported files, stale-response rejection, mode and chat
changes, Incognito and a phone layout. All of it uses temporary directories, `:memory:` stores or
injected clocks. `tests/isolation.py` (installed in nine existing test modules and carried into
child processes) points the reports, exports, graph and chat-database defaults at temporary
equivalents and makes any SQLite open under the real `data/` directory raise; the earlier suite
had read `data/graph_memory.db`, written scratch under `data/reports` and `data/exports` and opened
the saved-chat database in two tests.

## Phase 31: Ollama Abort Measurement and Power-Aware Native HUD Telemetry

Phase 31 measures what a barge-in stops and when, one event at a time, on real hardware with the real
local model, and makes the native HUD report its own frame cadence together with the power and display
conditions it ran under. It hardens the request-scoped cancellation path against the races the
measurement exposed. It does not make the model runner release faster: that point is inside Ollama's
runner, and the measurement shows that the client cannot move it.

### What changed

- **Cancellation correctness (`models/llm.py`).** A streamed chunk that is parsed after its request was
  cancelled is dropped before its text reaches the speaker callback, the reply or a tool call. A chunk cut
  in half by the cancel's own socket shutdown ends as a cancellation instead of a malformed-stream error. A
  completed reply that races a cancel is not delivered. The TCP connect is bounded to 2 s, so a stalled
  connect cannot hold an inference lane for the whole 15 s request budget. Per-request cancellation,
  concurrent independent requests, admission release and the immediate playback flush are unchanged.
- **HUD telemetry (`ui/static/hud.js`).** `window.__MAXIMUS_HUD_TELEMETRY__.snapshot()` reports, per stage,
  the animation callbacks the HUD received, the frames it drew, deliberate skips (the idle 30 FPS budget),
  callbacks later than 25 ms and 50 ms, opportunities missed against 60 Hz, draw CPU and fixed histograms,
  plus a bounded ring of the last 512 draw times. Recording only writes into preallocated arrays, and the
  scheduling, idle, hidden-window, reduced-motion, fallback and detail-level behaviour is unchanged.
- **Probes.** `tests/check_native_barge_in.py` labels every endpoint as direct, read from the server log
  (`observed_at`) or a proxy, attributes each log event to the cancelled request by its runner task, and
  can run on its own isolated Ollama server. `tests/check_native_hud_cadence.py` measures probe callbacks,
  HUD callbacks and HUD draws separately in all five active stages and idle, alongside a native display
  link, the power source, Low Power Mode and the display's refresh capability, and gives one of four
  verdicts. `tests/probe_support.py` holds the shared statistics, log attribution, power and memory readers
  and the fixed acceptance criteria.

### How to reproduce

Run these from the project root, one at a time. They need the desktop session (a window, the display link and
`pmset`) and a local `qwen2.5:14b`; they use file-only speech, synthetic voice onsets and temporary
directories, and never read or change the volume or power settings.

```bash
MAXIMUS_SILENT=1 MAXIMUS_TTS=0 MAXIMUS_DUCK=0 .venv/bin/python tests/check_native_barge_in.py --server owned --trials 8 --warmups 2 --output barge.json
```

```bash
MAXIMUS_SILENT=1 MAXIMUS_TTS=0 MAXIMUS_DUCK=0 .venv/bin/python tests/check_native_hud_cadence.py --output hud.json
```

```bash
MAXIMUS_SILENT=1 MAXIMUS_TTS=0 MAXIMUS_DUCK=0 .venv/bin/python tests/check_native_hud_cadence.py --live-pack --output hud_live.json
```

`--server owned` starts a separate `ollama serve` on a free loopback port from 11435 with two parallel
slots and its own log, and stops only that process. It refuses to start while the shared Ollama holds a
loaded model, or when free memory is below 35 % (or swap above 8 GiB), so two 14B models are never
resident together. `--assets /Applications/Maximus.app/Contents/Resources/ui/static` runs the HUD probe on
the installed app's files. The HUD probe exits 0 for a pass or a power- or display-limited result, 2 for a
performance failure and 3 when it could not measure.

### Interruption: before and after, same conditions

Both runs used the same probe, an owned Ollama 0.35.0 server (two slots), `qwen2.5:14b` Q4_K_M, the
WebRTC voice detector, two warm-up and eight measured trials, on battery with Low Power Mode on (90 % and
87 %). "Before" is the unmodified `models/llm.py`. Times are milliseconds after `trigger_barge_in` was
entered, p50 / p95 over 8 trials; every row was observed in 8 of 8 trials.

| Event | How it is measured | Before | After |
|---|---|---|---|
| Voice onset to trigger | direct (from onset) | 30.08 / 30.09 | 30.09 / 30.18 |
| Client socket shutdown | direct | 0.10 / 0.16 | 0.10 / 0.15 |
| Inference lane released | direct | 0.12 / 0.21 | 0.12 / 0.18 |
| Playback flushed | direct | 0.18 / 0.35 | 0.21 / 0.27 |
| `say` process exited | direct (kqueue) | 0.97 / 2.52 | 0.94 / 2.61 |
| Local generation ended | direct | 0.85 / 1.11 | 0.98 / 2.88 |
| Ollama HTTP handler exited | server log, when read | 1.20 / 3.22 | 1.13 / 2.80 |
| Runner slot released | server log, when read, attributed by task | 468.98 / 565.36 | 447.18 / 504.00 |
| Next request's first token | proxy | 467.99 / 565.29 | 446.91 / 503.47 |
| Next request's wait (submit to first token) | proxy | 470.65 / 565.02 | 455.11 / 503.19 |
| Same request on an idle runner (control) | proxy | 111.61 / 253.93 | 88.28 / 168.54 |

No cancelled request delivered a fragment after the cancel and no inference lane stayed held, in any of
the 16 measured trials. The 30 ms from onset to trigger is the detector's 30 ms frame, not cancellation work.

**What this shows.** Everything Maximus controls finishes within 3 ms (p95) of the trigger, and Ollama's HTTP
handler has returned by then. The runner keeps the cancelled request's slot for roughly another 0.45 to
0.5 s, and the next request's first token arrives within about 1 ms of that release in every trial, so a
question asked straight after an interruption waits for the runner, not for Maximus. The before/after
difference in the runner rows is within run-to-run variation over eight trials, and the Phase 31 code
change does not touch that path. A sub-100 ms runner release is therefore not reachable from the client
with Ollama 0.35.0. On December 7 the owner decided that the 100 ms bound is judged on Maximus's side, with the
runner's release recorded separately (see [Current release](#current-release--maximus-core-v10-text-first-voice-deferred)). These runs were made on battery with Low Power Mode
on; the earlier historical figure (373.41 ms p95) came from a different probe and different conditions and
is not a before/after comparison.

### Native HUD cadence

Every native run so far in Phase 31 was on battery with Low Power Mode on, on the built-in 60 Hz display.

| Run | Workload | Callbacks/s (active stages) | Draws/s (active stages) | Draw interval p95 | Longest gap | Idle draws/s | Verdict |
|---|---|---|---|---|---|---|---|
| Repository assets | synthetic events | 30.0 | 30.0 | 34–35 ms | 38 ms | 26.5 | power or display limited |
| Repository assets | local 14B pack running | 30.0 | 30.0 | 34–35 ms | 45 ms | 27.8 | power or display limited |
| Installed app's assets | synthetic events | 30.0 | 30.0 | 34–35 ms | 39 ms | 30.0 | power or display limited |

The native display link ran at 60.0 Hz throughout, but WebKit delivered animation callbacks at 30 Hz under
Low Power Mode, and the HUD drew every callback it received (no deliberate skips in active stages, no
gaps of 50 ms or more, draw CPU 0.2 to 0.5 ms on average). The 30 FPS ceiling is set before the HUD's code
runs. Two side effects are recorded and not changed: the HUD's detail-level control reads the 33 ms
spacing as overload and drops to its lowest tier, and the idle stage's 30 FPS gate skips some 30 Hz
callbacks that arrive slightly ahead of its schedule (26.5 to 30.0 draws per second across runs). **A sustained 60 FPS on normal power has not been verified on
the Phase 31 code** because no normal-power period was available, and power settings are never changed
for a benchmark. Draw counts are the frames the HUD submitted, not frames shown on screen.

### Verification

The full silent run passed **837 tests in 315.8 seconds with no skips or warnings** (805 from Phase 30 and
32 in `tests/test_phase31_interruption.py`), on battery with Low Power Mode on, so the time is not comparable
with Phase 30's 211.9 seconds. The new tests cover a
cancel while waiting for headers, mid-chunk and after a chunk is parsed, a completion racing a cancel,
duplicate cancels, deadline expiry, two concurrent requests and twelve rapid interleavings (only the
cancelled one stops), a bounded connect, a cancel before registration, log attribution (a lone release
after the next request's first token is ambiguous and never reported), power-state parsing and the four
verdicts, and `tests/check_hud_cadence.js`, which runs the shipped HUD loop against simulated 30, 60 and
120 Hz displays. All of them use loopback servers, fake clocks, temporary stores and a fake `pmset` reader; none runs
`osascript` or touches a real store.

## Phase 32 and the whole-product audit

Phase 32 adds an explicit room echo calibration. The whole-product audit that followed traced every
feature from the desktop app, HUD, HTTP API, socket, CLI scripts and voice mode to its implementation,
checked each through its caller, and repaired nine defects. The full audit record (coverage map,
every repair with its root cause and regression test, matched before/after measurements) is in
[docs/PROJECT_STATE.md](PROJECT_STATE.md#phase-32-and-whole-product-audit--v10-release-candidate-untagged-december-5-2026).

### Calibrating room echo

Maximus listens while it speaks, so that you can interrupt it. On a laptop the
microphone also hears Maximus's own voice from the speakers. Room echo calibration
measures how loud and how late that echo is in your room and on your current
speakers and microphone, and tunes the echo filter for them. Nothing records until
you start it, and it runs only while you watch.

**Start it.** In the Maximus desktop app, open the **Maximus** menu and choose
**Calibrate Room Echo…**. The first time, macOS asks whether Maximus may use the
microphone; choose **Allow**. From a terminal in the project folder you can run the
same thing:

```bash
.venv/bin/python -m voice.room_calibration run --save
```

It takes about two minutes and talks you through each part:

1. Stay quiet for a few seconds while it measures the room.
2. Stay quiet while it reads six short sentences.
3. Each time it says "now", say **"stop Maximus"** (three times).
4. It reads five longer sentences; interrupt each one by saying **"stop Maximus"**
   while it is still talking.

**Cancel it** at any time with **Cancel** on the banner in the window, **Cancel Echo
Calibration** in the menu, or Control-C in the terminal. The microphone is released
straight away and nothing changes.

**Reading the result.** The banner (or the last line in the terminal) says one of:

- *passed and was saved* — every check passed; the next explicit voice session uses
  the tuned filter on this exact pair of speakers and microphone.
- *did not pass* — at least one check failed; your previous setting (or the built-in
  default) stays in place. The terminal report lists each check with its threshold
  and what was measured.
- *could not hear its own voice* — you are on headphones or the speaker is muted.
  Echo calibration is not needed there; the defaults stay.
- *delivered only silence* — the microphone is muted or not allowed for this app.
- *clipping*, *route changed*, *cancelled*, *took too long* — nothing was changed;
  fix the stated cause and try again.

A calibration applies only to the speakers and microphone it was measured on. If
you switch to headphones or another device, Maximus uses its defaults until you
calibrate that route too. To check what is stored without recording anything:

```bash
.venv/bin/python -m voice.room_calibration status
```

**Privacy.** Audio stays in memory and is discarded when the calibration ends. No
recording, speech or transcript is written anywhere. Only a handful of numbers are
kept (noise floor, echo level and delay, and a safety margin), in
`data/voice_calibration.json`, readable only by you. In an Incognito chat the
calibration keeps nothing at all. It never reads or changes the macOS volume and
never pauses your media, and the background services stay silent throughout.

### What the audit changed

- **Slow answers no longer fail.** On this Mac a 14B model decodes about 6 tokens per second, and half of
  real chat replies used to stop at a 15-second limit with a message claiming Ollama was unreachable. Local
  generation now gets 90 seconds to its first token, 15 seconds between tokens, 150 seconds per generation and
  240 seconds per turn, and a timeout says so. The HUD, the socket session client, plain
  `scripts/text_mode.py "question"` lines and confirmed actions wait up to 300 seconds for the reply.
- **Confirmed actions always report what happened.** A receipt or confirmation prompt with emoji or
  non-Latin text could exceed the event budget and be lost after the action had run. Text is now trimmed by
  its encoded size. If the daemon is unreachable the HUD says the action may still finish and asks you to
  check before asking again, instead of suggesting a repeat.
- **`open_target` no longer runs programs.** Opening a `.command`, `.tool`, `.terminal`, shell script, `.jar`,
  installer package, configuration profile or bare executable is refused with an explanation; documents,
  folders, apps and websites open as before.
- **Background memory recovers by itself.** A failed graph write no longer stops watchlist ingestion and swarm
  evidence until a restart; the writer is replaced. Retrieval no longer slows down as the write queue fills
  (85 ms p95 under a write flood, was 185 ms).
- **Voice mode no longer interrupts itself.** The first real room calibration showed that `say` starts
  sounding about one second after it launches, while the echo reference started at launch, so Maximus's own
  voice interrupted it 4–10 times per sentence. The reference now starts at `say`'s first spoken word; the
  second run had no false interruptions.
- **"Stop Maximus" over loud echo (simulator-verified).** The second run accepted it too slowly (547 ms p95)
  because your voice still resembled the echo. A saved calibration now carries the echo's loudness profile, and
  voice mode treats anything clearly louder than the predicted echo as you. One more room run will confirm it.
- **Deleted chats leave a trace.** Deleting a saved chat, or the 30-day retention removing one, now writes a
  count-only line to the daemon log (no titles, IDs or contents).

### Measured on this Mac (battery, Low Power Mode, `qwen2.5:14b`)

| Measurement | Before | After |
|---|---|---|
| Real chat prompts answered (10, cold start) | 5 | 10 |
| Cold first answer (model load and a 3,574-token prompt) | failed at 15 s | 41.6 s |
| Warm first token, p50 | 2.16 s | 3.31 s (longer history) |
| Graph retrieval during a write flood, p95 | 185 ms | 85 ms |
| Graph retrieval idle (2,000 nodes), p50 | 1.66 ms | 1.65 ms |
| Barge-in: runner slot release after the trigger, p50 / p95 | 447 / 504 ms | 440 / 450 ms (unchanged path) |

### Verification

The full silent suite passed **933 tests in 353.4 seconds** (no skips), the swarm and backtest suites 48/48 and
the HUD render audit passed. The signed app was rebuilt and installed, passed its strict signature check,
`--self-test` and `--calibration-preflight`, and both login services restarted silent
(`MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`, `MAXIMUS_DUCK=0`) at 43.8 MiB and 61.9 MiB resident memory.

```bash
MAXIMUS_SILENT=1 MAXIMUS_TTS=0 MAXIMUS_DUCK=0 .venv/bin/python -m unittest discover -s tests -q
```

```bash
.venv/bin/python -m unittest tests.test_product_audit tests.test_phase32_room_echo -q
```

### First room calibration on this Mac

Two runs on December 5 used the MacBook Air speakers and microphone in a quiet room (noise −48 dBFS, echo
about 20 dB above it). The first found the echo-reference timing defect described above. The second passed every
echo check (no false interruptions in six echo sentences, nine mixtures or the live part; fitted delay 46.5 ms) but
failed the interruption checks: "stop Maximus" mixed into Maximus's own speech was always detected, yet 127 ms
(median) and up to 547 ms after it began, and only two of the five live interruptions were usable. Nothing was
saved, so voice mode keeps its defaults.

Why it was slow: in each echo sentence all three of your recorded phrases were accepted at the same moment, so the
detector was waiting for a pause in Maximus's own reading. Your voice was only about 4 dB louder than the echo and
still resembled it. A calibration now also learns how loud Maximus's echo is, 10 ms at a time, from what it is
saying, and voice mode treats anything clearly louder than that as you. Without a saved calibration nothing changes.
In the simulator, at the levels measured in your room, "stop Maximus" is now accepted wherever it falls in a
sentence, within 60 ms in 95 % of cases (100 ms if the echo's loudness drifts by 3 dB), and the echo alone still
never interrupts. The calibration also asks you to wait until you hear
Maximus reading before you interrupt it.

Status on December 8: room run 3 confirmed the faster decision (57.65 ms p95 over the held-out echo) but stopped
twice by itself in the live part; room run 4 passed the live part but its recorded replies were too quiet relative to
the echo for the mixtures; room run 5 passed every check (mixtures 6 of 6, p95 54.13 ms; live 5 of 5, 0 false, p95
48.70 ms) and saved the calibration for the built-in speakers and microphone. The
native HUD passed 60 FPS on AC power with and without `--live-pack`, and the interruption bound passes as the owner
redefined it (see [Current release](#current-release--maximus-core-v10-text-first-voice-deferred)). The two saved-chat counts recorded before December 4 (2 sessions, 126 messages) still differ from
the December 4 reading (1 session, 0 messages); the cause is unknown and nothing was restored. Since December 7 the
counts include the owner's own new chat (2 sessions, 4 messages).
Later on December 8 the owner decided to ship v1.0 text-first: voice work stopped, voice stays off by default, and
voice acceptance (including the unconfirmed wake phrase → question → sleep phrase path) is deferred, not passed (see
[Current release](#current-release--maximus-core-v10-text-first-voice-deferred)).

## End-to-end audit and local feed adapters

`tests/test_e2e_full_audit.py` runs through unittest discovery. It needs macOS, the
project virtual environment, an installed English voice and Chrome with Node/Playwright.
The fixture-backed browser tests include JS syntax, GPU loss, motion preferences,
privacy and responsive layouts. Set `MAXIMUS_TEST_NODE` and `NODE_PATH` to select a
Node runtime and modules. Use a short `TMPDIR` under the project for macOS Unix sockets.
The speech check writes to a disposable AIFF file, measures interruption through waitpid
and deletes the file. All audit exports and synthetic databases are temporary.

The model probe reads the same configuration as the assistant. The `LLM_MODEL` environment
variable takes precedence over the project-local `.env`, followed by the built-in
`qwen2.5:14b` default. See [.env.example](../.env.example). The probe runs `ollama list`
and verifies one generated token on loopback. After installation and the assistant
kickstart, `python -m tests.check_e2e_deployed live` checks authenticated SSE, native
bundle assets, resident memory, and WebGL rendering using actual daemon telemetry.

`DataIngestionEngine.pull('finance', currency='USD')` reads the ECB daily exchange
rate. `pull('weather', latitude=..., longitude=...)` reads Open-Meteo current temperature.
Each result names its unit, source, observation time and local receipt time. Call
`observation.store(graph)` to save that version. `push(path, feature_columns=...)`
reads project-local CSV/JSON through the existing historical parser. The audit supplies
provider response fixtures to keep results reproducible. [ECB reference rates](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html)
and [Open-Meteo weather API](https://open-meteo.com/en/docs).

`LocalGraphMemory.traverse(identity, as_of, max_hops=2, limit=64)` returns visible
entities with their shortest directed hop counts. Traversal uses one SQLite snapshot,
respects tombstones and remains available when older nodes have been compressed in the
model context. External local simulations can publish bounded aggregate counters through
the owner-only socket with `swarm_publish`. The existing swarm and replay SSE routes
display those counters and historical drift.

## Lead Persona simulation

One persona drafts a proposal and the other 255 personas of the same pack review it. Open a chat, then
**MULTIVERSE MONITOR → Lead Persona**:

1. Choose **Pack** (Finance, Defense or Supply chain). Changing the pack clears the chosen lead.
2. Click **Lead persona** and type part of an ID, a role or a focus (for example `logistics` or `lead-time`). Use the
   arrow keys and Enter, or click a match. Each match shows its ID, role and focus.
3. Write a **Brief**, or click **Use example brief**:
   *Our supplier's delivery slipped from 5 days to 12 days. Propose a response that keeps the next shipment on schedule.*
4. Keep **Seed** at 7 (the Stress Test convention) or enter another whole number, then click **Run simulation**.

Progress shows at once: *Queued*, *Drafting the proposal*, then *Reviewing n / 255*. **Cancel** stops the run and
reports exactly what had finished; a newer run in the same chat replaces an older one, and a late result never
overwrites a cancelled run. Chat keeps working while it runs: the simulation uses the existing background queue and
workers, and every model call yields to your chat (the same admission and preemption as the 256-persona packs).
A run belongs to the chat that started it: opening another chat, switching Incognito on or off, or closing or
reloading the window cancels it and frees the model (the panel does not bring it back). Stay in the chat until it
finishes; a run takes about 30 minutes.

The result lists, in order:

- **The lead's proposal**: a summary, one to four actions and at most two risks, validated before anyone reviews it.
  If the draft fails or is cancelled, no review is sent.
- **Reviewer consensus**: weighted support = support weight ÷ (support + oppose weight) over usable votes. Each vote
  weighs credibility score × live reliability multiplier × the reviewer's confidence, each factor once (the
  established pack weighting). A consensus needs at least 128 usable votes of the 255; otherwise the panel says
  *Insufficient evidence*. Exactly equal weights say *Tie*.
- **The strongest dissenting reasons**: the objections when reviewers support it, the supporting reasons when they
  oppose it. Identical reasons are merged, ordered by weight, then count, then text.
- **Participation**: 255 assigned reviewers (the lead is never one of them and never votes), with usable votes,
  abstentions (uncertain or zero confidence), invalid reviews, unavailable reviewers and reviews not completed, each
  counted separately. Abstentions and missing reviews are not in the denominator.
- **Run details**: pack and fingerprint, lead, seed, execution source, model, elapsed time and the replay reference.

Every reviewer gets the same brief and the exact frozen proposal through the established ballot request and validation,
and never sees another reviewer's answer. The brief and the proposal are data: nothing in a simulation can call a tool
or take an action. The result is simulated advice, not a decision.

**Replays.** Complete runs are recorded in `data/lead_replay.db` (versioned; created by the first complete run, so it is
normally absent). The record holds the lead, the pack fingerprint, the seed, the exact proposal, the reviewer list, the
applied weights and the result; each read re-verifies its checksum, and only the chat that ran it can read it. When a
rerun with the same inputs, seed and model produces the same proposal and reviews, it gets the same replay reference
and the panel says *reproduces an earlier run exactly*; if anything differs it says so.
Simulation judgments never reach live credibility evidence: the outcome resolver reads only `data/live_replay.db`.
Partial, failed and cancelled runs are shown but not recorded.

**Incognito.** The run, its result and its replay stay in memory and leave with the job (five minutes after it
finishes, or as soon as you leave Incognito). Credibility is not read; every reviewer weighs the 0.5 prior.

**Measured on this Mac (December 8, `qwen2.5:14b`, one run, the example brief, Supply chain, lead
`supply_chain-logistics-002`, seed 7).** It completed in **2052.5 s (34.2 min)**: the proposal took 37.0 s (including
loading the model) and the 255 reviews 2015.4 s at two inference lanes, about 7.9 s per review. All 255 reviewers
returned a valid vote (0 abstentions, invalid or unavailable); 225 supported and 30 opposed (weighted support 88.8% on
the 0.5 prior, since no credibility evidence exists yet). All 30 objections came from Climate Risk Analysts and
said, in five wordings, that the proposal lacks a climate risk assessment. Asking the lead again with the same request and seed returned the
identical proposal. This run was a separate process against the local model, not the installed daemon, with nothing
else using the model; expect it to be slower while you chat or run other jobs. One run does not show that every fresh
generation repeats exactly; the replay record makes a recorded run checkable, not a new one predictable.

**In the installed services (December 8, same brief, lead and seed, Incognito, the web interface at
`http://127.0.0.1:8000` and the installed daemon).** It
completed in **1839.9 s (30.7 min)** with 255 of 255 usable votes: 230 support, 25 oppose, weighted support 90.6%;
the strongest objections again came from Climate Risk Analysts. A chat question asked during the run was answered
within a minute. The two runs differ (225 / 30 and 230 / 25): fresh generations can vary, which is why each run
carries its own replay reference. After updating Maximus, use **Maximus → Quit Completely** and reopen it once; a
window left open from before the update does not have the Lead Persona panel's server routes.

**HTTP API** (same origin, `X-Maximus-Token` header, the chat's `session_id` and `incognito` on every call):
`GET /api/lead/personas?pack=…`, `POST /api/lead/simulations` with
`{"session_id", "incognito", "request": {"pack", "lead_id", "brief", "seed"}}`, `GET /api/lead/simulations/{id}`,
`GET /api/lead/simulations/{id}/result`, `DELETE /api/lead/simulations/{id}` and `GET /api/lead/replays/{replay_id}`.
A persona from another pack is refused with `422`; another chat's run is `404`.

### Verification

`tests/test_lead_persona.py` (31 tests) uses a deterministic injected model stand-in that receives the exact request
bodies: the proposal request goes only to the chosen lead, the 255 reviewers are distinct and are exactly the rest of
the pack, every reviewer gets the identical proposal, failed and cancelled drafts dispatch nothing, mid-review
cancellation, partial results, ties, zero usable votes, deterministic ordering, reproducibility, replay integrity and
ownership, Incognito and the real daemon socket and HTTP routes. `tests/test_lead_persona_browser.js` drives the HUD in
headless Chrome, including a phone-width window and ordinary chat during a held run.

## Roadmap

See [`docs/PROJECT_STATE.md`](PROJECT_STATE.md). Phase 16 (local web chat and
session memory), Phase 17 (in-process feature hot reload), Phase 18 (Configurable Retention
and Fact Policy), Phase 18.5 (Deep System Stabilization & Error Patching), Phase 19
(Jarvis Ultra-Low Latency Voice Pipeline), Phase 20 (Custom Multi-Agent Swarm
Orchestrator Engine), Phase 21 (User-Space Sandboxed Agent Execution Mesh), Phase 22
(on-demand feed ingestion and point-in-time local GraphRAG), Phase 23
(Deterministic Backtesting & Replay Engine), Phase 24 (commercial core packaging), Phase 25 (adaptive resources, context compression
and cinematic telemetry), Phase 26 (held-out evaluation and confidence calibration), Phase 27 (real-dataset benchmark CLI and HUD reliability drawer), Phase 28 (provenance-aware watchlists and threshold-triggered briefings), Phase 29 (leakage-safe credibility evolution and regime diagnostics), Phase 30 (multi-pack counterfactual stress testing and executive report export), Phase 31 (Ollama abort measurement and power-aware native HUD telemetry), Phase 32 (explicit room echo calibration) and the whole-product audit, and Phase 12 (log rotation) are implemented, as is the Lead Persona simulation (after v1.0), along with network/socket recovery and RAM-only
Incognito chats. **Maximus Core v1.0 is Feature Complete** and ships text-first (December 8): voice acceptance is deferred by the owner's decision, not passed. The default login
services are strictly silent. Phase 14 pacing regressions and the master-volume lock
remain in place for optional voice runs. Configurable saved-session retention and separate
durable-fact listing/deletion controls are complete. The physical room echo check passed once on December 8 (room run 5
passed every check after runs 1–4 failed; run 3 its live part, run 4 its mixtures); with voice deferred it is not
counted toward v1.0. The sustained native
60 fps check passed on normal power on December 7, and the owner redefined the 100 ms interruption bound to
Maximus's side (everything Maximus controls finishes within 34 ms of the onset; Ollama's runner release is recorded
separately).
The November 11 voice upgrade and follow-up review passed all 408 Python tests
(24 new loop/voice tests),
rebuilt and installed the signed native app, and restarted the assistant. Eleven frontend
privacy checks, the isolated WebGL lifecycle suite, live Unix telemetry and the installed
native self-test passed. Phase 23 added the local feed parser and temporal graph.
The November 15 audit added on-demand finance and weather feeds with receipt-time
provenance and point-in-time multi-hop retrieval. Phase 26 adds held-out evaluation on
versioned datasets with chronological, embargoed splits, frozen calibration maps and
naive-baseline skill, and Phase 27 adds the benchmark CLI, report endpoints and HUD drawer. They are
verified on synthetic fixtures only (837 tests). Phase 28 adds opt-in, approved local-file watches
that turn a rule crossing into a replay-linked briefing. Phase 29 lets a decision's persona votes
earn or lose a bounded reliability multiplier from outcomes you resolve explicitly, using only
evidence accepted before the later decision's cutoff. Phase 30 compares the three packs under
hypothetical shocks and exports the comparison; its runs are labelled hypothetical and are never
evidence. Phase 31 measures barge-in cancellation event by event and adds native HUD
cadence telemetry. Phase 32 adds an explicit room echo calibration, and the whole-product audit
repaired nine defects; v1.0 is a release candidate until the three hardware checks pass. Running a real dataset
needs your own CSV/JSON, and a real feed has not yet been watched.
Background services remain silent; optional
voice still requires an explicit voice-mode launch. Native microphone/progress timing
acceptance remains pending.
November 12 adds four process-safety regressions (28 discoverable voice-loop cases).
All 412 tests and the installation/restart gates passed for that voice follow-up;
Phase 21 subsequently passed the expanded 437-test suite and all deployment gates.
Native real-room voice timing and echo acceptance remain optional follow-up work.
Strict Incognito amnesia, restart-safe rotation, Wi-Fi-independent IPC recovery, and
the native macOS desktop client, framed controls/Dock icon, bounded Ollama auto-revive,
Offline-First router, dynamic app scanner and app/site routing are complete.
Manual voice latency and native Dock notification acceptance remain
optional follow-ups outside silent operation.

## Documentation maintenance

Every completed change must include an update to this README whenever it affects
user-facing behavior, setup, configuration, commands, architecture, or the roadmap.
`docs/PROJECT_STATE.md` remains the detailed implementation save state.
