"""The numbers in a suggested plan, checked with plain code. The first two sentences are from a real run (docs/search-bar-tools.md).

Each line of the tables is a sentence and what must be shown beside it: nothing (``''``), ``wrong`` ("This may be wrong"),
``unknown`` ("This number is not from your data") or ``unchecked`` ("Not checked").
"""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import unittest
from unittest.mock import patch

from core import lead_persona, pack_runs, plan_check
from core.ingestion import PROJECT_ROOT
from core.live_replay import digest
from tests import isolation
from tests.test_lead_persona import Fixture, context
from tests.test_seed_input import no_model, start_web
from tests.test_suggest_plan import PlanBoundary as _PlanBoundary
from tests.test_what_if import PRICES, read

LATE = 'Stock: 21 days\nSales: 200 units/day\nNormal delivery time: 14 days\nDelay: 10 days\nBackup delivery time: 5 days\nBackup extra cost: 15%\nWhat should we do?'
ON_TIME = LATE.replace('Delay: 10', 'Delay: 0')
SHORT_OF_SUPPLIES = 'Supplies: 10 days\nDisruption: 30 days\nWhat should we do?'
ENOUGH_SUPPLIES = 'Supplies: 40 days\nDisruption: 30 days\nWhat should we do?'
FALLING = 'What should we do?\n' + PRICES                       # 100, 103, 97 USD: -3 (-3.0%), then -6 (-5.8%)
RISING = 'What should we do?\ndate,price (USD),volume (shares)\n2026-03-02T09:00:00Z,50,3500\n2026-03-05T09:00:00Z,54,7700\n'

