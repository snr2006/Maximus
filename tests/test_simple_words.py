"""The "In simple words" box: a few plain lines above a result, written by code from the calculated facts and the vote counts.

Every document here is made by the code that makes the real ones (the card, then the result of a vote, a What if or a plan);
only the votes are given. The page itself is driven by tests/test_simple_words_browser.js.
"""
import asyncio
import copy
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import unittest
from unittest.mock import patch

from core import lead_persona, pack_runs, pack_tools, seed_input, simple_words, suggest_plan, what_if
from core.ingestion import PROJECT_ROOT
from core.live_replay import digest
from tests import isolation
from tests.test_lead_persona import Fixture, PROPOSAL
from tests.test_seed_input import RunBoundary, STORY, STORY_FOUND, ballot, no_model, start_web
from tests.test_simple_input import SWITCH
from tests.test_what_if import PRICES, read

END = 'This is help for thinking, not a final decision.'
LATE = 'Stock: 21 days\nSales: 200 units/day\nNormal delivery time: 14 days\nDelay: 10 days\nBackup delivery time: 5 days\n'
ON_TIME = LATE.replace('Delay: 10', 'Delay: 0')
SHORT, ENOUGH = 'Supplies: 10 days\nDisruption: 30 days\n', 'Supplies: 40 days\nDisruption: 30 days\n'
LASTS = 'The supplies will last until the disruption ends.'
RUNS_OUT = "Your stock lasts 21 days, but the delivery from your current supplier takes 24 days. You'll run out 3 days before it arrives and miss 600 sales."
SPARE = "Your stock lasts 21 days, and the delivery from your current supplier takes 14 days. You'll have 7 days of stock left when it arrives."
BACKUP = "The backup supplier takes 5 days. You'd have 16 days of stock left."
TRUST = 'Trust the facts, not the votes.'
OVER_21, OVER_7 = 'Watch for: a backup delivery that takes more than 21 days. Then you run out of stock with that supplier too.', 'Watch for: a delay of more than 7 days. Then you run out of stock.'
HARD_WORDS = re.compile(r'\b(?:packs?|weighted|ballots?|models?|metrics?|personas? vote|consensus|quorum|oppose|statement)\b', re.I)
PROMISES = re.compile(r"\b(?:right|correct|safe|certain|sure thing|guarantee\w*|definitely|you should|must)\b", re.I)


def setUpModule():
    isolation.module_setup('simplewords', chat=True)


def tearDownModule():
    isolation.module_teardown('simplewords')


def report(yes, no, unsure=0, silent=0, unreached=0):
    """What the engine reports for these votes: ``silent`` gave no usable answer, ``unreached`` could not be asked."""
    answers = ['support'] * yes + ['oppose'] * no + ['uncertain'] * unsure
    rows = [{'id': f'p-{at:03d}', 'role': 'Role', 'focus': 'Focus', 'error': None, 'assessment': {'position': position, 'summary': 'A reason.', 'confidence': .7}} for at, position in enumerate(answers)]
    rows += [{'id': f'q-{at:03d}', 'role': 'Role', 'focus': 'Focus', 'error': error, 'assessment': None} for at, error in enumerate(['invalid'] * silent + ['unavailable'] * unreached)]
    weights = {'support': float(yes), 'oppose': float(no), 'uncertain': float(unsure)}
    top = max(weights, key=weights.get)
    return {'results': rows, 'consensus': {'weighted_votes': weights, 'tied': list(weights.values()).count(weights[top]) > 1, 'position': top},
            'model': 'fixture', 'model_digest': 'd', 'request_key': 'k', 'metrics': {'elapsed_seconds': 60, 'retries': 0}}


def vote(text, *votes, pack='supply_chain', **more):
    body = read(text, pack)
    if not body['fields']['statement']:                        # wording the search bar asks about: the user types it on the card
        body = pack_tools.preview(dict(body['fields'], statement=next(line for line in text.splitlines() if line.endswith('.'))))
    return pack_runs.document(report(*votes, **more), body)


def both(text, now, then=None, pack='supply_chain', stopped=False):
    body = read(text, pack)
    assert not body['missing'], body['asking']
    reports = [item if isinstance(item, dict) else report(*item) for item in (now, then) if item is not None]
    halves = [pack_runs.document(item, half) for item, half in zip(reports, (body, body['then']))]
    return what_if.document(body, halves, reports, stopped)


def plan(text, agree, disagree, unsure=0, silent=0, unreached=0, proposal=PROPOSAL, pack='supply_chain'):
    counts = {'support_votes': agree, 'oppose_votes': disagree, 'support_share': .5, 'position': 'support' if agree + disagree + unsure >= lead_persona.QUORUM else 'insufficient_evidence'}
    return suggest_plan.document({'participation': {'abstain': unsure, 'invalid': silent, 'unavailable': unreached, 'not_completed': 0, 'not_dispatched': 0}, 'consensus': counts,
                                  'status': 'partial' if unreached else 'complete', 'reason': 'some reviewers could not be reached' if unreached else None, 'proposal': proposal, 'objections': [], 'model': 'fixture', 'model_digest': 'd', 'metrics': {'elapsed_seconds': 60}}, read(text, pack))


def lines(doc):
    return simple_words.result(doc)['lines']


