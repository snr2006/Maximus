"""Which of the three the typed words ask for: many wordings, one plain-code rule, no model."""
import re
import unittest
from unittest.mock import patch

from core import pack_modes
from core.ingestion import PROJECT_ROOT

VOTE = (
    'Switch to the backup supplier now.', 'Should we switch to the backup supplier?', 'Stay with the current supplier.', 'Buy now.', 'Sell now or hold?',
    'We have 21 days of stock. The supplier is 10 days late. Switch to the backup supplier now.', 'Stock: 60 days\nSales: 200 units/day', '',
    'Vote on: What if we lose the contract', 'Statement: Suggest a plan to the board', 'Let them vote on switching to the backup.', 'Do not switch to the backup supplier.', 'Postpone the expansion plan.',
    'The plan is to hold 60 days of stock. Order from both suppliers now.', 'Our manager suggested a new supplier last week. Stock is 21 days. Switch now.', 'Is it a good time to buy?',
    'We planned to sell 200 units a day.', 'No plan needed, just vote. Buy now.', 'Buy now, not a what if.', "Don't suggest a plan. Sell now.", 'Should we pay for air freight?',
    'The supplies will last until the disruption ends.', 'We should switch to the backup supplier.', 'Approve the recovery plan.', 'Is this wise?', 'Reject the proposal.',
    'Our backup supplier delivers in 5 days. Switch now.', 'He asked "what if the supplier is late?" Switch to the backup supplier now.', 'The note says “suggest a plan”. Buy now.',
    'Order from both suppliers now.', 'Use less from today.', 'Keep the current plan.', 'Why is the delay 10 days?', 'Switch to the backup supplier now, if possible.', 'Call me if needed. Buy now.')
WHAT_IF = (
    'What if the supplier is 10 days late?', 'what if sales double', 'WHAT IF THE SUPPLIER IS 10 DAYS LATE', 'What-if: supplier 10 days late', 'Switch to the backup supplier now. What if the supplier is 10 days late?',
    'Switch now, but what if the delay is 12 days?', 'What happens if the supplier is 10 days late?', 'What would happen if sales rise to 300 units a day?', 'What happens to our stock if sales are 300 units a day?',
    'Would the vote change if the supplier is 10 days late?', 'How would the votes look if the price drops to 90?', 'What if the supplier is 10 days late, should we switch to the backup supplier?',
    'and what if stock is only 10 days?', 'What about if the delay grows to 20 days?', 'Run a what-if with a delay of 10 days', 'What if it gets worse?', 'Would they still support it if the price was 90?',
    'Does the answer change if the backup takes 9 days?', 'Buy now. What would change if the last price is 80?', 'Stay with the current supplier. What if the disruption lasts 40 days?',
    'Hi Maximus, what if the delay is 9 days?', 'We have 21 days of stock and delivery takes 14 days, what if the supplier is 10 days late?', 'What will happen when the supplier is 10 days late?',
    'Would you still switch if the delay was 3 days?', 'Should we buy? What if the price falls to 80?', 'What’s the result, what if the delay is 9 days?', 'OK so what if the backup costs 30% more?', 'Whatif the supplier is 10 days late')
PLAN = (
    'What should I do?', 'What should we do?', 'what can we do now?', 'What do you suggest?', 'What would you recommend?', 'Suggest a plan.', 'Please give me a plan', 'Help me decide', 'How should we respond?',
    'How do we avoid running out?', 'What is the best course of action?', 'Any ideas?', 'What are my options?', 'what now?', 'Can you suggest something?', 'I need a plan.', 'Make a plan to keep the next shipment on time.',
    'We have 21 days of stock and the supplier is 10 days late, what should we do?', 'Advise me.', 'What’s the best way forward?', 'Tell me what to do', 'Draft a response plan', 'Recommend next steps',
    'How can we keep selling until the delivery arrives?', 'What is our next step?', 'Come up with a plan', 'Why not suggest a plan?', 'How to handle this?', 'Don’t vote, suggest a plan', 'What should I do about the late supplier?',
    'Find a solution', 'I want some advice', 'Our supplier is 10 days late. We have 21 days of stock. What do we do?', 'What would you do?', 'Got any suggestions?', 'How best to respond?', 'Work out a recovery plan for me', 'How do we cut costs?', 'How can we stay open?')
