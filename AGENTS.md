# Maximus — Local-First macOS Operational Decision Engine

## Hardware & Runtime Envelope (Non-Negotiable)
- **Target Machine:** Apple M5 MacBook Air, 16GB Unified Memory, macOS.
- **Memory Budget:** Hermes 4 14B (quantized local weights) consumes ~9GB. All non-LLM subsystems combined (GraphRAG, Voice VAD/TTS, 256-agent swarm, WebGL HUD bridge) MUST stay under 3.5GB RSS to prevent macOS SSD swap thrashing.
- **Local-First Mandate:** Zero external cloud LLM API calls in core runtime paths. Inference, embeddings, and retrieval execute 100% locally.

## Architecture & Subsystem Invariants
- `core/`, `models/` — **Hermes 4 14B Orchestrator:** Enforce strict JSON schema validation on all tool calls. Cap active prompt context to prevent KV-cache OOM on 16GB RAM.
- `memory/`, `core/graph_memory.py` — **Local GraphRAG:** Hybrid entity-relation graph + vector index. All memory writes must be async/non-blocking; retrieval queries must complete in under 150ms to preserve conversational voice latency.
- `voice/` — **Voice & Barge-In Pipeline:** Real-time Silero/WebRTC VAD + deep male TTS persona. **Critical Invariant:** User speech onset (barge-in) must immediately flush the audio playback buffer and abort in-flight LLM token generation in under 100ms.
- `utils/` (actions, dispatch gate) — **macOS AppleScript Bridge:** Execute only whitelisted `osascript` actions. Destructive OS actions (file deletion, sending messages/emails, system settings) require an explicit confirmation gate. Always mock `osascript` calls in automated tests so test suites never hijack active desktop windows.
- `core/` (swarm, backtest, evaluation), `utils/sandbox.py` — **256-Agent Micro-Swarm & Backtester:** Must accept explicit PRNG seeds so deterministic backtests produce bit-identical outputs across runs. Use vectorized/batched state ticks—never spawn 256 OS threads or 256 concurrent LLM calls per tick.
- `ui/` — **3D WebGL HUD:** Consumes lightweight state deltas over local IPC/WebSocket. Maintain a 60fps render loop; never run heavy graph or swarm math on the HUD UI thread.

## Verification Commands (Run Autonomously)
- **Python Regression Suite:** `MAXIMUS_SILENT=1 MAXIMUS_TTS=0 MAXIMUS_DUCK=0 .venv/bin/python -m unittest discover -s tests -q`
- **Swarm Determinism Suite:** `.venv/bin/python -m unittest tests.test_backtest tests.test_swarm -q`
- **HUD JavaScript Syntax & Rendering:** `.venv/bin/python -m unittest tests.test_e2e_full_audit.FullStackAudit.test_hud_assets_javascript_syntax_actual_render_and_browser_cleanup -q`
- **Whitespace Lint:** `git diff --check`