class VoteTests(unittest.TestCase):
    def test_facts_first_then_votes_then_the_limit_and_one_last_line(self):
        self.assertEqual(simple_words.result(vote(LATE + SWITCH, 200, 56)), {'title': 'In simple words', 'end': END, 'lines': [
            RUNS_OUT, BACKUP, 'Most personas (AI advisers) say: switch to the backup supplier now. That is 200 of 256.', OVER_21]})
        self.assertEqual(lines(vote(ON_TIME + SWITCH, 6, 250)), [
            SPARE, BACKUP, "Most personas (AI advisers) say: don't switch to the backup supplier now. That is 250 of 256.", OVER_7])

    def test_defense_and_finance(self):
        self.assertEqual(lines(vote(SHORT + LASTS, 0, 256, pack='defense')), [
            "Your supplies last 10 days, but the disruption lasts 30 days. You'll run out 20 days before it ends.", 'All 256 personas (AI advisers) say: your supplies will not last until the disruption ends.'])
        self.assertEqual(lines(vote(ENOUGH + LASTS, 200, 56, pack='defense')), [
            "Your supplies last 40 days, and the disruption lasts 30 days. You'll have 10 days of supplies left when it ends.",
            'Most personas (AI advisers) say: your supplies will last until the disruption ends. That is 200 of 256.', 'Watch for: a disruption of more than 40 days. Then you run out of supplies.'])
        self.assertEqual(lines(vote('Buy now.\n' + PRICES, 40, 200, 16, pack='finance')), [
            'Over the dates in your data, the price went down from 100 to 97 USD (3%).', 'The latest change was down, from 103 to 97 USD (5.8%).', "Most personas (AI advisers) say: don't buy now. That is 200 of 256."])

    def test_the_edge_and_one_day(self):
        self.assertIn('Your stock runs out on the day the delivery from your current supplier arrives.', lines(vote(LATE.replace('Delay: 10', 'Delay: 7') + SWITCH, 200, 56)))
        self.assertIn("You'll run out 1 day before it arrives and miss 200 sales.", lines(vote(LATE.replace('Delay: 10', 'Delay: 8') + SWITCH, 200, 56))[0])
        self.assertIn('Your supplies run out on the day the disruption ends.', lines(vote('Supplies: 30 days\nDisruption: 30 days\n' + LASTS, 200, 56, pack='defense')))
        big = lines(vote(LATE.replace('200 units', '12000 units') + SWITCH, 200, 56))[0]
        self.assertIn('miss 36,000 sales', big, 'large numbers can be read')
        self.assertIn('miss 600 crates of sales', lines(vote(LATE.replace('200 units', '200 crates') + SWITCH, 200, 56))[0])
        flat = 'date,price (USD)\n2026-03-01T09:00:00Z,100\n2026-03-02T09:00:00Z,100\n'
        self.assertEqual(lines(vote('Buy now.\n' + flat, 200, 56, pack='finance'))[0], 'The price is the same at the start and at the end of your data, 100 USD.')

    def test_a_missing_fact_leaves_its_line_out_and_nothing_is_filled_in(self):
        no_sales = lines(vote(LATE.replace('Sales: 200 units/day\n', '') + SWITCH, 200, 56))
        self.assertTrue(no_sales[0].endswith("You'll run out 3 days before it arrives."), no_sales[0])
        no_backup = lines(vote(LATE.replace('Backup delivery time: 5 days\n', '') + SWITCH, 200, 56))
        self.assertEqual(no_backup, [RUNS_OUT, 'Most personas (AI advisers) say: switch to the backup supplier now. That is 200 of 256.'], 'no backup line and no limit')
        no_stock = lines(vote(LATE.replace('Stock: 21 days\n', '') + SWITCH, 200, 56))
        self.assertEqual(no_stock, ['The delivery from your current supplier takes 24 days.', 'Most personas (AI advisers) say: switch to the backup supplier now. That is 200 of 256.'])
        no_delay = lines(vote(LATE.replace('Delay: 10 days\n', '') + SWITCH, 200, 56))
        self.assertEqual(no_delay[:1], [BACKUP])
        none = lines(vote('Sales: 200 units/day\n' + SWITCH, 200, 56))
        self.assertEqual(none, ['Most personas (AI advisers) say: switch to the backup supplier now. That is 200 of 256.'])

    def test_a_fact_that_was_removed_is_not_brought_back(self):
        body = read(LATE + SWITCH)
        body = pack_tools.preview(dict(body['fields'], removed=['current', 'current_units', 'wait']))
        self.assertEqual(lines(pack_runs.document(report(200, 56), body))[0], BACKUP)
        gone = pack_tools.preview(dict(body['fields'], removed=['current', 'current_units', 'wait', 'backup']))
        self.assertEqual(len(lines(pack_runs.document(report(200, 56), gone))), 1, 'votes only, and no limit')

    def test_close_votes_are_called_split(self):
        for votes in ((128, 128), (145, 111), (120, 119, 17), (100, 50, 106)):
            said = next(line for line in lines(vote(LATE + SWITCH, *votes)) if 'split' in line)
            self.assertTrue(said.startswith('The advisers are split'), said)
            self.assertIn(f'{votes[0]} say yes', said)
            self.assertIn(f'{votes[1]} say no', said)
            self.assertIn('AI personas', said)
            self.assertNotIn(TRUST, ' '.join(lines(vote(LATE + SWITCH, *votes))), 'a split is on no side')
        self.assertNotIn('split', ' '.join(lines(vote(LATE + SWITCH, 160, 96))))
        doc = dict(vote(LATE + SWITCH, 160, 96), result='oppose')
        self.assertIn('split', ' '.join(lines(doc)), 'when the two ways of counting disagree, neither side is called the winner')

    def test_not_sure_and_too_few_answers(self):
        self.assertIn('Most personas (AI advisers) are not sure. That is 200 of 256.', lines(vote(LATE + SWITCH, 30, 26, 200)))
        few = lines(vote(LATE + SWITCH, 30, 10, 0, silent=216))
        self.assertIn('Only 40 of 256 personas (AI advisers) gave a usable answer, so their votes say little.', few)
        self.assertNotIn('Most', ' '.join(few))
        self.assertIn('None of the 256 personas (AI advisers) gave a usable answer.', lines(vote(LATE + SWITCH, 0, 0, 0, silent=256)))

    def test_votes_against_the_facts_are_called_out(self):
        needed, enough = 'you run out with your current supplier, but not with the backup supplier', 'you have enough stock without switching'
        worse, fewer = LATE.replace('Backup delivery time: 5', 'Backup delivery time: 30'), LATE.replace('Backup delivery time: 5', 'Backup delivery time: 23')
        for text, votes, pack, why in ((LATE + SWITCH, (20, 236), 'supply_chain', needed), (ON_TIME + SWITCH, (236, 20), 'supply_chain', enough), (LATE + 'Stay with the current supplier.', (236, 20), 'supply_chain', needed),
                                       (worse + SWITCH, (236, 20), 'supply_chain', 'with the backup supplier you run out for even longer'), (fewer + SWITCH, (20, 236), 'supply_chain', 'with the backup supplier you run out for a shorter time'),
                                       (LATE + 'Do not switch to the backup supplier now.', (236, 20), 'supply_chain', needed), (SHORT + LASTS, (236, 20), 'defense', 'your supplies do not last until the end'), (ENOUGH + LASTS, (20, 236), 'defense', 'your supplies last until the end'),
                                       (SHORT + 'Ask for more supplies now.', (20, 236), 'defense', 'your supplies do not last until the end'), ('The price rose over this period.\n' + PRICES, (236, 20), 'finance', 'the price went down')):
            with self.subTest(text=text.splitlines()[-1], votes=votes):
                said = lines(vote(text, *votes, pack=pack))
                self.assertEqual(said[-1], f'This goes against the facts: {why}. {TRUST}', 'after the facts and the votes')
                self.assertNotIn(TRUST, ' '.join(lines(vote(text, *reversed(votes), pack=pack))))

    def test_a_delay_that_is_there_already_is_named_beside_the_limit(self):
        self.assertEqual(lines(vote(LATE.replace('Stock: 21', 'Stock: 60') + SWITCH, 43, 213))[-1], 'Watch for: the delay getting more than 36 days longer. Then you run out of stock.', 'the 36 days that are left, not the 46 days in all: readers got that wrong')
        spare = LATE.replace('Stock: 21', 'Stock: 60')
        sales = lines(both(f'{spare}{SWITCH} What if sales are 400 a day?', (6, 250), (6, 250)))
        self.assertEqual(sales[-1], 'Watch for: the delay getting more than 36 days longer. Then you run out of stock.')
        later = lines(both(f'{spare}{SWITCH} What if the supplier is 20 days late?', (6, 250), (6, 250)))
        self.assertEqual(later[-1], 'Watch for: a delay of more than 46 days (it is 10 days now). Then you run out of stock.', 'the lines above name the whole delay')

    def test_what_code_cannot_judge_is_never_called_against_the_facts(self):
        for text, pack in (('Buy now.\n' + PRICES, 'finance'), ('Sell now.\n' + PRICES, 'finance'), (LATE + 'Order from both suppliers now.', 'supply_chain'), (LATE + 'Switch to the backup supplier if the delay grows.', 'supply_chain'),
                           (LATE + 'Our customers will not notice the delay.', 'supply_chain'), (LATE.replace('Delay: 10', 'Delay: 7') + SWITCH, 'supply_chain'), (LATE.replace('Backup delivery time: 5 days\n', '') + SWITCH, 'supply_chain')):
            for votes in ((250, 6), (6, 250)):
                self.assertNotIn(TRUST, ' '.join(lines(vote(text, *votes, pack=pack))), text)
        body = read(LATE + SWITCH)
        noted = pack_tools.preview(dict(body['fields'], brief='The backup supplier is closed this month.'))
        self.assertNotIn(TRUST, ' '.join(lines(pack_runs.document(report(6, 250), noted))), 'a note can change what is sensible')

    def test_the_side_of_the_facts_agrees_with_every_labelled_scenario(self):
        """The 42 made-up scenarios with a known answer (docs/vote-scenarios.json), and their opposites."""
        judged, units = 0, {'daily_sales': 'units/day', 'backup_extra_cost': 'percent', 'price': 'USD'}
        for group in ('development', 'hidden'):
            for pack, scenarios in json.loads((PROJECT_ROOT / 'docs' / 'vote-scenarios.json').read_text())[group].items():
                for item in scenarios:
                    figures = item['figures']
                    metrics = [{'name': name, 'unit': units.get(name, 'days'), 'use': True} for name in figures]
                    many = max(len(value) if isinstance(value, list) else 1 for value in figures.values())
                    rows = [{'timestamp': f'2026-03-{at + 1:02d}T09:00:00Z' if many > 1 else '', 'available_at': '', 'use': True, 'values': [str(value[at] if isinstance(value, list) else value) for value in figures.values()]} for at in range(many)]
                    for statement, answer in ((item['statement'], item['expected']), (item['opposite'], {'support': 'oppose', 'oppose': 'support'}[item['expected']])):
                        body = seed_input.prepare(dict(version=1, pack=pack, input_type='csv', question='', statement=statement, brief='', cutoff='', seed='7', removed=[], metrics=metrics, rows=rows, left_out=[]))
                        self.assertEqual(body['missing'], [])
                        side = simple_words.facts_side(body)
                        self.assertIn(side, (None, answer), f'{item["id"]}: {statement}')
                        judged += side is not None
                        if item['note']:
                            self.assertIsNone(side, 'the rule in the note is not read')
        self.assertGreaterEqual(judged, 40, 'and most of them are judged')

    def test_a_run_that_did_not_finish_draws_no_conclusion(self):
        said = lines(vote(LATE + SWITCH, 200, 16, unreached=40))
        self.assertEqual(said, ['This run did not finish: 40 of 256 personas (AI advisers) did not answer.', 'So there is no answer here. You can run it again.'])
        for state, words in (('cancelled', 'You cancelled this run, so there is no answer.'), ('failed', 'This run failed, so there is no answer.')):
            self.assertEqual(simple_words.stopped(state), {'title': 'In simple words', 'lines': [words], 'end': END})
        self.assertIsNone(simple_words.stopped('running'))
        self.assertIsNone(simple_words.stopped('complete'))

    def test_a_long_or_unusual_decision(self):
        long = 'Tell every one of our customers in all regions that their orders will be late and offer them a voucher for the next one they place.'
        self.assertIn('Most personas (AI advisers) agree with your decision. That is 200 of 256.', lines(vote(LATE + '\n' + long, 200, 56)))
        body = read(LATE + SWITCH)
        body = pack_tools.preview(dict(body['fields'], statement='Say “yes” to <b>Bob</b>'))
        self.assertIn('Most personas (AI advisers) agree with “Say "yes" to <b>Bob</b>”. That is 200 of 256.', lines(pack_runs.document(report(200, 56), body)))


