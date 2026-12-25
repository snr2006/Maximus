# Persona vote findings (2026-12-24 and 2026-12-25)

The sections are in order of time. Everything before "Facts first" was measured with the old ballot.

## The problem

All personas in a pack use one local model (`qwen2.5:14b`) with temperature 0. On the first full run through the new
input path, with the figures sent as `name: value unit` lines, all 256 personas opposed "Switch to the backup supplier
now." The figures show the opposite: 21 days of stock against a current wait of 24 days, with a backup that delivers in 5.

## Tests

The same 8 personas in every small test. A "wrong reason" contradicts the figures. Reasons were judged by hand.

| Test | Text the personas received | Result |
|---|---|---|
| Step 1 | A brief written out by hand | Switch: 8 of 8 support. Opposite statements: 2 of 8 and 0 of 8 support. 9 wrong reasons out of 16 on the opposites |
| Step 3, 256 personas | Product card, `name: value unit` | 0 support, 256 oppose, at least 212 wrong reasons, 32 distinct reasons |
| Step 3B | Hand-written sentences plus calculated facts | Switch 8 of 8 support, "Do not switch" 7 of 8 support, 4 wrong out of 24 |
| Step 3B | Product card plus calculated facts | Switch 0 of 8 support, 15 wrong out of 24 |

The wider test used made-up scenarios, each with "Switch" and "Do not switch": 16 votes per scenario. A vote is correct
if it supports the right statement or opposes the wrong one.

| Version (scenarios A to D, 64 votes) | Correct | Wrong reasons |
|---|---|---|
| 1. Product text as it was | 39 | 41 |
| 2. Plain sentences | 59 | 14 |
| 3. Calculated facts first | 50 | 43 |
| 4. Sentences, facts first | 52 | 22 |
| 5. Version 4, reason asked before the vote | 36 | 21 |

Version 2 was then run on two scenarios it had not seen: E 16 of 16, F 14 of 16. Over all six it was correct on 89 of 96
(93%), with 17 wrong reasons. Scenarios A to D were judged without knowing the version; E and F were not.

## The fix

`core/seed_input.py` now writes the six known supply figures as plain sentences ("Stock on hand will last 21 days.").
The product text matched the tested wording byte for byte. Other figure names, other units, tables and other packs are
unchanged. `core/swarm.py`, `core/backtest.py` and `core/ballots.py` are unchanged.

## Plain text

Because wording changes votes, only the figures from pasted text reach the personas, in a fixed order with fixed unit
spellings. With the real model, three differently worded texts with the same four facts gave byte-identical final text,
after one fault was fixed ("daily sales are 200 units" was first read with another unit). Three wordings of one example do
not show that every wording will work. The model once took "The warehouse holds 4200 units" as days of stock; code then
asked which of the two stock values to use.

## Full run after the fix

Scenario A through the real page, all 256 personas: "Switch to the backup supplier now." (run `3c2e95bd7b5e45ba871b059676e99fff`).

- **Votes: 145 support, 111 oppose, 0 uncertain** (before the fix: 0, 256, 0). All 256 answered, no retries, 27 min 37 s.
- **Reasons of the 111 who opposed:** 76 contradict the figures (for example "only marginally quicker" for 5 days
  against 24). The other 35 talk about climate or cost and ignore the shortage. None is sound.
- **Reasons of the 145 who supported:** all agree with the figures.
- **Variety:** 38 different reasons among 256. The most common one was used 63 times. Confidence was 0.9 for 247.
- **The role decides a lot:** support came from 76 of 86 logistics personas, 43 of 85 climate risk personas and 26 of 85
  procurement personas, all reading the same figures.

The vote is now mostly right, but 43% of personas are still wrong on an easy case. The small tests (93%) were better than
this full run, so they were not a good guide to all 256.

## Second full run: the opposite answer is right

A new example through the real page, all 256 personas (run `d8e127dfb0e240bbaa57ee4855f430c2`): stock for 60 days, sales of
200 units a day, normal delivery 14 days, supplier 10 days late, backup supplier 5 days and 15% dearer. The statement was
again "Switch to the backup supplier now." The expected answer is **oppose**, because the late delivery still arrives with
36 days of stock left.

