# Maximus

**A private AI assistant and decision helper that runs entirely on a MacBook Air.**

You type or drop in your numbers. Maximus works out the facts in plain code, then asks 256 simulated personas to support or
oppose one statement. It is also a chat assistant that remembers things and can do simple jobs on the Mac. The
language model runs on the laptop; no cloud AI service is used.

![Maximus showing the review list, with one value corrected by typing](docs/images/correct.png)

*All screenshots use made-up example data.*

## How to use it, in three steps

**1. Pick a pack and type your data in the search bar.** Finance, Defense or Supply chain. A file works too: text, Markdown,
CSV, JSON, Excel (.xlsx), Word (.docx) or PDF.

![Plain sentences typed in the search bar](docs/images/type.png)

**2. Check one short list.** Something wrong? Type the correction, such as "The delay is 11 days, not 15". The old value is
crossed out and the facts are worked out again. If a correction is unclear, Maximus asks which value you mean. It does not guess.

**3. Press "Yes, run it".** What runs depends on your words. The card says which one it is and how long it takes, and one tap changes it.

| You type | Maximus does | About |
|---|---|---|
| "Switch to the backup supplier now." | **Vote:** 256 personas support or oppose it | 40 min |
| "... What if the supplier is 10 days late?" | **What if:** the same vote twice, for now and with your change, side by side | 90 min |
| "... What should we do?" | **Suggest a plan:** one persona writes a plan, the other 255 agree or disagree | 35 min |

If your words are unclear, the card asks. How good the suggested plans are has not been measured, and the app says so.

For a vote, the 256 personas vote in about 40 minutes, longer for big tables; stay in that chat until they finish. Every result starts with a box called
**In simple words**: at most four plain lines with the facts, what the personas say and, if the figures give an exact limit, what to watch for. Plain code writes it, not the model.

![The result of an example run, with the plain summary at the top](docs/images/result.png)

In this real run the personas got it right, but not all of them: stock runs out 7 days before the current delivery, and still 60 of
256 opposed switching.

A real What if on the same data took 88 minutes. With no delay all 256 personas opposed switching; with a delay of 10 days 225 supported it.

![A What if result: the plain summary, then both votes side by side](docs/images/what-if.png)

A real plan took 28 minutes. All 255 reviewers agreed with it, although one sentence was wrong: it said the stock runs out "in 3 days", but it lasts
21 days, 3 days too few for the delivery. Maximus now checks every number in a plan with plain code and shows "This may be wrong", "This number is not
from your data" or "Not checked" under the sentence. It does not catch everything, so still compare a plan with the calculated facts above it.

## How good are the votes?

Better than they were, but not good enough to rely on. The app says so on the review list, before you run a pack.

I wrote made-up scenarios with a clear answer, kept 24 of the 42 hidden, and set the pass mark before measuring: at least 80% right for every kind
of statement in every pack. Then I changed how a persona votes. Now it first names the calculated fact it relies on, then gives its reason, and votes last.

| Hidden test, 96 votes a pack | Before | Now |
|---|---|---|
| Supply chain | 63% | 95% |
| Finance | 72% | 100% |
| Defense | 59% | 91% |
| Weakest kind of statement in any pack | 25% | 81% |
| Reasons that contradict the facts | 25% | 2% |

- **A full run can be worse.** In the run above, on one of the two hardest hidden scenarios, 77% of 256 voted right and 19% of the reasons
  contradicted the facts. It is the only full run so far with the new
  way of voting. Before the change, four full runs on other scenarios got 0%, 57%, 83% and 7%.
- The scenarios are clear-cut. How the votes do on a close call is not known.
- The personas are roles played by one model, not 256 independent opinions. Every message goes to two or three
  personas with the same role and focus, so a run holds only 96 different messages (128 in Finance).
- The calculated facts come from code, not from the model.

The full record, failures included, is in [persona-vote-findings.md](docs/persona-vote-findings.md).

## What else it does

- **Chat with memory.** Conversations stay in a SQLite database on the Mac. Incognito chats are kept in memory only.
- **Mac actions.** It can report on the system, control media, and open or close apps. Risky actions, such as closing an app
  or installing one, wait for you to confirm, and the request expires after 60 seconds.
- **Advanced.** One slim row above the chat holds the technical panels: replay accuracy, calibration, watchlist, persona
  reliability, Stress Test and Lead Persona. It is closed when Maximus starts. The closed row still shows new watchlist alerts,
  runs, a live replay and errors.