class WhatIfTests(unittest.TestCase):
    ASKED = f'{ON_TIME}{SWITCH} What if the supplier is 10 days late?'

    def test_the_example(self):
        self.assertEqual(lines(both(self.ASKED, (0, 256), (225, 31))), [
            "If your current supplier is on time, you won't run out. You'll have 7 days of stock left when the delivery arrives.",
            "If your current supplier is 10 days late, you'll run out 3 days before the delivery arrives and miss 600 sales.",
            "Most personas (AI advisers) say: don't switch to the backup supplier now, but do switch if the delay happens.",
            OVER_7])

    def test_other_packs_and_other_changes(self):
        defense = both(f'{ENOUGH}{LASTS} What if the disruption is 60 days?', (250, 6), (3, 253), pack='defense')
        self.assertEqual(lines(defense), ["As things are now, your supplies last 40 days, and the disruption lasts 30 days. You'll have 10 days of supplies left when it ends.", "If the disruption is 60 days, you'll run out 20 days before it ends.",
                                          "Most personas (AI advisers) say: your supplies will last until the disruption ends, but they won't if that happens.", 'Watch for: a disruption of more than 40 days. Then you run out of supplies.'])
        finance = both('Buy now. What if the price on 3 March is 80 USD?\n' + PRICES, (200, 56), (190, 66), pack='finance')
        self.assertEqual(lines(finance), ['Over the dates in your data, the price went down from 100 to 97 USD (3%).', 'If the price on 3 Mar 2026 is 80 USD, it went down from 100 to 80 USD (20%).',
                                          'Most personas (AI advisers) say the same both times: buy.'])
        stock = both(f'{ON_TIME}{SWITCH} What if the stock is 10 days?', (6, 250), (250, 6))
        self.assertEqual(lines(stock), ["As things are now, you'll have 7 days of stock left when the delivery arrives.", "If the stock is 10 days, you'll run out 4 days before the delivery arrives and miss 800 sales.",
                                        "Most personas (AI advisers) say: don't switch to the backup supplier now, but do switch if that happens.", 'Watch for: less than 14 days of stock. Then you run out before the delivery arrives.'])
        backup = both(f'{LATE}{SWITCH} What if the backup supplier takes 25 days?', (250, 6), (6, 250))
        self.assertEqual(lines(backup)[:2], ["As things are now, the backup supplier leaves you with 16 days of stock.", "If the backup delivery time is 25 days, you'd run out 4 days before the backup delivery arrives and miss 800 sales."])
        sales = both(f'{ON_TIME}{SWITCH} What if sales are 400 a day?', (6, 250), (6, 250))
        self.assertEqual(lines(sales)[1], 'If sales are 400 units a day, these facts stay the same.')

    def test_two_changes_have_no_single_limit(self):
        said = lines(both(f'{ON_TIME}{SWITCH} What if the delay is 10 days and the stock is 15 days?', (6, 250), (250, 6)))
        self.assertTrue(said[1].startswith("If the stock is 15 days and the delay is 10 days, you'll run out 9 days"), said[1])
        self.assertFalse([line for line in said if line.startswith('Watch')])
        self.assertIn('if that happens', said[2])

    def test_split_and_same_answers(self):
        self.assertIn("The advisers are split for now. If the delay happens, most personas (AI advisers) say: switch to the backup supplier.", lines(both(self.ASKED, (128, 128), (225, 31))))
        self.assertIn("For now, most personas (AI advisers) say: don't switch to the backup supplier. If the delay happens, the advisers are split.", lines(both(self.ASKED, (6, 250), (128, 128))))
        self.assertIn('The advisers are split both times. The advisers are AI personas.', lines(both(self.ASKED, (120, 136), (128, 128))))
        self.assertIn("Most personas (AI advisers) say the same both times: don't switch to the backup supplier.", lines(both(self.ASKED, (6, 250), (6, 250))))
        self.assertIn('Most personas (AI advisers) are not sure, both times.', lines(both(self.ASKED, (6, 20, 230), (6, 20, 230))))

    def test_votes_against_the_facts_name_the_half(self):
        self.assertIn(f'But if the delay happens, that goes against the facts: you run out with your current supplier, but not with the backup supplier. {TRUST}', lines(both(self.ASKED, (6, 250), (6, 250))))
        self.assertIn(f'But for now, that goes against the facts: you have enough stock without switching. {TRUST}', lines(both(self.ASKED, (250, 6), (250, 6))))
        self.assertIn(f'Both answers go against the facts: now, you have enough stock without switching; if the delay happens, you run out with your current supplier, but not with the backup supplier. {TRUST}', lines(both(self.ASKED, (250, 6), (6, 250))))
        defense = both(f'{ENOUGH}{LASTS} What if the disruption is 60 days?', (250, 6), (250, 6), pack='defense')
        self.assertEqual(lines(defense)[2:], ['Most personas (AI advisers) say the same both times: your supplies will last until the disruption ends.', f'But if the disruption is 60 days, that goes against the facts: your supplies do not last until the end. {TRUST}'])
        for votes in (((6, 250), (6, 250)), ((250, 6), (250, 6)), ((250, 6), (6, 250))):
            self.assertLessEqual(len(lines(both(self.ASKED, *votes))), 4)

    def test_half_a_run_draws_no_conclusion(self):
        for doc, first in ((both(self.ASKED, (6, 250), stopped=True), 'You cancelled this run before it finished.'), (both(self.ASKED, (6, 250), report(100, 56, unreached=100)), 'This run only half finished.'),
                           (both(self.ASKED, report(100, 56, unreached=100)), 'This run did not finish.')):
            self.assertEqual(lines(doc), [first, 'So there is no answer here. You can run it again.'])


