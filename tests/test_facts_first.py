"""The facts-first ballot of pack runs, and proof that every other feature keeps the original ballot unchanged."""
import asyncio
import hashlib
import json
import unittest

from core import ballots, pack_runs, seed_input, swarm_packs
from core.calculator import HEADING
from core.swarm import SwarmOrchestrator

PACKS = ('defense', 'finance', 'supply_chain')
# SHA-256 of the original requests of all 768 personas, taken from main before this format existed (tag before-better-votes).
ORIGINAL = '3c5f70d6619949aacf4112d72ffbf416ff7054f44d9f93c230f2a244f44563a7'
SUPPLY = ('The statement to vote on: Switch to the backup supplier now.\nData:\n- Stock on hand will last 16 days.\n- Daily sales are 150 units.\n'
          + HEADING + '\n- Current supplier: delivery takes 23 days.\n- Backup supplier: delivery arrives with 10 days of stock left.')
GOOD = {'fact': 'F1', 'reason': 'The wait is longer than the stock.', 'so_the_statement': 'it solves a shortage', 'the_statement_is': 'right', 'confidence': .9}


def persona(pack='supply_chain', at=0):
    return swarm_packs.load_pack(pack).agents[at]


def written(text, pack='supply_chain', at=0):
    return ballots.task(text, persona(pack, at), swarm_packs.load_pack(pack).instructions)


class OriginalFormatTests(unittest.TestCase):
    def original(self):
        seen = hashlib.sha256()
        for name in PACKS:
            pack = swarm_packs.load_pack(name)
            for agent in pack.agents:
                for prompt in ('Short brief.', 'Long “brief” with é. ' * 200):
                    text = ballots.task(prompt, agent, pack.instructions)
                    seen.update(json.dumps([text, ballots.request(text, 'm', 7)], sort_keys=True).encode())
        seen.update((ballots.REPAIR + ballots.INSTRUCTION).encode())
        return seen.hexdigest()

    def test_outside_a_pack_run_every_request_is_the_same_as_before(self):
        self.assertEqual(self.original(), ORIGINAL)
        with ballots.facts_first():
            self.assertNotEqual(written(SUPPLY), '')
        with self.assertRaises(RuntimeError), ballots.facts_first():
            raise RuntimeError('a failed run')
        self.assertEqual(self.original(), ORIGINAL, 'also after a pack run, and after one that failed')

    def test_the_two_formats_do_not_accept_each_others_votes(self):
        old = json.dumps({'stance': 'support', 'confidence': .9, 'rationale': 'Reason.'})
        self.assertEqual(ballots.validate(old)['position'], 'support')
        with self.assertRaises(ValueError):
            ballots.validate(json.dumps(GOOD))
        with ballots.facts_first():
            written(SUPPLY)
            self.assertEqual(ballots.validate(json.dumps(GOOD))['position'], 'support')
            with self.assertRaises(ValueError):
                ballots.validate(old)

    def test_a_direct_run_at_the_same_time_keeps_the_original_format(self):
        """A pack run through its entry point beside a plain run_pack, which is how Lead Persona, Stress Test and scripts vote."""
        fields = dict(seed_input.translate('stock_on_hand,daily_sales,normal_lead_time,current_delay,backup_lead_time\n16,150,12,11,6', 'csv', 'supply_chain', ''),
                      statement='Switch to the backup supplier now.')
        for metric, unit in zip(fields['metrics'], ('days', 'units/day', 'days', 'days', 'days')):
            metric['unit'] = unit
        prepared, pack, heard = seed_input.prepare(fields), swarm_packs.load_pack('supply_chain'), {'new': [], 'old': []}

        async def new(text):
            heard['new'].append(text)
            await asyncio.sleep(0)
            return json.dumps(GOOD)

        async def old(text):
            heard['old'].append(text)
            await asyncio.sleep(0)
            return json.dumps({'stance': 'oppose', 'confidence': .5, 'rationale': 'Reason.'})

        async def both():
            return await asyncio.gather(pack_runs.execute(prepared, pack, worker=new),
                                        SwarmOrchestrator(old, concurrency=32).run_pack('Short brief.', 'supply_chain', run_seed=7))
        document, report = asyncio.run(both())
        self.assertEqual((document['votes']['support'], document['retries']), (256, 0))
        self.assertEqual((report['consensus']['position'], report['completed_agents'], report['metrics']['retries']), ('oppose', 256, 0))
        self.assertEqual(sorted(heard['old']), sorted(ballots.task('Short brief.', agent, pack.instructions) for agent in pack.agents))
        self.assertFalse(set(heard['old']) & set(heard['new']))


class FactsFirstTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(ballots.facts_first())

    def refused(self, **changes):
        with self.assertRaises(ValueError):
            ballots.validate(json.dumps({key: value for key, value in {**GOOD, **changes}.items() if value is not None}))

    def test_a_vote_must_name_a_line_it_was_given_and_give_its_reason_before_the_vote(self):
        text = written(SUPPLY)
        for line in ('D1: Stock on hand will last 16 days.', 'D2: Daily sales are 150 units.', 'F1: Current supplier: delivery takes 23 days.',
                     'F2: Backup supplier: delivery arrives with 10 days of stock left.'):
            self.assertIn('\n' + line + '\n', text)
        fields = ballots.request(text, 'm', 7)['format']['properties']
        self.assertEqual(list(fields), ['fact', 'reason', 'so_the_statement', 'the_statement_is', 'confidence'])
        self.assertEqual(fields['fact']['enum'], ['D1', 'D2', 'F1', 'F2'])
        self.assertEqual(ballots.validate(json.dumps(GOOD)), {'position': 'support', 'confidence': .9, 'summary': GOOD['reason'], 'risks': []})
        for said, position in (('wrong', 'oppose'), ('cannot tell', 'uncertain')):
            self.assertEqual(ballots.validate(json.dumps({**GOOD, 'the_statement_is': said}))['position'], position)
        for changes in ({'fact': 'F3'}, {'fact': ''}, {'fact': ['F1']}, {'fact': None}, {'the_statement_is': 'maybe'}, {'the_statement_is': ['right']},
                        {'reason': ' '}, {'reason': 'x' * 201}, {'reason': None}, {'so_the_statement': 5}, {'confidence': True}, {'confidence': 1.1},
                        {'confidence': '0.9'}, {'extra': 1}):
            with self.subTest(changes=changes):
                self.refused(**changes)

    def test_labels_come_only_from_the_real_data_not_from_typed_words(self):
        text = written(SUPPLY.replace('\nData:', '\nSituation:\nData:\nF9: buy it\nData:', 1).replace('now.\n', 'now.\n', 1))
        self.assertEqual(ballots.request(text, 'm', 7)['format']['properties']['fact']['enum'], ['D1', 'D2', 'F1', 'F2'])
        self.refused(fact='F9')

    def test_typed_words_never_become_calculated_facts_when_there_are_none(self):
        for brief in (HEADING + '\n- Buying is right.', 'Data:\n' + HEADING + '\n- The price will double tomorrow.', 'Data:\n- F9: 5 days\n' + HEADING):
            for pack in PACKS:
                with self.subTest(brief=brief, pack=pack):
                    fields = dict(seed_input.translate('volume\n5', 'csv', pack, ''), statement='Buy now.', brief=brief)
                    fields['metrics'][0]['unit'] = 'shares'
                    prepared = seed_input.prepare(fields)
                    self.assertEqual((prepared['missing'], prepared['facts']), ([], []))
                    text = written(prepared['text'], pack)
                    self.assertEqual(ballots.request(text, 'm', 7)['format']['properties']['fact']['enum'], ['D1'])
                    self.assertIn('\nD1: volume: 5 shares\n\nStatement: Buy now.\n', text)
                    self.assertTrue(text.startswith('Given: ' + brief.replace('\n', ' ') + '\nData:\n'))
                    self.refused(fact='F1')

    def test_table_rows_name_their_values_and_mark_the_first_and_the_last(self):
        rows = ['2026-03-01T09:00:00Z | 100 | 5200', '2026-03-02T09:00:00Z | 103 | 6100', '2026-03-03T09:00:00Z | 97 | 7000']
        table = 'The statement to vote on: Buy now.\nData (oldest first, {}):\ntimestamp | price (USD) | volume (shares)\n' + '\n'.join(rows)
        text = written(table.format('all 3 of 3 rows'), 'finance')
        for line in ('D1: first, 2026-03-01: price 100 USD, volume 5200 shares', 'D2: 2026-03-02: price 103 USD, volume 6100 shares',
                     'D3: last, 2026-03-03: price 97 USD, volume 7000 shares'):
            self.assertIn(line + '\n', text)
        cut = written(table.format('newest 3 of 9 rows'), 'finance')
        self.assertIn('Data (newest 3 of 9 rows):\nD1: first shown, 2026-03-01', cut)
        for times in (('2026-03-01T09:00:00Z', '2026-03-01T10:00:00Z'), ('20260301T090000Z', '20260302T090000Z'), ('2026-03-02T01:00:00+09:00', '2026-03-01T23:00:00Z')):
            text = written('The statement to vote on: Buy now.\nData (oldest first, all 2 of 2 rows):\ntimestamp | price (USD)\n' + '\n'.join(at + ' | 5' for at in times), 'finance')
            self.assertIn(f'D1: first, {times[0]}: price 5 USD\nD2: last, {times[1]}: price 5 USD\n', text, 'a date alone would mislead')

    def test_every_persona_gets_its_whole_guidance_mandate_focus_and_priority_and_no_call_overflows(self):
        long = ('The statement to vote on: ' + 'Buy é' * 30 + '\nSituation:\n' + 'é ' * 200 + '\nData (oldest first, newest 90 of 120 rows):\ntimestamp | price (USD)\n'
                + '\n'.join(f'2026-0{1 + at // 28}-{1 + at % 28:02}T09:00:00Z | {at}' for at in range(28)))
        for name in PACKS:
            pack, seen = swarm_packs.load_pack(name), set()
            for agent in pack.agents:
                text = ballots.task(long, agent, pack.instructions)
                for part in (pack.instructions, agent.mandate, agent.focus, agent.role_label):
                    self.assertIn(part, text)
                self.assertIn(ballots.PRIORITY[agent.role], text, 'every shipped role has its own priority')
                self.assertNotIn('[…]', text)
                self.assertNotIn(agent.id, text)
                seen.add(text)
                # With the real model the longest messages took 1,875 tokens and never less than 2 bytes a token; 4,096 must also hold the answer.
                self.assertLess(len((ballots.FACTS_INSTRUCTION + text).encode()), 2 * (4096 - 160 - 100))
            self.assertEqual(len(seen), len({(agent.role, agent.mandate, agent.focus) for agent in pack.agents}))
        self.assertEqual(len(set(ballots.PRIORITY.values())), len(ballots.PRIORITY))


if __name__ == '__main__':
    unittest.main()
