# Search bar tools plan: Vote, What if, Suggest a plan

2026-12-26. Branch `search-bar-tools`, undo tag `before-search-bar-tools` (151ecb3).

**Goal:** with a pack selected the user just types. Plain code works out from the typed words whether they want a vote (the default),
a What if or a suggested plan. The review card says which one it will do and how long it takes, and one tap changes it.

## Fixed rules

- `core/swarm.py`, `core/backtest.py`, `core/ballots.py`, `core/lead_persona.py`, personas, scoring and models are not edited.
- A vote sends, saves and replays exactly what it did. Old saved results replay unchanged. Chat is untouched.
- Only typed words choose the tool: never a file, a long paste (it becomes a file chip), a typed table, or words in quotes.
- Unclear words, or words that fit more than one, are asked about on the card. Nothing runs before "Yes, run it".
- Never guessed: a number, a unit, the decision, the change, the value "now". They are asked about with buttons.

## Parts

| File | What it does |
|---|---|
| `core/pack_modes.py` (new) | `choose()`: vote, what_if, plan, or a question. Takes the "what if" or "what should I do" words out of the data |
| `core/pack_tools.py` (new) | One entrance for reading, preview, corrections, submit and the run. A vote is passed straight on |
| `core/what_if.py` (new) | The change (read by `core/corrections.py`), both halves, the comparison, two runs of `pack_runs.execute`, the result |
| `core/suggest_plan.py` (new) | The lead persona rule, the brief and its limit, one run of `LeadSimulator`, the result |
| `core/seed_input.py`, `core/swarm_jobs.py`, `app/web_ui.py` | A small opening for the above; the path of a vote stays the same |
| `ui/static/pack.js`, `ui/static/chat.css` | The line that says what will run, the Now / What if table, the lead persona, both results |
| `app/desktop_hotkey.py` | "Restart daemon" and "Quit Completely" ask first while a run is going |

## What if

- The state is the approved fields of today plus a list of changes (figure, row, value). "What if" fields are always built from both, so
  a correction to today's data reaches both halves.
- Both halves use the facts-first vote, one pack snapshot and one random seed, one after the other. About 80 minutes.
- "Switched" counts personas with a usable answer in both halves whose position differs. Reasons are what they said in the What if half.
- If only one half finishes, that half is shown, nothing is compared and nothing is saved.

## Suggest a plan

- The question, the figures and the calculated facts become the brief of the Lead Persona engine. The engine shortens a brief over 1,200 bytes
  for the reviewers without saying so, so this is the limit; over it the user is told and chooses what to leave out.
- The lead is chosen by a fixed table: words in the question first, then the pack's default role. Shown with the reason.
- The run is saved with the pack runs of the chat, not in the Lead Persona ledger, so deleting it really deletes it.
- The plan's text is shown in the result only. Chat gets checked names, numbers and counts, as with a vote.
- The card and the result say that the accuracy of these plans has not been measured.

## Order

1. Mode wording, with many wordings in tests. 2. What if, with its tests. 3. Suggest a plan, with its tests. 4. Browser tests, both themes, Incognito,
small window, keyboard. 5. One real full run of each, reported as it comes. 6. Full suite, screenshots, independent review.
7. Docs, merge, push, restart, rebuild, check. A part that cannot be made safe is left out.