SUPPLY = (
    # the real mistakes, word for word, and the rest of that plan
    ("Given the current supplier's delay, stock will run out in 3 days, leaving a 600-unit gap.", 'wrong'),
    ('Increase inventory buffers by 10% to mitigate future disruptions.', 'unknown'),
    ('Switching to the backup supplier, despite higher costs, ensures continuous supply with a 16-day buffer.', ''),
    ('Immediately switch to the backup supplier to avoid stockouts.', ''),
    ('Evaluate the feasibility of a third supplier with a shorter delivery time.', ''),
    ('Switching to the backup supplier may strain finances due to the 15% higher cost.', ''),
    ('A sudden surge in demand could quickly deplete the 16-day buffer from the backup supplier.', ''),
    # stock
    ('Stock will last 21 days.', ''),
    ('Current stock lasts 21 days.', ''),
    ('We have 21 days of stock on hand.', ''),
    ('Our 21-day stock covers demand for now.', ''),
    ('Inventory will be depleted in 21 days.', ''),
    ('We will run out of stock after 21 days.', ''),
    ('Stock runs out in three weeks.', ''),
    ('Stock runs out in twenty-one days.', ''),
    ('Stock will last about 21 days.', ''),
    ('Stock will run out in 21 days, 3 days before the delivery arrives.', ''),
    ('Stock will run out within 3 days.', 'wrong'),
    ('Stock could run out in just three days.', 'wrong'),
    ('Stock will be exhausted in 24 days.', 'wrong'),
    ('We only have 3 days of stock left.', 'wrong'),
    ('Inventory will last only 16 days.', 'wrong'),
    ('Stock runs out in one week.', 'wrong'),
    ('Stock runs out in a week.', 'wrong'),
    ('Stock will last 30 days.', 'wrong'),
    ('If we do nothing, stock will run out in 3 days.', 'wrong'),
    ('With only 5 days of inventory remaining, act now.', 'wrong'),
    # short or to spare
    ('Stock runs out 3 days before the delivery arrives.', ''),
    ("Stock will run out 3 days before the current supplier's delivery.", ''),
    ('Stock will be depleted three days before the next shipment.', ''),
    ('The delay creates a 3-day gap in stock.', ''),
    ('This leaves a 3-day shortfall with the current supplier.', ''),
    ('Staying with the current supplier means a stockout of 3 days.', ''),
    ('We face 3 days without stock.', ''),
    ('Switch to the backup supplier to avoid the 3-day stockout.', ''),
    ('The backup delivery arrives with 16 days of stock left.', ''),
    ('Ordering from the backup supplier leaves 16 days of stock.', ''),
    ('The backup supplier delivers 16 days before stock runs out.', ''),
    ('Stock runs out 10 days before the delivery arrives.', 'wrong'),
    ('The current supplier leaves a 24-day gap.', 'wrong'),
    ('The backup supplier leaves a 3-day gap.', 'wrong'),
    ('The backup supplier gives us a 21-day buffer.', 'unchecked'),
    ('The backup supplier gives us a 5-day buffer.', 'wrong'),
    ('The current supplier arrives with 16 days of stock left.', 'wrong'),
    # deliveries and the delay
    ('The backup supplier delivers in 5 days.', ''),
    ('The backup supplier can deliver within 5 days.', ''),
    ("Use the backup supplier's 5-day delivery.", ''),
    ('The backup supplier has a lead time of 5 days.', ''),
    ('Delivery from the current supplier takes 24 days.', ''),
    ('The current supplier now needs 24 days to deliver.', ''),
    ('The current supplier normally takes 14 days to deliver.', ''),
    ('The current supplier is 10 days late.', ''),
    ('The 10-day delay puts sales at risk.', ''),
    ('The current supplier is delayed by 10 days.', ''),
    ('The backup supplier delivers in 5 days, while the current supplier takes 24 days.', ''),
    ('The backup supplier takes 5 days instead of 24.', ''),
    ('The backup supplier takes 5 days compared to 24 days for the current supplier.', ''),
    ('The backup supplier is 19 days faster than the current supplier.', ''),
    ('The delay extends the delivery from 14 to 24 days.', ''),
    ('Switch to the backup supplier, as it delivers in 5 days compared to 24 days from the current supplier.', ''),
    ('This reduces the risk of running out of stock by 19 days.', ''),
    ('Switch to the backup supplier, as it delivers in 9 days compared to 24 days from the current supplier.', 'wrong'),
    ('The backup supplier delivers in 24 days.', 'wrong'),
    ('The backup supplier delivers in 14 days.', 'wrong'),
    ('The current supplier delivers in 5 days.', 'wrong'),
    ('The current supplier delivers in 10 days.', 'wrong'),
    ('The current supplier is 24 days late.', 'wrong'),
    ('The current supplier is 3 days late.', 'wrong'),
    ('The current supplier delivers in 14 days.', 'unchecked'),
    ('The backup supplier is 10 days late.', 'unchecked'),
    ("The supplier's 10-day delay means stock is gone three days before delivery.", ''),
    ('Stock covers only 21 of the 24 days we must wait.', ''),
    ('Since stock lasts 21 days and delivery takes 24, there is a 3-day gap.', ''),
    ("Current supplier's delivery will take 24 days, 3 days longer than our stock lasts.", ''),
    ('Order from the backup supplier today; it arrives in 5 days with 16 days of stock left.', ''),
    ('The delay adds 10 days to the usual 14-day delivery.', ''),
    ('Our inventory of 21 days will not cover the 24-day delivery.', ''),
    ('Inventory levels will drop to zero in 21 days.', ''),
    ('We need 3 more days of stock.', ''),
    ('We have 3 days until stock runs out.', 'wrong'),
    ('Our stock covers the next 3 days only.', 'wrong'),
    ('A stockout will occur within three days.', 'wrong'),
    ('There are 3 days left before we run out of stock.', 'wrong'),
    ('The backup supplier saves 15% on costs.', 'wrong'),
    ('The gap is 10 days.', 'wrong'),
    ('We need 30 days of stock.', 'unknown'),
    ('If demand doubles, stock will last 10 days.', 'unchecked'),
    # units and costs
    ('At daily sales of 200 units, the 3-day gap costs 600 units.', ''),
    ('Demand of 200 units per day cannot be met for 3 days.', ''),
    ('Without action, 600 units of demand will go unmet.', ''),
    ('We will lose 200 units of demand in total.', 'wrong'),
    ('600 units of demand cannot be met.', ''),
    ('We would lose 600 units of sales.', ''),
    ('The shortfall is 600 units.', ''),
    ('Daily sales are 200 units.', ''),
    ('We sell 200 units per day.', ''),
    ('At 200 units a day, stock is tight.', ''),
    ('The shortage of 200 units must be covered.', 'wrong'),
    ('Daily sales are 600 units.', 'wrong'),
    ('We sell 21 units per day.', 'wrong'),
    ('The backup supplier costs 15% more.', ''),
    ('Accept the 15 percent premium of the backup supplier.', ''),
    ('The extra cost of 15% is justified.', ''),
    ('The backup supplier is fifteen percent more expensive.', ''),
    ('The backup supplier costs 10% more.', 'wrong'),
    ('The backup supplier is 15% cheaper.', 'wrong'),
    ('The current supplier costs 15% more.', 'wrong'),
    # the number is known, the meaning is not
    ('Order 600 units today.', 'unchecked'),
    ('Review the situation in 5 days.', 'unchecked'),
    ('Raise the safety stock by 15%.', 'unchecked'),
    ('Sales will grow by 15%.', 'unchecked'),
    ('Reduce the lead time to 10 days.', 'unchecked'),
    ('Stock will not last 24 days.', 'unchecked'),
    ('Ask the third supplier for delivery in 5 days.', 'unchecked'),
    ('Keep half of the stock in reserve.', 'unchecked'),
    # nowhere in the data
    ('Negotiate a 5% discount.', 'unknown'),
    ('Contact two more suppliers this week.', 'unknown'),
    ('Review the plan within 48 hours.', 'unknown'),
    ('Set aside $5,000 for air freight.', 'unknown'),
    ('Build a safety stock of 30 days.', 'unknown'),
    ('Reduce the delay to 2 days.', 'unknown'),
    ('Order 1,000 units now.', 'unknown'),
    ('Finish by 5 March 2026.', 'unknown'),
    ('Order 10 units as a test.', 'unknown'),
    # no number at all
    ('Monitor deliveries 24/7 and double-check the orders.', ''),
    ('One option is to split the order.', ''),
    ('Step 1: call the backup supplier.', ''),
)
DEFENSE = (
    ('Supplies will last 10 days.', ''),
    ('We have 10 days of supplies for a 30-day disruption.', ''),
    ('The disruption lasts 30 days.', ''),
    ('Supply runs out 20 days before the disruption ends.', ''),
    ('There is a 20-day gap in supply.', ''),
    ('The supply will last until 20 days before a 30-day disruption ends.', ''),
    ('Supplies run out in 10 days, 20 days before the disruption ends.', ''),
    ('Current supplies cover only 10 of the 30 days.', ''),
    ('Our 10-day supply is not enough for the 30-day disruption.', ''),
    ('We need 20 more days of supplies to outlast the disruption.', ''),
    ('We need 30 days of supplies.', 'unchecked'),
    ('The 30-day disruption will exhaust supplies after 10 days.', ''),
    ('A 30-day supply is available.', 'wrong'),
    ('There is a 10-day shortfall.', 'wrong'),
    ('Supplies will run out in 20 days.', 'wrong'),
    ('Supplies will last 30 days.', 'wrong'),
    ('The disruption lasts 10 days.', 'wrong'),
    ('The disruption is expected to last 20 days.', 'wrong'),
    ('Supply runs out 10 days before the disruption ends.', 'wrong'),
    ('We have a 20-day buffer of supplies.', 'wrong'),
    ('Cut daily use by 50%.', 'unknown'),
    ('Ration supplies to last 30 days.', 'unchecked'),
    ('Run an exercise within 5 days.', 'unknown'),
    ('Review the plan in 10 days.', 'unchecked'),
)
ENOUGH = (
    ('Supply lasts 10 days beyond the disruption.', ''),
    ('There is a 10-day buffer after the disruption ends.', ''),
    ('Supplies last 40 days, longer than the 30-day disruption.', ''),
    ('Supply runs out 10 days before the disruption ends.', 'wrong'),
    ('We have only 10 days of supplies.', 'wrong'),
)
FINANCE = (
    ('The price fell by 3 USD (3.0%).', ''),
    ('The price fell 3% over the period.', ''),
    ('The price dropped from $100 to $97.', ''),
    ('The latest price is 97 USD.', ''),
    ('The highest price was $103.', ''),
    ('The lowest price is 97 USD.', ''),
    ('The price ranged between $97 and $103.', ''),
    ('The price dropped 5.8% in the last step.', ''),
    ('The price fell by $6 from $103 to $97.', ''),
    ('On 2 March 2026 the price was 103 USD.', ''),
    ('Volume rose to 8,800 shares.', ''),
    ('Between 1 March and 3 March 2026 the price fell by 3 USD.', ''),
    ('The price reached a high of $103 before falling to $97.', ''),
    ('Trading volume increased from 5,200 to 8,800 shares.', ''),
    ('Volume is 5,000 shares.', 'wrong'),
    ('The price fell to $90.', 'wrong'),
    ('The price fluctuated between $97 and $103 over three days.', ''),
    ('The price shows a decline from the peak of $103 to $97.', ''),
    ('The price rose by 7%.', 'wrong'),
    ('The price rose by 3%.', 'unchecked'),                  # from the first row to the second it did
    ('The price has fallen by 12%.', 'wrong'),
    ('The price fell by $20.', 'wrong'),
    ('The current price is 103 USD.', 'wrong'),
    ('The highest price was 97 USD.', 'wrong'),
    ('The lowest price was $90.', 'wrong'),
    ('On 2 March 2026 the price was 97 USD.', 'wrong'),
    ('Set a stop-loss at 97 USD.', 'unchecked'),
    ('Set a stop-loss at $90.', 'unknown'),
    ('Sell 50% of the position.', 'unknown'),
    ('Limit the loss to 5%.', 'unknown'),
    ('Reduce exposure by 3%.', 'unchecked'),
    ('Review the position in 30 days.', 'unknown'),
)
UP = (
    ('The price rose by 4 USD (8%).', ''),
    ('The price rose 8% to $54.', ''),
    ('The price fell by 8%.', 'wrong'),
    ('An 8% gain is worth protecting.', ''),
    ('The price rose by 4%.', 'wrong'),
)