class PlanTests(unittest.TestCase):
    ASKED = f'{LATE}What should we do?'
    BAD = dict(PROPOSAL, summary='Stock will run out in 3 days.', actions=['Call the backup supplier.'], risks=[])
    WARNED = 'Some numbers in this plan may be wrong. See the warnings below.'

    def test_the_main_facts_and_how_many_agree(self):
        clean = dict(PROPOSAL, summary='Call the backup supplier.', actions=['Call them today.'], risks=[])
        self.assertEqual(lines(plan(self.ASKED, 222, 33, proposal=clean)), [RUNS_OUT, BACKUP, 'Most personas (AI advisers) agree with the suggested plan below. That is 222 of 255.', OVER_21])
        defense = lines(plan(f'{SHORT}What should we do?', 255, 0, proposal=clean, pack='defense'))
        self.assertEqual(defense[1:], ['All 255 personas (AI advisers) agree with the suggested plan below.'])
        finance = lines(plan('What should we do?\n' + PRICES, 100, 155, proposal=clean, pack='finance'))
        self.assertEqual(finance[2:], ['Most personas (AI advisers) disagree with the suggested plan below. That is 155 of 255.'])

    def test_warnings_are_pointed_at_and_no_sentence_of_the_plan_is_repeated(self):
        said = lines(plan(self.ASKED, 255, 0, proposal=self.BAD))
        self.assertEqual(said, [RUNS_OUT, BACKUP, 'All 255 personas (AI advisers) agree with the suggested plan below.', self.WARNED])
        self.assertNotIn('in 3 days', ' '.join(said))
        unsure = lines(plan(self.ASKED, 255, 0, proposal=dict(self.BAD, summary='Order 600 units.')))
        self.assertEqual(unsure[3], 'Some numbers in this plan could not be checked. See the notes below.')
        self.assertIn(self.WARNED, lines(plan(f'{SHORT}What should we do?', 255, 0, proposal=dict(self.BAD, summary='Supplies run out in 25 days.'), pack='defense')))

    def test_split_few_and_unfinished(self):
        self.assertIn('The advisers are split on the suggested plan below: 130 agree and 125 disagree. The advisers are AI personas.', lines(plan(self.ASKED, 130, 125)))
        self.assertIn('Only 40 of 255 personas (AI advisers) gave a clear answer, so their reviews say little.', lines(plan(self.ASKED, 30, 10, 0, silent=215)))
        self.assertEqual(lines(plan(self.ASKED, 200, 15, unreached=40)), ['This run did not finish: 40 of 255 personas (AI advisers) did not answer.', 'So there is no answer here. You can run it again.'])


