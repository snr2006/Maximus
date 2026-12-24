# Seed input plan

Approved 2026-12-24. Branch `seed-input`, cut from `main` at `727c5d2`. The owner merges and pushes.

**Goal:** pick a pack from a dropdown in the search bar, paste data, check what Maximus understood, and run that pack's
256 personas. Only the way input gets in changes.

**Seed data** is the real situation the personas reason about. **Random seed** is a whole number that makes a run
repeatable. They are never the same thing.

## Fixed rules

- `core/swarm.py` and `core/backtest.py` are not edited. Persona definitions, scoring, models and past results stay the same.
- Existing panels and Chat behave exactly as before. Nothing existing is restyled, moved, renamed or grouped.
- Everything stays on this Mac: no new network calls and no new dependency without asking.
- Pasted data is only ever data. It never enters the chat command path and can never trigger a tool.
- `data/pack_replay.db` and its temporary files are git-ignored. No real user data is committed.

## How a run works

- **Entry point:** `SwarmOrchestrator.run_pack`, unchanged, called by a new `pack` background job. All 256 personas vote once.
- **Weights:** every persona counts equally; a vote is weighted only by its own confidence. The Persona Reliability scores
  are not read or changed.
- **Pack version:** packs have no version number, so the pack's SHA-256 is saved with the run.
- **One run at a time per chat.** Leaving the chat, switching Incognito or reloading cancels it, as Lead Persona does.
- **No substitute results.** If the local model is unavailable, the run fails and says so.

## Review card

- Shows pack, input type, metrics, values, units, dates, brief, question, random seed and anything missing. Every field is
  editable, and nothing runs until Run is pressed.
- Shows the **exact final text** sent to the personas, and lists every row, column or passage as used or left out, with the
  reason. The engine shortens text over 1600 bytes without saying so, so the builder never produces more than that.
- The server rebuilds the text from the approved fields and refuses to run if it differs from the text that was shown.
- Personas can only answer support, oppose or uncertain, so the card asks for a statement to vote on.
- Never guessed: units, dates, values, metric names. Several rows, or a cutoff, require a timestamp with a time zone on
  each row. Rows after the cutoff are never used.

## Results

- **On screen:** vote counts, scores, and persona quotes shown as plain text.
- **Sent to Chat:** only pack, metrics, values, vote counts and scores. Never quotes, the brief, the question or the pasted text.
- **Replay** always shows the saved result: no translator, no personas.
- **Run again** puts the saved fields back in the review card. The screen says the same random seed can still give a
  slightly different result.
- **Saved:** approved fields, pack, pack version, random seed and result, in `data/pack_replay.db`. Cancelled runs, and runs
  where a persona could not be reached, are not saved. Incognito saves nothing.

## Files

| File | Change |
|---|---|
| `utils/seed_readers.py` (new) | One small reader per format: bytes in, table rows or text out |
| `core/seed_input.py` (new) | Translator, validation, final text, used and left-out lists |
| `core/pack_runs.py` (new) | Runs a pack, builds the result, saves and replays it |
| `core/swarm_packs.py` | Adds a list of the valid packs in the folder; `load_pack` behaves the same |
| `core/swarm_jobs.py`, `utils/ipc.py`, `app/web_ui.py` | A `pack` job kind and its routes |
| `ui/static/pack.js` (new), `chat.html`, `chat.css` | The new controls only |
| `app/desktop.py`, `tests/check_e2e_deployed.py` | Add `pack.js` to the bundled-file checks |
| `lead.js`, `stress.js`, `chat.js` | Part 5 only: warnings before a run is cancelled |

## Visible UI changes

Always visible: a Chat/pack dropdown in the search bar's bottom row.

With a pack selected: a different placeholder, a "256 personas" note, a data box with an input type selector (a file button
and drop area in part 5), the review card with the random seed under its own small Advanced toggle, and Saved runs.

During and after a run: "N of 256" with Cancel, a structured result message in the chat, a result card with quotes, Replay
and Run again, and (part 5) a warning before anything that cancels a run.

## Build order

Each part has tests, a full suite run and one commit.

1. Dropdown, with Chat unchanged
2. CSV and JSON input, plus the review card
3. Running a pack, saving, replay, progress and results. **Stop here so the owner can try it.**
4. Plain text through the translator. The local model returns structured fields, checked against a strict schema; any number
   not present in the text is refused and asked for. Text too long for the brief is searched in memory with the existing
   GraphRAG code, and the card shows which passages were used and left out.
5. File drop, warnings and error handling
6. Later, not started: more file types

## Part 6: more file types (design only)

A reader takes a file's bytes and returns either table rows or text. The translator and review card never know which
format it came from, so a new format is one function and one entry in `READERS`.

| Format | Returns | Library | Installed? |
|---|---|---|---|
| CSV, JSON | rows | Python standard library | yes (parts 2 and 5) |
| TXT, Markdown | text | Python standard library | yes |
| Word `.docx` | text and tables | standard library (`zipfile`, `xml.etree`) | yes |
| Excel `.xlsx` | rows from one chosen sheet | standard library, same approach | yes |
| PDF with text | text | Apple PDFKit through `pyobjc-framework-Quartz` | yes |

- **No new library is needed.** The likeliest exception is Excel, which stores dates as plain numbers plus a format. If that
  proves unreliable, ask before adding `openpyxl` (free, local, not installed).
- Readers live in `utils/` so the web process can read a large file itself and pass on only the extracted text.
- Limits on file size, unpacked size and page count. Macros, formulas, links and embedded files are never run or followed.
- A PDF without readable text gets a clear message. Scanned PDFs and images are out of scope.
- To check then: PDFKit works inside the packaged Mac app.

## Measured before building

Eight supply chain personas voted on "Switch to the backup supplier now." with a detailed brief (14-day delivery, 10 days
late, 21 days of stock, 200 units a day, backup at 5 days and 15% more). All 8 voted support, confidence 0.90 to 0.95. An
earlier brief with almost no facts gave 8 "uncertain" votes, so the amount of detail matters.

Recorded full runs took 28 to 34 minutes: 256 calls, about 235 to 654 tokens in and 32 out each, which Ollama served one
after another in the sample.