def setUpModule():
    isolation.module_setup('plancheck', chat=True)


def tearDownModule():
    isolation.module_teardown('plancheck')


def plan_doc(text, pack='supply_chain', summary='A plan.', actions=('Act.',), risks=()):
    """What a run of this card would be saved with, without a run."""
    card = read(text, pack)
    assert not card['missing'], card['missing']
    return {'mode': 'plan', 'pack': card['pack'], 'fields': card['fields'], 'tool': card['tool'], 'data': card['data'], 'text': card['text'], 'left_out': card['left_out'],
            'facts': card['facts'], 'skipped': card['skipped'], 'plan': {'summary': summary, 'actions': list(actions), 'risks': list(risks)}}


def notes(doc):
    check = plan_check.check(doc)
    return [note for text in (check['summary'], *check['actions'], *check['risks']) for piece in text for note in piece['notes']]


def worst(doc, sentence):
    data = plan_check._Data(doc)                               # not through check(), which would hide a fault as "Not checked"
    kinds = [note['kind'] for part in plan_check._sentences(sentence) for note in plan_check._judge(part, data)]
    return next((kind for kind in ('wrong', 'unknown', 'unchecked') if kind in kinds), '')


class SentenceTests(unittest.TestCase):
    def table(self, text, pack, lines):
        doc = plan_doc(text, pack)
        for sentence, wanted in lines:
            with self.subTest(sentence=sentence):
                self.assertEqual(worst(doc, sentence), wanted)

    def test_supply_chain(self):
        self.table(LATE, 'supply_chain', SUPPLY)

    def test_defense(self):
        self.table(SHORT_OF_SUPPLIES, 'defense', DEFENSE)
        self.table(ENOUGH_SUPPLIES, 'defense', ENOUGH)

    def test_finance(self):
        self.table(FALLING, 'finance', FINANCE)
        self.table(RISING, 'finance', UP)

    def test_the_reviewers_sentences(self):
        """Nearly 2,000 sentences by three reviewers. "Not checked" is allowed for both kinds; these are the two faults that are not."""
        figures, lines, name = {}, [], ''
        for line in (Path(__file__).parent / 'fixtures' / 'plan_sentences.txt').read_text().splitlines():
            if line.startswith('FIGURES '):
                _, name, pack = line.split()
                figures[name] = [pack, []]
            elif line.startswith('  '):
                figures[name][1].append(line[2:])
            elif line and not line.startswith('#'):
                lines.append(line.split(' ', 2))
        docs = {name: plan_doc('\n'.join(text), pack) for name, (pack, text) in figures.items()}
        found = {}
        for name, label, sentence in lines:
            kind = worst(docs[name], sentence)
            found.setdefault((name.partition('-')[0] if '-' in name else 'one', label), []).append(kind)
            with self.subTest(figures=name, sentence=sentence):
                if label == 'G':
                    self.assertNotEqual(kind, 'wrong', 'a right sentence')
                else:
                    self.assertNotEqual(kind, '', 'a wrong or unknown number without a note')
        self.assertGreater(len(lines), 1900)
        for reviewer, wrong, silent in (('one', .75, .6), ('two', .7, .45), ('three', .6, .5)):      # what each set gave, a little lower
            bad, good = found[reviewer, 'B'], found[reviewer, 'G']
            self.assertGreater(bad.count('wrong') / len(bad), wrong, 'most wrong ones are called wrong')
            self.assertGreater(good.count('') / len(good), silent, 'many right ones have no note')
            self.assertLess(good.count('unknown') / len(good), .1, 'few right ones are "not from your data": sums the page does not show')

    def test_other_wordings(self):
        self.table(LATE, 'supply_chain', (
            ('Lost demand from the shortage (600 units) hurts sales.', ''), ('Lost demand from the shortage (200 units) hurts sales.', 'wrong'),
            ('We must cover 200 units of daily demand.', ''), ('We have 600 units of daily demand.', 'wrong'),
            ('The supplier pushed the delivery back by 10 days.', ''), ('The supplier pushed the delivery back by 14 days.', 'wrong'),
            ('Supplier delay: 10 days.', ''), ('Supplier delay: 21 days.', 'wrong'),
            ('The order arrives 3 days after stock runs out.', ''), ('3 days after stock runs out, the delivery arrives.', ''), ('10 days after stock runs out, the delivery arrives.', 'wrong'),
            ('3 days before the delivery, stock runs out.', ''), ('10 days before the delivery, stock runs out.', 'wrong'),
            ('The backup supplier gives a safe buffer (16 days).', ''), ('The backup supplier gives a safe buffer (10 days).', 'wrong'),
            ("The backup supplier's shortfall is 3 days.", 'wrong'), ('The backup supplier would cost us 600 units of demand.', 'unchecked'),
            ('The current supplier delivers 16 days before stock runs out.', 'wrong'), ('The current supplier takes 19 days longer than the backup supplier.', ''),
            ('The backup supplier delivers in 5 days, 16 days before stock runs out.', '')))
        self.table(FALLING, 'finance', (('The price touched a 103 USD high.', ''), ('The price touched a 100 USD high.', 'wrong'), ('The price is near its 97 USD low.', ''), ('The price is near its 100 USD low.', 'wrong'),
            ('The price fell 5.8% from its peak of 103 USD to 97 USD.', ''), ('The price fell 3% from its peak of 103 USD to 97 USD.', 'unchecked'), ('The price fell 3% from 1 March 2026 to 3 March 2026.', '')))

    def test_sentences_the_model_wrote_for_other_figures(self):
        self.table('Stock: 42 days\nSales: 75 units/day\nNormal delivery time: 19 days\nDelay: 15 days\nBackup delivery time: 10 days\nBackup extra cost: 30%\nWhat should we do?', 'supply_chain', (
            ("Given the current supplier's 15-day delay, stock will last 8 days beyond the expected delivery.", ''), ('Switching to the backup supplier would ensure timely delivery but at a 30% higher cost.', '')))
        self.table('Stock: 9 days\nSales: 1500 units/day\nNormal delivery time: 18 days\nDelay: 8 days\nWhat should we do?', 'supply_chain', (
            ("Current supplier's delay will cause a 25,500-unit shortage in 17 days.", 'wrong'), ('Expedite current order to the supplier to reduce the 26-day delivery time.', '')))
        self.table('Supplies: 16 days\nDisruption: 52 days\nWhat should we do?', 'defense', (
            ('The current supply can last until day 36 of a 52-day disruption, leaving a 16-day gap.', 'wrong'), ('The current supply will deplete 36 days before the 52-day disruption ends.', '')))

    def test_with_no_delay_the_current_supplier_has_stock_to_spare(self):
        self.table(ON_TIME, 'supply_chain', (
            ('The current supplier delivers in 14 days.', ''), ('The current supplier arrives with 7 days of stock left.', ''), ('Stock runs out 7 days before the delivery arrives.', 'wrong'),
            ('The backup supplier leaves a 16-day buffer.', ''), ('The current supplier leaves a 16-day buffer.', 'wrong')))

    def test_the_same_words_are_judged_by_the_figures(self):
        """The two real sentences are right when the figures are others, so no wording is wrong by itself."""
        self.assertEqual(worst(plan_doc(LATE.replace('Stock: 21', 'Stock: 3')), 'Stock will run out in 3 days.'), '')
        self.assertEqual(worst(plan_doc(LATE.replace('Backup extra cost: 15%', 'Backup extra cost: 10%')), 'The backup supplier costs 10% more.'), '')


