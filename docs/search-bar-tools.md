# Vote, What if and Suggest a plan from the search bar

Built 2026-12-26 on branch `search-bar-tools` (undo tag `before-search-bar-tools`). With a pack selected, the user just types. Plain
code (`core/pack_modes.py`) works out from the typed words which of three things is wanted. With Chat selected nothing changed.

| | Words such as | What runs | About |
|---|---|---|---|
| **Vote** (default) | "Switch to the backup supplier now." | 256 personas vote once | 40 min |
| **What if** | "... What if the supplier is 10 days late?" | the same vote twice: today, and with the change | 90 min |
| **Suggest a plan** | "... What should I do?" | one lead persona writes a plan, 255 review it | 35 min |

## How it is chosen

- Only words typed in the search bar choose. A file, a long paste (it becomes a file chip), a typed table and words in quotes never do.
- Words that fit more than one, or that only hint at one ("Suppose ...", "What if we switch?", "What should I do if ...?"), are asked
  about on the card. The card always says what will run and for how long, with all three one tap away. Typing "just vote", "what if ..."
  or "what should we do?" on the open card changes it too; "undo" takes it back. Questions about the card ("How do I change the stock?") only get an answer. Nothing runs before "Yes, run it".
- The tests hold about 130 wordings (`tests/test_pack_modes.py`).

## How it is built

`core/pack_tools.py` is the one entrance. A vote goes straight on to the code it always used and sends, saves and replays the same
bytes. For the other two, a small `tool` part travels beside the vote's fields; the page sends both back and the daemon checks both
again each time. The approved fingerprint covers both, so nothing else than the card can run.

**What if** (`core/what_if.py`). The state is today's fields plus a list of changes (figure, row, value); the second half is always built
from both, so a correction to today reaches both. The change is read by `core/corrections.py`, the code that reads typed corrections. A
missing "now" value, a change without a number, another unit, "about 10" and several changes are asked about. A typed correction to the
changed figure is asked about unless it says which side ("12, not 10"). Both halves use one pack snapshot, one seed and the facts-first
vote. "Changed their vote" counts personas with a usable answer both times whose answer differs; the reasons are their own words from the
What if half. When only one half finishes, that half is shown alone, nothing is compared and nothing is saved.

**Suggest a plan** (`core/suggest_plan.py`). The question, the figures and the calculated facts are the brief of the Lead Persona engine
(`core/lead_persona.py`, not edited; it works with the three shipped packs only). The engine shortens a brief over 1,200 bytes for its
reviewers without saying so, so that is the limit here: over it the card says so and offers what to leave out. The lead comes from a fixed
table: words of the question first ("costs" gives procurement, "flood" gives climate), then the pack's usual lead. The card gives the reason, and
another lead is one tap or one typed line away ("let the climate analyst lead", a focus, or a persona ID). The result is saved with the
chat's other results, not in the Lead Persona ledger, so Delete removes it. **How good these plans are has not been measured**, and the
card, the result and the chat message say so.

**The number check** (`core/plan_check.py`, added later the same day; undo tag `before-plan-check`). When a plan is shown, plain code looks at
every number in the summary, the actions and the risks. It asks what the sentence says the number *is* and compares that with the data and
the calculated facts, so "in 3 days" does not pass because "3 days before the delivery" is a fact.

| Shown under the sentence | When |
|---|---|
| nothing | it says the same as the data or a fact. Nothing calls it correct |
| "This may be wrong", with the facts | the sentence plainly says something the data contradicts |
| "This number is not from your data" | the value is nowhere in the data, the facts or the question |
| "Not checked" | the value is there, but its meaning is not certain |

One line at the top counts them and says that the agree votes do not prove the numbers. The plan's words stay as they are, the reviewers and
Chat get what they always got, and the saved bytes do not change: the check is worked out again each time a result is opened, so plans saved
before it existed have it too. A fault in the check shows "Not checked" and never costs a finished run.

**In simple words** (`core/simple_words.py`, added December 27, 2026; undo tag `before-simple-words`). A box above every result, and above the review card, with at
most four plain lines: the calculated facts, then the votes, then "Watch for". Plain code writes it from the facts' own words, the user's figures and the vote counts;
the model is never asked. `core/swarm_jobs.py` adds it each time something is shown, so it is not saved, Chat and the personas never get it, and older saved results have it too.

| It says | When |
|---|---|
| "Most personas (AI advisers) say ..." | one side has at least 60% of the usable answers, and more than half of all personas |
| "The advisers are split" | the votes are closer than that, or the plain count and the weighted score name different winners |
| "Only 40 of 256 ... gave a usable answer, so their votes say little" | fewer than half gave a usable answer |
| "213 of 256 ... gave a usable answer on ... 128 say yes and 85 say no" | one side leads clearly, but has no more than half of all personas: only the counts, no winner |
| "This goes against the facts: ... Trust the facts, not the votes." | the decision is, from start to end, one of the fixed sentences in `SAYS`, and the facts settle it. With a note, an unusual extra cost or a figure outside the facts it stays silent |
| "Watch for: ..." | the limit is exact: stock less the normal delivery time gives the longest delay (with a delay there already, how much longer it can get). Two changes at once, or prices, have no such limit, so there is no line |
| "This run did not finish" or "You cancelled this run" | instead of everything else; no conclusion |
| "Some numbers in this plan may be wrong. See the warnings below." | the number check has a warning. No sentence of the plan is ever repeated |

