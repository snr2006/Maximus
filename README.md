# Maximus

**A private AI assistant and decision engine that runs entirely on a MacBook Air.**

Maximus chats through a local LLM served by Ollama, remembers what matters in a SQLite knowledge graph, acts on the Mac through a confirmation-gated tool layer, and runs 256-persona "swarm" simulations to stress-test decisions. No cloud LLM API is called in any core path: inference, memory and retrieval all stay on the device.

Built by **Snehith Reddy** (B.Tech CSE, MLRIT Hyderabad) on an M5 MacBook Air with 16 GB of RAM.

<!-- Screenshot: add a picture of the HUD here, e.g. ![Maximus HUD](docs/hud.png) -->

## At a glance

| | |
| --- | --- |
| **Release** | Core v1.0, text-first (December 2026) |
| **Code** | ~22,800 lines of Python, ~3,300 lines of HUD JavaScript/CSS |
| **Tests** | 944 automated tests passing at the v1.0 release check, ~24,700 lines of test code |
| **Model** | `qwen2.5:14b` through Ollama by default; Hermes 4 14B also validated |
| **Runs on** | Apple Silicon Mac, 16 GB unified memory, fully offline for local tasks |

## What it does

- **Local assistant with tools.** Answers in a native macOS window (summon with Cmd + Option + M), a browser UI or a terminal. It can inspect the system, run safe terminal commands, control media, open and close apps, windows and tabs, and install or update apps through Homebrew or the App Store. Anything destructive waits for an explicit confirmation that expires after 60 seconds.
- **Long-term memory with GraphRAG.** Conversations and facts live in SQLite with an entity-relation graph and vector index. Writes are asynchronous, older nodes are compressed automatically, and saved-chat retention is configurable.
- **Incognito mode.** A strict RAM-only session: nothing is written to disk, including the graph and replay traces built during that chat.
- **256-persona swarm simulations.** Three versioned industry packs (finance, defense and resilience, supply chain) each run 256 personas that vote on a forecast or scenario. Results come with dissent, provenance and a verifiable replay ID.
- **Multiverse Monitor.** A HUD panel for **Stress Tests** (what-if shocks compared across packs), **Lead Persona** runs (one persona drafts a proposal and the other 255 review it), watchlists that trigger briefings, and persona reliability tracking.
- **Deterministic backtesting and replay.** Seeded runs produce bit-identical results. Up to eight hypothetical "Nexus" timelines branch from history, and a point-in-time credibility ledger scores each persona without leaking future data.
- **Sandboxed code execution.** Swarm workers can run isolated Python calculations in disposable workspaces with macOS filesystem, network and process restrictions, memory limits and timeouts.
- **Executive reports.** Self-contained Markdown and HTML exports of simulations and comparisons.
- **3D WebGL HUD.** A Three.js interface that streams live swarm telemetry over a local socket while holding its frame rate.

## Engineering highlights

- **Fits in 16 GB.** The 14B model takes about 9 GB, so every other subsystem shares a strict memory budget. Adaptive admission scales live inference between one and four requests from on-demand memory, CPU and thermal probes, and the model is unloaded when idle to hand RAM back.
- **Stays responsive under load.** A background prediction can run for an hour while chat keeps answering; foreground requests take priority over swarm inference, and a Stress Test can be cancelled in about 120 ms.
- **Fails safely.** If the model is offline, busy or past its deadline, Maximus returns a clearly labelled deterministic baseline instead of hanging, and auto-revives Ollama once.
- **Safe process lifecycle.** Graceful shutdown on SIGINT, SIGTERM and SIGHUP, bounded IPC deadlines, serialized SQLite writes, and tracked child-process cleanup that never touches unrelated processes.
- **Measured, not assumed.** Release checks record latency, frame pacing and memory numbers on real hardware; see [docs/PROJECT_STATE.md](docs/PROJECT_STATE.md).

## Tech stack

**Python 3.11+** · **Ollama** (Qwen 2.5 14B, Hermes 4 14B) · **SQLite** + GraphRAG · **FastAPI**, Uvicorn, Jinja2, server-sent events · **pywebview** (Cocoa/WebKit) and **PyInstaller** for the signed native app · **Three.js / WebGL** · AppleScript and macOS automation · asyncio · unittest and Node test runner · optional voice with mlx-whisper and WebRTC/Silero VAD

## Architecture

```
app/       entry points: terminal and silent daemon, FastAPI web UI, native desktop window
core/      assistant loop, swarm orchestrator, industry packs, backtesting, credibility, hardware admission
memory/    SQLite storage and the durable fact bank
models/    Ollama client and system prompt
utils/     tool dispatch and confirmation gate, macOS automation, sandbox, IPC, report export
ui/        HUD templates, JavaScript panels and the WebGL scene
voice/     optional speech-to-text and wake-word pipeline (off by default)
features/  hot-reloaded feature scripts
tests/     54 test modules
```

## Getting started

Requirements: macOS on Apple Silicon (16 GB RAM recommended), Python 3.11+, [Ollama](https://ollama.com).

```bash
brew install ollama
brew services start ollama
ollama pull qwen2.5:14b

git clone https://github.com/snr2006/Maximus.git
cd Maximus
python3 -m venv .venv
.venv/bin/pip install -r requirements-web.txt
```

Run it:

```bash
python3 -m app.main                  # terminal chat (standard library only)
.venv/bin/python3 -m app.web_ui      # browser UI at http://127.0.0.1:8000
```

Native macOS app:

```bash
.venv/bin/pip install -r requirements-desktop.txt
bash scripts/install_desktop_app.sh
open /Applications/Maximus.app
```

Set the `LLM_MODEL` environment variable to use a different Ollama model (see `.env.example`).

## Tests

```bash
MAXIMUS_SILENT=1 MAXIMUS_TTS=0 MAXIMUS_DUCK=0 .venv/bin/python -m unittest discover -s tests -q
.venv/bin/python -m unittest tests.test_backtest tests.test_swarm -q     # swarm determinism
node --test tests/test_incognito_frontend.js                             # frontend privacy checks
```

The test suite mocks every `osascript` call, so it never takes over the desktop.

## Status and roadmap

v1.0 ships text-first. The voice pipeline (wake and sleep phrases, interruption, echo calibration) is in the code but off by default while real-room acceptance testing finishes. Next up: continuous data ingestion and multi-agent simulation upgrades that stay within 16 GB.

## More detail

- [Full feature and phase documentation](docs/FULL_README.md)
- [Project state, design decisions and verification records](docs/PROJECT_STATE.md)

## Author

**Snehith Reddy** · [GitHub @snr2006](https://github.com/snr2006)
