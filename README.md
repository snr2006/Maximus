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

**2. Check one short list.** Something wrong? Type the correction, such as "The delay is 14 days, not 18". The old value is
crossed out and the facts are worked out again. If a correction is unclear, Maximus asks which value you mean. It does not guess.

**3. Press "Yes, run it".** The 256 personas vote in about 30 minutes; stay in that chat until they finish. Read the calculated facts first and the votes second.

![The result of an example run, with the calculated facts above the votes](docs/images/result.png)

This real run shows why the facts come first. **The personas got it wrong.** Stock runs out 4 days before the current delivery
and the backup arrives in time, yet only 17 of 256 supported switching.

## How good are the votes?

Not good enough to rely on. The app says so on the review list, before you run a pack. This is what I measured:

| Pack | Votes that were right | How it was measured |
|---|---|---|
| Supply chain | 57%, 83% and 7% | three full runs of 256 personas, one scenario each. An earlier run, before I changed the wording, got 0% |
| Finance | 59% | small test: 8 personas, 4 statements |
| Defense | 69% | small test: 8 personas, 4 statements |

- The personas lean towards "oppose". In Finance and Defense they opposed every false statement, but
  cast only 9 of 32 votes for the true ones.
- Many reasons contradict the numbers they were given, even when the vote is right.
- They are 256 roles played by one model, not 256 independent opinions.
- The calculated facts come from code, not from the model. They were right in all three of these runs.

The full record, failures included, is in [persona-vote-findings.md](docs/persona-vote-findings.md).

## What else it does

- **Chat with memory.** Conversations stay in a SQLite database on the Mac. Incognito chats are kept in memory only.
- **Mac actions.** It can report on the system, control media, and open or close apps. Risky actions, such as closing an app
  or installing one, wait for you to confirm, and the request expires after 60 seconds.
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
| `core/` | packs, calculator, votes, replay, backtests |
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

1,123 automated tests pass on my Mac (December 25, 2026). They use stand-ins for the model and for Mac actions, so they never take
over the desktop. The browser tests also need Playwright and Chrome: set
`NODE_PATH` to the folder that contains Playwright, and `MAXIMUS_TEST_CHROME` if Google Chrome is not in `/Applications`. Without
them those tests fail.

```bash
brew install portaudio node
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt -r requirements-desktop.txt webrtcvad-wheels
MAXIMUS_SILENT=1 MAXIMUS_TTS=0 MAXIMUS_DUCK=0 .venv/bin/python -m unittest discover -s tests -q
```

## What I learned

- **Measure before trusting a model.** The very first full run, before I changed the wording, had all 256 personas agreeing on the wrong answer.
- **Wording changes answers.** The same numbers written as sentences instead of `name: value` lines changed 0 supporting votes to 145.
- **A small test can mislead.** A setup that scored 93% with 8 personas on six scenarios scored 57% with all 256 on one of them.
- **Let code do what code can do.** Arithmetic, units and dates are checked in code. The model gets only what is left.
- **Asking is better than guessing.** "Make it 12" gets a question with buttons, not a silent change.
- **Limits belong on the screen.** The review list shows measured accuracy before a pack runs. For Supply chain it still
  shows only the first two results, 57% and 83%.

## Status

Version 1.0 is text only. Speech input exists in the code but is off, because its acceptance test with a real microphone
is not finished.

More detail: [how the search bar reads data](docs/simple-input.md) ·
[full documentation](docs/FULL_README.md) · [design decisions and checks](docs/PROJECT_STATE.md)

Built by Snehith Reddy · [GitHub @snr2006](https://github.com/snr2006)