class CardTests(unittest.TestCase):
    def test_before_a_run_only_the_facts_are_shown(self):
        card = simple_words.on_card(read(LATE + SWITCH))
        self.assertEqual(card['simple'], {'title': 'In simple words', 'end': '', 'lines': [RUNS_OUT, BACKUP, OVER_21]})
        half = simple_words.on_card(read(WhatIfTests.ASKED))['simple']['lines']
        self.assertEqual(half, lines(both(WhatIfTests.ASKED, (0, 256), (225, 31)))[:2] + [OVER_7])
        self.assertEqual(simple_words.on_card(read(f'{SHORT}What should we do?', 'defense'))['simple']['lines'], ["Your supplies last 10 days, but the disruption lasts 30 days. You'll run out 20 days before it ends."])
        for words in ('persona', 'adviser', 'vote', 'say'):
            self.assertNotIn(words, ' '.join(card['simple']['lines'] + half))

    def test_no_box_without_facts_or_while_something_is_asked(self):
        self.assertIsNone(simple_words.on_card(read('Sales: 200 units/day\n' + SWITCH))['simple'])
        self.assertIsNone(simple_words.on_card(read(LATE))['simple'], 'the decision is still missing')

    def test_the_card_keeps_everything_else(self):
        body = read(LATE + SWITCH)
        before = copy.deepcopy(body)
        card = simple_words.on_card(body)
        self.assertEqual(body, before)
        self.assertEqual({key: value for key, value in card.items() if key not in ('simple', 'not_used')}, before)

    def told(self, text, found=STORY_FOUND, pack='supply_chain', **changes):
        """The card for typed sentences; the stand-in model points at these figures."""
        with no_model(found):
            body = pack_tools.read({'text': text, 'file': None, 'choice': '', 'pack': pack, 'mode': ''})
        body = pack_tools.preview(dict(body['fields'], **changes), body.get('tool'))
        self.assertEqual(body['missing'], [], body['asking'])
        return body

    def not_used(self, *args, **changes):
        return simple_words.on_card(self.told(*args, **changes))['not_used']

    def test_your_sentences_is_said_in_plain_words_only_when_it_is_true(self):
        used = 'Your numbers and decision were used. The rest of your text was not.'
        self.assertEqual(self.not_used(f'{STORY} {SWITCH}'), {'note': used, 'items': []})
        self.assertEqual(self.not_used(f'{STORY} {SWITCH} What if the supplier is 30 days late?'), {'note': used, 'items': []})
        self.assertEqual(self.not_used(f'{STORY} What should we do?'), {'note': 'Your numbers and question were used. The rest of your text was not.', 'items': []}, 'a plan uses no decision')
        self.assertEqual(self.not_used(f'{STORY} {SWITCH}', question='Will it last?')['note'], 'Your numbers, decision and question were used. The rest of your text was not.')
        for extra in ('We own 50 trucks.', 'We own fifty trucks.'):
            not_all = self.not_used(f'{STORY} {extra} {SWITCH}')
            self.assertEqual(not_all['note'], '', 'this number was not used, so it is not said')
            self.assertEqual(not_all['items'][0], 'The rest of your text')
            self.assertTrue(any(extra.split()[2] in item for item in not_all['items']), not_all)
        words = self.not_used(f'{STORY} Our customers are patient. {SWITCH}')
        self.assertEqual(words['note'], used)
        self.assertTrue(all('patient' in item for item in words['items']), 'any other item stays on the list')
        body = self.told(f'{STORY} {SWITCH}')
        metrics = copy.deepcopy(body['fields']['metrics'])
        metrics[1]['use'] = False
        fewer = self.not_used(f'{STORY} {SWITCH}', metrics=metrics)
        self.assertEqual((fewer['note'], fewer['items']), ('', ['The rest of your text', f'Metric "{metrics[1]["name"]}"']))
        removed = self.not_used(f'{STORY} {SWITCH}', removed=['wait'])
        self.assertEqual((removed['note'], len(removed['items'])), (used, 1), 'a fact is not one of the numbers that were typed')

    def test_a_list_and_a_table_have_no_sentences(self):
        for text, pack in ((LATE + SWITCH, 'supply_chain'), ('Buy now.\n' + PRICES, 'finance')):
            self.assertEqual(simple_words.on_card(read(text, pack))['not_used'], {'note': '', 'items': []})

    def test_the_typed_question_what_was_left_out_uses_the_same_words(self):
        answer = pack_tools.correct({'fields': self.told(f'{STORY} {SWITCH}')['fields'], 'text': 'What was left out?'})
        self.assertTrue(answer['text'].startswith('Left out: The rest of your text.'), answer['text'])


