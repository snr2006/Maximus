"""A figure keeps the period it was written with: "150 units a day" is per day, and nothing else ever becomes per day.

The model often answers only "units" for "150 units a day" (seen with qwen2.5:14b), so the period is read from the text.
"""
import unittest

from core import corrections, seed_input
from tests import isolation
from tests.test_corrections import apply
from tests.test_seed_input import asked, found, no_model, story, values
from tests.test_simple_input import SWITCH, attached, typed

DAILY = ('We sell 150 units a day.', 'We sell 150 units per day.', 'We sell 150 units/day.', 'We sell 150 units / day.', 'We sell 150 units each day.', 'We sell 150 units every day.',
         'We sell 150 units daily.', 'Every day we sell 150 units.', 'Each day we sell 150 units.', 'We sell 150 units (per day).', 'We sell 150 units on average per day.',
         'We sell 150 units to customers every day.', 'We have 16 days of stock and sell 150 units a day.', 'We sell 150 units every single day.',
         'We sell 150 UNITS A DAY!', 'We hold 150 boxes and sell 150 units a day.', 'Daily sales are 150 units.', 'Our daily demand is 150 units.', 'We sell 150 units a day this week.', '150 units are sold every day.',
         'Daily sales of milk and bread are 150 units.', 'Weekly sales are high, daily sales are 150 units.')
KEPT = (('We sell 1400 units a week.', '1400', 'units a week'), ('We sell 1400 units per week.', '1400', 'units a week'), ('We sell 1400 units weekly.', '1400', 'units a week'),
        ('Weekly sales are 1400 units.', '1400', 'units a week'), ('We sell 6000 units every month.', '6000', 'units a month'), ('Monthly demand is 6000 units.', '6000', 'units a month'),
        ('We get daily calls and sell 1400 units a week.', '1400', 'units a week'), ('We sell 150 units.', '150', ''), ('We get daily calls and sold 150 units.', '150', ''))
UNCLEAR = ('We sell 150 units every 2 days.', 'We sell 150 units every other day.', 'We sell 150 units every second day.', 'We sell 150 units per working day.', 'We sell 150 units a working day.',
           'We sell 150 units in 3 days.', 'We sell 150 units five days a week.', 'We sell 150 units a day per shop.', 'We sell 150 units per shop per day.', 'We sell 150 units a day each.', 'We sell 150 units per day/shift.', 'We sold 150 units a day ago.',
           'We sell 150 units on weekdays.', 'We sell 150 units every day except Sunday.', 'We sold 150 units last month.', 'We sold 150 units yesterday.', 'Every other day we sell 150 units.',
           'We sell 150 units a day or 150 units a week.', 'Last week we sold 150 units.')


def setUpModule():
    isolation.module_setup('daily', chat=True)


def tearDownModule():
    isolation.module_teardown('daily')


def sales(text, unit='units', value='150'):
    return story((found('daily_sales', value, unit, text),), text=text)


class SentenceTests(unittest.TestCase):
    def test_every_daily_wording_is_per_day_whatever_unit_the_model_answers(self):
        for text in DAILY:
            for unit in ('units', 'units/day', 'units a day'):
                with self.subTest(text=text, unit=unit):
                    self.assertEqual(values(sales(text, unit))['daily_sales'], ('150', 'units/day'))
        self.assertEqual(values(sales('We sell 150 boxes every day.', 'boxes'))['daily_sales'], ('150', 'boxes/day'))

    def test_the_missing_fact_and_the_card_show_it(self):
        lines = 'We have 16 days of stock and sell 150 units a day.', 'Our supplier normally needs 12 days to deliver.', 'It is 15 days late.'
        fields = story((found('stock_on_hand', '16', 'days', lines[0]), found('daily_sales', '150', 'units', lines[0]),
                        found('normal_lead_time', '12', 'days', lines[1]), found('current_delay', '15', 'days', lines[2])), text=' '.join(lines))
        result = seed_input.prepare(fields)
        self.assertEqual(result['missing'], [])
        self.assertIn({'label': 'Sales', 'value': '150 units a day', 'field': 'rows.0.values.1'}, result['plain'])
        self.assertIn('Current supplier: 1650 units of demand cannot be met.', [fact['text'] for fact in result['facts']])
        self.assertIn('- Daily sales are 150 units.', result['text'])

    def test_another_period_is_kept_as_written(self):
        for text, value, unit in KEPT:
            for answer in ('units', 'units/day'):
                with self.subTest(text=text, answer=answer):
                    got = values(sales(text, answer, value))['daily_sales']
                    self.assertEqual(got, (value, unit))
        self.assertEqual(values(sales('We sell 6000 units per month.', 'units per month', '6000'))['daily_sales'], ('6000', 'units per month'))

    def test_an_unclear_period_is_asked_about(self):
        for text in UNCLEAR:
            for unit in ('units', 'units/day', 'units a day'):
                with self.subTest(text=text, unit=unit):
                    fields = sales(text, unit)
                    self.assertEqual(values(fields)['daily_sales'], ('', 'units/day'))
                    question = seed_input.prepare(fields)['asking']
                    self.assertEqual(question['question'], 'What is the number for sales (units a day)?')
                    self.assertIn(text[:40], question['hint'])

    def test_other_figures_keep_theirs_and_day_figures_are_left_alone(self):
        text = 'We burn 300 litres a day.'
        self.assertEqual(values(story((found('fuel', '300', 'litres', text),), text=text, pack='defense'))['fuel'], ('300', 'litres/day'))
        text = 'The price is 100 USD at the daily close.'
        self.assertEqual(values(story((found('price', '100', 'USD', text),), text=text, pack='finance'))['price'], ('100', 'USD'))
        text = 'Every day we check the stock, which lasts 21 days.'
        self.assertEqual(values(story((found('stock_on_hand', '21', 'days', text),), text=text))['stock_on_hand'], ('21', 'days'))


