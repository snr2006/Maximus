# Maximus

**A private AI assistant and decision helper that runs entirely on a MacBook Air.**

You type or drop in your numbers. Maximus works out the facts in plain code, then asks 256 simulated personas to support or
oppose one statement. It is also a chat assistant that remembers things and can act on the Mac when you confirm it. The
language model runs on the laptop; no cloud AI service is used.

![Maximus showing the review list, with one value corrected by typing](docs/images/correct.png)

*All screenshots use made-up example data.*

## How to use it, in three steps

**1. Pick a pack and type your data in the search bar.** Finance, Defense or Supply chain. A file works too: text, Markdown,
CSV, JSON, Excel, Word or PDF.

![Plain sentences typed in the search bar](docs/images/type.png)

**2. Check one short list.** Something wrong? Type the correction, such as "The delay is 14 days, not 18". The old value is
crossed out and the facts are worked out again. If a correction is unclear, Maximus asks which value you mean. It does not guess.

**3. Press "Yes, run it".** The 256 personas vote in about 30 minutes. Read the calculated facts first and the votes second.

![The result of an example run, with the calculated facts above the votes](docs/images/result.png)

This real run shows why the facts come first. **The personas got it wrong.** Stock runs out 4 days before the current delivery
and the backup arrives in time, yet only 17 of 256 supported switching.

## How good are the votes?

Not good enough to rely on. The app tells you so before every run. This is what I measured:

| Pack | Votes that were right | How it was measured |
|---|---|---|
| Supply chain | 57%, 83% and 7% | three full runs of 256 personas, one scenario each |
| Finance | 59% | small test: 8 personas, 4 statements |
| Defense | 69% | small test: 8 personas, 4 statements |

- The personas lean towards "oppose". In Finance and Defense they opposed every false statement, but supported only 9 of 32
  votes on true ones.
- Many reasons contradict the numbers they were given, even when the vote is right.
- They are 256 roles played by one model, not 256 independent opinions.
- The calculated facts come from code, not from the model. They were right in all three full runs.

The full record, failures included, is in [persona-vote-findings.md](docs/persona-vote-findings.md).

## What else it does

- **Chat with memory.** Conversations stay in a SQLite database on the Mac. Incognito chats are kept in memory only.
- **Mac actions.** It can report on the system, control media, and open or close apps. Risky actions, such as closing an app
  or installing one, wait for you to confirm, and the request expires after 60 seconds.
- **Lead Persona.** One persona drafts a proposal and the other 255 review it.
- **Stress Test.** The same scenario is run again under a "what if" shock, such as a longer delay.
- **Replay.** A pack run in a saved chat is stored with a fingerprint and can be opened again unchanged.

## How it works

```
search bar  ->  read the format  ->  find the figures  ->  calculate facts  ->  you check  ->  256 votes  ->  result
                (plain code)         (code; the model      (plain code)         the list      (local model)
                                      for free text)
```

- **Model:** `qwen2.5:14b`, served by [Ollama](https://ollama.com) on the same Mac. Hermes 4 14B is supported as an
  alternative, but it is not what runs now.
- **Code does the arithmetic.** The model only finds figures in free text and writes the votes.
- **Your data is only data.** Text in a file or a correction cannot start a tool or a run.
- **Built for 16 GB.** The model takes about 9 GB, so at most a few requests run at a time and the model is unloaded after 20 idle minutes.
- **Two local services.** An assistant process and a FastAPI page on `127.0.0.1`, with a native window around the same page.

| Folder | What is in it |
|---|---|
| `app/` | terminal, web page and native window |
| `core/` | packs, calculator, votes, replay, backtests |
| `memory/`, `models/` | SQLite storage, Ollama client |
| `utils/` | file readers, confirmation gate, Mac actions, sandbox |
| `ui/` | the page, in plain JavaScript, CSS and Three.js |
| `voice/` | optional speech input, off by default |

## Install

You need a Mac with Apple Silicon, 16 GB of memory, Python 3.11 or newer and [Homebrew](https://brew.sh). The model is a
9 GB download.

```bash
brew install ollama
brew services start ollama
ollama pull qwen2.5:14b

git clone https://github.com/snr2006/Maximus.git
cd Maximus
python3 -m venv .venv
.venv/bin/pip install -r requirements-web.txt
.venv/bin/python -m app.web_ui
```

Then open <http://127.0.0.1:8000>. For the native Mac app:

```bash
.venv/bin/pip install -r requirements-desktop.txt
bash scripts/install_desktop_app.sh
```

## Tests

1,123 automated tests pass (December 25, 2026). They use stand-ins for the model and for Mac actions, so they never take over
the desktop. The browser tests also need Node, Playwright and Chrome.

```bash
MAXIMUS_SILENT=1 MAXIMUS_TTS=0 MAXIMUS_DUCK=0 .venv/bin/python -m unittest discover -s tests -q
```

## What I learned

- **Measure before trusting a model.** The first full run had all 256 personas agreeing on the wrong answer.
- **Wording changes answers.** The same numbers written as sentences instead of `name: value` lines changed 0 supporting votes to 145.
- **A small test can mislead.** A setup that scored 93% on 8 personas scored 57% on all 256.
- **Let code do what code can do.** Arithmetic, units and dates are checked in code. The model gets only what is left.
- **Asking is better than guessing.** "Make it 12" gets a question with buttons, not a silent change.
- **Limits belong on the screen.** The measured accuracy is shown before every run.

## Status

Version 1.0 is text only. Speech input exists in the code but is off, because it has not passed testing in a real room.

More detail: [how the search bar reads data](docs/simple-input.md) ·
[full documentation](docs/FULL_README.md) · [design decisions and checks](docs/PROJECT_STATE.md)

Built by Snehith Reddy · [GitHub @snr2006](https://github.com/snr2006)