class ReviewTests(unittest.TestCase):
    """What an independent code review found: each input gave a line that was false or misleading."""

    def test_the_delay_beside_the_limit_is_the_one_of_today(self):
        said = lines(both(f'{LATE}{SWITCH} What if the supplier is 5 days late?', (250, 6), (6, 250)))
        self.assertEqual(said[-1], 'Watch for: a delay of more than 7 days (it is 10 days now). Then you run out of stock.')

    def test_most_means_more_than_half_of_all_of_them(self):
        """A clear lead among those who answered, but not half of all of them: only the counts are told."""
        self.assertIn('130 of 256 personas (AI advisers) gave a usable answer on “Switch to the backup supplier now.” 78 say yes and 52 say no.', lines(vote(LATE + SWITCH, 78, 52, silent=126)))
        self.assertIn('213 of 256 personas (AI advisers) gave a usable answer on “Switch to the backup supplier now.” 128 say yes and 85 say no.', lines(vote(LATE + SWITCH, 128, 85, silent=43)))
        self.assertIn('207 of 255 personas (AI advisers) gave a clear answer on the suggested plan below: 127 agree and 80 disagree.', lines(plan(PlanTests.ASKED, 127, 80, silent=48)))
        self.assertIn('Not all 256 personas (AI advisers) gave a usable answer on “Switch to the backup supplier now.” For now, 40 say yes and 90 say no. If the delay happens, 65 say yes and 65 say no.', lines(both(WhatIfTests.ASKED, report(40, 90, silent=126), report(65, 65, silent=126))))
        self.assertIn('Only 40 of 256 personas (AI advisers) gave a usable answer, so their votes say little.', lines(both(WhatIfTests.ASKED, report(10, 30, silent=216), report(20, 20, silent=216))))
        self.assertIn('Most personas', ' '.join(lines(vote(LATE + SWITCH, 150, 20, silent=86))))

    def test_a_removed_fact_is_not_replaced_by_another_one(self):
        prices = 'date,price (USD)\n2026-03-01T09:00:00Z,100\n2026-03-02T09:00:00Z,120\n2026-03-03T09:00:00Z,110\n'
        body = seed_input.prepare(dict(read('Buy now.\n' + prices, 'finance')['fields'], statement='The price went down in the last step.'))
        self.assertEqual(simple_words.facts_side(body), 'support')
        without = seed_input.prepare(dict(body['fields'], removed=['last_change']))
        self.assertIsNone(simple_words.facts_side(without))
        two = seed_input.prepare(dict(body['fields'], rows=body['fields']['rows'][:2]))
        self.assertEqual(simple_words.facts_side(two), 'oppose', 'with two rows the only change is the last one')

    def test_what_changes_is_shown_and_never_called_the_same(self):
        prices = 'date,price (USD)\n2026-03-01T09:00:00Z,100\n2026-03-02T09:00:00Z,120\n2026-03-03T09:00:00Z,110\n'
        said = lines(both('Buy now. What if the price on 2 March is 90 USD?\n' + prices, (200, 56), (200, 56), pack='finance'))
        self.assertEqual(said[:2], ['The latest change was down, from 120 to 110 USD (8.3%).', 'If the price on 2 Mar 2026 is 90 USD, the latest change was up, from 90 to 110 USD (22.2%).'])
        body = read(WhatIfTests.ASKED)
        for removed, wanted in ((['current', 'current_units'], ['If your current supplier is on time, the delivery takes 14 days.', 'If your current supplier is 10 days late, the delivery takes 24 days.']),):
            card = simple_words.on_card(pack_tools.preview(dict(body['fields'], removed=removed), body['tool']))
            self.assertEqual(card['simple']['lines'][:2], wanted)
        early = copy.deepcopy(body['fields'])
        early['rows'][0]['values'][[metric['name'] for metric in early['metrics']].index('current_delay')] = '-20'
        card = simple_words.on_card(pack_tools.preview(early, body['tool']))
        self.assertEqual(card['simple']['lines'][0], "If your current supplier is 10 days late, you'll run out 3 days before the delivery arrives and miss 600 sales.", 'today has no such fact, so only the other half is told')
        self.assertNotIn('stay the same', ' '.join(card['simple']['lines']))

    def test_the_reason_fits_a_backup_delivery_on_the_last_day(self):
        said = lines(vote(LATE.replace('Backup delivery time: 5', 'Backup delivery time: 21') + SWITCH, 20, 236))
        self.assertEqual(said[-1], f'This goes against the facts: with the backup supplier you run out only on the day it arrives. {TRUST}')

    def test_a_cost_or_a_figure_outside_the_facts_can_explain_the_votes(self):
        for name, value, unit in (('backup_extra_cost', '900', 'percent'), ('backup_extra_cost', '-30', 'percent'), ('backup_extra_cost', '15', 'USD'), ('contract_penalty', '5000', 'USD')):
            for data in (LATE, ON_TIME):
                fields = copy.deepcopy(read(data + SWITCH)['fields'])
                fields['metrics'].append({'name': name, 'unit': unit, 'use': True})
                fields['rows'][0]['values'].append(value)
                body = pack_tools.preview(fields)
                for votes in ((250, 6), (6, 250)):
                    self.assertNotIn(TRUST, ' '.join(lines(pack_runs.document(report(*votes), body))), name)
        self.assertIn(TRUST, ' '.join(lines(vote(LATE + 'Backup extra cost: 15%\n' + SWITCH, 6, 250))))

    def test_a_number_in_words_was_not_used(self):
        for text in (STORY[:-1] + ' in seven shops.', STORY + ' We lost a quarter of our staff.', STORY + ' We have one shop.', STORY + ' Sales twice fell.', STORY + ' We have zero spare trucks.', STORY + ' We lost a sixth of our staff.', STORY + ' Costs rose tenfold.'):
            with no_model(STORY_FOUND):
                body = pack_tools.read({'text': f'{text} {SWITCH}', 'file': None, 'choice': '', 'pack': 'supply_chain', 'mode': ''})
            said = simple_words.on_card(body)['not_used']
            self.assertEqual((said['note'], said['items'][:1]), ('', ['The rest of your text']), text)
            self.assertIn('written as words', next(item['reason'] for item in body['left_out'] if item['item'] == 'Your sentences'))

    def test_a_card_saved_before_this_was_checked_makes_no_claim(self):
        with no_model(STORY_FOUND):
            fields = pack_tools.read({'text': f'{STORY} {SWITCH}', 'file': None, 'choice': '', 'pack': 'supply_chain', 'mode': ''})['fields']
        fields['left_out'][0]['reason'] = 'only the figures are sent. Put anything else the personas need in Brief.'
        self.assertEqual(simple_words.on_card(seed_input.prepare(fields))['not_used'], {'note': '', 'items': ['The rest of your text']})

    def test_the_latest_change_when_only_two_rows_fitted_in_the_text(self):
        prices = 'date,price (USD)\n2026-03-01T09:00:00Z,100\n2026-03-02T09:00:00Z,120\n2026-03-03T09:00:00Z,110\n'
        body = seed_input.prepare(dict(read('Buy now.\n' + prices, 'finance')['fields'], statement='The price went down in the last step.'))
        short = copy.deepcopy(body)
        short['data']['rows'] = short['data']['rows'][1:]
        self.assertEqual(simple_words.facts_side(short), 'support')
        without = seed_input.prepare(dict(body['fields'], removed=['last_change']))
        without['data']['rows'] = without['data']['rows'][1:]
        self.assertIsNone(simple_words.facts_side(without))

    def test_the_change_is_named_when_no_line_tells_it(self):
        prices = 'date,price (USD)\n' + ''.join(f'2026-03-0{at}T09:00:00Z,{price}\n' for at, price in enumerate((100, 120, 105, 110), 1))
        said = lines(both('Buy now. What if the price on 2 March is 200 USD?\n' + prices, (250, 6), (6, 250), pack='finance'))
        self.assertFalse([line for line in said if line.startswith('If ')])
        self.assertIn("Most personas (AI advisers) say: buy now, but don't buy if the price on 2 Mar 2026 is 200 USD.", said)

    def test_the_same_reason_twice_is_said_once(self):
        said = lines(both(f'{LATE}{SWITCH} What if the supplier is 30 days late?', (6, 250), (6, 250)))
        self.assertEqual(said[-1], f'Both answers go against the facts: you run out with your current supplier, but not with the backup supplier. {TRUST}')

    def test_a_figure_that_these_facts_do_not_use_can_explain_the_votes(self):
        for name, value, unit in (('price', '900', 'USD'), ('disruption_days', '60', 'days')):
            fields = copy.deepcopy(read(ON_TIME + SWITCH)['fields'])
            fields['metrics'].append({'name': name, 'unit': unit, 'use': True})
            fields['rows'][0]['values'].append(value)
            self.assertNotIn(TRUST, ' '.join(lines(pack_runs.document(report(250, 6), pack_tools.preview(fields)))), name)

    def test_small_words(self):
        body = read(LATE + SWITCH)
        raised = pack_tools.preview(dict(body['fields'], statement='Raise prices'))
        self.assertIn('Most personas (AI advisers) agree with “Raise prices”. That is 200 of 256.', lines(pack_runs.document(report(200, 56), raised)))
        dollars = lines(vote('Buy now.\n' + PRICES.replace('(USD)', '($)').replace(',97,', ',97.5,'), 200, 56, pack='finance'))
        self.assertEqual(dollars[0], 'Over the dates in your data, the price went down from $100 to $97.5 (2.5%).')
        crates = lines(both(f'{ON_TIME.replace("units", "crates")}{SWITCH} What if sales are 1500 a day?', (6, 250), (6, 250)))
        self.assertIn('If sales are 1,500 crates a day,', crates[1])
        for name, verb in (('gas', 'is'), ('Status', 'is'), ('orders', 'are'), ('loss', 'is')):
            self.assertEqual(simple_words._is(name), verb, name)