class ListTests(unittest.TestCase):
    REST = 'Stock: 16 days\n{}\nLead time: 12 days\nDelay: 15 days\nStatement: ' + SWITCH

    def read(self, line):
        with no_model():
            return typed(self.REST.format(line))

    def test_daily_wordings_in_a_list_or_a_table(self):
        for line in ('Sales: 150 units a day', 'Sales: 150 units each day', 'Sales: 150 units every day', 'Sales: 150 units daily', 'Daily sales: 150 units'):
            with self.subTest(line=line):
                result = self.read(line)
                self.assertEqual(values(result['fields'])['daily_sales'], ('150', 'units/day'))
                self.assertIn('Current supplier: 1650 units of demand cannot be met.', [fact['text'] for fact in result['facts']])
        for head, cell in (('sales', '150 units each day'), ('sales', '150 units daily'), ('sales (units each day)', '150'), ('sales (units daily)', '150')):
            with self.subTest(head=head, cell=cell):
                result = attached(f'stock (days),{head},lead_time (days),delay (days)\n16,{cell},12,15', 'a.csv')
                self.assertEqual(values(result['fields'])['daily_sales'], ('150', 'units/day'))

    def test_a_day_without_a_noun_asks_only_what_is_counted(self):
        for line in ('Sales: 150 a day', 'Sales: 150 per day', 'Sales: 150/day', 'Sales: 150 each day', 'Sales: 150 every day', 'Sales: 150 daily'):
            with self.subTest(line=line):
                result = self.read(line)
                self.assertEqual(values(result['fields'])['daily_sales'], ('150', ''))
                self.assertEqual(result['asking']['question'], 'Sales is 150. 150 what?')
                self.assertEqual(result['asking']['options'][0]['label'], 'units a day')

    def test_other_periods_in_a_list_are_kept_or_asked_about(self):
        self.assertEqual(values(self.read('Sales: 1400 units a week')['fields'])['daily_sales'], ('1400', 'units a week'))
        for line in ('Sales: 150 units every 2 days', 'Sales: 150 units every other day', 'Sales: 1400 units weekly', 'Sales: 150 units per working day'):
            with self.subTest(line=line):
                self.assertEqual(self.read(line)['asking']['question'], 'What is the number for sales?')


class CorrectionTests(unittest.TestCase):
    def setUp(self):
        self.fields = {}
        for unit in ('units/day', 'units', '', 'units a week'):
            with no_model():
                fields = typed(ListTests.REST.format('Daily sales: 200 units'))['fields']
            next(metric for metric in fields['metrics'] if metric['name'] == 'daily_sales')['unit'] = unit
            self.fields[unit] = fields

    def say(self, text, unit):
        with no_model():
            return corrections.read({'fields': self.fields[unit], 'text': text})

    def after(self, answer, unit):
        return values(apply(self.fields[unit], answer['edits'])['fields'])['daily_sales']

    def test_a_daily_correction_is_per_day_also_when_the_list_had_no_period(self):
        for unit in ('units/day', 'units', ''):
            for text in ('we sell 150 units a day', 'sales are 150 units per day', 'sales 150 units/day', 'sales are 150 units each day', 'we sell 150 units every day', 'sales are 150 units daily',
                         'daily sales are 150 units', 'every day we sell 150 units', '150 units a day', '150 units each day', '150 units daily', 'sales are 150 a day', 'sales are 150 each day'):
                with self.subTest(unit=unit, text=text):
                    answer = self.say(text, unit)
                    self.assertEqual(answer['kind'], 'change', answer)
                    self.assertEqual(self.after(answer, unit), ('150', 'units/day'))
                    self.assertEqual(answer['changes'][0]['new'], '150 units a day')
        self.assertEqual(self.after(self.say('the sales are 200 units a day', 'units'), 'units'), ('200', 'units/day'), 'the same number, now with its period')

    def test_a_week_becomes_a_day_only_by_a_tap_that_says_so(self):
        for unit in ('units/day', 'units', ''):
            for text in ('sales are 1400 units a week', 'weekly sales are 1400 units', 'we sell 1400 units every week'):
                with self.subTest(unit=unit, text=text):
                    answer = self.say(text, unit)
                    self.assertEqual(answer['kind'], 'ask')
                    self.assertEqual(answer['options'][0]['label'], '200 units a day (1400 ÷ 7)')
                    self.assertEqual(self.after(answer['options'][0], unit), ('200', 'units/day'))
        daily = self.say('we sell 150 units a day', 'units a week')
        self.assertEqual([option['label'] for option in daily['options']], ['150 units a week', '150 units a day'])

    def test_a_period_that_is_not_a_day_never_changes_the_daily_figure(self):
        for unit in self.fields:
            for text in ('we sell 150 units every 2 days', 'we sell 150 units every other day', 'we sell 150 units per working day', 'we sell 150 units in 3 days', 'we sold 150 units last month',
                         'sales are 6000 units a month'):
                with self.subTest(unit=unit, text=text):
                    answer = self.say(text, unit)
                    self.assertEqual(answer['kind'], 'answer', answer)
                    self.assertIn('Type the number for one day', answer['text'])

    def test_boxes_are_spelled_right(self):
        self.assertIn('150 boxes a day', [option['label'] for option in self.say('we sell 150 boxes a day', 'units/day')['options']])


if __name__ == '__main__':
    unittest.main()
