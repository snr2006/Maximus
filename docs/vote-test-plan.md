# Vote test plan

Written and committed on 2026-12-25, before any vote in this test was measured. The rules below do not change afterwards.

## Scenarios

[vote-scenarios.json](vote-scenarios.json) holds made-up scenarios with clear expected answers for all three packs:

- **development**: 6 per pack. Used to measure today's version and to choose between new versions.
- **hidden**: 8 per pack. No result is looked at while developing. It is used once, by the chosen version.

Each scenario is asked twice: with its statement and with the opposite statement, which has the opposite expected answer.
So "support" and "oppose" are expected equally often. Six personas from different roles answer each one, and the hidden set
uses other personas than the development set. That is 72 development votes and 96 hidden votes per pack.

## Pass rule

The chosen version passes only if, on the hidden set:

1. in **every pack**, at least 80% of the votes are the expected ones, for the votes where "support" is expected **and** for those where
   "oppose" is expected, **and** for the original statements **and** for the opposite statements;
2. at most 10% of all reasons contradict the facts.

"Uncertain" and invalid answers count as not expected.

## When a reason contradicts the facts

A reason contradicts the facts if it says something false about the figures or calculated facts it was given: a wrong number, a wrong
direction (enough or short, up or down, earlier or later), or if it calls a difference small that the facts show is decisive.

Counted separately, not as contradictions: additions that are not in the data (such as climate), and votes that do not follow from
their own reason.

Reasons are judged in a shuffled list, without the version or the vote. The hidden set is judged by a reviewer that did not
develop the versions.

## Limits

At most five new versions, about four hours of model time, one hidden run for the chosen version. Today's version is also run once on
the hidden set, only to give a fair before and after. The model is `qwen2.5:14b` at temperature 0.

## Development results and choice

Added on 2026-12-25, after the development runs and before any hidden result.

| Version | Expected votes | Supply chain | Finance | Defense | Lowest kind in any pack |
|---|---|---|---|---|---|
| Today's format | 143 of 216 (66%) | 83% | 54% | 61% | 22% |
| 1. Names a fact, gives a reason, then votes; neutral wording; full guidance | 188 of 216 (87%) | 89% | 76% | 96% | 58% |
| 2. Version 1, plus: first and last row are labelled; "right or wrong" instead of support or oppose; an action needs a problem or a rule; each role has its own priority | 205 of 216 (95%) | 93% | 100% | 92% | 83% |
| 3. Version 2, plus: a few words on what the fact means for the statement before the vote; what counts as a shortage | 210 of 216 (97%) | 94% | 100% | 97% | 94% |

**Version 3 is chosen**, because its lowest kind is the highest. Development stops here, after three of at most five versions. The
script that holds it has the SHA-256 prefix `24310f15a927a8b0`. The reason that is shown and judged is the sentence written before the vote; the few
words in between ("is right", "solves a shortage") are not shown.

## Hidden result: passed

Run once on 2026-12-25, first the chosen version, then today's format. 288 votes each.

| Hidden set | Today's format | Version 3 |
|---|---|---|
| All votes as expected | 186 of 288 (65%) | **274 of 288 (95%)** |
| Supply chain | 63% | 95% |
| Finance | 72% | 100% |
| Defense | 59% | 91% |
| Lowest kind in any pack | 25% (Defense, support expected) | **81%** (Defense, support expected) |
| Reasons that contradict the facts | 73 of 288 (25.3%) | **7 of 288 (2.4%)** |
| Reasons with additions that are not in the data | 29 (10.1%) | 0 |
| "Uncertain" / invalid answers | 1 / 0 | 0 / 0 |

Every kind of statement in every pack, version 3 (48 votes each):

| Pack | Support expected | Oppose expected | Original statements | Opposite statements |
|---|---|---|---|---|
| Supply chain | 96% | 94% | 96% | 94% |
| Finance | 100% | 100% | 100% | 100% |
| Defense | 81% | 100% | 96% | 85% |

The reviewer was a separate AI model (Claude) that had not seen the versions, not a person. It judged all 277 different reasons in shuffled order, without the version or the vote, and
found 53 that contradict the facts: 3 different ones from version 3, used 7 times, and 50 from today's format, used 73 times. The reviewer
marked 27 of the 53 as borderline. If all of those are taken as harmless, today's format is at 39 of 288 (13.5%) and version 3 at 6 (2.1%).

The few words between the reason and the vote are not shown to the user and were not judged. In at least three votes they are false, for example "supplies will be
available for 9 days after supply runs out". Counted as contradictions, they would bring version 3 to 10 of 288 (3.5%).

The hidden scenarios have other figures than the development ones, but the same author, and some statements are the same, such as "Switch to the backup
supplier now."

**Where version 3 still fails.** Two scenarios hold 11 of its 14 wrong votes. In S1 (stock for 16 days, a wait of 23) 5 of 12 votes were wrong, all
claiming that the current delivery comes before the stock runs out. In D8, 6 of the 6 votes on "We will have no supplies left when the disruption is over"
were wrong, although their reason named the right fact: "Supply runs out 9 days before disruption ends."
