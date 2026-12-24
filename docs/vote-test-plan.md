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