- **Votes: 43 support, 213 oppose, 0 uncertain** (83% right). All 256 answered, no retries, 28 min 38 s.
- **Reasons of the 43 who supported:** all wrong. They say the backup is needed to keep stock, but no shortage was coming.
  13 of them blame climate, which is not in the data.
- **Reasons of the 213 who opposed:** the vote is right, the reason mostly is not. Only 13 say what matters: stock lasts,
  or there is no urgent need. 141 contradict the figures: 138 call 5 days against 24 "marginally quicker" or a "minor" or
  not significant gain, and 3 say the current supplier delivers first. 33 talk about climate, and 26 say only that the gain
  in stock or service is small.
- **Variety:** 40 different reasons. The most common one was used 68 times, and it is also the most common wrong one in
  the first run. Confidence was 0.9 for 241.
- **By role:** support came from 36 of 85 climate risk personas, 4 of 86 logistics and 3 of 85 procurement personas.

Together the two runs were right 358 times out of 512 (70%). The second score flatters the personas: they lean towards
"oppose" and here that was the right answer. The calculated facts were right both times.

## Third full run: wrong again

The example that was then in the README, through the real page on an empty store, all 256 personas (2026-12-25): stock for 30 days, sales of 150
units a day, normal delivery 20 days, supplier 14 days late, backup supplier 8 days and 12% dearer. The statement was again
"Switch to the backup supplier now." The expected answer is **support**: stock runs out 4 days before the current
delivery, and the backup arrives with 22 days of stock left.

- **Votes: 17 support, 239 oppose, 0 uncertain** (7% right), in 29 min 34 s. The reasons were not judged.

Over the three runs the personas were right 375 times out of 768 (49%), which is no better than tossing a coin. The calculated facts were
right all three times.

## Finance and Defense

8 personas, two scenarios per pack, one clearly true and one clearly false statement per scenario, using the product's own
card text. Nothing was tuned.

| Pack | Correct | True statements supported | False statements opposed |
|---|---|---|---|
| Finance | 19 of 32 (59%) | 3 of 16 | 16 of 16 |
| Defense | 22 of 32 (69%) | 6 of 16 | 16 of 16 |

The personas lean heavily to "oppose", so the false statements score well and the overall figure flatters them: only 9 of
32 true statements were supported. Two clear failures, all 8 opposing: "The last price is the highest price" when it is,
and "Supplies will run out before the disruption ends" with 10 days of supply against 30 days, although the calculated
fact said "Supply runs out 20 days before the disruption ends." No fix was tried at that point. Until the new ballot below, the review card said
"Low accuracy in a small test (59%). Do not rely on votes." for Finance, the same with 69% for Defense, and
"Mixed accuracy in two full runs (57% and 83%). Do not rely on votes. Check the calculated facts first." for Supply chain (145 and
213 of 256 in the first two of the three full runs above). The result card puts the
calculated facts above the votes, and the summary sent to Chat includes them, the statement that was voted on and the accuracy warning. The statement is
data: in a chat that holds a result, a question gets no tools and a request for an action gets no chat history. For an
Incognito chat the page tells the service so with every message, because a restarted service has forgotten it.

## Facts first: a new ballot for pack runs

Built on 2026-12-25 because of the results above. The plan, the pass mark and both sets of scenarios were written down before anything was
measured: [vote-test-plan.md](vote-test-plan.md), [vote-scenarios.json](vote-scenarios.json).

**What was wrong with the old ballot.** The vote came before the reason. The personas were nearly identical. "If evidence is insufficient vote
uncertain" and similar wording favoured caution. The pack guidance was cut to 350 bytes. Nothing tied a reason to the calculated facts.

**What a persona does now**, in this order:

1. It names the one fact or data line that decides the matter (F1, D3, ...). Code rejects a vote that names a line it was not given.
2. It gives its reason, then what that means for the statement.
3. Only then it says whether the statement is right, wrong, or cannot be told. Code turns that into support, oppose or uncertain.

Each role has its own priority, such as "no day without stock" or "no extra cost without a real need". The guidance is not cut. The wording is
neutral, and the first and last rows of a table are marked. Code checks that the named line exists. It does not check that the reason is true.

