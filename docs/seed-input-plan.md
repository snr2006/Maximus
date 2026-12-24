# Seed input plan

> The page layout and the file readers described here were replaced by [simple-input.md](simple-input.md). The rules, the run,
> the saved results and the safety limits below still apply.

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
- **Sent to Chat:** only pack, the statement voted on, the accuracy warning, calculated facts, metrics, values, vote counts and
  scores. Never quotes, the brief, the question or the pasted text.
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

## Part 6: more file types (design only, not built)

A reader takes a file's bytes and returns either table rows or text. The translator and review card never know which
format it came from, so a new format is one small function of its own and one entry in the reader list. Text goes through
the same plain-text path (figures only reach the personas); tables go through the same column checks as CSV.

| Format | Reader | Returns | Library | Installed? |
|---|---|---|---|---|
| TXT | `read_text` (built in step 4) | text | Python standard library | yes |
| Markdown | `read_markdown`: drop markup, keep the words and pipe tables | text | Python standard library | yes |
| Word `.docx` | `read_docx`: paragraphs and tables from `word/document.xml` | text and tables | `zipfile`, `xml.etree` | yes (standard library) |
| Excel `.xlsx` | `read_xlsx`: one sheet the user picks, shared strings and dates | rows | `zipfile`, `xml.etree` | yes (standard library) |
| PDF with text | `read_pdf`: text of each page | text | Apple PDFKit (`pyobjc-framework-Quartz`) | yes, but only because `pywebview` pulls it in |

- **No new download is needed.** PDFKit is in the environment as a dependency of `pywebview`. Building the PDF reader would
  mean declaring it in the requirements, so ask first. Excel stores dates as numbers plus a format; if reading that with the
  standard library proves unreliable, ask before adding `openpyxl` (free, local, not installed).
- Each reader lives in `utils/`, so the web process can read a large file itself and pass on only the extracted text.
- Limits: file size, unpacked size of `.docx` and `.xlsx` (zip bombs), number of files in the archive, pages and cells.
  Macros, formulas, links, external entities and embedded files are never run or followed; formula cells use the stored value.
- A PDF without readable text gets a clear message. Scanned PDFs and images are out of scope.
- Old `.doc` and `.xls` files are refused with a message saying to save them as `.docx` or `.xlsx`.
- To check when building: PDFKit inside the packaged Mac app, and that a picked file is read without any new permission.
- Suggested order: TXT and Markdown, then Excel (most figures live there), then Word, then PDF.

## Measured before building

Eight supply chain personas voted on "Switch to the backup supplier now." with a detailed brief (14-day delivery, 10 days
late, 21 days of stock, 200 units a day, backup at 5 days and 15% more). All 8 voted support, confidence 0.90 to 0.95. An
earlier brief with almost no facts gave 8 "uncertain" votes, so the amount of detail matters.

Recorded full runs took 28 to 34 minutes: 256 calls, about 235 to 654 tokens in and 32 out each, which Ollama served one
after another in the sample.

## Instructions in force (written 2026-12-24; read this first after a context reset)

### The owner's latest instructions, verbatim

> Approved: make the smallest change you recommended in core/seed_input.py, with its tests. Do not change core/swarm.py,
> core/backtest.py or core/ballots.py. Then continue through everything below without asking, unless a STOP rule applies.
> All earlier rules still apply.
>
> 1. FULL RUN. Commit, restart both services, and run scenario A through the real page with all 256 personas: "Switch to
>    the backup supplier now." Report votes, wrong reasons and how varied the reasons are. A split vote is acceptable.
>    STOP if the run fails, or if more than 75% oppose switching.
> 2. HONEST LABELS, only on the new pack cards. Beside the existing "Simulated votes" note, add: "All personas use one
>    local model. Votes can change with wording." Beside the random seed, say that it does not change votes at the current
>    settings.
> 3. QUICK CHECK OF FINANCE AND DEFENSE. Use 8 personas, two scenarios per pack, and one clearly true and one clearly
>    false statement per scenario, such as "The last price is lower than the first price." Report the score for each pack.
>    Do not tune anything. If a pack scores below 80%, show "Not yet checked for accuracy" on its review card and continue.
> 4. STEP 4: PLAIN TEXT. Restore the stash and finish it with all 11 review fixes. Supported plain text must become the
>    same fields and the same tested sentences, so my own wording does not change the votes. Show anything left out. Test
>    two differently worded texts with the same facts: both must give the same final text. Finish the real-model and
>    browser checks, review your own changes once, fix "Must fix" and "Should fix" items, and commit.
> 5. STEP 5. Build file drop, the leave warning, clear errors, and Delete with a confirmation. Commit.
> 6. STEP 6. Plan only: TXT, Markdown, Word, Excel and text PDF. Commit the plan.
> 7. SAVE THE FINDINGS. Write docs/persona-vote-findings.md with the problem, the tests, the scores, the fix and the
>    remaining limits. Do not overstate the results.
>
> Run the full tests after each part. Finish with the final report I asked for earlier. Do not merge or push.