UNCLEAR = (
    'What should I do if the supplier is 10 days late?', 'Switch to the backup supplier now. What should I do?', 'Suppose the supplier is 10 days late.', 'If the supplier is 10 days late, should we switch to the backup supplier?',
    'What if we switch to the backup supplier now?', 'What if we do nothing?', 'Should we switch if the supplier is 10 days late?', 'Imagine sales are 300 units a day.', 'Which option is better?', 'What do you think?',
    'Compare with a delay of 10 days', 'What if the supplier is 10 days late? What should I do?', 'Please help', 'Should we make a plan?', 'How would it be with a delay of 10 days?', 'Assume the delay is 5 days',
    'Any thoughts?', 'Is there a plan?', 'Try the scenario with sales of 300', 'What if we had switched to the backup?')


class ChoiceTests(unittest.TestCase):
    def test_many_wordings_choose_the_right_one_or_ask(self):
        for wanted, wordings in (('vote', VOTE), ('what_if', WHAT_IF), ('plan', PLAN), ('', UNCLEAR)):
            for words in wordings:
                with self.subTest(words=words, wanted=wanted or 'ask'):
                    chosen = pack_modes.choose(words)
                    self.assertEqual(chosen['mode'], wanted)
                    self.assertEqual(sorted(chosen['options']), [] if wanted else sorted(pack_modes.MODES), 'a question offers all three')

    def test_the_ones_that_fit_come_first_in_a_question(self):
        self.assertEqual(pack_modes.choose('What if we do nothing?')['options'][:2], ['vote', 'what_if'])
        self.assertEqual(pack_modes.choose('What should I do if the supplier is 10 days late?')['options'], ['what_if', 'plan', 'vote'])

    def test_the_model_is_never_asked(self):
        with patch('core.translator.ask', side_effect=AssertionError('model')), patch('core.swarm.local_reason', side_effect=AssertionError('model')):
            for words in (*VOTE, *WHAT_IF, *PLAN, *UNCLEAR):
                pack_modes.choose(words)

    def test_the_supposed_change_is_taken_out_of_the_data(self):
        for words, rest, asked in (
                ('We have 21 days of stock. What if the supplier is 10 days late?', 'We have 21 days of stock.', ['the supplier is 10 days late']),
                ('Delivery takes 14 days, what if the supplier is 10 days late?', 'Delivery takes 14 days.', ['the supplier is 10 days late']),
                ('Switch now, but what if the delay is 12 days?', 'Switch now.', ['the delay is 12 days']),
                ('What if the supplier is 10 days late, should we switch?', 'Should we switch?', ['the supplier is 10 days late']),
                ('Should we switch if the supplier is 10 days late?', 'Should we switch?', ['the supplier is 10 days late']),
                ('What if the delay is 9 days, switch to the backup supplier?', 'Switch to the backup supplier.', ['the delay is 9 days']),
                ('Stock: 21 days\nWhat if the supplier\nis 10 days late?\nSales: 200 units/day', 'Stock: 21 days\n\nSales: 200 units/day', ['the supplier is 10 days late']),
                ('Run a what-if with a delay of 10 days', '', ['a delay of 10 days']),
                ('What if the delay is 9 days? What if sales are 300?', '', ['the delay is 9 days', 'sales are 300'])):
            with self.subTest(words=words):
                self.assertEqual(tuple(pack_modes.take(words, 'what_if')), (rest, asked))
                self.assertFalse(set(re.findall(r'\d+', ' '.join(asked))) & set(re.findall(r'\d+', rest)), 'a supposed number never stays with the data')

    def test_every_typed_number_stays_with_the_data_or_becomes_the_change(self):
        for words, now, then in (
                ('What happens to our 21 days of stock if sales are 300 units a day?', 'Our 21 days of stock.', ['sales are 300 units a day']), ('What about 21 days of stock if the delay is 9 days?', '21 days of stock.', ['the delay is 9 days']),
                ('Would they still switch with 21 days of stock if the delay is 9 days?', '21 days of stock.', ['the delay is 9 days']), ('What happens with a delay of 10 days if sales are 300?', 'A delay of 10 days.', ['sales are 300']),
                ('Switch now. Do a what if. We have 21 days of stock. The supplier is 0 days late.', 'Switch now.  We have 21 days of stock. The supplier is 0 days late.', []), ('Stock: 21 days\nI want a what if.\nDelay: 0 days', 'Stock: 21 days\n\nDelay: 0 days', []),
                ('What if the supplier is 10 days late? And we have 21 days of stock.', 'And we have 21 days of stock.', ['the supplier is 10 days late']), ('Compare with sales of 300 and a delay of 10 days.', '', ['sales of 300 and a delay of 10 days']),
                ('Try sales of 300 and a delay of 10 days', '', ['sales of 300 and a delay of 10 days']), ('Simulate sales of 300 units a day with a delay of 10 days', '', ['sales of 300 units a day with a delay of 10 days']),
                ('Compare 21 days of stock with 10 days of stock', '21 days of stock.', ['10 days of stock']), ('Test 200 units a day against 300 units a day', '200 units a day.', ['300 units a day']),
                ('Scenario: the supplier is 10 days late.', '', ['the supplier is 10 days late']), ('Hypothetically the supplier is 10 days late.', '', ['the supplier is 10 days late']), ('Simulate the supplier being 10 days late.', '', ['the supplier being 10 days late']),
                ('Try the scenario with sales of 300', '', ['sales of 300']), ('Whatif the supplier is 10 days late', '', ['the supplier is 10 days late']), ('What if the supplier is 10 days late? Or 15 days?', '', ['the supplier is 10 days late', '15 days']),
                ('The supplier is 10 days late, what if sales are 300?', 'The supplier is 10 days late.', ['sales are 300']), ('What if the supplier is 10 days late, what if sales are 300?', '', ['the supplier is 10 days late', 'sales are 300']),
                ('Stock: 21 days\nSwitch now.\nWhat if:\n- Delay: 10 days\n- Sales: 300 units/day\n\nBackup: 5 days', 'Stock: 21 days\nSwitch now.\n\n\n\n\nBackup: 5 days', ['Delay: 10 days', 'Sales: 300 units/day'])):
            with self.subTest(words=words):
                rest, asked = pack_modes.take(words, 'what_if')
                self.assertEqual((rest, asked), (now, then))
                self.assertEqual(sorted(re.findall(r'\d+', words)), sorted(re.findall(r'\d+', rest + ' ' + ' '.join(asked))))
                self.assertEqual(pack_modes.unused(words, rest, asked), [])
        words = 'What happens in the next 30 days if the delay is 10 days?'
        self.assertEqual(pack_modes.unused(words, *pack_modes.take(words, 'what_if')), ['30'], 'a number that is no figure is reported')

    def test_the_question_is_taken_out_and_its_numbers_are_kept(self):
        self.assertEqual(pack_modes.take('We have 21 days of stock and the supplier is 10 days late, what should we do?', 'plan'),
                         ('We have 21 days of stock and the supplier is 10 days late.', ['What should we do?']))
        self.assertEqual(pack_modes.take('What should we do with 21 days of stock?', 'plan'), ('What should we do with 21 days of stock?', ['What should we do with 21 days of stock?']))
        self.assertEqual(pack_modes.take('Buy now.', 'vote'), ('Buy now.', []), 'a vote keeps every word as it was typed')

    def test_long_and_strange_text_is_quick_and_never_fails(self):
        for words in ('what ' * 14000, 'if ' * 20000, '"' * 5000, 'what if ' * 5000, 'suggest a good better best ' * 2000, 'a\n' * 30000, 'what happens a b c d e f ' * 2500, '\u202e\u2067 ' * 2000):
            for mode in pack_modes.MODES:
                pack_modes.take(words, mode)
            pack_modes.choose(words)

    def test_the_page_shows_the_same_times(self):
        script = (PROJECT_ROOT / 'ui' / 'static' / 'pack.js').read_text()
        block = script[script.index('const MODES = {'):script.index('};', script.index('const MODES = {'))]
        self.assertEqual({name: int(minutes) for name, minutes in re.findall(r"(\w+): \{name: '[^']+', minutes: (\d+)", block)}, pack_modes.MINUTES)


if __name__ == '__main__':
    unittest.main()