class NoteTests(unittest.TestCase):
    def test_a_wrong_number_comes_with_the_correct_fact(self):
        note, = [note for note in notes(plan_doc(LATE, summary=SUPPLY[0][0]))]
        self.assertEqual((note['kind'], note['number'], note['say']), ('wrong', '3 days', 'This may be wrong'))
        self.assertEqual(note['facts'][0], 'Stock on hand will last 21 days.')
        self.assertIn('Current supplier: stock runs out 3 days before the delivery arrives.', note['facts'], 'and what the 3 days really are')

    def test_the_other_two_say_only_what_is_known(self):
        first, second = notes(plan_doc(LATE, summary='Raise the buffer by 10%.', actions=['Order 600 units.']))
        self.assertEqual((first['say'], first['number'], first['facts']), ('This number is not from your data', '10%', []))
        self.assertEqual((second['say'], second['number'], second['facts']), ('Not checked', '600 units', []))

    def test_the_plans_words_are_never_changed_or_hidden(self):
        words = ['  Stock runs out in 3 days!  Is 10% enough?\nCall e.g. Smith & Co. at 9.30. <b>Go</b> ', 'No end', '3 days', '…', '“Stock lasts 3 days.” Then stop.']
        doc = plan_doc(LATE, summary=words[0], actions=words[1:4], risks=words[4:])
        before = copy.deepcopy(doc)
        check = plan_check.check(doc)
        self.assertEqual(doc, before)
        self.assertEqual([''.join(piece['text'] for piece in text) for text in (check['summary'], *check['actions'], *check['risks'])], words)

    def test_each_warning_is_beside_its_own_sentence(self):
        check = plan_check.check(plan_doc(LATE, summary='Stock lasts 21 days. It runs out in 3 days. Order now.', actions=['Wait.', 'Add 10%.']))
        self.assertEqual([[note['kind'] for note in piece['notes']] for piece in check['summary']], [[], ['wrong'], []])
        self.assertEqual([[note['kind'] for piece in text for note in piece['notes']] for text in check['actions']], [[], ['unknown']])

    def test_the_line_at_the_top(self):
        line = plan_check.check(plan_doc(LATE, summary=SUPPLY[0][0], actions=[SUPPLY[1][0], 'Order 600 units.']))['line']
        self.assertEqual(line, 'Check the numbers in this plan: 1 may be wrong, 1 is not from your data and 1 was not checked. The agree votes do not prove that the numbers are right.')
        line = plan_check.check(plan_doc(LATE, summary='Add 10%. Add 20%.'))['line']
        self.assertEqual(line, 'Check the numbers in this plan: 2 are not from your data. The agree votes do not prove that the numbers are right.')

    def test_no_warning_never_becomes_praise(self):
        check = plan_check.check(plan_doc(LATE, summary='Stock lasts 21 days.'))
        self.assertEqual(check['line'], '')
        self.assertNotRegex(json.dumps(check), r'(?i)correct|right|verified|passed|\bok\b')

    def test_numbers_the_user_typed_as_words_are_theirs_but_not_checked(self):
        doc = plan_doc(LATE)
        doc['tool'] = dict(doc['tool'], question='What should we do in the next 45 days?')
        self.assertEqual(worst(doc, 'Hold out for 45 days.'), 'unchecked')
        doc['fields']['brief'] = 'The contract ends in 60 days.'
        self.assertEqual(worst(doc, 'Leave the contract in 60 days.'), 'unchecked')

    def test_a_removed_fact_is_still_used_to_check(self):
        doc = plan_doc(LATE)
        doc = dict(doc, fields=dict(doc['fields'], removed=['current']), facts=[fact for fact in doc['facts'] if fact['id'] != 'current'])
        self.assertEqual(worst(doc, 'Stock runs out 3 days before the delivery arrives.'), '')
        self.assertEqual(worst(doc, 'Stock runs out 9 days before the delivery arrives.'), 'wrong')

    def test_when_nothing_could_be_calculated_nothing_is_called_wrong(self):
        doc = plan_doc(LATE)
        doc = dict(doc, facts=[], skipped=[{'item': 'Calculations', 'reason': 'the rows are about different things'}])
        self.assertEqual((worst(doc, 'Stock will run out in 3 days.'), worst(doc, 'Stock will last 21 days.')), ('unknown', 'unchecked'))