class EveryLineTests(unittest.TestCase):
    def test_plain_short_and_no_promise_in_every_kind_of_result(self):
        docs = []
        for votes in ((250, 6), (6, 250), (128, 128), (20, 20, 216), (20, 10, 0)):
            silent = 256 - sum(votes)
            docs += [vote(text, *votes, *([0] * (3 - len(votes))), silent=silent, pack=pack) for text, pack in ((LATE + SWITCH, 'supply_chain'), (ON_TIME + SWITCH, 'supply_chain'), (SHORT + LASTS, 'defense'), ('Sell now.\n' + PRICES, 'finance'))]
            for more in ((250, 6), (6, 250), (128, 128), (20, 20, 216)) if not silent else (votes,):
                again = report(*votes, silent=silent), report(*more, silent=silent)
                docs += [both(WhatIfTests.ASKED, *again), both(f'{ENOUGH}{LASTS} What if the disruption is 60 days?', *again, pack='defense')]
            docs += [plan(PlanTests.ASKED, votes[0], min(votes[1], 255 - votes[0]), 0)]
        for doc in docs:
            box = simple_words.result(doc)
            text = ' '.join(re.sub(r'“[^”]*”', 'it', line) for line in box['lines'])
            self.assertTrue(1 <= len(box['lines']) <= 4, box)
            self.assertEqual(box['end'], END)
            self.assertIsNone(HARD_WORDS.search(text), text)
            self.assertIsNone(PROMISES.search(text), text)
            self.assertLessEqual(max(len(line) for line in box['lines']), 215, box)
            self.assertLessEqual(text.count('AI '), 1, 'personas are explained once: ' + text)
            self.assertNotRegex(text, r'None|nan|\{|\}|  |\.\.')

    def test_nothing_here_asks_the_model_or_changes_what_is_saved(self):
        doc = vote(LATE + SWITCH, 200, 56)
        before = digest(doc)
        with patch('core.translator.ask', side_effect=AssertionError('model')), patch('socket.socket.connect', side_effect=AssertionError('network')):
            simple_words.result(doc)
        self.assertEqual(digest(doc), before)

    def test_old_and_damaged_results_never_fail(self):
        doc = vote(LATE + SWITCH, 200, 56)
        old = {key: value for key, value in doc.items() if key not in ('facts', 'no_facts', 'skipped')}
        self.assertEqual(lines(old), ['Most personas (AI advisers) say: switch to the backup supplier now. That is 200 of 256.'], 'saved before facts existed: the votes only')
        for broken in ({}, {'status': 'complete'}, {'mode': 'what_if'}, {'mode': 'plan', 'status': 'complete'}, dict(doc, facts=[{'id': 'current', 'text': '', 'formula': 'x'}], votes={}), None):
            self.assertIsNone(simple_words.result(broken), broken)
        self.assertIsNone(simple_words.on_card(dict(read(LATE + SWITCH), facts=[{'id': 'current'}]))['simple'])