- **Lead Persona.** One persona drafts a proposal and the other 255 review it.
- **Stress Test.** A scenario is run with and without a "what if" shock, such as a longer delay.
- **Replay.** A pack run in a saved chat is stored with a fingerprint and can be opened again unchanged.

## How it works

```
search bar  ->  read the format  ->  find the figures  ->  calculate facts  ->  you check  ->  256 votes  ->  result
                (plain code)         (code; the model      (plain code)         the list      (local model)
                                      for free text)
```

- **Model:** `qwen2.5:14b`, served by [Ollama](https://ollama.com) on the same Mac. Hermes 4 14B is supported as an
  alternative, but it is not what runs now.
- **Code does the arithmetic.** In a pack run, the model only finds figures in free text and writes the votes.
- **Your data is only data.** Text in a file or a correction cannot start a tool or a run.
- **Built for 16 GB.** The model takes about 9 GB, so at most a few requests run at a time and the model is unloaded after about 20 idle minutes at the latest.
- **Two local services.** An assistant process and a FastAPI page on `127.0.0.1`, with a native window around the same page.

| Folder | What is in it |
|---|---|
| `app/` | terminal, web page and native window |
| `core/` | packs, calculator, votes, replay, backtests, What if, plans, the check of a plan's numbers and the plain summary |
| `memory/`, `models/` | SQLite storage, Ollama client |
| `utils/` | file readers, confirmation gate, Mac actions, sandbox |
| `ui/` | the page, in plain JavaScript, CSS and Three.js |
| `voice/` | optional speech input, off by default |
| `tests/`, `scripts/` | automated tests, install and start scripts |

## Install

You need a Mac with Apple Silicon, 16 GB of memory and [Homebrew](https://brew.sh). The model is a 9 GB download. Python must be 3.11
or newer, so the first line installs a current one.

```bash
brew install python ollama
brew services start ollama
ollama pull qwen2.5:14b

git clone https://github.com/snr2006/Maximus.git /Applications/MAXIMUS/Maximus
cd /Applications/MAXIMUS/Maximus
python3 -m venv .venv
.venv/bin/pip install -r requirements-web.txt
bash scripts/install_autostart.sh
```

The last line starts the assistant and the page, now and at every login. `bash scripts/uninstall_autostart.sh` turns that off.
Then open <http://127.0.0.1:8000>.

For the native Mac app as well (it expects the project in the folder used above):

```bash
.venv/bin/pip install -r requirements-desktop.txt
bash scripts/install_desktop_app.sh
open /Applications/Maximus.app
```

## Tests

1,315 automated tests pass on my Mac (December 27, 2026). They use stand-ins for the model and for Mac actions, so they never take
over the desktop. The browser tests also need Playwright and Chrome: set
`NODE_PATH` to the folder that contains Playwright, and `MAXIMUS_TEST_CHROME` if Google Chrome is not in `/Applications`. Without
them those tests fail. Start Maximus once before the first test run: a few tests need its chat database to exist.

```bash
brew install portaudio node
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt -r requirements-desktop.txt webrtcvad-wheels
MAXIMUS_SILENT=1 MAXIMUS_TTS=0 MAXIMUS_DUCK=0 .venv/bin/python -m unittest discover -s tests -q
```

## What I learned

- **Measure before trusting a model.** The very first full run, before I changed the wording, had all 256 personas agreeing on the wrong answer.
- **Wording changes answers.** The same numbers written as sentences instead of `name: value` lines changed 0 supporting votes to 145.
- **Reason first, vote second.** Asking for the fact and the reason before the vote, with other wording changes, raised right votes from 65% to 95% in the hidden test.
- **A small test can mislead.** A setup that scored 93% with 8 personas on six scenarios scored 57% with all 256 on one of them.
- **Let code do what code can do.** Arithmetic, units and dates are checked in code. The model gets only what is left.
- **Asking is better than guessing.** "Make it 12" gets a question with buttons, not a silent change.
- **Limits belong on the screen.** The review list shows measured accuracy before a pack runs.

## Status

Version 1.0 is text only. Speech input exists in the code but is off, because its acceptance test with a real microphone
is not finished.

More detail: [how the search bar reads data](docs/simple-input.md) ·
[full documentation](docs/FULL_README.md) · [design decisions and checks](docs/PROJECT_STATE.md)

Built by Snehith Reddy · [GitHub @snr2006](https://github.com/snr2006)