class SafetyTests(unittest.TestCase):
    def test_no_model_is_asked(self):
        with patch('core.translator.ask', side_effect=AssertionError('model')), patch('core.swarm.local_reason', side_effect=AssertionError('model')):
            self.assertTrue(plan_check.check(plan_doc(LATE, summary=SUPPLY[0][0]))['line'])

    def test_signs_the_check_uses_itself_change_nothing(self):
        self.assertEqual(worst(plan_doc(LATE), 'Our #1 worry: stock will run out in ~3 days.'), 'wrong')

    def test_strange_and_long_texts_are_quick_and_never_fail(self):
        doc = plan_doc(LATE)
        for text in ('3 days ' * 57, 'stock ' * 66, '9' * 400, '1,' * 200, 'run out in ' * 36, '3-' * 200, '$' * 400, 'one two three ' * 28, '٣ days', '3 days', '²³ days', '1e999 days', '0 days', '-0', '99.99.99', '(((((3%)))', '#1 is ~3 days #2', '~~##',  '\ud83d 3 days',
                     'stock of the the the the the ' * 13 + '3 days', '.' * 400, '3. ' * 130):
            with self.subTest(text=text[:20]):
                for part in plan_check._sentences(text):
                    plan_check._judge(part, plan_check._Data(doc))                 # no fault that check() would hide
                began = time.perf_counter()
                check = plan_check.check(dict(doc, plan={'summary': text, 'actions': [text[:200]] * 4, 'risks': []}))
                self.assertLess(time.perf_counter() - began, 1)
                self.assertEqual(''.join(piece['text'] for piece in check['summary']), text)

    def test_a_fault_in_the_check_never_costs_the_result(self):
        doc = plan_doc(LATE, summary='Stock lasts three weeks. Act now.')
        with patch.object(plan_check, '_judge', side_effect=RuntimeError('fault')), self.assertLogs(plan_check.LOG):
            check = plan_check.check(doc)
        self.assertEqual([[note['say'] for note in piece['notes']] for piece in check['summary']], [['Not checked'], []])
        self.assertIn('1 was not checked', check['line'])
        doc['data'] = {'broken': True}
        with self.assertLogs(plan_check.LOG):
            self.assertEqual([note['say'] for note in notes(doc)], ['Not checked'])