The card shows only the fact lines and the limit, and nothing about votes. "Left out: Your sentences" is now "Your numbers and decision were used. The rest of your text was not."
It is shown only when every number was used: a number written as a word ("seven shops"), an unticked figure or any other unused number keeps the old kind of list. A fault in this code
shows no box and never costs a result.

**Chat** gets the quoted decision or question, checked numbers and counts, and the warning. Reasons, objections and the plan stay in the result,
because a model wrote them. As after a vote, Chat has no tools while such a message is in view.

**Leaving.** The page asks before every way out of a running chat, as before. "Restart Daemon", "Quit Completely" and Cmd+Q in the Mac app
now ask too while any run is going.

## One real run of each (December 26, 2026)

Local model, all 256 personas, the example in the README, a temporary store. Nothing was tuned before or after. Other light work ran on the Mac at the same time.

| | What if the supplier is 10 days late? | What should we do? |
|---|---|---|
| Reading the text | 57 s | 45 s |
| Run | 88.5 min (44 min for each half) | 28 min |
| Failed answers | 0 of 512 | 0 of 255 |
| Result | Now: 0 support, 256 oppose. What if: 225 support, 31 oppose. 225 personas switched | 255 agree, 0 disagree, no objections |

The What if label was 80 minutes before this run and is 90 since. The answers follow the calculated facts: 7 days of stock to spare today,
3 days without stock with the delay. Three things were not good:

- **A wrong reason:** 11 of the 31 that still opposed wrote "Current supplier will deliver before stock runs out". The facts say the opposite.
- **A wrong sentence in the plan:** "stock will run out in 3 days". The fact is 21 days, which is 3 days before the delivery. All 255 reviewers
  agreed with it, so agreement does not show that a plan is right. The calculated facts stand above the plan for this reason.
- **A number from nowhere:** the plan says to raise the buffer "by 10%". Nothing in the data gives that number.

### The number check on real plans (December 26, 2026)

- **The plan above:** "in 3 days" gets "This may be wrong" with both facts, "10%" gets "This number is not from your data", and nothing else gets a note.
- **One new real run** (12 days of stock, 350 units a day, a supplier 9 days late; 31 min; 222 agree, 33 disagree, 0 failed). The plan names two
  numbers, "within 4 days" and "by 20%". Both match the data, so there is no warning. This run therefore did not test the warnings.
- **60 practice plans** written by the model for other figures, 36 of them used while the check was written: 5 contain a number with the wrong meaning
  (the same "in N days" confusion), and all 5 are marked. No right number in them is called wrong.
- **A blind test:** a reviewer wrote 300 ordinary sentences before reading the code. 1 of 146 right ones was called wrong, and 8 of 100 wrong ones had no
  note (all finance, about the wrong days). 68 of the 100 were called wrong, the others "Not checked" or "not from your data". Those faults are fixed since, so there is no fair
  figure for the code as it is now. Three reviewers' 1,943 sentences are in `tests/fixtures/plan_sentences.txt`.

## Known limits

- "In simple words" judges votes against the facts only for the wordings in its table; another wording of the same decision gets no such line. It counts stock and time, not money.
- The number check reads fixed wordings in English. About 4 in 10 right sentences get "Not checked", mostly conditions, advice and finance. A mistake in unusual words
  can also be only "Not checked", or can get no note.
- It checks numbers only. "We have enough supplies for the 45-day disruption" names the right number and a wrong conclusion: no note.
- A right sum that the page does not show ("save 31,200 units") can get "This number is not from your data".
- Other units stay unread: "half of the stock" is "Not checked", and 3 hours or 3 warehouses are "not from your data".
- The chat message about a plan does not repeat the warnings; they stand in the result.

- A short paste (up to 1,500 characters and 12 lines) lands in the bar like typed words, so it counts as typed. Nothing runs from it either.
- "Drops 10%" with several rows changes one row, which the user picks.
- The change for a What if cannot be a table; the app says so. With a number or "doubles" between "What if" and the table ("What if in 2027 the figures are:") the table is
  read as today's data; the card shows it that way. "We have only 5 days of stock once sales increase" is read as today too. A list of up to 8 lines under "What if:" works.
- A sentence behind a What if ("Then sales fall to 100") counts as a further change and is asked about. With "we", "our" or "now" in it, and without a word such as "then", "would" or "in that case", it is mostly read as today's data ("And we have 5 days of stock").
- A number in the question that is no figure of the pack ("in the next 30 days") is listed under "Left out".
- One change is read from one sentence; "What if" with words instead of digits ("ten days") gets a question.
- Only the figures reach the personas, as with a vote. Other facts go in the note under Details, and that note counts towards a plan's limit.
- The lead rule looks at the question only, not at the data.