**Result on the hidden set**, 288 votes for each version, scenarios with a clear answer:

| | Old ballot | New ballot |
|---|---|---|
| Votes as expected | 65% | **95%** |
| Supply chain / Finance / Defense | 63% / 72% / 59% | **95% / 100% / 91%** |
| Lowest kind of statement in any pack | 25% | **81%** |
| Reasons that contradict the facts | 25% | **2%** |

The reasons were judged by a separate AI model that did not know the version or the vote, not by a person.
The pass mark was 80% for every kind of statement in every pack and at most 10% contradicting reasons, so it passed. The margin is thin in
one place: 81% for Defense statements that should be supported.

**One real run of all 256 personas**, through the page, on hidden scenario S1: stock for 16 days, 150 units a day, normal delivery 12 days,
supplier 11 days late, backup supplier 6 days and 12% dearer. The statement was "Switch to the backup supplier now." and the expected answer is
**support**. It is the first scenario in the file, and it was already known to be one of the two that the new ballot found hardest.

- **Not exactly the hidden text.** The figures were typed as sentences, and the page read "150 units a day" as "150 units". So the personas got "daily_sales: 150
  units" and three calculated facts instead of four: "1050 units of demand cannot be met" was missing. The decisive facts were there.
- **Votes: 196 support, 60 oppose, 0 uncertain** (77% right). All 256 answered, no retries, 41 min 41 s. The old ballot had 3 of 6 right here.
- **Reasons:** 49 of 256 (19%) contradict the facts, all from personas who opposed: "Current supplier will deliver before stock runs out", although the
  facts say it arrives 7 days too late. The other 11 who opposed name the 12% extra cost, which is true but ignores the shortage. All 196 who supported
  give a correct reason. These reasons were read by the developer, not blind.
- **By role:** support came from all 86 logistics personas, 82 of 85 climate risk personas and only 28 of 85 procurement personas.
- **Variety:** 9 different reasons among 256. Confidence was 100% in every vote. The message no longer holds the persona's ID, so personas with the same
  role, mandate and focus now get the same message: a run has 96 different messages (128 in Finance), and each of them is counted two or three times in the 256 votes.

So on a hard scenario a full run is clearly worse than the 95% of the hidden set, and has more contradicting reasons than the 10% mark. The mark was set
for the whole hidden set, not for one run, and nothing was tuned after seeing this.

**Only pack runs use it.** Lead Persona, Stress Test and everything else keep the old ballot, and a test compares the old requests of all 768 personas
with a fingerprint taken before the change. Saved results replay unchanged.

**Next step I would try:** the procurement priority, "no extra cost without a real need", seems to pull those personas into misreading the fact they
name. Code could check the direction of the reason (before or after, enough or short) against the named fact. That needs a new hidden set.

**What this does not show.** The scenarios are made up and clear-cut: one fact decides each one. Whether the votes are any good on a close call, where
people would disagree, was not measured and has no "right" answer to measure against. Six personas voted on each statement, not 256. Only Supply
chain had a full run with the new ballot; Finance and Defense had none.

## Remaining limits

- A line in the note that says only "Situation:" is dropped, and a retry after an unusable vote still uses the old repair sentence. Neither happened in the runs above.
- Votes are one model's opinion repeated by many personas, not 256 independent judgements. Personas differ in a small
  part of the prompt.
- Wording changes votes. The fix covers six supply figures with fixed names and units; a typed Brief or statement can
  still tip the result.
- The random seed does not change votes at temperature 0.
- Confidence is not evidence of certainty. With the new ballot it was 100% in 287 of 288 hidden votes, among them 13 of the 14 wrong ones.
- The tests are small: 8 personas, made-up scenarios, one model, the reasons judged by one reviewer per test, the last time an AI model.
- The sentences are read by the same model that was used to choose them. A different model may need different wording.
- "Daily sales are 200 units." does not say "per day". It is kept because it is the wording that was tested.
- Limits and estimates ("less than 21 days", "about 5"), split numbers ("1 234") and a backup that is cheaper, or whose
  direction is unclear, are left blank and asked about. This is a list of known wordings, not an understanding of the text.
- Plain text relies on the model finding the figures. A missed number is listed on the card, but the card must be read.