class SavedPlanTests(unittest.TestCase):
    def test_an_old_result_gets_the_warnings_and_keeps_its_votes_and_text(self):
        doc = dict(plan_doc(LATE, summary=SUPPLY[0][0], actions=[SUPPLY[1][0]]), votes={'agree': 255, 'disagree': 0, 'unsure': 0})
        before, print_ = copy.deepcopy(doc), digest(doc)
        seen = pack_runs.shown(doc)
        self.assertEqual((doc, digest(doc)), (before, print_), 'the saved bytes are not touched')
        self.assertEqual((seen['plan'], seen['votes'], seen['text']), (before['plan'], before['votes'], before['text']))
        self.assertIn('1 may be wrong and 1 is not from your data', seen['check']['line'])

    def test_a_vote_and_a_failed_plan_get_no_check(self):
        doc = plan_doc(LATE)
        self.assertNotIn('check', pack_runs.shown(dict(doc, plan=None)))
        vote = {key: value for key, value in doc.items() if key not in ('mode', 'plan', 'tool')}
        self.assertNotIn('check', pack_runs.shown(vote))
        self.assertNotIn('check', pack_runs.shown(dict(vote, mode='what_if')))


REAL = {'summary': SUPPLY[0][0] + ' ' + SUPPLY[2][0], 'actions': [SUPPLY[3][0], SUPPLY[4][0], SUPPLY[1][0], 'Conduct a risk assessment for supply chain dependencies.'], 'risks': [SUPPLY[5][0], SUPPLY[6][0]]}


