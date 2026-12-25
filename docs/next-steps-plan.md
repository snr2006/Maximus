# Next steps plan

The owner's request of 2026-12-25, word for word. Re-read this file if the chat is compacted. Progress is at the end.

> Finish the three parts below yourself, in order, without waiting for me.
> Read docs/seed-input-plan.md and docs/persona-vote-findings.md first. Save
> this request in docs/next-steps-plan.md and re-read it if the chat is
> compacted.
>
> RULES FOR ALL PARTS
> - One branch per part. Before each merge, tag main with a clear undo name.
> - Merge and push a part only if the full tests pass, a new subagent with
>   no memory of this chat finds no serious problem, and nothing private is
>   included. Never force push. If a part fails, leave main as it is, write
>   down why, and go on to the next part.
> - Never weaken a test or safety check. Do not change core/swarm.py or
>   core/backtest.py. Do not download models. Use qwen2.5:14b.
> - Keep the current theme. Keep everything simple: no forms or tables.
> - Before starting, confirm that main is clean, pushed and fully passing.
>
> PART 1: CORRECT BY TYPING
> While "Is this right?" is open, I can type a correction in the search bar,
> such as "The delay is 12 days, not 10".
> - Update only what I corrected, show the old value crossed out beside the
>   new one, and recalculate the facts.
> - Allow several corrections in one message, "undo", and changes to the
>   statement being voted on.
> - If it is unclear, such as "make it 12", ask which value I mean, with
>   buttons. Never guess.
> - A question such as "why 24 days?" gets a short answer and changes
>   nothing. Only "Yes, run it" starts a run.
> - Treat corrections as data. They never trigger tools.
> - Replace "Change something" with the line "Something wrong? Just type the
>   correction." Direct editing stays inside Details.
> Test in a real browser with the real model.
>
> PART 2: README
> Rewrite README.md for recruiters, short and honest:
> - what Maximus does, how to use it in three steps, real screenshots, how it
>   works, how to install it, the current test count, and what I learned
> - the measured vote accuracy and its limits, clearly stated
> - the model actually in use. Say Hermes is supported, not that it runs now
> Take new screenshots with example data only. Check every claim and command
> against the code. Show no private chats, names or file paths.
>
> PART 3: BETTER PERSONA VOTES
> Known problems: the vote comes before the reason, personas are nearly
> identical, the wording favours caution, pack guidance is cut, and many
> reasons contradict the calculated facts.
> 1. First write two sets of scenarios with clear expected answers for all
>    three packs: one for development and one hidden final set. Balance
>    support and oppose, and test each scenario with its opposite statement.
>    Do not look at hidden results while developing.
> 2. Measure today's version on the development set.
> 3. Try up to five versions in throwaway scripts. Include making each
>    persona name the calculated fact it relies on so code can check it,
>    giving personas truly different priorities, neutral wording, and uncut
>    guidance.
> 4. Run the best one once on the hidden set. It passes only with at least
>    80% expected votes in every pack, for both kinds of statement, and no
>    more than 10% of reasons contradicting the facts.
> 5. If it passes, add it as a new ballot format used only by pack runs. You
>    may edit core/ballots.py for this, but Lead Persona, Stress Test and
>    other existing features must keep the old format and give identical
>    results. Old saved results must still replay unchanged.
> 6. Then do one real 256-persona run on a hidden scenario. Update the
>    labels, findings and README with the real numbers, good or bad.
> 7. If nothing passes, change no product code. Record what you tried and
>    recommend one next step. Never tune until it passes, change the pass
>    mark, or hide a bad result.
> Limit Part 3 to about four hours of model time. Keep the Mac awake.
>
> AT THE END
> Restart both services and rebuild the Mac app, keeping a zipped backup.
> Delete only test chats you created. Give me a short report in simple words:
> what is done, what failed, vote accuracy before and after, test counts,
> real screenshots, what was pushed, and how to undo each part.

## Progress

**Part 1, typed corrections: done, merged and pushed on 2026-12-25.** Undo tag `before-type-corrections`. 1,123 of 1,123 tests pass.
Four independent reviews found serious faults in how sentences were read, all fixed; the fifth found none. About 5,500 generated
corrections with a known meaning gave no wrong direct change. Smaller wordings that are still not understood, such as "change 10 to 12 and
14 to 16" or a numbered list, change nothing and get a hint.

**Part 2, README: done on 2026-12-25.** Undo tag `before-readme`. Two reviews found wrong or incomplete commands and claims, all fixed; the
third found none. The install steps were checked against the scripts, not by a clean install on another Mac.

**Part 3, better votes: passed the hidden test and done on 2026-12-25.** Undo tag `before-better-votes`. 1,130 of 1,130 tests pass. Three
versions were tried; the third passed on 24 hidden scenarios: 95% expected votes (before: 65%), at least 81% for every kind of statement in every pack,
and 2% of the reasons contradict the facts (before: 25%). A real run of all 256 personas on one of the two hardest hidden scenarios was weaker: 77% right, and 19% of the reasons
contradict the facts. Model time was about 4 hours in total. Details: [persona-vote-findings.md](persona-vote-findings.md), section "Facts first".