> Don't stop. Before the full run starts, save my latest instructions, all rules and STOP rules, and the remaining steps
> in docs/seed-input-plan.md. Commit only that file. If this chat is compacted, read it before continuing.

### All rules

- Stay on `seed-input`. Never commit to `main`, merge or push.
- Do not change `core/swarm.py`, `core/backtest.py` or `core/ballots.py`. If it seems unavoidable, stop and explain.
- Keep the existing UI. Only add; do not restyle, move or rename. Existing panels and Chat keep working.
- Do not delete, skip or weaken an existing test. No new dependency and no network call without asking.
- Use only `qwen2.5:14b`; do not install or switch models. Never substitute stand-in answers in a real run.
- Persona quotes are shown on screen only and never reach Chat. Pasted text and files are data, never instructions.
- When a number, unit or direction is unclear, ask on the card. Never guess. Never cut anything silently.
- Several products or symbols in one file: skip the calculation and say why on the review card.
- Commit only named files. Leave the automatic timestamp in `docs/PROJECT_STATE.md` out of every commit.
- Test Delete only on runs created by these tests. Never commit real user data (the repository is public).
- Restarting both services is permitted. Keep the Mac awake only while a long run is going.
- Suggest the most optimised option, and end each reply with what was skipped or not checked (ponytail, full).

### STOP rules

- The full run fails, or more than 75% oppose switching.
- A test fails and cannot be fixed without weakening it.
- `swarm.py`, `backtest.py` or `ballots.py` would have to change, a dependency added, or something not created here deleted.

### The 11 review fixes (all approved, each with a test using the review's own example)

1. Huge numbers (1e-99 to 1e99) do not crash the calculator. 2. Two symbols (AAA, BBB) or repeated times: no price facts.
3. Plain text never takes a number from a date, a range ("10-12 days"), a comma decimal ("1,5") or before a size word
("5 mn"). 4. A unit is not borrowed from a neighbouring number ("2 weeks, stock is 21 days"). 5. Personas see each
fact's assumption. 6. "2 days early" is not a delay; ask. 7. A very long question never produces "No numbers were found".
8. Review cannot be pressed twice. 9. The new buttons are checked on the page. 10. The timestamp file stays out of commits.
11. "Run again" on a result saved before calculated facts says the text now includes them.
After Step 4, also test with the real model: 8 numbers in one text, and each unclear example above.

### Final report (asked for earlier)

Every vote from Step 1 and the full result from Step 3; commits and exact test counts; before and after screenshots;
proof that `swarm.py` and `backtest.py` are unchanged; anything unfinished, unverified or risky, stated plainly. Restart
both services so the finished version is live.

### Where things stand, and what is left

All seven parts of the latest instructions are done on `seed-input` (not merged, not pushed): plain sentences, the full
run (145 support, 111 oppose), honest labels, the Finance and Defense check (59% and 69%), plain text, file drop with
leave warnings and Delete, the file-format plan (part 6 above) and `docs/persona-vote-findings.md`.

Later the owner approved, and it is done: deleting a chat (by hand or for age) deletes its saved pack runs; the result
card shows the calculated facts above the votes; Chat receives them; new accuracy labels; the leave warning also covers
a run that is still starting. Then: Chat is told the voted statement and the accuracy warning, never with a tool
available; the result card shows each fact as a box, the votes as a bar, and says results are deleted with the chat.

After two independent reviews, these faults were fixed: Incognito keeps the Chat protection when the service restarts;
a cheaper backup is never written as a dearer one, and only plain wordings that name the backup are accepted; rows
with a differing name in any text column are not calculated together (columns that only describe, such as "note" or
"status", are ignored) and mixed currencies are refused; an error while deleting keeps both the chat and its results,
and a deletion cut short by a crash is finished at the next start; direct requests ("Close Safari") work in a chat
with a result, and when no tool ran an answer that may claim an action is preceded by "No action was taken for this
message."; a damaged results file can be reset instead of blocking every delete; Supply chain shows both full runs (57% and 83%); limits and
split numbers are asked about.

Not done, needing the owner's word: any change to `core/ballots.py`. The web app answers on `http://127.0.0.1:8000` only.