class RunTests(_PlanBoundary):
    def everyone_agrees(self, proposal):
        self.fixture = self.jobs.pack_worker = Fixture(stance=lambda persona, seed: 'support', proposal=proposal)

    def test_the_real_plan_is_warned_about_although_all_reviewers_agree(self):
        self.everyone_agrees(REAL)
        doc = self.finished(self.start(self.card(LATE)))['result']
        self.assertEqual((doc['votes']['agree'], doc['plan']), (255, REAL))
        self.assertEqual([(note['kind'], note['number']) for note in notes(doc)], [('wrong', '3 days'), ('unknown', '10%')])
        self.assertEqual(doc['check'], plan_check.check(doc))
        for _, body in self.fixture.reviews():                  # the reviewers get what they always got
            self.assertEqual(context(body)['proposal'], REAL)
            self.assertNotIn('may be wrong', json.dumps(body))
        message, = self.chat()
        for words in ('3 days, leaving', 'may be wrong', 'not from your data'):
            self.assertNotIn(words, message, 'Chat gets what it always got')

    def test_a_plan_saved_before_the_check_existed_replays_with_its_votes_text_and_the_warnings(self):
        self.everyone_agrees(REAL)
        with patch.object(plan_check, 'check', side_effect=lambda doc: None):
            old = self.finished(self.start(self.card(LATE)))['result']
        self.assertIsNone(old['check'])
        saved = self.path.read_bytes()
        again = self.get('/api/packs/saved/' + old['run_id'], session_id=self.session).json()
        self.assertEqual([again[key] for key in ('plan', 'votes', 'objections', 'text', 'result', 'facts', 'created')], [old[key] for key in ('plan', 'votes', 'objections', 'text', 'result', 'facts', 'created')])
        self.assertIn('1 may be wrong and 1 is not from your data', again['check']['line'])
        self.assertEqual(self.path.read_bytes(), saved, 'opening it writes nothing')

    def test_incognito_gets_the_warnings_and_saves_nothing(self):
        self.everyone_agrees(REAL)
        doc = self.finished(self.start(self.card(LATE), session=self.private, incognito=True), self.private, True)['result']
        self.assertIn('1 may be wrong', doc['check']['line'])
        self.assertFalse(self.path.exists())


