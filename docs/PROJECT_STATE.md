# MAXIMUS — Project State

> Project save state. Read this first at the start of every session; update it at the end
> of every completed task (see `AGENTS.md` and `.cursor/rules/context-preservation.mdc`).

**Last updated December 10, 2026 at 18:50:00 IST (UTC+05:30).**

## Current Status

### In simple words (December 27, 2026)

- **What it does:** a box of at most four plain lines above every Vote, What if and plan, and above the review card (facts only there). `core/simple_words.py` writes it with plain
  code from the calculated facts and the vote counts, never the model. `core/swarm_jobs.py` adds it when something is shown: nothing of it is saved, sent to Chat or to a persona.
- **Never guessed:** a missing fact has no line, "Watch for" needs an exact limit, close votes are "split", votes against the facts are named only for wordings in a fixed table.
- **Card:** "Left out: Your sentences" became "Your numbers and decision were used. The rest of your text was not.", only when that is true (`ONLY_FIGURES`, `NUMBER_WORDS` in `core/seed_input.py`).
- **Untouched:** `core/swarm.py`, `core/backtest.py`, `core/ballots.py`, `core/lead_persona.py`, personas, scoring, models and the text personas get.
- **Rules and limits:** [docs/search-bar-tools.md](search-bar-tools.md). A new line must be true for every input: two code review rounds each found false ones.
- **Tests:** `tests/test_simple_words.py` with a browser test (pictures in `build/simple-words/`). On this Mac Google Chrome 159 closes itself after about 30 seconds of a browser test,
  with older code too: set `MAXIMUS_TEST_CHROME` to Brave.
- **Undo:** tag `before-simple-words`.

### Memory search no longer depends on the clock (December 26, 2026)

- **The fault:** the search vector of a stored record hashes all its words, time stamps too, and one hash can cancel another. Day
  and hour are hashed as one word: "26T08" cancelled "inventory", so a note typed on the 26th of a month from 08:00 to 09:00 UTC (13:30
  to 14:30 IST) was saved but never found. On other days that hour was fine. Of 30 common words tried, 28 have such hours: "inventory" also
  05T23, 15T03 and 20T12. Worst: "delay" was missed in 89% of random stamps, "port" in 12%, "energy" in 7%, "risk" in 6%.
- **The fix:** `vectors_of()` in `core/graph_memory.py` makes a second vector without time stamps. `core/vector_index.py` uses it only for
  records the first vector misses. The first vector still ranks, because a new order would change the evidence order of past decisions
  (the golden replay value in `tests/test_credibility_live.py` guards this). So the clock can still change the order of results, and
  which ones are kept when more match than fit.
- **Stored data:** old vectors stay valid and unchanged. The second vector is an extra row in `graph_vectors` (negated version,
  `is_active=2`), added once when an archive is first opened (about 14 s for 49,000 records). Older code reads past such rows, and what
  it writes is completed at the next open, so undoing is safe.
- **Speed:** after a write only new rows are read, not all of them. A search right after a write with 49,000 records takes 46 ms on
  average (220 ms before); 2 ms with 2,500.
- **Still open:** a number or another word can cancel a word in the same way (about 0.3% of the numbers tried; for a plain inventory note
  only 837 and 870 below 1,000). This does not depend on the time.
- **Tests:** `tests/test_memory_clock.py` (every hour of a month, 308 other dates, 30 words, old archives, two connections, past dates).

### Warnings about wrong numbers in a suggested plan (December 26, 2026)

- **What it does:** `core/plan_check.py` looks at every number in a plan with plain code, never the model. It compares what the sentence says the number is with the
  data and the calculated facts: "This may be wrong" (with the facts), "This number is not from your data", "Not checked", or no note. Nothing is called correct.
- **Where:** `core/pack_runs.py` adds the check whenever a plan is shown, so old plans have it too. Saved bytes, votes and the plan's words do not change.
  `ui/static/pack.js` puts each note under its sentence and one line at the top. `core/swarm.py`, `core/backtest.py`, `core/ballots.py`, `core/lead_persona.py`, personas, scoring and models are untouched.
- **Rule for changes:** a right sentence must never be called wrong. When in doubt, "Not checked". New wordings go into the tables or
  `tests/fixtures/plan_sentences.txt` first (1,943 sentences, most by three independent reviewers).
- **Measured:** both mistakes of the first real plan are found. Blind test before the last fixes: 1 of 146 right sentences called wrong, 8 of 100 wrong ones without a note.
  Details and limits are in [docs/search-bar-tools.md](search-bar-tools.md).
- **Tests:** `tests/test_plan_check.py` with a browser test (pictures in `build/plan-check/`).
- **Undo:** tag `before-plan-check`.

### What if and Suggest a plan from the search bar (December 26, 2026)

- **What it does:** with a pack selected, the typed words choose between Vote (default), What if and Suggest a plan. `core/pack_modes.py`
  decides with plain code from typed words only, never from a file. The card names the choice and the time; one tap changes it; unclear words are asked about.
- **What if** (`core/what_if.py`): one decision, voted on twice with the same pack, personas and seed, once for now and once with the change.
- **Suggest a plan** (`core/suggest_plan.py`): the Lead Persona engine as it is, with a lead chosen by a fixed rule. Accuracy never measured, and the app says so.
- **Entrance:** `core/pack_tools.py`. A vote takes the code it always took. `core/swarm.py`, `core/ballots.py`, `core/backtest.py`,
  `core/lead_persona.py`, personas, scoring and models are untouched, and old saved results replay unchanged.
- **Leaving:** "Restart Daemon", "Quit Completely" and Cmd+Q ask first while a run is going.
- **Real runs:** What if 88.5 min (0 to 225 of 256 support), plan 28 min (255 of 255 agree, with one wrong sentence in the plan). Details and limits
  are in [docs/search-bar-tools.md](search-bar-tools.md).
- **Tests:** `tests/test_pack_modes.py`, `tests/test_what_if.py`, `tests/test_suggest_plan.py`, each of the last two with a browser test (pictures in `build/search-bar-tools/`).
- **Undo:** tag `before-search-bar-tools`.

### Daily figures and the "Full prediction (slow)" box (December 26, 2026)

- **Daily figures:** the model often answers only "units" for "150 units a day", so the period was lost and the "demand
  cannot be met" fact with it. `period()` in `core/translator.py` now reads the period from the text itself. "a day", "per day",
  "/day", "each day", "every day" and "daily" are per day in sentences, lists, tables and typed corrections.
- **Never guessed:** a week, month or year is kept as written; "every other day", "per working day", "in 3 days", "per shop per day", "last month"
  or "except Sunday" leave the number open and ask for one day's sales. "150 units" with no period asks "150 what?".
  A correction in weeks offers the number divided by 7 as a button; it changes nothing by itself.
- **The box:** "Background prediction" is now "Full prediction (slow)" with a hint, shown only while the dropdown says Chat, and
  hidden and unticked with a pack (`showMode()` in `ui/static/pack.js`). The request Chat sends is the same.
- **Tests:** `tests/test_daily_figures.py`; the box in `tests/test_seed_input_browser.js` (pictures in `build/prediction-box/`).
- **Undo:** tag `before-daily-figures`.

### Advanced row — the monitor sits behind one slim row (December 25, 2026)

The whole **MULTIVERSE MONITOR** box is hidden behind a row called **Advanced**, closed on every page load; the
conversation gets the room. Nothing was removed and `core/`, personas, scoring, models and saved data are untouched.

- **Where:** `#advanced` (a real button) and `#advanced-status` in `ui/templates/chat.html`; the monitor section has the
  id `advanced-panel` and starts `hidden`; the script is one block in `ui/static/replay.js`; styles `.advanced-row`.
- **What the closed row says:** new watchlist alerts (new = the watchlist itself has not been open on screen since they
  came), Stress Test and Lead Persona running / finished / cancelled, a live replay, and an error in any panel. It only
  reads the panels (`data-panel`, `data-kind`, `.is-error`, the Cancel buttons), so closing cannot stop a run or clear a
  field. A new panel failure line needs `data-kind="error"` or the class `is-error` to be reported.
- **Pack review or result:** Advanced closes to make room and reopens afterwards if it was open; the row itself stays.
- **Storage:** only the ids of viewed alerts (`maximus.viewedAlerts` in the browser profile, newest 500), because the
  service sends every stored briefing again on each load. Open or closed is never saved. Hiding and showing the native window is not a new page load, so the
  row then stays as it was left; quitting and opening the app starts closed.
- **Tests:** `tests/test_advanced_row.py` with `tests/test_advanced_row_browser.js` (the real page, fixture responses);
  the older browser tests only open Advanced first. Screenshots go to `build/advanced-row/`.
- **Undo:** tag `before-advanced-row`.

### Lead Persona simulation — one persona proposes, the other 255 review (December 8, 2026, after v1.0)

**Status: implemented, tested and installed after the `v1.0` tag (not part of the v1.0 acceptance).** In
**MULTIVERSE MONITOR → Lead Persona** the user chooses a pack and one of its 256 personas as the lead, writes a brief
and runs a background simulation. The lead drafts a bounded proposal; the other 255 personas of the same pack review
that exact proposal independently. The panel shows the proposal, the weighted reviewer consensus, the strongest
dissenting reasons and how many reviewers returned usable results. The lead counts toward the 256 and has no vote.

| Part | What it does |
|---|---|
| Request (`core/lead_persona.normalize_request`, `app/web_ui.LeadRequest`) | pack ∈ finance / defense / supply_chain, persona ID pattern, brief 1–2000 characters without control characters (CRLF normalized), seed a whole number in [0, 2^63), default 7 (the Stress Test convention); session and Incognito must match on HTTP and in the daemon |
| Snapshot | one `load_pack` snapshot per run, loaded at submission; the lead must belong to it (`lead_not_in_pack`, 422); pack fingerprint, reviewer membership digest and the frozen weights are recorded |
| Proposal | only the lead is asked (`PROPOSAL_SCHEMA`: summary ≤ 400, 1–4 actions, ≤ 2 risks, temperature 0, seed `persona_seed(seed, 'lead-persona', 0, lead)`), validated locally, one repair attempt. A failed, invalid or cancelled draft dispatches **zero** reviews; cancellation interrupts the in-flight call within one 20 ms check |
| Review | the 255 other personas, sorted by ID, each with the same brief and the exact frozen proposal through `core.ballots.request` / `validate` / `REPAIR` and `SwarmOrchestrator` (bounded concurrency, `local_reason` admission and foreground preemption); no reviewer sees another's answer; workers return only validated ballots, so no sandbox or tool request can be dispatched |
| Aggregate | vote weight = credibility score × live reliability multiplier × confidence, each once (read-only, never in Incognito, regime `unknown`); usable vote = support/oppose with confidence > 0; abstention = uncertain or confidence 0; invalid / unavailable / not completed / not dispatched counted separately; weighted support = support ÷ (support + oppose) over usable votes; consensus needs ≥ 128 usable votes (else *insufficient evidence*); exactly equal weights are a *tie*; reasons merged case-insensitively, ordered by weight, count, text, first persona |
| Jobs | `SwarmJobs.submit_lead` on the existing queue and two workers (no second pool); a newer run in the same chat supersedes an older one; a cancel always wins over a late result; finished results stay 1 h (Incognito 5 min, with their RAM ledger) |
| Replay | `data/lead_replay.db` (normally absent; created by the first complete run; `:memory:` in Incognito), schema version 1: the lead, pack fingerprint, seed, exact proposal, reviewer membership, applied weights, per-reviewer results and consensus; replay ID = digest of request key, model, proposal, results and consensus; checksum re-verified on every read; owner rows (digest of the session) gate reads; only complete runs are recorded. The outcome resolver reads only `data/live_replay.db`, so simulation judgments never become credibility evidence. Existing replay formats and IDs are unchanged |
| Routes | `GET /api/lead/personas`, `POST /api/lead/simulations` (202), `GET /api/lead/simulations/{id}`, `GET …/{id}/result`, `DELETE …/{id}`, `GET /api/lead/replays/{replay_id}`; token and same-origin checks; the web process still imports no `core` module; daemon operations `lead_*` map refusals to 404 / 422 without internal detail |
| HUD (`ui/static/lead.js`) | keyboard combobox picker (ID, role, focus; ≤ 40 matches shown; arrows, Enter, Escape), pack switch clears the lead, progress at once (queued / drafting / reviewing *n* / 255), Cancel, result in order: proposal → consensus → strongest dissent → participation → run details (pack fingerprint, lead, seed, source, model, elapsed, replay reference); text only, no browser storage; a session or mode change discards the run |

**Verification (worktree, then merged).** `tests/test_lead_persona.py`, 31 tests with a deterministic injected model
stand-in (`injected_worker`) that receives the exact request bodies: two selections route the proposal request to
their own persona IDs; a persona of another pack is refused; exactly one lead and 255 distinct reviewers, the rest of
the pack; every reviewer receives the identical proposal and the lead never votes; failed, invalid and cancelled drafts
dispatch no review; mid-review cancellation (exactly 40 returned, 215 not completed), partial results (29
unavailable), a 127 / 127 tie, zero usable votes and a missing quorum; weights applied once; deterministic objection
order; the same fixture and seed reproduce the replay ID and a different seed does not; replay tamper detection,
ownership and non-creating reads; the credibility store is byte-identical afterwards and the resolver refuses the lead
ledger; Incognito reads no credibility store and creates no ledger; a hostile brief and tool-shaped answers stay data.
Boundary tests run the real Unix-socket daemon, job manager and FastAPI app (validation, other-session 404, token 403,
cancel while drafting and while reviewing, supersede, Incognito discard, expiry, chat answered while a run is held).
`tests/test_lead_persona_browser.js` drives the HUD in headless Chrome (keyboard picker, pack switch, "Reviewing 60 /
255" on a held run, chat during it, cancel, a late response after a mode change, the full result in order, a 390 × 844
window with no overflow, an Incognito run, the token on every request, no console errors).
Suites: before the rebase (machine idle, 11:05 IST) the full silent suite passed 975/975 (374.2 s, 0 skips), swarm
48/48 and the HUD render audit. On the code rebased onto `v1.0` (14:39–14:50 IST, on battery, the screen locked and a
leftover background prediction using the model) 974/975 passed (582.3 s); the one failure is the HUD render audit's
reduced-motion check (`tests/test_hud_browser.js:167`, one extra frame after `prefers-reduced-motion` turns on), and
the tagged `v1.0` code without this feature failed it identically under the same conditions (A/B: `v1.0` 2 of 2 runs, this tree 5 of 5).
Swarm 48/48, `py_compile` and `git diff --check` clean. The check was not relaxed. On the pushed commit `5069379`
with the machine idle again (after the services restart, 14:55–15:01 IST) the full silent suite passed **975/975**
(369.2 s, 0 skips) and the HUD render audit passed 2 of 2 runs.

**HUD audit hardening (December 10).** The reduced-motion check failed under load because Chrome delivers the
media-query change with its next rendering update, which a busy browser can postpone past the test's fixed 100 ms sleep:
the HUD's single still-image redraw (`sync()`) then landed after the baseline read. `tests/test_hud_browser.js` now
waits for that change event (the assertion that no frame follows is unchanged), waits for the viewport resize to reach
the page, and names the covered control when the blocked-controls check fails. With 2 × CPU-count busy loops the old
test failed 2 of 3 runs (line 167, and "Blocked controls at 390" on another); the new one passed both points in 5 of 5
runs, but under that load headless Chrome closes the page at about 33 s (the known environmental page closure), so no
full pass under load is claimed. Idle: the new test passed 2 of 2 (the old one 1 of 1). The cause of the one
"Blocked controls at 390" failure was not captured; the new message will name the covering element if it recurs.

**Installed verification (December 8, 14:53–15:33 IST).** `scripts/install_desktop_app.sh` rebuilt and installed
`/Applications/Maximus.app` (codesign verified, the 18 bundled UI files identical to `ui/static`, `--self-test` ok);
both LaunchAgents were restarted at 14:54 and run the new code (silent flags 1/0/0). Saved counts 2 sessions / 4
messages / 1 fact before the install, before the run and after it. In the installed web interface
(`http://127.0.0.1:8000`, the agents' server) in Incognito: Supply chain, lead `supply_chain-logistics-002` chosen
with the picker, the example brief, seed 7, started 15:02:02. Progress showed "Reviewing 1 / 255" (15:02:45),
93 / 255 (15:13:48) and 178 / 255 (15:23:55); a chat question asked during the run ("What is the capital of Japan?")
was answered 24–49 s after sending. **Complete at 15:33 in 1839.9 s**: 255 of 255 usable votes (0 abstentions,
invalid, unavailable, not completed or not dispatched), 230 support / 25 oppose, weighted support 90.6 %
(109.250 / 11.350), "Reviewers support the proposal"; all five strongest objections came from Climate Risk Analysts
(no climate risk assessment in the proposal); sections in order proposal → consensus → dissent → participation →
details; replay `66592ab8…` "(temporary, this session only) · verified"; no file written (Incognito). Live model
`qwen2.5:14b`; the screen was locked and the Mac on battery throughout. **Not verified:** the open native window
(pid started 10:44, before the install) still runs the previous frozen code and does not serve `/api/lead/*` until
**Maximus → Quit Completely** and reopen; the screen was locked, so that native interaction was left to the owner.

**Real-model run (December 8, 11:05 IST, measured, not a fixture).** `qwen2.5:14b`, Supply chain, lead
`supply_chain-logistics-002`, the example brief, seed 7, a separate process against the local Ollama (not the
installed daemon), in-memory replay ledger, no credibility store read: **complete in 2052.5 s** (proposal 37.0 s
including the model load; 255 reviews 2015.4 s at two lanes, about 7.9 s each); **255 of 255 reviewers returned a
usable vote** (0 abstentions, invalid or unavailable); 225 support / 30 oppose, weighted support 88.8 % on the 0.5
prior; all 30 objections came from Climate Risk Analysts (no climate risk assessment in the proposal, five wordings).
Asking the lead again with the same request and seed returned the identical proposal (25.6 s). One run: it does not
show that every fresh generation repeats exactly.

**Limits.** A live run takes about 34 minutes on this Mac with nothing else using the model, longer while you chat or
run a Stress Test. A run is tied to its chat: switching chats or Incognito, or closing or reloading the window
(`pagehide`), cancels it and it is not resumed (`ui/static/lead.js`, `reset()` → `discard()`). The consensus is simulated advice from personas, not a decision, and nothing is executed. With no
credibility evidence yet, every reviewer weighs the 0.5 prior.

### v1.0 text-first release — voice acceptance deferred by the owner (December 8, 2026)

**Status: released, tag `v1.0` (text-first).** Maximus v1.0 ships as a text-first app. This is not a 36-of-36 release: the six voice checks are
deferred by the owner's decision and are not counted as passing. The non-voice subsystems of the historical tally
(inference, GraphRAG, macOS bridge, swarm, HUD and daemon, six each) read **30 of 30**; HUD and daemon reached 6 of 6
when the native 60 FPS check passed on normal power (December 7). The checks below were made on the installed app.

#### Owner decision: v1.0 ships text-first; voice acceptance is deferred

On December 8, 2026 (about 00:15 IST) the owner decided: "Skip voice for this Maximus release. I'm choosing to ship
Maximus as a text-first app for now." All voice work stopped (room calibration, microphone tests, wake-word tests,
barge-in benchmarks). The voice code stays in the repository unchanged and voice stays off by default: both
LaunchAgents run with `MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`, `MAXIMUS_DUCK=0` (read from the installed plists on December
8), the installed app never starts the microphone on its own (only **Maximus → Calibrate Room Echo…** records, and only when chosen), and voice mode remains a separate, explicit Terminal command.
Ollama stays the model runner. Voice acceptance is **deferred by the owner's decision, not passed**. The voice record
as it stands:

| Voice check | Evidence | Status |
|---|---|---|
| Physical acoustic acceptance (echo never interrupts; "stop Maximus" over Maximus's speech does) | Room runs 1–4 failed (December 5 and 7–8; run 1 not certifiable: the playback reference started a second early and the default detector interrupted itself 4–10 times per sentence; run 2 mixture decision p95 547.1 ms and only 2 usable live trials; run 3 two live false interruptions; run 4 replies about as loud as the echo, mixture p95 552.82 ms); room run 5 (December 8) passed every fixed criterion and saved `data/voice_calibration.json` for the MacBook Air speakers and microphone | Passed once (run 5); deferred with voice |
| Barge-in aborts generation within 100 ms | Maximus's side ≤ 31.95 ms p95 on AC and ≤ 33.76 ms on battery with Low Power Mode; under the original wording it fails: Ollama 0.35.0 releases the cancelled runner slot 205.09 / 220.93 ms (AC, p50 / p95) and 517.00 / 555.60 ms (battery) after the onset | Passes only under the owner's December 7 redefinition; deferred with voice |
| Voice activation path (wake phrase, a question, sleep phrase) | Automated wake/sleep and voice tests only; never confirmed on the microphone (the saved data holds no voice turn) | Unverified; deferred |
| The other voice checks of the December 3 tally | Counted as passing then (voice 4 of 6) | Unchanged; deferred |

#### Non-voice release checks on the installed app (December 8, 00:20–02:46 and 13:44–14:38 IST)

Starting point: HEAD = origin/main = `b0b82f5`, three uncommitted UI files of this session only; saved counts 2 / 4 / 1;
AC power. Every probe used Incognito (RAM only) in a temporary, nonpersistent WebKit view of the installed app's own
page (`http://127.0.0.1:8001`, served from `/Applications/Maximus.app/Contents/Resources/ui/static`), on the user's
running services and local Ollama; the user's own window and chats were not used for evidence. No probe created
`data/watchlist.db`, `data/stress_replay.db` or `data/live_replay.db`, and `data/agent_credibility.db` was never
opened (filesystem metadata only).

Criteria applied: the question is answered with a correct reply; while Maximus works the page never
stalls for more than 100 ms (no requestAnimationFrame gap and no 16 ms timer delay above 100 ms) and `/health` answers
within 100 ms at p95; each Multiverse Monitor feature reaches its documented end state with no error.

| Check | Evidence | Result |
|---|---|---|
| A normal chat message is answered (installed app, Incognito) | "What is the capital of Japan?" → "The capital of Japan is Tokyo." in 22.4 s from a cold model; during a live Stress Test run "What is the capital of France?" → "The capital of France is Paris." in 20.1 s | **PASS** |
| The page stays responsive while Maximus answers | During the 22.4 s answer: frame gap p50 / p95 / max 17 / 18 / 68 ms (1,338 frames, 0 over 100 ms); 16 ms timer lateness 4 / 5 / 69 ms (0 over 100 ms); `/health` p50 / p95 / max 1.8 / 3.1 / 4.7 ms (88 requests). The message box is locked until the answer arrives: deliberate (`setBusy`), asserted by `tests/test_incognito_frontend.js`, not changed | **PASS** |
| Stress Test → Load sample → Run comparison → a cell's details | Live (`live_seeded`), Supply chain pack, one shock (supplier delay: `lead_time_days` 4.5 → 14.5, add 10), Incognito. First run 00:32 IST: result in 2,624 s (branch 1 took 1,410 s while the full suite ran, branch 2 about 1,214 s mostly idle); a chat question asked at t = 20 s was answered in 20.1 s. Second run on the installed page (01:54 IST, a background prediction sharing the model): result in 3,105 s, cell `supply_chain × supplier-delay` status ok, baseline 3.0 % → 0.0 % support (−3.0 pp, consensus flipped), execution source `live_model`, "Comparison ready (Incognito: not exportable).", export disabled; opening the cell's details took 935 ms and showed "223 of 256 matched personas changed position" with the replay reference. **Cancel** stopped a full-sample live run in 120 ms. The two live runs differ (2.5 % → 0.0 % in the first): they had different cutoffs, and fresh model generation is not claimed to repeat | **PASS** |
| Background prediction from one chat message | Incognito, **Background prediction** ticked, "Forecast supplier delays for the next quarter" on the installed page (8001): acknowledged with a job ID in 0.03–0.21 s (five submissions, 01:23–13:54 IST); chat questions asked while jobs ran were answered in 16.3 s and about 18 s. The installed page's own delivery of a finished job (headless Chrome, fixture job endpoints, 13:53): it polled the job, fetched `/result` with `incognito=true` and added the result as the next assistant message 8.05 s after launch, 0 page errors. Live jobs ran to their end in the daemon (job 1: 263 model requests ending 01:41; job `cd0d97c3…`, 13:47: still running at 14:28 with another job sharing the model, finished and expired by 14:37), but a live result reaching the page was **not observed**: each time the page was hidden when the job finished (the screen was locked; later the browser pane was hidden), the page stops following jobs while hidden, and a private result is dropped five minutes after it finishes (see Known limits) | Submission, acknowledgement and the page's handling **PASS**; live delivery **not observed** |
| Calibration & Reliability, Watchlist & Briefings, Persona Reliability: private states | In Incognito each drawer says it is hidden ("Evaluation reports are not loaded…", "Watchlists are not available, and no feed is read…", "Reliability diagnostics are not available, and no store is read…") with its controls disabled. Their empty saved-mode states would read or create the user's stores, so they were checked by the automated browser tests against temporary stores (`tests/test_calibration_drawer_browser.js`, `tests/test_reliability_browser.js`, `tests/test_watchlist.py`) | **PASS** |

#### Repair 14 — an opened Stress Test drawer pushed the conversation off the installed window

| Symptom | Root cause | Fix | Regression check |
|---|---|---|---|
| At the installed window's default size (1000 × 800) opening **Stress Test** made the monitor panel 831 px tall: the conversation shrank to 0 px and the message box went below the window. After **Load sample** the shock fields overflowed their rows and overlapped each other | `.replay-panel` never shrank and never scrolled, so an opened drawer took the conversation's height; each shock field kept its intrinsic width (about 156 px) inside a 110 px grid track | `ui/static/chat.css`: the panel may shrink and scrolls inside itself; the conversation keeps at least `min(140px, 20vh)`; shock fields size to their own column. `ui/static/replay.js`: an opened drawer scrolls to the top of the panel. With every drawer closed the panel still shows all drawers without scrolling | `tests/test_stress_browser.js`, a 1000 × 772 window (the default size minus the title bar): closed panel not scrolled; the opened drawer comes into view; before and after a run every shock field stays inside its row, the page does not scroll sideways, the conversation keeps ≥ 120 px and the message box stays on screen. It fails on the previous CSS ("sample: shock fields overflow or overlap") |

Focused after the repair: HUD render audit, `tests.test_stress`, `tests.test_web_ui`: 58 tests OK (52.2 s).

#### Known limits of this release (not failures)

- The **Stress Test** sample is a live run: 3 packs × 4 branches of 256 personas on `qwen2.5:14b`. On this Mac a
  live branch takes about 20 minutes end to end (about 14 ballots a minute; each model request 2.5–3.6 s, two at a
  time), so the whole sample would need about 4 hours, twice the 2-hour comparison limit
  (`core.pipeline.COMPARISON_SECONDS`). Packs that cannot finish live in time use the labelled deterministic reference
  instead; the result names each pack's execution source. While it runs, the progress line counts only finished
  branches ("Branch n of N"), so it reads "Branch 0 of 12" for the first 20 minutes or so. A one-pack, one-shock
  comparison took 44–52 minutes here (2,624 s and 3,105 s above, each with other work running alongside). **Cancel** stops a run at once (120 ms).
- While the window is hidden or the screen is locked (`document.hidden`) the page stops following background jobs
  (`ui/static/actions.js`); the prediction itself keeps running. A finished result is kept for five minutes
  (`core.swarm_jobs.RESULT_TTL`, documented), and so are the session's job events (`core.events`). In a saved chat the
  result is also saved to the chat; in Incognito it lives only in RAM, so if the window stays hidden for more than five
  minutes after the prediction finishes, that private result is not shown. Keep the window visible until it appears.
- The message box is locked while Maximus answers (by design).
- **Cmd + Option + M** needs Accessibility and Input Monitoring permission for Maximus.

#### Verification

- **Tests**, on exactly the committed code (the three UI files last changed at 00:27 IST; only these two documents
  changed afterwards): full silent suite 944/944 (231.6 s, 0 skips) on an idle machine at 01:17–01:21 IST; swarm
  determinism 48/48; HUD render audit OK (61 FPS in the test browser); `py_compile` and `git diff --check` clean. An
  earlier run under load (00:38, a live 14B Stress Test and another session's headless Chrome on the same Mac) had
  942/944: two headless-Chrome tests failed (a one-frame difference in the reduced-motion count; a 60 s panel wait) and
  both passed on an idle rerun at 00:56 (2/2).
- **Install** 01:21:51–01:22:07 IST: `bash scripts/install_desktop_app.sh` exit 0; `codesign --verify --strict --deep`
  valid; all 17 UI assets identical to the repository; Desktop link → `/Applications/Maximus.app`; `--self-test` ok
  (silent 1, tts 0, no recording at launch). Both LaunchAgents running (flags 1/0/0, socket 0600; `/` and `/health`
  200); their plists set `MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`, `MAXIMUS_DUCK=0`. The screen was locked from about 01:22,
  so **Quit Completely** could not be chosen then; the installed app's own page (port 8001) served the new assets
  throughout (hash match), and the user's open window shows them after it is reopened.
- **Saved data** (counts only, read-only; stores checked by filesystem metadata): 2 sessions / 4 messages / 1 fact
  before the suite, before the install and after the last probe (14:38 IST); `data/agent_credibility.db`,
  `data/watchlist.db`, `data/live_replay.db` and `data/stress_replay.db` absent. Every probe used Incognito.
- **Probe environment:** on this Mac a headless Google Chrome launched by Playwright closes its page about 30 s after
  launch and then exits with code 0, also on `about:blank` and with the screen unlocked, so it is not the page; the
  DevTools protocol log shows "Render process gone" first. The cause was not found. The repository's browser tests
  launch a browser per test and passed on the idle rerun; the two failures under load at 00:38 fit this (a closed page;
  a panel wait that ran out). The background prediction was therefore checked twice: the installed page's own handling
  of a finished job in headless Chrome with fixture job endpoints (well within 30 s), and a live job watched until the
  installed page showed its result in a visible browser page.

#### First use

1. Double-click **Maximus** on the Desktop (or open **Finder → Applications → Maximus**).
2. Type in the box at the bottom ("Ask, explore, or make a plan…") and press Return. For a private chat, first turn
   on **Incognito Mode** in the left sidebar: nothing is saved.
3. **MULTIVERSE MONITOR** sits above the conversation. Click a drawer's title to open it: **Calibration &
   Reliability**, **Watchlist & Briefings**, **Persona Reliability**, **Stress Test** (then **Load sample → Run
   comparison**). For a background forecast, tick **Full prediction (slow)** under the message box before sending.
4. The red close button and the header − only hide the window; the Dock icon or **Maximus → Show Maximus** brings it
   back. **Maximus → Quit Completely** stops the app and its background services.
5. The optional browser interface is `http://127.0.0.1:8000`. Voice mode is deferred and not part of v1.0.

### v1.0 finish — installed-app verification, desktop bridge repair, room run 3 (December 7, 2026)

**Status (superseded on December 8 by the [text-first release](#v10-text-first-release--voice-acceptance-deferred-by-the-owner-december-8-2026)): release candidate, not tagged yet.** All three acceptance checks that were open on December 5 now pass with evidence on this candidate: native HUD 60 FPS at normal power (with and without a live local 14B pack), the 100 ms interruption bound as the owner redefined it on December 7 (see [Owner decision](#owner-decision-the-100-ms-interruption-bound-is-measured-on-maximuss-side)), and the physical room check (room run 5, December 8, every fixed criterion passed; the calibration is saved for the MacBook Air speakers and microphone). One installed-build verification is still outstanding before `v1.0` is tagged: the documented voice activation path (wake phrase, a question, sleep phrase) has not yet been confirmed on the microphone; it is covered by the automated tests only.

| Open check | Requirement as written | Evidence on this candidate | Status | What closes it |
|---|---|---|---|---|
| Voice: physical acoustic acceptance | Echo of Maximus's own voice never interrupts it; "stop Maximus" over its speech does, on the real microphone and speakers | Room run 5 (December 8, below): every fixed criterion passed. Echo rejection 0 false (6 echo-only sentences, live and replayed); mixtures 6 of 6, p95 54.13 ms; live double-talk 5 of 5, 0 false, p95 48.70 ms. Runs 3 and 4 each failed one part (run 3: 2 live false interruptions; run 4: quiet recorded replies, mixture p95 552.82 ms) | **PASS** (run 5); calibration saved | Closed |
| Voice: barge-in aborts generation within 100 ms | As decided by the owner on December 7: every endpoint on Maximus's side within 100 ms (p95) of the speech onset; Ollama's handler exit and runner slot release recorded separately, not judged (originally the runner's slot release was judged too) | `tests/check_native_barge_in.py --server owned --trials 8 --warmups 2`, 8 of 8 trials each, no errors. AC, Low Power Mode off (23:46 IST): Maximus's side ≤ 31.95 ms p95 (trigger 30.07, playback flush 30.44, `say` exit 31.95, client socket shutdown 30.32, admission release 30.36, generation terminated 31.32). Battery, Low Power Mode on, on the committed candidate `a5eab55` (23:58 IST): ≤ 33.76 ms p95 (trigger 30.08, flush 30.35, `say` exit 33.33, socket shutdown 30.24, admission release 30.28, generation terminated 33.76). Recorded separately (Ollama 0.35.0): handler exit 31.90 / 33.70 ms p95; runner slot release 205.09 / 220.93 ms (AC, p50 / p95) and 517.00 / 555.60 ms (battery, Low Power Mode) | **PASS** under the owner's definition; the runner's slot release is still above 100 ms and stays recorded | Closed by the owner's decision. A runner that frees a cancelled slot sooner would shorten the wait before the next answer, not the interruption itself |
| HUD: sustained native 60 FPS | All five active stages, normal power | AC power, Low Power Mode off, built-in 60 Hz display, shipped assets from `/Applications/Maximus.app/Contents/Resources/ui/static`, 23:46–23:47 IST. `tests/check_native_hud_cadence.py`: synthetic workload (5 events/s plus a VAD thread) and `--live-pack` (a local 14B industry pack streaming throughout, first ballot after 6.5 s). In every active stage (listening, thinking, speaking, swarm active, replay active) of both runs: callback 60 FPS, HUD draw 59.99–60 FPS, frame-gap p95 18–19 ms (max 21 ms), JavaScript draw p95 1 ms; idle throttles to 30 FPS by design. No condition changed during sampling; first attempt each | **PASS** (`verified_normal_power_pass`, both runs) | Closed. The Low Power Mode evidence from Phase 31 stays the record for that condition |

The tally is unchanged in kind: the "33 of 36" figure is the historical subsystem tally from the December 3 release
verification (inference 6/6, GraphRAG 6/6, macOS bridge 6/6, swarm 6/6, voice 4/6, HUD and daemon 5/6), not a list
of 36 individually evidenced checks; the repository has no numbered 36-row list. The rows above are the three
individually evidenced checks that were open on December 5. With all three rows closed, the historical subsystem tally
reads 36 of 36; one of those checks (the interruption bound) passes under the owner's redefinition, not its original
wording.

#### Owner decision: the 100 ms interruption bound is measured on Maximus's side

After the AC measurement above, the owner was asked to choose between a backend migration (a local runner that frees
a cancelled slot within 100 ms) and measuring the abort on Maximus's side with Ollama's slot release recorded
separately. The answer, on December 7, 2026 (shortly before 23:58 IST), was: "Measure Maximus's side".

From this candidate on, the voice check "barge-in aborts generation within 100 ms" is judged on the endpoints Maximus
itself controls, each measured from the speech onset (`tests/check_native_barge_in.py`, kind `direct`): the barge-in
trigger, the playback flush (`Speaker.stop()` returned, `say` process group killed), the `say` exit, the client's socket
shutdown of the cancelled request, the inference admission release, and the cancelled generation's termination. Each
must stay within 100 ms at p95. Ollama's HTTP handler exit and its runner's `slot release` are still measured from the
owned server's log and reported every time, but they are not part of the verdict. This is a change to the requirement
made by the owner, not a new measurement of the old one: under the original wording the check still fails (runner
release 220.93 ms p95 on AC, 555.60 ms on battery with Low Power Mode). The visible consequence of the runner's delay
is the wait before the next answer after an interruption (follow-up first token 204.37 / 220.45 ms on AC, 516.11 /
554.82 ms on battery, against 91.72 / 144.78 and 105.48 / 177.91 ms on an idle warm runner).

#### Repair 12 — the desktop window's own controls did nothing in the installed app

| Symptom | Root cause | Fix | Regression check |
|---|---|---|---|
| In the installed app the header hide button (−) did nothing, links in answers did not open Chrome, **Maximus → Calibrate Room Echo…** and the calibration banner's **Cancel** did nothing. The red close button, the menu and the Dock still worked (native code) | pywebview 6.2.1 builds `window.pywebview.api` with `new Function`; the HUD's Content-Security-Policy (`script-src 'self'`, deliberately no `'unsafe-eval'`) blocks it, so the api object stayed empty and every injected control that called it failed silently. The mocked tests never ran a real WebKit page under the real policy | `app/desktop_bridge.py`: a WebKit script message handler (`maximusDesktop`) that needs no eval. The injected controls post one small JSON message; only the four existing `DesktopLinks` actions are reachable, each with exactly its fields, only from the main frame of the window's own loopback origin, and the action runs off the Cocoa thread. `app/web_ui.CONTENT_SECURITY_POLICY` is unchanged (now a named constant). `js_api` stays for existing callers | `tests/test_desktop_bridge.py` (10 tests), including a real windowless `WKWebView` under the production policy (`tests/desktop_bridge_probe.py`): new code 4 of 4 actions reach Python and a foreign loopback origin reaches none; the previous scripts reach none. Installed app: a background click on − left the old window on screen and hides the new one |

Commit `021e86a`. Full silent suite on that tree: 943/943 in 369.0 s; swarm 48/48; HUD render audit OK (17.8 s);
`py_compile` and `git diff --check` clean.

#### Installed-app verification (December 7, 22:48–23:15 IST)

Starting point: HEAD = origin/main = `2a6fddc`, clean tree, no tags; saved counts 1 session / 0 messages / 1 fact;
on battery (49 %) with Low Power Mode on.

- **Install** (`bash scripts/install_desktop_app.sh`, 23:11): exit 0; `codesign --verify --strict --deep` valid (ad hoc
  signature); all 17 `ui/` files in the bundle byte-identical to the repository; Desktop `Maximus.app` is a link to
  `/Applications/Maximus.app`; `--self-test` ok; `--calibration-preflight` ok with `records_audio: false` and no stored
  calibration.
- **Services**: both LaunchAgents restarted with `launchctl kickstart -k` in `gui/501` at 23:12:11: running, last exit
  0, `MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`, `MAXIMUS_DUCK=0`, `/tmp/maximus.sock` mode 600, `/` 200 (29.7 ms) and `/health`
  200 (2.4 ms). Resident memory 62 s later, no model loaded: assistant 43.7 MiB, web 60.1 MiB.
- **Native window, installed build** (opened through Launch Services; physical-device evidence): an Incognito question
  ("What is the capital of Japan?") was answered in the window; the red close button hides the window with the
  process alive; **Maximus → Show Maximus** and a Dock click restore it with the Incognito chat intact; the header −
  hides it (after repair 12); **Maximus → Quit Completely** ends the app, unloads both LaunchAgents and removes the
  socket; reopening the app restores both services.
- **Browser interface** (`http://127.0.0.1:8000`): an Incognito question was answered before and after the
  reinstall (real local model, first answer after a cold model load); a stress comparison was started and cancelled
  in Incognito.
- **Global shortcut Cmd + Option + M**: not active. The app logs `permission_required` at every launch: the
  reinstalled (ad hoc signed) app is not allowed under Privacy & Security → Accessibility and Input Monitoring. That
  grant is the user's decision; Dock, menu and Desktop-link access work without it.
- **Voice activation path** (wake phrase, a question, sleep phrase): covered by the automated voice and wake/sleep
  tests; not confirmed on the microphone in this session. I could not start voice mode myself, and the saved data
  shows no voice turn (no voice-modality message, no "Terminal & voice" session). With the app running, voice mode
  exits at once with "Maximus daemon is already running."; the README now says to choose **Quit Completely** first.

#### Room run 3 (December 7, 23:17:32–23:19:58 IST)

`.venv/bin/python -m voice.room_calibration run --save`, started after the user said "Ready"; MacBook Air speakers
and microphone (microphone authorized, no headphones), on battery (43 %) with Low Power Mode on; the repaired detector
from `2a6fddc`. Audio stayed in RAM; only the report's numbers were kept, outside the repository. **Nothing was
saved** (`data/voice_calibration.json` still does not exist), as designed for a run that does not pass.

| Check | Criterion (fixed before capture) | Measured | Result |
|---|---|---|---|
| Room noise | > −90 dBFS, clipping ≤ 0.1 % | −45.6 dBFS, 0 % | pass |
| Acoustic coupling | ≥ 6 dB | 22.3 dB (median of 6) | pass |
| Echo fit and held-out validation | 3 + 3 usable; 0 false interruptions | 6 of 6 usable; 0 live (default detector) and 0 replayed (calibrated) | pass |
| Fitted parameters | within bounds | delay 51.25 ms, echo gain 0.730, envelope strict 4.5 dB, safety 1.72 dB | pass |
| Mixtures | ≥ 4, all detected, p95 ≤ 97 ms, no regression | 9 of 9 detected, 0 false; **p95 57.65 ms** (defaults 524.09 ms; run 2 547 ms) | pass |
| Onset estimator | 0 false on echo-only; error p95 ≤ 50 ms | 0; 13.6 ms | pass |
| Live double-talk usable | ≥ 4 | 5 | pass |
| Live double-talk detection | ≥ 80 % | 3 of 5 (60 %): 28.39, 40.23, 40.87 ms | **fail** |
| Live false interruptions | 0 | **2** (trials 1 and 5) | **fail** |

Repair 11 fixed the latency it targeted (57.65 ms p95 against 547 ms). The run failed on two live interruptions with no
person speaking.

**What the trial measurements establish.** In trials 1 and 5 the live detector stopped the reading, and the
after-the-fact estimator found no near-end speech anywhere in the capture, which runs at least 1.7 s past the stop
(500 ms echo guard plus 120 frames), where no echo remains. The same estimator found every one of the 9 mixture
onsets (|error| p95 13.6 ms) and all three live replies (3.85–5.11 s into the sentence), so these are genuine false
interruptions, not missed estimates: the reading stopped before the person spoke, and they did not speak within the
capture. Ruled out with measurements, all silent (no microphone, speaker or `say`; `scratchpad/p33/diag`):

- the in-RAM reference falling behind playback on the longer sentences: under the same battery and Low Power Mode
  state the renderer delivered its first buffer 0.31–0.43 s and the whole double-talk sentence within 0.57 s of being
  asked (18–22 × real time; a one-time 2 s cold start per process), against `say`'s ~1 s from launch to sound;
- a speaking-rate mismatch between `say` and the reference: rendered lengths match the played lengths of run 3's six
  echo sentences within 12–42 ms;
- the two mechanisms the simulator can model: a reference anchored up to 150 ms after the echo arrives, and a
  high-pass (laptop-speaker) echo path. Fitted at the measured levels and replayed over twelve 10 s echo-only
  sentences each, neither produced a false interruption. The simulator's fit is tighter than the room's (safety
  0.0–0.2 dB, strict 3 dB against the room's 1.72 dB and 4.5 dB), so it does not reproduce whatever made this room's
  echo less predictable.

The report did not record when a false interruption was decided or which detector rule decided it, so the two
remaining candidates cannot be separated from run 3's numbers: (a) the calibrated echo-envelope or coherence rule
firing on Maximus's own echo during a long sentence (the room's fit left at most 1.5 dB between the strict margin that
fired on the fit trials and the one selected), or (b) the pre-anchor path, which judges frames by playback level alone
until `say`'s first word highlight arrives, firing on a short non-speech sound.

**Repair 13 — per-decision diagnostics (numbers only).** Each live double-talk trial now also reports
`decision_after_playback_start_ms` (negative when the decision came before the first spoken word),
`reference_anchored_at_decision`, and `replayed_decision_after_playback_start_ms`: the same calibrated detector replayed
over the frames it had seen up to that decision with the complete, anchored reference. Equal values mean the
calibrated echo rules fired (candidate a); a null replay means only the live, unanchored path did (candidate b). The
detector, the criteria and the stored format are unchanged; the drawer ignores trial events. Test:
`test_a_live_decision_is_attributed_to_the_echo_rules_or_the_unanchored_path` plus assertions in the loud-room session
test (71 tests in `tests/test_phase32_room_echo.py`).

#### Room run 5 — passed (December 8, 00:06:28–00:08:37 IST)

Started after the user said "Ready", on `88792c3`, same command, route (MacBook Air speakers and microphone,
microphone authorized, no headphones), detector and criteria; AC power, Low Power Mode off. The only change was the
instruction given to the user before the run: answer each "now" with "stop Maximus" as firmly as when interrupting
(run 4's replies had been about as loud as the echo). Audio stayed in RAM. **Every criterion passed and the
calibration was saved**: `data/voice_calibration.json` (570 bytes, mode 600, git-ignored; derived numbers only:
floor, margin, echo gain, delay, the 30-tap echo envelope, its safety factor and strict margin, the room noise level and
the route key `BuiltInMicrophoneDevice|imic|BuiltInSpeakerDevice|ispk`). `voice.room_calibration status` now reports
`stored_calibration: applied` for this route; on any other route voice mode keeps the defaults.

| Check | Criterion (fixed before capture) | Measured | Result |
|---|---|---|---|
| Room noise | > −90 dBFS, clipping ≤ 0.1 % | −47.4 dBFS, 0 % | pass |
| Acoustic coupling | ≥ 6 dB | 16.3 dB (median of 6) | pass |
| Echo fit and held-out validation | 3 + 3 usable; 0 false interruptions | 6 of 6 usable; 0 live (default detector), 0 replayed (calibrated) | pass |
| Fitted parameters | within bounds | delay 50.75 ms, echo gain 0.300, floor 0.0165, margin 2.2, envelope strict 3.0 dB, safety 1.74 dB | pass |
| "stop Maximus" clips | ≥ 2 usable | 2 (−24.0 and −25.8 dBFS); the third began before its window and was excluded | pass |
| Mixtures | ≥ 4; 100 % detected; p95 ≤ 97 ms; no regression | 6 of 6, 0 false, **p95 54.13 ms** (p50 42.51); defaults 5 of 6, p95 343.44 ms | pass |
| Onset estimator | 0 false on echo-only; found on every mixture, \|error\| p95 ≤ 50 ms | 0; 0 not found, 13.65 ms | pass |
| Live double-talk | ≥ 4 usable; ≥ 80 % detected; 0 false | **5 of 5, 0 false**, 21.61–48.70 ms (p95 48.70); flush p95 1.17 ms | pass |

Replies were 3.2 to 7.8 dB above the held-out echo (run 4: −1.0 to +2.0 dB). Every live decision was taken with the
reference anchored, 3.06–4.71 s into the sentence, and the replayed calibrated detector decided on the same frame:
the calibrated echo rules made all five decisions. Across runs 3–5 the live part has now produced 2 false interruptions
in 15 sentences, both in run 3 before the diagnostics existed; runs 4 and 5 had none in 10.

#### Room run 4 (December 8, 00:01:23–00:03:31 IST)

Started after the user said "Ready", on the committed candidate `69ba15e` (repair 13's diagnostics in place), with the
same command, route (MacBook Air speakers and microphone, microphone authorized, no headphones) and criteria; on AC
power with Low Power Mode off. Audio stayed in RAM; **nothing was saved** (`data/voice_calibration.json` still does not
exist).

| Check | Criterion (fixed before capture) | Run 3 | Run 4 | Run 4 result |
|---|---|---|---|---|
| Room noise | > −90 dBFS, clipping ≤ 0.1 % | −45.6 dBFS | −60.8 dBFS, 0 % | pass |
| Acoustic coupling | ≥ 6 dB | 22.3 dB | 30.4 dB | pass |
| Echo fit and held-out validation | 3 + 3 usable; 0 false interruptions | pass | 6 of 6 usable; 0 live, 0 replayed | pass |
| Fitted parameters | within bounds | strict 4.5 dB, safety 1.72 dB | delay 52.75 ms, gain 0.322, strict 4.5 dB, safety 2.36 dB | pass |
| Mixture detection | 100 % of ≥ 4 | 9 of 9 | **8 of 9** (1 missed) | **fail** |
| Mixture latency | p95 ≤ 97 ms | 57.65 ms | **552.82 ms** (p50 72.34) | **fail** |
| No regression against the defaults | false ≤ default, detected ≥ default | pass | 0 vs 0 false; 8 vs 6 detected | pass |
| Onset estimator | 0 false on echo-only; found on every mixture, \|error\| p95 ≤ 50 ms | pass | 0 false; **1 not found, p95 517.94 ms** | **fail** |
| Live double-talk | ≥ 4 usable; ≥ 80 % detected; 0 false | 3 of 5, **2 false** | **5 of 5 detected, 0 false**, 28.05–59.97 ms (p95 59.97) | pass |

**The live part now passes, and the diagnostics say how.** Every one of the five live decisions was taken with the
reference anchored, 2.10–5.79 s into the sentence, and the calibrated detector replayed over the same frames decided on
exactly the same frame. The calibrated echo rules made all five decisions, 28–60 ms after the person's onset, with no
false interruption. Run 3's two false interruptions did not recur, so their rule is still unidentified; the fields are
in place for any future occurrence.

**Why the mixtures failed.** The mixtures add the three recorded "stop Maximus" replies to the held-out echo at their
recorded level. The replies were much quieter relative to Maximus's echo than in run 3:

| | Held-out echo | Recorded replies | Reply minus echo |
|---|---|---|---|
| Run 3 | −24.0 to −24.3 dBFS | −19.3 to −20.9 dBFS | **+3.1 to +5.0 dB** |
| Run 4 | −30.9 to −31.3 dBFS | −29.3 to −31.9 dBFS | **−1.0 to +2.0 dB** |

At about 0 dB the calibrated envelope rule, which needs a slice about 7 dB above the predicted echo (strict 4.5 dB on
top of the 2.36 dB safety factor), can only decide in a pause of Maximus's own speech. The run shows that signature:
in held-out sentence 6 all three replies were decided at the same moments (520.88, 552.82 and 552.82 ms), whatever
the reply; sentence 4 missed the reply at +0.1 dB; sentence 5 happened to pause early (41–72 ms). The after-the-fact
estimator, which uses the same energy model, lost the same onsets (errors 223–518 ms and the one not found), so the
replies were genuinely under the echo there, not misjudged by the live detector alone. Run 2 showed the same
signature at about 4 dB under an older rule.

The criteria and the detector were not changed after this run. The replies are recorded in silence after the cue
"now"; the live interruptions, spoken over Maximus's reading, were all heard within 60 ms, which suggests the user
spoke louder when actually interrupting than when answering the cue. Not established: the live speech level is not
measured.

#### Normal-power hardware checks (December 7, 23:46–23:47 IST)

The charger was connected after room run 3 (AC power, Low Power Mode off, battery 48–49 %). Free memory was 77 % before
the probes; the user's Ollama service held no model. The probes ran one after another on the final code:

- **Interruption pair** (owned server; the user's server was not touched): every endpoint inside Maximus is decided
  within 32 ms of the voice onset; Ollama's runner frees the cancelled slot 205.09 / 220.93 ms (p50 / p95) after the
  onset, about 175 ms after its own HTTP handler has already exited. Normal power halves the battery figure but does
  not reach 100 ms. The client is at its floor (socket shut 30 ms after the onset), the runtime is Ollama 0.35.0, and
  its documented server options have nothing for cancellation, so no compatible fix exists on this side. The owner then
  chose to judge this check on Maximus's side (above). The same probe on the committed candidate `a5eab55`, on battery
  with Low Power Mode at 23:58 IST (the charger had been disconnected), gave ≤ 33.76 ms p95 on Maximus's side and a
  517.00 / 555.60 ms runner release; the shared service held no model before or after, and nothing was left running.
- **Native HUD cadence**: `verified_normal_power_pass` without and with the live pack (table above). The live pack ran
  on the user's own Ollama service (the probe's design: the swarm worker's client is bound to 11434); it loaded
  `qwen2.5:14b` there, and the service released it on its own 5-minute keep-alive. Nothing was unloaded or restarted.

No probe process, owned server, `say` child, panel or temporary directory remained; the repository tree was unchanged.

#### Verification and deployment (final candidate)

Full silent suite on the final code (the exact `AGENTS.md` command): **944/944 in 235.5 s, 0 skips** (943 plus the new
diagnosis test), with the charger connected; `tests.test_backtest tests.test_swarm` 48/48; the HUD render audit OK
(11.5 s); every tracked Python file compiles with `py_compile`; `git diff --check` clean. `tests/test_phase32_room_echo.py`
71/71 (its `SpeakerAnchorTests` need a real pseudo-terminal, so they run outside the command sandbox).

The installed app was built from `021e86a` (repair 12) and needs no rebuild for repair 13: its frozen archive contains
no `voice` module, and **Calibrate Room Echo…** runs `python -m voice.room_calibration` from the project with the
project's interpreter. Services at 23:47 IST (after the user's own Quit Completely and reopen at 23:21): both
LaunchAgents running, flags `1/0/0`, `/tmp/maximus.sock` mode 600, `/` 200 and `/health` 200; the 23:12 deployment
measurement (assistant 43.7 MiB, web 60.1 MiB, no model loaded) stands; resident sizes after the model probes are not
comparable because macOS compressed idle memory while the 14B runner was loaded.

#### Saved counts

Read-only (`mode=ro`), counts and timestamps only, never contents: **1 session, 0 messages, 1 fact** from 22:48 through
23:15 and after room run 3. At 23:21:30 IST a new chat session appeared when the user reopened the app, and at 23:28 and
23:29 it received two typed exchanges (two text messages from the user, two replies), so the counts became **2 sessions,
4 messages, 1 fact**. No message has voice modality. These are the user's own chats, not test data (every probe in this
session used Incognito or temporary stores); nothing was restored or removed. The same 2 / 4 / 1 was read before the final suite (23:41), before the hardware probes (23:46) and after them (23:47),
and again after room runs 4 and 5 (00:11:58 on December 8).
`data/agent_credibility.db`, `data/watchlist.db`, `data/live_replay.db` and `data/stress_replay.db` do not exist
(filesystem metadata only). `data/voice_calibration.json` exists since room run 5 (00:08 IST, 570 bytes, mode 600):
the derived numbers of that passing run, written by the calibration itself.

#### First use

1. Open **Finder → Applications → Maximus** (or double-click **Maximus** on the Desktop).
2. Type in the box at the bottom ("Ask, explore, or make a plan…") and press Return. For a private test, first turn
   on **Incognito Mode** in the left sidebar: nothing is saved.
3. The red close button and the header − only hide the window; click the Dock icon or choose **Maximus → Show
   Maximus** to bring it back. **Maximus → Quit Completely** stops the app and its background services; reopening the
   app restarts them.
4. Decision tools are in **MULTIVERSE MONITOR** above the conversation (for example **Stress Test → Load sample → Run
   comparison**).
5. Voice: choose **Quit Completely**, then run `.venv/bin/python -m app.main --voice` from the `Maximus` folder, say
   "Maximus online", ask, and say "Stand down Maximus"; Control-C ends it; reopen the app afterwards. On the MacBook
   Air speakers and microphone voice mode uses the room calibration saved on December 8; run **Maximus → Calibrate
   Room Echo…** again only after changing the room, the speakers or the microphone.
6. The optional browser interface is `http://127.0.0.1:8000`.

### Phase 32 and Whole-Product Audit — v1.0 Release Candidate, untagged (December 5, 2026)

**Status: release candidate, not tagged.** 33 of the 36 acceptance checks recorded in
[the readiness rubric](#december-3-release-verification) have evidence. Three stay open, and
none of them can be closed by code in this checkout:

| Open check | Requirement as written | Evidence now | Status | Smallest action that closes it |
|---|---|---|---|---|
| Voice: physical acoustic acceptance | Echo of Maximus's own voice never interrupts it; "stop Maximus" over its speech does, on a real microphone and speaker pair | Two physical runs on December 5 (MacBook Air speakers and microphone). After the anchoring repair below: 0 false interruptions in 6 echo-only sentences, 9 held-out mixtures and the live double-talk; every mixture detected, but the decision took 127 / 547 ms (p50 / p95) after the onset of "stop Maximus" against a 97 ms limit, and only 2 of 5 live double-talk trials were usable. Repair 11 (below) adds a calibrated echo-envelope test to the live detector; in the simulator at the measured levels every reply is now decided with no false interruption, p95 60 ms (100 ms when the echo drifts ±3 dB), where the previous rule missed 20 of 22 | Echo rejection PASS; interruption latency FAIL until re-run | One more room run with the repaired detector, with the user present |
| Voice: barge-in aborts generation within 100 ms | Measured from speech onset | Local abort 30.4 ms p95 from onset; Ollama 0.35.0's runner frees its slot 439.7 / 450.4 ms (p50 / p95) after the trigger | Local PASS; runner release FAIL as written | A runner that frees a cancelled slot sooner (not an Ollama setting; the client is already at its floor) |
| HUD: sustained native 60 FPS | All five active stages, normal power | Only Low Power Mode periods were available (WebKit delivers 30 Hz callbacks there); the Mac was still on battery with Low Power Mode at the 14:30 IST session | UNVERIFIED | `tests/check_native_hud_cadence.py` (with and without `--live-pack`) while on AC power |

The six-subsystem rubric gives equal weight to six checks per subsystem; the repository has no numbered
36-row list, so the tally above uses the subsystem counts recorded with the December 3 release verification (inference 6/6,
GraphRAG 6/6, macOS bridge 6/6, swarm 6/6, voice 4/6, HUD and daemon 5/6) and re-checks every row this work touched.

#### Phase 32 — explicit room echo calibration

`voice/room_calibration.py` runs a foreground, two-minute calibration only when a person asks for it: from
**Maximus → Calibrate Room Echo…** in the desktop app (`app/desktop_calibration.py` starts one child process
with the speaking/listening environment; the window and both LaunchAgents stay silent) or from
`.venv/bin/python -m voice.room_calibration run --save`. It measures room noise, reads six known sentences
through the production speech path (three fit the echo model, three are held out), mixes three recorded
"stop Maximus" replies into the held-out echo at known onsets, and asks for five live interruptions with the
fitted parameters in place. Every threshold and minimum trial count is fixed in `voice.echo.CRITERIA` before any
audio is captured. Audio stays in RAM. Only bounded derived numbers (noise floor, echo level and delay, margin)
are stored, in `data/voice_calibration.json` (mode 0600), only with `--save`, outside Incognito, after every
criterion passed, and only for the speaker/microphone route that was measured. A failed, cancelled,
interrupted, clipped, silent or route-changed run changes nothing. It never reads or changes the macOS volume
or pauses media. `status` reads the stored record without opening a device. App launch, daemon restart, HUD
opening and the automated tests never record (`tests/test_phase32_room_echo.py`, 63 tests, with a deterministic
room simulator in `tests/room_simulation.py`). Two physical runs with the user present followed on December 5 (see
[First physical room runs](#first-physical-room-runs-december-5-2026-1431-and-1441-ist)).

#### First physical room runs (December 5, 2026, 14:31 and 14:41 IST)

The user was present in a quiet room; the route was the MacBook Air speakers and microphone (microphone authorized,
no headphones), on battery with Low Power Mode on (68–70 %; the charger was not connected). Both runs used
`.venv/bin/python -m voice.room_calibration run --save`. Audio stayed in RAM; only the derived report numbers were
kept (outside the repository). **Neither run saved a calibration**, as designed for a run that does not pass, so
`data/voice_calibration.json` still does not exist and voice mode keeps its defaults.

**Run 1 found a defect.** It stopped after the echo sentences as `not_certifiable` / `insufficient_signal`: all six
echo trials were marked `reference_incomplete` although the echo was clearly measured (room noise −48.1 dBFS, echo
coupling 19.7–20.9 dB, no clipping), and the default detector interrupted itself 4–10 times per sentence. Two RAM-only
diagnostics (numbers only) showed that the in-RAM playback reference was complete (5,503 ms, exactly the length of
`say -o` for the same sentence) but that `say` started sounding **1.00–1.06 s after it was launched**, while
`utils/tts.Speaker` anchored the reference (`start_ns`) at process launch. The reference was therefore a second
ahead of the sound, beyond the detector's 600 ms alignment search; the calibration compared the reference's length
with the process lifetime. `say --interactive` prints its first word highlight 961–993 ms after launch, 50–70 ms
before the echo arrives.

Repair 10: `utils/tts` now runs `say --interactive=bold` on a pseudo-terminal whenever a playback reference exists
(explicit voice mode and calibration; silent services never create one) and sets `reference.start_ns` when the first
highlight arrives (`SPEECH_STARTED`). Until then the reference is not used and the detector falls back to the
playback level, as it already did when the native reference was unavailable. `voice/room_calibration` treats a
reference that never starts as unavailable instead of raising. Regression checks: `SpeakerAnchorTests` (fake `say`
children that only print; anchored at the highlight, a highlight split across reads, no highlight leaves the
reference unused, plain speech unchanged) and three simulated sessions with a one-second launch gap
(`tests/room_simulation.FakeVoice(launch_ms=..., anchor=...)`); four of them fail on the previous code.

**Run 2 (after the repair) did not pass.**

| Check | Criterion (fixed before capture) | Measured | Result |
|---|---|---|---|
| Room noise | > −90 dBFS, clipping ≤ 0.1 % | −48.4 dBFS, 0 % | pass |
| Acoustic coupling | ≥ 6 dB | 20.7 dB (median of 6) | pass |
| Echo fit and held-out validation | 3 + 3 usable trials; 0 false interruptions | 6 of 6 usable; 0 live and 0 replayed false interruptions (run 1: 4–10 per sentence) | pass |
| Fitted parameters | within `voice.echo.BOUNDS` | delay 46.5 ms, echo gain 0.454, floor 0.0148, margin 2.2 | pass |
| "stop Maximus" clips | ≥ 2 | 3 (−24.4 to −23.1 dBFS) | pass |
| Mixtures (each clip in each held-out echo) | ≥ 4; all detected; no false interruption; no worse than defaults | 9 of 9 detected, 0 false; identical with the defaults | pass |
| Mixture decision latency | p95 ≤ 97 ms | p50 127.3 ms, p95 547.1 ms (39 ms in one echo sentence for all clips, 127 ms in another, 97–547 ms in the third) | **fail** |
| Onset estimator | 0 detections on echo only; error p95 ≤ 50 ms | 0; 15.6 ms | pass |
| Live double-talk | ≥ 4 usable; ≥ 80 % detected; 0 false | 2 usable of 5 (two started before the sentence was audible, one had no near-end speech); 1 detected at 110 ms, 1 missed; 0 false | **fail** |

So the repaired reference does what the first half of the check asks: Maximus's own voice did not interrupt it.
The second half fails on this Mac: while its own echo is loud (only about 4 dB below the user's voice), the detector
needs 39–547 ms to accept "stop Maximus", depending on what Maximus is saying at that moment. The likely cause is
the detector's rule: a frame that still correlates with the reference, or is not louder than the predicted echo by
the margin, counts as echo.
That needs detector work (repair 11 below) and another session with the user. The thresholds were not changed. Separately, the one-second gap before each `say` clause sounds is itself a voice-mode latency
(measured on battery with Low Power Mode; not yet measured on AC).

#### Repair 11 — hearing "stop Maximus" over loud echo (simulator-verified; room run pending)

**What run 2's numbers show.** Within each held-out echo sentence, the three different "stop Maximus" clips were
decided at the same moment: 39 ms for all three in one sentence, 127 ms for all three in another. The decision
waited for a pause in Maximus's own reading, not for anything in the phrase. At about 4 dB above the echo the
person's voice still correlates with the reference (coherence ≥ 0.42), so `PlaybackReference.echoes` calls the
frame echo, and its energy fallback needs roughly 7 dB above the loudest nearby predicted echo.

**Fix.** A calibration now also stores the echo's 300 ms energy envelope (`voice.echo.fit_echo_envelope`, which run 2
already used to date near-end onsets: 0 false detections on echo only, error p95 15.6 ms): 30 non-negative taps
mapping the reference's power in each 10 ms frame to microphone power, a 95th-percentile safety factor and a strict
margin. `PlaybackReference.near_end` predicts the echo for each 10 ms microphone slice from the reference's last
300 ms; `StreamingVAD.feed` now also accepts a slice the coherence rule calls echo when it is louder than that
prediction × safety × margin. Everything else is unchanged: VAD speech, at least twice the noise threshold, two
consecutive slices. `fit_calibration` tries margins of 3, 4.5, 6 and 9 dB (`ENVELOPE_STRICT_DB`) and keeps the most
sensitive one that raises no interruption when the production detector is replayed over the fit sentences; if none
does, the calibration carries no envelope. The held-out validation, mixtures and live double-talk then judge it
against the unchanged `CRITERIA`. Validation refuses a stored envelope with the wrong number of taps, a negative,
non-finite or boolean value, a margin outside 3–9 dB, a safety factor outside 1–1000, no noise level, or a total
gain more than 20 dB from the fitted coherent gain, so a stored model can never predict almost no echo for a route
that has one. Without a calibration, or with one saved before this repair, the detector behaves exactly as before.
The stored file gains 30 numbers and two scalars (about 570 bytes in total); no audio. The double-talk prompts now
ask the person to wait until they hear Maximus reading, because two of run 2's five interruptions began before the
sentence was audible.

Simulator evidence (production WebRTC detector; scratch harness outside the repository). Each row fits a calibration
on three simulated echo-only sentences, then places a −24 dBFS reply at 22 points across a 5 s sentence and plays
13 more echo-only sentences the fit never saw. "Missed" means not decided within the 1 s window.

| Room (noise −48 dBFS, echo −28 dBFS, 46 ms path) | Before (`b4499c4`): decided / missed, p50 / p95 | After: decided / missed, p50 / p95 (max) | False interruptions, before → after |
|---|---|---|---|
| Reverberant tail (the measured room) | 2 / 20, 130 / 390 ms | 22 / 0, 40 / 60 ms (60) | 0 → 0 |
| Same with speaker distortion | 3 / 19, 390 / 390 ms | 22 / 0, 40 / 50 ms (60) | 0 → 0 |
| Same with the echo drifting ±3 dB within a sentence | 2 / 20, 130 / 390 ms | 22 / 0, 50 / **100** ms (130) | 0 → 0 |
| Quiet echo (−40 dBFS, no tail) | 22 / 0, 50 / 60 ms | 22 / 0, 40 / 50 ms (50) | 0 → 0 |

Every fit chose the 3 dB margin. The drifting echo is the one condition over 97 ms (p95 100 ms): a model error of
a few dB costs latency, not false interruptions. Whole simulated calibration sessions at the measured levels with a
one-second `say` launch gap: before, 0 of 5 live interruptions detected (5 missed); after, 5 of 5 in 20–80 ms, with
no false interruption in six echo sentences, the held-out validation or the live part.

Regression checks (`EchoEnvelopeTests`, 7 tests; `tests/room_simulation.detector_trial`, `fit_room`, `LOUD_ROOM`):
a simulated session at the measured levels with a one-second `say` launch gap passes with 5 of 5 live
interruptions detected and no false one, and fails on the previous code (0 of 5 detected); a detector sweep with
both the energy and the WebRTC backends decides all 12 replies within 97 ms (p95) and raises nothing on six held-out
echo-only sentences, while the previous rule (no calibration, or a calibration without the envelope) misses most of
them; the margin search rises until the fit sentences stay silent and drops the envelope when no margin works;
tampered envelopes are refused; older calibrations stay valid. Two existing tests changed deliberately: the stored
calibration may now carry the envelope fields (still derived numbers only), and the "detector that suppresses every
interruption" double now suppresses the envelope test too.

**Limits.** This is simulator evidence. The simulated echo path is linear with a fixed reverberant tail; the real
path needed a 1.74 dB safety factor (the simulator 0–1.5 dB), and the real room may choose a higher margin. Whether
"stop Maximus" is decided within 97 ms in this room is known only after another run with the user present.

**Verification (15:16–15:32 IST, battery 60 %, Low Power Mode on).** The complete silent run passed **933/933 in
353.4 seconds** (926 plus 7 new tests; `tests/test_phase32_room_echo.py` now has 70); swarm and backtest 48/48;
`py_compile` and `git diff --check` clean; `tests/check_recorded_echo.py --native` (uncalibrated native reference
against a silent `say -o` rendering) 0 false onsets. The new tests were also run against a copy of `b4499c4` with
only the two test files replaced: the loud-room session fails there (`failed` instead of `passed`, 0 of 5 live
interruptions detected) and the other new tests fail on the missing envelope interface. The app was rebuilt and
reinstalled (exit 0, strict/deep signature valid, Desktop link unchanged, 17 `ui/` files identical, `--self-test` ok,
`--calibration-preflight` ok with `records_audio: false` and no stored calibration). Both LaunchAgents were
restarted at 15:31:16: running, last exit 0, flags `1/0/0`, socket mode 600, `/` and `/health` 200; resident memory
68 s later, no model loaded: assistant 43.8 MiB, web 61.9 MiB. Saved counts stayed **1 session, 0 messages, 1 fact**;
no calibration, credibility, watchlist or replay store exists; no probe or `say` process remained. No microphone
was opened for this repair.

#### Audit scope and method

Every feature reachable from the desktop app, the HUD, the HTTP API, the Unix socket, the CLI scripts and voice
mode was traced from its entry point to its implementation, then checked through that caller: unit and
integration tests, real loopback sockets, the real FastAPI app, isolated daemon/web child processes driven by
headless Chrome, and the real local model. Stores were temporary (`build/isolated-state/…`, guarded by
`tests/isolation.py`, which also covers child processes); `osascript` and `open` were mocked; the live
credibility database was never opened; no message was sent, no real file deleted and no live chat used. A
pre-audit copy of the tree (Phase 32 code with the audited runtime files restored from `HEAD`) was kept outside
the repository to show each new regression test failing before its fix.

#### Repaired defects, by user impact

| # | Symptom | Root cause | Fix | Regression check (fails before, passes after) |
|---|---|---|---|---|
| 1 | Half of real chat replies said "trouble accessing my core neural link (Ollama)" although Ollama was running: 5 of 10 probe prompts on this Mac | One 15-second wall clock covered model loading, prompt evaluation (~3.6k tokens) and decoding at about 6 tokens/s, and a timeout was reported as an unreachable server | `models/llm.py`: 15 s is now the longest silence once a reply streams; 90 s to the first token; 150 s per generation; one 240 s budget for all generations of a turn (`core/assistant.py`); a timeout gets its own reply (`GENERATION_TIMEOUT_REPLY`); `utils/network.py` takes a `ceiling` only local generation uses | `GenerationBudgetTests` (slow steady stream completes; silence after the first token is a named stall; a spent turn budget never connects), `TimeoutReplyTests`; real model: 10 of 10 answered |
| 2 | The same budget cut off every other chat caller: a session chat over IPC, the HUD chat, `scripts/text_mode.py "question"` and a confirmed action that took longer than 15 s reported failure while the daemon kept working | Clients used the 15-second socket budget for a whole turn | `utils/ipc.CHAT_RESPONSE_TIMEOUT` (300 s) for session chats, plain CLI lines and HUD confirmations; the HUD shows "Running the confirmed action…" | `test_a_chat_client_waits_past_the_15_second_io_budget`, `test_the_text_client_waits_for_a_plain_chat_turn`, `test_a_confirmed_action_gets_the_chat_turn_budget` |
| 3 | A confirmed action with a non-ASCII receipt (for example Cyrillic or emoji text) was reported as an error after it had run, inviting a duplicate; a confirmation request with long emoji text never showed its Confirm panel | Event payloads are capped at 3,072 bytes of ASCII-escaped JSON, but the code cut text by characters (one character can take 12 bytes) and the event error escaped | `core.events.fit_text` trims by escaped bytes; both emits are guarded so the action result or the pending confirmation is always returned | `ConfirmationReceiptTests` (real socket: one execution, one receipt, a second confirm refused), `EventBudgetTests` |
| 4 | `open_target` (a model tool that needs no confirmation) would launch `.command`, `.tool`, `.terminal`, shell scripts, `.jar`, installers, configuration profiles and bare executables through `open`, so injected text could run code | Files were passed to `open` without regard to whether opening runs them | `utils/mac_automation._runnable_file` refuses runnable files (by suffix, or the executable bit without a suffix) with an explanation; documents and folders open as before | `RunnableFileTests` (eight runnable kinds plus a symlink refused through the dispatcher; documents and folders still open) |
| 5 | When the daemon was down, Confirm returned HTTP 500; the HUD said "Request the action again" (a possible duplicate) or "Action completed." for an error | No error handling around the confirmation exchange; the panel did not check `response.ok` | `app/web_ui.confirm_action` returns 503 with a "may still finish" message; `ui/static/actions.js` reports failures and tells the user to check before asking again | `ConfirmEndpointTests` |
| 6 | After one failed graph write (for example a transient SQLite I/O error), watchlist ingestion stayed `ingest_deferred` and swarm evidence was silently dropped until the daemon was restarted | A failed `AsyncGraphWriter` refuses all later work and nothing replaced it | `AsyncGraphWriter.failed`; `MemoryManager.live_writer()` drains and stops the failed writer and starts a new one; used by evidence writes, `core/watchlist._default_writer` and `core/data_envelope` | `GraphWriterRecoveryTests` (three interrupted writes each retried and stored, no thread leaked; the watchlist gets the restarted writer) |
| 7 | Graph retrieval slowed linearly with the write queue: 146 ms at 2,047 queued nodes and 170–216 ms while a writer flooded the queue, above the 150 ms bound | `GraphMemory.search` re-embedded every queued node on every query | The embedding is cached on the queued record (computed once per queued version); ranking is unchanged | `PendingRetrievalTests` (two embeddings instead of 130 for repeated searches; identical ranking) |
| 8 | Saved chats can disappear with no trace (the 2/126/1 to 1/0/1 drop is still unexplained) | Neither a user deletion nor the 30-day retention left any record | `utils/memory` logs counts only (no IDs, titles or contents): "A saved chat with N message(s) was deleted on request." and "Session retention removed N saved chat(s) with M message(s)…" | `SavedChatDeletionRecordTests` |
| 9 | Four test modules (`test_triggers`, `test_memory_bank`, `test_mac_automation`, `test_text_ipc`) never ran under `unittest discover`, so their checks (including the consequential macOS actions) were unverified | Script-style modules with only a `main()` | `tests/script_checks.py` and a `load_tests` hook in each module | They now run in the suite (4 more tests; `utils/mac_automation.py` line coverage 61.4% → 73.0%) |
| 10 | In explicit voice mode and calibration, Maximus's own speech interrupted it 4–10 times per sentence and the room calibration could not use any echo trial (first physical run) | The playback reference was anchored when `say` launched, about one second before it sounded | Anchor at `say`'s first spoken-word highlight (`utils.tts.SPEECH_STARTED`) | `SpeakerAnchorTests`, launch-gap simulations; physical run 2: 0 false interruptions |

Two contract tests were updated to the new budgets (`tests/test_stability.py`, `tests/test_phase31_interruption.py`:
the socket keeps the 90 s first-token limit until the first line, then 15 s), and a test double in
`tests/test_swarm_replay_and_unified_hud.py` now forwards the `response_timeout` keyword of `utils.ipc.exchange`.
No assertion was removed or relaxed and no test was skipped.

#### Coverage map

Denominators: 919 automated tests (894 at the start of the audit, +4 previously undiscovered modules, +21
regression tests in `tests/test_product_audit.py`); 77 first-party runtime files, in-process line coverage
**86.4%** (14,286 of 16,535 executable lines; 84.6% before the audit). Child processes are not traced, so
`utils/_sandbox_runner.py` (27%), the daemon entry points in `app/main.py` (59.8%) and the CLI scripts read low
while being exercised in subprocesses. Evidence labels: *mocked* (subprocess/`osascript`/Cocoa replaced),
*synthetic* (fixture data, injected ballots, simulated audio), *real model* (local `qwen2.5:14b`), *physical*
(real room and devices).

| Feature or contract | Implementation and callers | User entry point | Parameters and defaults | Verification | Finding or evidence | Status |
|---|---|---|---|---|---|---|
| Native desktop app, single instance, hotkey | `app/desktop.py`, `desktop_hotkey.py`, `desktop_instance.py` | Maximus.app, Cmd+Option+M | `MAXIMUS_PROJECT_ROOT` (installed root) | `test_desktop` 25, `test_desktop_hotkey` 35, `test_desktop_instance` 9; installed `--self-test` | mocked Cocoa; real self-test at deployment | Verified |
| LaunchAgents and packaging | `app/desktop_services.py`, `scripts/install_desktop_app.sh`, `build_desktop_app.sh` | install script, app start | silent/TTS/duck `1/0/0` | `test_desktop_services` 17, `test_desktop_packaging` 17; real install, signature, kickstart | deployment record below | Verified |
| Text chat turn | `core/assistant.process_input` → `models/llm.query_ollama` | HUD `/api/chat`, session IPC, `scripts/text_mode.py`, voice | `LLM_MODEL` (`.env`: `qwen2.5:14b`), `num_ctx` 4096, temperature 0.1, budgets 15 / 90 / 150 / 240 / 300 s | `test_stability`, `test_phase31_interruption`, `test_product_audit`; real-model probe | Defects 1–2 | Repaired |
| Streaming cancellation and barge-in | `app.main.trigger_barge_in`, `llm.request_cancellation`, `utils.tts.Speaker.stop` | speech onset, deep sleep, hard mute | WebRTC 30 ms frame | `test_phase31_interruption` 32, `test_voice_and_hardware_budgets` 15; `tests/check_native_barge_in.py` real model | local 30.4 ms p95 from onset; runner 450 ms | Local verified; runner open |
| Tool dispatch and confirmation gate | `utils/dispatch_gate`, `utils.tools.execute_tool_call`, `utils/ipc` `confirm_action`, `app/web_ui` | model tool calls, HUD Confirm | consequential: `control_mac_system`, `close_app_or_window`, `install_or_update_app`; single-use session-bound tokens | `test_dispatch_gate`, unified HUD confirmation test, `test_product_audit` | Defects 3, 5 | Repaired |
| Opening apps, files, URLs | `utils/mac_automation.open_target` | model tool `open_target` | runnable suffix list; Chrome-only browser | `test_mac_automation` (now run), `test_chrome_browser` 17, `test_app_scanner` 19 | Defect 4 | Repaired (mocked) |
| Media, system controls, close, install | `utils/mac_automation` | model tools behind confirmation | `OSASCRIPT_TIMEOUT` 10 s, `INSTALL_TIMEOUT` 900 s | `test_platform_media` 20, `test_safe_autoplay` 14, `test_mac_automation` | mocked `osascript`; no real action run | Verified (mocked) |
| Offline-first routing and Ollama revive | `utils.tools.is_online`, `llm._revive_ollama` | any chat | one revive attempt | `test_offline_first` 38 | — | Verified |
| Creator identity | `core/identity` | "who made you" | Snehith Reddy | `test_identity` 6 | — | Verified |
| Voice loop, wake and sleep phrases | `voice/*`, `app/main` | `--voice` | `MAXIMUS_WHISPER_REPO`, `MAXIMUS_SILERO_ONNX`, `MAXIMUS_AUDIO_DEVICE`, `MAXIMUS_TTS_VOICE` | `test_voice_loop` 28, `test_voice_realtime` 11, `test_triggers` (now run) | synthetic audio | Verified (synthetic) |
| Silent services and speech policy | `utils/tts`, `app/main` | LaunchAgents | `MAXIMUS_SILENT=1` wins; `MAXIMUS_TTS` default 1; `MAXIMUS_DUCK` default 0; volume never read or set | `test_volume_lock`, `test_phase32_room_echo`; deployed environment check | — | Verified |
| Room echo calibration | `voice/room_calibration`, `voice/echo`, `app/desktop_calibration`, `utils.tts` reference anchoring | menu item, `run --save`, `status` | `voice.echo.CRITERIA`; 240 s session limit; `ENVELOPE_STRICT_DB` 3–9 dB | `test_phase32_room_echo` 70; two physical runs | physical: echo rejection pass, interruption latency fail; repair 11 (echo envelope) simulator-verified | Physical acceptance open (re-run pending) |
| Saved sessions and deletion | `utils/memory`, `app/web_ui` | HUD sidebar | — | `test_sessions`, `test_web_ui`, `test_product_audit` | Defect 8 | Repaired |
| Retention | `utils.memory.prune_old_sessions`, `core/daemon` | daemon start | `SESSION_RETENTION_DAYS` 30 (0 disables) | `test_retention` 13, `test_product_audit` | Defect 8 | Repaired |
| Durable facts | `memory/memory_manager` | "remember …" | 2,000-character recall window | `test_memory_bank` (now run), `test_retention` | — | Verified |
| Incognito | `ui/static/chat.js`, `utils.memory.private_context`, IPC | Incognito toggle | 12,000-character RAM context | `test_incognito` 10, `test_incognito_frontend.js`, Incognito cases across modules | — | Verified |
| GraphRAG retrieval and async writer | `core/graph_memory`, `core/graph_writer`, `memory/graph_context` | every chat turn, watchlist, swarm | queue 2,048, `top_k` 8, 600-token budget | `test_graph_rag_pipeline` 6, `test_product_audit`, graph probes | Defects 6–7 | Repaired |
| Unix socket and session events | `utils/ipc`, `core/events` | `/tmp/maximus.sock`, SSE | 16 connections, 0600, 3,072 B events, 3,800 B pages | `test_text_ipc` (now run), `test_deep_stability` 15 | Defect 3 | Repaired |
| Sandbox | `utils/sandbox`, `_sandbox_runner` | swarm replay | 64 MiB, timeout | `test_sandbox` 3 | child process | Verified |
| Feature hot reload, logging | `utils/features`, `utils/logging_config` | feature files, logs | rotation limits | `test_features` 17, `test_dev_watch` 8, `test_resilience_logging` 17 | — | Verified |
| Swarm packs, jobs, determinism | `core/swarm*`, `core/ballots` | chat forecasts, background jobs | explicit seeds, 256 personas | `tests.test_backtest tests.test_swarm` 48, `test_unified_swarm_bridge` 17 | bit-identical replays | Verified |
| Replay, backtests, evaluation, benchmark | `core/backtest`, `core/evaluation`, `scripts/run_real_benchmark.py` | CLI, HUD drawer | — | `test_backtest` 15, `test_evaluation` 17, `test_real_benchmark` 18 | — | Verified |
| Watchlists and briefings | `core/watchlist` | HUD watch panel | 16 watches, 256 rows per tick, 30 s interval | `test_watchlist` 64, `test_watchlist_browser.js` | approve → watch → briefing → resolve → next briefing basis | Verified |
| Credibility evolution | `core/credibility`, `core/outcomes`, `scripts/resolve_outcome.py` | CLI, HUD drawer | two scales, multiplier floor and ceiling | `test_credibility_live` 72 | resolution reaches the next decision only | Verified |
| Stress comparison and export | `core/stress`, `utils/export` | HUD stress panel, export | 1–4 shocks, three packs | `test_stress` 52, `test_export_packs` 13; isolated end-to-end smoke | two runs, identical Markdown and HTML bytes | Verified (synthetic ballots) |
| HUD rendering, telemetry, session switching | `ui/static/*` | browser and native window | 60 FPS target | HUD render audit, `test_hud_browser.js`, `check_hud_cadence.js`, `test_incognito_frontend.js` | test browser 56–58 FPS; native normal power not measured | Native 60 FPS open |

Not covered by an automated check: real macOS actions (by rule), the physical microphone and speaker pair,
WebKit cadence on normal power, and the Ollama runner's internal slot release (measured, not controllable).

#### Matched performance, before and after

| Measurement (conditions) | Before | After |
|---|---|---|
| Real-model chat, 10 prompts (2 rounds of 5) through `MaximusAssistant`, isolated stores, `qwen2.5:14b` Q4_K_M digest `7cdf5a01…`, battery, Low Power Mode, cold start | 5 of 10 answered; the 5 failures at 15.0 s | 10 of 10 answered |
| Cold first answer (model load 7.9 s + 3,574-token prompt evaluation 32.4 s) | failed at 15 s | 41.6 s end to end, first token at 40.3 s |
| Warm answers: end-to-end p50 / p95; first token p50; decode | 4.84 / 13.81 s (answered only); 2.16 s; 6.09 tok/s | 16.2 / 41.6 s (all, incl. cold); 3.31 s; 6.08 tok/s |
| Longest reply ("900-word essay", 852 tokens) | not possible | 142.1 s, finished (`stop`) |
| Graph retrieval idle, 2,000 nodes + 1,999 edges on disk, 300 queries p50 / p95 | 1.66 / 1.70 ms | 1.65 / 1.68 ms |
| Graph retrieval while a writer floods the 2,048-slot queue (13,0xx writes), p50 / p95 / max | 170.2–171.5 / 182.3–185.2 / 195.7–216.2 ms | 72.0 / 85.2 / 161.0 ms |
| Retrieval with 2,047 queued nodes (worker held), p50 | 146.2 ms | 46.8 ms |
| Barge-in, owned Ollama 0.35.0 on 11435, 8 trials, battery + Low Power Mode, ms after the trigger p50 / p95 (Phase 31 → audit): socket shutdown; admission release; playback flush; generation end; HTTP handler exit; runner release; follow-up first token | 0.10/0.15; 0.12/0.18; 0.21/0.27; 0.98/2.88; 1.13/2.80; 447.2/504.0; 446.9/503.5 | 0.10/0.26; 0.12/0.28; 0.20/0.36; 1.07/3.80; 1.42/3.85; 439.7/450.4; 439.0/449.4 |
| Synthetic 50-trial barge-in (suite): socket closure and admission release p95 | 25.30 ms (Phase 32 suite) | 25.32 ms |
| GraphRAG 2,500 / 5,000 concurrent benchmark (suite) mean / p95 | 1.91 / 2.04 ms | 2.07 / 2.29 ms |

The barge-in rows are within run-to-run variation; no audited change is on that path. The stress smoke (two
isolated processes, headless Chrome, injected ballots, three packs × baseline and four scenarios, twice, then
Markdown and HTML export) produced byte-identical reports in both runs, kept `/health` at 1.22–1.24 ms p50 and
2.55–2.84 ms p95 during the comparisons with no non-200 response, and peaked at 123–124 MiB combined RSS;
comparison windows were 4.07–5.10 s across three runs (Phase 30 recorded 4.05 s; the stress code did not change).
Repeated graph sessions without writes plateaued at 87.9 MiB RSS over 60 open/retrieve/close cycles with
constant file descriptors and threads (no leak).

**Remaining bottlenecks.** The system prompt (≈2,050 tokens) and 12 tool schemas (≈1,520 tokens) use about
3,600 of the 4,096-token context, so warm turns re-evaluate 3.7–3.9k tokens (0.9–3.5 s) and long replies run past
the window through Ollama's context shift. A cold first answer on battery takes about 40 s. Decoding runs at about
6 tokens/s here, so a reply longer than about 850 tokens reaches the 150 s generation limit. The runner's slot
release (≈0.44–0.5 s) dominates the follow-up wait after an interruption. Graph retrieval is still linear in the
number of queued writes (production producers stay below about 400).

#### Known limitations and unverified hardware

- The three open acceptance checks above.
- A long local generation now holds one of the daemon's four shared HTTP workers for up to 150 s (previously 15 s);
  with four simultaneous long chats a web lookup reports "HTTP workers are busy".
- A confirmed action that takes longer than 300 s (a large install) still reports "may still finish"; it is never
  retried.
- The 2/126/1 to 1/0/1 saved-chat drop (December 4) remains unexplained; from now on deletions and retention leave
  a count-only log line.
- In explicit voice mode each clause sounds about one second after its `say` process launches (measured on battery
  with Low Power Mode, December 5); the echo reference now waits for it, but the gap itself is voice latency.

#### Verification and deployment

The complete silent regression run (the exact `AGENTS.md` command, on the final code) passed **919/919 in
321.8 seconds with 0 skips** (894 at the start of the audit, 4 previously undiscovered modules, 21 regression tests
in `tests/test_product_audit.py`); the same tree under line tracing passed 919/919 in 325.3 s. Both ran on battery
with Low Power Mode on (74–77 %), so the durations compare with Phase 31's 315.8 s, not with Phase 30's. `tests.test_backtest
tests.test_swarm` passed 48/48 in 11.5 s, the HUD render audit passed (18.4 s), every tracked and new Python file
compiled with `py_compile`, and `git diff --check` was clean.

Deployment (06:50–06:53 IST): `bash scripts/install_desktop_app.sh` rebuilt and installed the signed app (exit 0);
`codesign --verify --strict --deep` reports it valid and satisfying its designated requirement; the Desktop
`Maximus.app` link points to `/Applications/Maximus.app`; all 17 files under `ui/` in the bundle are byte-identical
to the repository; `--self-test` returned `ok` (silent `1`, TTS `0`, echo calibration `records_at_launch: false`);
`--calibration-preflight` exited 0 after a status-only child (`records_audio: false`; MacBook Air speakers and
microphone; microphone authorized; no stored calibration; the parent environment stayed `1/0/0`). Both
LaunchAgents were restarted with `launchctl kickstart -k` in `gui/501` at 06:51:55: running, last exit 0,
`MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`, `MAXIMUS_DUCK=0`, `/tmp/maximus.sock` mode 600, `/` 200 (10.7 ms) and
`/health` 200 (1.8 ms). Resident memory 62 s after the restart, no model loaded: assistant **42.6 MiB**, web
**62.1 MiB** (Phase 31: 42.83 and 60.25 MiB). The user's Ollama service (PID 8963) was left alone and held no model.
No test or probe process remained; two temporary directories that interrupted probes had left under
`build/isolated-state/` were removed.

Saved counts, read through the established read-only audit (`mode=ro`, counts only): **1 session, 0 messages, 1
fact** at 02:47, 06:36, 06:49, 06:51 and 06:53 IST, the last after deployment. The chat database's last write is
still 11:50:22 IST on December 4 with a 0-byte write-ahead log. `data/agent_credibility.db`, `data/watchlist.db`,
`data/live_replay.db`, `data/stress_replay.db` and `data/voice_calibration.json` do not exist (filesystem metadata
only). The 2/126/1 to 1/0/1 drop remains unexplained; no restore was attempted and no row was created.

Reproduce:

```bash
MAXIMUS_SILENT=1 MAXIMUS_TTS=0 MAXIMUS_DUCK=0 .venv/bin/python -m unittest discover -s tests -q
.venv/bin/python -m unittest tests.test_product_audit tests.test_phase32_room_echo -q
.venv/bin/python -m unittest tests.test_backtest tests.test_swarm -q
.venv/bin/python tests/check_native_barge_in.py --server owned --trials 8 --warmups 2
.venv/bin/python -m voice.room_calibration status
```

The real-model chat probe and the graph-retrieval probes behind the matched rows above were run from scratch
scripts outside the repository against isolated stores; the regression tests above pin the contracts they found.

**After repair 10 (14:45–14:53 IST).** The complete silent run passed **926/926 in 345.6 seconds** (919 plus 7 new
tests in `tests/test_phase32_room_echo.py`, now 63), on battery with Low Power Mode; `py_compile` and
`git diff --check` were clean. The app was rebuilt and reinstalled (exit 0, strict/deep signature valid, Desktop link
unchanged, 17 `ui/` files identical, `--self-test` ok, `--calibration-preflight` ok with `records_audio: false` and no
stored calibration). Both LaunchAgents were restarted in `gui/501` at 14:52:16: running, last exit 0, flags `1/0/0`,
socket mode 600, `/` and `/health` 200; resident memory 62 s later, no model loaded: assistant 42.8 MiB, web 62.0 MiB.
Saved counts stayed **1 session, 0 messages, 1 fact** before and after both physical runs and after the restart; no
calibration, credibility, watchlist or replay store exists; no probe, `say` or test process remained.

### Phase 31 — Ollama Abort Measurement and Power-Aware Native HUD Telemetry (December 5, 2026)

Phase 31 measures what a barge-in stops and when, one event at a time and per request, on this machine with
the real local model; hardens request-scoped cancellation against the races that measurement exposed; and
makes the native HUD report its callback and draw cadence by stage together with the power and display
conditions it ran under. Starting commit `5a6c1f7ee10e80c7c295957d2d10c92c5c841d15`. It does not make
the runner release faster: that point is inside Ollama's llama-server runner, and the matched measurement
shows the client cannot move it.

**What is established.** The complete silent regression run (the exact `AGENTS.md` command, on the final code
after deployment) passed **837/837 in 315.8 seconds, with 0 skips and 0 warnings** (805 from Phase 30 plus 32 in
`tests/test_phase31_interruption.py`); an earlier run of the same code with `-W default` also passed 837/837 (323.3
s, no warnings). Both ran on battery with Low Power Mode on, so their durations are not comparable with Phase
30's 211.9 s. The targeted run
(Phase 31, voice, hardware-budget, stability, offline, resilience, responsiveness, replay/HUD, desktop,
packaging, services, IPC, swarm-bridge, feature and voice-loop modules) passed 262/262 in 18.6 s,
`tests.test_backtest tests.test_swarm` 48/48 in 11.3 s, the HUD render audit passed (headless test browser,
53 frames per second, render-call p95 0.20 ms, Low Power Mode), the 134 tracked Python files and the two new
ones compiled, `node --check` passed for `ui/static/hud.js` and `tests/check_hud_cadence.js`, and
`git diff --check` was clean. The new tests use loopback HTTP servers, fake clocks, temporary stores and a
fake `pmset` reader (none runs `osascript` or opens a real store): a cancel while waiting for response
headers, while blocked on a half-sent chunk and while a chunk is being parsed; a completion racing a cancel
(never delivered with its tool calls); normal completion; duplicate request and epoch cancels releasing one
admission once; deadline expiry; cancelling one of two concurrent requests on separate connections; twelve
rapid cancel/new-request interleavings; a bounded connect that keeps the read timeout; a cancel before
registration that never connects; nearest-rank percentiles with denominators; the incremental log parser
(events only, split lines); missing events staying missing; earlier-trial events never attributed; a
follow-up's lines separated by task id or marked ambiguous; power-state parsing including an unreadable
state; window validity across condition changes; the four HUD verdicts (60 Hz and 120 Hz normal power pass,
deliberately bad cadence fails, healthy callbacks with half the draws is a HUD failure, Low Power Mode never
passes, 30 Hz callbacks with 15 draws needs investigation, a slow display is limited, unavailable states,
fixed criteria); the shared/owned server harness (shared reused read-only, owned refuses with a loaded model
or low memory, owned redirects only this process and stops only its own group); and
`tests/check_hud_cadence.js`, which runs the shipped `telemetry.js` and `hud.js` against simulated 30, 60
and 120 Hz displays, a slow renderer, a 100 ms gap, visibility, reduced motion, fallback and the 512-entry
ring. Three of the cancellation tests fail on the Phase 30 `models/llm.py` and pass on the Phase 31 one.

**Interruption, matched before and after.** Both runs used `tests/check_native_barge_in.py --server owned
--trials 8 --warmups 2` (an owned Ollama 0.35.0 `ollama serve` on 11435 with `OLLAMA_NUM_PARALLEL=2` and
`OLLAMA_KEEP_ALIVE=15m`, `qwen2.5:14b` Q4_K_M, WebRTC detector, file-only `say`), on battery with Low Power
Mode on (90 % before, 87 % after) and about 10 % free memory once the model was loaded; the shared Ollama
held no model before or after. Before = Phase 30 `models/llm.py` (blob `49cef3a0`), after = Phase 31
(blob `751cff3d`). Milliseconds after entry of `trigger_barge_in`, p50 / p95, nearest rank, each row observed
in 8 of 8 measured trials; *direct* = instrumented in process, *log* = when the probe read the owned server's
log line (an upper bound on the event), *proxy* = a user-visible stand-in, not the runner event itself.

| Endpoint | Kind | Before | After |
|---|---|---|---|
| Voice onset to trigger entry (from onset) | direct | 30.08 / 30.09 | 30.09 / 30.18 |
| Client socket shutdown | direct | 0.10 / 0.16 | 0.10 / 0.15 |
| Admission (inference lane) released | direct | 0.12 / 0.21 | 0.12 / 0.18 |
| Playback flushed (`Speaker.stop` returned) | direct | 0.18 / 0.35 | 0.21 / 0.27 |
| `trigger_barge_in` returned | direct | 0.19 / 0.36 | 0.21 / 0.28 |
| `say` exited (kqueue `NOTE_EXIT`) | direct | 0.97 / 2.52 | 0.94 / 2.61 |
| Local generation ended (`GenerationCancelled`) | direct | 0.85 / 1.11 | 0.98 / 2.88 |
| Ollama HTTP handler exit (`[GIN]` line) | log | 1.20 / 3.22 | 1.13 / 2.80 |
| Runner slot release (`slot release ... stop processing`, attributed by task 8/8) | log | 468.98 / 565.36 | 447.18 / 504.00 |
| Follow-up first token | proxy | 467.99 / 565.29 | 446.91 / 503.47 |
| Follow-up wait (submit to first fragment) | proxy | 470.65 / 565.02 | 455.11 / 503.19 |
| Same request on an idle warm runner (control) | proxy | 111.61 / 253.93 | 88.28 / 168.54 |

Zero fragments were delivered after any cancel, zero admissions stayed held, each cancelled request had
streamed one fragment, the `say` child ended with SIGKILL (-9), and the runner releases were the cancelled
requests' own tasks (14, 21, ..., 63 in both runs). The 30 ms onset-to-trigger is the detector's 30 ms frame.
Everything Maximus controls is done within 3 ms (p95) of the trigger and Ollama's HTTP handler has returned
by then; the llama-server runner then holds the cancelled slot for another 0.44 to 0.56 s (release minus
handler exit 458.2 to 564.1 ms before, 440.1 to 502.8 ms after), and the follow-up's first token arrives
0.07 to 1.22 ms (before) and 0.13 to 1.13 ms (after) before that release is logged in every trial, even with
a second free slot. The before/after difference in the runner rows is within run-to-run variation over 8
trials and the Phase 31 change is not on that path; **the client-side cancel was already at its floor and a
sub-100 ms runner release is not reachable from the client with Ollama 0.35.0** (open acceptance item). The
historical 30.58 ms local slot release and 373.41 ms runner release (p95) came from a different probe under
different conditions and are not a before/after comparison.

**Native HUD cadence.** `tests/check_native_hud_cadence.py` (six windows of 4 s after 450 ms warm-up: five
active stages plus idle; a native `CADisplayLink`; power source, Low Power Mode, display capability,
visibility and occlusion sampled throughout; invalid windows retried) on battery with Low Power Mode on and
the Built-in Retina Display (60 Hz maximum, display link 60.0 Hz, p95 16.67 ms):

| Run | Workload | Probe / HUD callbacks per s (active) | HUD draws per s (active) | Draw interval p95 / max | Stalls ≥ 50 ms | Draw CPU mean | Idle draws per s | Verdict |
|---|---|---|---|---|---|---|---|---|
| Repository assets | synthetic events (5 Hz) + synthetic VAD thread | 30.0 / 30.0 | 30.0 | 34–35 / 38 ms | 0 | 0.26–0.41 ms | 26.5 | `power_or_display_limited` (low power mode) |
| Repository assets, `--live-pack` | `supply_chain` pack on `qwen2.5:14b` (shared server, first ballot 11.9 s, running through all six windows) | 30.0 / 30.0 | 30.0 | 34–35 / 45 ms | 0 | 0.19–0.38 ms | 27.8 | `power_or_display_limited` (low power mode) |
| Installed bundle (`--assets /Applications/Maximus.app/Contents/Frameworks/ui/static`) | synthetic events | 30.0 / 30.0 | 30.0 | 34–35 / 39 ms | 0 | 0.17–0.47 ms | 30.0 | `power_or_display_limited` (low power mode) |

Under Low Power Mode WebKit delivered `requestAnimationFrame` at 30 Hz while the display link ran at 60 Hz, and
the HUD drew every callback it received (zero deliberate skips in active stages), so the 30 FPS ceiling is
upstream of the HUD. Two side effects are recorded, not changed: the LOD control reads the 33 ms spacing as
overload (`gap > interval + 4`) and drops to tier 2 although draw CPU is about 0.3 ms, and the idle 30 FPS
gate skips 30 Hz callbacks that arrive more than 1 ms ahead of its schedule (26.5 to 30.0 idle draws per
second across runs). Draw counts are frames the HUD submitted; physical presentation on the panel is not
observed. **Normal-power acceptance (AC or battery without Low Power Mode, 60 FPS in all five stages) is
unverified on the Phase 31 code:** no such period was available and power settings are never changed for a
benchmark. The only normal-power evidence is the December 4 run of the earlier probe on the old `hud.js` (AC,
Low Power Mode off, three runs: 60 FPS in every stage except one `swarm_active` window at 50 FPS).

**Deployment.** `scripts/install_desktop_app.sh` rebuilt and installed `/Applications/Maximus.app` (exit 0,
strict deep ad-hoc verification valid on disk and satisfying its Designated Requirement, identifier
`com.maximus.desktop`; `~/Desktop/Maximus.app` links to it; all 17 bundled `ui` files, including `hud.js`
sha256 `a93f5956...` and `telemetry.js`, match the repository; no `core` in the bundle) and both LaunchAgents were
kickstarted in `gui/501` at 01:37:27 IST. The installed `--self-test` returned `ok` (exit 0). Both services
report `running`, last exit 0, `MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`, `MAXIMUS_DUCK=0`; `/tmp/maximus.sock` has
mode `600`; `/` and `/health` returned 200. RSS: the first restart (01:37:27 IST) happened while the live-pack
probe's 14B model was still loaded on the shared server (14 to 16 % free memory), and the services read 14.00
and 13.45 MiB, then about 11 MiB, as macOS compressed their pages (physical footprint 27 and 47 MB just after
the model unloaded). After the model's keep-alive expired (73 % free) both LaunchAgents were kickstarted again
at 01:42:02 IST: the assistant (PID 27071) used **42.78 MiB RSS** at 15 s and **42.83 MiB** at 60 s, the web
service (PID 27079) **60.25 MiB** at both, against 42.52 and 61.56 MiB in Phase 30; the self-test, flags,
socket mode and HTTP checks were repeated after this restart with the same results. No zombies, owned Ollama
servers, runners, `say` children, probe panels or temporary probe directories were left; only the user's own
`ollama serve` (PID 8963, untouched) is running.

**Saved counts, unchanged.** The read-only audit (`mode=ro`, no initializer, no chat contents read) reported
**1 session, 0 messages and 1 fact** before the test runs (01:27:06 IST), before deployment (01:36:41 IST)
after deployment (01:43:17 IST) and after the final
suite (01:50:20 IST). The chat database's last write is still 11:50:22 IST on December 4 and its
write-ahead log is still 0 bytes; the log's timestamp moved after the restarts (latest 01:43:17 IST), as it did at
the Phase 30 restart, and the shared-memory index moved at the read-only audits. The historical
2/126/1 to 1/0/1 discrepancy is preserved and still unexplained. `data/agent_credibility.db`,
`data/watchlist.db`, `data/live_replay.db` and `data/stress_replay.db` were checked by filesystem metadata only
and do not exist; the probes created none of them.

**Pending.** Normal-power HUD acceptance on the Phase 31 code (60 FPS in all five active stages, with and
without a live pack) and the matched interruption pair under AC power; a sub-100 ms runner release needs a
different runner (the client cannot move it); real-room acoustic acceptance. Phase 32.

### Phase 30 — Multi-Pack Counterfactual Stress Testing and Executive Report Export (December 4, 2026)

Phase 30 lets the user define an operational baseline and one to four hypothetical shocks, compare how
the `finance`, `defense` and `supply_chain` packs respond (each with its own 256 personas, one baseline
per pack reused by that pack's scenarios), inspect what changed inside each pack, and explicitly export
the same comparison as deterministic Markdown and standalone offline HTML. Every comparison is labelled
hypothetical (the exact statement *These are hypothetical scenario comparisons. Actual outcomes are
unknown.* is in the HUD and in both files) and is never evidence: it creates no live credibility
evidence, resolves no outcome, writes no saved chat, advances no watch and touches neither the live
graph nor the live replay ledger. Starting commit `2fe1869983191f1aaefd21aef95e670998263738`.

**What is established.** The complete silent regression run passed **805/805 in 211.9 seconds, with 0
skips and 0 warnings** (752 from Phase 29, 52 in the new `tests/test_stress.py`, one desktop asset
case). The targeted run (credibility, export, desktop, web, incognito, sessions, watchlist, IPC and
swarm-bridge modules with `tests.test_stress`) passed 295/295, `tests.test_backtest tests.test_swarm`
48/48, the HUD render audit passed (60 frames per second, render-call p95 0.20 ms), 130 tracked
Python files plus the four new ones compiled and `git diff --check` was clean. The new tests cover
the request contract and its stable error codes, a hand-calculated matrix fixture (consensus
reversal, ties, missing ballots, zero participation, incompatible units, failed cells shown as `n/a`
and never as zero), the three-pack pipeline (one baseline per pack, 256 distinct persona slots,
identical random draw per persona in every branch, exact transformations, a no-op with zero paired
divergence), cutoff-correct frozen weights that later resolutions cannot change, recorded replay,
fallback to the labelled reference, cancellation, progress, queue and TTL bounds, ownership, token
and origin, the daemon status mapping, Incognito (RAM only, export refused at the web boundary, the
daemon and the exporter before any I/O), the resolver refusing a hypothetical trace even when it is
planted in the live ledger and supplied by id (library and command line), the exporter (identical
bytes from independent runs, escaped labels, offline HTML, atomic and concurrent-safe publishing,
confinement, no partial directory after a failure, malformed inputs refused before any I/O), the
web process importing no `core`, the bundled-asset contract, and a headless-Chrome run of the actual
drawer (keyboard, loading, cancel, stale responses across a mode change, Incognito, a new chat, a
phone layout) that compares every displayed number with both exported files.

**Design contracts.** Request: version 1, an owning session, a decision cutoff (not in the future), an
integer seed, 1 to 24 baseline rows with a declared unit per metric, 1 to 3 packs, 1 to 4 named shocks of
1 to 4 changes (one per metric), operations `add` and `set` (the metric's unit), `scale` (unit `ratio`, 0 to
1000) and `percent_change` (unit `percent`, -100 to 1000; 20 means +20%, not 20 percentage points);
`ratio` and `percent` are reserved, request at most 48 KiB, result at most 512 KiB, 64 changed personas
per cell detail. A shock is data and applies to the latest observation only. Identity:
`comparison_id` digests every material assumption and every label; each pack's branches share one random
stream (`stress-v1`) while the scenario is the `branch_id`, so only the input differs (without a stream
the Phase 28/29 seeds and replay IDs are unchanged); the brief carries no shock id or label, so a no-op
shock reproduces the baseline's brief exactly. Cells: support share = weighted support votes / all
weighted votes of the branch; change = (scenario - baseline) x 100 percentage points; consensus = the
heaviest position, an exact tie reports `uncertain`; personas changed = valid on both sides and
different / valid on both sides; participation = valid positively weighted ballots / 256; cell status
`ok`, `partial` (a ballot missing), `incomparable` (pack version, units, signal, cutoff, source or
stream differ) or `failed` (no number is claimed). Packs materially disagree when one flips and
another does not, or their changes differ by 10 pp or more. Ballot sources: `live_model`, `recorded`,
`injected_worker`, `deterministic_reference` (a pack never mixes sources; a fallback is listed with its
reason). The reference forecasts the headline metric from its own history only, so a shock to another
metric does not move it. Branch traces carry `provenance.hypothetical` and go to a separate
`data/stress_replay.db` (`:memory:` in Incognito); the resolver refuses them (`hypothetical`).

**Test isolation (scope adjustment).** Auditing the existing suite for real-store access (a guard on
`sqlite3.connect`, then a process-level audit) found tests that read `data/graph_memory.db`, created
and removed scratch directories under `data/reports` and `data/exports` (in-process and in child
processes) and opened the saved-chat database in two tests, so `tests/isolation.py` and
`tests/isolation_site/sitecustomize.py` now redirect those production defaults to temporary roots and
refuse any SQLite open under the real `data/`. Guard-covered tests: the new `test_stress` and nine existing
modules (`test_backtest`, `test_evaluation`, `test_real_benchmark`, `test_optimization`, `test_export_packs`,
`test_e2e_full_audit`, `test_stability`, `test_swarm`, `test_swarm_replay_and_unified_hud`). Every other module is a
normal test: the audit showed no real-store access in them, but nothing enforces that for them.
The Phase 29 defect where an identical retry of a resolution reported the retry's clock instead of the
stored acceptance time is fixed in `core/outcomes.py` and covered through the library and the CLI.

**Deployment.** `scripts/install_desktop_app.sh` rebuilt and installed `/Applications/Maximus.app`
(exit 0, strict deep ad-hoc verification valid on disk and satisfying its Designated Requirement;
`~/Desktop/Maximus.app` resolves to it; the bundled `stress.js` and `chat.html` match the repository
and the bundle carries no `core`) and both LaunchAgents were kickstarted in `gui/501`. The installed
`--self-test` returned `ok` (exit 0). Both services report `running`, last exit 0, `MAXIMUS_SILENT=1`,
`MAXIMUS_TTS=0`, `MAXIMUS_DUCK=0`; the assistant (PID 15070) used **42.52 MiB RSS** and the web service
(PID 15078) **61.56 MiB**. `/tmp/maximus.sock` has mode `600`; `/` and `/health` returned 200.
`data/agent_credibility.db`, `data/watchlist.db`, `data/live_replay.db` and `data/stress_replay.db` were
checked by filesystem metadata only and do not exist; there were no zombies, leftover workers or test
browsers. No comparison was run on the deployed daemon, so it has made no stress ledger.

**Isolated end-to-end smoke.** Two real processes (daemon role, web role) with temporary stores and an
injected ballot worker (execution source `injected_worker`), seed 7, three packs, shocks *supplier
delay* (+10 days), *procurement cost* (+15 percent), *no-op control* and *lead time set to 40 days*:
3 baseline executions and 12 scenario branches, 15 unique hypothetical traces, no live ledger or
credibility store created. The actual HUD ran the comparison twice and exported it twice: the same
reference `c7b6f3ed...` and byte-identical files (`report.md` sha256
`1f444ecfd9bb95669308b6989d6edc1153a8e43bf7605d3f23dfd54a68fdd97b`, `report.html` sha256
`5efd5f33adaf558a56c2c5c22f4c93050396c57aa61da8f0b1dbb20999632475`). Representative cell: finance
under *lead time 40 days* 67.6% -> 66.0% support, -1.6 pp, 124 of 256 matched personas changed, no
flip; every no-op control read 0.0 pp. A second run with every pack forced to the reference
forecaster reported `deterministic_reference` with three downgrades, supplier delay -27.0 / -26.6 /
-27.0 pp (defense, finance, supply chain) with 75 / 76 / 75 of 256 personas changed and the no-op
still `0 of 256`. Foreground `/health` during the two 4 s comparisons: 324 samples, p95 **1.96 ms**
(median 0.95, max 3.29, no non-200; Phase 29 recorded 3.61 ms). The isolated daemon and web
processes together peaked at **118.3 MiB RSS** (daemon 50.2, web 68.1; sampled every 0.1 s; the
headless browser is not counted); added to the installed assistant and web service that is 222.4
MiB, against 194.25 MiB for the Phase 29 fixture. **These numbers describe a synthetic worker; they
do not describe the real model, real feeds or real outcomes.**

**Saved counts, unchanged.** The established read-only audit (`mode=ro`, no initializer, no chat
contents read) reported **1 session, 0 messages and 1 fact** before the final test runs, immediately
before deployment (13:14:53 IST), after deployment (13:15:56 IST) and after the smoke. The chat
database's last file write is still 11:50:22 IST; its write-ahead log is empty (0 bytes) and moved only
at the 13:15:56 restart, as in Phase 29. The earlier unguarded audit of the existing suite (before the
isolation guard existed) opened the live chat database in two existing tests; no row changed. The
historical discrepancy is preserved and still unexplained: Phase 28 recorded **2 sessions, 126 messages
and 1 fact**, Phase 29 found **1 / 0 / 1**, and no Phase 30 command removed or restored anything.

**Pending.** Run a comparison with the real local model on a real baseline (the live path is the same
`run_pack` used by live decisions but its wall-clock cost for 3 packs x several branches was not
measured here); resolve real outcomes on a real feed; confirm what removed the saved chat; Phase 31.

### Phase 29 — Leakage-Safe Credibility Evolution and Regime Diagnostics (December 4, 2026)

Phase 29 lets a live decision earn or lose credibility from a real outcome that the user resolves
explicitly, and lets a later decision use only what was known when it was made. A persona is scored
only against the forecast target that its own decision froze (job route `forecast` or a watch
`horizon_seconds`); nothing is inferred, abstentions and incompatible outcomes are skipped with a
reason, and every older replay is shown as unscorable. The legacy 0.5-neutral credibility score
(backtest and held-out evidence only) is kept apart from a new bounded reliability multiplier
(0.5 to 1.5, 1.0 neutral, live resolved evidence only); a vote is `credibility x multiplier x
confidence`, applied once. A fresh install has no `data/agent_credibility.db`: the first successful
resolution creates it, and no read, HUD view or decision does. Starting commit
`664c377774f362ffe91186d262c5619bad1023a9`.

**What is established.** The complete silent regression run passed **752/752 in 163.4 seconds, with
0 skips and 0 warnings** (670 from Phase 28 + 72 in `tests/test_credibility_live.py` + 8 watch-horizon
cases in `tests/test_watchlist.py` + one backtest case + one desktop asset case). The targeted run
passed 295/295, the backtest and swarm suites 48/48, and the HUD render audit passed. All tracked
Python plus the new files compiled and `git diff --check` was clean. The new tests cover the
multiplier math (neutral, floor, ceiling, sparse regularization, exponential decay toward 1.0),
regime assignment and shrinkage without double counting, the frozen target and regime in the
hash-protected provenance, every eligibility boundary (exact cutoff inclusive, a late import that
changes nothing earlier, future-dated, impossible order, a decision never consuming its own
outcome, the window), duplicate and conflicting resolutions, concurrent duplicates recorded once,
partial-write rollback and a killed writer, bounded reads at 100,000 rows, byte-identical decisions
in independent roots, the Phase 28 golden replay and request-key identity (checked against an
extraction of the Phase 28 commit), backtest, evaluation and benchmark isolation from live
evidence, the CLI exit codes, the IPC and HTTP boundaries, Incognito answered before any store
access, a fresh install that creates no file, an import check that `app.web_ui` loads without
`core`, and a headless-Chrome run of the drawer. Two deliberate mutations were each caught: making
the cutoff comparison exclusive (6 failures) and ignoring the multiplier in a vote (2 failures);
both files were restored. A guard run (215 tests of the modified modules with every SQLite open
under the real `data/` directory refused) showed no Phase 29 code or test opening
`data/maximus_memory.db`, `data/agent_credibility.db` or `data/watchlist.db`; the only refused
opens were the existing backtest tests' read of `data/graph_memory.db` and the evaluation scratch
directories under `data/reports/`, which predate this phase (15 backtest and evaluation tests
failed in that diagnostic run only because the guard refused those opens; the same tests pass in
the normal suite).

**Design contracts.** `age = cutoff - outcome observed_at`; `w = 0.5 ** (age / 90 days)`;
`shrunk = (sum(w x hit) + 10 x 0.5) / (sum(w) + 10)`; `multiplier = clamp(0.5 + shrunk, 0.5, 1.5)`.
A regime estimate is pooled toward the persona's own rate with 5 pseudo-observations, a regime
with no evidence reports `none` and uses the persona-wide value, evidence older than 8 half-lives
is not read and at most 100,000 rows are read per decision (about 0.22 s at the cap). A decision
with no live evidence and no target hashes to the same replay ID as Phase 28 (the multiplier and
target enter the request key only when present). The decision time is `max(cutoff, real decision
time)`; a resolution's acceptance must be at or before a later decision's cutoff (inclusive), its
`observed_at` strictly after the decision and inside `[evaluate_at, evaluate_at + window]`, and
`available_at` at or before acceptance. Rejections use `invalid_replay`, `unknown_replay`,
`corrupt`, `ineligible`, `unscorable`, `invalid_outcome`, `incompatible`, `order`, `future_dated`
and `conflict`. A resolution is one atomic transaction; the same outcome again is `duplicate`, a
different one is a conflict (CLI exit 3), and the replay is never modified. Eight regime labels
(`unknown`, `flat-calm`, `rising-calm`, `rising-volatile`, `falling-calm`, `falling-volatile`,
`ranging-calm`, `ranging-volatile`) are derived from the last eight observations at or before the
cutoff. Watch `horizon_seconds` (60 to 2,592,000, `cross_up` and `cross_down` only) targets
the level still holding at cutoff + horizon.

**Interface.** `scripts/resolve_outcome.py resolve|status` (one-line JSON, exit 0 recorded or
duplicate, 2 rejected, 3 conflict, 1 unexpected); read-only `GET /api/credibility/personas`,
`/personas/{persona_id}` and `/replays/{replay_id}` (token, saved `session_id`, Incognito answered
first, never any file path, source label, evidence digest, raw outcome value or other chats'
content) and the matching daemon IPC operations; MULTIVERSE MONITOR gains a read-only
**Persona Reliability** drawer (pack, regime, order, as-of time, paging, per-persona 8-regime
table, replay lookup, an "Inspect reliability" button on watch briefings; honest empty,
unresolved, unscorable, unavailable and error states; Incognito decides before any request,
clears, aborts and discards late responses). Briefings carry `reliability {basis, min, max,
regime}` and `forecast {state}`.

**Bugs found and fixed during verification.** The eligibility code first
used the cutoff alone as the decision time, which would have let an outcome observed between the
cutoff and the real decision count as legitimate; it now uses `max(cutoff, decided_at)` and
treats a missing `decided_at` as unscorable. Forecast normalization is now idempotent and rejects
any kind other than `threshold`. A persona-and-pack index was added to `live_evidence` for the
cutoff read. Two `ResourceWarning`s from unclosed test ledgers were fixed (the tests now close
them). The drawer's regime row showed "1.000 neutral" for a regime with no evidence and now says
"N persona-wide / no regime evidence"; the persona table header alignment was corrected. The
isolated smoke first gave decision B a cutoff one second before the resolution's acceptance, so the
product correctly applied no evidence (`reliability` null); the smoke now starts B at the current
time. That is a harness fix, not a product change.

**Isolated fixture smoke** (real clock, real HTTP routes, daemon IPC, `SwarmJobs`, pipeline,
256-persona finance swarm and the documented CLI as a subprocess; temporary chat DB, graph,
ledger and credibility store; ballots from an injected worker, 32 lanes of 0.4 s, so **no language
model ran**; every SQLite open under the real `data/` directory was refused). Fresh install:
200, `evidence: none`, 0 samples, multiplier 1.0, no store file. Decision A (target price
`at_or_above` 100 at +5 s; observations 90, 95, 101): cutoff `2026-12-04T06:43:54.763792Z`, regime
`rising-volatile`, neutral basis, replay ID
`c3740fd82fb4f8c7e7bc0a4ef3e5c9e1e6262a91821529168991d3f8b515ef88`, status `unresolved`, store
still absent. Resolution through the CLI (`price` 104.2): `recorded`, truth true, 256 scored, 0
skipped, accepted `2026-12-04T06:44:00.917898Z`; repeat `duplicate` (exit 0); `--value 50`
`conflict` (exit 3). Replay A read `resolved`, its stored bytes were identical before and after
(and after decision B), and the ledger verified it. Diagnostics: 256 eligible samples;
`finance-compliance-001` persona-wide multiplier 1.0455 (hit rate 0.5455), `rising-volatile`
1.1212 on 1 sample, the other seven regimes `none`; asked as of decision A's cutoff the answer
was `none`, 0 samples. Decision B (cutoff `2026-12-04T06:44:01.042250Z`, after acceptance):
basis `live_resolved`, 256 personas with evidence, multipliers 0.8788 to 1.1212, a persona that had
been right voted 0.4205 (`0.5 x 1.1212 x 0.75`) and one that had been wrong 0.3295, weighted
support 67.14 % versus 66.80 % with neutral weights, consensus `support`, recorded weighted votes
equal to the per-persona sum, and replay A still reported its original neutral weights. Probes
as Incognito returned private responses with the store files unchanged, the unauthenticated
request 403 and `limit=500` 422. Foreground latency during the two 3.4 s runs: `/health` p95
3.61 ms, `/api/sessions` p95 3.65 ms, diagnostics p95 13.24 ms, worst 18.77 ms (idle p95 3.15,
3.83 and 8.02 ms). RSS sampled every 0.5 s for 11.4 s: installed assistant (PID 89605) 42.75 MiB,
installed web (PID 89614) 62.31 MiB and the isolated process hosting the fixture 89.19 MiB;
combined peak **194.25 MiB** (an upper bound, since that process holds both roles). Headless Chrome
against the same isolated server opened the drawer, showed the persona and regime breakdown,
looked up replay A (Resolved) and logged no errors. The real `data/agent_credibility.db` and
`data/watchlist.db` stayed absent. This is a synthetic fixture: nothing here measures real
outcomes, real feeds or forecast accuracy, and with a real local model the personas share two
inference lanes.

**Deployment.** `scripts/install_desktop_app.sh` rebuilt and installed `/Applications/Maximus.app`
(exit 0, strict deep ad-hoc verification valid on disk and satisfying its Designated Requirement;
`~/Desktop/Maximus.app` resolves to it) and both LaunchAgents were kickstarted. The installed
`--self-test` returned `ok` (exit 0). Both services report `running`, last exit 0,
`MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`, `MAXIMUS_DUCK=0`; 29 s after the restart the assistant (PID
89605) used **42.75 MiB RSS** and the web service (PID 89614) **61.55 MiB**. `/tmp/maximus.sock` has
mode `600`; `/`, `/health`, `/assets/reliability.js` and `/assets/chat.css` returned 200; the
installed `reliability.js` and `chat.html` match the repository and the installed web app carries
the three credibility routes. `data/agent_credibility.db` and `data/watchlist.db` (and their
sidecars) were checked by filesystem metadata only and do not exist; there were no leftover
Maximus workers, zero zombies and no test browsers. A native
`Maximus.app` window process (PID 68299, started 00:48:57 IST, parent launchd) was already running
and was left alone; no command in this work launched it.

**Saved counts changed, cause not established.** Phase 28 recorded **2 sessions, 126 messages and 1
fact**. After this phase the read-only count is **1 session, 0 messages and 1 fact** (the surviving
session is an empty "New chat" created 2026-11-22; `data/memory_bank.db` still has its 1 fact). The
chat database's last file write was at 11:50:22 IST, 13 minutes before the Phase 29 installation
and restart (12:03:37), and nothing was written by the restart: the retention routine ran at
startup, the write-ahead log stayed empty and the file's modification time did not move, which
indicates it deleted nothing. The deleted session cannot be read back, but pages freed in the file hold
messages stamped 2026-11-14T19:58Z to 19:59Z next to the same session ID as 2026-10-05
messages, which suggests that chat was last updated about November 14, so the 30-day retention
(cutoff November 4 at that restart) would not have removed it. The Phase 29 tests and smoke never opened
this database (see the guard run above) and no command in this work deleted a session. The
likeliest explanation is a user action in the running native app (a `DELETE /api/sessions/...`
from the chat list), but nothing recorded it, so this remains unconfirmed. The real database was
not modified by this work; there is no backup newer than 2026-10-05 in `data/backups/`.

**Pending.** Resolve real outcomes on a real feed with the real local model (everything above used
synthetic fixtures and an injected worker); confirm what removed the saved chat; Phase 30.

### Phase 28 — Provenance-Aware Watchlists and Threshold-Triggered Briefings (December 4, 2026)

Phase 28 adds opt-in watches on approved local CSV/JSON files. A rule crossing on a new,
available observation runs the 256-persona simulation and publishes a replay-linked briefing
in MULTIVERSE MONITOR. Nothing is watched on a fresh install, no real feed or watch was
created during verification, and persona credibility updates remain Phase 29 (briefings show
the existing prior weights and say so). Starting commit `8172b5798e340524837b295a8ce82f555e3305ff`.

**What is established.** The complete silent regression run passed **670/670 in 218.8
seconds, with 0 skips and 0 warnings** (613 from Phase 27 + 56 in `tests/test_watchlist.py` +
one desktop self-test case). The targeted run (watchlist, web, desktop, packaging, services,
unified bridge, replay HUD, Incognito, benchmark and sandbox) passed 197/197, the backtest and
swarm suites 47/47, and the HUD render audit passed. All tracked Python plus the new files
compiled and `git diff --check` was clean. The tests cover CSV and JSON parsing, approval and path
safety, redirects, FIFOs and atomic replacement, partial and hostile input, every timestamp
edge (missing, naive, reversed, future, exact cutoff, late, duplicate), the three rules with
equality and re-arming, graph ingest failures (queue full, failed flush, timeout, failed
commit), restart between detection and publication, deduplication across polls, rewrites and
restarts, bounds, a real 256-persona run through `SwarmJobs` and `ConversationalPipeline`
(injected ballot worker, no model), byte-identical replays in independent roots, foreground and
memory deferral, scheduler start/stop, IPC and HTTP auth, ownership and validation, Incognito
isolation, an import check that `app.web_ui` loads without `core`, and a headless-Chrome run
against an isolated real server (FastAPI + Unix-socket daemon + real pipeline) that shows a
fixture-triggered briefing arriving over authenticated SSE, dedup on reload, session isolation,
Incognito clear / stale-response discard / resume, and disable, enable and remove.

**Design contracts.** Approval adopts the already-visible rows as history (no backlog) and the
newest becomes the baseline. `cross_up` is `previous < threshold <= current`, `cross_down` is
`previous > threshold >= current`, `delta` is `abs(current - previous) >= delta`. Rows need
timezone-aware `observed_at <= available_at` and a finite number; a row is visible when
`available_at <= now` (injected UTC clock). A late arrival is ingested but never evaluated, so
an issued briefing is never rewritten. A trigger's identity is a hash of watch, rule and the two
observations; the durable cursor moves in the same transaction as the observations and
triggers, after the graph write is confirmed.

**Bugs found and fixed during verification.**
- `errno` 40 was used for the symlink check; on macOS `O_NOFOLLOW` reports `ELOOP` (62), so a
  link was reported as unavailable rather than redirected. It now uses `errno.ELOOP`.
- A job that finished before the dispatcher marked its trigger `submitted` could leave a retry
  stuck; triggers are now marked before the job exists and reverted if admission fails.
- Random watch and trigger IDs were part of the simulation provenance and therefore the replay
  ID, so independent installs could never reproduce one; they were removed from the input.
- Background jobs announced themselves as chat jobs, which made the open chat fetch a reply
  that does not exist (404s, a chat reload); non-persistent jobs no longer emit `swarm_job`.
- A non-finite number in a request made the default validation error unserializable;
  `app/web_ui.py` now answers 422 with location and message only, and watch models forbid unknown fields.
- The isolated smoke first ran the injected worker at the default two model lanes, which
  exceeded the background deadline and (correctly) fell back to the labelled
  `deterministic_baseline`; the measured run uses 32 lanes and is `live_seeded`.

**Isolated fixture smoke** (real scheduler, `SwarmJobs`, pipeline and swarm; temporary feed,
graph, store, ledger and no credibility history; ballots from an injected worker, 32 lanes of
0.4 s, so no model ran; finance pack, seed 7, `cross_up` 100). Baseline row 90.0 gave no trigger.
Appending 101.0 (observed and available 2026-12-03T19:58:06.194983Z) was detected 0.08 s after the
poll and the 256-persona run took 3.4 s: replay ID
`883e78e13367f3e324576c773289a093b5cb5f3d8f0b61876bb9ec683722c95c` (ledger-verified, 256 results),
consensus **support** with a 0.754 weighted share (weighted votes oppose 23.625, support 72.375),
top dissent `finance-compliance-003` (oppose, weight 0.375, "Check supply before acting."),
weights basis `prior` 0.5. Further polls and two SSE reconnects left one trigger, one job and
one briefing (event id 1); a resume after the cursor delivered nothing; the stream without the
token gave 403; another session saw nothing. A held inline slot deferred the next crossing
(`foreground_active`, zero jobs started) and releasing it dispatched it (8.4 s including the
5 s poll cadence). Foreground latency during the run: HTTP `/health` p95 3.8 to 4.8 ms,
`/api/sessions` p95 3.7 to 4.1 ms, IPC `watch_list` p95 1.4 ms, worst single request 13.5 ms
(idle p95 7.2 / 6.2 / 1.5 ms). Incognito probes over HTTP and IPC returned private responses
(403 for writes) with 0 feed reads, 0 SQLite changes, 0 graph rows and unchanged files. RSS,
sampled every 0.5 s for 32.2 s: installed assistant peak 42.66 MiB, installed web 61.78 MiB and
the isolated process hosting the fixture (daemon-side engine, pipeline, graph, web app) 90.84 MiB;
combined peak **195.28 MiB** (an upper bound, since that process holds both roles). With a real
local model the personas share two inference lanes, so a real run is far slower and can fall back
to the labelled baseline. This was a synthetic fixture: nothing here measures real feeds.

**Deployment.** `scripts/install_desktop_app.sh` rebuilt and installed `/Applications/Maximus.app`
(strict deep ad-hoc verification valid on disk; `~/Desktop/Maximus.app` is a symlink to it) and
both LaunchAgents were kickstarted. The installed `--self-test` returned `ok` (exit 0). Both
services report `running`, last exit 0, `MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`, `MAXIMUS_DUCK=0`; the
assistant (PID 76647) used **42.61 MiB RSS** and the web service (PID 76656) **59.59 MiB**.
`/tmp/maximus.sock` has mode `600`, `/` and `/health` returned 200, and `/assets/watchlist.js` is
served. Live probes used only Incognito session IDs: IPC and HTTP list/events returned the
private payload, create/update/delete returned 403, and requests without the token 403. No
watch was created, `data/watchlist.db` does not exist, `data/agent_credibility.db` still does not
exist, saved counts stayed **2 sessions, 126 messages and 1 fact**, and there were no zombies,
leftover workers or test browsers.

**Pending.** Watch a real feed with the real local model (the fixture used an injected
worker), and Phase 29 (credibility updates from scored outcomes).

### Phase 27 — Real-Dataset Benchmark CLI and HUD Reliability Drawer (December 4, 2026)

Phase 27 makes the Phase 26 evaluator usable on a user's own history and visible in the
HUD. It adds `scripts/run_real_benchmark.py`, read-only report endpoints
(`GET /api/evaluation/reports[/{id}]`) and a collapsed **Calibration & Reliability** drawer in
MULTIVERSE MONITOR. Live chat, `core/pipeline.py` and displayed confidence are unchanged. No
real dataset exists in the repository: everything below used synthetic fixtures.

**What is established.** The complete silent regression run passed **613/613 in 193.018
seconds, with 0 skips and 0 warnings**: the 594 Phase 26 tests, 18 in
`tests/test_real_benchmark.py` and one sandbox regression. The targeted Phase 27, evaluation,
sandbox and desktop tests passed 83/83, the backtest and swarm suites 47/47, and the HUD
render audit passed. All tracked Python plus the new files compiled, and `git diff --check`
was clean. The new tests cover:

- CLI validation: timestamp order and duplicates, outcome time after decision, split and
  embargo capacity, task values and one-line errors with exit codes 2 and 1;
- 256-persona runs, byte-identical reruns, ledger isolation (no user DB or live credibility
  ledger touched) and atomic, concurrent publication;
- the report API: stable order, generic 404s, traversal and encoded IDs, symlinks, FIFOs,
  oversized or corrupt reports, auth/Origin rules and Incognito returning `[]` before any
  disk or cache access;
- the drawer in headless Chrome: collapsed default, keyboard use, classification and
  regression views, valid zeros, "Unavailable", empty/error states, stale selections and
  Incognito clear/resume;
- an import check that `app.web_ui` loads without the `core` package.

**Flake found and fixed during verification.** About one in three full runs failed with
"A replay worker failed" (a replay worker run through the sandbox). Capturing sandbox receipts
showed `monitor_unavailable` with worker exit 0: `proc_pid_rusage` can fail while a finished
worker is exiting and not yet reapable, and `utils/sandbox.py` then discarded a good result.
A failed memory sample for a live worker is now retried for 5 consecutive 10 ms samples
before failing closed (`MONITOR_GRACE_SAMPLES`); a worker that can never be sampled is still
killed, and the existing fail-closed test still passes. A regression test covers it. Six
benchmark-class loops afterwards showed no further failure.

**Desktop bundle bug caught by the self-test.** The signed bundle excludes `core`, so the
first report reader (in `core/`) broke `--self-test`. The reader now lives in stdlib-only
`utils/evaluation_reports.py`; `configure_runtime()` points it at the installation's
`data/reports`, and `--self-test` now reports and checks that path.

**Fixture benchmark.** `tests/fixtures/evaluation_synthetic_regression.csv` (64 rows, version
`7ff77258344aaac3`) was run twice with `--pack finance --task regression --seed 7 --features
signal,aux` from another directory into separate directories. Both gave `report_sha256`
`645e870f1f4abe9d63b3ea4bfd30c1c1bd79ed51ae7d09e48e8cb05c04532b0b` and byte-identical
`report.json` and `report.md`. The report records 256 personas and the finance pack. One fold of
38 calibration rows, 1 purged row and 25 evaluation rows gave MAE 1.66, RMSE 2.01 and bias
−0.3925. Conformal coverage was 0.52 / 0.92 / 1.00 at nominal 0.5 / 0.8 / 0.9, and MAE skill was
+0.306 vs persistence and +0.232 vs the calibration mean. Each run took about 20.5 s with a
22.9 MiB largest worker, and combined assistant + web + benchmark RSS peaked at **149.4 MiB**.
An isolated server (fixture reports root, temporary chat database) listed the report, served
bytes whose SHA-256 matched `report.json`, and headless Chrome rendered the drawer with the
disclaimer, scope, coverage and skill tables and cleared it on entering Incognito. These are
25-tick synthetic windows and say nothing about real-world accuracy.

**Pending.** Run the CLI on a user-supplied dataset, for example
`.venv/bin/python scripts/run_real_benchmark.py ~/Documents/history.csv --pack finance
--task regression --seed 7 --features signal --embargo-hours 24 --folds 3`.

**Deployment.** `scripts/install_desktop_app.sh` rebuilt, ad-hoc signed and installed
`/Applications/Maximus.app`; strict deep signature verification passed, and the installed
`--self-test` returned `ok` (exit 0) with `reports` set to `/Applications/MAXIMUS/Maximus/data/reports`.
Both LaunchAgents were kickstarted and report `running`, last exit 0 and `MAXIMUS_SILENT=1`,
`MAXIMUS_TTS=0`, `MAXIMUS_DUCK=0`. The assistant (PID 61928) used **42.11 MiB RSS** and the web
service (PID 61937) **59.47 MiB**. `/tmp/maximus.sock` has mode `600`, and `/` and `/health`
returned HTTP 200. On the live service, both report routes returned `200 []` with
`Cache-Control: no-store` for `incognito=true` and for an `incognito-<uuid>` session (including
traversal IDs), and 403 without the token. The missing `~/Desktop/Maximus.app` shortcut was
restored with `scripts/install_desktop_shortcut.sh` as a symlink to `/Applications/Maximus.app`.
Read-only counts stayed **2 sessions, 126 messages and 1 fact**, `data/agent_credibility.db`
still does not exist, and there were no zombies, sandbox workers or leftover `.evaluation-*`
workspaces.

### Phase 26 — Held-Out Evaluation & Confidence Calibration (December 3, 2026)

`core/evaluation.py` adds a deterministic, leakage-proof evaluation harness. It is
stdlib only and has no runtime effect on chat, the HUD or `core/pipeline.py`. Their
displayed confidence stays the existing uncalibrated heuristic, and `consensus()` is
unchanged.

**What is established (synthetic data only).** The complete silent regression run passed
**594/594 in 112.032 seconds**: the 577 existing tests unchanged plus 17 new ones in
`tests/test_evaluation.py`, which alone take 34.3 seconds. The targeted backtest and swarm
suites passed 47/47, and the HUD JavaScript render check passed. All tracked Python
compiled, and `git diff --check` was clean. The new tests cover:

- manifest versioning by raw bytes;
- rejection of a calibration outcome at or after the first evaluation decision;
- embargo purging;
- the 20-row minimums;
- chronological, unshuffled expanding folds;
- histogram calibration (well-calibrated stream ECE ≤ 0.02; over-confident raw ECE
  above calibrated ECE);
- conformal coverage within ±0.08;
- `null` skill against a zero baseline;
- point-in-time baselines;
- byte-identical reports;
- credibility isolation (the default ledger patched to a sentinel that is never
  created, and the live `data/agent_credibility.db` never opened);
- one-line CLI errors and the files a valid CLI run writes;
- the Markdown scope disclaimer;
- executive export rendering;
- the peak RSS of a 256-agent child-process evaluation (below 512 MiB).

CLI smoke runs used the default 256 reference agents and seed 0, writing to `mktemp -d`
folders. Each ran one fold of 38 calibration rows, 1 purged row and 25 evaluation rows.

| Fixture | Held-out result | Baseline skill | Time / peak RSS |
| --- | --- | --- | --- |
| `evaluation_synthetic_regression.csv` (version `7ff77258344aaac3`) | MAE 1.646, RMSE 1.998, bias −0.395. Conformal coverage was 0.48 / 0.92 / 1.00 at nominal 0.5 / 0.8 / 0.9. | MAE skill +0.312 vs persistence and +0.238 vs the calibration-window mean | 20.24 s (calibration replay 12.26 s, evaluation 7.97 s). Process 42.92 MiB, largest sandbox worker 22.84 MiB. |
| `evaluation_synthetic_classification.json` (version `d1765c96795953b7`) | Accuracy 0.88. ECE fell from 0.385 raw to 0.236 calibrated; MCE from 0.409 to 0.381. | Accuracy +0.12 and Brier skill +0.514 vs persistence. Against the majority class: +0.88 and +0.883. | 39.35 s. Process 43.20 MiB. |

Rerunning the regression smoke reproduced report SHA-256 `06c06372…eada9` exactly. These
are 25-tick synthetic windows. The calibrated ECE remains high, and the majority-class
baseline scored 0 because the calibration window's majority label never occurs in that
evaluation window. None of this measures real-world accuracy or general calibration.

**Pending.** No user-supplied real dataset exists in the repository, so real-dataset
benchmarking is still open. Put a CSV/JSON inside the project (for example
`data/history.csv`) and run
`.venv/bin/python -m core.evaluation --dataset data/history.csv --features signal --mode regression --calibration-fraction 0.6 --embargo-hours 24 --folds 3`.

**Deployment.** `scripts/install_desktop_app.sh` rebuilt, signed and installed
`/Applications/Maximus.app`, and strict deep signature verification passed. Both
LaunchAgents were kickstarted and report `running`, last exit 0, and
`MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`, `MAXIMUS_DUCK=0`. The assistant was PID 20417 at
**42.17 MiB RSS** and the web service PID 20426 at **60.89 MiB RSS**. `/tmp/maximus.sock`
had mode `600`, and `/` and `/health` returned HTTP 200. The installed and built
`--self-test` commands both returned `ok` with silent=1 and tts=0. Read-only counts were
**2 sessions, 126 messages and 1 fact** both before and after deployment, and
`data/agent_credibility.db` still does not exist. There were no zombies, `say` processes,
sandbox workers or leftover `.evaluation-*` workspaces. The daemon refreshed only the
automatic feature-integration timestamp in this file.

### December 3 release verification

The signed native client, silent assistant, web HUD and persistent Ollama service
are deployed on this Mac. The complete silent regression run passed **577/577**
in **70.638 seconds**, including all 17 unified swarm bridge tests. The suite ran
from a disposable copy of the checkout with the project interpreter. Compilation
and syntax checks passed for 120 first-party Python files, 10 shipped JavaScript
files, seven test-side JavaScript files, four persona/fixture JSON files, nine
shell scripts and both LaunchAgent property lists.

| Subsystem | Result on this Mac |
| --- | --- |
| Memory, ingestion and GraphRAG | Saved observations enter the async writer's immediately searchable overlay. Incognito forecasts use an in-memory graph and ledger. With 2,500 entities, 5,000 relations and concurrent writes, hybrid retrieval took **1.96 ms mean and 2.14 ms p95**. Tests traced pasted CSV/JSON through worker input and synthesis to verify the timestamp cutoff and exclusion of private fields and outcomes. |
| Local inference and concurrent chat | The persistent Ollama service listed `qwen2.5:14b` and returned the single token `1` in **4.49 s**. With two personas active in a 256-persona supply-chain job, five private creator-identity requests completed over Unix IPC in **0.19–0.74 ms**. A separate CPU, RAM and battery query took **1.799 s**, including the one-second macOS CPU sample. Admission tests exercised one through four lanes, foreground preemption and cleanup. |
| Swarm, sandbox, replay and exports | Session-scoped jobs support submission, progress, cancellation and result retrieval. The live browser received the cancellation and a separate inline deterministic assessment with dissent, provenance and a temporary replay ID. The synthetic integration run returned **256/256** ballots, exercised **1,280** sandbox forecasts including a counterfactual branch, delivered **11/11** replay packets and validated disposable Markdown and HTML reports. The earlier full Qwen ballot run is recorded below. |
| Voice and interruption | Eight native WebRTC/Qwen trials measured p95 from onset to local socket shutdown at **30.58 ms**, admission release at **30.58 ms**, native speech-process exit at **32.46 ms**, and Ollama HTTP handler exit at **32.49 ms**. The internal runner released its slot at **373.41 ms p95**. The file-only native Daniel echo check detected zero false interruptions. Acoustic acceptance on a physical microphone/speaker pair remains open. |
| HUD and macOS actions | All **12/12** HTTP asset URLs returned 200 and all 14 installed UI files matched the checkout. Headless Chrome rendered WebGL and passed control hit-testing and layout checks at 1440×900, 1000×800 and 390×844 in dark and light themes, with zero CSP violations. The live HUD rendered ten aggregate swarm updates and the final replay delta. Native WKWebView delivered **about 30 fps** across all five stages under model load with Low Power Mode active on the 60 Hz display. The 60 fps native target remains open. The regression suite also verified whitelisted actions and session-bound, single-use confirmation with mocked OS actions. |

Both Maximus LaunchAgents returned last exit **0**, with `MAXIMUS_SILENT=1`,
`MAXIMUS_TTS=0` and `MAXIMUS_DUCK=0`. At 20:52:47 IST the assistant was PID
11002 at **47.62 MiB RSS** and the web service was PID 10937 at **40.38 MiB
RSS**. The Ollama service was PID 8963. The installed bundle passed strict deep
signature verification and its self-test. The Desktop shortcut resolved to
`/Applications/Maximus.app`. The owned Unix socket was mode `0600`, and both
`/` and `/health` returned HTTP 200. [Open the local HUD](http://127.0.0.1:8000)

The pre-restart snapshot counted **3 sessions, 126 messages and 1 fact**. After
startup it counted **2 sessions, 126 messages and 1 fact**. The database's last
content write coincided with startup at 20:46:24, when the existing 30-day
retention routine runs. The snapshot did not record the identity of the removed
session. Repeating the private browser and deployed telemetry checks after
startup preserved every saved row checksum and all **8** existing export names
and hashes. There were zero stored Incognito sessions or messages, Maximus
zombies, `say` processes, sandbox or benchmark workers, or probe directories
left after testing.

### Production readiness verification

**Verified November 16, 2026 at 17:54:36 IST (UTC+05:30).** The full silent suite passed **556/556 tests
in 67.467 seconds**. The original 525 tests ran alongside the new dispatch,
GraphRAG, resource, voice, replay and conversational workflow coverage. All
10,470 Python files compiled, including 10,352 in the virtual environment. The
audit also validated 10 HUD JavaScript files, 10 shell scripts, nine project JSON
files, five property lists and Git whitespace. Two vendored Python syntax warnings
were reported. Project code emitted zero warnings. The standalone replay and
swarm suite passed 47 tests. A further 47 voice tests passed with the optional
audio, NumPy and macOS bridge imports disabled.

| Subsystem | Verification on this Mac |
| --- | --- |
| Local inference and resource admission | Chat and live swarm share the 3,584 MiB process-tree budget and a 16,384 MiB unified-memory calculation with a 2,048 MiB OS reserve. Tests covered warning and critical pressure, KV estimates, overlapping admissions, tool schemas, fragmented Hermes ChatML and local 14B fallback. |
| GraphRAG | With 2,500 entities and 5,000 relations under concurrent writes, hybrid retrieval took **1.93 ms mean, 2.15 ms p95**. Tests exercised SQLite persistence, read-your-writes, historical visibility, vector rollback, two-hop evidence and context limits. |
| Voice and interruption | The project environment selected native WebRTC. Fifty paced synthetic onsets reached the playback signal and a test peer's EOF in **22.64 ms mean, 23.06 ms p95**. In eight live Qwen trials, the maximum (nearest-rank p95) from onset was **30.35 ms** to local socket shutdown, **31.97 ms** to native `say` process exit, **32.02 ms** to Ollama HTTP handler exit and **433.25 ms** to the runner's logged slot release. Mean slot release was **403.19 ms**. Native speech output went to a disposable file. The acoustic tests below used recordings. A physical microphone and speaker pair on this Mac remains unmeasured. |
| macOS actions | Built-in and dynamically loaded tools validate their argument schemas. Expired, edited, cross-session and consumed confirmations cannot execute an action. Voice and authenticated HUD tests confirmed an authorized action once through a mocked backend. |
| Swarm and replay | On November 15 the installed `qwen2.5:14b` completed **256/256** supply-chain ballots with **zero retries** in **1,682.86 s**. Throughput was **0.152 personas/s**, with **6.410 s p50** and **9.638 s p95** per persona. Peak sampled benchmark process-tree RSS was **80.05 MiB**, excluding Ollama. Recorded replay matched byte for byte. The suite also measured fresh seeded agreement and offline replay against a controlled worker. Ballot validation measures output structure. Forecast calibration requires historical outcomes. |
| HUD and daemon | The authenticated HTTP and Unix IPC workflow retrieved local evidence, ran 256 personas, verified the trace and streamed the synthesis. Incognito kept evidence and the ledger in RAM. The 60 Hz fixture exercised all five states and a burst of 5,000 events. Native WKWebView rendered every delivered callback at **29.99–30.00 fps**, with **34 ms p95** callback intervals, while WebRTC and the local 14B pack ran. The built-in display reported 60 Hz and Low Power Mode was active. Sustained native 60 fps under load remains open. |

The new 4 kHz in-memory playback reference produced **zero false interruptions**
on a matched native Daniel synthesis (91,726 samples at 16 kHz, with 22,932
reference samples). The reference ran through the same Cocoa event loop as
foreground voice mode. On the first eight alphabetically sorted echo-only
recordings in the ICASSP 2022 test set, false onsets fell from **306 to 15**.
Five of eight clips still produced at least one false onset. All eight overlapping
speech clips produced a detection. Their clip-level labels do not supply the
timing or identity of each onset. A controlled mixture with known near-end
speech onset verified interruption within 100 ms. The test checked the SHA-256
of each downloaded recording against its Git LFS entry and removed the temporary
copies. [Microsoft AEC Challenge recordings](https://github.com/microsoft/AEC-Challenge/tree/8f861f0f8ffca26a3d1d16f17f2594ea89abe7ac/datasets/test_set_icassp2022)

The installer rebuilt, signed and verified the desktop app. All 12 installed HUD
assets matched the checkout byte for byte. The assistant was restored from its
existing launch agent and restarted on the verified code. The Unix socket had mode
`0600`, HTTP health returned 200, and a private HTTP identity request reached the
daemon. Both services ran with silent mode enabled and TTS and ducking disabled.
Post-install RSS was **44.14 MiB** for the assistant and **31.55 MiB** for the web
service. The live HUD received 256 aligned synthetic personas over 10 swarm updates
and 11 of 11 replay packets. Authenticated SSE and the installed app self-test
passed. A standalone headless rendering run measured 60 fps and 0.20 ms p95
render-call time. The native WKWebView measurements appear in the table above.
The final process and filesystem checks found zero Maximus zombies, benchmark
workers, temporary test directories or new untracked database, audio or log files.
Existing application databases remain in use.

An isolated model store loaded real **Hermes 4 14B Q4_K_M**. The 9,001,753,536-byte
GGUF matched SHA-256 `7ad9be1e446e3da0c149fdf55284c90be666d3e13c6e2581587853f4f9538073`.
Ollama generated one token in 6.65 s including loading. Maximus then received
one `get_system_status` tool call with validated empty arguments. Ollama reported
9,985.1 MiB resident. The benchmark removed the temporary weights and model
store. The installed configuration selects `qwen2.5:14b`. A temporary local
Ollama server listed that tag and returned the single token `1` in 8.71 s on
the final health check. The audit reaped its server afterward.
[Model and pinned quantization](https://huggingface.co/bartowski/NousResearch_Hermes-4-14B-GGUF/tree/0693c8f45031215d6734406947e6b43d1b3ee0de)

**Verified readiness is 92% (33 of 36 acceptance checks).** Each subsystem has
equal weight. Local inference, GraphRAG, the macOS bridge and the swarm each
passed six of six checks. Voice passed four of six, with physical acoustic
acceptance and the 100 ms runner-release deadline open. The HUD and daemon
passed five of six, with sustained native 60 fps open. These percentages track
acceptance evidence, including native performance measurements.

The hardware checks can be reproduced with `scripts/benchmark_live_pack.py`,
`tests/check_native_barge_in.py` and `tests/check_native_hud_cadence.py --live-pack`
using the project interpreter. Each creates its measurement files under a temporary
project directory. The interruption check correlates process exit and the owned
runner's release log independently of application cancellation telemetry.
`tests/check_recorded_echo.py --native` compares file-only Daniel playback with
the generated reference. Passing a local ICASSP 2022 test-set directory instead
replays its paired `farend-singletalk` and `doubletalk` recordings.

### Codex and Claude project instructions (2026-11-15)

Wrote the requested user-level Codex configuration at
`/Users/snr_0_0/.codex/config.toml` with project trust for
`/Applications/MAXIMUS/Maximus`, GPT-6 Astra, xhigh reasoning, workspace writes and
network access disabled. Wrote the exact global execution rules to
`/Users/snr_0_0/.codex/AGENTS.md`. The local `AGENTS.md` now contains the supplied
hardware and subsystem blueprint, with verification commands adapted to the existing
unittest suite, HUD JavaScript/rendering checks and whitespace lint. `CLAUDE.md`
contains exactly `@AGENTS.md`. The project already had a Git repository.
All four files passed UTF-8, BOM and non-empty checks. TOML values matched the
requested configuration, the Claude reference matched byte-for-byte, and
`git diff --check` passed.

**Architecture changes.** These are agent configuration and documentation changes.
The supplied blueprint describes the target Hermes model and `src/` layout. The
current runtime uses the existing module directories and `LLM_MODEL` configuration.

**Next immediate step.** Verify a local inference backend that acknowledges
cancellation and releases its running inference slot within the 100 ms voice deadline.

### End-to-end audit of Phases 18–25

**Verified on macOS on 2026-11-15.** The deployed measurements below were taken at
**01:31:54 IST (UTC+05:30)**. The final verbose suite passed **525 of 525 tests in
63.883 seconds**, including all 516 earlier cases and nine new end-to-end cases.
The local model probe, signed installation, assistant restart, live socket and HUD
checks, and final process scan passed in that order.

| Subsystem | Result | Observed on this Mac |
| --- | --- | --- |
| 18 / 18.5 · Memory, privacy and stability | Pass | Saved conversations and facts survived reopening SQLite and restarting IPC. An Incognito conversation left both stores unchanged. The listener stopped and released its socket. |
| 19 · Voice and interruption | Pass | The installed fallback resolved to Daniel (English (UK)). Echo suppression persisted for the 500 ms tail. Interrupting native `say` took 1.33 ms through SIGKILL and waitpid. The child, process group and idle speech worker exited. |
| 20 / 25 · Swarm and hardware | Pass | All 256 synthetic ballots completed. A controlled pressure trace exercised 1, 2, 3 and 4 concurrent requests, then returned to 1 above the 85% threshold. Native `vm_stat`, memory-pressure, CPU and thermal probes also ran. |
| 21 · Sandbox | Pass | The sandbox returned 328350 for the sum of squares, enforced a timeout and a 64 MiB memory ceiling, reaped all three process groups and removed their workspaces. |
| 22 / 25 · Ingestion, graph and compression | Pass | ECB and Open-Meteo response fixtures traversed the pull adapters. CSV and JSON push agreed. Two-hop traversal respected availability and edge deletion after reopening SQLite. The 1,003-node graph fit the 2,048-byte context budget. |
| 23 · Replay and evolution | Pass | Three baseline ticks and a mid-replay Nexus fork produced 1,280 forecasts. Current and future targets and a withheld graph version were absent from every worker input. SQLite recorded 768 baseline observations for 256 scored personas. The largest replay graph view was 2,041 bytes. |
| 24 · Packs and export | Pass | Finance, defense and supply chain each loaded 256 distinct personas. Both live and replay consensus produced private Markdown and HTML reports under `data/exports/`. The test verified their structure and removed them. |
| 25 · WebGL HUD and IPC | Pass | The deployed Unix socket delivered 10 swarm updates and all 11 replay packets. Authenticated SSE and WebGL showed 256 completed positions and the matching divergence delta. Anonymous SSE was denied. The headless Chrome fixture measured 60 fps and 0.50 ms p95 per render call. |
| Local model | Pass | The configured `qwen2.5:14b` appeared in `ollama list` and returned `1` in exactly one generated token in 6.22 seconds. |
| Signed app, launchd and RAM | Pass | The signed installation and native self-test passed. The restarted assistant (PID 23958) and web service (PID 12022) ran with silent/TTS/duck set to 1/0/0. RSS was 41.28 MiB and 33.17 MiB respectively, excluding Ollama. The native sample showed 39.37% pressure and 9.70 GiB available. |
| Process hygiene | Pass | Two post-run process-tree samples found zero `say` processes, sandbox workers, related zombies or extra children of the two services. |

The voice test sent native speech to a disposable AIFF file. The 256-agent stress test
used synthetic ballots and controlled resource readings so it could exercise pressure
backoff without exhausting the machine. Provider pulls used fixture responses. The
live HUD check used the installed service and a headless browser. The audit measures
process interruption and browser rendering, leaving microphone acoustics, sustained
native WKWebView pacing and real-model swarm throughput for separate measurements.

**Next immediate step.** Benchmark the configured 14B model's request concurrency and
native WKWebView frame times together under sustained load, using the current synthetic
results as a baseline.

**Phase 25: Autonomous Self-Optimization & Hyper-Refinement (2026-11-13).**
Implemented native on-demand macOS resource monitoring and shared adaptive live inference
admission (1–4 requests), with >85% sampled pressure and thermal/CPU/swap backoff, headroom
checks, hysteretic recovery and owned bounded probe cleanup. Replay's deterministic logical
agents and two physical sandbox workers remain unchanged. Ollama's server setting remains
startup-only: the implementation controls request admission without interrupting the shared
server or claiming that a client environment edit changes its allocated GPU lanes.

Added automated graph context pruning into recent raw nodes, extractive namespace summaries
and 32-dimensional deterministic signed hash vectors under a 2048-byte default budget.
The full temporal archive remains intact. A bounded derived SQLite cache participates in
savepoints and time travel. All data is checked before hashing to prevent hidden future
leakage. Protected graph signals and complete selected-signal history survive wide replay
inputs; context omission is recorded. Irreducible inputs fail before inference. Vectors
are deterministic feature hashes, not learned semantic embeddings or model-generated facts.

Added 256 reusable HUD particles driven by aggregate progress, a 48-outcome cubic Bézier
divergence trace, blue/orange/red drift accents, validated 8 KiB SSE limits, explicit reader
cleanup and observer disposal. One render loop targets 60 fps while active and falls back
to 30 fps for idle/expensive frames. Existing controls, reduced motion, hidden-page pause,
Incognito, silent transport, export and all previous phase APIs are retained.

**Validation completed.** On November 13, 516 tests passed in 36.799 seconds, the signed
installation succeeded and the required assistant kickstart exited successfully. Coverage
included 22 new optimization cases, 11 frontend privacy checks, native probe reaping
and repeated context and GPU-buffer cleanup. The November 15 audit above adds deployed
socket-to-HUD and cross-phase verification.

**Architecture changes:** `core/hardware.py`, expanded `core/swarm.py`, `core/graph_memory.py`
and `core/backtest.py`; new SQLite `graph_context_cache(cache_key, cutoff_us, payload)`,
at most 32 entries. New `ui/static/telemetry.js`; bounded particles, drift traces and lifecycle
cleanup in existing HUD scripts/templates/CSS. New `tests/test_optimization.py` and
`tests/test_optimization_frontend.js`, expanded optional HUD browser QA. No new dependencies.
Core v1.0 remains feature complete. The native wrapper bundle version is unchanged.

The November 15 audit added receipt-time provenance for on-demand provider observations.
Real industry-pack evaluation still needs versioned captures and held-out historical windows.

**Phase 24: Commercial Export, Industry Swarm Packs & HUD Polish — Maximus Core v1.0 Feature Complete (2026-11-13).**
Reviewed the swarm, replay engine and UI. Added three explicit 256-persona JSON industry
packs, immutable validated dynamic loading, structured live voting, and pack mappings to
existing deterministic replay strategies. Finance has four roles at 64 each; defense and
supply chain have three at 86/85/85. Live pack runs preserve bounded scheduling and remain
explicit APIs; their ballots cannot request tools and do not receive saved memory.

Added `utils/export.py` for private atomic Markdown/HTML executive reports from live
swarm or replay output. Reports contain source metrics, coverage, representative views,
historical comparisons, credibility and provenance, with explicit partial-run and
counterfactual limitations. Input text is escaped; HTML is self-contained and script-free.
Incognito exports are rejected. Only the three persona templates are unignored under
`data/`; runtime databases, replay reports and commercial exports remain excluded.

Refined the Command Center's dark/light styling and hierarchy, separated swarm progress
from the header, and added a readable Predicted/Historical/Divergence Delta panel.
Preserved chat/control IDs, transport, Incognito state, silent defaults and WebGL lifecycle.
The Core v1.0 label marks the requested packaging scope; broader ingestion provenance,
real-model calibration and real-room voice acceptance remain follow-up work.

**Validation completed:** the required terminal gates passed in order:
1. `.venv/bin/python -m unittest discover -s tests -q` — **494 tests pass**, 36.090 s,
   including 20 new pack/export cases and all 37 Phase 23 replay cases.
2. `bash scripts/install_desktop_app.sh` — rebuilt, signed, verified and installed
   `/Applications/Maximus.app`, exit 0.
3. `launchctl kickstart -k gui/$(id -u)/com.maximus.assistant` — exit 0.

All **11 frontend privacy checks**, headless WebGL checks (22 fps / 0.50 ms render-call
p95 in test Chrome), and HTML desktop/mobile/print rendering checks pass. Inspected
both HUD themes, mobile layout and executive export screenshots. Installed native
`--self-test` returns `ok`; installed template/CSS/replay assets match project sources.
Assistant PID **15456**, running, last exit 0. Existing web PID **12022** serves the new
HUD without a restart. Both services retain silent/TTS/duck **1/0/0**.

Live acceptance ran a three-tick finance pack with a tick-1 Nexus branch through real
Phase 21 sandbox workers. All **11/11** metric packets reached the owned mode-0600
`/tmp/maximus.sock`, and authenticated SSE returned the final snapshot. A separate
synthetic live supply-chain run produced **256 valid assessments** and a matching export.
No live-model forecast or domain-quality claim is made by these synthetic fixtures.
All owned workers were reaped; `build/replay-workers/` is empty. Demo credibility is
isolated in `data/reports/phase24-demo-credibility.db`.

Generated examples:
- Replay JSON: `data/reports/replay-7962feaae866399d09a18dab1fe2f17dcd7ad5706b58fa7c3c03b03230bd133d/report.json`.
- Finance replay exports: `data/exports/export-9d609a013a4a96b8c0bec7c5ab1bedc71a0a372e951063a997da1425eba6e725/report.md` and `report.html`.
- Synthetic live exports: `data/exports/export-e50aec4ed46a97ca7c050572743a0b847b7f0b3b93d965c1e75d2459c242a0d1/report.md` and `report.html`.

Source-control checks confirm only the three persona templates are unignored under
`data/`; exports, replay reports and all private databases remain excluded. No sudo,
audio, microphone, real-model request or visible app window was used. New source/data/
scratch writes remain inside Maximus; the established narrow test/install/service
runtime exceptions govern the explicitly required deployment commands.

**Architecture changes:** new `core/swarm_packs.py`, three `data/personas/*_pack.json`
templates, `utils/export.py`, `tests/test_export_packs.py` and optional export browser QA.
Additive `SwarmOrchestrator.load_pack()/run_pack()`, `ReplayEngine(pack=...)` and `--pack`;
polished `ui/templates/chat.html`, CSS and telemetry presentation. No new package or DB
schema. Existing core inference, voice, memory, ingestion, graph and IPC policies remain.

**Next immediate step:** build the local ingestion adapter with explicit provenance
and observed/available timestamps, then benchmark the three packs on versioned real
workloads using separate historical training/evaluation windows. Keep synthetic
credibility evidence isolated. Core v1.0 implementation and deployment gates are complete;
real-model calibration/throughput and optional real-room voice acceptance remain future
measurement work.

**Phase 23: Deterministic Backtesting, Nexus Branching, and Swarm Evolution (2026-11-13).**
Extended the existing replay foundation after reviewing swarm, ingestion and graph storage.
`inject_counterfactual(event_data, tick)` creates up to eight independent baseline forks,
including injections into unstarted ticks during a running replay. Each timeline keeps
256 logical deterministic agents, two bounded physical sandbox workers, isolated graph
state and chronological context. Features override one observation; graph nodes persist
as scenario versions. Post-fork historical outcomes do not enter scenario agent context.
Historical comparisons are labeled explicitly; no counterfactual result trains agents.

Added a separate SQLite evidence ledger and `agent_credibility_score` aggregates.
Consensus freezes weights from evidence available at the run's first decision, avoiding
future-trained hindsight. Successful baseline observations update persona quality exactly
once; report failures roll back pending evidence. Reports include evolution, historical
accuracy, branch comparisons and reproducibility inputs. These remain reference predictors,
not a calibrated model forecast or a causal model of hypothetical outcomes.

Replay metrics now travel through the existing silent Unix socket and authenticated SSE.
The HUD shows Divergence Delta and adjusts the existing rings, preserving its single
render loop, reduced motion, hidden-page cleanup and fallback. Socket delivery is bounded
and optional; disconnected telemetry cannot change predictions or evidence.

**Validation completed:** 70 focused replay/swarm/sandbox checks passed (17.642 s), followed
by the required terminal gates in order:
1. `.venv/bin/python -m unittest discover -s tests -q` — **474 tests pass**, 35.163 s,
   including 37 replay cases (11 added in this extension).
2. `bash scripts/install_desktop_app.sh` — rebuilt, signed, verified and installed
   `/Applications/Maximus.app`, exit 0.
3. `launchctl kickstart -k gui/$(id -u)/com.maximus.assistant` — exit 0.

Assistant PID **11982**, running, last exit 0; existing web LaunchAgent reloaded as
PID **12022** to publish the new SSE route. Both retain silent/TTS/duck **1/0/0**.
Installed native `--self-test` returns `ok`. All **11 frontend privacy checks** and
headless WebGL lifecycle checks pass (21 fps, 0.50 ms render-call p95 in test Chrome).
Responsive desktop/mobile screenshots were inspected; replay delta remains readable.

A live three-tick/256-agent baseline plus a tick-1 Nexus branch executed 1,280 new
forecasts, with the unchanged 256-forecast prefix shared by the branch. All **11/11**
metric packets reached the owned mode-0600 `/tmp/maximus.sock`; authenticated SSE
returned the final snapshot and unauthenticated requests were denied. Worker processes
were reaped and `build/replay-workers/` is empty. Evolution & Accuracy Reports:
`data/reports/replay-01a584fdff34977be751fdc1456774d2582bbd19dcff8633f2e1864f67053dad/report.json`
and `report.md`. Synthetic evidence is isolated in `data/reports/phase23-demo-credibility.db`.

The restricted terminal initially denied native worker isolation and local socket binds;
the same focused tests passed with native execution access. No test was weakened.
No sudo, microphone, audible output, real chat/model request or visible app window was
used. Source, reports and new scratch writes remain inside Maximus; the previously
established narrow test/install/service runtime exceptions cover the required gates.

**Architecture changes:** new `core/credibility.py`, `core/replay_telemetry.py`,
`ui/static/replay.js`; extended `core/backtest.py`, RAM-only committing graph savepoints,
additive IPC operations, authenticated `/api/replay`, HUD ring/ticker hooks and regressions.
The new `agent_evidence` / `agent_credibility` tables live in `data/agent_credibility.db`,
separate from graph and conversation/fact databases. No new package dependency.

**Next immediate step:** build the Phase 22 local ingestion adapter with explicit
provenance and observed/available times; validate a real point-in-time dataset, then
benchmark the reference predictor catalog using separate training/evaluation windows.
Keep synthetic credibility evidence isolated and background services silent.

**Earlier Phase 23 foundation: Deterministic Backtesting & Replay Engine (2026-11-13).**
Added chronological CSV/JSON replay, explicit observation/target separation, temporal
SQLite graph snapshots, rollbackable in-memory simulation branches, and JSON/Markdown
accuracy reports under `data/reports/`. Each tick schedules 256 logical reference agents
through the unchanged SwarmOrchestrator, batching 16 per Phase 21 sandbox process with
at most two physical workers. Agents receive only a current/past projection, no feed
paths, future target times, live database handles, saved memory or model context. Seeds
are prefix-independent; no future-derived normalization or full-feed digest is used by
agents. Outcomes are scored only after all predictions freeze. Only matured prior
outcomes enter the graph. Explicit future timestamps within selected context are rejected.

**Prerequisite review:** `core/ingestion.py` and `core/graph_memory.py` were absent, as
recorded in the Phase 21 save state. This task adds their local parser/temporal graph
foundations; it does not claim that a pre-existing Phase 22 continuous-ingestion or
semantic GraphRAG implementation was preserved or completed. Protected Memory/Voice,
Swarm, IPC, Chrome and HUD runtime paths are unchanged. SandboxManager gains only an
optional project-local workspace root; its existing defaults and protections remain.

**Validation completed:** 61 focused replay/sandbox/swarm checks pass (10.016 s).
The required terminal gates then completed in order:
1. `.venv/bin/python -m unittest discover -s tests -q` — **463 tests pass**, 26.966 s,
   including 26 new backtesting cases.
2. `bash scripts/install_desktop_app.sh` — rebuilt, signed, verified and installed
   `/Applications/Maximus.app`, exit 0.
3. `launchctl kickstart -k gui/$(id -u)/com.maximus.assistant` — exit 0.

Post-restart assistant **PID 8253**, running, last exit 0, silent/TTS/duck **1/0/0**.
Owned mode-0600 `/tmp/maximus.sock` returns read-only swarm telemetry; installed native
self-test reports `ok`. All **11 frontend privacy checks** and headless WebGL lifecycle
checks pass (21 fps / 0.40 ms render-call p95 in test Chrome). No live model/chat, audible
output, microphone, visible window, sudo or Docker was used. Existing startup retention
runs at the authorized service restart. A final three-tick/256-agent synthetic report
(768 forecasts) was generated and inspected at
`data/reports/replay-7fae7b28338582d6096bf7ba4d3b186ea38cb76d7c228328146253cdd5582ddb/report.json`
and `report.md`; replay worker workspaces are empty after completion.
An approval-review usage-limit error prevented one test command from running; the user
requested continuation and the same approval path accepted the retry. No bypass or sudo.

**Architecture changes:** `core/ingestion.py`, `core/graph_memory.py`, `core/backtest.py`,
`core/replay_agents.py`, `tests/test_backtest.py` and the synthetic JSON fixture. New
`graph_versions` schema is separate from conversation/fact databases. No external
dependency or background ingestion service; all new replay writes stay inside Maximus.
The previously authorized test/install/service runtime exceptions govern required gates.

**Next immediate step:** build a local ingestion
adapter with explicit availability/provenance and point-in-time graph retrieval before
running real historical datasets. Reference predictors validate mechanics, not forecast
quality; configured agent confidence is not calibrated probability of correctness.

**Phase 21: User-Space Sandboxed Agent Execution Mesh (2026-11-12).**
Reviewed swarm, assistant, shared processes and tool runtime. Added a separate, bounded
standard-library Python execution path for explicit micro-agent calculation requests.
The host tool dispatcher and its pending-action semantics are unchanged. The runner
uses a TemporaryDirectory, clean environment, isolated interpreter, resource limits,
mandatory native macOS Seatbelt restrictions and parent memory/wall-time monitoring.
Generated inputs travel through stdin and outputs through bounded pipes; no prompt/code
payload is saved to disk, preserving RAM-only Incognito. Cleanup SIGKILLs the owned group,
reaps the child, closes all descriptors and removes the workspace on success, failure or
cancellation. Failed isolation never falls back to unrestricted execution.

**Required terminal gates completed in order:**
1. `.venv/bin/python -m unittest discover -s tests -q` — **437 tests pass**, 18.840 s,
   including 25 new sandbox cases (35 sandbox/swarm cases total). An initial full-suite
   process-query failure was fixed with explicit native policy denies and regression
   coverage against a fake-credential peer before rerunning the full suite successfully.
2. `bash scripts/install_desktop_app.sh` — rebuilt, signed, verified and installed
   `/Applications/Maximus.app`, exit 0.
3. `launchctl kickstart -k gui/$(id -u)/com.maximus.assistant` — exit 0.

Post-restart assistant **PID 5740**, running, last exit 0, silent/TTS/duck **1/0/0**.
Owned mode-0600 `/tmp/maximus.sock` returns valid read-only swarm telemetry. Installed
native self-test reports `ok`; all **11 frontend privacy checks** and WebGL lifecycle
checks pass (22 fps / 0.40 ms render-call p95 in isolated test Chrome). No audible output,
microphone, real chat/model request, sudo or Docker was used. Phase 18 startup retention
continues on the authorized restart. Memory, backend stability, voice and swarm tests
all pass; the host tool runtime, Chrome routing, IPC and HUD implementation are unchanged.

**Architecture changes:** new `utils/sandbox.py`, trusted `utils/_sandbox_runner.py` and
`tests/test_sandbox.py`; additive `processes.kill_and_reap`; explicit JSON calculation
dispatch in `core/swarm.py` and receipt guidance in `core/assistant.py`. No schema or
package changes; no voice, memory, tool-runtime, Chrome, IPC or HUD implementation changes.

**Next immediate step:** benchmark real-model Phase 20/21 calculation dispatch and
numeric correctness against fixed fixtures, including cancellation and timeouts, while
keeping background services silent. Phase 22/24 Data Engine remains absent and outside
this change; scope its ingestion contract separately before adding data sources.

**Voice System Upgrade: Deep Male Voice & Loop Prevention Engine — process-safety review (2026-11-12).**
Reviewed all six requested files plus the child-process registry. The Tom-first local
fallback, runtime override, echo matching, 500 ms tail, energy onset and frozen prefix
remain in place. Fixed two additional cleanup paths: history callback exceptions can
no longer terminate the speaker worker or skip cleanup, and unexpected playback wait
errors release the owned process group. Group cleanup also signals surviving helpers
after their leader exits. Phase 18.5's tracked Popen/reaper remains the sole owner of
child collection; the capture/stop path still performs no waits. No sudo was used.

**Validation:** 61 focused voice tests pass (1.152 s), including four new tests for
failed active/abandoned callbacks, failed waits and exited leaders. Real non-audio Python
children verify that interrupted/error processes leave the registry and have already
been reaped by waitpid. Synthetic interruption still returns under 50 ms. The voice-loop
module now has 28 discoverable cases. Test temp files were redirected to project-local
`.test-tmp`, with bytecode writing disabled, during this focused run.

**Write-scope clarification resolved:** the user explicitly authorized test temporary
files, app installation and service runtime files needed by the required commands,
while retaining the no-sudo rule. Before that authorization, a project-local build guard
denied native `sips` temp writes under `/var/folders/.../T` despite project-local TMPDIR.
The temporary guard was removed after the scoped exceptions were authorized. All source
edits remain within Maximus; no sudo was used.

**Required terminal gates completed in order:**
1. `.venv/bin/python -m unittest discover -s tests -q` — **412 tests pass**, 18.065 s.
2. `bash scripts/install_desktop_app.sh` — rebuilt, signed, verified and installed
   `/Applications/Maximus.app`, exit 0.
3. `launchctl kickstart -k gui/$(id -u)/com.maximus.assistant` — exit 0 after bootstrapping
   the unregistered job from its existing verified silent plist and retrying kickstart.

Post-restart assistant **PID 3250**, running, last exit 0, silent/TTS/duck **1/0/0**.
The owned mode-0600 `/tmp/maximus.sock` returns valid read-only swarm telemetry. The
installed native self-test reports `ok`. All **11 frontend privacy checks** and isolated
WebGL HUD lifecycle tests pass (21 fps / 0.50 ms render-call p95 in test Chrome).
Metadata-only voice discovery still resolves Tom to installed Daniel (English (UK)).
No microphone, audible playback, real chat/model request or GUI window was used. The
existing Phase 18 startup retention runs at the authorized service restart. Protected
persona/assistant, memory, swarm, IPC, Chrome routing and HUD sources were not edited by
this voice follow-up; Phase 21/22/24 were absent at that point. Phase 21 is now implemented above.

**Architecture changes:** `utils/voice_history.py` adds `notify_progress()` to contain
consumer exceptions without logging transcript content; `utils/tts.py` uses it for
abandoned/stale clauses and unconditionally releases owned playback groups in final
cleanup, freezing confirmation on errors. `tests/test_voice_loop.py` adds four failure/
reaping regressions and isolates OS signaling in mock-process fixtures. No dependencies,
schemas, memory policy, persona, assistant, IPC, Chrome routing or HUD changes.

**Next immediate step:** accept native real-room energy onset/echo and frozen word-progress
alignment in an explicitly enabled manual voice session, then benchmark Phase 20 quality/
latency. All full-suite/install/restart gates are complete; keep background services silent.

**Voice System Upgrade: Deep Male Voice & Loop Prevention Engine (2026-11-11).**

**Latest follow-up review and deployment:** re-read the requested STT, TTS, persona,
assistant, spoken-history and save-state files. The implementation remains in place;
no runtime rewrite was needed. Added two synthetic regressions in `tests/test_voice_loop.py`:
the existing worker honors runtime voice overrides between clauses, and isolated
energy spikes cannot authorize a speaker-driven transcript or wake acknowledgment.
The voice-loop module now supplies 24 discoverable tests.

The exact required terminal sequence passed again, in order:
1. `.venv/bin/python -m unittest discover -s tests -q` — **408 tests pass**, 15.796 s.
2. `bash scripts/install_desktop_app.sh` — signed native app rebuilt, verified and
   installed at `/Applications/Maximus.app`, exit 0.
3. `launchctl kickstart -k gui/$(id -u)/com.maximus.assistant` — exit 0.

Current post-restart verification: assistant **PID 5746**, running, last exit 0;
`MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`, `MAXIMUS_DUCK=0`. The owned mode-0600
`/tmp/maximus.sock` returns valid read-only swarm telemetry. The installed native
`--self-test`, 11 frontend Incognito checks and isolated WebGL HUD lifecycle suite pass
(23 fps / 0.20 ms render-call p95 in test Chrome). All 16 protected source hashes still
match the original upgrade baseline. Metadata-only voice discovery still selects
Daniel (English (UK)) because Tom/Oliver/Alex are absent. No microphone, audible output
or real chat/model request was used. Phase 21/22/24 implementations remain absent from
this checkout and cannot be separately verified.

**Architecture changes in this follow-up:** tests and documentation only; no new runtime
files, dependencies, schemas, tool policies, persona changes or transport changes.
**Next immediate step:** accept the energy heuristic and frozen native word progress in
an explicitly enabled manual voice session, then benchmark Phase 20 model quality/latency;
keep background services silent throughout.

Initial implementation/deployment record follows:
Implemented, tested and deployed. Required terminal gates completed in order:
1. `.venv/bin/python -m unittest discover -s tests -q` — **406 tests pass** (17.891 s),
   including 22 new synthetic loop/voice regressions. The restricted sandbox initially
   denied local socket binds/native fixtures; the identical suite passed with execution
   access, without weakening tests or changing protected backend code.
2. `bash scripts/install_desktop_app.sh` — rebuilt, signed, verified and installed
   `/Applications/Maximus.app`, exit 0.
3. `launchctl kickstart -k gui/$(id -u)/com.maximus.assistant` — exit 0 after restoring
   the unregistered job with its existing verified silent plist. An initial approval
   review timed out without executing; the command then reported the missing job,
   which was bootstrapped before the successful retry.

Post-restart verification: assistant PID **4359**, state running, last exit 0, owned
mode-0600 `/tmp/maximus.sock` returning read-only swarm telemetry. Installed native
`--self-test` reports status `ok`, native controls, silent=1, tts=0 and the original socket.
All **11 frontend Incognito checks**, **168 trigger cases**, legacy guarded fake-voice
groups and the isolated headless WebGL HUD suite pass (22 fps / 0.30 ms render-call p95
in test Chrome, not native Cocoa). Sixteen protected source hashes match the session
baseline. No microphone, audible output, real chat/model request or GUI window was used;
the assistant's existing Phase 18 startup retention runs at the authorized restart.
Background configuration remains
`MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`, `MAXIMUS_DUCK=0`.

- Default requested voice is Tom; lazy, bounded `say -v '?'` inventory selects an installed
  override or Tom/Oliver/Alex/Daniel/Rishi/Fred/Ralph/Bruce fallback. Full localized names
  and dynamic environment overrides work. No download or audible preview; no discovery
  at silent startup. The local metadata resolves to Daniel (English (UK)); Tom, Oliver
  and Alex are absent. Preference ranking is not a measured pitch estimate.
- Echo-first containment, word overlap and sequence similarity check active and recent
  speech. Playback plus a 500 ms completion/interruption tail requires an independent
  energy onset for every command, including hallucinated wake/stop/sleep/mute phrases.
  Unconfirmed output capture is discarded before Whisper; capture snapshots survive
  clause transitions, mid-utterance playback starts and delayed decoding.
- Speaker-energy calibration needs 100 ms of audible output, then two 10 ms excess
  frames can interrupt. Pauses do not decay its baseline into self-triggering. SIGKILL
  retains the owned process group and nonwaiting Phase 18.5 reaper path. History callbacks
  and media restoration are worker-owned. This remains an energy heuristic, not true AEC;
  quiet overlapping speech and changing speaker/noise levels need real-room acceptance.
- Word progress freezes at interruption. Late native progress, completion and callbacks
  cannot extend SQLite history beyond the already confirmed whole-word prefix. Full
  echo text remains bounded RAM only. Incognito and the six-message context are unchanged.
- Reviewed `core/persona.py` and `core/assistant.py`; both remain byte-for-byte unchanged
  from the session baseline. Memory/retention, swarm, process registry, IPC, Chrome routing
  and HUD source hashes also match. This checkout contains no documented or identifiable
  Phase 21 sandbox or Phase 22/24 Data Engine implementation; no claims of testing absent
  components are made. Existing uncommitted work is preserved.

**Next immediate step:** measure optional real-room onset/echo and native word-progress
timing in an explicitly enabled manual voice session, keeping background services silent;
then benchmark Phase 20 model quality/latency with the existing two-request inference cap.

**README synchronized through Phase 20 (2026-11-01).** Added a current-release summary,
completed-phase table, verified deployment results, preserved behavior and outstanding
hardware-measurement limits. Updated the architecture map for swarm/voice components,
latest regression count and Python 3.11 requirement for `asyncio.timeout`. Documentation
only: no runtime changes, new test run or service restart in this update.
**Architecture changes:** none; README now describes the existing implementation.
**Next immediate step:** benchmark Phase 20 real-model quality/latency, then optional
Phase 19 native voice timing and Cocoa lifecycle acceptance, keeping services silent.

**Phase 20: Custom Multi-Agent Swarm Orchestrator Engine implemented and deployed (2026-11-01).**
The required synthetic voice test script is `tests/test_voice_auto.py`. The required
`.venv/bin/python -m unittest discover -s tests -q` passed **384 tests** (15.831 s).
The 11 frontend Incognito checks pass. Headless Chrome additionally verifies live
synthetic 256-agent telemetry, responsive HUD controls, pagehide/pageshow recovery,
single WebGL renderer, reduced motion, GPU loss and missing-vendor fallback.
Required deployment gates completed in order after the passing test suite and this
save-state update: `bash scripts/install_desktop_app.sh` succeeded, then
`launchctl kickstart -k gui/$(id -u)/com.maximus.assistant` exited 0. Reloaded the existing
web LaunchAgent afterward to publish the new SSE route. Live checks report assistant
PID 9432 and web PID 9451 running, last exit 0, both with `MAXIMUS_SILENT=1`,
`MAXIMUS_TTS=0`, `MAXIMUS_DUCK=0`. The owned mode-0600 Unix socket returns valid swarm
snapshots and authenticated HTTP SSE delivers them. Installed native `--self-test`
reports status `ok`. Verification submitted no chat, activated no microphone/TTS, and
opened no desktop window. Synthetic scheduler concurrency is verified; real-model
throughput and consensus quality still need hardware/workload measurement.

- Native asyncio scheduler: up to 256 stateless tasks, bounded worker concurrency,
  ordered results, per-worker failure containment, shared six-second deadline,
  voice-epoch cancellation and cancelled-task/socket cleanup. Local Ollama inference
  defaults to two simultaneous requests; 256 simultaneous synthetic async workers are
  verified, not 256 concurrent 14B model executions on this Mac.
- Long Tier 1 reasoning prompts are chunked into bounded fragments. Workers get only
  the current prompt, no personal facts/history/tools. The existing assistant reconciles
  successful draft notes with the full original request and unchanged six-message
  history. Drafts are explicitly untrusted; unavailable analysis falls back normally.
  Chrome/research routes and verified single-agent tool execution are preserved.
- Session-isolated count/state/progress snapshots traverse the existing Unix socket;
  authenticated SSE feeds a separate HUD badge every 250 ms while busy. Progress is
  successful draft preparation, not proof of model agreement. Snapshots contain no
  prompts/results, expire after 60 seconds and are bounded to 64 RAM entries. SSE
  exchanges have two-second deadlines and bounded framing; no chat/model lock is held.
  Hidden/unloaded pages stop streaming, and returning pages resume. No WebGL owner or
  render lifecycle was changed. Incognito metadata never enters SQLite or localStorage.
- Reviewed `app/main.py`: its existing single-turn response lock, voice interruption
  epoch and silent daemon startup already contain the new dispatcher; no additional
  main-loop modification is needed. Phase 18/18.5/19 behavior remains covered.

**Phase 19: Jarvis Ultra-Low Latency Voice Pipeline implemented and deployed (2026-11-01).**
The required terminal sequence completed successfully, in order:
1. `.venv/bin/python -m unittest discover -s tests -q` — **372 tests pass** (15.36 s).
2. `bash scripts/install_desktop_app.sh` — rebuilt, signed, verified and installed
   `/Applications/Maximus.app` successfully.
3. `launchctl kickstart -k gui/$(id -u)/com.maximus.assistant` — exit 0.
Post-restart launchctl reports running **PID 8070**, last exit 0, with
`MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`, `MAXIMUS_DUCK=0`. The owned `0600`
`/tmp/maximus.sock` accepts connections; verification sent no chat command.
The installed native executable's headless `--self-test` reports status `ok`, silent=1,
tts=0, native controls and the original Unix socket. No GUI was opened by this check.
The 168 trigger cases and guarded fake-voice groups also pass, including <50 ms fake
say stop. HUD/scanner/core-persona hashes are unchanged. Real-room microphone, native
word-progress alignment and end-to-end audible-latency acceptance remain unmeasured.
No real microphone, audible speech, LLM request or browser action was used for testing;
Phase 18 retention runs normally at the explicitly requested assistant restart.

- STT now captures 16 kHz PCM in 10 ms frames on a dedicated daemon thread while one
  decoder worker consumes a bounded two-item queue. Adaptive RMS/noise hysteresis,
  80 ms pre-roll, a 150 ms clean endpoint and 220 ms soft endpoint replace fixed 480 ms
  capture delay. Short speech still needs 120 ms voiced audio; utterances cap at 12 s.
- MLX Whisper remains small.en by default with existing repo overrides. Explicit voice
  mode pins/materializes and warms its FP16 weights once, disables temperature fallback
  retries and timestamps, and retains the model across standby/mute. Silent mode blocks
  loading/capture. No new dependency, model download or real microphone use in tests.
- Optional spoken feedback uses Daniel (or configured voice): “At your service, Sire.”
  on wake and immediate “On it, Boss.” before generation/tools. SentenceStream's opt-in
  fast start releases 3–4 complete words; remaining verified replies keep clause pacing.
  Generated action prose remains buffered until verified, rather than voicing invented
  success. Text/system prompts and neutral generated text remain unchanged.
- Barge-in uses nonwaiting cancellation and SIGKILL, with no process wait or media
  restoration on capture's hot path. TTS uses one synchronized daemon worker, a bounded
  clause deque, generation invalidation and 10 ms cancellation polling; Phase 18.5's
  reaper collects children. Optional duck restoration remains worker-owned.
- A TTS energy baseline (100 ms) followed by two 10 ms excess-energy frames can interrupt
  before Whisper finishes. This is not AEC: quiet overlapping voices or sudden speaker
  changes need real-room tuning. Capture-time text still gates echoes after interruption.
  Stop also works while active between spoken clauses; wake phrases work during speech.
- Live voice history now starts with an empty assistant row; `say --interactive=bold`
  reports word progress through a private PTY (RAM only, no logs). Only the prefix before
  the current highlighted word is confirmed; successful clause exit confirms all of it.
  A shared daemon history writer coalesces updates to the exact voice row under Phase
  18.5 locks. Interrupted current words/queued clauses are not saved, and empty final
  replies are removed. Deleted chats are not recreated; Incognito never binds storage.
  Unrecognized native progress falls back conservatively to completed clauses. This
  tracks synthesizer progress, not proof of acoustic delivery; native acceptance remains.
- Cancellation epochs prevent old streamed replies or voice buffers from resuming when
  a new turn clears the flag. Cancellation shuts down the active Ollama socket without
  blocking, and voice tool waits can return while the operation retains its execution
  slot. No tool replay/rollback is implied. Old decoding/queued commands are invalidated.

Latency limits: synthetic tests verify 150/220 ms endpoint decisions and 20 ms onset
logic; guarded fake-say interruption must return under 50 ms. Sub-second wake-to-audible
speech remains a target pending real microphone, Whisper and native say measurement.
No claim of hardware end-to-end latency or perfect acoustic echo cancellation is made.
Phase 18 memory/Incognito, Phase 18.5 locks/deadlines/reaping, WebGL HUD and Chrome routing
are preserved; silent LaunchAgent settings remain mandatory.

**Phase 18.5: Deep System Stabilization & Error Patching completed (2026-11-01).**
Audited desktop/bootstrap callbacks, daemon lifecycle, assistant dispatch, both SQLite
stores, Unix clients/server, runtime threads and child-process ownership. Fixed concrete
failure paths while preserving all prior uncommitted work and Phase 18 behavior.

- IPC: shared 15-second connect/send/read budget for session/terminal clients, validated
  reply types, contained send/read failures without replay, and cleanup on failed
  listener/request-worker startup. Start/stop is serialized; stop releases ownership
  even after listener failure, and old request workers retain their own stop event.
  `/tmp/maximus.sock` remains the real transport; `/tmp/maximus_ipc.sock` is not used
  in this repository. Socket ownership, mode 0600 and inode protection are unchanged.
- SQLite: separate bounded write locks for sessions and facts, `BEGIN IMMEDIATE`
  before read/modify/write, five-second lock and SQLite busy waits, rollback/close on
  exceptions. Connections are operation-local and never transferred across threads;
  `check_same_thread=True` is deliberately retained instead of disabling a useful
  guard. Cross-process contention still uses SQLite and can return a bounded error.
- Tools: context-preserving daemon dispatch, one outstanding execution, JSON failure
  receipts for exceptions/handler exits/invalid results/timeouts, and malformed-call
  validation. Failed tool receipts survive final-action filtering, preventing false
  “Done” replies. Timed-out work retains its slot; the current turn cannot replay or
  launch further actions, and the user receives a pending-action status. Ordinary
  tools have a 60s outer budget; install fallback keeps its existing per-provider
  limits inside 2760s. Python threads cannot safely be forcibly killed; a stuck one
  remains a daemon until process exit, blocking additional tool execution.
- Processes: daemon reaper performs waitpid/poll without needing another spawn;
  tracking retains exited leaders whose owned group still has descendants. Shutdown
  and run-timeout cleanup kill those groups and use shared bounded child waits.
  Removed the sole `os.system('clear')` call in favor of a terminal-only escape.
- Exceptions: long chat prompts no longer trip the 2000-character fact-search limit;
  only the retrieval query is bounded, not the saved message/history. Fact-bank outages
  allow inference without facts; daemon storage failures return a graceful no-replay
  response. Desktop startup/error-view and bridge-injection races are contained;
  HTTP and tool worker-start failures release semaphore slots. Retention-worker start
  failure logs a generic warning rather than preventing startup.

Verification: the requested `.venv/bin/python -m unittest discover -s tests -q`
passes **355 tests**, including **15 new fault/concurrency tests**. Coverage includes
simultaneous session/fact writes, external DB locks, malformed model/tool/IPC output,
stalled socket readers, failed thread starts, context propagation, pending-tool slot
ownership, long prompts, child reaping and surviving descendants. Existing signal
fixtures verify SIGINT/SIGTERM/SIGHUP cleanup under one second. **11 frontend privacy
checks**, **168 trigger cases**, standalone fact-bank and guarded fake-voice checks,
and the isolated **3D HUD WebGL browser suite** pass (22 fps / 0.50 ms render-call p95
in test Chromium, not a Cocoa measurement). Hash comparison confirms system prompts,
persona, Universal App Scanner and all UI files unchanged during this phase. Phase 18,
Incognito amnesia, Offline-First and six-message retrieval regressions pass. Diff checks
pass. Tests use temporary storage/sockets and isolated child fixtures; the CLI test
fixture now fails closed if its socket-redirection import changes. No live app/daemon
restart, native rebuild/install, real audio or user-data pruning was performed.

**Phase 18: Configurable Retention and Fact Policy completed (2026-11-01).**
`SESSION_RETENTION_DAYS = 30` in `utils/memory.py` controls saved-session expiry
from last activity (`updated_at`); non-negative whole days, with `0` disabling cleanup.
A single daemon thread runs after database initialization in each assistant startup
path (silent, voice, terminal), sharing the response lock to avoid deleting a session
mid-turn. A parameterized UTC cutoff query handles ISO/legacy SQLite timestamps and
atomically cascades messages. Failures are contained with a generic warning; shutdown
never joins this worker. Retention is startup-only, not a repeating timer. Durable facts
and retained backups are unaffected. Core history remains exactly six messages.

`list_all_facts()` returns the entire durable bank with stable IDs, category/key and
exact values. `forget_fact(fact_id_or_keyword)` deletes an exact positive ID or all
literal substring matches across category/key/value, using SQLite's ASCII case folding.
Numeric strings are IDs; empty/invalid inputs are rejected; SQL wildcards are literal.
The result reports count/no matches. Existing IDs and cascade schema need no migration.
The system prompt now permits saving only explicitly permanent preferences/traits,
requires the complete list for “what do you know about me?”, and removal before saving
corrections. The former proactive fact-saving instruction has been replaced.
All four memory tools are excluded and blocked in Incognito, even for invented calls;
normal fact tools remain offline. No IPC, scanner, HUD, or retrieval-limit change.

Verification: **340 Python unittest regressions pass**, including 13 new Phase 18
checks for cutoff/legacy timestamps, cascade, configuration, recent activity, six-message
context, background startup/failure behavior, exact IDs, complete listing, literal
keyword deletion, correction order, offline dispatch and Incognito denial. **11 frontend
privacy checks**, **168 trigger cases**, standalone fact-bank and guarded fake-voice
checks pass. The isolated **3D HUD browser suite passes**, including real WebGL,
chat/Incognito, responsive layouts, GPU/fallback paths and strict CSP (24 fps,
0.20 ms p95 render-call time in test Chromium, not a native Cocoa benchmark).
SQLite tests used temporary databases. No live user-data prune, daemon restart, native
app rebuild/install, real chat/model request, or audio operation was performed.
Existing uncommitted work was preserved. Phase 18 loads at the next assistant startup;
README documents the setting, deletion scope, separate fact policy and activation.

**Graceful Signal Shutdown / Thread Safety & Freeze Fix implemented (2026-10-19).**
Desktop, assistant and optional web service now register SIGINT/SIGTERM/SIGHUP and
use bounded cleanup with a final 0.8-second exit deadline. Cocoa OS termination
returns NSTerminateNow instead of cancelling logout/restart for launchctl. Cmd+Q
is routed through the explicit complete-quit menu action; red-close/hide, retained
private RAM, Dock reopen and native traffic lights remain. A common-mode Cocoa
timer services Python signals and restores handlers/menu wiring after pywebview's
late startup changes. Desktop signals close the window without raising SystemExit
through PyObjC (the isolated native check caught and fixed an abort on that path).
Daemon handlers still exit with status 0 through sys.exit.

Desktop service startup/health checks, link launches, JavaScript bridge injection
and HTTP/LLM calls run on explicit daemon workers. Bounded HTTP workers enforce
15-second whole-request deadlines including DNS/slow headers/streaming bodies;
shorter existing checks remain shorter. Unix clients/servers enforce 15-second
whole-read deadlines, cap accepted clients at 16 and close active connections on
exit. Busy HTTP/chat requests return promptly instead of piling up behind locks.
The actual existing path remains `/tmp/maximus.sock` with 0600, ownership/inode
checks, crash cleanup and pathname recovery; no socket rename or protocol change.
A timed-out tool may still finish; requests are never automatically replayed.

All runtime subprocesses use an ownership registry with private process groups:
TERM concurrently, then KILL surviving helpers within one shared 0.3-second grace
budget. This includes daemon-spawned Ollama, TTS and bounded command/tool helpers;
pre-existing Ollama and unrelated applications/services are never selected. IPC,
watcher and listener cleanup does not wait for generation/unload or worker joins.
The HUD assets, Universal App Scanner and Offline-First routing logic were preserved.

Verification: all 315 Python regressions pass, along with nine frontend privacy
checks, 168 trigger cases, guarded voice-loop checks and the isolated 3D HUD browser
suite. Real temporary sockets cover stalled/slow-drip peers and active-handler close;
real test children cover SIGINT/SIGTERM/SIGHUP with an unresponsive child and stuck
non-daemon thread, all below one second. Isolated hidden Cocoa windows with temporary
data/profile and disabled real service/hotkey actions exited status 0 for all three
signals and native termination in 0.05–0.10 seconds. No actual macOS restart, real
chat/tool/audio operation or live user-session restart was used. Native 1.2.1 / build
20261019.1 was rebuilt, ad-hoc signed and installed through
`bash scripts/install_desktop_app.sh` at `/Applications/Maximus.app`. Built and installed
headless self-tests pass (including the installed executable launched from /private/tmp);
installed signature verification and all 10 UI asset byte comparisons pass. Dependency
consistency, Python compilation, shell syntax and diff checks pass. The existing live
client/daemon/web jobs were deliberately left running to preserve active/private
context. Use Quit Completely and reopen Maximus to load the updated bundle and
restart its unloaded services. Actual macOS restart/logout acceptance is still a
manual check; no system shutdown was invoked.

**Supplied Three.js particle core integrated (2026-10-14).** The second Stitch
attachment's real WebGL scene now supplies 750 particles, a wireframe nucleus, tilted
orbital rings and satellites. It occupies a fixed 80px header slot at the default
1000×800 desktop size (52px on smaller screens; hidden below 421px). The former
1200px breakpoint hiding the entire core is corrected. Scoped paint containment and
pointer handling keep the chat, composer, native hide button and badges unobstructed.
Dark base is #080C10, cyan #00F0FF and emerald #00FF66; light mode retains a dark
well behind the core for visible neon contrast.

Three.js r125 is pinned and bundled with its MIT license/provenance; there are no
runtime CDN requests or CSP relaxations. Its bundled generator runtime needed a
local predeclaration shim to avoid the library's Function-based fallback under strict
CSP. `hud-scene.js` contains the adapted geometry and resource ownership; `hud.js`
retains the pointer/visibility controls and owns one render loop capped at 30fps.
DPR is bounded at 1.5, backing size at 240px/side and context requests low power.
Hidden/offscreen/unfocused pages stop drawing; reduced motion disables autonomous
animation. Missing Three.js/WebGL, init/render errors and GPU context loss fall back
to the prior local Canvas drawing without retries or chat disruption. Final page exit
disposes GPU resources; cached-page resume reuses its renderer.

All pre-existing DOM IDs are retained. `chat.js` is byte-identical to the prior installed
HUD; no chat/session/privacy/keyboard/copy handler or HTTP → Unix bridge was changed.
`app/desktop.py` only changes its initial background and checks the additional bundled
assets. The native 1000×800 window, native controls and service lifecycle are retained.

**Verification:** 69 focused Python tests (including real temporary Unix IPC) and
nine frontend privacy checks pass. Browser checks cover actual WebGL,
Execute/Enter/multiline/Incognito, six viewport widths including 1000×800, pointer drag,
control hit testing, one renderer, bounded DPR, pause/resume, reduced motion, GPU loss,
and missing WebGL/vendor fallback, with no page errors or CSP violations. The final
isolated Chromium run measured 23 rendered frames/second and 0.40ms p95 render-call
time after warmup; this does not measure native Cocoa CPU/GPU cost or frame pacing.
Dark/light desktop and mobile fixtures are saved in ignored `build/hud-three-*.png`.
Rebuilt and ad-hoc signed `dist/Maximus.app`; the guarded installer updated
`/Applications/Maximus.app`. Both built and installed headless self-tests pass, and
installed scene/runtime/shim/license/chat assets match source byte-for-byte. No live
app/daemon restart or real chat, tool, audio, or memory operation was used for testing.
The retained native page loads the new scene on client relaunch. Native Cocoa visual
acceptance and frame-pacing measurement remain pending. Next roadmap work is that
native acceptance followed by configurable saved-session retention with separate
durable-fact controls.


**Stitch-inspired spatial HUD implemented (2026-10-12).** Replaced the local chat
presentation with cyan/emerald glass panels, a spatial grid, bracketed message cards,
a wide neural-core header and an Execute dock. Chat content is bounded at 1040px;
the old 800px layout below is historical. Existing sessions, deletion, markdown/code
copy, keyboard handlers, themes, Incognito isolation, silent behavior and HTTP → Unix
IPC are retained. `#chat-input`, `#send-btn`, and `#chat-log` are real controls;
`chat.js` maps its legacy internal lookup names to those IDs without rewriting the
handlers. Native hotkey focus supports both new and legacy input IDs.

A separate local `hud.js` renders a draggable projected 3D particle sphere and orbital
rings, pauses when hidden, supports reduced motion, and leaves a CSS fallback if
canvas is unavailable. No external fonts, runtime CDN, Three.js/Tailwind dependency,
inline scripts, eval or CSP relaxation. Design-only mock conversations, hardware
metrics, microphone actions and unsupported security claims are omitted.

**Verified:** 69 focused Python tests (including temporary real Unix IPC), nine
frontend Incognito race checks using the new IDs, and isolated headless Chrome checks
for Execute, Enter, Shift+Enter, authenticated payloads, saved/private response rendering,
theme switching, New Chat and six viewport widths (320–1440px) pass. No external page
requests or JavaScript errors. Desktop/mobile and light/dark screenshots were visually
reviewed; fixtures contain only synthetic messages. Tests do not invoke real LLM tools,
audio or user chats. Browser screenshots are local ignored `build/hud-*.png` files.
Rebuilt and ad-hoc signed `dist/Maximus.app`, installed it through the guarded
installer at `/Applications/Maximus.app`, and verified installed UI bytes against
source (including `hud.js`). Built and installed headless self-tests pass with
silent=1 / tts=0 and the existing Unix socket configuration. The running client and
daemon were not restarted; the installed native HUD appears on next client relaunch.
Actual Cocoa visual acceptance remains pending; visual QA used isolated Chromium.
Browser users can refresh immediately. README is updated. Next roadmap task remains
configurable saved-session retention with separate durable-fact controls.


**Network resiliency, Offline-First routing, native controls and icon deployed (2026-10-08).**
Maximus **1.2.0** is rebuilt, ad-hoc signed, installed at `/Applications/Maximus.app`
and running as native client **PID 3686**. `pywebview` alone owns the main-thread
Cocoa loop. `frameless=False` / `easy_drag=False` restores the standard red, yellow
and green controls; regular activation and `LSUIElement=false` restore Dock access.
The red close button still hides the retained page/RAM; Dock reopen and the native
**Maximus → Show Maximus / Restart Daemon / Quit Completely** menu remain available.
Cmd+Q completes the existing explicit service shutdown. There is no rumps/pystray
runtime or menu-bar icon. The background permission-aware pynput supervisor retains
**Cmd + Option + M**, without recording text, injecting/suppressing keys or owning
another GUI loop. Its live status is **permission_required**; the user must grant
Maximus Accessibility and Input Monitoring in macOS Settings. Dock/menu access works
without these grants. The previous menu-bar architecture below is historical.

The installed bundle now contains an original slate/ivory **M** `AppIcon.icns`, all
ten macOS iconset sizes generated using `sips`/`iconutil`, and standard pre-signing
Info.plist metadata. Icon structure, converted PNG, installed signature and headless
resources/dependencies were checked. The signed Mach-O entry changes to its validated
project root before workers/GUI; launching the installed executable from `/private/tmp`
passed its self-test, and live `lsof` confirms `/Applications/MAXIMUS/Maximus` as cwd.
The Desktop shortcut still points to the installed app and works after complete quit.

Ollama initial connection refusal triggers one silent IPv4-bound `ollama serve`, a
two-second cancellable binding delay and one retry. Existing-server/cooldown/concurrent
spawn guards prevent restart storms; cancellation is checked again before spawning.
Partial streams and completed tool actions are never replayed; API/model errors and
idle unload do not revive. Unavailability returns the requested clean fixed status,
without raw traces or repeated action-repair calls. Ordinary persona remains neutral;
the earlier user-specified hardcoded service status is the explicit honorific exception.
Live logs observed a daemon-owned auto-revive of Ollama **PID 4206**, whose IPv4 API
is healthy; shared Ollama was not killed or restarted for testing/deployment.

Permitted internet tools use a lazy numeric-IP TCP probe (`1.1.1.1:53`, 1.5 seconds),
once per request. Pure local tools and local knowledge never probe. Legacy app openers
try native work once without a probe and gate only a later web fallback; URL/domain
and valid web-shortcut branches also follow the gate. Local documents, HTML, folders,
browser launches and explicit native errors remain connectivity-free. Offline receipts
reach the final model pass, count as failures and cannot become false success claims.
Web-scoped feature tools inherit the gate. Existing intent/privacy guards run first.

**Verified:** all **303 Python unittest regressions**, **nine frontend Incognito checks**,
**168 trigger cases**, **eight guarded fake-voice groups**, and standalone memory-bank,
macOS-automation and Unix-IPC checks pass. Network recovery/OS/key/media actions are
mocked in tests. The legacy voice fixture explicitly whitelists fake executables so
strict silence remains enforced. Shell syntax, dependency consistency and diff checks
pass. Native control installation is confirmed in live logs; visual traffic-light and
physical-hotkey acceptance still await macOS permissions. Physical Wi-Fi switching was
not exercised; the TCP probe is a bounded signal, not a service-reachability guarantee.

Restarted only the silent assistant job to load reviewed source (**PID 4296**); optional
web **PID 728** and native **PID 3686** remain healthy on independent ports 8000/8001.
Both KeepAlive settings remain unconditional true, silent/TTS/duck remain **1/0/0**,
and `/tmp/maximus.sock` remains an owned `0600` Unix socket (inode **5439414**).
A live native HTTP → Unix Incognito creator-identity request passed, with counts unchanged
across that check at **7 sessions / 527 messages / 1 durable fact** and strict CSP intact.
No real speech/TTS, microphone, media, browser-launch or system-control action occurred.
`utils/mac_automation.py`, Unix IPC, Incognito retrieval/storage, three-tier rules,
feature hot reload, and rotating logging implementations remain unchanged. README is
updated; the prior pending Offline-First validation/deployment is resolved.

**Persistent Desktop access created (2026-10-08).** The user now has
`~/Desktop/Maximus.app`, a verified shortcut to `/Applications/Maximus.app`. Double-click
it after **Quit Completely** to launch the native client and let its existing
service-restoration logic restore unloaded silent Maximus jobs. The Desktop entry remains
available when the app-owned hotkey and client have stopped. It launches no browser,
Terminal window or duplicate app bundle. `scripts/install_desktop_shortcut.sh` recreates
it idempotently, validates the native bundle and preserves unrelated Desktop items.
Shell syntax/help and the actual shortcut target/bundle identity were verified; no app
quit/restart, LLM query, tool execution or audio/TTS was needed for the shortcut.
The later deployment above completes the previously pending Offline-First work.

**Earlier native launch checkpoint (2026-10-08).** Opened `/Applications/Maximus.app`
through macOS LaunchServices. No source, configuration or architecture change, and no
explicit daemon restart or completion of Offline-First validation at that checkpoint.
The later rebuild and deployment above resolves the previously interrupted step.

**Earlier Offline-First source checkpoint (2026-10-08) — resolved.**
The initial validation was interrupted before deployment. The later full regression
run, hybrid opener review and silent restart recorded above complete this work.

**Earlier Background Menu Bar Assistant (2026-10-08) — superseded by native-controls 1.2.0 above.**
`app/desktop.py` now retains its Cocoa/WebKit window when closed: the red close
control and native header hide button cancel destruction and hide the window.
Its page, private RAM context, background HTTP server, daemon and menu remain alive.
The floating, titleless `on_top` overlay is summoned from the permanent **M** menu
or **Cmd + Option + M**; a focused window toggles back to hidden. Input focus is
asynchronous on Cocoa, without `eval`, page reloads or a second GUI event loop.
The red close button is restored after frameless creation, and the header is draggable.

`app/menu_bar.py` attaches `rumps` menu items/status item to pywebview’s existing
main-thread Cocoa loop and tracks only modifier state/physical M for a `pynput`
listen-only shortcut. This avoids Option+M → µ translation and repeat toggles.
Permission denial/dead event taps leave the menu usable, with permission status
and bounded retry. Accessibility and Input Monitoring grants must come from macOS
user settings; no key text is retained/logged and no keys are suppressed/injected.

Menu actions: **Show Maximus**, **Restart Daemon**, **Quit Completely**.
`app/desktop_services.py` performs bounded worker-thread launchctl operations.
Complete quit bootouts both exact Maximus KeepAlive jobs, preserves their plists
and shared Ollama, then removes the listener/menu and closes the client. Reopening
restores validated silent jobs only if unloaded. Explicit daemon restart retains
the page; hide/summon never touches services or Unix socket paths. Existing loaded
jobs keep their current LLM context. `app/main.py` requires no change.

Dependencies installed: **rumps 0.4.0 / pynput 1.8.2**, retaining the existing
PyObjC 12.2.2 stack. The same `.app` structure now includes Darwin backends and
**LSUIElement=true** in its pre-signing plist (native version **1.1.0**).
`scripts/install_desktop_app.sh` rebuilds by default, preserves guarded/rollback
installation and accepts `--skip-build` only for a verified menu-bar bundle.
The desktop bridge exposes only link opening and hide, not service/controller APIs.

**Verified deployment:** all **251** Python regressions and **nine** frontend
checks pass, including bridge isolation, startup ordering, private RAM retention,
modifier matching, permission denial/revocation, service failures and installer rollback.
Rebuilt, ad-hoc signed and installed **/Applications/Maximus.app**; installed signature
and headless dependency/resource checks pass. Its resident client **PID 7117** reports
successful menu installation and serves the native interface on 8001 (HTTP 200).
A native HTTP → Unix IPC Incognito identity query passed with saved counts unchanged
at **7 sessions / 483 messages**. Strict CSP and silent/TTS/duck **1/0/0** remain intact.

Live startup caught and corrected two integration issues: menu creation now uses the
synchronous Cocoa `before_show` hook after `window.native` exists, and imports the
actual rumps 0.4 `Menu` class from `rumps.rumps` rather than an unexported package name.
Both are covered by the updated mocks; no second event loop or blocking main-thread
JavaScript call is introduced. Logs confirm the shortcut is **permission_required**:
the user must allow Maximus in macOS **Accessibility / Input Monitoring** before it
can listen. The menu works independently of those permissions. Actual native visual,
button and physical-hotkey acceptance remains pending; no keys were injected or
captured for verification. GUI startup was only the requested final deployment.

Daemon **PID 2085**, optional web job **PID 947**, and owned `0600` Unix socket inode
**5327531** stayed unchanged, preserving the active daemon context. Scanner, three-tier
router, Unix IPC, Incognito and backend media source paths are unchanged. All OS/key/
service actions in tests are mocked; no audio/TTS, microphone, media or system-control
action occurred. Use **Applications → Maximus**, then the **M** menu, to access it.

**Native application entry point corrected (2026-10-07).**
The primary user entry point is **Applications → Maximus**, installed at
`/Applications/Maximus.app`; browser URLs are optional browser access only.
The already packaged standalone Cocoa client had remained in `dist/` and the
last response incorrectly linked to the browser interface. The new
`scripts/install_desktop_app.sh` verifies and stages the signed native bundle,
refuses an unrelated same-name app, and installs it into Applications.
Private memory/profile/log paths remain in the existing project installation.

A real launch exposed a CSP conflict in the native external-link bridge:
`evaluate_js` wraps scripts in `eval`, which the UI correctly forbids.
`app/desktop.py` now uses `run_js` for its result-free bridge injection;
the strict CSP remains intact. GUI main-thread ordering and background
IPv4 server threading, neutral persona, Incognito, Unix IPC, media/tools,
hot reload and rotating logs are unchanged. No daemon restart is needed.
**Verified deployment:** rebuilt and ad-hoc signed the client, then installed it into
Applications. Signature and installed-bundle headless checks pass. All **20** focused
desktop regressions pass; installer checks preserve unrelated, invalid and symlink
targets. The native process ran from `/Applications/Maximus.app` at **PID 3020**
with its embedded 8001 service healthy during verification. A live native HTTP → Unix IPC Incognito
identity check passed with counts unchanged at **7 sessions / 479 messages /
0 durable facts** and no CSP eval permission added. The daemon remains at **PID 2085**
with silent/TTS/duck **1/0/0**; no assistant or browser-service restart was performed.
No browser URL, media tool, microphone or audio/TTS was used during this task.
Native visual inspection remains pending the existing screen/accessibility permission;
process, dependency, signature, assets and native transport checks are confirmed.
The client was closed at the final lifecycle check; its owned port 8001 shuts down
when it exits, while the daemon and optional browser service remain available.
Open **Applications → Maximus** or `open "/Applications/Maximus.app"`; pin this
native icon to the Dock instead of using a localhost browser bookmark. The initial
automatic-review test-launch rejection was resolved by separating headless verification
from the authorized final native-app launch; no approval remains blocked.

**Universal Dynamic App Scanner implemented (2026-10-07).**
`resolve_mac_app()` discovers actual `.app` bundles on every request from `/Applications`,
`/System/Applications`, its Utilities folder, `~/Applications` and CoreServices (including
Finder). Exact names take priority; camera/settings/code/vscode aliases resolve to native
software, and `difflib` handles installed-app typos with cutoff 0.5. Missing/inaccessible
roots and non-bundle files are skipped. There is no installed-app cache or large static
app-name map. Known web brands and URL/domain/website queries never become fuzzy app
matches. Eight read-only lookups against this Mac's filesystem took about **5 ms total**.

The new `open_mac_app(app_name)` tool is **native-only**: it uses explicit
`/usr/bin/open -a`, exact Spotlight recovery and existing foreground verification;
failed/missing apps return nonfatal errors rather than switching to a website or claiming
success. Browser aliases still force Chrome. Existing `open_app`, `open_target`, file/
folder APIs and their compatibility fallbacks remain available. A narrow current-turn
launch hint corrects app/website tool mix-ups before execution; explicit launch/app wording
stays native, website/URL wording stays online, and installed dual desktop/web products
retain their exact native path. The three-tier classifier and named-media pipeline remain
unchanged. The neutral system prompt appends the new app/site/research rules.

This checkout did not previously define `control_mac_system`; the requested interface
now supports fixed AppleScript dark/light/toggle appearance and Mac sleep actions with
nonfatal permission/timeout handling. **Master-volume changes remain permanently disabled**,
as required by the existing user preference and zero-regression mandate. No volume action
is advertised; even invented/stale volume/mute calls are blocked before AppleScript.
The new system interface is advertised/accepted only for an explicit current action;
tutorials and saved context cannot authorize it. Current-request action parsing also
prevents an invented sleep argument from replacing a dark-mode request.
Existing player controls, audio ducking, sleep/mute/standby cues and YouTube scripts are
untouched. All four new system scripts compile, and none was executed.

**Verification:** all **197** Python regressions, **nine** frontend Incognito checks,
and standalone mocked macOS automation checks pass. New checks cover live directory
add/remove, aliases/typos, failed roots, website exclusions, no web fallback, Spotlight,
truthful launch failures, Chrome/tier enforcement, misrouted calls, private amnesia and
fixed system actions. Source/AST comparisons confirm unchanged Unix IPC, web/native
wrapper, memory, log rotation, TTS/STT, three-tier classification and media/YouTube helpers.
No new dependency, schema, UI change, microphone/audio/TTS output or real media launch.

**Live deployment:** restored the installed Ollama service and its existing qwen2.5:14b
model; nine real-model app/site/research/system routing checks pass with every tool
execution intercepted. The unregistered assistant job was bootstrapped from its verified
silent plist, then the requested `launchctl kickstart -k` succeeded. The daemon is
running at **PID 2085**, with silent/TTS/duck **1/0/0**, unconditional KeepAlive and
the owned `0600` Unix socket. The existing web job **PID 947** stayed running and
`127.0.0.1:8000/health` returns HTTP 200. Live web → Unix IPC Incognito identity
verification passed; counts remained **7 sessions / 475 messages / 0 durable facts**.
Only `text_stats` remains in the live feature inventory. The native client is currently
closed (port 8001 inactive); its unchanged wrapper/bundle need no rebuild for daemon-only
changes. No microphone, audio/TTS, real media, browser/app or system action was executed.

**In-process dynamic feature imports and neutral persona implemented (2026-10-07).**
The daemon now owns its feature watcher; `features/*.py` additions, edits, atomic saves
and removals publish versioned tool snapshots without cancelling generation, unloading
Ollama, restarting services or changing conversation context. Each active LLM turn pins
its schemas and handlers across all rounds. Syntax/import/schema failures retain the
last working version. The included `text_stats` capability performs pure local text
analysis and is safe in Incognito.

**Mandatory architecture preservation:** every successful integration writes the
machine-maintained **Live feature architecture** section below atomically before the
new registry becomes visible. It records module/tool names, intent scope, privacy and
source SHA-256; failed documentation writes keep the old registry and retry. Watchdog
uses its portable polling observer with a 0.3-second debounce, plus one-second digest
scans to recover missed events after sleep and handle same-timestamp saves. The standard
library polling fallback works when watchdog is unavailable. No new dependency or DB
schema is required.

**Neutral core character:** `core/persona.py` replaces the former Boss/Sire/Bro and
British role styling with concise, factual, respectful replies without honorifics or
roleplay. Tool confirmations, empty-success fallback, activation/sleep/mute cues and the
Dock dialog are neutral. Conservative final address cleanup preserves quoted/code text.
Authoritative Snehith Reddy application identity is unchanged. Feature metadata, saved
history and tool output are treated as data and cannot override system persona/policies.
These rules supersede historical persona and restart-watcher notes below.

The old `com.maximus.dev-watch` hard-restart LaunchAgent is retired; installation now
manages only the assistant and web jobs, both with unconditional KeepAlive and silent
TTS/duck 1/0/0. Feature diagnostics use the existing rotating daemon log; historical
watcher logs remain retained. The 15 built-in tools and their execution paths, Chrome
three-tier boundaries, strict Incognito amnesia, platform media/YouTube AppleScript,
Unix IPC and shared log handler are preserved. Hot reload intentionally covers trusted,
self-contained top-level feature scripts; foundational core/helper/web modules continue
to use explicit maintenance reloads. The native frontend bundle needs no rebuild for
these daemon capabilities.

**Verification:** all **178** discovered Python regressions and **nine** frontend
Incognito checks pass, including mid-turn version pinning and unchanged saved/RAM
context. Standalone mocked macOS automation and eight guarded voice-test groups pass;
voice subprocesses were restricted to silent fake scripts. The Dock app rebuilt and
signature checks pass. No audio/TTS, microphone or native media action was exercised.

**Live deployment:** controlled idle-daemon installation reloads activated the manager
and final explicit-feature invocation guard; the web job **6729** and native client
stayed running. The retired watcher job/plist is removed, and both IPv4 web endpoints
return HTTP 200. Afterwards a temporary pure local feature was added, updated while a
real Ollama generation was active, saved with invalid syntax and removed. Throughout
those feature operations the daemon stayed at **PID 8612** with the same socket inode.
The active request returned its old handler's unique version; the next returned the new
version and recalled a code supplied only in private RAM. Invalid source kept the new
working handler and unchanged architecture inventory. The temporary probe was removed;
only `text_stats` remains in the live inventory. Private-test counts stayed unchanged at
**7 sessions / 475 messages / 0 durable facts**. Core installation reloads are maintenance
operations; feature integrations themselves never restarted services or cancelled a turn.

**Wi-Fi-independent IPC recovery and native macOS desktop chat complete
(2026-10-07).** Web-to-daemon communication already used Unix domain sockets;
the existing user-only **`/tmp/maximus.sock`** is retained for CLI/Dock compatibility.
Owned dead sockets are cleaned before binding, with bind-race retries and live/foreign
path protection. The serving loop now also detects a removed/replaced pathname and
recovers the listener without killing the daemon. Unrelated replacement files are
never deleted. All local HTTP listeners use explicit **127.0.0.1**.

All generated and installed assistant/web/watcher LaunchAgents now use unconditional
**`KeepAlive: true`**, with no `NetworkState` dependency. A clean exit also restarts;
use bootout/uninstall for deliberate shutdown. A live install exposed launchd's
transient post-bootout bootstrap error 5; the installer now retries only that bootstrap
operation, with bounded delays/timeouts and retained diagnostics. The repaired installer
successfully reinstalled/restarted all three services with silent/TTS/duck **1/0/0**.
This supersedes the earlier crash-only KeepAlive configuration notes below.

**Native application:** `app/desktop.py` runs FastAPI in a `threading.Thread(daemon=True)`
before creating the native **Maximus, 1000 × 800, framed** window. `webview.start()` runs
on the main thread. The desktop uses **`127.0.0.1:8001`**; browser access remains on
**`127.0.0.1:8000`**. This avoids a real startup race where an embedded desktop server
could take the web LaunchAgent's port during a reload. Both interfaces share the existing
SQLite sessions and Unix daemon pipeline. Closing/restarting one server leaves the other
available. A verified Maximus server on the selected port is reused; unrelated occupied
ports are rejected. The `/health` identity probe does not retrieve memory or call tools.

`scripts/build_desktop_app.sh` built **`dist/Maximus.app`**, a **37 MiB arm64**, locally
ad-hoc signed chat client with bundled Python, Cocoa/WebKit, and UI assets. It runs
without activating `.venv`, but still uses the installed assistant/Ollama/Chrome.
Private DBs/logs remain outside the bundle in the installed project; no memories,
credentials, model weights, or voice stack are packaged. The old `MaximusUI.app` is
unchanged. Installed dependencies: pywebview **6.2.1**, PyInstaller **6.22.3**, PyObjC
**12.2.2**. `requirements-desktop.txt` records optional desktop/build requirements.
The watcher excludes build/dist and `.app` bundles to prevent packaging restart loops.

**Zero-regression verification:** the three-tier router, tool registry, core assistant,
Incognito memory code, YouTube AppleScript, shared log rotation, and existing UI/CSS/JS
are unchanged. All **161** Python regressions and **nine** Node frontend checks pass;
the new desktop tests cover main-thread ordering, owned/reused server cleanup, shared
saved sessions, and independent native/web restarts. Signature/resource checks and
headless diagnostics pass, including a relocated bundle. The final native process is
running; ports 8000/8001 and Ollama return HTTP 200. A live native HTTP → Unix IPC
Incognito identity request succeeded, with its before/after counts unchanged at
**7 sessions / 475 messages**; durable facts remain at **0**. No audio/TTS, microphone,
native media, or browser-launch tool was exercised. Physical Wi-Fi switching was not
performed; DNS/proxy failure isolation and socket-loss recovery are tested.

Native visual inspection is pending macOS Accessibility/Screen Recording permission;
the blocked Computer Use check was not worked around. Launch the final app with:

```bash
open "/Applications/MAXIMUS/Maximus/dist/Maximus.app"
```

**Phase 12 restart-safe log rotation and Strict Incognito amnesia complete
(2026-10-07).** All service logging remains centralized in `utils/logging_config.py`
using `RotatingFileHandler` with **10,485,760 bytes / three backups** for daemon, web,
and watcher logs. The handler now opens lazily, coordinates writers with a `0600`
sidecar advisory lock, detects externally rotated files, and recovers silently from
temporary open/rollover/write locks. Up to 64 records wait in RAM for the next log event;
the queue is bounded and does not block requests or recursively log its own I/O failures.
LaunchAgent output remains `/dev/null`, so shell descriptors cannot bypass rotation.

Incognito now skips saved-history, fact-recall, and message-storage helpers entirely.
It starts with no prior-session context, then uses only the current temporary chat's
bounded browser RAM context. Both personal-memory tools remain disabled, including
invented/unadvertised calls. Temporary IDs also bypass session/history/deletion DB
helpers. Normal mode still retrieves its selected SQLite history and saves both turns;
native/system/shell/browser/media tool implementations and dispatch remain unchanged.

The sidebar switch now explains amnesia, hides saved chats while active, and preserves
the existing theme/layout. Delayed normal history/refresh results cannot disable
Incognito or populate its view. New private chats and page exit/reset discard RAM;
late replies to cleared temporary chats are ignored. Payloads explicitly use
`incognito: true` or `false`; the existing IPC boolean default is false. Static creator
identity and application tool policies remain available without retrieving personal facts.

**Verification:** all **132** discovered Python regressions, the standalone mocked
macOS automation checks, and **nine** Node frontend race/payload/clearing checks pass.
Private requests are tested with SQLite, fact-recall, history, and storage helpers made
to fail if accessed; normal saved context and unchanged non-memory dispatch are verified.
Real log rotation, simulated permission locks, advisory-lock contention, bounded queues,
and overlapping writers are covered. No new runtime dependencies, migrations, native
tool changes, or audio/TTS output.

**Live deployment:** both requested assistant/web `launchctl kickstart -k` commands
completed; the watcher was also reloaded for the shared logging update. The assistant
LaunchAgent was initially unregistered, so its existing verified silent plist was
bootstrapped before the successful restart. Started the already installed Ollama service
after finding its API stopped. Web/Ollama IPv4 endpoints return HTTP 200; all three
Maximus services run with silent/TTS/duck **1/0/0**. Live private web chat recalled a
temporary code supplied only in RAM, while a fresh private thread answered **“No code
was provided.”** Database counts stayed at **7 sessions / 465 messages / 0 durable facts**.
Active logs and sidecar locks are `0600`, and log sizes remain within 10 MiB. Zero audio/TTS
was emitted; native/media actions were tested only with mocks. Refresh the web tab to
load the new frontend and reconnect after the web service restart.

**Universal Media Router and conversational final replies implemented (2026-10-07).**
The new `play_media(query, platform)` tool requires both arguments and supports
`youtube`, `youtube music`, `spotify`, and `apple music`. The current user's explicit
platform wins over model guesses or saved preferences; only unspecified requests
default to YouTube. Legacy `open_url`/`smart_open` named-media calls are upgraded in
the assistant loop while their public website APIs remain compatible. YouTube-family
requests resolve the first valid video ID in Python before opening the corresponding
`www.youtube.com/watch` or `music.youtube.com/watch` link in Chrome. Spotify opens an
encoded native search URI; Apple Music opens an encoded native Music search URI.
Native searches do not select a track automatically or prove audio playback. Unsupported
platforms, network failures, missing apps, timeouts, and launch failures remain nonfatal.

The final-reply mandate now requires natural prose after tool results. The existing loop
already generated after tools; its receipt guard was replacing natural opener replies
with raw system text. Verification now preserves truthful model replies and converts
raw JSON/Success/Error receipts, wrong-platform confirmations, and unproved playback
claims into conversational wording. Empty/whitespace/`(no response)` replies after a
successful action use exactly `Done. I've taken care of that for you, Sire.` Failed or
unconfirmed actions cannot use this success fallback. The last allowed tool batch still
gets a final tool-free generation pass; a disconnect after execution keeps a natural
receipt. Text remains silent, Incognito history remains in RAM, and existing system,
shell, current-player, app/file, installation, memory, and three-tier controls remain intact.

**Verification:** all **122** discovered tests pass, including **20** new platform/final-
reply tests. Browser/native-app launches, network failures, and optional voice callbacks
are mocked; no media or audio/TTS was exercised live. No new dependencies, DB migrations,
or UI changes. Earlier notes describing a 14-tool registry or raw opener receipt replies
are historical; the current registry has 15 tools and natural verified confirmations.

The requested `launchctl kickstart -k gui/$(id -u)/com.maximus.assistant` succeeded.
Assistant, web, and watcher run with silent/TTS/duck **1/0/0**; Web UI and Ollama IPv4
endpoints return HTTP 200. Live Ollama selected `play_media` with the correct query and
platform for YouTube Music and Spotify; execution was withheld to preserve silence.
An offline Incognito socket identity request succeeded with database counts unchanged
at **7 sessions / 455 messages**. No actual browser/native-media launch was tested.

**Backend YouTube extraction revalidated and ID matching hardened (2026-10-06).**
The requested Python regex/HTML lookup and direct Chrome watch-link path were already
present; this review removed an edge case accepting the first 11 characters of a
malformed longer ID. Validation now enforces the ID alphabet and end boundary while
preserving valid-result order. Both named-media intents retain backend extraction,
checked Chrome activate/open-location AppleScript, and Chrome-only launch fallback;
there is no DOM click/injection. All **102** discovered regressions and **52** focused
media/router/tier/Chrome tests pass; compilation and a read-only live video-ID lookup
pass. No browser/media/audio/TTS operations were exercised live.

Deployment found the existing assistant LaunchAgent unregistered and Ollama stopped.
Restored the verified silent assistant plist using `launchctl bootstrap`, then ran
the exact requested `launchctl kickstart -k gui/$(id -u)/com.maximus.assistant` successfully.
Assistant/web/watcher are running with silent/TTS/duck **1/0/0**, the web endpoint
returns HTTP 200, and the daemon socket answers offline Incognito identity requests.
Started the already-installed Ollama Homebrew service; its IPv4 endpoint now returns
HTTP 200. Live Ollama selected `open_url` for a named song; execution was withheld
to preserve silence. External network/YouTube/browser restrictions still prevent a truthful
100% playback guarantee. No new dependencies, schemas, UI edits, or native-tool changes.

**Private GitHub source upload completed (2026-10-06).** Repository:
[snr2006/Maximus](https://github.com/snr2006/Maximus). User selected GitHub account
`snr2006` and private visibility; GitHub metadata confirms both. Initialized local Git
on `main`, pushed the reviewed source, configured `origin/main`, and added `.gitignore`
to exclude local conversation/fact databases/backups, logs, environments/caches,
credentials, generated Dock apps/LaunchAgents, editor settings, and chat screenshots.
Source, tests, UI assets, requirements, README, and this save state remain included.
The GitHub CLI is now authenticated as `snr2006`; the existing `Pracheth123` account
remains stored but inactive. The initial uploaded source commit is `1e946ca`;
GitHub's `main` SHA matches the local commit. Sixty source files (577,322 bytes)
were reviewed, with no known secret-pattern findings and no private runtime files
staged. README includes repository/clone/update commands. Existing runtime data and
services remain untouched/silent; no application code, dependencies, or schema changed.

**Backend YouTube video-ID extraction and direct-video launching implemented
(2026-10-06).** Music/video intent on both `open_url` and compatibility `smart_open`
now delegates to `play_youtube_media(query)`. Python fetches encoded YouTube search HTML
using `urllib.request`, extracts IDs with the requested `re.findall(r"watch\?v=(\S{11})", html)`
method, validates the exact 11-character YouTube ID alphabet and end boundary, and uses embedded
`videoRenderer` IDs when watch links are absent. The first valid ID becomes a direct
`https://www.youtube.com/watch?v=<ID>` URL before any browser is opened.

Chrome activate/open-location AppleScript uses `check=True` and a bounded timeout.
If daemon Automation restrictions prevent it, the same resolved video is opened using
`/usr/bin/open -a "Google Chrome"`. `_try_youtube_autoplay`, DOM/JavaScript injection,
search-result clicking, and the two-second delay are removed. The feature no longer
requires Chrome's JavaScript-from-Apple-Events permission. HTTP reads have a 12-second
timeout and 5 MiB cap; response/error resources are closed. No results, blocked/failed
fetches, parsing errors, and failed launches return truthful concise errors without
crashing the daemon, recording prompt/URL diagnostics, or falling back to another browser.

The prompt and existing 14-tool registry route named songs/videos through this backend.
Shared runtime routing corrects missing/website-labelled intent on named-media opener
calls across text and optional voice. Existing current-player controls and the three-tier
policy remain in place. Only the approved YouTube media lookup uses backend HTTP;
research/site reading still uses Chrome. Direct-watch acceptance is reported as a
playback request, not a claim that audio has started. This removes DOM timing fragility;
**100% reliability is not guaranteed** because network/HTML changes, consent gates,
video availability, and browser autoplay policies remain outside Maximus's control.

**Initial verification:** all 101 discovered regression tests pass, including 51 focused
media/router/tier/Chrome tests. Python compilation passes. A read-only live YouTube
lookup resolved valid ID `4Tr0otuiQuU` without any browser or media launch. All launch,
network-error, no-result, and text/voice execution regressions use mocked browser/audio
operations. Live Ollama selected `open_url` with music intent; execution was withheld
to keep verification silent. The exact requested daemon `launchctl kickstart -k`
completed. Assistant, web, and watcher are running with silent/TTS/duck values **1/0/0**;
both IPv4 HTTP endpoints return **200**, and an offline Incognito identity query
succeeded with SQLite counts unchanged at **7 sessions / 439 messages**. Zero audio/TTS
was emitted. Actual audible playback was not tested. No new dependencies, UI changes,
DB migrations, or changes to system/shell/media-control tools.

**Historical status below:** the backend extractor supersedes the earlier safe DOM-click
autoplay handler; the completed three-tier policy and direct-site mapping remain current.

**Three-Tier Intent Router, Direct Site Resolution, and Safe Autoplay implemented
(2026-10-06).** The system prompt and per-turn runtime gates now separate local
knowledge/coding/stable facts/advice (Tier 1, no browser tools), explicit website or
named-media launches (Tier 2, `open_url`), and heavy research/live data/site reading
(Tier 3, `search_web` / `fetch_web_info`). Explicit launches take priority over live-news
keywords; compound launch-and-read requests use Tier 3. Coding tutorials/searching a
list stay local, file searches keep native tools, and bare/current-player play/resume/
pause/next/previous retain `control_media`. Browser schemas are filtered and forbidden
browser calls are blocked even if the model invents an unadvertised tool call. Native
system/shell/media/app/file/closing/install/memory implementations are preserved.

`open_url(url, intent="website")` remains backwards compatible. Known brands open
mapped sites (`nykaa` → `https://www.nykaa.com`, `steam` →
`https://store.steampowered.com`); syntactic domains/TLDs open directly with HTTPS.
Ambiguous names/portals and malformed HTTP addresses fall back to encoded Google
searches. Unsupported schemes, local-path misuse, embedded credentials, and control
characters remain rejected. Reader URL validation remains unchanged. Domain validation
does not prove a site's existence. All launches remain explicit Google Chrome calls.

Both music and video now open YouTube results and attempt a top-result click using
Chrome AppleScript after a two-second delay. Exact tab/JS URL checks prevent a click
on an unrelated tab. Automation denial, slow loads, absent selectors, subprocess
timeouts/nonzero results, and unexpected scripting exceptions are caught without
crashing the daemon or undoing an accepted opening. The fallback is a success receipt
for the opened results and manual-selection guidance. A successful click is a playback
request, never proof that media is playing. JavaScript-from-Apple-Events and macOS
Automation permissions are not changed automatically.

Current-turn action verification now requires receipts matching the request category:
research needs a reading/search result, named media needs its launch tool, and unrelated
shell/system/app results cannot confirm these actions. Existing truthful failures,
one bounded no-tool retry, buffered text/optional-voice delivery, creator identity,
Incognito isolation, volume prohibition, IPv4/socket recovery, log rotation, and the
800px UI/viewport/theme controls remain in place. No new dependencies or DB migrations.

**Verification:** all 95 discovered regression tests and all 45 focused
tier/autoplay/router/Chrome tests pass. Existing mocked macOS automation and voice-loop
checks, isolated memory-bank and text-IPC checks, and Python compilation pass. The exact
requested assistant `launchctl kickstart -k` command completed. Assistant, web, and
watcher are running with `MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`, `MAXIMUS_DUCK=0`;
Web UI and Ollama IPv4 endpoints return HTTP 200. Live Incognito web requests returned
the correct Snehith Reddy creator identity and a local binary-search explanation;
SQLite counts stayed at **7 sessions / 433 messages**. Development checks produce zero
audio/TTS; autoplay is tested only with mocked Chrome/AppleScript calls, so real playback
is not asserted. No native media or volume controls were exercised live.

**Historical status below:** the latest three-tier routing and YouTube autoplay behavior
supersede the previous universal-router music/search-only behavior.

**Universal intent router, action verification, and enforced UI width implemented
(2026-10-05).** `smart_open(query, intent)` accepts raw text and uses `quote(..., safe="")`
for music (YouTube Music search), video (YouTube search), or website (direct HTTPS
domain/URL, otherwise Google search). `nykaa` and `exams mlrit` now search rather than
inventing a hostname. Domain/TLD checks validate syntax, not domain existence. Explicit
local HTTP URLs are preserved. `open_url` delegates to website intent. The latest
requested opener **strictly uses `/usr/bin/open -a "Google Chrome" <target>`**, with
`check=False`, bounded timeout, and explicit return-code handling; this supersedes the
earlier AppleScript-first URL opener below. Native page reading retains Chrome HTML
snapshots. No new dependencies or database/schema changes.

**Tool enforcement:** the system prompt contains the exact critical tool-use directive,
requires fresh executions for repeated requests, prohibits invented outcomes, and uses
music/video/website defaults without asking for browser/platform/profile. The registry
adds `smart_open` with required query and enum intent. The shared assistant buffers
LLM output before text or optional voice delivery. Explicit action requests/recognized
completion claims without current-turn action results receive one tool-invocation retry,
then a truthful unconfirmed-action reply. Clarifying missing targets remains allowed.
Historical replies and unrelated system-status tools are not execution evidence.
Open-only replies use actual tool receipts; failed tools cannot be rewritten as success,
and music/video search results cannot become a playback claim. A completed opening
still returns its receipt if final generation disconnects. This runtime check supplements
the prompt; it is not a general factual-verification system for all model prose.

**UI width:** main, conversation, message list, composer wrapper, and input form all
use `max-width:800px !important; margin:0 auto !important; width:100% !important`.
The exact locked viewport meta and 16px input/body text remain in place. Browser manual
and accessibility zoom remain browser-controlled. README documents these behaviors,
including the changed optional-voice buffering and the search-versus-playback distinction.

**Verification:** the 55-test Chrome/router/identity/responsiveness/session/Incognito/
volume suite passes. After adding post-action disconnect recovery, all 9 focused
smart-router/verification checks pass again; existing macOS automation checks and Python
compilation pass. All browser launches and voice callbacks in regression tests are mocked.
The exact assistant `launchctl kickstart -k` command completed. A real Incognito Web UI
request, **“Open exams mlrit website”**, returned **“Success: Opened Google search results
in Google Chrome.”** The daemon logged an accepted website-intent launch at 23:38:28
Asia/Kolkata. This confirms tool execution and OS launch acceptance; native Chrome's
foreground position was not visually inspected because computer-use permission remains
unavailable.

Browser measurements confirm 800px main/history/composer wrappers at 1440px, with a
760px input form. At 390px, body/main/history/composer widths stay 390px, the form is
366px, and document scroll width is 390px. Both use 16px inputs and the exact requested
viewport meta. Browser warning/error logs are empty. SQLite contains zero Incognito
sessions/messages. Screenshots: `docs/smart-router-desktop.png` and
`docs/smart-router-mobile.png`. Temporary test tabs are closed and viewport overrides
reset. Assistant, web, and watcher are running with silent/TTS/duck flags **1/0/0**;
the web endpoint returns 200. No audio or TTS was produced. Refresh **http://127.0.0.1:8000**.

**URL normalization, Chrome foreground opening, and viewport/layout lock implemented
(2026-10-05; historical opener superseded by smart_open above).** `_web_url` converts `youtube` to `https://www.youtube.com`, adds HTTPS
to domains, retains paths/queries, handles surrounding quotes and Unicode hostnames,
and safely encodes spaces/quotes while preserving valid percent escapes. Unsupported
schemes, malformed hosts/ports, control characters, and embedded credentials are rejected
before execution. `open_target` sends bare domains and known-site paths straight to
the URL opener while preserving existing local file and native app routing.

`open_url` now primarily runs an escaped AppleScript block that **activates Google Chrome,
opens the location, and activates Chrome again**. It no longer relies on a successful
`open -a` followed by a separate foreground verification step. If macOS blocks the Apple
event, an explicit Chrome-only LaunchServices request is the secondary route. Only an
accepted request returns `Success: Opened … in Google Chrome.` Accepted execution routes
and low-level failure codes go to rotating service logs without URLs/prompts; total failure stays a short truthful
failure rather than a false success. System-default/Safari fallbacks remain prohibited.

**Viewport lock:** the exact requested viewport tag now uses `initial-scale=1.0`,
`maximum-scale=1.0`, `user-scalable=no`. Body has zero margin/padding, 100vw/100vh,
hidden overflow, and flex layout (capped by dynamic mobile viewport height). The main
column uses **max-width:800px; width:100%; margin:0 auto; display:flex;
flex-direction:column; height:100%**, with min-size guards. Conversation/composer limits
also use 800px, superseding the earlier 850px layout below. Body/input/textarea fonts
are explicitly 16px, and automatic text resizing is disabled. Themes, soft glass/depth,
message motion, and private chat behavior remain intact. Browser/manual/accessibility
zoom overrides are controlled by the browser, not by the viewport meta tag.

**Verification of the URL/viewport fix:** 36 Chrome, Incognito, responsiveness, and
volume-lock regression tests pass, plus the existing macOS automation checks and Python
compilation. The final Chrome-only rerun passes all 17 tests, including AppleScript
denial/timeout fallback and truthful total-failure handling. The exact requested daemon
kickstart succeeded. A fresh RAM-only daemon request to open the bare name `example`
returned an opening reply; its service log confirms **“Chrome open request accepted
through AppleScript”** at 22:49:29 Asia/Kolkata. Native desktop inspection is unavailable
because computer-use permission is not granted, so Chrome's actual foreground position
was not visually verified; the accepted AppleScript includes both activation calls.

At 1440×900 the main/history/composer wrappers measure **800px**, the input form is
760px, and body/input fonts are 16px. At 390×844 the main/body remain exactly 390px wide,
with no horizontal overflow before or after input focus. The viewport meta matches the
requested string. A private UI chat received the creator reply after reconnecting to
the restarted backend; browser warning/error logs are empty. SQLite integrity is OK,
with zero private session/message rows (saved-data snapshot: 7 sessions / 403 messages).
Screenshots: `docs/viewport-url-fix-desktop.png` and `docs/viewport-url-fix-mobile.png`.
Temporary tabs were closed and viewport overrides reset. The assistant, web, and watcher
are running with `MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`, `MAXIMUS_DUCK=0`; no audio/TTS was
produced. Refresh the existing browser tab at **http://127.0.0.1:8000** to load the update.

**Earlier balanced UI overhaul (2026-10-05; 850px limit superseded above).** Conversation/history and composer
wrappers now share a centered **850px maximum**; chat and input use an explicit **16px**
base and the native system/macOS sans-serif stack. The sidebar, header, and composer
use understated translucent surfaces with **12px backdrop blur**. Message bubbles and
the composer have soft depth, buttons lift 1px on hover and press gently, and new messages
enter over 0.2 seconds with a 4px upward fade. Historical messages do not replay the
entrance animation. Reduced-motion preferences disable animation/transitions.

**Saved light/dark theme:** an accessible sidebar switch selects a deep dark or airy
light palette. Backgrounds, borders, text, shadows, switches, and all Pygments token
colors use CSS variables. `ui/static/theme.js` runs synchronously in the HTML head
before stylesheets to apply the saved `maximus.theme` preference before paint, without
weakening the existing CSP. Dark is the fallback; unavailable storage leaves the toggle
functional. Theme changes synchronize across tabs, independently of Incognito/chat
state. Frontend files are served from disk: **refresh the browser tab to see updates**.
No daemon or web restart is needed or performed for this UI task. Silent operation
and the RAM-only Incognito pipeline remain intact.

**UI verification:** JavaScript syntax checks pass. Real desktop measurements at
1440px confirmed 850px conversation/composer wrappers, a contained 810px input form,
16px body/input fonts, and 12px blur on all three glass surfaces. Dark/light code
rendering and the Copy code action work. Saved Light survived refresh with the blocking
theme script first in the head; all server Pygments classes have variable-based color
overrides. At 390px, page width remained 390px with no horizontal overflow. The mobile
sidebar exposes the Theme switch when open, stays out of the tab order when closed,
and Escape returns keyboard focus to its menu button. Default Dark was restored after
verification. Screenshots: `docs/ui-polish-dark.png`, `docs/ui-polish-light.png`, and
mobile previews. Verification used a temporary Incognito conversation and zero audio/TTS.
Cross-tab Light/Dark synchronization passed in two temporary tabs; browser warnings/errors
were empty. A read-only SQLite check found zero private sessions and zero saved copies
of the UI verification prompt. Temporary tabs were closed and viewport overrides reset;
the user's original tab remains available to refresh.

**Network/socket resiliency, Phase 12 log rotation, and Incognito Mode implemented
(2026-10-05).** Open the updated UI at **http://127.0.0.1:8000**. Local inference uses
`127.0.0.1:11434` through an opener that bypasses system proxies. Network disconnects,
HTTP stream failures, and premature EOF become recoverable Ollama errors; generation
state is released for subsequent requests. The Unix socket removes owned dead files,
retries binding, and reopens after unexpected accept failures. A user-owned flock
prevents duplicate daemons from unlinking a live socket. No command is automatically
replayed, because a tool could already have run.

**Phase 12:** all three services use `RotatingFileHandler` with **10,485,760 bytes**
and **three backups** for `maximus_daemon.log`, `com.maximus.web.err.log`, and
`com.maximus.dev-watch.err.log`. Python prints/tracebacks share these handlers.
The shell append redirect was removed and LaunchAgent stdout/stderr now use `/dev/null`,
preventing an inherited descriptor from defeating rotation. Old output logs are retained
as historical files. Installed silent agents were regenerated and started.

**Incognito Mode:** the sidebar switch creates a separate temporary `incognito-<UUID>`
chat. Requests explicitly carry `incognito: true` plus bounded browser RAM history.
The assistant and memory helper bypass SQLite entirely for private messages; no private
session metadata, title, timestamp, prompt, or response is saved. Private IDs/history are
never put in localStorage. Leaving the mode, selecting a saved session, refreshing,
closing the page, or starting another private chat clears its history. Context contains
up to six messages, with at most 12,000 characters of prior history. An assistant restart
preserves the open page's context because each request supplies it; a web restart requires
a page refresh and clears it. Durable personal-fact recall/saving is disabled in this
mode. Explicit file/browser tool actions still have their normal effects.

**Verification:** all **58** regression tests pass, including real temporary log rollover,
stale-socket binding/recovery, local HTTP under changed proxy settings, interrupted
generation, private HTTP→IPC→assistant isolation, identity, Chrome lock, and silent text.
Existing memory-bank, macOS-automation, and text IPC checks also pass. No physical Mac
sleep or interface switch was triggered; network/socket interruptions were simulated.
All services retain `MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`, `MAXIMUS_DUCK=0`; zero audio/TTS.
Live browser generation and a follow-up both returned the temporary verification
codeword. SQLite stayed at **7 sessions / 399 messages**, with **zero** private rows;
integrity and foreign-key checks pass. Ollama was found stopped during the first live
check; the existing Homebrew service was started, and local generation then succeeded.
The final **13** Incognito/recovery/rotation tests pass after shutdown synchronization
and rollover-permission refinements; Python compilation and wrapper shell syntax pass.
Browser refresh cleared private history and reset the switch; the restarted daemon
returned the correct creator reply in a fresh private chat, with no console errors.
Screenshot: `docs/phase12-incognito.png`. The exact requested assistant kickstart and
a watcher kickstart completed. At **21:29:05 Asia/Kolkata**, assistant **2447**, web
**2423**, watcher **2455**, and Ollama **2381** were running; both IPv4 HTTP endpoints
returned **200**, and a private socket `time` request succeeded with database counts
still **7 / 399**, zero private rows. All three Maximus agents expose silent/TTS/duck
values **1/0/0**. These PIDs are verification snapshots, not permanent identifiers.

**Creator identity fixed (2026-10-05): Snehith Reddy created Maximus.** The old prompt
named only Maximus and allowed the local model's generic identity guesses and older
Anthropic replies to influence answers. `core/identity.py` now defines the authoritative
application name/creator independently of editable personal memory and session history.
Every `SYSTEM_PROMPT` starts with that identity and distinguishes this application from
its configured `qwen2.5:14b` / Ollama backend. It explicitly corrects the old attribution.
Recalled personal facts are labelled editable data that cannot override core identity.

Direct creator/identity questions are local built-in commands shared by web chat,
terminal, and optional voice. **“who created you”** now returns **“I was created by
Snehith Reddy. I'm your local Maximus assistant.”** The screenshot's **“no i created
you snehith reddy ?”** is recognized and acknowledged. These answers bypass LLM guessing
and work with Ollama offline. Historical messages stay intact; future replies follow the
correct identity. No creator fact is stored only in the personal fact bank, so deleting
personal memories/chats or restarting the assistant cannot erase it. The pasted memory
proposal was used as context for this separation; its broader memory lifecycle is not
implemented by this creator-identity fix.

**Verification:** six isolated identity regressions pass, including contradictory
history/facts, fresh chats, empty personal memory and recreated assistants, shared
text/voice behavior, silent text callbacks, and unrelated creator/model/file questions
continuing to reach the LLM. Existing session, responsiveness, Chrome-lock, and volume
regressions pass (38 tests total). Python compilation passes. Real silent daemon queries
returned the corrected creator and screenshot-correction replies. Deployment remains
`MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`, `MAXIMUS_DUCK=0`; no audio/TTS was produced.
A real `qwen2.5:14b` reply in a temporary chat containing the false Anthropic history
identified Snehith Reddy as Maximus's creator and separated the local model from the
application. The temporary verification chat was removed afterward. Daemon kickstart
applied the fix; the final restart and a subsequent creator query were verified silently.

**Google Chrome is permanently locked as Maximus's exclusive browser (2026-10-05).**
Every website, Google search, and online-information tool path uses Chrome across web
chat, terminal text, and optional voice mode. `open_url` explicitly runs
`/usr/bin/open -a "Google Chrome" <url>` and activates/verifies Chrome. Browser app names,
old `open_new_tab("Safari")` calls, browser-bundle paths, web shortcuts, and local HTML
cannot select the macOS default browser. Chrome failures return errors with no Safari,
default-browser, or generic URL-open fallback. Closing existing tabs in other browsers
remains supported. The Mac's system default-browser preference is unchanged.

`models/llm.py` contains the exact mandatory Chrome instruction; clarification no longer
offers Safari. The shared registry in `utils/tools.py` (there is no `tools/` directory)
describes Chrome explicitly and adds `search_web` / `fetch_web_info`. Information fetching
and the installer's bounded web-package check now use Chrome's native **save as only HTML**
command on their own identified tabs. Temporary HTML is parsed locally, bounded to 6,000
text characters/eight source links, and removed. Main content is preferred; scripts,
styles, and explicitly hidden elements are ignored. No JavaScript-from-Apple-Events
setting changes are needed. HTML-only snapshots can omit dynamic content or non-HTML
documents. Local Ollama HTTP and explicitly requested package-manager operations retain
their native protocols.

**Live Chrome checks:** explicit URL opening brought **Google Chrome** to the foreground.
Native Chrome page fetching returned Example Domain text; Google search returned Python
documentation results. Chrome's JavaScript-from-Apple-Events setting is disabled, so
native HTML saving was selected and verified with that setting unchanged. All service
restarts retain `MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`, `MAXIMUS_DUCK=0`; no audio/TTS was used.
The requested `launchctl kickstart -k gui/$(id -u)/com.maximus.assistant` was executed
immediately after application saves. Final verification details are recorded below.

**Chrome-lock verification complete:** all **13** Chrome regressions plus **14** existing
responsiveness/master-volume tests pass (**27/27**); existing macOS automation checks
also pass. Python compilation and source audit pass: no generic URL opener or external
urllib information-fetch path remains. A real request to the restarted silent daemon,
`Open https://example.com/ in Google Chrome.`, returned **“Sire, I have opened
https://example.com/ in Google Chrome.”** The native Chrome Google search reader returned
useful `docs.python.org`/`python.org` source links. Assistant, web UI, and watcher are
running; launchctl confirms silent/TTS/duck values **1/0/0**. Earlier service PIDs below
are historical and must not be used to identify the current process.

**Phases 16 and 17 are implemented and deployed (2026-10-05).** The local
ChatGPT-style UI is live at **http://127.0.0.1:8000**, with dark responsive layout,
New Chat, persisted session selection, activity-sorted history, thread deletion,
markdown, highlighted fenced code, and code-copy buttons. FastAPI/Jinja2 serves only
local assets. The web backend forwards `{command, modality:"text", session_id}` to
`/tmp/maximus.sock`; generation and persistence remain in the assistant daemon.
LLM context now contains only the selected session's six most recent messages.

**Strictly silent deployment:** all three installed LaunchAgents explicitly set
`MAXIMUS_SILENT=1`, `MAXIMUS_TTS=0`, and `MAXIMUS_DUCK=0`. The daemon starts without
microphone capture or Whisper, suppresses announcements and idle alerts, and refuses
microphone enable in this mode. Text requests discard speech callbacks at the assistant
boundary as well as bypassing TTS in the daemon. The existing optional manual voice
mode and master-volume lock remain available. No real audio/TTS was used in this task.

**Database upgrade completed:** all **297** historical conversation rows, in original
order with unchanged timestamps/content/roles, were imported once into
`legacy-conversations` / **Previous conversations**. Legacy rows lack modality metadata
and are labelled text. `conversations` is replaced by `sessions` and `messages`, with
foreign keys/cascade deletion, checked roles/modalities, indexes, WAL, and a 30-second
busy timeout. Backup: `data/backups/maximus_memory-before-sessions-20261005T085850Z.db`.
Integrity and foreign-key checks pass. Terminal/unscoped voice commands use a separate
**Terminal & voice** session; `scripts/text_mode.py --session ID` can target a web chat.
The durable `data/memory_bank.db` fact store stays shared and unchanged.

**Daemon reload verified:** watchdog monitors project Python saves, including atomic
renames, with a 0.8-second debounce. It excludes virtualenv/Git/cache/data/log directories
and skips changed files with invalid syntax. It kickstarts `com.maximus.assistant` and
also reloads `com.maximus.web` for app/utils/memory changes. The watcher is a separate
LaunchAgent and survives assistant restarts. Silent startup no longer waits for Ollama;
this fixes a live-check discovery that hot reload otherwise stalled for up to 60 seconds.

**Installed and running:** `com.maximus.assistant` PID **2317**, `com.maximus.web` PID
**2026**, and `com.maximus.dev-watch` PID **2037** at the final launchctl check.
A real Python-save touch changed daemon PID **2277 → 2302** and returned a silent socket
reply; the explicitly requested final kickstart then returned another reply at
**14:35:12 Asia/Kolkata**, on PID 2317. No voice-mode daemon or speech subprocess was
running. LaunchAgent plist copies are under `config/launchagents/`; the installed copies
are in `~/Library/LaunchAgents/` and start at login.

**Verification:** 26/26 focused tests (sessions, web UI, watcher, responsiveness, volume
lock), 5/5 existing Dock worker tests, existing text IPC checks, and all 8 voice-loop
groups pass. Tests use isolated databases/sockets and mocked or fake speech executables.
Shell syntax and Python compilation pass. The browser sent `time` and displayed the
reply in its active chat, with no console errors; the mobile layout has a collapsible
sidebar. Ollama was unavailable during initial live checks (offline fallback returned
correctly); started the existing `sh.brew.ollama` service with Homebrew and verified
`qwen2.5:14b` generation through session IPC. A follow-up referenced the previous code
correctly, rendered a highlighted Python block in the browser, and the copy button
reported **Copied**. Session selection and history load from SQLite after page refresh.
The UI is left open for the user; screenshot: `docs/phase16-web-ui.jpg`.

Earlier status entries below are historical; the current silent service configuration
supersedes previous voice deployments. The Phase 16/17 PIDs above are historical snapshots.

**Master-volume alteration is hard-stripped across the application, ducking defaults
off, and the daemon has been hard-killed/restarted (2026-10-04).** This includes
explicit volume commands: `volume_up` / `volume_down` are removed from the tool schema
and stale calls return a disabled response without executing AppleScript. All application
AppleScript that reads/writes master volume is gone; the LLM is instructed never to
attempt volume changes or workarounds. The user controls master volume manually.

`MAXIMUS_DUCK=0` is now the default in `utils/tts.py`, `app/main.py`, and
`scripts/start_background.sh`, and is explicitly set in the generated/installed
LaunchAgent. Only the exact value `1` enables optional Spotify/Music pause/resume.
Both duck/restore helpers remain no-ops for system volume even when opted in.
Every `say` invocation now uses the shared builder: voice/device options only, `--`
before text, and no embedded speech-control directives such as `[[volm ...]]`.

**Cause of the continuing bug:** the old daemon (PID **77941**) started at **23:06:54**,
before the previous TTS fix was written at **23:10:06**. It still had the earlier code
loaded. Sent `launchctl kill SIGKILL gui/501/com.maximus.assistant`, then regenerated
and reloaded the LaunchAgent. The final replacement is PID **78980**, started at
**23:24:12** (Asia/Kolkata). `launchctl` confirms `MAXIMUS_DUCK => 0`; the new startup
log confirms **master-volume changes disabled; media pause/resume off**. Both the text
socket and Whisper listener are ready, and only the replacement voice daemon remains.

**Verified:** 14/14 unit tests (`tests.test_volume_lock` + `tests.test_responsiveness`),
all automation checks, all 8 voice-loop groups, and shell syntax checks pass. Source
audit finds no volume AppleScript in application modules/scripts. A live check using
the updated Speaker sampled volume read-only: **31% before, during (26 samples), and
after normal playback**, and **31% before, during, and after interruption**. The check
never changed volume. The preference is now active in the running daemon.

**Earlier media-only TTS fix (superseded by the hard lock above, 2026-10-04).**
The MacBook master volume must stay exactly where the user set it.
`duck_background_audio()` never captures or lowers system volume, and
`restore_background_audio()` never restores or writes a volume level. It only resumes
a supported media player that was paused for speech; obsolete `action="volume"` states
are ignored. With `MAXIMUS_DUCK=1` (the default at that time), TTS may pause/resume actively
playing Spotify or Apple Music. Inactive players and failed media-control operations
never fall back to a volume change. `MAXIMUS_DUCK=0` disables media pause/resume as well.
This permanently supersedes Phase 11's original system-volume fallback, independent
of environment configuration. Explicit volume tools still existed at that stage;
the hard lock above removes them as well.

Verified (2026-10-04): `python3 -m tests.test_mac_automation` passes, including 8 media
scenarios with assertions that no volume AppleScript is issued. These cover absent,
paused, stopped, and playing players, state-query errors, failed pause/resume, normal
TTS completion, and interruption using the real default Speaker hooks. No-op/obsolete
restore states and disabled media pause also issue no commands. All 8 groups in
`python3 -m tests.test_voice_loop` pass. No real audio or volume controls were used.
That earlier change was not loaded into the daemon until the hard restart recorded above.

**Phase 14 is implemented: Responsiveness & TTS Pacing Optimization (2026-10-04).**
Speech endpoint detection now waits **0.48 seconds** (16 × 30 ms audio frames), down
from 0.8 seconds. Speech resuming inside that window resets the silence counter.
`SentenceStream` holds one completed clause until the following text is substantial,
merging fragments shorter than **12 characters or 3 words** with that clause. This
keeps "Sire.", "Boss.", and other tiny tails out of isolated `say` invocations, even
across token boundaries. A leading honorific joins its following clause, standalone
short replies are preserved, and longer replies still stream before completion.

The LLM receives at most **6 saved conversation messages**, plus the system prompt,
retrieved facts, and the intact live tool-call/result chain. SQLite retention is unchanged.
Every chat generation uses **`num_ctx: 4096`, `temperature: 0.1`**, including the final
tools-disabled round. The persona places honorifics at the **start** of sentences;
the clarification example now follows that instruction too.

Verified (2026-10-04): **10/10** tests in `python3 -m unittest tests.test_responsiveness`;
all **8 voice-loop groups** in `python3 -m tests.test_voice_loop`; **168/168** trigger
cases in `python3 -m tests.test_triggers`. Tests cover synthetic audio with a 450 ms
internal pause followed by resumed speech, token-split short tails/numbers, early
streaming, cancellation, request options, and all tool rounds with limited DB history.
No real microphone, TTS, tools, or LLM were invoked. The running daemon was not restarted;
live time-to-first-audio/LLM-token measurements remain to be taken after restart.

**Phase 13 is implemented: Native macOS UI & Dock Integration (2026-10-04).**
`scripts/build_ui_app.sh` builds `MaximusUI.app` at the project root with native
`osacompile`. The user can drag the app onto the Dock and send text commands through
the native “How can I assist you, Sire?” dialog without opening a terminal. The
existing `scripts/text_mode.py` executes asynchronously, and the app posts its final
stdout as a native notification titled **Maximus**. The daemon must already be running;
text commands remain available when the microphone is muted.

Cancel and blank input submit nothing. Commands and paths are shell-quoted as data;
multiline input is rejected because IPC accepts one line per request. Client failures
surface their stderr in a notification. Requests use private temporary files, cleaned
after collection or app quit. The app waits for one request at a time and exits after
posting the result; another Dock click starts a new command.

Verified (2026-10-04): native app compilation and local ad-hoc signing succeeded.
`python3 -m unittest tests.test_ui_app` passes **5 tests**: bundle identity/signature and
rebuild, asynchronous real-client IPC with special-character paths/input, missing daemon,
empty response, and blank input. These use an isolated socket and never contact the live
daemon. **Visual verification remains manual:** Computer Use reported that permission
was not granted, so the dialog and actual notification delivery were not observed.

**Documentation-maintenance policy established (2026-10-04).** Every completed change
now requires a concurrent `README.md` update when it affects user-facing behavior,
setup, configuration, commands, architecture, or the roadmap. The rule is enforced in
`AGENTS.md` and stated in the README. **Architecture changes:** none. **Next immediate
step:** implement daemon-log rotation, then document it in both this file and README.

**Autonomous fallback chains are complete (2026-10-04).** OPEN now completes its own
three-stage recovery inside `utils/mac_automation.py`: LaunchServices (`open -a`), exact
Spotlight (`mdfind`) application-bundle lookup, then either a known web-app URL or a
Google search in the default browser. INSTALL now exhausts Homebrew cask discovery and
installation, Mac App Store (`mas`) search and installation, and a bounded web query for
macOS DMG/PKG availability before returning its one final automated-install diagnostic.
The LLM tool prompt explicitly requires system-and-web fallback completion before it can
report failure. `tests/test_mac_automation.py` covers every new branch without operating
the desktop.

**Phase 11 is complete: media pause/resume and output routing.** Before Maximus speaks,
`Speaker` may pause Spotify or Apple Music when actually playing. When the TTS queue
drains — and immediately on `tts.stop()` / barge-in — the paused player is resumed.
The original system-volume fallback has been permanently removed per user preference;
speech never reads, lowers, or restores master volume.
`say` now accepts an optional device via `MAXIMUS_AUDIO_DEVICE` (`say -a <id>`).
Media pause/resume now defaults off (`MAXIMUS_DUCK=0`); `1` explicitly opts in.
Banner is **v0.10**.

Verified (2026-10-04): `python3 -m tests.test_mac_automation` covers media-only
pause/resume and volume preservation without touching the desktop.
`python3 -m tests.test_voice_loop` checks `say -a`, a single pre-speech duck for
two queued clauses, immediate restore on `stop()`, and restore after the queue
goes idle.

**Phase 10 is complete: transcription accuracy is upgraded.** The default MLX-Whisper
checkpoint is now `mlx-community/whisper-small.en-mlx`. Audio capture is still 16 kHz
mono, utterances are still passed as a float32 numpy array (no ffmpeg), and
`MATCH_THRESHOLD` remains **0.65** with the precision gate. The repo can be A/B tested
with `MAXIMUS_WHISPER_REPO` or `--whisper-repo` / `--model` without editing code.

Verified (2026-10-04): `python3 -m tests.test_triggers` is **168/168** at 0.65
(threshold, 16 kHz, default repo, and both override paths included).
`python3 -m tests.test_voice_loop` passes, including CLI `--whisper-repo` /
`--model` parsing. On this 16 GB Mac, `mlx_whisper.transcribe(numpy_array)` against
`whisper-small.en-mlx` loaded the weights from Hugging Face, then ran cached 0.8 s
utterances in **0.70 s / 0.22 s / 0.16 s** (mean 0.36 s) — inside the 0.8 s silence
hangover. ffmpeg was not invoked.

**Phases 7.2, 8, and 9 are complete: sleep cues are spoken, Maximus has a persistent
fact bank, and the daemon accepts silent text commands over local IPC.**

**GUI activation update (2026-10-03).** `utils/mac_automation.py` no longer treats a
successful `open -a` exit code as confirmation that an app is usable from the background
daemon. `open_app()` and `open_new_tab()` now explicitly run `tell application "…" to
activate`, poll macOS for the frontmost app, and retry the full `open → activate` sequence
once if focus fails. AppleScript, Automation, Accessibility, and foreground-verification
failures return an `Error:` result to the LLM instead of a false success. This is covered
by `tests/test_mac_automation.py` without launching real GUI apps.

**Universal Target Opener + Aqua binding (2026-10-03).** `open_target(target)` handles
explicit `http(s)` URLs, existing files/folders (including `~` paths), and installed app
names through one LLM tool. App names retain the verified foreground-activation path;
files, folders, and URLs use `/usr/bin/open` safely as argument lists. The regenerated
and loaded `com.maximus.assistant` LaunchAgent now has
`LimitLoadToSessionType = Aqua`, confirmed by `plutil`, so background daemon commands run
inside the active macOS GUI session.

**Phase 9 — Hybrid Text/Voice Daemon.** `utils/ipc.py` provides a user-only Unix domain
socket at `/tmp/maximus.sock`; the voice daemon starts it even when Whisper cannot load.
`scripts/text_mode.py` sends one command and prints its reply (or opens an interactive
client). IPC requests flow through the existing assistant/tool loop with `source="text"`,
which guarantees no `utils/tts.py` callback is created. Hard mute now speaks
**"Microphone completely disabled, Boss."**, unloads the LLM, and stops only the
microphone listener; the daemon and text socket remain available. Sending the text-only
command **`enable microphone`** restarts the stopped listener in `STANDBY`.

Verified (2026-10-03): `python3 -m tests.test_text_ipc` validates a socket request,
response, permissions, and cleanup; `tests/test_voice_loop.py` checks that IPC-style text
does not invoke TTS and that hard mute stops the listener without exiting.

**Phase 8 — Persistent Memory Bank.** `memory/memory_manager.py` owns a separate
SQLite fact store at `data/memory_bank.db`; it does not mingle durable preferences with
the rolling conversation log in `data/maximus_memory.db`. Facts are unique by
`(category, key)`, so a new value updates the old one. The LLM has `remember_fact` and
`recall_facts` tools in `utils/tools.py`, receives a small lexical retrieval result as
system context for each request, and is explicitly directed in `models/llm.py` to retain
stable, useful facts proactively. It must not retain secrets such as passwords or access
tokens unless the Boss explicitly directs it to. `tests/test_memory_bank.py` verifies
database creation, upsert behavior, retrieval, and empty-bank behavior.

Verified (2026-10-03): `python3 -m tests.test_memory_bank` passes. The existing Phase
7.2 checks remain in `tests/test_triggers.py` and `tests/test_voice_loop.py`.

**Phase 7.2 is complete: hard mute is now microphone-only, sleep cues are spoken, and
the sleep/mute keyword lists are expanded.**

Hard mute is no longer an exception to the Phase 6.6 immortal daemon. It stops audio
capture while preserving the daemon for text control. Ordinary sleep still only drops
to `STANDBY`.

**1. Hard mute (`MUTE_PHRASES` → `hard_mute()`).** Fuzzy list: `mute microphone`,
`stop listening completely`, `kill microphone`, `maximus mute`, `go deaf maximus`,
`cut the mic`, `disable audio`, `shut down listening`, `total silence maximus`,
`terminate audio`, `turn off microphone`, `maximus go deaf`, `kill audio`.
Works from `ACTIVE` or `STANDBY`, including mid-speech (after echo-first).
Speaks **"Microphone completely disabled, Boss."**, waits for `say` to finish,
unloads the model, and calls `VoiceListener.stop()`. The Python daemon and its text IPC
socket stay alive; type `enable microphone` through the text client to restart capture.

**2. Sleep confirmation + expanded sleep list.** New phrases added to
`DEACTIVATION_PHRASES` (existing ones kept): `go to sleep maximus`,
`take a break maximus`, `rest now maximus`, `enter standby mode`,
`pause operations`, `maximus standby`, `hibernate maximus`,
`take five maximus`, `stand down now`. The spoken cue is now
**"Entering background standby, Boss."** before unload + `STANDBY`. The
wake-word listener stays up. Log line is `[Maximus: standby. … wake-word
listener still active.]`.

**3. Phrase anchors expanded.** `cut the cake` scored 0.78 against `cut the mic`
(both unanchored 3-word lines). `PHRASE_ANCHORS` is now
`maximus|microphone|mic|audio|deaf|listening` — any of those in a trigger
must be heard back. Whisper's `mike` is treated as `mic`.

Verified (2026-10-03):
- `python3 -m tests.test_triggers`: **163/163** (was 110).
- `python3 -m tests.test_voice_loop`: chunker, echo, decide_heard (mute from
  standby and mid-speech), Speaker interrupt, silent text response, and `hard_mute()`
  — spoke the mute cue, unloaded, and stopped its listener without ending the process.
- mypy clean on 18 source files.

### Phase 7.1 — echo loop, barge-in, clause TTS, relaxed persona

Phase 7 shipped speaking replies. Four field bugs showed up as soon as the daemon
actually talked.

**1. Acoustic echo loop.** The Phase 7 filter compared transcripts only against
*queued* text, required a 0.80 window ratio, and **skipped the filter for anything
that looked like a trigger**. Whisper almost never repeats Daniel's line verbatim —
the live log already showed `'GIF stitch strokes Silence'` style hallucinations
from speaker audio. Those share almost no words with the source, so they went to
the LLM, he answered them, the answer came back through the speakers, and the
loop ran away.

Fix: `tts.currently_speaking()` exposes the exact string `say` is reading right
now. `is_echo()` checks that string first (containment, 0.62 window ratio, 40%
word overlap). Echo is applied **before** trigger matching, so a trigger-shaped
pickup of the current line is dropped. And while the mouth is open, leftover
non-echo transcripts are treated as echo too — content cannot tell a hallucination
from a new question, and sending either to the LLM is what caused the loop.

**2. True barge-in.** Genuine user speech that is *not* an echo — `"stop"`,
`"hold on"`, `"that's enough"`, plus the existing sleep phrases — calls
`interrupt_speech()` on the listener thread: `cancel_generation_flag.set()` and
`tts.stop()` in the same breath. `stop()` SIGKILLs the `say` process group
(`os.killpg` then `process.kill()`) and flushes the queue. The worker also polls
the cancel flag every 50 ms, so a forgotten `tts.stop()` still cuts audio.
`"stop"` cancels and stays `ACTIVE`; `"cease operations"` / `"halt maximus"` still
deep-sleep.

**3. TTS buffering.** `SentenceStream` now splits on `,` `:` `;` and newlines as
well as `.` `?` `!`. Long sentences no longer sit in the buffer waiting for a
full stop. Comma-split requires a following letter, so `1,000` and `21.22%` stay
intact.

**4. Relaxed persona.** `PERSONA_PROMPT` no longer demands a title in every
reply. Titles are now `'Boss'`, `'Sire'`, or `'Bro'`, used sparingly.

Verified (2026-10-03):
- `python3 -m tests.test_voice_loop`: chunker, echo (including trigger-shaped
  current-line echoes), decide_heard (hallucination-while-speaking → echo, `stop`
  → barge-in, `cease operations` → deactivate), and Speaker interrupt (queued
  clause never reaches `say` after SIGKILL). `currently_speaking()` returns the
  live string.
- `python3 -m tests.test_triggers`: still **110/110**.
- mypy clean on all **18** source files.

### Phase 7 — Local TTS, privacy, sensitivity, clarification

**1. Local text-to-speech (`utils/tts.py`).** Replies are spoken by the macOS `say`
command with the British `Daniel` voice, on a queue-fed worker thread. `query_ollama`
gained an `on_text` callback, so `SentenceStream` buffers streamed fragments and releases
them one **sentence** at a time — Maximus starts talking while the rest is still being
generated. Measured: first sentence at **+17.8 s**, generation finished at **+24.5 s**, so
he began speaking **6.6 s before the reply existed**, in 3 sentences.

**2. Interruption override.** `deep_sleep()` calls `tts.stop()`, which empties the queue
and kills the running `say` process. Measured at **0.004 s**, and `on_deactivate()`
returned in **0.09 s** mid-reply. Queued-but-unspoken sentences are discarded via a
generation counter, so an abandoned reply never finishes talking after the
acknowledgement. `_ReplyVoice.feed()` also re-checks `cancel_generation_flag`.

**3. Privacy log patch.** Nothing the user says is printed in either mode. Under launchd
stdout is appended to `logs/maximus_daemon.log`, so a transcript there would be a
permanent record of the room. Removed `print(f"You (voice) > {text}")` and the
`[heard: …]`/`[typed: …]` echoes; near-miss diagnostics now report a score only
(`(standby, no wake phrase; best score 0.50)`). `LOG_CONVERSATION = not DAEMON_MODE`
additionally withholds *reply* text in daemon mode, where Maximus speaks it instead.
**Caveat kept on purpose:** `data/maximus_memory.db` still stores both sides — that is the
Phase 2 memory layer, and conversational recall depends on it.

**4. Wake-word threshold 0.72 → 0.65**, with a new precision gate so nothing regressed.

**5. Clarification prompt (`CLARIFICATION_PROMPT` in `models/llm.py`).** Verified live:
"Play Bohemian Rhapsody." → *"Would you like me to play that on Spotify, YouTube, or
YouTube Music, Sire?"*; "Open my email." → asks which client; while "What is my CPU and
RAM usage?" and "Open a new tab in Safari." were acted on immediately without nagging.

### Two findings worth recording

**The threshold was never the reason secondary wake phrases felt unreliable.** Measured
before changing anything: `wake up maximus`, `listen in maximus`, `arouse maximus`,
`eyes open maximus`, `maximus to my side`, `maximus report for duty` and
`at attention maximus` all already scored **1.000** — identical to `maximus online`. What
actually loses them in the field is Whisper mangling the audio (the field log held
`'Silent Nath knowledge'` and `'GIF stitch strokes Silence'`, which no threshold would
rescue). The real lever is a larger Whisper model; see Next Immediate Step.

**Lowering the threshold alone would have introduced a false positive.** A sweep over the
110-case corpus: clean down to 0.68, but at 0.65 and below `"what does maximus mean in
latin"` falsely **activated** by matching `listen in maximus` (it covers two of three
phrase words). Fixed properly rather than by backing off: `_precision()` +
`MIN_PRECISION_GATE = 0.5` demotes a partly-present phrase that accounts for little of
what was actually said. Coverage asks "how much of the trigger is here?"; precision asks
"how much of what was said is the trigger?" A command is mostly trigger
(`down maximus` → precision 1.0); a sentence that merely mentions Maximus is mostly other
words (precision 0.33). Corpus is **110/110 at both 0.65 and 0.60**.

### Echo suppression — needed, and a deliberate trade-off

TTS created a new failure mode the spec didn't cover: the microphone hears the speakers,
so a reply like *"Shall I shut down, Maximus?"* would fuzzy-match a deactivation phrase and
put him to sleep — made likelier by the lower threshold. Muting the microphone while
speaking was rejected because it would also block spoken interruptions, which Phase 7
explicitly requires. Instead `tts.recently_spoken()` keeps a 20 s memory of what he said
and `is_echo()` compares transcripts against same-length word windows of it (reusing
`_best_window_ratio`), so partial pickups are caught too.

**Echo suppression never applies to a trigger phrase.** Testing showed the honest
ambiguity: when he says "shut down Maximus" and the mic hears "shut down maximus", content
alone cannot tell his voice from the user talking over him. Suppressing it would swallow
genuine interruptions *and* the user's retries for as long as the echo is remembered,
leaving no spoken way to stop him. An unwanted nap costs one wake phrase, so triggers
always win. Verified: his own sentence and a partial pickup are both discarded, while
`shut down maximus` and `halt maximus` still deactivate. Also verified the fixed
announcements ("At your service, Sire.", "Going into deep sleep, Boss.") are not
themselves triggers, so he cannot wake or sleep himself with them.

Verified (2026-10-03):
- mypy clean on all **17** source files; trigger corpus **110/110** at the new threshold.
- `Speaker` plumbing against a fake `say`: queue order correct, `stop()` killed the child
  in 0.004 s and dropped 2 queued sentences unspoken, speech resumed afterwards, and a
  disabled speaker stays silent.
- `SentenceStream` released whole sentences from deliberately awkward fragments
  (`'Right '`, `'away'`, `', Sire'`, `'. The CPU '`) and flushed unterminated trailing text.
- `speakable()` strips markdown, emoji, and code ticks; pure punctuation becomes `''`.
- **Daemon-mode privacy proof:** drove a session with the string "my bank password is
  hunter2 and I live at 14 Elm Street" as the transcript and grepped the entire daemon
  stdout — no user speech and no reply text present.
- Daemon restarted (`launchctl kickstart -k`, run 4, PID 14963) and is live on v0.8 with
  `[Voice output on (Daniel).]` and `[Quiet logs: …]`.

**Audible output under launchd: confirmed in the field, not by a test.** Rather than play
audio at 94% volume at 3 a.m., this was left open — and the live daemon (run 4, PID 14963)
settled it minutes later. Its log contains `[voice] (ignoring own voice from the
speakers)` twice. That line can only appear if the microphone transcribed text closely
matching something `speak()` was called with, which means sound physically left the
speakers and came back in. So `say` does reach an audio device under launchd, and the echo
filter is doing its job in production.

The same session also shows the interruption path working live: a user row at 03:04:18
with **no assistant row after it**, followed by `[Maximus: deep sleep. Model unloaded…]` —
a reply cancelled mid-generation by a spoken quit phrase, with the partial answer
correctly discarded rather than saved.

### Phase 6.6 — immortal daemon + `open_new_tab`

Two targeted fixes on top of Phase 6.5.

**1. Immortal daemon — no voice command can end the process.** A quit phrase now triggers
`deep_sleep()` in `app/main.py`: it cancels any in-flight generation, drains the queued
speech, prints **"Going into deep sleep, Boss."**, unloads the ~9 GB model, and returns to
`STANDBY`. The process survives, so `launchd` keeps listening for a wake phrase. The only
surviving `os._exit(0)` is in `shut_down()`, reachable **only** from the interactive idle
timer (Phase 5.5 behaviour, deliberately preserved); in daemon mode `MAXIMUS_DAEMON=1`
routes the idle timer to `idle_release()` instead. `voice/stt.py` never contained an
`os._exit`, so no change was needed there.

**2. `open_new_tab(browser="Google Chrome")`** in `utils/mac_automation.py`, registered in
`utils/tools.py` (now **8 tools**). It scripts the browser natively (`make new tab`),
falls back to `make new window`, and only then to activate + Command-T.

Verified (2026-10-03):
- mypy clean on all 16 source files; trigger corpus still **110/110**.
- Full deep-sleep cycle with `os._exit` stubbed to record calls: wake → ask (model loads)
  → quit phrase → **`os._exit` calls `[]`**, `state=standby`, `ollama ps` empty, process
  alive → wake again → ask **succeeded** (proving the cancel flag is cleared) → quit
  phrase mid-generation → `GenerationCancelled`, unloaded, still alive → woke a third
  time and replied. No exit at any point.
- Daemon-mode idle watcher with compressed timers: **zero** calls to `shut_down` or
  `os._exit`; unloaded and went to standby.
- Text mode: `halt maximus` deep-slept, the next two lines were answered with the wake
  reminder, `initialize maximus` woke him, and only `exit` ended the REPL.
- `open_new_tab` over 7 cases: default and explicit Chrome both opened tabs (5 → 8, then
  cleaned back to 5); Safari verified both not-running (launched) and running (2 tabs);
  unsupported browser, AppleScript-injection attempt, wrong argument type, and invalid
  JSON all returned clean error strings; empty string fell back to the default.
- **Why native-first:** an exit-code test showed Accessibility is now granted and
  Command-T returned 0 — but opened a tab in the *editor*, not Chrome, because the
  keystroke goes to the frontmost app. Hence scripting the browser directly.

**Field evidence from the live daemon.** `data/maximus_memory.db` shows the user actually
used it by voice: "Wake up Maximus." activated it and "Open Google Chrome." worked. It
also recorded `Open a new tab in Google Chrome.` → *"I cannot directly control browser
actions…"*, which is exactly the gap `open_new_tab` closes. The same log showed ~10 junk
transcripts (`!`, `Agh!`) each earning a full LLM reply, so `is_meaningful()` in
`voice/stt.py` (`MIN_CONTENT_LENGTH = 3`, must contain a letter) now drops them while
`ACTIVE`; `yes`, `stop`, and `play` still pass. Trigger matching still sees every
transcript. The daemon was restarted (`launchctl kickstart -k`) onto this code and is
listening as of this update.

### Phase 6.5 — macOS LaunchAgent auto-start daemon

Maximus can now run in voice mode at login with no terminal open, installed with
`./scripts/install_autostart.sh` and removed with `./scripts/uninstall_autostart.sh`.
**The agent is currently installed and running on this Mac.**

Verified (2026-10-03):
- `bash -n` clean on all three scripts; mypy clean on all 16 source files; trigger corpus
  still 110/110.
- Install → the plist passed `plutil -lint`, `launchctl load -w` succeeded, and
  `launchctl list` showed a live PID. The daemon log shows the wrapper detecting Ollama,
  loading Whisper, and reaching `[voice] Listening (noise gate 166)`.
- **The microphone works under launchd** — the noise gate calibrated from live input with
  no permission error, and a near-miss ("Stay Maximus", score 0.50) was correctly ignored.
- `KeepAlive` semantics tested both ways: `launchctl kill SIGTERM` (non-zero exit) **did**
  respawn Maximus (2 wrapper starts in the log), while an isolated throwaway agent with
  the identical `KeepAlive` dict running `/usr/bin/true` exited 0 and was **not**
  respawned over 15 s. So crashes recover and deliberate shutdowns stick.
- Daemon-mode idle: with compressed timers, `idle_release()` unloaded the 9.1 GB model
  (`ollama ps` empty), set `STANDBY`, and did **not** exit; it releases exactly once per
  idle stretch and re-arms after new activity.
- Uninstall → agent unloaded, plist deleted, no leftover process.

### Phase 6 (voice recognition) — verified earlier

Maximus runs in two modes. `python3 -m app.main` is the text REPL (standard library
only). `.venv/bin/python -m app.main --voice` listens on the microphone, transcribes
locally with MLX-Whisper, and moves between `STANDBY` and `ACTIVE` on fuzzy-matched
spoken phrases. Deactivation phrases cancel any in-flight generation, flush the ~9 GB
model out of unified memory, and exit. `query_ollama` streams so cancellation is
honoured between chunks. *(Superseded by Phase 6.6: deactivation now deep-sleeps instead
of exiting. The verification below was accurate for the code at the time.)*
- mypy clean on all 16 source files; no linter errors.
- `python3 -m tests.test_triggers`: **110/110** cases — 30 clipped/misheard activations,
  31 deactivations, 20 near-miss negatives, plus every listed phrase matching itself.
- Real audio through `VoiceListener._handle_utterance()` (clips synthesized with `say`,
  converted with `afconvert`): 8/8 correct dispatches, including Whisper's own output
  `'Maximus flush RAM.'` and `"That's enough Maximus."`. A clip truncated to 1.05 s
  transcribed as **`'Maximus on life.'`** and still activated — the fuzzy path working on
  genuinely mangled audio. Truncating to 0.85 s yields just `'Maximus'`, which correctly
  does **not** trigger.
- Live microphone: voice mode booted, calibrated a noise gate, and stayed in `STANDBY`
  through ~10 noise-induced hallucinated transcripts (all scored 0.00) — zero false
  activations. After adding the no-speech filter, a second 20 s run logged 0 noise lines.
- Streaming: persona verified live ("Right away, Sire; I am Maximus..."); tools still
  work through the streamed path (`open_app` opened Calculator).
- Cancellation: with the model warm, `request_cancellation()` stopped a long generation in
  **0.05 s** and confirmed the stream was idle. End-to-end mid-generation deactivation
  raised `GenerationCancelled`, switched to `STANDBY`, left **no** assistant row in SQLite
  (partial reply discarded), unloaded the model (`ollama ps` empty), and exited 0.
- Typed `stand down maximus` in text mode: printed "Standing down, Boss", unloaded, exited
  0, and the queued line after it never ran.
- Text mode still runs on the system Python with `pyaudio` absent (lazy audio imports).

Environment: `mlx-whisper` 0.4.3, `mlx` 0.32.3, `pyaudio` 0.2.14, numpy 2.5.3, scipy
1.18.1 in `Maximus/.venv` (~1.2 GB, pulls in torch). `brew install portaudio` done.
Microphone permission is granted. Homebrew 7.0.7; `mas` still absent; Accessibility still
not granted.

Known caveats:
- The daemon listens continuously whenever the user is logged in. Uninstall to stop it.
- ~~A voice "stand down" under the daemon exits for good.~~ **Fixed in Phase 6.6:** quit
  phrases deep-sleep, and a wake phrase brings him back with no terminal needed.
- **Phase 9:** hard mute (`maximus mute`, `kill microphone`, …) stops only microphone
  capture. Its `/tmp/maximus.sock` text endpoint remains available, and `enable
  microphone` restarts capture. Sleep phrases still only stand by.
- Whisper hallucinates repetitive text from room noise. Mitigated by an energy gate, a
  `no_speech_prob > 0.6` filter, and `collapse_repeats()`; none of it ever false-triggered,
  but very noisy rooms will still transcribe junk.
- Cancellation is checked per streamed chunk, so if the model is still loading it only
  takes effect when the first chunk arrives (~8 s cold). Instant once tokens flow.
- `os._exit(0)` skips stdout flushing, so shutdown prints use `flush=True`. Output from
  other threads can still be lost at exit.
- Voice mode prints but does not speak replies; TTS is not implemented.
- Accessibility is not granted, so `close_app_or_window(mode="window")` only works on
  AppleScript-aware apps. `System Events` can **hang** on a pending TCC prompt, so
  `_osascript` times out after 10 s (returncode 124) with a permission hint.
- Media keys need Accessibility too and can't be verified, so they report success either
  way; `play`/`pause` both toggle in media-key mode.
- The model sometimes misreads `pmset` battery text (e.g. says "charging" for
  "AC attached; not charging").

## Architecture Changes

### Phase 32 and Whole-Product Audit: room echo calibration and audit repairs (2026-12-05)

- `voice/echo.py`: fixed acceptance `CRITERIA`, bounded calibration parameters bound to the measured speaker and
  microphone route, `current_route()` and a read-only `load_calibration(route)`; `ReferenceRenderer` applies a stored
  calibration only while the route still matches. `voice/room_calibration.py` (new) is the foreground
  `run [--save]` / `status` command; `app/desktop_calibration.py` (new) starts it as one child from the
  **Calibrate Room Echo…** menu item in `app/desktop.py`. `app/main.start_voice` only reads a stored calibration and
  passes it to `utils.tts.enable_playback_reference(calibration, route_probe=...)`. The app's Info.plist gains a
  microphone usage description (asked only when calibration starts).
- `models/llm.py`: `REQUEST_TIMEOUT` (15 s) is the longest silence once a reply streams, `FIRST_TOKEN_TIMEOUT`
  (90 s) bounds loading plus prompt evaluation, `GENERATION_TIMEOUT` (150 s) bounds one generation and the
  `GENERATION_DEADLINE` context variable (set by `core/assistant.py`, `TURN_SECONDS` = 240) bounds all generations
  of a turn; a timeout raises `GenerationTimeout` and the turn answers `GENERATION_TIMEOUT_REPLY`.
  `utils/network.open_url` / `run_http` take a `ceiling` (default the 15 s HTTP budget) and raise `BudgetExceeded`.
- `utils/ipc.CHAT_RESPONSE_TIMEOUT` (300 s) is the reply budget for session chats, plain `scripts/text_mode.py`
  lines and `app/web_ui` confirmations; other IPC keeps 15 s.
- `core/events.fit_text` trims text to the escaped-byte event budget; `utils/ipc` and `utils/tools` guard the
  confirmation emits so an executed action always returns its receipt.
- `utils/mac_automation`: `RUNNABLE_SUFFIXES` and `_runnable_file`; `open_target` refuses runnable files.
- `app/web_ui.confirm_action` returns 503 on daemon errors; `ui/static/actions.js` disables Confirm while the action
  runs and reports failures without inviting a repeat.
- `core/graph_writer.AsyncGraphWriter.failed`; `memory/graph_context.MemoryManager.live_writer()` replaces a failed
  writer (used by evidence writes, `core/watchlist`, `core/data_envelope`). `core/graph_memory.GraphMemory.search`
  caches each queued record's embedding.
- `utils/memory`: count-only log lines for `delete_session` and `prune_old_sessions` (`maximus.memory` logger).
- `utils/tts.Speaker` (after the first physical room run): when a playback reference exists it runs
  `say --interactive=bold` on a pseudo-terminal and sets `reference.start_ns` at the first `SPEECH_STARTED`
  highlight, not at process launch; `voice/room_calibration` skips echo statistics for a reference that never
  started.
- Tests: `tests/script_checks.py` with `load_tests` hooks in four script-style modules; `tests/test_product_audit.py`
  (21); `tests/test_phase32_room_echo.py` (63) with `tests/room_simulation.py` (which also models `say`'s launch gap).

### Phase 31: Ollama Abort Measurement and Power-Aware Native HUD Telemetry (2026-12-05)

- `models/llm.py`: the stream loop re-checks cancellation after each chunk is parsed and before its text,
  tool calls or content are used, so a cancel that lands mid-chunk never reaches `on_text` or the reply; a
  chunk cut in half by the cancel's socket shutdown raises `GenerationCancelled`, not a malformed-stream
  `OllamaError`; `query_ollama` re-checks after the HTTP worker returns, so a completion that races a cancel is
  never delivered with its tool calls; `_ChatConnection.connect` bounds the TCP connect to `CONNECT_TIMEOUT`
  (2 s) and restores the request's read timeout, so a stalled connect cannot hold a worker for the full 15 s
  budget. Per-request (`cancel_request`) and epoch (`request_cancellation`) semantics, admission leases and
  socket registration are unchanged.
- `models/runtime.py`: `OLLAMA_ORIGIN` (loopback, default `http://127.0.0.1:11434`) is the one place the
  inventory endpoint is built, so a benchmark-owned server can be targeted consistently.
- `ui/static/hud.js`: bounded frame telemetry (`window.__MAXIMUS_HUD_TELEMETRY__.snapshot()` / `reset()`):
  per-stage callbacks, draws, deliberate skips, opportunities missed against 60 Hz, callbacks later than
  25 ms and 50 ms, fallback draws, draw CPU sum/max, fixed-bin interval and CPU histograms and a 512-entry
  ring of draw timestamps; `__MAXIMUS_HUD_METRICS__.callback_fps`. The frame path only stores into
  preallocated typed arrays; scheduling, idle 30 FPS, hidden-window, reduced-motion, fallback and LOD
  behavior are unchanged.
- `scripts/benchmark_live_pack.py`: `LocalServer` and `local_server(temp, mode=auto|shared|owned)`. `owned`
  starts an isolated `ollama serve` on its own loopback port (11435-11460) with its own log, redirects this
  process's endpoints to it, refuses to start while the shared server holds a loaded model or free memory is
  below 35 % (swap above 8 GiB), and stops only the process group it started. `auto` keeps the previous
  behavior for the live pack (the swarm client is bound to 11434).
- `tests/probe_support.py` (new): nearest-rank percentile and summaries with denominators, an incremental
  Ollama log parser that keeps only events (never line text), trial attribution of handler and runner
  events, read-only power and memory readers, the fixed `HUD_CRITERIA`, `stage_failures`, `classify_hud`
  (four verdicts) and `window_validity`.
- `tests/check_native_barge_in.py` (rewritten): owned or shared server, warm-up and measured trials,
  direct instrumented events (socket shutdown, admission release, playback flush, kqueue exit of the
  file-only `say`, cancelled future), owned-log handler exit and runner slot release with attribution
  status, the immediate follow-up and an idle control; JSON with kinds, sources and denominators.
- `tests/check_native_hud_cadence.py` (rewritten): six windows (five active stages plus idle), probe and HUD
  callback counts, HUD draws, draw intervals, CPU, a native `CADisplayLink`, power source, Low Power Mode,
  display capability, visibility and occlusion sampled throughout, invalid windows retried, asset hashes,
  `--assets` to test the installed bundle's files, `--live-pack`, verdict and exit status.
- Tests: `tests/test_phase31_interruption.py` (32) and `tests/check_hud_cadence.js` (simulated 30/60/120 Hz).

### Phase 30: Multi-Pack Counterfactual Stress Testing and Executive Report Export (2026-12-04)

- `core/stress.py` (new, daemon-only): the request contract (`normalize_request`, version 1, allowlisted
  `add`/`set`/`scale`/`percent_change` with units, reserved `ratio`/`percent`, stable error codes, limits),
  `apply_changes` and `scenario_rows`, `comparison_identity` (every material assumption and label),
  `brief` (carries no shock id or label, so a no-op shock's brief equals the baseline's),
  `branch_provenance` (`hypothetical: true`), `branch_vector`/`branch_summary`, `make_cell`,
  `incompatibilities`, `disagreement`, `build_comparison` (the immutable document; no timings, job ids or
  paths) and `cell_detail` (bounded to 64 personas).
- `core/pipeline.py`: `ConversationalPipeline.compare` and `_compare_pack` run packs and branches one at a
  time through the existing bounded background path, freeze credibility scores and reliability
  multipliers per pack read-only at the cutoff (`_frozen_for`; never in Incognito), choose one ballot source
  per pack (`live_model`, `recorded`, `injected_worker`, `deterministic_reference`, with the downgrade
  recorded), honour cancellation between and during branches, and write branch traces only to a separate
  ledger (`data/stress_replay.db`, `:memory:` in Incognito).
- `core/swarm.py`: `run_pack(..., stream_id=None)` separates scenario identity (`branch_id`) from the
  random stream; without `stream_id` every seed and replay id is unchanged. `core/swarm_baseline.py`:
  `reference_report(..., signal=, seed=)`.
- `core/credibility.py`: `eligibility` refuses a hypothetical trace with code `hypothetical`.
  `core/outcomes.py`: an identical duplicate resolution now reports the stored acceptance time (Phase 29
  defect).
- `core/swarm_jobs.py`: comparison jobs (`submit_comparison`, `comparison`, `discard`, one-hour TTL,
  five minutes in Incognito, progress `branches_done/branches_total/pack`) and `handle_stress` (submit,
  status, result, cell, cancel, export; ownership from the job's stored session and privacy). `utils/ipc.py`:
  `stress_*` dispatch with 403/404/409/422 mapping.
- `app/web_ui.py` (no `core` import): `POST /api/stress/comparisons`, `GET .../{id}`, `.../{id}/result`,
  `.../{id}/cells/{pack}/{scenario}`, `DELETE .../{id}` and `POST .../{id}/export` (403 for Incognito before
  any daemon call). `ui/static/stress.js`, `ui/templates/chat.html`, `ui/static/chat.css`: the **Stress Test**
  drawer. `app/desktop.py` self-test and `tests/check_e2e_deployed.py` check `static/stress.js`.
- `utils/export.py`: `_stress_document` (kind `stress_comparison`) reuses the existing renderers; publishing
  is now safe under concurrent identical requests.
- Tests: `tests/test_stress.py` (52, including the duplicate-timestamp regression), `tests/test_stress_browser.js`,
  `tests/test_desktop.py` (+1). `tests/isolation.py` and `tests/isolation_site/` redirect production default
  roots (reports, exports, graph, chat DB) to temporary equivalents and refuse any SQLite open under the real
  `data/`; nine existing modules install it.

### Phase 29: Leakage-Safe Credibility Evolution and Regime Diagnostics (2026-12-04)

- `core/credibility.py` (rewritten around two separate scales): `credibility()` (0.5 neutral, backtest and
  evaluation `agent_evidence` only) and `live_multipliers()` / `reliability_table()` / `multiplier_for()`
  (0.5 to 1.5, 1.0 neutral, `live_evidence` only), the constants (`HALF_LIFE_DAYS=90`,
  `PRIOR_STRENGTH=10`, `REGIME_STRENGTH=5`, `WINDOW_HALF_LIVES=8`, `MAX_EVIDENCE_ROWS=100_000`),
  `derive_regime`, `normalize_forecast`, `forecast_line`, `target_truth`, `normalize_outcome`,
  `eligibility`, `score_ballots`, `prepare_resolution`, `ReadOnlyCredibility` (URI `mode=ro`,
  `query_only`, never creates a file) and `CredibilityStore.record_resolution` (one `BEGIN IMMEDIATE`
  transaction for the resolution and every persona's evidence; additive migration; a foreign
  database is refused untouched). Indexes `(pack, accepted)` and `(pack, persona, accepted)`.
- `core/outcomes.py` (new, daemon-only): `resolve_outcome` (validates everything before the first
  writable open), `personas`, `persona`, `replay_status` and `handle_credibility` (the IPC boundary;
  private sessions answered first; 404 unknown, 422 invalid). `scripts/resolve_outcome.py` (new CLI).
- `core/pipeline.py`: `_frozen_inputs` reads the multipliers through the read-only store at the
  decision's cutoff and writes the target, regime, decision time and multiplier basis into the
  hash-protected provenance; the briefing gets the forecast line. `core/data_envelope.py`: optional
  `forecast` (refused for Incognito or no pack). `core/swarm_jobs.py`, `core/swarm.py`,
  `core/swarm_baseline.py`, `core/backtest.py` (`consensus(..., multipliers)` validated separately
  from the weights, which are still capped at 1.0), `core/live_replay.py` (`open_readonly`,
  `canonical_trace`, comparison observations are never scored).
- `core/watchlist.py`: optional `horizon_seconds` column (migrated with `ALTER TABLE`), `forecast_for`,
  briefing `reliability` and `forecast` fields. `utils/ipc.py`: `credibility_personas`,
  `credibility_persona` and `credibility_replay` operations.
- `app/web_ui.py` (no `core` import): `ForecastInput`, `WatchInput.horizon_seconds`, chat rejects
  `forecast` (422) and the job route refuses it in Incognito, and the three read-only
  `/api/credibility/*` routes. `ui/static/reliability.js` (new), `ui/templates/chat.html`,
  `ui/static/chat.css`, `ui/static/watchlist.js`: the **Persona Reliability** drawer and the
  briefing's "Inspect reliability" button. `app/desktop.py` self-test checks `static/reliability.js`.
- Tests: `tests/test_credibility_live.py` (72), `tests/test_reliability_browser.js`,
  `tests/test_watchlist.py` (+8), `tests/test_backtest.py` (+1), `tests/test_desktop.py` (+1),
  live-evidence sentinels in `tests/test_evaluation.py` and `tests/test_real_benchmark.py`, and
  `tests/check_e2e_deployed.py`.

### Phase 28: Provenance-Aware Watchlists and Threshold-Triggered Briefings (2026-12-04)

- `core/watchlist.py` (new, daemon-only): `WatchStore` (SQLite WAL at `data/watchlist.db`, created
  lazily at the first approval; tables `watches`, `observations`, `triggers`),
  `WatchlistEngine` (deterministic `tick()` with injected clock, writer, jobs, foreground and
  memory predicates), `WatchlistScheduler` (one daemon thread, 30 s poll, prompt `stop()`),
  `parse_feed`/`read_feed_bytes` (regular local files only, `O_NOFOLLOW|O_NONBLOCK`, parent-realpath
  check, 1 MiB / 5,000 rows), `build_briefing` and `handle_watch` (the IPC boundary; Incognito
  answered before any store or feed access). Graph writes use `AsyncGraphWriter` with stable
  `watch:<id>:<observed>` identities, `scope: watchlist` (operational retrieval reads only
  `scope: swarm`), then a confirmed flush before the cursor transaction.
- `core/swarm_jobs.py`: `submit(..., persist=False, on_done=...)`; non-persistent jobs skip
  `add_message`, emit no chat-facing `swarm_job` events and report completion to the callback once
  the state is final. `core/hardware.py`: `MemoryBudget.foreground_busy()`. `core/pipeline.py`:
  `foreground_busy()` (inline simulation slot held).
- `utils/ipc.py`: `watch_*` operations dispatched to `handle_watch` (403 private, 404 unknown or
  foreign, 422 validation). `app/main.py`: the scheduler starts after the IPC server in both the
  silent daemon and voice mode and stops before the job pool drains.
- `app/web_ui.py` (no `core` import): `POST/GET /api/watches`, `PATCH/DELETE /api/watches/{id}`,
  SSE `GET /api/sessions/{id}/watchlist` through the existing `_telemetry_stream` (which now also
  advances the cursor for `watch_events`); strict models (`extra='forbid'`, `approved` must be a
  real boolean, finite rule values); Incognito is refused before any lookup; a global
  `RequestValidationError` handler returns location and message only.
- `ui/static/watchlist.js`, `ui/templates/chat.html`, `ui/static/chat.css`, `ui/static/chat.js`:
  the **Watchlist & Briefings** drawer (approval form with exact file and rule preview, watch list
  with distinguishable states, briefing cards, header badge, text-only rendering). `selectSession`
  now dispatches `maximus-session`. `app/desktop.py` self-test checks `static/watchlist.js`.
- Tests: `tests/test_watchlist.py` (56), `tests/test_watchlist_browser.js`, additions to
  `tests/test_desktop.py` and `tests/check_e2e_deployed.py`.

### Phase 27: Real-Dataset Benchmark CLI and HUD Reliability Drawer (2026-12-04)

- `scripts/run_real_benchmark.py` (new, argparse): takes a local `.csv`/`.json` path, `--pack`, `--task`
  and an explicit integer `--seed`; `--output-dir` defaults to the repository's `data/reports/`
  resolved from the script location. It validates the evaluator schema in memory (increasing
  timestamps, outcome after decision, split/embargo/fold capacity, no sorting or dropping),
  evaluates exactly the pack's 256 personas through `core/evaluation.py` using a per-run
  `TemporaryDirectory` copy and disposable ledgers, and prints a compact summary. Exit 2 means
  invalid input or arguments, 1 means evaluation failure.
- `utils/evaluation_reports.py` (new, stdlib only): read-only discovery of
  `data/reports/evaluation-<sha256>/report.json` through a pinned directory fd, `O_NOFOLLOW`
  and regular-file checks, content-hash verification, and bounded sizes (4 MiB per report, 4,096
  scanned entries, 200 listed reports, 64 MiB per listing). Failures are a generic
  `ReportNotFound`. It lives in `utils/` because the signed desktop bundle excludes `core`.
- `app/web_ui.py`: `GET /api/evaluation/reports` and `/{report_id}` (sync routes, existing
  token/loopback/Origin middleware, `no-store`); Incognito returns `[]` before any report
  access. `app/desktop.py`: `configure_runtime()` sets the reports root for the frozen app and
  `self_test()` verifies and reports it.
- `core/ingestion.py`: `DataIngestionEngine.parse()` validates in-memory content with the same schema as
  `load()` (which now delegates to it) and an optional `require_order` that rejects non-increasing
  timestamps instead of sorting. `core/evaluation.py`: optional `source_label` for the unhashed
  `runtime.json`. `core/backtest.py`: `publish_report_directory()` converges on an identical
  report if a concurrent run publishes first. Report bytes and hashes are unchanged.
- `utils/sandbox.py`: a live worker whose memory sample fails is retried for 5 consecutive samples
  before `monitor_unavailable` (fixes the flake above; fail-closed behavior kept).
- `ui/templates/chat.html`, `ui/static/replay.js`, `ui/static/chat.css`, `ui/static/chat.js`: the
  collapsed **Calibration & Reliability** drawer inside MULTIVERSE MONITOR (text-only rendering, no CDN,
  keyboard operable, generation-guarded and abortable fetches, exact disclaimer with every
  report). `updateMode()` now dispatches a `maximus-mode` event so the drawer clears and cancels at once on
  entering Incognito.
- `tests/test_real_benchmark.py`, `tests/test_calibration_drawer_browser.js`, additions to
  `tests/test_sandbox.py` and `tests/test_desktop.py`.

### Phase 26: Held-Out Evaluation & Confidence Calibration (2026-12-03)

- `core/evaluation.py` (new, stdlib only): `load_dataset()` builds a frozen `DatasetManifest`
  (raw-byte SHA-256, rows, columns, mode, first/last decision, 16-hex `dataset_version`)
  through the unchanged `DataIngestionEngine.load()`. `split()` and `validate_windows()`
  produce chronological expanding folds with purge and embargo, at least 20 labeled rows
  per window, and no shuffling. Histogram-binning (classification) and split-conformal
  (regression) maps are fitted on calibration ticks only. Persistence and calibration
  mean/majority baselines use strictly earlier outcomes. Null skill is reported for zero
  baselines. The report payload is deterministic and hashed; timings go in a separate
  `runtime.json`. The module also provides the CLI.
- `core/backtest.py`: `publish_report_directory()` factors out `write_report`'s atomic,
  verify-before-reuse directory publication. `markdown_cell()` exposes the existing
  Markdown escaping. Replay behavior, report bytes, limits and `MAX_REPORT_BYTES` are
  unchanged; `consensus()` is untouched.
- `utils/export.py`: `_evaluation_document()` renders held-out metrics, baseline skill,
  reliability or conformal coverage tables, folds and provenance using the existing
  validators and escaping.
- `tests/test_evaluation.py` and `tests/fixtures/evaluation_synthetic_{regression.csv,classification.json}`:
  manifest versioning, leakage/embargo/minimum-row rules, walk-forward folds, calibration
  and conformal properties, null skill, point-in-time baselines, determinism, credibility
  isolation, CLI errors and output, Markdown scope, export rendering and 256-agent peak RSS.
- No change to live chat, the HUD, `core/pipeline.py`, model defaults, swarm concurrency or
  the sandbox.

### Cross-phase acceptance and runtime fixes (2026-11-15)

- `tests/test_e2e_full_audit.py` connects native speech, IPC, both memory stores, the
  sandbox, graph, replay, industry packs and exports. `tests/check_e2e_deployed.py` and
  `tests/check_audit_live_hud.js` verify the configured model and the installed services.
  The browser and socket tests accept project-local temporary directories.
- `core/ingestion.py` adds bounded on-demand finance and weather observations with
  separate observed and received times. `LocalGraphMemory.traverse()` reads directed
  multi-hop relationships from one point-in-time SQLite snapshot, including tombstones.
- `utils/ipc.py` accepts validated aggregate swarm counters over the owner-only Unix
  socket. `utils/tts.py` retires an idle speech worker after two seconds and keeps its
  warm-worker retry behavior. `models/local_config.py` supplies the same model selection
  to the daemon and probe from the environment, local `.env` or built-in default.

### Phase 25: Autonomous Self-Optimization & Hyper-Refinement (2026-11-13)

- `core/hardware.py`: bounded native probes, cached public thermal bridge, hysteretic policy and shared admission gate.
- `core/swarm.py`: adaptive default live workers, unchanged custom/replay limits, bounded prompts and metadata-only telemetry.
- `core/graph_memory.py`: automatic `snapshot()/prune()` budgets, temporal summaries/vectors and 32-entry transactional context cache; raw archive preserved.
- `core/backtest.py`: protected graph signals, wide-input projection and explicit omission metadata before sandbox dispatch.
- `ui/static/telemetry.js`, HUD scripts/CSS/template: bounded metrics, 256 reusable particles and a 48-point curve in the existing render lifecycle.
- `tests/test_optimization.py`, `tests/test_optimization_frontend.js` and expanded HUD browser QA. No new package dependencies.

### Phase 24: Commercial Core v1.0 packaging (2026-11-13)

- `core/swarm_packs.py`: bounded (256 KiB) JSON loader for three allowed project-local
  templates, strict schemas, unique IDs, immutable persona snapshots and SHA-256 identity.
  256 explicit definitions per pack, grouped into finance, defense/resilience and supply
  chain roles. `.gitignore` includes only these source templates under private `data/`.
- `core/swarm.py`: additive explicit `load_pack()` and async `run_pack()`. Existing
  scheduler/concurrency/deadline/cancellation behavior remains; tool-free ballots produce
  weighted positions, coverage, ties and honest partial/failed status in RAM. Incognito
  tagging prevents persistent export through the new API. Ordinary chat is unchanged.
- `core/backtest.py`: optional pack mapping into validated `AgentSpec` reference strategies;
  metadata recorded in reports. No role prose, new data access or model inference in replay.
- `utils/export.py`: dict/envelope/JSON inputs; executive summaries, metric tables, role
  assessments, timeline/scenario/credibility views and provenance. Finite-data validation,
  source consistency checks, escaping, Incognito refusal, bounded input/output and atomic
  mode-0600 publication below `data/exports/`. CLI supports Markdown, HTML or both.
- HUD: restrained dark/light design, responsive status strip and separate three-metric
  scenario panel. Compact number formatting and text-only DOM updates preserve CSP;
  no new renderer, animation loop, data endpoint, microphone or chat action.
- `tests/test_export_packs.py` plus `tests/check_export_browser.js`: malformed templates,
  dynamic reload, 256-agent execution, tool denial, timeout/cancellation, replay wiring,
  consensus integrity, safe report rendering, privacy/path guards and atomic failure.

### Phase 23 extension: Nexus Branching, Swarm Evolution and Butterfly HUD (2026-11-13)

- `ReplayEngine.inject_counterfactual()` queues immutable feature/graph interventions at
  zero-based ticks or exact UTC timestamps, including future ticks in an active run.
  Eight independent branches maximum; baseline graph forks isolate prior history and
  speculative observations. Graph savepoints retain successful RAM ticks and undo failures.
- `core/credibility.py`: temporal evidence ledger plus score aggregates. Confidence ×
  credibility consensus uses only outcomes matured by run start and freezes them for the
  run. Classification quality is correctness; regression quality is `1/(1+normalized error)`.
  Score is `(1+quality_sum)/(2+samples)`. Baseline-only evidence is inserted idempotently
  after successful inference, with publication failure rolling back its transaction.
- `core/replay_telemetry.py`: validated bounded metrics, 60-second RAM snapshot, owned
  mode-0600 socket client, 250 ms exchange deadline and graceful disable on failure.
  `utils/ipc.py` handles replay publish/snapshot before any chat dispatch. No new listener.
- `app/web_ui.py`: authenticated `/api/replay` uses the same bounded SSE transport as swarm.
  `ui/static/replay.js` owns one visibility-aware stream; the existing HUD loop renders
  normalized error through ring color/radius and exposes a compact ticker delta.
- Schema-2 Evolution & Accuracy Reports retain baseline metrics/ordered forecasts and add
  frozen weights, persona evolution, Nexus trajectories and baseline prediction deltas.
  Scenario comparisons are historical references only; hypothetical outcomes are unknown.
  `--inject TICK EVENT_JSON` and `--no-telemetry` expose the new CLI behavior.
- No change to swarm scheduling, native sandbox policy, ingestion parsing, saved memory,
  voice, assistant persona or tool dispatch. Existing uncommitted work is preserved.

### Phase 23: Deterministic Backtesting & Replay Engine (2026-11-13)

- `core/ingestion.py`: bounded project-local CSV/JSON feeds, explicit feature allowlist,
  immutable scalar observations, separate targets and strictly later outcome availability,
  canonical UTC microsecond ordering and duplicate-time rejection. Limits are 16 MiB /
  10,000 rows; no network, watchers, source-file writes or full-dataset fitting.
- `core/graph_memory.py`: separate `graph_versions` SQLite table with node/edge versions,
  observed/available times, tombstones and temporal index. Filter availability before
  picking latest versions; late corrections never overwrite historical snapshots.
  SQLite backup freezes a consistent in-memory branch; temporal rewinds only on branches,
  nested savepoints always roll back. No live write lock spans inference. Existing
  non-graph databases are rejected; no conversation/fact schema changes.
- `core/backtest.py`: `ReplayEngine.run()` projects one decision tick at a time; graph
  baseline frozen once, prior outcomes revealed only on maturity, future timestamps
  rejected in selected context, seeds derived from current tick/agent/configured seed.
  It dispatches the existing swarm and validates ordered receipts. Failure/cancellation
  drains all batch tasks, reaps owned children and discards speculative graph writes.
  All predictions are frozen before scoring held-out outcomes. No partial success report.
- `core/replay_agents.py`: fixed reference predictors (last, seeded mean, one-step trend,
  majority and known graph signal), 256 logical agents by default, groups of 16 with two
  sandbox processes active. No live model, arbitrary code, ambient clock or dataset paths
  used by predictors. Same-runtime reproducibility; code/runtime/input hashes in reports.
- `utils/sandbox.py`: optional validated project-local `workspace_root`; replay workspaces
  use `build/replay-workers/`, input remains a RAM pipe. Default Phase 21 behavior stays
  unchanged. Native isolation, memory monitoring, deadlines and tracked reaping persist.
- Reports: private content-addressed directories under `data/reports/`; JSON plus escaped
  Markdown publish atomically. Record all ordered forecasts, actuals, confidence-weighted
  consensus/divergence, participation, coverage, MAE/RMSE/bias or accuracy/Brier/confusion.
  Confidence is configured, not calibrated. 512 ticks, 40 KiB contexts, 16 MiB reports;
  default 10 s/tick and 120 s/run. Availability labels must be truthful at ingestion.
- `tests/test_backtest.py` and `tests/fixtures/backtest_synthetic.json`: synthetic temporal
  leakage/perturbation, graph transactions/rewinds, 256-agent repeatability, scoring,
  report paths, worker failure, deadlines, cancellation and real child-reaping checks.
  26 new cases; 463 total tests and the installation/restart/IPC/native/privacy/HUD gates pass.

### Phase 21: User-Space Sandboxed Agent Execution Mesh (2026-11-12)

- `utils/sandbox.py`: async `SandboxManager.execute_python(code, timeout=10.0,
  max_memory_mb=512)` returns stdout/stderr/exit_code/timed_out plus an error code when
  unsuccessful. Two process slots shared across managers/event loops; 64 KiB code,
  8 KiB per output stream, 32–512 MiB memory, 30 s maximum direct-call timeout. Bounded
  nonblocking pipe I/O keeps input in RAM, including Incognito. The parent checks native
  RSS/physical footprint every 10 ms and fails closed if monitoring is unavailable.
- `utils/_sandbox_runner.py`: copied content-independent bootstrap, `-I -S -B` base
  interpreter, allowlisted environment (including removal of macOS-injected encoding
  state), hard CPU/descriptor/file/core limits and attempted memory rlimits. Seatbelt
  denies host files, writes, network/Unix sockets, process creation/exec, other-process
  signals and Mach services before code evaluation. Only stdlib/workspace/system-library
  reads are permitted. Socket hooks are defense in depth, not a Python security boundary.
  Explicit process-info/sysctl/IOKit/NVRAM denies cover operations that do not inherit
  deny-default; a full-suite failure exposed this and a fake-credential peer regression
  now checks native process-argument reads as well as file/socket/process restrictions.
  Darwin memory rlimits can be rejected or advisory; mandatory external memory sampling
  can overshoot between polls and is not a VM hard cap. Native Seatbelt is deprecated;
  unavailable policy support or failed setup refuses execution without a weaker fallback.
- `utils/processes.py`: additive `kill_and_reap()` kills the owned group, waits, and
  removes reaped registry entries; the existing reaper retains any delayed exit.
- `core/swarm.py`: strict JSON execute_python requests only, four calculations per run,
  unchanged 256 task/two inference limits and six-second total deadline; reserves time
  for structured timeout receipts. Exceptions become receipts without crashing the pool.
  Bounded receipt formatting/aggregation never slices JSON. No saved context or host tools.
- `core/assistant.py`: reconciles receipt exit status/errors and treats generated results
  as untrusted fragment calculations, never evidence of a host action. Host action
  verification, Chrome routing, history/persona and voice cancellation remain unchanged.
- `tests/test_sandbox.py`: 25 real isolation, resource/cleanup and swarm receipt regressions;
  full suite 437 passes, followed by signed installation, restart and Unix/native/HUD checks.
  No model/audio/real chat requests, dependencies, schema changes or new background service.

### Voice process-safety follow-up (2026-11-12)

- `utils/voice_history.py`: safe progress notification contains consumer failures.
- `utils/tts.py`: owned-group cleanup on wait errors and completed leaders; frozen
  failure history, terminal state cleanup and the existing asynchronous child reaper.
- `tests/test_voice_loop.py`: real non-audio child reaping, callback/wait failure and
  exited-leader group regressions. Four additions, 28 voice-loop cases; focused 61 pass.
- README records completed 412-test validation/deployment and the user's explicit
  exceptions for test, installation and service runtime writes; no sudo was used.

### Voice System Upgrade: Deep Male Voice & Loop Prevention Engine (2026-11-11)

Follow-up review adds two worker/capture integration tests for runtime voice overrides
and isolated energy spikes (24 voice-loop cases, 408 total). Runtime architecture is
unchanged; silent deployment and native/Unix/HUD verification were repeated successfully.

- `utils/tts.py`: cached installed-voice parser, `get_deep_male_voice()`, Tom default,
  per-clause override resolution, atomic echo candidates, completion-timed recent memory
  and `echo_guard_active()` for the 500 ms tail. `stop()` freezes progress and signals the
  group without callbacks; the existing worker finalizes abandoned clauses.
- `voice/stt.py`: optional single-argument `is_echo(transcript)` uses TTS context;
  `decide_heard(..., speech_confirmed=False)` gates all playback controls on energy onset.
  Capture-time recent clauses travel with the bounded decoder queue; speaker-only samples
  skip Whisper. Baseline calibration excludes startup silence and survives pauses.
- `utils/voice_history.py`: short-lock `SpokenProgress.freeze()`, terminal completion,
  word-boundary validation and terminal clause callbacks preserve pre-interruption history.
- `app/main.py`: wires the TTS tail guard into the existing listener and routes the
  optional idle alert through the same guarded speaker. No response/tool,
  persona, model, schema, dependency, HTTP, Unix socket or HUD lifecycle changes.
- `tests/test_voice_loop.py`: unittest-discoverable synthetic inventory, feedback/control,
  tail, capture-transition, delayed-decoder, onset/kill, callback and SQLite-prefix tests.
  Existing voice-history and volume fixtures now isolate voice discovery and enforce
  terminal progress semantics. README explains fallback, silence and measurement limits.

### Phase 20: Custom Multi-Agent Swarm Orchestrator Engine (2026-11-01)

New `core/swarm.py` provides `SwarmOrchestrator.run/analyze`, lossless bounded prompt
chunking, native async local-model HTTP, and ephemeral telemetry snapshots. Existing
`core/assistant.py` optionally gathers read-only notes before final reconciliation;
core persona/system prompts and history limit are unchanged. `utils/ipc.py` accepts
read-only `swarm_snapshot`; `app/web_ui.py` exposes token-protected SSE at
`/api/sessions/{session_id}/swarm`. New `ui/static/swarm.js` manages the progress badge
and stream lifecycle; template/CSS register it without changing WebGL code. No schema,
new dependency, child process or persistent background worker was added. Tests add
`test_swarm.py`, the requested `test_voice_auto.py`, and live badge coverage to the
headless HUD fixture. Constants bound scheduling to 256 tasks, model concurrency to 2,
and analysis to 6 seconds; normal transport deadlines remain unchanged.

### Phase 19: Jarvis Ultra-Low Latency Voice Pipeline (2026-11-01)
- `voice/stt.py`: `EnergyVAD`, `BargeGate`, independent capture/decode workers, bounded
  audio queue, capture-time echo context, pinned/warmed MLX model and stale-decode guard.
- `utils/tts.py`: optional SentenceStream fast start, condition/deque speaker queue,
  synchronized worker creation, nonwaiting process-group kill and off-thread restore.
- `app/main.py`: Daniel/Boss/Sire voice-only feedback before processing, nonwaiting
  interruption, bounded speech queue and cancellation-aware `_ReplyVoice`.
- `models/llm.py`: cancellation epochs and active response socket interruption;
  `core/assistant.py`: voice-request epoch checks; `utils/tool_runtime.py`: interruptible
  voice wait preserving the outstanding-operation slot. System prompts unchanged.
- `utils/voice_history.py`: conservative ANSI word-progress parser, contiguous spoken
  prefix tracker and coalescing background SQLite writer. `utils/memory.py` adds scoped
  `update_voice_reply`; assistant/main bind exact reply IDs without saving unspoken text.
  `tests/test_voice_history.py`: six progress/history tests, including a real non-audio
  child fixture and interrupted row/session isolation.
- `tests/test_voice_realtime.py`: 11 synthetic/isolated pipeline regressions;
  `tests/test_responsiveness.py`: new endpoint contract; `tests/test_voice_loop.py`:
  <50 ms guarded fake-process stop and asynchronous optional restore verification.
- No new schema, dependency, HUD, IPC or app-scanner implementation changes.

### Phase 18.5: Deep System Stabilization & Error Patching (2026-11-01)
- `memory/db.py`: bounded `write_guard`, `write_connection`, operation-local connection
  contract. `utils/memory.py` serializes initialization and all session mutations.
- `memory/memory_manager.py`: shared fact-writer lock across bank instances and explicit
  transactions; stable IDs, complete listing, forget/search semantics are retained.
- `utils/ipc.py`: lifecycle/resource cleanup, shared `exchange`, deadline propagation,
  validated session replies; `scripts/text_mode.py` reuses the transport.
- New `utils/tool_runtime.py`: bounded context-preserving tool worker and JSON errors.
  `core/assistant.py` guards dispatch/malformed model data, recognizes failure/pending
  receipts, bounds only fact lookup input, and tolerates temporary fact-bank errors.
- `utils/processes.py`: daemon child reaper, descendant-group retention and bounded
  post-KILL reaping; `core/commands.py` no longer starts an untracked clear shell.
- `app/desktop.py`: exception containment for page/error-view/bridge callbacks;
  `app/main.py`: storage/service failure response; `core/daemon.py`: nonfatal retention
  worker startup failure; `utils/network.py`: worker-start semaphore cleanup.
- `tests/test_deep_stability.py`: 15 fault/concurrency/resource tests;
  `tests/test_ui_app.py`: updated, fail-closed isolated CLI socket redirection.
- No schema migration, new dependency, prompt/persona changes or HUD/scanner edits.

### Phase 18: Configurable Retention and Fact Policy (2026-11-01)
- `utils/memory.py`: `SESSION_RETENTION_DAYS`, `prune_old_sessions()` returning the
  deleted-session count, plus durable `list_all_facts` / `forget_fact` facade helpers.
- `memory/db.py`: compatibility pruning wrapper; existing foreign-key connection
  enforcement retained. No schema/index changes or new dependencies.
- `memory/memory_manager.py`: full fact inventory and parameterized ID/literal-keyword
  deletion using the existing `facts.id` primary key. Search limit remains five facts.
- `core/daemon.py`: `start_session_retention(response_lock)` schedules one daemon worker,
  serializes against active turns and contains maintenance errors without private logs.
- `app/main.py`: calls retention once after assistant/DB initialization on each startup
  path; never per request, per session, or during Incognito handling.
- `utils/tools.py`: both tool schemas/registrations, offline classification and shared
  `PERSONAL_MEMORY_TOOLS` set. `core/assistant.py` uses that set for advertisement,
  execution and result guards in Incognito; history remains `HISTORY_LIMIT = 6`.
- `models/llm.py`: explicit durable-fact policy replaces proactive saving guidance.
- `tests/test_retention.py`: 13 temporary-database/startup/privacy regression tests;
  `tests/test_platform_media.py` includes the two added tools in its registry assertion.

### Graceful Signal Shutdown and Thread Safety & Freeze Fix (2026-10-19)
- `utils/lifecycle.py`: shared signal registration, idempotent bounded cleanup, daemon
  sys.exit versus Cocoa-safe return, and 0.8-second last-resort process exit.
- `core/daemon.py`: lifecycle installer used by the existing `app/main.py` entry point;
  that file did not previously exist. Silent/voice/interactive startup register early.
- `utils/processes.py`: tracked Popen/run compatibility layer, private process groups,
  no new spawns during shutdown, shared TERM grace and surviving-helper KILL.
- `utils/network.py`: bounded daemon HTTP workers, context-preserving deadline scope,
  streaming socket interruption and a maximum of four in-flight workers.
- `app/desktop.py`: asynchronous startup screen, daemon link/bridge workers, bounded
  server stop and signal lifecycle, retaining window layout/CSP and backend separation.
- `app/desktop_hotkey.py`: NSTerminateNow for OS requests, independent Cmd+Q routing,
  explicit pynput daemon flag, nonblocking event-tap stop and common-mode signal timer.
- `app/main.py`, `app/web_ui.py`: early shutdown registration, cancellation without
  model-unload waits, prompt busy responses and daemon standalone web execution.
- `models/llm.py`, `utils/mac_automation.py`: 15-second total HTTP limits (shorter
  existing limits preserved); no changes to recovery retry conditions or routing.
- `utils/ipc.py`, `scripts/text_mode.py`: shared 15-second bounded reads, response size
  limit, accepted-client cap and active-connection close; existing protocol/path intact.
- `utils/features.py`, `scripts/dev_watch.py`: optional zero-wait watcher stop.
- Runtime subprocess callers now import the tracked subprocess compatibility layer.
- `tests/test_stability.py` plus desktop/hotkey/UI fixtures cover deadlines, shutdown,
  worker placement and native menu behavior. `tests/check_native_shutdown.py` is an
  optional isolated real-Cocoa verification with no live-service operations.
- `scripts/build_desktop_app.sh`: version 1.2.1 / build 20261019.1. No dependency or
  database-schema change; HUD/JS/CSS/scanner/router behavior retained.

### Supplied WebGL hologram integration (2026-10-14)
- `ui/static/hud-scene.js`: adapted Stitch ANIMATION_8 geometry, GPU resize/render/
  disposal factory, low-power context and bounded resolution.
- `ui/static/hud.js`: single throttled lifecycle for the WebGL scene and prior Canvas
  fallback, scoped drag, focus/visibility/motion handling and GPU-loss fallback.
- `ui/static/vendor/`: unmodified Three.js r125 browser runtime, MIT license, source/
  SHA-256 provenance and predeclaration shim for strict CSP. No new Python/npm package.
- `ui/templates/chat.html`: ordered local deferred scripts and new scene container;
  all existing IDs and chat controls remain intact.
- `ui/static/chat.css`: compact 1000×800 header core, isolated paint/stacking, exact
  dark/cyan/emerald colors and light-theme core contrast.
- `app/desktop.py`: matching initial window background and frozen-asset checks.
- `tests/test_hud_browser.js`: optional Playwright + installed Chrome regression with
  temporary profile, synthetic replies, WebGL lifecycle/failure and control hit tests.
- `tests/test_web_ui.py`: serves/checks all local runtime assets and scene container.
- No database, IPC, API, chat-handler, hotkey, or native service lifecycle changes.


### Local spatial HUD (2026-10-12)
- `ui/templates/chat.html`: spatial header/ticker, existing sidebar controls, actual
  `chat-log` history and `chat-input` / `send-btn` composer controls.
- `ui/static/chat.css`: local cyan/emerald HUD, light palette, responsive glass panels,
  right-aligned user cards, bracket accents and centered 1040px content measure.
- `ui/static/hud.js`: isolated decorative Canvas 2D projection of a 3D point cloud,
  orbital rings, pointer drag, theme observation and visibility/motion lifecycle.
- `ui/static/chat.js`: only an additive ID compatibility lookup; chat handler bodies,
  stale-view guards, authenticated API payloads and privacy behavior are unchanged.
- `app/desktop_hotkey.py`: focus resolves the new chat input with legacy fallback.
- `tests/test_web_ui.py` / `tests/test_incognito_frontend.js`: unique HUD controls,
  local resources/strict CSP, and privacy races against actual new DOM IDs.
- No backend, database schema, package dependency, or security-policy changes.


### Native controls, main-thread launcher and macOS icon (2026-10-08)

- `app/desktop_hotkey.py` replaces deleted `app/menu_bar.py`: `DesktopController`,
  `CocoaWindow`, `HotkeyMonitor`, `SummonChord` and a narrow inherited application
  delegate retain hide/private-RAM behavior, Dock reopen, service workers and complete
  quit. The listen-only monitor/imports run in a named daemon thread with bounded retries.
- `app/desktop.py`: normal framed/topmost window, no header dragging, supported native
  application menu, synchronous Cocoa pre-show initialization, and validated `os.chdir`
  before workers/GUI. Headless diagnostics report native_controls=true/menu_bar=false.
- `requirements-desktop.txt`: removes rumps; pynput and existing Cocoa dependencies remain.
  rumps 0.4.0 was uninstalled from the project environment; pystray is absent.
- `scripts/generate_desktop_icon.py`: standard-library original 1024px PNG drawing,
  ten sips conversions, iconutil compilation and validated atomic ICNS replacement.
- `scripts/build_desktop_app.sh`: native icon and normal APPL plist generated before
  signing; version 1.2.0/build 20261008.2, LSUIElement=false, CFBundleIconFile=AppIcon.icns.
  Frozen Python runtime/executable and private-data exclusions remain unchanged.
- `scripts/install_desktop_app.sh`: rebuilds source/icon by default and verifies native
  controls metadata, executable/icon and signature before guarded staging/rollback.
- `tests/test_desktop_hotkey.py` replaces deleted menu-bar tests; updated desktop and
  packaging checks cover main-thread ordering, native controls, permission denial,
  retained RAM, Dock/quit delegate behavior, icon structure and installer protections.
- README promotes Applications/Desktop/Dock access and documents the native controls,
  shortcut grants, icon build, working-directory fix and Offline-First behavior.

### Persistent native Desktop shortcut (2026-10-08)

- `scripts/install_desktop_shortcut.sh`: standard-library bundle validation and a
  Desktop symlink to the installed native app; optional `--app` / `--desktop` paths,
  repeat-safe creation and preservation of existing files/apps/links. An occupied
  `Maximus.app` name uses `Open Maximus.app`; both occupied names produce a clean error.
- Installed `~/Desktop/Maximus.app` points to `/Applications/Maximus.app`, keeping private
  data in its original location and using the unchanged app/service startup path.
- README documents reopening after full quit and recreating the shortcut. No new
  dependency, schema, socket, watcher, native bundle or daemon configuration changes.

### Offline-First router and bounded local inference recovery (deployed, 2026-10-08)

- `models/llm.py`: `_connection_refused`, `_revive_ollama`, `_open_chat`, cancellable
  binding delay, child IPv4 host, server/cooldown guards, and unavailable response marker.
  HTTP error responses now close after reading. Existing streaming/cancellation and
  non-replay behavior remain; `OFFLINE_PROMPT` appends network-independent identity.
- `utils/tools.py`: explicit online/offline categories, `is_online`, offline tool receipt
  and conversational fallback constants. `network_aware_tools` injects a request-local
  ContextVar callback; `_legacy_app_open` / `_legacy_target_open` gate only hybrid web
  branches while preserving public tool signatures and the macOS automation functions.
- `core/assistant.py`: lazy internet gate after existing intent/privacy checks, dynamic
  web-feature gating, failed offline-receipt recognition, final reply synthesis and clean
  model-unavailable delivery. The exact specified status bypasses honorific normalization;
  normal model replies still use the existing neutralizer.
- `tests/test_offline_first.py`: 38 mock-only cases for recovery, process guards, cancellation,
  stream non-replay, status handling, local bypass, web blocking, privacy and feature scope.
  Eight existing intent/tool test fixtures now mock connectivity explicitly. Guarded
  fake speech fixtures run independently of deployment silence; production voice code
  is unchanged. Normal saved-context and strict private-context checks both pass.
- No new network dependency or DB migration. The verified silent daemon was restarted;
  the native client was separately rebuilt for the controls/icon changes above.

### Earlier resident menu-bar lifecycle (retired by native-controls 1.2.0, 2026-10-08)

- `app/menu_bar.py`: `OverlayController`, `CocoaMenuBar`, and `SummonChord`;
  one Cocoa loop, close cancellation/hiding, actual focus-state toggle, native
  asynchronous input focus, rumps status/menu retention and listener cleanup.
  Modifier/physical M state only; denied/dead taps retry without blocking the menu.
- `app/desktop_services.py`: restore verified silent installed jobs, explicit
  daemon kickstart, complete Maximus bootout; no Ollama changes, plist deletion,
  socket unlinking or hide-triggered restart. Worker results return to Cocoa.
- `app/desktop.py`: frameless/on_top overlay with controlled header dragging,
  closing/synchronous-before-show lifecycle hooks, private controller reference and a hide-only
  JS bridge addition. `ui/static/chat.css` gives only the native brand close-button
  clearance; browser layout and strict CSP are unchanged. No `app/main.py` edit.
- Desktop dependencies: rumps/pynput plus their Darwin ApplicationServices
  frameworks. Build generates plist metadata before signing; same bundle
  identifier/resources/runtime arrangement, LSUIElement=true, version 1.1.0.
  Installer rebuilds automatically; --skip-build requires updated signed output.
- `tests/test_menu_bar.py` (27), `tests/test_desktop_services.py` (17),
  `tests/test_desktop_packaging.py` (10) add mocked lifecycle/chord/privacy,
  asynchronous service/quit and guarded installer checks. Existing desktop
  regressions enforce frameless/topmost/threading and bridge API isolation.

### Native Applications entry and CSP-safe bridge (2026-10-07)

- `scripts/install_desktop_app.sh`: signed bundle staging and installation
  into `/Applications/Maximus.app` (or an existing supplied Applications folder),
  with unrelated-target protection and copy-before-replace behavior. No browser/GUI
  launch occurs in the installer. Reinstall after rebuilding the native client.
- `app/desktop.py`: `window.run_js(CHROME_LINKS)` avoids the `eval` wrapper
  prohibited by the unchanged web CSP; native link clicks still force Chrome.
- `tests/test_desktop.py`: main-thread window/bridge regression now asserts
  raw `run_js` use and forbids `evaluate_js`. README promotes the native app
  as the primary launch method, with browser access explicitly optional.
- `scripts/build_desktop_app.sh`: build output now gives the install command
  and stable Applications launch path. No GUI launch occurs during a build.

### Universal installed-app discovery and intent disambiguation (2026-10-07)

- `utils/mac_automation.py`: `_mac_app_directories()`, `_scan_mac_apps()`,
  `resolve_mac_app()` and `app_launch_hint()` use fresh filesystem names, aliases and
  bounded fuzzy matching without browsing. Explicit website/URL inputs are excluded.
  CoreServices supplies Finder; unavailable roots are ignored. No stored app catalog.
- `open_mac_app()` resolves native software then uses the existing LaunchServices,
  exact Spotlight and focus helpers in `local_only` mode. The legacy `open_app()` default
  retains its previous compatibility behavior; the new mode cannot invoke web fallback.
  Launch/focus errors remain nonfatal and success names reflect the actual opened bundle.
- `control_mac_system()` provides fixed dark/light/toggle/sleep AppleScript actions;
  current-request guards block unrequested/invented actions, while volume and mute/
  unmute requests are inert. Existing master-volume policy and media/YouTube/AppleScript
  helpers are unchanged. Permission/missing-binary failures return errors.
- `utils/tools.py`: adds the two requested schemas and handlers, retaining all 15 previous
  tools (**17 built-ins**, plus dynamically loaded features). `models/llm.py` appends
  `MAC_INTENT_PROMPT`, preserves the full Three-Tier prompt and neutral persona, and prefers
  native app scanning for software, URL tools for sites and reading tools for research.
- `core/assistant.py`: native opener participates in current-turn execution evidence;
  fuzzy browser names still obey the tier gate. App/site corrections only affect explicit
  Tier-2 launch calls; local files, valid legacy calls, research and named media retain their
  existing paths. No history, private-memory, cancellation or socket logic changes.
- `tests/test_app_scanner.py`: 19 scanner/routing/privacy/system tests with all GUI/media/
  control execution mocked. Existing registry regression includes both additive schemas;
  all previous tools, platforms and required arguments are still asserted.

<!-- MAXIMUS_DYNAMIC_FEATURES_START -->
### Live feature architecture (automatically maintained)

Capabilities are imported into isolated module versions in the daemon. Each request pins its tool snapshot; saved/RAM conversation context is preserved. Core persona is neutral: no honorifics, roleplay, or stylistic persona overrides.

- `features/text_stats.py` → `text_stats`; scope `local`; Incognito allowed; source SHA-256 `1007d8e3b7b9547219cecfa2bd4bd5089cfde8cb1a82886f48cdaf7e570c5f81`.

Last successful integration: 2026-12-26T14:11:05+00:00
<!-- MAXIMUS_DYNAMIC_FEATURES_END -->

### Versioned capability imports, context-safe watcher and neutral persona (2026-10-07)

- `utils/features.py`: `FeatureManager`, immutable request-visible `FeatureSnapshot`,
  isolated imports compiled from source bytes, SHA-256 change detection, manifest/name/
  handler validation, last-good fallback and per-module add/update/remove transactions.
  `pin_features()` binds a ContextVar snapshot throughout the assistant's tool loop;
  in-flight handlers retain their own globals even after a later version publishes.
- `_document()` uses a stable advisory lock, fsync and same-directory atomic replace
  to update the marker-delimited architecture inventory before each publish. No prompt,
  response, personal history or credentials enter this inventory. An I/O failure blocks
  publication rather than losing the mandatory architecture record.
- `scripts/dev_watch.py`: portable watchdog polling events plus periodic digest recovery,
  0.3-second save debounce, atomic-rename/deletion detection, bounded shutdown and stdlib
  fallback. It lives inside the daemon and never invokes launchctl or a hard restart.
- `features/text_stats.py` and `features/README.md`: working pure local feature and the
  documented `FEATURE` export contract. Scopes integrate with three-tier tool filtering;
  private safety defaults false and personal-memory capabilities are always private-blocked.
- `core/assistant.py`, `utils/tools.py`: append permitted feature schemas to the existing
  built-in registry and dispatch pinned handlers. Existing native implementations remain
  unchanged; feature JSON values serialize safely and handler exits become tool errors.
  Explicit `use/call/invoke/run <feature>` requests require a fresh matching tool result;
  a cached prior answer cannot satisfy an explicitly requested live capability.
- `core/persona.py`, `models/llm.py`, `app/main.py`, `scripts/build_ui_app.sh`: neutral
  system character, final replies and lifecycle/UI cues; no honorific or role styling.
  The creator identity, action-verification and conversational final-generation pass remain.
- `scripts/install_local_services.py`: removes the obsolete `com.maximus.dev-watch` job/
  plist and retains the assistant/web KeepAlive, bootstrap recovery and silent environment.
  Feature watcher diagnostics inherit the unchanged 10 MiB/three-backup daemon handler.
- `tests/test_features.py` and revised watcher/persona assertions: real file add/update/
  delete and atomic saves, stale-bytecode prevention, invalid/duplicate/reserved exports,
  documentation-before-publication, retry, old-handler/context pinning mid-generation,
  Incognito/tier barriers, no restart/cancellation, and quoted/code text preservation.
- No migration, new package, browser/media backend edit, frontend change or audio output.

### Native desktop client and network-independent service lifecycle (2026-10-07)

- `app/desktop.py`: main-thread pywebview/Cocoa window, daemon-thread Uvicorn server,
  proxy-free readiness checks, independent IPv4 port 8001, bounded startup/cleanup,
  Chrome-only clicked-link bridge, and GUI-free `--self-test`. A frozen client resolves
  mutable paths outside its signed bundle; `MAXIMUS_PROJECT_ROOT` can override the
  installed default `/Applications/MAXIMUS/Maximus`.
- `app/web_ui.py`: `/health` identifies Maximus without accessing memory/tools;
  templates/static resources resolve inside a frozen bundle when present. Existing
  token/Origin/Host checks, requests, Incognito flags, logging, and 127.0.0.1 bind remain.
- `utils/ipc.py`: the listener checks its socket pathname/inode before accept, then
  reuses existing guarded rebind recovery if the pathname disappears. AF_UNIX request
  format and canonical `/tmp/maximus.sock` stay unchanged.
- `scripts/install_local_services.py`: unconditional KeepAlive for all three services,
  no NetworkState conditions, and bounded bootstrap-only retries for launchd EIO races.
  Installed/generated plists are updated. Logging remains 10 MiB/three backups with
  launchd stdout/stderr `/dev/null` and silent/TTS/duck 1/0/0.
- `requirements-desktop.txt` and `scripts/build_desktop_app.sh`: optional pywebview,
  PyInstaller, bundled local UI/Cocoa resources, project-local build cache, ad-hoc signing
  verification. Generated build/dist/apps and all private runtime files remain ignored.
- `tests/test_desktop.py`: 20 GUI-mocked/real-loopback tests, including independent
  server restart and shared temporary SQLite sessions. Additional socket-path recovery,
  DNS-independent normal/private IPC, health, launchd and watcher regressions added.
- No DB migration, LLM/prompt change, tool dispatch change, media AppleScript change,
  Incognito change, TTS/voice change, or log handler change.

### Strict Incognito and restart-safe rotation (2026-10-07)

- `utils/logging_config.py`: `PrivateRotatingFileHandler` remains a
  `logging.handlers.RotatingFileHandler` subclass with the requested 10 MiB/three-backup
  defaults. Adds delayed opens, nonblocking `fcntl` sidecar locks, active-file identity
  checks, a 64-record RAM retry queue, quiet I/O failure handling, and descriptor cleanup.
  `app/main.py`, `app/web_ui.py`, and `scripts/dev_watch.py` all use this common setup.
- `core/assistant.py`: private turns never invoke `add_message`; saved-history/fact
  retrieval is bypassed. Private context defaults to the current input only and includes
  a strict-amnesia instruction; subsequent context comes only from the current RAM chat.
  The existing tool loop and all non-memory executors remain intact.
- `utils/memory.py`: temporary session IDs short-circuit session/history/deletion reads
  before opening SQLite; private writes remain no-ops and flags must be booleans.
- `app/web_ui.py`: documents the existing strict boolean/default-false request contract.
  The Incognito API branch validates temporary context without looking up saved sessions.
  `app/main.py` continues suppressing private transcript logging and all text TTS.
- `ui/templates/chat.html`, `ui/static/chat.css`, and `chat.js`: existing styled switch
  gains an accessible amnesia hint, private sidebar note, hidden saved chats, guarded
  asynchronous session refreshes, and stale private reply/error suppression.
- Python tests cover memory retrieval/storage amnesia, private IDs, retained normal
  memory, unchanged system-tool dispatch, private logging, and log-lock/restart recovery.
  `tests/test_incognito_frontend.js` executes nine DOM/async tests in Node's VM with
  mocked network/storage, requiring no npm packages or browser/audio operations.
- README explains strict amnesia, native tool behavior, normal-mode restoration, and
  bounded log-lock recovery. No application runtime dependencies or DB schema changed.

### Universal platform media and final replies (2026-10-07)

- `utils/mac_automation.py`: `MEDIA_PLATFORMS`, `normalize_media_platform`, and
  `play_media(query, platform)` with structured status/action/query/platform receipts.
  `play_youtube_media` now accepts an optional platform without breaking old callers;
  YouTube Music uses its own direct watch host. Native Spotify/Music searches use
  argument-list subprocess calls with encoded queries, bounded timeouts, and checked status.
- `utils/tools.py`: adds a required two-argument `play_media` schema; all 14 existing
  tools/signatures and native control implementations remain. Website schemas steer
  named content to the new media tool. The total registry is 15 tools.
- `models/llm.py`: platform extraction/default rules, native media exception to Chrome
  web routing, and `FINAL_REPLY_PROMPT` with natural, truthful success/error synthesis.
- `core/assistant.py`: platform enforcement and legacy media-call promotion; `play_media`
  is Tier 2 only. Execution verification permits natural final replies while checking
  failures/platform/search-vs-playback evidence. `EMPTY_REPLY_FALLBACK` replaces empty
  successful final replies; failures/unconfirmed actions stay truthful. Final generation
  and Incognito/text-silence behavior remain intact.
- `tests/test_platform_media.py`: 20 tests for all platform routes, encoded native URIs,
  failures/no side effects, platform overrides/defaults, text/voice dispatch, RAM-only
  history flags, final generation (including last round), empty/placeholder replies,
  raw/fenced/reordered receipt synthesis, false playback/platform claims, post-tool
  disconnects, and preserving actual system-status/shell data.
  Existing Chrome/tier/router/autoplay tests now assert natural verified replies.
- README documents platform examples, native-search limits, 15 tools, and final fallback.

### Private GitHub source backup (2026-10-06)

- Initialized `.git` with default branch `main`; no existing Git history was replaced.
- Private remote `origin`: `https://github.com/snr2006/Maximus.git`; local `main`
  tracks `origin/main`. Ownership, visibility, and initial remote commit were verified.
- `.gitignore`: private runtime data, secrets, generated files, local screenshots,
  environments/caches and unused scratch entry point are excluded from source uploads.
- README describes included/excluded files and recreating environments, memory,
  LaunchAgents, and the optional Dock app after cloning. No application code/schema changes.

### Backend YouTube media resolution (2026-10-06)

- `utils/mac_automation.py`: imports `urllib.request`, `urllib.parse`, `urllib.error`;
  `_resolve_youtube_video_id` fetches bounded HTML and extracts validated IDs;
  watch-link IDs now require an end boundary so longer malformed IDs cannot match
  a valid-looking prefix; valid result order is preserved.
  `play_youtube_media` opens the direct video in Chrome with an Automation-safe fallback.
  Both existing media-intent entry points delegate to it; the DOM-click helper is removed.
- `models/llm.py` / `utils/tools.py`: named-media instructions now describe backend ID
  lookup/direct watch links, truthful failures, and the narrow backend-HTTP exception.
  The registry retains all 14 tools and existing caller signatures.
- `core/assistant.py`: named-media calls with missing/website intent are corrected to
  music/video before dispatch. Native/current-player controls and category-matched
  execution receipts remain intact across saved/Incognito and text/optional voice.
- `tests/test_safe_autoplay.py`: first-video selection, encoded lookup, renderer-data
  fallback, invalid/no IDs, bounded/closed responses, private nonfatal HTTP failures,
  Chrome-only direct-URL fallback, failed-launch truthfulness, legacy routing, and
  both modalities reaching the backend even with a mislabelled intent.
  Additional regressions cover rejecting overlong ID prefixes and retaining the first
  actual valid result after malformed links.
  `tests/test_smart_router.py` retains website regressions without the removed click helper.
- README documents direct playback requests, backend HTTP limits, no JavaScript
  permission requirement, and external playback limitations. No dependencies/schema changes.

### Three-tier intent policy, direct sites, and safe autoplay (2026-10-06; DOM handler superseded)

- `models/llm.py`: `THREE_TIER_PROMPT` and updated tool/clarification directives;
  local knowledge, direct launch/media, and online research remain distinct.
- `core/assistant.py`: `classify_web_intent`, local-search classification, browser-tier
  schema filtering, `_browser_tool_allowed` runtime checks including obvious hybrid
  opener bypasses, and category-matched current-turn action receipts. Native tools
  and saved/Incognito handling remain available.
- `utils/mac_automation.py`: `_resolve_website`, explicit Nykaa/Steam mappings,
  nonfatal `_try_youtube_autoplay` with escaped AppleScript/JS and URL guards,
  music/video YouTube routing, and optional intent on backwards-compatible `open_url`.
- `utils/tools.py`: all 14 tools retained; Tier-2 `open_url` advertises optional intent,
  `smart_open` remains compatible, and Tier-3 readers have explicit scope descriptions.
- `tests/test_intent_tiers.py` and `tests/test_safe_autoplay.py`: isolated tier/native
  regression checks, ambiguous/malformed domain resolution, unsafe URL rejection,
  tab-click guards, nonfatal autoplay failures, and no false playback claims. Existing
  Chrome/router tests now reflect mapped sites and YouTube launch behavior.
- README records tier boundaries, direct-site examples, autoplay permissions/fallbacks,
  matching action evidence, and silent test commands. No UI/schema/dependency changes.

### Universal smart routing and verified action replies (2026-10-05; routing superseded)

- `utils/mac_automation.py`: `smart_open(query, intent)` encodes queries, recognizes
  syntactic domains/TLDs, opens music/video/general search through explicit Chrome
  LaunchServices, validates launch results, and logs only intent/status. `open_url`
  is now a compatibility wrapper for website routing.
- `utils/tools.py`: 14 registered tools, including `smart_open` with strict intent enum
  and updated website/native-app descriptions. `models/llm.py`: mandatory fresh tool
  calls, truthful results, music/video defaults, and removal of contradictory platform
  clarification and excessive fallback instructions.
- `core/assistant.py`: `_verified_action_reply`, current-turn execution receipts,
  one bounded no-tool repair, buffered callback delivery, and retained opening receipts
  after generation failure. Saved and Incognito processing share these checks.
- `ui/static/chat.css`: important width/centering rules on all five chat containers;
  the exact viewport tag in `ui/templates/chat.html` already matched the request.
- `tests/test_smart_router.py`: query routing/encoding/validation, strict schema/prompt,
  fabricated action repair/rejection, failed-tool truthfulness, music search receipts,
  repeated/history isolation, text/voice delivery, and post-action generation failure.
  Existing Chrome and responsiveness tests reflect LaunchServices and buffered delivery.

### Authoritative application and creator identity (2026-10-05)

- `core/identity.py`: canonical `ASSISTANT_NAME`, `CREATOR_NAME`, `IDENTITY_PROMPT`, and
  narrow `get_identity_response` matcher; storage-independent identity/creator replies.
- `core/commands.py`: direct identity questions are built-ins, so the normal shared
  session/modality pipeline persists correct answers without a model call.
- `models/llm.py`: identity comes first in `SYSTEM_PROMPT`, always separate from personal
  memory, older replies, and retrieved documents; model/application provenance separated.
- `core/assistant.py`: offline identity shares the same source; recalled facts are labelled
  lower-trust personal data rather than authority over the application identity.
- `tests/test_identity.py`: six isolated regressions. No database schema changes, memory
  migrations, dependencies, history deletion, or changes to the existing Chrome/audio locks.
- README documents the creator, persistence, offline behavior, and verification command.

### Normalized Chrome URLs and viewport/layout lock (2026-10-05)

- `utils/mac_automation.py`: shared HTTP(S) normalizer, safe AppleScript literals,
  AppleScript-first Chrome activate/open/activate, one Chrome-specific fallback for
  daemon Automation restrictions, bounded subprocess timeouts, and concise failure
  messages with transcript-free status logging. Bare domains/site paths bypass app
  lookup; existing files and app names retain their routing.
- `utils/tools.py`: website-name/domain inputs and explicit AppleScript Chrome execution
  in browser tool descriptions, shared across web/terminal/optional voice.
- `ui/templates/chat.html`: exact scale-lock viewport tag. `ui/static/chat.css`: fixed
  viewport/body boundaries, 800px main/history/composer constraints, full-height flex
  layout, text-size-adjust lock, and explicit 16px body/input/textarea fonts.
- `tests/test_chrome_browser.py`: primary AppleScript, bare-name/path/query/Unicode/port
  normalization, TCC fallback, process/timeout failure, no false success, domain routing,
  invalid-input rejection, and shared text/voice tool execution. No new dependencies
  or database/schema changes. README records behavior and browser zoom boundaries.

### Balanced UI, constrained layout, and themes (2026-10-05; 850px limit superseded)

- `ui/templates/chat.html`: local blocking `theme.js` before CSS, dark/light color-scheme
  metadata, and accessible Theme/Incognito controls using shared switch styling.
- `ui/static/theme.js`: early validated theme application, `maximus.theme` persistence,
  storage-error fallback, switch labels/state, and cross-tab storage-event sync.
- `ui/static/chat.css`: shared 850px constraint, 16px base, complete light/dark variables
  including syntax tokens, soft shadows/frosted surfaces, tactile buttons, short message
  animation, visible focus, responsive sidebar, and reduced-motion support.
- `ui/static/chat.js`: animate new messages and the latest saved reply, while loaded
  historical messages render without animation. Existing chat/session/private transport
  logic and privacy behavior are preserved. The collapsed mobile sidebar is inert;
  menu opening/focus restoration and breakpoint changes keep its controls accessible.
- No backend/schema changes, new dependencies, or service restarts. README documents
  layout, themes, storage/privacy, motion, and refresh-only deployment.

### Network/socket resiliency, Phase 12 rotation, and Incognito (2026-10-05)

- `models/llm.py`: explicit IPv4 URL, proxy-free local opener, handled OS/HTTP stream
  interruptions, and mandatory completion frames. Existing cancellation/finally guards
  release generation state on every failure; subsequent requests can run normally.
- `utils/ipc.py`: user-only ownership lock, owned stale-socket unlink and bind retry,
  synchronized listener recovery/shutdown, strict boolean Incognito payloads and replies,
  and a 256 KiB request cap for bounded Unicode context. Active sockets and other files
  are protected from cleanup. Interrupted requests are never replayed automatically.
- `utils/logging_config.py`: shared rotating handler (10 MiB, three backups), 0600
  permissions retained on rollover, root/Uvicorn logging, and thread-safe stdout/stderr
  capture. All service entrypoints use it. Background shell append redirection is gone;
  generated/installed LaunchAgents send native stdout/stderr to `/dev/null`.
- `utils/memory.py`: temporary-ID validation, database-free bounded `private_context`,
  and `add_message(..., incognito=True)` write bypass. No SQLite schema migration was
  needed. `memory/memory_manager.py` now closes fact-bank connections deterministically.
- `core/assistant.py` / `app/main.py`: request-scoped private context and mode forwarding,
  no private transcript logging, and disabled fact recall/save schemas plus execution
  guards. Saved sessions, authoritative identity, Chrome policy, and silence are intact.
- `app/web_ui.py`: strict Incognito input/history validation, private IPC forwarding
  without session lookup or creation, and explicit `127.0.0.1` Host/binding.
  `ui/templates/chat.html` / `ui/static/chat.{js,css}` add the accessible sidebar switch,
  temporary-chat badges, browser RAM context, busy-state isolation, and clear-on-leave,
  refresh/close/New Chat behavior. Only saved active IDs use localStorage.
- `scripts/start_watch.sh`: module invocation for the shared logging helper;
  `scripts/dev_watch.py` uses rotating logging. No new dependencies.
- `tests/test_incognito.py` and `tests/test_resilience_logging.py`: private transport,
  SQLite/fact/speech isolation, recreation/context, network interruption/proxy immunity,
  stale/live socket behavior and accept recovery, actual rollover/permissions, and
  launchd descriptor routing. Existing web and responsiveness fixtures were updated.

### Exclusive Google Chrome execution (2026-10-05)

- `utils/mac_automation.py`: shared validated web URLs, explicit Chrome launch/activation,
  native Chrome tab creation/page saving, bounded standard-library HTML parsing, temporary
  file cleanup, Chrome-only search and installer discovery. Known browser names and
  shortcut/HTML paths cannot bypass the lock. Removed frontmost-app Command-T fallback
  from tab opening; failures stay within Chrome. Other-browser tab closing is independent.
- `utils/tools.py`: 13 shared tools; new `search_web` and `fetch_web_info` runners/schema,
  Chrome-only tab enum, and Chrome-specific descriptions on every web-capable tool.
- `models/llm.py`: mandatory Chrome policy across modalities, explicit research/read/open
  tool selection, no browser-choice clarification, and untrusted-page-data instruction.
- `tests/test_chrome_browser.py`: URL launch, missing Chrome/no fallback, malformed URLs,
  stale Safari arguments, browser bundles/shortcuts/HTML, tab permission failures, owned
  tab identifiers, native HTML cleanup/parsing, main-content extraction, registry/prompt,
  installer search, and text/voice tool routing. Existing automation expectations updated.
- No new dependencies or database changes. README documents behavior, checks, and the
  native HTML snapshot limitations. Silent daemon restarted after saves.

### Phase 16 — Local Web UI & Session Memory; Phase 17 — Hot Reload (2026-10-05)

- `utils/memory.py`: new session CRUD, auto-titles, per-session recent history, and
  transactional/idempotent migration. `memory/db.py` is now the connection provider
  and compatibility facade. New schema: `sessions(session_id TEXT PRIMARY KEY, title,
  created_at, updated_at)`; `messages(id INTEGER PRIMARY KEY AUTOINCREMENT, session_id
  REFERENCES sessions ON DELETE CASCADE, role, content, timestamp, modality)`.
- `core/assistant.py`: explicit `session_id`/`modality`, isolated LLM history, and
  unconditional speech-callback removal for text. Session identity is request-scoped,
  never held in mutable assistant instance state. Durable facts are unchanged.
- `utils/ipc.py`: compatible plain-line transport plus validated JSON session requests
  and structured replies; rejects voice modality, transports multiline commands safely,
  bounds request size, and retains the 0600 user-only socket. `send_session_command`
  is the web transport; no automatic retries for requests that could already execute.
- `app/main.py` / `utils/tts.py`: `MAXIMUS_SILENT` and `--silent`; text-only daemon
  startup, silent announcement/idle paths, microphone enable guard, session forwarding,
  and runtime speech availability guard. Interactive text also bypasses speech.
- `app/web_ui.py`: loopback FastAPI API, Jinja2 template, markdown-it/Pygments renderer,
  thread creation/list/messages/deletion, same-origin page token, Host checks, CSP,
  HTML-disabled markdown, and local static assets. A chat lock serializes web sends and
  deletes. `ui/templates/chat.html` / `ui/static/chat.{css,js}` implement the responsive
  dark interface, per-thread selection, Enter/Shift+Enter, localStorage active ID, pending
  state, error handling, and code-copy actions.
- `scripts/dev_watch.py`: watchdog observer, atomic-save support, debounce, syntax check,
  ignored directories, and serialized launchctl kickstart calls. `start_watch.sh` and
  `start_web.sh` are silent wrappers. `start_background.sh` defaults silent and makes
  its IPC socket available immediately without waiting for Ollama.
- `scripts/install_local_services.py`: generates/installs/starts all three LaunchAgents,
  with `--generate-only` and `--uninstall`; existing install/uninstall shell scripts
  delegate to it. Every generated agent has an explicit silent environment, Aqua binding,
  RunAtLoad and crash-only KeepAlive. Python now owns the separate rotating log paths;
  native launchd stdout/stderr are `/dev/null` (Phase 12).
- Dependencies: `requirements-web.txt` (FastAPI, Uvicorn, watchdog, Jinja2,
  markdown-it-py, Pygments); `requirements-dev.txt` adds httpx. Installed into existing
  `.venv`. CLI/session persistence remain standard-library only.
- Tests: `tests/test_sessions.py`, `tests/test_web_ui.py`, `tests/test_dev_watch.py`;
  responsiveness/voice test fixtures updated for modality and SQLite connection closing.
  README covers setup, local privacy, migration/backup, silence, service lifecycle,
  watcher semantics, and the new roadmap.

### Master-volume hard lock and daemon reload (2026-10-04)

- `utils/mac_automation.py`: removed the remaining `control_media` volume AppleScript
  and `VOLUME_STEP`; `MEDIA_ACTIONS` only exposes playback actions. Legacy volume requests
  return a disabled diagnostic without invoking a subprocess. Duck/restore remain
  strictly media-only and cannot read, lower, or restore system volume.
- `utils/tools.py` / `models/llm.py`: tool descriptions and prompt match the lock;
  the model must refer volume requests to the user's own Mac controls.
- `utils/tts.py`: `DUCK_ENABLED` is true only for explicit `MAXIMUS_DUCK=1`, default `0`.
  `build_say_command()` permits voice/device options only, separates text with `--`, and
  strips native speech directives; `speakable()` strips the same directives.
- `app/main.py`: sets the default before project imports; the optional idle warning
  also uses `build_say_command()`. Startup always reports the current audio policy.
- `scripts/start_background.sh`: defaults `MAXIMUS_DUCK=0` after virtualenv activation.
  `scripts/install_autostart.sh`: generated LaunchAgent explicitly sets it to `0`.
  The installed plist was regenerated and loaded; stale daemon hard-killed and replaced.
- `tests/test_volume_lock.py`: 4 tests cover fresh-process defaults/opt-in, rejected
  legacy volume actions/schema, safe speech arguments/directives, and real Speaker
  worker playback/interruption with mocked OS calls. Existing voice tests now account
  for the speech argument separator. No dependencies or database schema changes.

### Permanent TTS master-volume preservation (2026-10-04)

Historical intermediate fix; the hard lock above replaces its defaults and removes
explicit volume tools too.

- `utils/mac_automation.py`: removed `DUCK_VOLUME`, `AudioDuckState.original_volume`,
  and the now-unused `_parse_volume()`, `get_output_volume()`, and `set_output_volume()`
  helpers. `duck_background_audio()` returns only pause/no-op states;
  `restore_background_audio()` resumes only a recognized player for a pause state.
  No automatic master-volume capture, reduction, or restoration remains.
- `utils/tts.py`: default `MAXIMUS_DUCK=1` now means only media pause/resume; comments
  and docstrings record the permanent preference. Completion, error, and interruption
  paths retain the same hooks, whose production implementations never touch volume.
- `scripts/start_background.sh` was checked: it does not override `MAXIMUS_DUCK` or
  issue volume commands, so it requires no change. `app/main.py`'s startup message now
  says media pause is enabled and master volume stays unchanged.
- `tests/test_mac_automation.py`: replaced old volume-drop/restore expectations with
  8 media-state/failure scenarios, real Speaker lifecycle hooks, obsolete restore-state
  checks, and disabled-mode checks. All AppleScript is mocked and volume calls rejected.
- README reflects media-only pause/resume. No dependencies or database schemas changed.

### Phase 14 — Responsiveness & TTS Pacing Optimization (2026-10-04)

- `voice/stt.py`: `SILENCE_HANGOVER_SECONDS = 0.48`; audio capture rate, noise gate,
  Whisper model, trigger threshold, and silence-reset behavior are unchanged.
- `utils/tts.py`: `MIN_CLAUSE_CHARACTERS=12`, `MIN_CLAUSE_WORDS=3`, and
  `SentenceStream._pending` implement one-clause lookahead. Short tails merge backward;
  short leading clauses merge forward. `flush()` emits the final combined chunk once.
  A right-edge period waits for more text/end-of-stream so split decimals stay intact.
- `core/assistant.py`: `HISTORY_LIMIT=6` caps DB history before the first LLM request.
  System instructions, persistent-fact context, and current tool exchanges stay intact
  throughout the existing maximum-five-round loop and final tools-disabled request.
- `models/llm.py`: `GENERATION_OPTIONS` is included in every streaming chat payload;
  persona and clarification prompts use leading honorifics. Cancellation and tool-call
  assembly are unchanged. `app/main.py`'s reply-voice docstring reflects the new buffering.
- `tests/test_responsiveness.py`: 10 stdlib-only tests using synthetic PCM, mocked HTTP,
  a temporary SQLite history, and intercepted TTS calls. `tests/test_voice_loop.py`
  now expects merged short clauses. README documents pacing, context, and restart needs.
- No new dependencies or database schema changes.

### Phase 13 — Native macOS UI & Dock Integration (2026-10-04)

- `scripts/build_ui_app.sh`: executable Bash compiler; resolves the project from its
  own location, selects `.venv/bin/python3` or an installed Python, embeds AppleScript,
  compiles a stay-open app with `osacompile -s`, and validates/signs the generated bundle.
- `MaximusUI.app`: generated project-root Dock app (`com.maximus.ui`). Its resources
  hold project/Python paths as UTF-8 data, so Finder's minimal PATH and quoted directory
  names work. The bundle can move to `~/Applications`; rebuild if the project/Python moves.
- Embedded AppleScript: `run`/`reopen` present the dialog; `startRequest` dispatches the
  existing client through a detached shell worker; `idle` polls completion and displays
  the notification. `collectOutput` handles stdout/stderr and empty files, then removes
  the private request files. No Terminal scripting, new Python dependencies, database
  changes, or daemon changes are required.
- `tests/test_ui_app.py`: macOS-only integration tests compile and rebuild a temporary
  app, execute its worker handlers, and exercise the real text client with isolated IPC.
- `README.md`: Dock build/use instructions, notification/daemon requirements, rebuild
  guidance, and corrected microphone-only hard-mute behavior.

### Phase 11 — Audio ducking and output routing (2026-10-04)

Historical implementation below; its volume capture/reduction/restoration was permanently
removed by **Permanent TTS master-volume preservation** above. Media pause/resume and
device routing remain active.

- `utils/mac_automation.py`:
  - `AudioDuckState`, `get_output_volume()`, `set_output_volume()`,
    `duck_background_audio()`, `restore_background_audio()`.
  - `DUCK_VOLUME = 18`. Pause wins when Spotify/Music `player state` is
    `playing`; otherwise the output volume is lowered and remembered.
  - Restore is a no-op for `None` / `action="none"`, sends `play` after a pause
    duck, and writes the captured volume back after a volume duck.
- `utils/tts.py`:
  - `MAXIMUS_AUDIO_DEVICE` / `AUDIO_DEVICE` adds `say -a <device>` through
    `build_say_command()`.
  - `MAXIMUS_DUCK` / `DUCK_ENABLED` (default on). One duck session covers every
    queued clause of a reply; `_end_speech_session()` runs when the queue
    drains and from `stop()` after SIGKILL, so barge-in restores immediately.
  - Duck/restore hooks are injectable for tests (`on_duck` / `on_restore`).
- `app/main.py`: banner v0.10; prints the routed device and that ducking is on.
- `tests/test_mac_automation.py` and `tests/test_voice_loop.py`: duck, restore,
  and `say -a` coverage without changing real system volume.

### Phase 10 — Transcription accuracy (2026-10-04)

- `voice/stt.py`: default Whisper checkpoint is now
  `mlx-community/whisper-small.en-mlx` (`DEFAULT_WHISPER_REPO`). `base.en` was the
  wake-word bottleneck (`'Silent Nath knowledge'`, `'GIF stitch strokes Silence'`).
  `small.en` is the default on this 16 GB Mac so `qwen2.5:14b` (~9 GB) still fits
  when ACTIVE; `mlx-community/whisper-medium.en-mlx` is available via override.
- `resolve_whisper_repo(override)` reads `MAXIMUS_WHISPER_REPO`, then falls back to
  `small.en`. `VoiceListener` uses that resolver; capture stays `SAMPLE_RATE = 16000`
  and `_transcribe()` still receives a numpy float32 array, so ffmpeg is not required.
- `MATCH_THRESHOLD` stays **0.65**. The Phase 7 sweep already showed every wake
  phrase scores 1.000 on clean text; the precision gate (`MIN_PRECISION_GATE = 0.5`)
  is what keeps `"what does maximus mean in latin"` from matching
  `listen in maximus`. Raising the threshold would hide remaining mishears;
  lowering it reintroduces that false positive.
- `app/main.py`: `--whisper-repo` / `--model` and `MAXIMUS_WHISPER_REPO` select the
  checkpoint at launch; the load line prints the repo. Banner is **v0.9**.
- `tests/test_triggers.py`: asserts 0.65, 16 kHz, the new default repo, and both
  override paths. `tests/test_voice_loop.py` parses the CLI flags.
- Measured on this Mac: after the first Hugging Face fetch, cached `small.en`
  transcription of a 0.8 s 16 kHz numpy array is **0.16–0.22 s**, so the 0.8 s
  hangover still has headroom.

### GUI activation reliability update (2026-10-03)

- `utils/mac_automation.py`: `_open_with_system()`, `_activate_and_verify()`, and
  `_activate_with_open_fallback()` make `open_app()` and `open_new_tab()` foreground the
  target explicitly, verify the frontmost application, retry once, and report macOS
  Automation/Accessibility errors descriptively.
- `tests/test_mac_automation.py`: mocks LaunchServices and AppleScript to verify success,
  permission failure, fallback, and a focused new browser tab without controlling the
  desktop during tests.

### Universal Target Opener + Aqua binding (2026-10-03)

- `utils/mac_automation.py`: `open_target(target)` classifies explicit `http(s)` URLs,
  existing local paths, and app names. It calls `/usr/bin/open` without a shell; app names
  delegate to the already verified `open_app()` foreground path.
- `utils/tools.py`: now exposes **11** tools, adding `open_target` for normal app, file,
  folder, and web-opening requests; `open_new_tab` remains reserved for empty tabs.
- `models/llm.py`: directs the LLM to prefer `open_target` for ordinary open requests.
- `scripts/install_autostart.sh`: generates the LaunchAgent with
  `LimitLoadToSessionType` set to `Aqua`. The installed plist was regenerated, linted, and
  loaded successfully with that value.
- `tests/test_mac_automation.py`: adds URL, existing-file, app-name, and missing-path
  classification tests.

### Autonomous OPEN and INSTALL fallback chain (2026-10-04)

- `utils/mac_automation.py`: `open_app()` is now the terminal OPEN recovery path. It
  tries `open -a`, resolves a missing registration with an exact `mdfind` application
  bundle query, and only then opens a canonical web service URL (including YouTube Music,
  WhatsApp, and Discord) or `https://www.google.com/search?q=<target>`. Missing local apps
  therefore do not escape to the LLM as a failure before the browser fallback is attempted.
- `install_or_update_app()` now treats `source` as a backward-compatible preference rather
  than a stop condition. It runs `brew search --casks` plus `brew info --cask` before a cask
  install/upgrade, falls through even after an install failure to exact `mas search` and
  `mas install`/`mas upgrade`, then performs a 12-second bounded Google query for DMG/PKG
  markers. It never downloads or executes an untrusted web installer. Only a failed web
  verification returns: `Exhausted Homebrew, Mac App Store, and web package checks. <app>
  is not available for automated CLI installation.`
- `utils/tools.py`: OPEN and INSTALL schemas advertise their autonomous recovery behavior.
  `models/llm.py`: the tool-loop policy now prohibits a final failure before applicable
  system and web fallbacks have been attempted.
- `tests/test_mac_automation.py`: adds mock-only coverage for a direct web mapping, Google
  search recovery, Spotlight application resolution, Homebrew success, and all-tier failure.

### Phase 9 — Hybrid Text/Voice Daemon (2026-10-03)

- `utils/ipc.py`: `TextIpcServer` owns `/tmp/maximus.sock`, uses one newline-delimited
  UTF-8 request per connection, returns the plain reply, rejects non-socket replacement,
  and sets socket mode `0600`.
- `scripts/text_mode.py`: command-line and interactive IPC client. Example:
  `./scripts/text_mode.py "Open Google Chrome"`.
- `app/main.py`: starts IPC alongside voice mode; `_respond(..., source="text")`
  serializes requests and bypasses TTS. The text-only `enable microphone` command
  restarts a muted listener. Hard mute no longer calls `os._exit(0)`.
- `voice/stt.py`: a loaded listener can be stopped and safely started again.
- `tests/test_text_ipc.py`: request/response, mode-`0600`, and cleanup coverage.

### Phase 8 — Persistent Memory Bank (2026-10-03)

- `memory/memory_manager.py`: independent SQLite-backed `facts` table in
  `data/memory_bank.db`; case-insensitive `(category, key)` uniqueness gives durable
  upserts. `recall_facts()` ranks lexical matches and returns five recent facts only for
  explicitly broad memory questions.
- `utils/tools.py`: now exposes **10** LLM tools, adding `remember_fact(category, key,
  value)` and `recall_facts(query)` to the schema and dispatch map.
- `core/assistant.py`: initializes the fact bank and injects relevant recalled facts as
  a system-context message before each LLM request.
- `models/llm.py`: `MEMORY_PROMPT` directs proactive retention of stable, useful facts;
  it excludes secrets by default.
- `tests/test_memory_bank.py`: regression coverage for initialization, upsert, lexical
  recall, and an empty bank.

Latest (Phase 7.2 / Phase 9 — hard mute + expanded sleep cues):
- **`voice/stt.py`**:
  - `MUTE_PHRASES` (13) and `MUTE = "mute"`.
  - Nine new `DEACTIVATION_PHRASES` (25 total).
  - `classify_trigger(..., check_mute=True)` — mute wins ties.
  - `decide_heard()` returns `MUTE` even from `STANDBY` and mid-speech.
  - `PHRASE_ANCHORS` replaces lone `ANCHOR_WORD`; `_MIC_FAMILY` aliases
    `mic`/`mike`/`microphone`.
  - `VoiceListener.on_mute`.
- **`app/main.py`**:
  - `MUTE_REPLY = "Microphone completely disabled, Boss."`
  - `DEEP_SLEEP_REPLY = "Entering background standby, Boss."`
  - `hard_mute()` / `on_mute()` — announce, `wait_until_quiet(8)`, unload, and stop
    microphone capture without ending the daemon.
  - The voice listener honours mute; the IPC text listener remains active.
- **`tests/test_triggers.py`**: mute corpus + new sleep phrases + near-miss
  negatives (`cut the cake`, `mute the television`, …).

Phase 7.1 — echo loop, barge-in, clause TTS, relaxed persona:
- **`utils/tts.py`**:
  - `currently_speaking() -> str | None` — the exact string `say` is reading.
  - `echo_candidates() -> (current, recent)`.
  - `bind_cancel_flag(event)` — the worker polls `cancel_generation_flag` every
    50 ms and SIGKILLs if it is set.
  - `stop()` uses `os.killpg(..., SIGKILL)` then `process.kill()` (no more
    polite `terminate()` + 2 s wait). `Popen(..., start_new_session=True)` so
    the group kill reaches any child of `say`.
  - `_spoken` is recorded when playback **starts**, not when a clause is queued,
    so unsaid text cannot suppress the next user utterance.
  - `SentenceStream` / `_CHUNK_END` now also splits on `,` (letter follows),
    `:` `;`, and newlines.
- **`voice/stt.py`**:
  - `ECHO_MATCH_RATIO` 0.80 → **0.62**, plus `ECHO_WORD_OVERLAP = 0.40`,
    containment, and a 5-letter single-word rule against the current line.
  - New `BARGE_IN_PHRASES`, `is_barge_in()`, `decide_heard()` (echo first).
  - While `say` is running, non-echo leftover transcripts return `ECHO` —
    this is what stops Whisper hallucinations from reaching the LLM.
  - `VoiceListener` gained `currently_speaking`, `is_speaking`, `on_interrupt`.
  - Deactivate and barge-in both fire `on_interrupt()` on the listener thread
    before anything else.
- **`app/main.py`** (banner v0.8.1):
  - New `interrupt_speech()` = `request_cancellation()` + `tts.stop()`.
  - `start()` calls `tts.bind_cancel_flag(cancel_generation_flag)`.
  - `start_voice()` passes the new listener callbacks.
- **`models/llm.py`**: `PERSONA_PROMPT` replaced the "always address as Boss or
  Sire" rule with the sparing Boss/Sire/Bro rule.
- **New `tests/test_voice_loop.py`**.

Phase 7 — TTS, privacy, sensitivity, clarification:
- **New `utils/tts.py`** (stdlib only; no new pip dependencies):
  - `VOICE` (`MAXIMUS_TTS_VOICE`, default `Daniel`), `ENABLED` (`MAXIMUS_TTS=0` silences),
    `SAY_BINARY`, `ECHO_MEMORY_SECONDS = 20.0`, `ECHO_MEMORY_SIZE = 24`.
  - `speakable(text)` — strips markdown (`*_`#>`), emoji and other unspeakable symbols,
    collapses whitespace; returns `""` for anything with no alphanumerics so `say` is
    never invoked on punctuation.
  - `SentenceStream` — `feed(fragment) -> list[str]` releases complete sentences and
    retains the unterminated tail; `flush()` releases the remainder.
  - `Speaker` — `queue.Queue[(generation, text)]` + lazy daemon worker thread.
    `speak()`, `stop()`, `available()`, `is_speaking()`, `wait_until_quiet()`,
    `recently_spoken()`. A `_generation` counter bumped by `stop()` discards sentences
    queued for an abandoned reply, including one queued between the staleness check and
    the `Popen` spawn. `OSError` from `Popen` is swallowed so a missing audio device
    cannot crash a reply.
  - Module-level `_speaker` with `speak`/`stop`/`available`/`is_speaking`/
    `recently_spoken`/`wait_until_quiet` wrappers.
- **`models/llm.py`**:
  - `CLARIFICATION_PROMPT`, inserted as `SYSTEM_PROMPT = PERSONA + CLARIFICATION + TOOL`.
    Adds two clauses beyond the dictated text: act immediately when a request is already
    unambiguous, and keep questions to one short sentence because they are spoken aloud.
  - `query_ollama(..., on_text: Callable[[str], None] | None = None)` — invoked with each
    non-empty content fragment as it streams. Called on the generating thread.
- **`core/assistant.py`**: `process_input(user_input, on_text=None)` and
  `_ask_llm(user_input, on_text=None)` thread the callback through. `on_text` is passed on
  every tool round (a tool-calling round streams no content, so only prose is spoken), and
  built-in command replies plus the offline-mode string are handed over whole.
- **`app/main.py`** (banner v0.8):
  - `LOG_CONVERSATION = not DAEMON_MODE`; `_announce()` for fixed lines; `_ReplyVoice`
    (sentence buffering + `cancel_generation_flag` re-check + `finish()`).
  - `deep_sleep(acknowledgement=None)` — calls `tts.stop()` then speaks the
    acknowledgement *before* `unload_model()`, so "Going into deep sleep, Boss." is not
    delayed by the 1–2 s unload. `shut_down()` and `idle_release()` also call `tts.stop()`.
  - `on_activate`/`on_deactivate` lost the `source` parameter and no longer echo the
    transcript; `transcript` is kept only to match the listener callback signature.
  - `start_voice()` passes `recently_spoken=tts.recently_spoken` to the listener and no
    longer prints the transcript.
- **`voice/stt.py`**:
  - `MATCH_THRESHOLD` 0.72 → **0.65**; new `MIN_PRECISION_GATE = 0.5` and `_precision()`,
    applied in `phrase_score()` only when `coverage < 1.0`.
  - `ECHO_MATCH_RATIO = 0.80`, `MIN_ECHO_WORDS = 2`, `is_echo(text, spoken)`, and a
    `recently_spoken` constructor callback. Applied in `_handle_utterance()` **after**
    classification, so a trigger is never suppressed as echo.
  - Removed `MAX_STATUS_TRANSCRIPT`; status messages no longer contain any transcript.
    Module docstring now states the privacy rule.

Phase 6.6 — immortal daemon + new-tab automation:
- **`app/main.py`**:
  - `DEEP_SLEEP_REPLY = "Going into deep sleep, Boss."` replaces `DEACTIVATION_REPLY`.
  - New `deep_sleep()` — cancel generation, `STANDBY`, `_drain_speech()`, `unload_model()`,
    `mark_activity()`. **No `os._exit`.** `on_deactivate()` now calls it.
  - New `_drain_speech()` and module-level `_speech_queue` (set by `start_voice()`), so
    utterances queued before the quit phrase aren't answered after waking.
  - `on_activate()`/`on_deactivate()` take `source="heard"|"typed"` for the echo label.
  - `start_text()` gates on state: when in `STANDBY` it checks activation phrases, answers
    ordinary input with a wake reminder, and only `exit`/`quit` ends the REPL.
  - `shut_down()` keeps its `os._exit(0)` but is now reachable only from the interactive
    idle watcher — intentional, so the Phase 5.5 feature isn't lost.
- **`utils/mac_automation.py`**:
  - `open_new_tab(browser="Google Chrome") -> str`, plus `DEFAULT_BROWSER`,
    `SUPPORTED_BROWSERS` (reuses `BROWSER_TAB_SCRIPTS`: Safari, Google Chrome, Brave
    Browser, Microsoft Edge, Vivaldi, Chromium), `NEW_TAB_SCRIPT`, `NEW_WINDOW_SCRIPT`,
    and `_resolve_browser()` for case-insensitive names.
  - Order of attack: `make new tab at end of tabs of front window` → `make new window`
    (covers a running browser with no windows) → `activate` + System Events Command-T.
    Native first because a keystroke goes to the **frontmost** app, which is not
    necessarily the browser; it also avoids needing Accessibility permission.
  - Not running → delegates to `open_app()`, which already yields a fresh window.
  - Reuses `_app_name_error()`, so quote/backslash/newline injection is rejected.
- **`utils/tools.py`**: `open_new_tab` schema (**8 tools** now) with `browser` as an
  `enum` of `SUPPORTED_BROWSERS` and `required: []`; the description steers the model to
  `open_url` when a specific page is wanted. Handler registered in `TOOL_FUNCTIONS`.
- **`voice/stt.py`**: new `is_meaningful()` + `MIN_CONTENT_LENGTH = 3`. While `ACTIVE`,
  transcripts with no letters or fewer than three letters are logged as noise instead of
  being sent to the LLM. Trigger matching is unaffected. No `os._exit` existed here.

Phase 6.5 — macOS LaunchAgent auto-start:
- **New `scripts/start_background.sh`** — the wrapper launchd executes. Resolves
  `PROJECT_DIR` from `${BASH_SOURCE[0]}` (nothing hardcoded), restores
  `PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin` because launchd
  supplies a minimal one that would break `osascript`/`open`/`say`, exports
  `MAXIMUS_DAEMON=1`, `mkdir -p logs`, redirects everything with
  `exec >>logs/maximus_daemon.log 2>&1`, writes a timestamped session header, errors
  clearly if `.venv` is missing, sources `.venv/bin/activate`, polls
  `http://127.0.0.1:11434/` for up to 60 s in optional voice mode (it can beat Ollama's own agent at login),
  then `exec python3 -m app.main --voice`.
- **New `scripts/install_autostart.sh`** — `chmod +x scripts/*.sh`, generates
  `~/Library/LaunchAgents/com.maximus.assistant.plist` by heredoc, validates with
  `plutil -lint`, then `launchctl unload -w` (ignored) followed by `launchctl load -w`.
  Plist keys: `Label`, `ProgramArguments` (absolute path to the wrapper),
  `WorkingDirectory`, `RunAtLoad` `<true/>`, `KeepAlive` as a **dict** with
  `SuccessfulExit` `<false/>`, `ThrottleInterval` 30, `EnvironmentVariables`
  (`PATH`, `MAXIMUS_DAEMON=1`), and `StandardOutPath`/`StandardErrorPath` pointing at
  `logs/launchd.{out,err}.log` for failures that happen before the wrapper's redirect.
  Prints log/status/kickstart/uninstall commands and the microphone-permission note.
  Warns (without failing) when `.venv` is absent.
- **New `scripts/uninstall_autostart.sh`** — `launchctl unload -w`, deletes the plist,
  falls back to `launchctl bootout gui/$(id -u)/...`, and verifies the label is gone,
  exiting 1 if not. Leaves `logs/` alone.
- **`KeepAlive` is a dict, not `<true/>`** — on purpose. Plain `true` would respawn
  Maximus immediately after "stand down maximus", making the phrase useless.
  `SuccessfulExit: false` restarts only on non-zero exits, so crashes recover while a
  clean exit (code 0) stays down until login, reboot, or
  `launchctl kickstart -k gui/$(id -u)/com.maximus.assistant`.
- **`app/main.py`** (needed, or the daemon would die after 20 minutes of silence since a
  clean exit is never respawned):
  - `DAEMON_MODE = os.environ.get("MAXIMUS_DAEMON") == "1"`.
  - New `idle_release()` — unloads the model, sets `STANDBY`, keeps the process alive.
    `_idle_watcher()` calls it instead of `shut_down()` when `DAEMON_MODE`.
  - `_idle_released` flag (under `_activity_lock`, cleared by `mark_activity()`) so the
    release happens once per idle stretch rather than every check interval.
  - `_banner()` now shows `voice (daemon)` and whether idling ends in standby or shutdown.
- New `logs/` directory (daemon logs, created on first run).

Phase 6 (voice, state machine, streaming interruption, persona):
- **New `voice/__init__.py`, `voice/stt.py`.** The matching half is standard library only
  (`difflib`, `re`), so it imports without `pyaudio`/`mlx_whisper`; audio imports happen
  lazily inside `VoiceListener`.
  - `ACTIVATION_PHRASES` (13) and `DEACTIVATION_PHRASES` (16), exactly as specified.
  - `normalize()` lowercases and strips punctuation. `collapse_repeats()` folds Whisper's
    repetition loops down to one copy.
  - `phrase_score(text, phrase) -> float`: max of word coverage and the best sliding
    word-window `SequenceMatcher` ratio. Word matching is exact, prefix
    (`MIN_PREFIX_LENGTH = 3`, so `max`→`maximus`, `onli`→`online`), or fuzzy
    (`WORD_MATCH_RATIO = 0.80`, `MIN_FUZZY_WORD_LENGTH = 4`). `_word_candidates()` adds
    joined adjacent word pairs so `max emus` matches `maximus`.
  - Two anti-false-positive rules, both driven by test failures:
    `ANCHOR_WORD = "maximus"` must be present for any phrase containing it (otherwise
    "please stand down from the podium" fires), and `MIN_COVERAGE_GATE = 0.6` suppresses
    the character score below 60% coverage (otherwise bare "maximus" scores 0.74 against
    "halt maximus"). Phrases without the anchor (`cease operations` only) must match the
    whole utterance.
  - `match_phrase()` / `classify_trigger(text, check_activation, check_deactivation)`
    return `(ACTIVATE | DEACTIVATE | None, phrase, score)` at `MATCH_THRESHOLD = 0.72`;
    deactivation wins ties. Callers only check the list relevant to the current state.
  - `VoiceListener(on_activate, on_deactivate, on_speech, is_active, on_status)`: 16 kHz
    mono `pyaudio`, 30 ms frames, RMS energy gate calibrated from room noise
    (`NOISE_MULTIPLIER = 3.5`, floor `MIN_RMS_THRESHOLD = 150`), utterance ends after
    `SILENCE_HANGOVER_SECONDS = 0.8` or `MAX_UTTERANCE_SECONDS = 12`. Transcribes via
    `mlx_whisper.transcribe(numpy_array, ...)` with `WHISPER_REPO =
    "mlx-community/whisper-base.en-mlx"` — passing an array avoids any ffmpeg dependency.
    Drops utterances with `no_speech_prob > 0.6`; only logs near-misses
    (`STATUS_SCORE_FLOOR = 0.4`). `load_model()` warms Whisper on silence.
  - Runs on a daemon thread and keeps listening during generation. Trigger callbacks run
    inline (fast); ordinary speech goes to `on_speech` for another thread.
- **`models/llm.py`**:
  - `PERSONA_PROMPT` holds the Boss/Sire British persona verbatim; `TOOL_PROMPT` keeps the
    Phase 4/5 tool guidance; `SYSTEM_PROMPT` is the two joined. Moved here from
    `core/assistant.py`, which now imports it (so Phases 4–5 don't regress).
  - `cancel_generation_flag` (a `threading.Event`), `_generation_idle`,
    `GenerationCancelled`, `request_cancellation(wait_seconds=2.0)` and
    `clear_cancellation()`.
  - `query_ollama()` now posts `stream: True`, iterates NDJSON lines, checks
    `cancel_generation_flag` before every chunk (raising `GenerationCancelled` and
    discarding the partial reply), accumulates `content` and `tool_calls`, and returns the
    same assembled message dict the tool loop already expected.
- **`app/main.py`** (banner v0.7):
  - `AssistantState` enum (`STANDBY`/`ACTIVE`) behind `_state_lock`, with `get_state()`,
    `set_state()`, `is_active()`.
  - `shut_down(reason)`: `STANDBY` → `request_cancellation()` → print → `unload_model()`
    → `os._exit(0)`. **Phase 6.6: used only by the interactive idle watcher.** No voice or
    typed phrase reaches it.
  - `deep_sleep()` (Phase 6.6): `request_cancellation()` → `STANDBY` → `_drain_speech()`
    → `unload_model()` → `mark_activity()`. Never exits.
  - `on_activate(transcript, source="heard")` prints
    `ACTIVATION_REPLY = "At your service, Sire."` and clears the cancel flag;
    `on_deactivate()` prints `DEEP_SLEEP_REPLY = "Going into deep sleep, Boss."` then calls
    `deep_sleep()`. `source="typed"` relabels the echo for the text REPL.
  - `start_text()` (starts `ACTIVE`; honours typed activation *and* deactivation phrases,
    gating ordinary input with a wake reminder while in `STANDBY`) and
    `start_voice()` (state `STANDBY`, `queue.Queue` hand-off from the listener so the mic
    stays live during generation). `start()` dispatches on `--voice`.
  - `_respond()` swallows `GenerationCancelled`; the listener thread has already deep-slept
    and printed its acknowledgement.
- **New `requirements.txt`**: `mlx-whisper`, `pyaudio`, `numpy`, `scipy`.
- **New `tests/test_triggers.py`** (+ `tests/__init__.py`): 110-case corpus of clipped,
  misheard, and deliberately-close-but-wrong phrases.

Phase 5.5 (closing automation + idle RAM optimizer):
- `utils/mac_automation.py`:
  - `_osascript()` now catches `subprocess.TimeoutExpired` and returns a
    `CompletedProcess` with returncode 124 and a permission hint, so a pending TCC prompt
    can't hang or crash a tool. (This also hardened `control_media`.)
  - `close_app_or_window(target="", mode="app", force=False)` — `mode` in `CLOSE_MODES`
    (`app|window|tab`). `target` is required for `app` mode, optional otherwise.
    `_app_name_error()` rejects names containing `"`, `\`, or newlines, since the name is
    interpolated into an AppleScript string.
  - `_quit_app()` — `_is_running()` check first (`application "X" is running` doesn't
    launch the app or need Automation permission), then
    `tell application "X" to quit`, then re-checks after `QUIT_SETTLE_SECONDS` (1.5 s).
    Still running → reports a likely save dialog instead of killing it. `force=True` uses
    `killall` and says unsaved changes were discarded.
  - `_close_window()` — with a target: `close front window` first, falling back to
    `activate` + System Events `keystroke "w" using {command down}`. Without a target:
    `_frontmost_app()` and refuse if it's in `TERMINAL_HOSTS` (Maximus must not close its
    own window). Keystroke failures get an Accessibility hint appended.
  - `_frontmost_app()` — JXA `NSWorkspace.frontmostApplication`, which (unlike System
    Events) needs no Accessibility permission and returns immediately.
  - `_close_tab()` — `BROWSER_TAB_SCRIPTS` maps Safari (`close current tab of front
    window`) and the Chromium family (`close active tab of front window`: Google Chrome,
    Brave Browser, Microsoft Edge, Vivaldi, Chromium). No target → frontmost browser, else
    the first running supported one.
- `utils/tools.py`: `close_app_or_window` schema added (enum `mode`, `required: ["mode"]`,
  `force` documented as explicit-request-only) and registered in `TOOL_FUNCTIONS`
  (7 tools total).
- `models/llm.py`:
  - New `_post(payload, timeout)` holds the shared urllib/error handling;
    `query_ollama()` now uses it.
  - `unload_model(model=MODEL) -> bool` — posts `{"model", "messages": [], "keep_alive": 0}`
    with `UNLOAD_TIMEOUT = 30`; suppresses every exception and returns `False` on failure,
    `True` when Ollama reports `done_reason == "unload"`.
- `app/main.py` (banner v0.6):
  - Constants: `INACTIVITY_TIMEOUT_MINUTES = 20`, `WARNING_GRACE_PERIOD_SECONDS = 60`,
    `ENABLE_VOICE_ALERT = False`, `IDLE_CHECK_INTERVAL_SECONDS = 30`.
  - `_last_activity_time` guarded by `_activity_lock`, using `time.monotonic()`;
    `mark_activity()` / `_last_activity()` accessors.
  - `_idle_watcher()` daemon thread: sleeps 30 s, compares idle time to the timeout, then
    `_warn_and_wait()` prints the warning (and `say`s it when `ENABLE_VOICE_ALERT`), polls
    once a second for `WARNING_GRACE_PERIOD_SECONDS`, and returns True if activity
    arrived. No activity → print, `unload_model()`, `os._exit(0)`.
  - REPL: `mark_activity()` before and after each reply (so generation isn't idle time),
    bare Enter just resets the timer (`continue`, never reaches the LLM or SQLite), and
    `EOFError`/`KeyboardInterrupt` exit cleanly.
  - `start()` now runs under `if __name__ == "__main__":` so tests can import the module;
    `python3 -m app.main` is unchanged.

Phase 5:
- New `utils/mac_automation.py`:
  - `control_media(action)` — `action` in `MEDIA_ACTIONS` (`play pause next previous
    volume_up volume_down`). Volume: AppleScript `set volume output volume` in ±10 steps,
    clamped 0–100. Playback: if Spotify or Music is running (checked with
    `application "X" is running`, which doesn't launch it), sends `play`/`pause`/`next track`/
    `previous track` over AppleScript; otherwise posts an NX media key event via JXA
    (`osascript -l JavaScript`, `NSEvent` + `CGEventPost`; codes play=16, next=17, prev=18).
  - `open_app(app_name)` — `open -a <name>` as an argument list (no shell); a missing app
    returns an error that suggests `install_or_update_app`.
  - `open_url(url)` — adds `https://` if there's no scheme (`URL_SCHEME_PATTERN`, which
    treats `host:port` as having no scheme); allows only `http`/`https`; uses `open <url>`.
  - `install_or_update_app(app_name, source="auto", action="install")`:
    - `source` ∈ `auto|brew|mas`, `action` ∈ `install|update`.
    - Finds `brew`/`mas` via `shutil.which`, plus `/opt/homebrew/bin` and `/usr/local/bin`.
    - brew: normalizes to a cask token (`BREW_TOKEN_PATTERN`) and checks it with
      `brew info --cask`. If it doesn't exist, returns `brew search --cask` suggestions.
      Otherwise runs `brew install --cask` or `brew upgrade --cask`.
    - mas: needs a numeric ID or an exact name match from `mas search`, then runs
      `mas install` or `mas upgrade`.
    - `app_name="all"` with `update` upgrades everything.
    - auto: tries a brew cask first and falls back to mas if the cask isn't found. Numeric
      names go straight to mas.
    - Runs with `stdin=DEVNULL`, `NONINTERACTIVE=1`, and a 900 s timeout. Returns
      `Success:`/`Failed:` plus the command and the last 1500 chars of output.
- `utils/tools.py`: imports from `utils.mac_automation`; adds 4 schemas to `AVAILABLE_TOOLS`
  (`control_media` with an `enum` of actions, `open_app`, `open_url` with a YouTube Music
  search URL hint, `install_or_update_app` marked "only when the user explicitly asks");
  registers all 4 in `TOOL_FUNCTIONS`.
- `core/assistant.py`: `SYSTEM_PROMPT` describes the new capabilities and says to install
  or update only on explicit request.
- `app/main.py`: banner v0.5. `README.md`: tools, safety rules, optional `mas`, examples.
- Dependencies: still stdlib only. Optional system tools: Homebrew, `mas`.

Phases 3 + 4:
- New `models/__init__.py`, `models/llm.py`:
  - `OLLAMA_URL = "http://127.0.0.1:11434/api/chat"`, `MODEL = "qwen2.5:14b"`,
    `REQUEST_TIMEOUT = 180`.
  - `query_ollama(messages, tools=AVAILABLE_TOOLS) -> dict` — non-streaming POST via
    `urllib`; includes `tools` in the payload when given; returns Ollama's `message` dict
    (`role`, `content`, optional `tool_calls`). Raises `OllamaError` on connection/HTTP errors.
- New `utils/__init__.py`, `utils/tools.py`:
  - `AVAILABLE_TOOLS` — tool schemas in Ollama/OpenAI tool-calling format.
  - `get_system_status()` — CPU (2nd `top` sample), RAM (`top` + `sysctl hw.memsize`),
    battery (`pmset -g batt`).
  - `run_shell_command(command)` — `shlex.split`, no shell, first token must be in
    `SAFE_COMMANDS` (`cal date df hostname ls pwd sw_vers uname uptime whoami`),
    10 s timeout, output capped at 4000 chars.
  - `TOOL_FUNCTIONS` name → function map; `execute_tool_call(tool_name, arguments) -> str`
    accepts a dict or JSON string and always returns a string (errors included).
- `core/assistant.py`:
  - `SYSTEM_PROMPT`, `HISTORY_LIMIT = 10`, `MAX_TOOL_ROUNDS = 5`.
  - `process_input()`: save user msg → built-in command or `_ask_llm()` → save reply.
  - `_ask_llm()`: `[system] + get_recent_history()` → `query_ollama` → if `tool_calls`,
    append assistant msg + `{"role": "tool", "content": result, "tool_name": name}` per call
    and loop; after max rounds, one final call with `tools=None`. On `OllamaError`, falls back to
    rule-based `get_response()` with an "(offline mode: ...)" note.
  - Only user input and final assistant replies go to SQLite (tool messages do not).
- `core/commands.py`: `help` text updated. `app/main.py`: banner v0.4.
- New `README.md` (project root).
- Dependencies: still none beyond stdlib (`urllib`, `subprocess`, `shlex`, `json`) and Ollama.

Phase 3 prep:
- System dependency: Ollama 0.35.0 (`brew install ollama`, `brew services start ollama`),
  model `qwen2.5:14b` (~9 GB). Machine: Apple Silicon, 16 GB RAM; `qwen2.5:7b` is the
  fallback if responses are too slow.

Context preservation:
- `.cursor/rules/context-preservation.mdc` (workspace root, `alwaysApply: true`) and
  `AGENTS.md` (workspace root).

Phase 2 (SQLite memory):
- `memory/db.py`: `DB_PATH` (`data/maximus_memory.db`), `init_db()`,
  `save_message(role, content)`, `get_recent_history(limit=5)` → `[{"role", "content"}]`
  oldest → newest (ordered by `id`).
- DB schema — `conversations`: `id INTEGER PRIMARY KEY AUTOINCREMENT`,
  `timestamp DATETIME DEFAULT CURRENT_TIMESTAMP` (UTC), `role TEXT NOT NULL`,
  `content TEXT NOT NULL`.

## Next Immediate Step

**After repair 11 (December 5): one more room run, then the two hardware checks, then tag v1.0.** The release
candidate is pushed untagged. (1) The room check ran twice with the user present: echo rejection passes, but
"stop Maximus" over Maximus's own echo was accepted 127 / 547 ms (p50 / p95) after its onset against the fixed 97 ms
limit, and only 2 of 5 live double-talk trials were usable. Repair 11 (calibrated echo envelope in the live
detector; double-talk prompts that ask for the reading first) passes in the simulator at the measured levels. Next:
one more `.venv/bin/python -m voice.room_calibration run --save` with the user present, the same route (MacBook Air
speakers and microphone, no headphones) and a quiet room (never started by launch, restart, a timer or a test). If
it passes, the calibration is saved and voice mode uses it; if the latency still fails, compare the run's chosen
`fit.calibration.envelope` (strict margin, safety) and the mixture rows with the simulator table before changing
anything. (2) On AC power, or battery without Low Power Mode: `tests/check_native_hud_cadence.py` with and
without `--live-pack` (60 FPS in all five active stages), and the matched interruption pair
`tests/check_native_barge_in.py --server owned --trials 8 --warmups 2`. (3) The 100 ms runner release stays open
until a runner frees a cancelled slot sooner; the client side is at its floor. Baseline: 933 tests, 353.4 s on
battery with Low Power Mode; swarm and backtest 48/48; installed assistant 43.8 MiB and web 61.9 MiB RSS 68 s
after a restart with no model loaded, silent flags 1/0/0, socket mode 600, `/` and `/health` 200; real-model chat
10/10 answered (cold first answer 41.6 s, warm first token p50 3.31 s, decode 6.08 tokens/s); graph retrieval idle
1.65 ms p50, under a write flood 85 ms p95; barge-in runner release 439.7 / 450.4 ms (p50 / p95) after the trigger;
saved counts **1 session, 0 messages, 1 fact** (2/126/1 through Phase 28; cause still unknown).

**Earlier (after Phase 31, December 5): Phase 32 was next** (room acoustic calibration and release tagging belong to it; details
come with its prompt; v1.0 is not tagged yet). Carry these open hardware items into it: native HUD acceptance on
normal power (AC, or battery without Low Power Mode) on the Phase 31 code, 60 FPS in all five active stages with
and without `--live-pack`; the matched interruption pair repeated on AC power; and a sub-100 ms runner release,
which needs a different runner because everything on the client side already finishes within 3 ms of the
trigger. Reproduce with `tests/check_native_barge_in.py --server owned --trials 8 --warmups 2` and
`tests/check_native_hud_cadence.py [--live-pack] [--assets ...]` (see the Phase 31 status). Baseline for Phase 32:
837 tests, 315.8 s full run on battery with Low Power Mode on (0 skips, 0 warnings), 32 Phase 31 tests, targeted
262/262, swarm and backtest 48/48; installed assistant 42.83 MiB and web 60.25 MiB RSS 60 s after a restart with no
model loaded, both running with last exit 0 and silent flags 1/0/0, socket mode 600, `/` and `/health` 200;
interruption on battery with Low Power Mode (owned server, 8 trials, p50 / p95 after the trigger): socket
shutdown 0.10 / 0.15 ms, local generation end 0.98 / 2.88 ms, Ollama handler exit 1.13 / 2.80 ms, runner slot
release 447.18 / 504.00 ms, follow-up wait 455.11 / 503.19 ms against an idle-runner control of 88.28 / 168.54 ms;
native HUD under Low Power Mode 30 callbacks and 30 draws per second in every active stage (verdict
`power_or_display_limited`); saved counts **1 session, 0 messages, 1 fact** (2/126/1 through Phase 28; cause still
unknown); `data/agent_credibility.db`, `data/watchlist.db`, `data/live_replay.db` and `data/stress_replay.db` absent.

**Earlier (after Phase 30):** Phase 31 was next (scope came with its prompt). Phase 30 is verified on a
synthetic fixture with an injected ballot worker and the labelled reference forecaster only: no
comparison has been run with the real local model, no real outcome has been resolved and
`data/agent_credibility.db` and `data/stress_replay.db` do not exist. To try it, open a chat and use MULTIVERSE
MONITOR > Stress Test (Load sample, Run, Export); the first normal-mode comparison creates
`data/stress_replay.db`. Measure a real-model comparison before relying on its wall-clock time. Also find out what
removed the saved chat (see the Phase 29 status). Baseline for Phase 31: 805 tests, 211.9 s full run (zero skips
or warnings), 52 Phase 30 tests, swarm and backtest suites 48/48, installed assistant 42.52 MiB and web 61.56 MiB RSS,
both running with last exit 0 and silent flags 1/0/0, socket mode 600, `/` and `/health` 200, fixture foreground
`/health` p95 1.96 ms, fixture combined peak RSS 118.3 MiB (isolated pair) or 222.4 MiB with the installed services,
saved counts **1 session, 0 messages, 1 fact** (2/126/1 through Phase 28; cause of the change still unknown),
`data/agent_credibility.db`, `data/watchlist.db` and `data/stress_replay.db` absent.

**Earlier (after Phase 29):** Phase 30 was next. Phase 29 was
verified on synthetic fixtures with an injected ballot worker only: no real outcome has been
resolved and `data/agent_credibility.db` does not exist. To start collecting live evidence, give
a decision a target (job-route `forecast` or a watch `horizon_seconds`), then resolve it with
`scripts/resolve_outcome.py` once the real outcome is known, and read the effect in MULTIVERSE
MONITOR > Persona Reliability. Also find out what removed the saved chat (see Phase 29 status).
Baseline for Phase 30: 752 tests, 163.4 s full run, installed assistant 42.75 MiB and web
61.55 MiB RSS, saved counts **1 session, 0 messages, 1 fact** (they were 2/126/1 through
Phase 28; see the Phase 29 status entry), `data/agent_credibility.db` and `data/watchlist.db`
absent.

**Earlier (after Phase 28):** Phase 29 is next (scope comes with its prompt). Phase 28 left persona
credibility updates for it: briefings use the existing prior weights until scored outcomes feed the
ledger. Before relying on watches, approve a real feed in the HUD and watch it with the real local
model: the fixture used an injected ballot worker, and a real run shares two inference lanes, so
the background deadline and the labelled `deterministic_baseline` fallback need measuring.
Baseline for Phase 29: 670 tests, 218.8 s full run, installed assistant 42.61 MiB and web
59.59 MiB RSS, saved counts 2/126/1, `data/agent_credibility.db` and `data/watchlist.db` absent.

**Earlier (after Phase 27):** Run `scripts/run_real_benchmark.py` on a
user-supplied, versioned real dataset (see the command under Current Status), read it in the HUD
drawer and record per-fold calibration and baseline skill. Phase 26's remaining follow-ups still apply:
add warm-up history for evaluation replays without letting calibration
evidence leak in. Keep live confidence labelled uncalibrated unless a measured,
dataset-specific map is deliberately surfaced. Native WKWebView frame pacing under
sustained 14B inference remains open.

**After the November 15 audit**, measure native WKWebView frame pacing alongside actual
14B inference concurrency under sustained load. Use versioned provider captures with
separate historical training and evaluation windows for the subsequent accuracy benchmark.

**Core v1.0 Feature Complete — Phase 24 verified:** 494 tests, signed installation,
required assistant kickstart, native self-test, privacy/HUD and HTML layout checks pass.
Live pack/replay acceptance and 11/11 telemetry packets pass; services remain silent.
The November 15 pull adapters record observation and receipt times. Historical industry
workload calibration remains open.

**Current Phase 23 extension verified (November 13):** all 474 tests, signed installation,
required assistant kickstart, native self-test, privacy and WebGL checks pass. Live replay
published 11/11 socket metrics and authenticated SSE delivered the final snapshot.
Next implement provenance-aware local ingestion with explicit information availability
before evaluating real datasets; isolate synthetic training evidence from real runs.

**Phase 23 verification (November 13):** all 463 tests, signed installation and kickstart
passed in order. Silent 1/0/0, owned mode-0600 Unix telemetry, native self-test, 11 privacy
checks and WebGL lifecycle checks pass. The synthetic 768-forecast JSON/Markdown report
is saved locally and all replay workers/workspaces were reaped/removed.

**Next build:** the Phase 22 local ingestion adapter with explicit observed/available times,
source provenance and point-in-time graph retrieval; use its first real dataset to
benchmark replay and extend the versioned predictor catalog. Do not feed future-derived
features into replay or claim reference-agent confidence is empirically calibrated.
Keep existing model concurrency, source privacy and silent defaults intact.

**Current verification (November 12):** all 437 Python tests, signed desktop installation
and assistant kickstart passed in order. Silent 1/0/0 service settings, owned mode-0600
Unix telemetry, installed native self-test, 11 frontend privacy checks and headless
WebGL lifecycle checks passed after deployment. Phase 21 adds 25 sandbox regressions.

**Next: benchmark real-model Phase 20/21 calculation
correctness, dispatch quality, cancellation and latency using fixed numeric fixtures.**
Preserve the two-request inference cap and fail-closed sandbox boundary. Phase 22/24
Data Engine is not implemented. Optional voice acceptance remains separate: keep
background services silent. Measure wake-end-to-first-audible-speech latency,
soft/intra-word pauses, energy-gated barge-in and the 500 ms echo tail in real room
conditions, and native say highlighting versus the frozen pre-interruption prefix.
The prefix policy omits the word in progress and falls back to completed clauses when
progress is unsupported. Synthetic onset/kill tests do not establish hardware acoustic
latency or true echo cancellation. Swarm tests also use synthetic workers; real-model
speedup is not claimed. Preserve the two-request inference cap until hardware measurements
justify changing it. Also complete native Cocoa HUD
and restart/logout acceptance; do not automate an actual macOS restart. Reopen a retained
native window when ready to load the freshly installed bundle; its daemon already runs
the new backend. Scope the Data Engine phase separately before extending execution to data sources.

Preserve the in-process
feature watcher, per-request tool snapshots, documentation-before-publication barrier
and neutral persona; new capabilities belong in `features/` with accurate scope/privacy.
Do not reintroduce a feature-triggered launchctl restart. Preserve real-time app
scanning, native-only desktop launches, app/site disambiguation, the additive system
controls and the existing permanent master-volume lock in future changes.
Preserve the completed native
desktop client, independent 8000/8001 listeners, and unconditional network-independent
LaunchAgent restarts. Keep Applications/Desktop → Maximus, Dock reopen and the native application menu /
Cmd+Option+M summon as the primary entry points. Preserve frameless=False, all native
traffic-light controls, the generated ICNS and pywebview as the only main-thread loop.
Do not reintroduce rumps/pystray or remove the validated startup working-directory fix. Preserve hide-not-destroy, private RAM retention, one Cocoa loop and the
permission-aware listen-only shortcut. Only explicit complete quit unloads services.
Rebuild `dist/Maximus.app` after desktop/backend/UI source changes, then run
`scripts/install_desktop_app.sh` to update `/Applications/Maximus.app`;
complete native visual acceptance when the user grants macOS screen/accessibility access.
Keep the spatial HUD, local particle core, theme controls, responsive 1040px chat measure, three-tier Chrome intent routing, safe
backend YouTube video-ID extraction/direct watch links, direct-site resolution, and
current-turn action verification; preserve RAM-only Incognito,
rotating service logs, IPv4/socket recovery, the Chrome lock, creator identity, and silence.
Keep strict saved-history/fact amnesia, frontend stale-view guards, and nonblocking
log-lock recovery in future changes.
Keep exact 11-character ID boundaries and first-valid-result ordering when changing media lookup.
Preserve explicit platform selection, native-search limits, and natural final replies
with truthful failure handling and the empty-success fallback.
Update README and this save state when complete.
Commit reviewed source changes and push to private `origin/main`; continue excluding
local memories, credentials, logs, generated apps, and conversation screenshots.

Manual voice latency/pacing benchmarks and the native
Dock notification desktop acceptance check remain optional voice-mode work; they must
not run during a silent task.

## Architecture

```
MAXIMUS/                        # workspace root
├── AGENTS.md
├── .cursor/rules/context-preservation.mdc
└── Maximus/                    # project root (run: python3 -m app.main)
    ├── README.md
    ├── MaximusUI.app/          # Generated native text-command app for the Dock
    ├── requirements.txt        # Voice deps: mlx-whisper, pyaudio, numpy, scipy
    ├── .venv/                  # Voice virtualenv (~1.2 GB, not for version control)
    ├── app/main.py             # CLI + silent IPC daemon + optional voice + idle optimizer
    ├── app/web_ui.py           # Loopback FastAPI/Jinja2 session chat + markdown/highlighting
    ├── app/desktop.py          # Main-thread framed Cocoa window; IPv4 server worker
    ├── app/desktop_hotkey.py   # Background chord monitor, hide/Dock/menu lifecycle
    ├── app/desktop_services.py # Silent restoration/restart/complete quit workers
    ├── dist/Maximus.app/       # Generated standalone chat client, private runtime excluded
    ├── utils/memory.py         # Sessions/messages CRUD and legacy migration
    ├── core/assistant.py       # MaximusAssistant: commands → LLM + tool loop → SQLite
    ├── core/swarm_packs.py     # Immutable industry pack loader (256 personas each)
    ├── core/evaluation.py      # Phase 26 held-out evaluation, calibration maps and baselines
    ├── utils/evaluation_reports.py  # Phase 27 stdlib-only read-only evaluation report reader
    ├── scripts/run_real_benchmark.py  # Phase 27 real-dataset benchmark CLI (256 personas)
    ├── core/watchlist.py       # Phase 28 approved local-file watches, rule crossings, briefings, scheduler
    ├── ui/static/watchlist.js  # Phase 28 Watchlist & Briefings HUD drawer
    ├── core/credibility.py     # Phase 29 two scales: 0.5-neutral score and 1.0-neutral live reliability multiplier
    ├── core/outcomes.py        # Phase 29 explicit outcome resolution and read-only diagnostics (daemon side)
    ├── scripts/resolve_outcome.py  # Phase 29 resolve/status CLI (one-line JSON)
    ├── ui/static/reliability.js    # Phase 29 Persona Reliability HUD drawer
    ├── utils/export.py         # Private atomic Markdown/HTML executive reports
    ├── data/personas/          # Three versioned industry templates; other data stays private
    ├── data/exports/           # Generated private commercial reports, excluded from Git
    ├── core/commands.py        # Built-in commands (help, time, date, clear)
    ├── core/persona.py         # Neutral persona and conservative address cleanup
    ├── utils/features.py       # Versioned imports, pinned tools, atomic architecture inventory
    ├── features/               # Self-contained FEATURE scripts + authoring contract
    ├── models/llm.py           # SYSTEM_PROMPT, streaming query_ollama(), unload_model()
    ├── voice/stt.py            # Mic capture, Whisper small.en STT, fuzzy wake/sleep + echo-first filter
    ├── utils/tts.py            # Clause TTS, media-only pause/resume, `say -a` routing; no volume changes
    ├── utils/ipc.py            # User-only Unix socket for silent daemon text commands
    ├── scripts/                # start_background.sh, install/uninstall_autostart.sh
    │   ├── text_mode.py        # CLI / REPL IPC client
    │   └── build_ui_app.sh     # Native osacompile Dock-app builder
    ├── scripts/build_desktop_app.sh # Signed frontend bundle + standard native plist
    ├── scripts/generate_desktop_icon.py # Original PNG → sips/iconutil ICNS
    ├── scripts/install_desktop_app.sh # Guarded rebuild/install with rollback
    ├── scripts/install_desktop_shortcut.sh # Persistent Desktop app access
    ├── logs/                   # Daemon log + per-service com.maximus.*.{out,err}.log
    ├── utils/tools.py          # 17 built-in schemas + dynamic features, app/media/memory/system dispatch
    ├── utils/mac_automation.py # Playback, open/close/install tools; master-volume actions disabled
    ├── memory/db.py            # SQLite connection + legacy memory API facade
    ├── memory/memory_manager.py # SQLite durable fact bank
    ├── data/                   # Runtime data (maximus_memory.db, memory_bank.db)
    ├── tests/test_triggers.py  # 110-case fuzzy matching corpus
    ├── tests/test_evaluation.py # Leakage, calibration, determinism and isolation checks
    ├── tests/test_voice_loop.py # Echo, barge-in, and TTS chunker tests
    ├── tests/test_phase31_interruption.py # Phase 31 cancellation races, log attribution, HUD verdicts
    ├── tests/probe_support.py  # Phase 31 probe statistics, log attribution, power state, HUD criteria
    ├── tests/test_responsiveness.py # Phase 14 pacing, endpoint, and LLM-context tests
    ├── tests/test_volume_lock.py # Default-off policy, blocked volume actions, and TTS worker checks
    ├── tests/test_memory_bank.py # Durable-fact memory checks
    ├── tests/test_text_ipc.py  # Unix-socket text transport checks
    ├── tests/test_ui_app.py    # Compiled Dock-app worker and isolated IPC checks
    ├── tests/test_mac_automation.py # GUI activation/focus checks
    ├── ui/                     # templates/chat.html + static/chat.css and chat.js
    ├── config/launchagents/    # Generated silent assistant/web plists
    ├── scripts/dev_watch.py    # In-process feature events + digest recovery; no restarts
    ├── scripts/install_local_services.py # Two-service installer; retires old restart watcher
    ├── requirements-web.txt   # Web renderer/server + watcher dependencies
    ├── requirements-dev.txt   # Web/test dependencies including httpx
    ├── requirements-desktop.txt # Optional pywebview/PyInstaller + web runtime
    ├── tests/test_desktop.py  # GUI-mocked/native-server lifecycle and shared-session checks
    ├── tests/test_sessions.py # Migration/session isolation/silent IPC checks
    ├── tests/test_web_ui.py   # HTTP + real isolated socket pipeline checks
    ├── tests/test_dev_watch.py # In-process watch exclusions/debounce/shutdown checks
    ├── tests/test_features.py # Live import/context/privacy/doc-gate/persona regressions
    ├── tests/test_app_scanner.py # Installed-app/site/native/system-control regressions
    └── docs/PROJECT_STATE.md
```

## Milestones

- [x] **Phase 31 — Ollama Abort Measurement & Power-Aware Native HUD Telemetry** (837 tests; matched interruption pair and native HUD measured on battery with Low Power Mode only; runner release is external to the client and stays open, normal-power 60 FPS unverified on the new code; signed install, self-test and silent restart verified; saved counts unchanged at 1/0/1)
- [x] **Phase 30 — Multi-Pack Counterfactual Stress Testing & Executive Report Export** (805 tests; isolated fixture smoke only, no real-model comparison, outcome or feed; signed install, self-test and silent restart verified; saved counts unchanged at 1/0/1)
- [x] **Phase 29 — Leakage-Safe Credibility Evolution & Regime Diagnostics** (752 tests; isolated fixture smoke only, no real outcome, feed or model run; signed install, self-test and silent restart verified; saved-chat count change under investigation)
- [x] **Phase 28 — Provenance-Aware Watchlists & Threshold-Triggered Briefings** (670 tests; isolated fixture smoke only, no real feed or model run; signed install, self-test and silent restart verified). **Phase 29 is next.**
- [x] **Phase 27 — Real-Dataset Benchmark CLI & HUD Reliability Drawer** (613 tests, synthetic fixtures only; run on a user-supplied dataset pending; signed install, self-test and silent restart verified).
- [x] **Phase 26 — Held-Out Evaluation & Confidence Calibration** (594 tests, synthetic fixtures only; real-dataset benchmark pending a user-supplied CSV/JSON; signed install and silent restart verified).
- [x] **Phase 25 — Autonomous Self-Optimization & Hyper-Refinement** (516 tests at release, 525 in the November 15 end-to-end audit, signed deployment and live telemetry verified).
- [x] **Phase 24 — Commercial Export, Industry Swarm Packs & HUD Polish: Maximus Core v1.0 Feature Complete** (494 tests, signed install, silent restart and live acceptance verified).

- [x] **Phase 1 — Core CLI assistant**: REPL loop, rule-based responses, built-in commands.
- [x] **Phase 2 — SQLite Persistent Memory**
- [x] **Phase 3 — Ollama LLM Integration**
- [x] **Phase 4 — Agentic Tooling & Function Calling Scaffolding**
- [x] **Phase 5 — Mac & App Automation (media, app launching, app install/update)**
- [x] **Phase 5.5 — Window/app/tab closing + auto-idle RAM optimizer**
- [x] **Phase 6 — Voice recognition, wake/sleep state machine, streaming interruption**
- [x] **Phase 6.5 — macOS auto-start daemon (LaunchAgent)**
- [x] **Phase 6.6 — Immortal daemon (deep sleep instead of exit) + `open_new_tab`**
- [x] **Phase 7 — Local TTS (streamed sentences), privacy log patch, wake sensitivity,
      clarification prompt**
- [x] **Phase 7.1 — Echo-loop prevention, true barge-in, clause TTS, relaxed persona**
- [x] **Phase 7.2 — Microphone mute + expanded sleep keywords and spoken cues**
- [x] **Phase 8 — Persistent Memory Bank**
- [x] **Phase 9 — Hybrid Text/Voice Daemon with silent execution**
- [x] **Phase 10 — Transcription accuracy (larger Whisper model)**
- [x] **Phase 11 — Audio ducking and output routing** (now media pause/resume only;
      automatic master-volume changes permanently disabled)
- [x] **Phase 12 — Log Rotation** (all three service logs: 10 MiB, three backups;
      0600 permissions, bounded lock recovery, and overlapping restart writers verified)
- [x] **Phase 13 — Native macOS UI & Dock Integration** (built and integration-tested;
      visual desktop acceptance check pending)
- [x] **Phase 14 — Responsiveness & TTS Pacing Optimization** (regressions pass;
      live latency/pacing measurement pending)

- [x] **Phase 16 — Local ChatGPT-Style Web UI & Session Memory** (implemented, migrated,
      tested, and deployed silently)
- [x] **Phase 17 — In-process Feature Hot Reload** (versioned imports, pinned request
      context, portable watchdog/recovery scans, last-good fallback, immediate atomic
      architecture records and neutral persona; old restart LaunchAgent retired)
- [x] **Native macOS chat client and Wi-Fi-independent lifecycle** (bundled Maximus.app,
      separate 8000/8001 IPv4 listeners, Unix socket pathname recovery, unconditional
      KeepAlive, bootstrap-race retries; visual acceptance awaits macOS permissions)
- [x] **Network/socket resiliency and Incognito Mode** (IPv4/proxy-free inference,
      dead-socket recovery, strict saved-history/fact amnesia, private RAM context,
      no private SQLite/fact storage, and frontend race isolation)

## Changelog

- 2026-12-27 — "In simple words": a plain summary above every result and card. 1,315 tests.
- 2026-12-26 — A suggested plan shows warnings beside numbers that are wrong, not from the data or not checked. 1,268 tests.
- 2026-12-26 — Memory search finds a record whatever the hour it was stored; reads after a write are faster. 1,241 tests.
- 2026-12-26 — What if and Suggest a plan from the search bar, chosen by the typed words and approved on the card. 1,233 tests.
- 2026-12-26 — "a day" in every wording is read as daily, other periods are kept or asked about; "Full prediction (slow)" shows only for Chat. 1,148 tests.
- 2026-12-25 — The monitor moved behind the Advanced row (closed on load, reports what it hides). 1,132 tests.
- 2026-12-08 — Room runs 4 and 5 (MacBook Air speakers and microphone, AC). Run 4 passed the live double-talk part
  (5 of 5, 0 false, every decision by the calibrated echo rules) but its replies were about as loud as the echo
  (mixtures 8 of 9, p95 552.82 ms). Run 5, with the same detector and criteria, passed every criterion (mixtures 6 of
  6, p95 54.13 ms; live 5 of 5, 0 false, p95 48.70 ms) and saved `data/voice_calibration.json` for that route. All
  three open acceptance rows are closed; the voice activation path still awaits one confirmation on the microphone
  before the `v1.0` tag. Saved counts 2/4/1.
- 2026-12-07 — v1.0 finish. Repair 12 (`021e86a`): the installed window's own controls (header −, links,
  **Calibrate Room Echo…**, banner Cancel) were dead because pywebview builds its api with `new Function`, which the
  HUD's policy blocks; a WebKit message handler replaces it. Repair 13 (`a5eab55`): per-decision diagnostics for room
  double-talk trials. Installed app rebuilt and checked; native HUD 60 FPS on normal power; the owner judged the
  100 ms interruption bound on Maximus's side (≤ 34 ms p95). Room run 3 failed (2 live false interruptions).
  944 tests.
- 2026-12-05 — Repair 11: "stop Maximus" over loud echo. Run 2's mixtures showed the decision waiting for pauses in
  Maximus's own reading. A calibration now stores the echo's 300 ms energy envelope (30 taps, safety factor, strict
  margin searched from 3 to 9 dB on the fit sentences, bounded validation); `PlaybackReference.near_end` and
  `StreamingVAD.feed` accept a slice clearly louder than the predicted echo. Uncalibrated behaviour unchanged. The
  double-talk prompts ask for the reading first. Simulator at the measured levels: every reply over the measured echo decided (22 of 22, p95 60 ms; before 2 of 22), 0 false interruptions on 13 held-out echo-only sentences, p95 100 ms with a ±3 dB drifting echo. 933 tests (`test_phase32_room_echo` 70); reinstall and silent restart verified; saved counts 1/0/1.
  Physical re-run pending.
- 2026-12-05 — First physical room runs (MacBook Air speakers and microphone, battery). Run 1 exposed that the
  playback reference started when `say` launched, about one second before it sounded, so Maximus interrupted itself
  4–10 times per sentence and the calibration could use no echo trial. `utils/tts` now anchors the reference at
  `say`'s first spoken-word highlight (`SPEECH_STARTED`); run 2 had 0 false interruptions but failed the 97 ms
  decision limit for "stop Maximus" over loud echo (127 / 547 ms p50 / p95) and had 2 of 5 usable live double-talk
  trials. Nothing was saved. 926 tests; reinstall and silent restart verified; saved counts 1/0/1.
- 2026-12-05 — Phase 32 and whole-product audit (v1.0 release candidate, untagged). Explicit, foreground room echo
  calibration (`voice/room_calibration.py`, `app/desktop_calibration.py`, the **Calibrate Room Echo…** menu item, fixed
  `voice.echo.CRITERIA`, 56 simulation tests; no physical run yet). Audit repairs: local generation budgets (90 s to the
  first token, 15 s stall, 150 s per generation, 240 s per turn, 300 s for chat and confirmation clients) with a
  distinct timeout reply instead of "Ollama unreachable"; byte-accurate event trimming so confirmation receipts and
  prompts are never lost; `open_target` refuses runnable files; the confirmation endpoint returns 503 and the HUD no
  longer invites a duplicate; the graph writer restarts after a failed batch; retrieval caches queued-node embeddings
  (flood p95 185 → 85 ms); count-only log lines for saved-chat deletion and retention; four script-style test modules
  now run. 919 tests; signed install, self-test, calibration preflight and silent restart verified; saved counts 1/0/1.
- 2026-12-05 — Phase 31: Ollama abort measurement and power-aware native HUD telemetry. `models/llm.py` drops a
  chunk parsed after its request was cancelled before it reaches `on_text`, the reply or a tool call, turns a chunk cut
  by the cancel's own shutdown into `GenerationCancelled`, never delivers a completion that races a cancel, and bounds
  the TCP connect to 2 s; `models/runtime.py` `OLLAMA_ORIGIN`; `ui/static/hud.js` bounded per-stage callback/draw
  telemetry (`__MAXIMUS_HUD_TELEMETRY__`, `callback_fps`); `scripts/benchmark_live_pack.py` owned/shared local servers
  with memory guards; `tests/probe_support.py`, rewritten `tests/check_native_barge_in.py` and
  `tests/check_native_hud_cadence.py`, `tests/test_phase31_interruption.py` (32) and `tests/check_hud_cadence.js`.
  Matched interruption pair on battery with Low Power Mode: client side done within 3 ms, runner slot release
  447 / 504 ms (p50 / p95) after the trigger, set by the llama-server runner and unchanged by the client. Native HUD under
  Low Power Mode: 30 Hz callbacks, every one drawn; normal-power 60 FPS unverified on the new code. 837 tests; signed
  install, self-test and silent restart verified; saved counts 1/0/1.
- 2026-12-04 — Phase 30: multi-pack counterfactual stress testing (`core/stress.py`, `ConversationalPipeline.compare`,
  `core/swarm_jobs.py` comparison jobs, `stress_*` IPC and `/api/stress/comparisons*` routes, a MULTIVERSE MONITOR >
  Stress Test drawer). A validated, versioned request with allowlisted numeric shocks and units is run for
  `finance`, `defense` and `supply_chain` (256 personas each, one baseline per pack, one random stream per pack,
  frozen cutoff-correct weights, one ballot source per pack, sequential and cancellable) into a pack-by-scenario
  matrix (support-share change in percentage points, consensus flip, participation, personas changed, material
  disagreement, missing data never shown as zero). Runs are hypothetical: separate ledger, `provenance.hypothetical`,
  refused by the resolver, nothing written to live evidence, chats, watches or the graph. The exporter renders the same
  immutable comparison to deterministic Markdown and offline HTML (atomic, concurrent-safe, confined, never for
  Incognito). Also: the Phase 29 duplicate-resolution timestamp fix and test isolation of the existing suite from real
  stores. 805 tests; signed install, self-test and silent restart verified; fixture smoke only; saved counts 1/0/1.
- 2026-12-04 — Phase 29: explicit, append-only outcome resolution (`scripts/resolve_outcome.py`,
  `core/outcomes.py`) scores each persona only against the target its own decision froze (job
  route `forecast` or a watch `horizon_seconds`), with point-in-time eligibility (acceptance at or
  before a later cutoff, inclusive; observed strictly after the decision). Live evidence feeds a
  bounded reliability multiplier (0.5 to 1.5, 1.0 neutral, 90-day half-life, 10 neutral
  pseudo-observations, regime estimates pooled toward the persona's own rate) kept separate from
  the legacy 0.5 score; a vote is `credibility x multiplier x confidence`, applied once, and the
  multiplier basis is frozen in the replay provenance. A decision with no evidence and no target
  keeps its Phase 28 replay ID. Read-only `/api/credibility/*` routes, matching IPC operations and a
  Persona Reliability drawer (Incognito decided before any store access); `data/agent_credibility.db`
  is created only by the first resolution. 752 tests; signed install, self-test and silent restart
  verified; fixture smoke only. The saved-chat count changed from 2/126/1 to 1/0/1 for a cause not
  established (recorded in the Phase 29 status).
- 2026-12-04 — Phase 28: opt-in watches on approved local CSV/JSON files (`core/watchlist.py`,
  `data/watchlist.db`): provenance-validated rows (timezone-aware `observed_at <= available_at`),
  baseline adoption without backlog, `cross_up`/`cross_down`/`delta` rules with re-arming, late
  arrivals ingested but never evaluated, delta ingestion through `AsyncGraphWriter`, stable trigger
  identities and a durable cursor so polls, reconnects, retries and restarts yield one briefing. A
  trigger runs the 256-persona simulation through the existing job admission with foreground and
  memory deferral and publishes a replay-linked briefing (consensus, top dissent, weights, feed
  provenance) over Unix IPC and authenticated SSE into a new HUD drawer. Incognito performs no feed
  read or write. 670 tests; signed install, self-test and silent restart verified; fixture smoke only.
- 2026-12-04 — Phase 27: `scripts/run_real_benchmark.py` validates a local CSV/JSON (increasing timestamps,
  outcome after decision, enough rows) and runs the 256-persona held-out evaluation with isolated
  ledgers and atomic publication. New read-only `GET /api/evaluation/reports[/{id}]` routes (stdlib
  `utils/evaluation_reports.py`, safe reads, Incognito `[]`) feed a collapsed Calibration & Reliability HUD
  drawer. Also fixes a sandbox memory-watchdog race, makes the desktop self-test check the reports
  directory, and restores the Desktop shortcut. 613/613 tests; fixture results only.
- 2026-12-03 — Phase 26: `core/evaluation.py` versions datasets and splits them chronologically
  with purge and embargo, fits histogram-binning or split-conformal maps on the calibration
  window only, and scores held-out windows against persistence and calibration-window
  baselines in isolated credibility ledgers. Reports are deterministic. Also adds the shared
  atomic report publisher, an export view and 17 tests (594/594). Results are synthetic only.

- 2026-11-15 — Cross-phase audit passed all 525 tests and all six terminal gates. Added
  the missing pull and graph traversal paths, aggregate swarm publication, shared model
  configuration and idle speech-worker retirement. Recorded the installed app's RAM,
  interruption timing, socket-to-HUD delivery and final process hygiene above.

- 2026-11-13 — Phase 25: adaptive resource admission, bounded temporal graph compression,
  256-agent particles and cubic divergence telemetry. All 516 tests, signed installation
  and the required assistant restart passed.

- 2026-11-13 — Phase 24 / Maximus Core v1.0 Feature Complete: three 256-agent industry
  packs, dynamic live/replay configuration, safe executive Markdown/HTML export and
  polished telemetry HUD. All 494 tests, signed install, required kickstart, native,
  privacy, WebGL and export rendering checks pass. Verified 256-agent pack/replay exports,
  11/11 socket metrics and authenticated SSE; services silent 1/0/0. No sudo.

- 2026-11-13 — Phase 23 extension: deterministic Nexus branches, temporal credibility
  ledger, baseline-only evolution, Evolution & Accuracy Reports and live Butterfly HUD
  telemetry. All 474 tests (37 replay cases), signed install, required kickstart, native,
  privacy and WebGL checks pass. Verified 11/11 live metric packets and authenticated SSE;
  demo evidence is separate, worker workspaces empty, services silent 1/0/0. No sudo.

- 2026-11-13 — Phase 23: Deterministic Backtesting & Replay Engine. Added the missing local
  ingestion/temporal graph prerequisites, isolated deterministic reference-agent replay,
  rollback and atomic local accuracy reports. All 463 tests (26 new replay cases), signed
  installation, kickstart and silent IPC/native/privacy/HUD checks pass. Generated the
  final three-tick/256-agent report; no new dependency, model request, audible output or sudo.

- 2026-11-12 — Phase 21: User-Space Sandboxed Agent Execution Mesh. Added disposable,
  monitored Python workers with mandatory native restrictions, RAM-only inputs, owned
  SIGKILL/reaping and structured swarm receipts. Fixed native process-inspection policy
  after a failing escape probe; 25 new cases, 437 total tests pass. Required full-suite →
  signed app install → kickstart sequence succeeded, followed by silent IPC/native,
  frontend privacy and WebGL checks. No sudo, Docker, new package or schema change.
- 2026-11-12 — Voice process-safety review: contain progress callback failures, kill
  owned groups on wait failures/leader exit, and verify child reaping with silent fixtures.
  All 412 tests pass; signed native installation and silent assistant restart completed.
  Unix/native/HUD/privacy checks pass. The user resolved project-only write conflicts by
  allowing necessary test/install/runtime files; no sudo was used.

- 2026-11-11 — Follow-up voice review: added queued-clause runtime override and
  isolated-energy-spike regressions. All 408 tests passed; repeated native installation,
  assistant kickstart, silent Unix telemetry, native self-test and HUD/privacy checks.
  Runtime implementation and 16 protected source hashes remain unchanged.

- 2026-11-11 — Voice System Upgrade: Deep Male Voice & Loop Prevention Engine.
  Added lazy Tom/installed-male fallback and dynamic overrides, 500 ms playback-tail
  guarding, onset-required controls, capture-time echo snapshots and frozen word-prefix
  history. All 406 regressions, 11 frontend checks, 168 trigger cases, fake-voice checks,
  headless HUD and installed self-test pass. Signed native app installed; restored and
  kickstarted the silent assistant; owned Unix telemetry verified. Protected memory,
  swarm, persona/assistant, IPC, Chrome and HUD sources unchanged. Native acoustic
  acceptance remains optional; Phase 21/22/24 components were absent from this checkout.

- 2026-10-19 — Graceful Signal Shutdown and Thread Safety & Freeze Fix: bounded
  signal/Cocoa termination, tracked subprocess groups, nonblocking native startup,
  daemon workers, strict HTTP/IPC deadlines and busy/backpressure handling. Preserved
  native HUD, Unix protocol/path, scanner, Offline-First routing and privacy. Native
  signal tests caught and fixed SystemExit crossing PyObjC; signed 1.2.1 installed,
  315 Python/nine frontend/native termination checks pass. Live sessions remain intact.

- 2026-10-14 — Integrated the supplied Three.js particle/nucleus/ring/satellite scene
  into the compact native HUD header. Bundled pinned runtime/license and CSP shim;
  added bounded rendering, scoped pointer input and GPU-failure fallback. Preserved
  every existing DOM ID, chat handler and HTTP/Unix IPC path. Browser rendering,
  fallback, responsive layout and privacy regressions pass; README/save state updated.

- 2026-10-12 — Adapted supplied Stitch design into the local spatial HUD. Preserved
  chat handlers/transport and strict Incognito; added public control-ID compatibility,
  native focus fallback and dependency-free decorative 3D projection. 69 focused
  Python tests, nine frontend race checks and isolated responsive browser checks pass.
  Updated README and save state; retained the existing dynamic-feature timestamp.

- 2026-10-08 — Deployed bounded Ollama auto-revive and Offline-First routing, including
  native-first legacy opener gates. Restored traffic lights/Dock access, removed rumps,
  isolated pynput to a daemon thread, retained hide/quit behavior and installed signed
  Maximus 1.2.0 with generated AppIcon.icns. All 303 regressions, nine frontend checks
  and standalone silent checks pass; live native-to-Unix Incognito leaves DB counts
  unchanged. README and retention roadmap updated; global shortcut awaits user grants.

- 2026-10-07 — Installed the signed standalone native client as `/Applications/Maximus.app`,
  made Applications the primary documented entry, and fixed its CSP-blocked link bridge
  with raw `run_js`. Twenty desktop checks, signature/self-test, installer target
  protections and live private native-to-Unix transport pass. No audio/TTS or daemon restart.

- 2026-10-07 — Added real-time installed-app discovery, typo/alias resolution and native-
  only `open_mac_app`, with app/site tool-call disambiguation and preserved legacy APIs.
  Appended neutral macOS intent guidance and added fixed dark/light/toggle/sleep controls
  while retaining the permanent volume lock. All 197 Python and nine frontend checks pass;
  macOS automation is mocked and four new scripts compile without execution. Zero audio/TTS.
- 2026-10-07 — Replaced feature-triggered service restarts with isolated dynamic imports,
  request-pinned tool snapshots and an in-process watcher. Every successful integration
  records architecture atomically before publishing. Added the private-safe `text_stats`
  feature, manifest contract and neutral core persona; preserved built-in tool paths,
  strict Incognito, Chrome/media routing, memory, log rotation and silence. All 178
  Python regressions, nine frontend checks and guarded standalone checks pass. Live
  add/update/invalid-save/delete operations preserved PID/socket, mid-turn handler
  version and private RAM context; DB counts were unchanged. Legacy watcher retired.
- 2026-10-07 — Built the standalone native chat client with main-thread Cocoa GUI and
  a background FastAPI server, isolated on port 8001 from the web LaunchAgent's 8000.
  Added missing-socket pathname recovery, unconditional network-independent KeepAlive,
  and bounded launchd bootstrap retries. Preserved all core/tool/Incognito/media/logging
  behavior. All 161 Python regressions and nine frontend checks pass; native HTTP/Unix
  Incognito checks leave DB counts unchanged. Bundle signature/relocation checks pass;
  actual screen inspection is blocked by pending macOS permissions. Zero audio/TTS.
- 2026-10-07 — Completed strict Incognito amnesia and hardened Phase 12 rotation for
  restart locks. Private retrieval/storage helpers are bypassed, native tool paths stay
  intact, and delayed saved-history/private replies cannot leak into a new private view.
  Shared rotating logs add nonblocking locks, active-file reopen, and bounded RAM retries.
  All 132 Python regressions and nine frontend race checks pass with zero audio/TTS.
- 2026-10-07 — Added two-argument `play_media` for YouTube, YouTube Music, Spotify,
  and Apple Music, with enforced current-request platform selection. Fixed raw tool-text
  parroting and empty/placeholder final replies while preserving execution verification,
  nonfatal failures, Incognito isolation, existing native tools, and silence. All 122
  regressions pass; native/browser launches remain mocked during testing.
- 2026-10-06 — Revalidated backend-only YouTube extraction and tightened ID end-boundary
  checks without altering valid-result order. All 102 regressions pass; read-only live
  lookup succeeds. Restored the missing silent assistant LaunchAgent, completed the
  requested kickstart, and started the existing Ollama service. Zero audio/TTS emitted.
- 2026-10-06 — Uploaded reviewed source to private `snr2006/Maximus`, verified owner,
  private visibility and matching initial remote commit, and configured `main` tracking.
  Added source-only exclusions and documented GitHub clone/setup/update commands.
  Local memories, credentials, logs, generated apps and screenshots were not uploaded.
- 2026-10-06 — Replaced YouTube DOM-click autoplay with bounded Python HTML/regex
  video-ID extraction followed by a direct Chrome watch link. Added embedded-result
  fallback, checked AppleScript with Chrome-only LaunchServices fallback, resource/error
  handling, and runtime correction of missing media intent. All 101 regressions pass;
  live backend lookup verified without audio. README/save state document actual behavior
  and external reliability limits rather than claiming guaranteed playback.
- 2026-10-06 — Implemented three-tier runtime browser permissions and prompt boundaries,
  preserved native tools, and matched completion evidence to launch/research intent.
  Known brands/domains open directly; ambiguous/malformed web targets use Google.
  Named music/video uses YouTube with a guarded, nonfatal AppleScript autoplay attempt.
  Added tier/autoplay regressions and updated Chrome/router expectations, README,
  and project save state. Verification remains strictly silent.
- 2026-10-05 — Added the universal music/video/website `smart_open` router with encoded
  searches and Chrome-only LaunchServices execution. Enforced fresh action-tool results,
  blocked fabricated completion replies, preserved failures/receipts, and buffered
  unverified LLM text across modalities. Applied important 800px width locks to all chat
  layers; verified a live portal search, responsive layout, and silent deployment.
- 2026-10-05 — Repaired bare website/domain routing and URL normalization; switched
  the primary URL opener to Chrome activate/open/activate AppleScript, with a quiet,
  bounded Chrome-only fallback. Applied the exact viewport lock, fixed body boundaries,
  800px full-height chat column, and 16px body/input/textarea typography. README and
  project state updated; earlier 850px layout measurements are historical.
- 2026-10-05 — Refined the web UI with centered 850px history/composer limits, readable
  16px text, quiet glass/depth, tactile controls, and brief new-message animation.
  Added a persistent Light/Dark switch with pre-paint local theme initialization,
  themed syntax highlighting, cross-tab sync, and reduced-motion support. Frontend-only
  deployment requires a browser refresh. README and project state updated.
- 2026-10-05 — Fixed network/socket failure paths, implemented Phase 12 rotation for
  daemon/web/watcher output, and added RAM-only Incognito chats. Regenerated silent
  LaunchAgents with native log descriptors disabled; private fact tools/transcript
  logging are blocked. All 58 regressions pass, including real rotation and recovery;
  live private generation/context left SQLite unchanged. README and save state updated.
- 2026-10-05 — Completed Phases 16/17: local dark session chat UI, lossless 297-row
  SQLite session migration/backup, session-aware silent JSON IPC, watchdog hot reload,
  and three silent login services. Started the existing Ollama service and verified
  local model generation, thread context, highlighted code, and browser copy. Fixed
  the inherited Ollama startup wait for immediate
  silent IPC reload. Focused tests, existing Dock/text/voice regressions, and live browser/
  daemon/watcher checks pass. README and project state updated.
- 2026-10-04 — Hard-stripped all remaining master-volume AppleScript, removed volume
  actions from the LLM schema, and rejected stale volume calls. Set `MAXIMUS_DUCK=0`
  in Python, wrapper, and LaunchAgent; hardened/shared every `say` command. SIGKILLed
  stale PID 77941 and reloaded PID 78980 with the new policy. Unit/automation/voice tests
  pass; live volume stayed at 31% through normal speech and interruption. README updated.
- 2026-10-04 — Permanently disabled system-volume reduction/restoration during TTS per
  user preference. Removed the volume fallback, stored volume state, and unused volume
  helpers. `MAXIMUS_DUCK=1` only pauses/resumes playing Spotify/Music. Updated startup
  message, tests, README, and project state. Automation and voice-loop suites pass;
  running daemon still needs restart to load the change.
- 2026-10-04 — Phase 14: reduced speech hangover to 0.48 s; added short-clause merging
  with one-clause lookahead; capped saved LLM history at six messages while retaining
  active tool exchanges; set `num_ctx=4096` / `temperature=0.1`; moved prompted
  honorifics to sentence starts. Ten new tests, existing voice-loop groups, and all
  168 trigger cases pass. README and project state updated; daemon restart/live check pending.
- 2026-10-04 — Phase 13: added `scripts/build_ui_app.sh` and compiled/signed the
  project-root `MaximusUI.app`. The Dock app prompts natively, sends silent commands
  through the existing text client in the background, and posts responses/errors as
  native notifications. Added 5 passing isolated integration tests and README usage
  instructions. Visual desktop verification awaits Computer Use permission/manual use.
- 2026-10-04 — Documentation rule: `AGENTS.md` now requires `README.md` to be updated
  alongside every completed user-facing, setup, configuration, command, architecture, or
  roadmap change. README documents the same maintenance commitment.
- 2026-10-04 — Autonomous fallback chain: OPEN now tries LaunchServices, Spotlight, a
  canonical web-service mapping, and finally Google search without returning an early local
  miss. INSTALL now tries Homebrew casks, the Mac App Store, and a bounded DMG/PKG web
  verification before its stable all-tiers-exhausted diagnostic. The LLM system/tool policy
  requires applicable system and web fallbacks before it reports failure.
- 2026-10-04 — Phase 11: `Speaker` ducks background audio (pause Spotify/Music
  or lower system volume to 18%) before speaking and restores it when the queue
  drains or `stop()` barges in. `MAXIMUS_AUDIO_DEVICE` adds `say -a`. Banner v0.10.
  **Superseded:** automatic volume changes have since been permanently removed;
  only media pause/resume remains.
- 2026-10-04 — Phase 10: default Whisper model is now
  `mlx-community/whisper-small.en-mlx` (was `whisper-base.en-mlx`). 16 kHz numpy
  capture is unchanged. `MATCH_THRESHOLD` stays 0.65. Override with
  `MAXIMUS_WHISPER_REPO` or `--whisper-repo`. Banner v0.9. Transcription-accuracy
  phase complete.
- 2026-10-03 — GUI automation: `open_app` and `open_new_tab` now use explicit
  AppleScript activation with frontmost-app verification and an `open → activate` retry;
  permission failures are returned as errors rather than reported as success.
- 2026-10-03 — Universal opener: added `open_target` for explicit URLs, existing local
  files/folders, and app names; registered it with the LLM and loaded the regenerated
  LaunchAgent with `LimitLoadToSessionType=Aqua` verified by `plutil`.
- 2026-10-03 — Phase 9: added a `0600` local Unix socket, silent text client, and
  microphone-only hard mute. Text requests keep executing tools and return replies after
  audio is disabled; `enable microphone` restores the listener.
- 2026-10-03 — Phase 8: added `memory/memory_manager.py`, an independent SQLite fact
  store at `data/memory_bank.db`; added `remember_fact`/`recall_facts` tool calls,
  request-scoped fact context, and the proactive memory directive. Memory-bank tests,
  trigger corpus, and voice-loop tests pass.
- 2026-10-03 — Phase 7.2: initially added a process-exit hard mute, sleep cue
  "Entering background standby, Boss.", expanded mute/sleep phrase lists, and
  `PHRASE_ANCHORS` so `cut the cake` ≠ `cut the mic`. Phase 9 supersedes the mute
  exit behavior with microphone-only shutdown.
- 2026-10-03 — Phase 7.1: `currently_speaking()` + aggressive echo-first filter
  (hallucinations while talking are dropped), barge-in (`stop`) SIGKILLs `say`,
  clause-level TTS chunking (`,:;` / newlines), persona titles used sparingly.
  New `tests/test_voice_loop.py`. Daemon kickstarted onto v0.8.1.
- 2026-10-03 — Phase 7: `utils/tts.py` (streamed sentence TTS via `say -v Daniel`,
  interruption kills `say` in 0.004 s), privacy patch (no transcripts printed anywhere;
  replies withheld from the daemon log), `MATCH_THRESHOLD` 0.72 → 0.65 with a new
  precision gate (110/110 preserved), `CLARIFICATION_PROMPT`, and echo suppression so he
  does not act on his own voice. Daemon kickstarted onto v0.8.

- 2026-10-03 — Phase 6.6: quit phrases now deep-sleep instead of exiting (no `os._exit`
  on any voice/typed path), `open_new_tab` tool added (8 tools), noise filter for active
  transcripts. Daemon kickstarted onto the new code.
- 2026-10-03 — Phase 6.5: LaunchAgent (`com.maximus.assistant`), three scripts in
  `scripts/`, daemon-aware idle release. Agent installed and running.
- 2026-10-03 — Phase 6: `voice/stt.py` fuzzy wake/sleep matching (110/110 corpus),
  streaming `query_ollama` with mid-generation cancellation, `AssistantState`,
  Boss/Sire persona, `requirements.txt`, `tests/test_triggers.py`.
- 2026-10-03 — Phase 5.5: `close_app_or_window` tool, `unload_model()`, idle watchdog.
- 2026-10-03 — Phase 5 complete: `utils/mac_automation.py`, 4 new tools, README updated.
- 2026-10-03 — Phases 3 + 4 complete: Ollama client, tool registry, tool-calling loop, README.
- 2026-10-02 — Ollama installed and running; `qwen2.5:14b` pulled.
- 2026-10-02 — Context preservation rule + `AGENTS.md`; this file restructured.
- 2026-10-02 — Phase 2 complete: SQLite persistent memory.