class RunTests(RunBoundary):
    def test_a_real_job_shows_it_and_neither_the_store_nor_chat_nor_the_personas_get_it(self):
        fields = read(LATE + SWITCH)['fields']
        self.use(lambda text: ballot(text, 'support'))
        doc = self.finished(self.submit(fields))['result']
        self.assertEqual(doc['simple']['lines'][:2], [RUNS_OUT, BACKUP])
        self.assertIn('All 256 personas (AI advisers) say: switch to the backup supplier now.', doc['simple']['lines'])
        self.assertFalse([text for text in self.heard if 'simple words' in text or 'AI advisers' in text])
        self.assertNotIn('AI advisers', self.chat()[-1])
        self.assertNotIn(b'In simple words', self.path.read_bytes(), 'worked out again each time, so old results have it too')
        again = self.get('/api/packs/saved/' + doc['run_id'], session_id=self.session).json()
        self.assertEqual(again['simple'], doc['simple'])

    def test_the_card_and_a_cancelled_or_failed_run(self):
        fields = read(LATE + SWITCH)['fields']
        card = self.http.post('/api/packs/preview', headers=self.headers, json={'fields': fields}).json()
        self.assertEqual(card['simple']['lines'][0], RUNS_OUT)
        self.assertEqual(card['not_used'], {'note': '', 'items': []})
        with no_model():
            typed = self.http.post('/api/packs/input', headers=self.headers, json={'pack': 'supply_chain', 'text': LATE + SWITCH, 'file': None, 'choice': ''}).json()
        self.assertEqual(typed['simple'], card['simple'])

        def refuse(text):
            raise OSError('no model')
        self.use(refuse)
        failed = self.finished(self.submit(fields))
        self.assertEqual((failed['state'], failed['simple']['lines']), ('failed', ['This run failed, so there is no answer.']))


class BrowserTests(RunBoundary):
    start_web = start_web

    def test_the_actual_page(self):
        node = os.environ.get('MAXIMUS_TEST_NODE') or shutil.which('node') or str(Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node')
        self.assertTrue(Path(node).is_file(), 'The check of the box requires Node and Playwright')
        shots = PROJECT_ROOT / 'build' / 'simple-words'           # kept (git-ignored) for review
        shots.mkdir(parents=True, exist_ok=True)
        gate = self.root / 'gate'
        plain = Fixture(stance=lambda persona, seed: 'support', proposal=dict(PROPOSAL, summary='Stock will run out in 3 days.', actions=['Call the backup supplier.'], risks=[]))

        async def worker(request):
            """Votes follow the facts; a run on 13 days of stock waits, so that it can be cancelled."""
            if not isinstance(request, str):
                return await plain(request)
            while 'last 13 days' in request and not gate.exists():
                await asyncio.sleep(.02)
            return ballot(request, 'support' if 'runs out' in request else 'oppose')
        self.jobs.pack_worker = worker
        env = dict(os.environ, MAXIMUS_PACK_BASE=self.start_web(), MAXIMUS_PACK_SESSION=self.session, MAXIMUS_PACK_GATE=str(gate), MAXIMUS_PACK_SHOT=str(shots / 'MODE.png'), TMPDIR=str(self.root))
        env.setdefault('NODE_PATH', str(Path(node).resolve().parents[1] / 'node_modules'))
        with no_model(STORY_FOUND):
            result = subprocess.run([node, str(PROJECT_ROOT / 'tests' / 'test_simple_words_browser.js')], capture_output=True, text=True, env=env, cwd=PROJECT_ROOT, timeout=240)
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-4000:])
        self.assertIn('PASS in simple words', result.stdout)


if __name__ == '__main__':
    unittest.main()