class BrowserTests(_PlanBoundary):
    start_web = start_web

    def test_the_actual_page(self):
        node = os.environ.get('MAXIMUS_TEST_NODE') or shutil.which('node') or str(Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node')
        self.assertTrue(Path(node).is_file(), 'The warnings check requires Node and Playwright')
        shots = PROJECT_ROOT / 'build' / 'plan-check'           # kept (git-ignored) for review
        shots.mkdir(parents=True, exist_ok=True)
        drafts = [REAL, dict(REAL, summary='<b>Stock</b> lasts 21 days.', actions=['Call them today. Order 600 units.'], risks=[]), dict(REAL, summary='Stock lasts 21 days.', actions=['Call the backup supplier.'], risks=[])]

        class Drafts(Fixture):
            async def __call__(self, body):
                if body['format'] == lead_persona.PROPOSAL_SCHEMA:
                    self.proposal = drafts.pop(0)
                return await super().__call__(body)
        self.jobs.pack_worker = Drafts(stance=lambda persona, seed: 'support')
        env = dict(os.environ, MAXIMUS_PACK_BASE=self.start_web(), MAXIMUS_PACK_SESSION=self.session, MAXIMUS_PACK_SHOT=str(shots / 'MODE.png'), MAXIMUS_PACK_TEXT=LATE, TMPDIR=str(self.root))
        env.setdefault('NODE_PATH', str(Path(node).resolve().parents[1] / 'node_modules'))
        with no_model():
            result = subprocess.run([node, str(PROJECT_ROOT / 'tests' / 'test_plan_check_browser.js')], capture_output=True, text=True, env=env, cwd=PROJECT_ROOT, timeout=240)
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-4000:])
        self.assertIn('PASS plan check', result.stdout)


if __name__ == '__main__':
    unittest.main()
