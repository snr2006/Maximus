"""Phase 30: multi-pack counterfactual stress testing and executive report export.

Everything runs against temporary state under ``build/``: throw-away chat, graph, replay-ledger, credibility, watch and
export roots, injected deterministic ballot workers (labelled ``injected_worker`` wherever they appear) and no model,
network, audio or ``osascript``. ``tests.isolation`` makes any open of a real ``data/`` store raise before SQLite can
open it.
"""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from core import credibility, stress
from core.ingestion import PROJECT_ROOT, timestamp
from core.live_replay import LiveReplayLedger
from core.swarm import SwarmOrchestrator
from tests import isolation
from tests.test_credibility_live import BUILD, REAL_STORES, Isolated, Rig, iso


def setUpModule():
    isolation.module_setup('stress', chat=True)


def tearDownModule():
    isolation.module_teardown('stress')


# ====================================================================== Phase 29 prerequisite: duplicate timestamps


class DuplicateResolutionTimestampTests(Isolated):
    """A retry of an identical resolution must report when the evidence was really accepted, not the retry time."""

    def test_an_identical_retry_at_a_later_clock_keeps_the_original_acceptance_time(self):
        rig = Rig(self)
        decision = rig.decide(0)
        first = rig.resolve(decision['replay_id'], accepted=90)
        retry = rig.resolve(decision['replay_id'], accepted=120)
        self.assertEqual((first['status'], retry['status']), ('recorded', 'duplicate'))
        self.assertEqual(first['accepted_at'], timestamp(rig.iso(90))[0])
        self.assertEqual(retry['accepted_at'], first['accepted_at'], 'a duplicate must report the stored acceptance time')
        self.assertEqual(retry['resolution_id'], first['resolution_id'])
        self.assertEqual((retry['scored'], retry['truth'], retry['skipped']), (first['scored'], first['truth'], first['skipped']))
        # One evidence update, and the historical cutoff between the two clocks still sees it.
        self.assertEqual(rig.rows('SELECT COUNT(*) FROM live_evidence')[0][0], first['scored'])
        self.assertEqual(rig.rows('SELECT accepted_us FROM live_resolutions')[0][0], rig.us(90))
        self.assertEqual(rig.personas(100)['eligible_samples'], first['scored'])
        self.assertEqual(rig.personas(89)['eligible_samples'], 0)

    def test_the_command_line_reports_the_stored_time_on_a_duplicate(self):
        rig = Rig(self)
        decision = rig.decide(0)
        code1, first = rig.cli(*rig.resolve_args(decision['replay_id']))
        time.sleep(1.1)
        code2, retry = rig.cli(*rig.resolve_args(decision['replay_id']))
        self.assertEqual((code1, first['status'], code2, retry['status']), (0, 'recorded', 0, 'duplicate'))
        self.assertEqual(retry['accepted_at'], first['accepted_at'])


# ====================================================================== shared fixtures


def now_us():
    return time.time_ns() // 1000


def shock(identifier, label, metric, operation, value, unit):
    return {'id': identifier, 'label': label, 'changes': [{'metric': metric, 'operation': operation, 'value': value, 'unit': unit}]}


def raw_request(**overrides):
    """The benign shared fixture: a supplier-delay scenario, a cost shock and a no-op control, all three packs."""
    request = {
        'cutoff': iso(30), 'seed': 7, 'signal': 'cost', 'packs': ['finance', 'defense', 'supply_chain'],
        'baseline': {'observations': [{'timestamp': iso(minute), 'cost': cost, 'delay': delay}
                                      for minute, cost, delay in ((0, 100, 2), (10, 104, 2), (20, 103, 3))],
                     'units': {'cost': 'usd', 'delay': 'days'}},
        'shocks': [shock('supplier-delay', 'Supplier delay', 'delay', 'add', 10, 'days'),
                   shock('cost-spike', 'Cost spike +15%', 'cost', 'percent_change', 15, 'percent'),
                   shock('control', 'No-op control', 'delay', 'add', 0, 'days')]}
    request.update(overrides)
    return request


def normalized(**overrides):
    return stress.normalize_request(raw_request(**overrides), now_us=now_us())


def canonical_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def fresh_exports(case):
    """A per-test export root inside the module's temporary one, so no test sees another test's reports."""
    from utils import export
    root = export.EXPORT_ROOT / ('t-' + uuid4().hex[:10])
    case.resources.enter_context(patch.object(export, 'EXPORT_ROOT', root))
    case.resources.enter_context(patch.dict(export.ExportEngine.export.__kwdefaults__, {'output_dir': root}))
    return root


class StressRig(Rig):
    """A Rig whose comparison ledger is temporary too, with a spy on every pack branch the pipeline executes."""

    def __init__(self, case, **options):
        super().__init__(case, **options)
        self.stress_ledger = self.root / 'stress.db'
        self.pipeline.stress_ledger_path = self.stress_ledger
        self.calls, self.running, self.peak = [], 0, 0
        original = self.pipeline.swarm.run_pack

        async def spy(text, pack, **kwargs):
            self.calls.append((pack, kwargs['branch_id'], kwargs.get('stream_id')))
            self.running += 1
            self.peak = max(self.peak, self.running)
            try:
                return await original(text, pack, **kwargs)
            finally:
                self.running -= 1
        self.pipeline.swarm.run_pack = spy

    def request(self, **overrides):
        return normalized(**overrides)

    def compare(self, request=None, session='stress-session', **options):
        return self.pipeline.compare(request or self.request(), session, **options)


# ====================================================================== the request contract


class RequestContractTests(unittest.TestCase):
    def reject(self, code, **overrides):
        with self.assertRaises(stress.StressError, msg=str(overrides)[:80]) as caught:
            stress.normalize_request(raw_request(**overrides), now_us=now_us())
        self.assertEqual(caught.exception.code, code)

    def test_a_valid_request_is_canonical_versioned_and_bounded(self):
        request = normalized()
        self.assertEqual(request['version'], 1)
        self.assertEqual(request['packs'], ['defense', 'finance', 'supply_chain'])
        self.assertEqual([item['id'] for item in request['shocks']], ['control', 'cost-spike', 'supplier-delay'])
        self.assertEqual(request['units'], {'cost': 'usd', 'delay': 'days'})
        self.assertEqual(request['signal'], 'cost')
        change = {item['id']: item['changed_inputs'][0] for item in request['shocks']}
        self.assertEqual((change['supplier-delay']['from'], change['supplier-delay']['to']), (3.0, 13.0))
        self.assertEqual((change['cost-spike']['from'], change['cost-spike']['to']), (103.0, 118.45))     # +15% of 103
        self.assertEqual((change['control']['from'], change['control']['to']), (3.0, 3.0))
        # Baseline rows keep only what was known at the cutoff, with their own availability time.
        self.assertTrue(all(row['available_at'] and row['timestamp'] for row in request['baseline']['rows']))

    def test_reordering_equivalent_selections_preserves_identity_and_a_material_change_does_not(self):
        base = stress.comparison_identity(normalized())
        shuffled = raw_request(packs=['supply_chain', 'finance', 'defense'], shocks=list(reversed(raw_request()['shocks'])))
        self.assertEqual(stress.comparison_identity(stress.normalize_request(shuffled, now_us=now_us())), base)
        changed = {
            'seed': dict(seed=8), 'cutoff': dict(cutoff=iso(31)), 'packs': dict(packs=['finance']),
            'signal': dict(signal='delay'), 'mode': dict(replay_mode='recorded'),
            'value': dict(shocks=[shock('supplier-delay', 'Supplier delay', 'delay', 'add', 11, 'days')]),
            'label': dict(shocks=[shock('supplier-delay', 'A different label', 'delay', 'add', 10, 'days')]),
            'baseline': dict(baseline={'observations': raw_request()['baseline']['observations'][:2],
                                       'units': {'cost': 'usd', 'delay': 'days'}}),
            'units': dict(baseline={'observations': raw_request()['baseline']['observations'],
                                    'units': {'cost': 'eur', 'delay': 'days'}})}
        seen = {base}
        for name, overrides in changed.items():
            with self.subTest(name):
                request = dict(raw_request(), **overrides)
                request.setdefault('shocks', raw_request()['shocks'])
                identity = stress.comparison_identity(stress.normalize_request(request, now_us=now_us()))
                self.assertNotIn(identity, seen)
                seen.add(identity)

    def test_ambiguous_invalid_and_unsafe_requests_are_refused_with_stable_codes(self):
        pct = lambda **fields: [shock('x', 'X', 'cost', fields.get('operation', 'percent_change'), fields.get('value', 15), fields.get('unit', 'percent'))]
        self.reject('ambiguous_percentage', shocks=pct(unit='%'))                    # a bare % is neither a ratio nor percent
        self.reject('ambiguous_percentage', shocks=pct(unit='ratio'))
        self.reject('ambiguous_percentage', shocks=pct(value=-101))
        self.reject('ambiguous_percentage', shocks=pct(value=1001))
        self.reject('incompatible_unit', shocks=pct(operation='scale', value=1.2, unit='percent'))
        self.reject('incompatible_unit', shocks=pct(operation='scale', value=-1, unit='ratio'))
        self.reject('incompatible_unit', shocks=pct(operation='add', value=1, unit='eur'))      # not the metric's own unit
        self.reject('invalid_operation', shocks=pct(operation='eval'))
        self.reject('invalid_operation', shocks=pct(operation='__import__("os").system("true")'))
        self.reject('unknown_metric', shocks=[shock('x', 'X', 'nonexistent', 'add', 1, 'usd')])
        self.reject('duplicate_id', shocks=[shock('x', 'A', 'cost', 'add', 1, 'usd'), shock('x', 'B', 'cost', 'add', 2, 'usd')])
        self.reject('invalid_request', shocks=[shock('baseline', 'B', 'cost', 'add', 1, 'usd')])
        self.reject('invalid_request', shocks=[shock('Bad Id', 'B', 'cost', 'add', 1, 'usd')])
        self.reject('invalid_request', shocks=[shock('x', 'bad\nlabel', 'cost', 'add', 1, 'usd')])
        self.reject('invalid_request', shocks=[shock('x', 'x' * 81, 'cost', 'add', 1, 'usd')])
        self.reject('invalid_request', shocks=[shock('x', 'X', 'cost', 'add', float('nan'), 'usd')])
        self.reject('invalid_request', shocks=[shock('x', 'X', 'cost', 'add', float('inf'), 'usd')])
        self.reject('invalid_request', shocks=[shock('x', 'X', 'cost', 'add', True, 'usd')])
        self.reject('invalid_request', shocks=[shock('x', 'X', 'cost', 'add', 1e13, 'usd')])
        self.reject('invalid_request', shocks=[shock(f's{i}', 'X', 'cost', 'add', i, 'usd') for i in range(5)])
        self.reject('invalid_request', shocks=[])
        self.reject('invalid_request', packs=['finance', 'finance'])
        self.reject('invalid_request', packs=['finance', 'unknown'])
        self.reject('invalid_request', packs=[])
        self.reject('invalid_request', seed=-1)
        self.reject('invalid_request', seed=1.5)
        self.reject('invalid_request', seed=2 ** 63)
        self.reject('invalid_request', replay_mode='anything')
        self.reject('invalid_request', cutoff='tomorrow')
        self.reject('invalid_request', cutoff='2025-03-01T12:00:00')                 # no timezone
        self.reject('invalid_request', version=2)
        self.reject('invalid_request', extra_field=1)
        self.reject('invalid_request', signal='delayed')
        # A change moving a value out of range is refused up front, not discovered at run time.
        self.reject('invalid_request', shocks=[shock('x', 'X', 'cost', 'add', 1e12, 'usd')])
        # Future evidence: a cutoff after the real clock, and a baseline row later than the cutoff.
        self.reject('future_evidence', cutoff='2999-01-01T00:00:00Z')
        late = raw_request()['baseline']['observations'] + [{'timestamp': iso(31), 'cost': 200, 'delay': 9}]
        self.reject('future_evidence', baseline={'observations': late, 'units': {'cost': 'usd', 'delay': 'days'}})

    def test_baseline_units_rows_and_size_are_validated(self):
        rows = raw_request()['baseline']['observations']
        self.reject('unknown_metric', baseline={'observations': rows, 'units': {'cost': 'usd'}})                  # delay has no unit
        self.reject('unknown_metric', baseline={'observations': rows, 'units': {'cost': 'usd', 'delay': 'days', 'ghost': 'x'}})
        self.reject('unknown_metric', baseline={'observations': [dict(rows[0], outcome=1)] + rows[1:], 'units': {'cost': 'usd', 'delay': 'days'}})
        self.reject('ambiguous_percentage', baseline={'observations': rows, 'units': {'cost': 'percent', 'delay': 'days'}})
        self.reject('ambiguous_percentage', baseline={'observations': rows, 'units': {'cost': 'ratio', 'delay': 'days'}})
        self.reject('invalid_unit', baseline={'observations': rows, 'units': {'cost': '1usd', 'delay': 'days'}})
        self.reject('invalid_request', baseline={'observations': [], 'units': {'cost': 'usd', 'delay': 'days'}})
        self.reject('invalid_request', baseline={'observations': rows * 9, 'units': {'cost': 'usd', 'delay': 'days'}})
        self.reject('invalid_request', baseline={'observations': [dict(rows[0], cost='100')] + rows[1:], 'units': {'cost': 'usd', 'delay': 'days'}})
        self.reject('invalid_request', baseline={'observations': rows, 'units': {'cost': 'usd', 'delay': 'days'}, 'extra': 1})
        self.reject('too_large', baseline={'observations': rows, 'units': {'cost': 'usd', 'delay': 'days'}},
                    shocks=[shock('x', 'X' * 80, 'cost', 'add', 1, 'usd')] * 1 + [dict(shock('y', 'Y', 'cost', 'add', 1, 'usd'), note='n' * 50000)])

    def test_a_shock_is_data_never_code_and_hostile_text_stays_text(self):
        hostile = '<script>alert(1)</script> __import__("os") {{7*7}} $(touch /tmp/x) | `x`'
        request = stress.normalize_request(raw_request(shocks=[shock('x', hostile, 'cost', 'add', 1, 'usd')]), now_us=now_us())
        self.assertEqual(request['shocks'][0]['label'], hostile)
        # The brief seen by personas contains the numbers and units only, never the label or id.
        rows = stress.scenario_rows(request, request['shocks'][0])
        text = stress.brief(request, rows, request['shocks'][0]['changed_inputs'])
        self.assertNotIn('script', text)
        self.assertNotIn(hostile[:10], text)
        self.assertIn('cost 103 to 104 usd', text)

    def test_the_brief_of_a_no_op_equals_the_baseline_brief_and_real_changes_are_listed_with_units(self):
        request = normalized()
        by_id = {item['id']: item for item in request['shocks']}
        base = stress.brief(request, stress.scenario_rows(request), [])
        noop = stress.brief(request, stress.scenario_rows(request, by_id['control']), by_id['control']['changed_inputs'])
        self.assertEqual(base, noop)
        delay = stress.brief(request, stress.scenario_rows(request, by_id['supplier-delay']), by_id['supplier-delay']['changed_inputs'])
        self.assertIn('delay 3 to 13 days', delay)
        self.assertIn('hypothetical', delay.lower())
        self.assertIn('actual outcomes are unknown', delay.lower())

    def test_transformations_are_exact(self):
        row = {'cost': 200.0, 'delay': 4.0}
        for operation, value, expected in (('add', 5, 205.0), ('add', -50, 150.0), ('set', 7, 7.0), ('scale', 1.25, 250.0), ('scale', 0, 0.0),
                                           ('percent_change', 20, 240.0), ('percent_change', -100, 0.0), ('percent_change', 0, 200.0)):
            with self.subTest(operation=operation, value=value):
                result, changed = stress.apply_changes(row, [{'metric': 'cost', 'operation': operation, 'value': value, 'unit': 'x'}])
                self.assertEqual((result['cost'], result['delay'], changed[0]['from'], changed[0]['to']), (expected, 4.0, 200.0, expected))
        self.assertEqual(row, {'cost': 200.0, 'delay': 4.0}, 'the baseline row is never mutated')


# ====================================================================== the matrix, by hand


def record(votes, *, source='injected_worker', replay='r', pack_sha='p' * 64, units=None, seeds=True):
    """A branch record whose ballots are exactly ``votes``: {persona: (position|None, weight)}."""
    vector = {persona: (position, weight if position else 0., 'analyst', 100 + index if seeds else index * 7)
              for index, (persona, (position, weight)) in enumerate(votes.items())}
    return {'summary': stress.branch_summary(vector), 'vector': vector, 'source': source, 'replay_id': replay, 'pack_sha': pack_sha,
            'units': units or {'cost': 'usd'}, 'signal': 'cost', 'cutoff': 'c', 'stream_id': stress.STREAM_ID}


class MatrixFixtureTests(unittest.TestCase):
    """Every number below is worked out by hand in the comment above its assertion."""

    def test_a_consensus_reversal(self):
        # Baseline: support 2+1=3, oppose 1, uncertain 1, total 5 -> support share 3/5 = 60.0%, consensus support.
        base = record({'p1': ('support', 2), 'p2': ('support', 1), 'p3': ('oppose', 1), 'p4': ('uncertain', 1)})
        # Scenario: support 1, oppose 2+1+1=4, total 5 -> 1/5 = 20.0%, consensus oppose.
        scen = record({'p1': ('oppose', 2), 'p2': ('oppose', 1), 'p3': ('oppose', 1), 'p4': ('support', 1)})
        cell = stress.make_cell('finance', 'shock', base, scen)
        self.assertEqual(cell['status'], 'ok')
        self.assertEqual((cell['baseline']['position'], cell['scenario_result']['position']), ('support', 'oppose'))
        self.assertEqual(cell['baseline']['support_share'], .6)
        self.assertEqual(cell['scenario_result']['support_share'], .2)
        self.assertEqual(cell['delta_support_pp'], -40.0)                          # (0.2 - 0.6) x 100
        self.assertEqual((cell['flipped'], cell['reversed']), (True, True))
        # Matched personas: all four have valid ballots on both sides. Changed: p1, p2 (support->oppose) and p4
        # (uncertain->support); p3 is oppose on both sides. 3 of 4 = 75%.
        self.assertEqual((cell['matched_personas'], cell['changed_personas'], cell['changed_share']), (4, 3, .75))
        self.assertEqual(cell['display']['changed'], '3 of 4')
        self.assertEqual((cell['display']['baseline_support'], cell['display']['scenario_support'], cell['display']['delta_pp']),
                         ('60.0%', '20.0%', '-40.0'))
        # Participation is valid positively weighted ballots over the fixed 256 personas: 4/256 = 1.5625% -> 1.6%.
        self.assertEqual((cell['display']['baseline_participation'], cell['display']['scenario_participation']), ('1.6%', '1.6%'))
        self.assertTrue(cell['paired_seeds'])

    def test_ties_report_uncertain_and_are_not_a_reversal(self):
        # Baseline: support 2, oppose 2 -> an exact tie -> consensus uncertain (tied), support share 50.0%.
        base = record({'p1': ('support', 1), 'p2': ('support', 1), 'p3': ('oppose', 1), 'p4': ('oppose', 1)})
        # Scenario: support 3, oppose 1 -> support wins, 75.0%.
        scen = record({'p1': ('support', 1), 'p2': ('support', 1), 'p3': ('support', 1), 'p4': ('oppose', 1)})
        self.assertEqual((base['summary']['position'], base['summary']['tied']), ('uncertain', True))
        cell = stress.make_cell('finance', 'shock', base, scen)
        self.assertEqual((cell['baseline']['position'], cell['baseline']['tied'], cell['scenario_result']['position']), ('uncertain', True, 'support'))
        self.assertEqual(cell['delta_support_pp'], 25.0)
        self.assertEqual((cell['flipped'], cell['reversed']), (True, False))        # uncertain -> support is a flip, not a reversal
        self.assertEqual((cell['changed_personas'], cell['matched_personas']), (1, 4))   # only p3 moved oppose -> support

    def test_missing_ballots_shrink_the_matched_set_and_make_the_cell_partial(self):
        base = record({'p1': ('support', 1), 'p2': ('oppose', 1), 'p3': ('support', 1), 'p4': ('oppose', 1)})
        # p3 has no valid ballot in the scenario (weight 0 by construction). Scenario votes: support 1, oppose 2 + p4.
        scen = record({'p1': ('support', 1), 'p2': ('oppose', 1), 'p3': (None, 0), 'p4': ('support', 1)})
        cell = stress.make_cell('finance', 'shock', base, scen)
        self.assertEqual(cell['status'], 'partial')
        self.assertIn('no valid ballot', cell['reason'])
        # Matched = p1, p2, p4 (p3 is excluded because one side is missing); only p4 changed (oppose -> support).
        self.assertEqual((cell['matched_personas'], cell['changed_personas']), (3, 1))
        self.assertEqual(cell['display']['changed'], '1 of 3')
        # Scenario share: support p1 + p4 = 2 of total 3 -> 66.666...% (the missing persona never counts as an oppose vote).
        self.assertEqual(cell['display']['scenario_support'], '66.7%')
        self.assertEqual(cell['scenario_result']['missing_ballots'], 1)

    def test_zero_participation_and_failed_branches_are_never_shown_as_zero_change(self):
        base = record({'p1': ('support', 1), 'p2': ('oppose', 1)})
        silent = record({'p1': (None, 0), 'p2': (None, 0)})
        for label, scenario in (('no weighted ballots', silent), ('missing branch', None)):
            with self.subTest(label):
                cell = stress.make_cell('finance', 'shock', base, scenario)
                self.assertEqual(cell['status'], 'failed')
                self.assertIsNone(cell['delta_support_pp'])
                self.assertIsNone(cell['changed_share'])
                self.assertEqual(cell['display']['delta_pp'], 'n/a')
                self.assertEqual(cell['display']['changed'], 'n/a')
                self.assertNotIn('0.0', cell['display']['delta_pp'])
        failed_base = stress.make_cell('finance', 'shock', None, base)
        self.assertEqual((failed_base['status'], failed_base['delta_support_pp']), ('failed', None))
        # Zero-weight ballots are valid but do not take part: weight 0 contributes to neither votes nor participation.
        weightless = record({'p1': ('support', 0), 'p2': ('oppose', 1)})
        self.assertEqual(weightless['summary']['participation'], 1 / 256)
        self.assertEqual(weightless['summary']['valid'], 2)

    def test_incompatible_branches_are_incomparable_and_keep_their_own_numbers_visible(self):
        base = record({'p1': ('support', 1), 'p2': ('oppose', 1)})
        for field, scen in (('units', record({'p1': ('support', 1), 'p2': ('oppose', 1)}, units={'cost': 'eur'})),
                            ('ballot source', record({'p1': ('support', 1), 'p2': ('oppose', 1)}, source='live_model')),
                            ('pack version', record({'p1': ('support', 1), 'p2': ('oppose', 1)}, pack_sha='q' * 64))):
            with self.subTest(field):
                problems = stress.incompatibilities(stress.Branch(**{**{k: v for k, v in base.items() if k != 'replay_id'},
                                                                      'replay_id': 'r'}).meta(), stress.Branch(**{
                    **{k: v for k, v in scen.items() if k != 'replay_id'}, 'replay_id': 'r'}).meta())
                self.assertEqual(problems, [field])
                cell = stress.make_cell('finance', 'shock', base, scen, problems=problems)
                self.assertEqual(cell['status'], 'incomparable')
                self.assertIn(field, cell['reason'])
                self.assertIsNone(cell['delta_support_pp'])
                self.assertEqual(cell['display']['delta_pp'], 'n/a')
                self.assertEqual(cell['display']['baseline_support'], '50.0%')       # each side's own number is still shown

    def test_material_disagreement_between_packs(self):
        def cell(pack, base_votes, scen_votes):
            return stress.make_cell(pack, 's', record(base_votes), record(scen_votes))
        agree = {'a': ('support', 1), 'b': ('oppose', 1), 'c': ('support', 1)}
        # finance: 66.7% -> 100% (+33.3 pp, no flip); defense: 66.7% -> 0% (-66.7 pp, flips to oppose).
        finance = cell('finance', agree, {'a': ('support', 1), 'b': ('support', 1), 'c': ('support', 1)})
        defense = cell('defense', agree, {'a': ('oppose', 1), 'b': ('oppose', 1), 'c': ('oppose', 1)})
        rows = stress.disagreement([finance, defense], ['s'])
        self.assertEqual(rows[0]['packs_flipped'], ['defense'])
        self.assertTrue(rows[0]['material'])
        self.assertEqual(rows[0]['spread_pp'], 100.0)
        # Two packs that move together by a small, similar amount are not a material disagreement.
        small = cell('supply_chain', agree, {'a': ('support', 1), 'b': ('oppose', 1), 'c': ('support', 1)})
        again = cell('finance', agree, {'a': ('support', 1), 'b': ('oppose', 1), 'c': ('support', 1)})
        quiet = stress.disagreement([small, again], ['s'])
        self.assertEqual((quiet[0]['material'], quiet[0]['spread_pp'], quiet[0]['packs_flipped']), (False, 0.0, []))
        # Failed cells never take part in the spread.
        failed = stress.make_cell('defense', 's', record(agree), None)
        partial = stress.disagreement([finance, failed], ['s'])
        self.assertEqual((partial[0]['packs_compared'], partial[0]['spread_pp'], partial[0]['material']), (['finance'], 0.0, False))


# ====================================================================== the pipeline: three packs, paired draws


class ComparisonPipelineTests(Isolated):
    def test_three_packs_one_baseline_each_paired_draws_and_exact_transformations(self):
        rig = StressRig(self)
        request = rig.request()
        document, vectors = rig.compare(request)
        # One baseline per pack, reused by every scenario of that pack; branches run one at a time (never several fleets).
        per_pack = {}
        for pack, branch, stream in rig.calls:
            per_pack.setdefault(pack, []).append(branch)
            self.assertEqual(stream, stress.STREAM_ID)
        self.assertEqual({pack: sorted(branches) for pack, branches in per_pack.items()},
                         {pack: ['baseline'] + sorted('shock:' + item for item in ('control', 'cost-spike', 'supplier-delay'))
                          for pack in ('defense', 'finance', 'supply_chain')})
        self.assertEqual((document['execution']['baseline_runs'], document['execution']['scenario_runs']), (3, 9))
        self.assertEqual(rig.peak, 1)
        self.assertEqual(len(rig.calls), 12)
        self.assertEqual(document['execution']['ballot_source'], 'injected_worker')
        # 256 distinct persona slots per pack, each with the same random draw in every branch of the pack.
        for pack in ('defense', 'finance', 'supply_chain'):
            base = vectors[(pack, 'baseline')]
            self.assertEqual(len(base), 256)
            self.assertEqual(len({persona for persona in base}), 256)
            self.assertEqual(len({row[3] for row in base.values()}), 256)
            for scenario in ('control', 'cost-spike', 'supplier-delay'):
                self.assertEqual({p: row[3] for p, row in vectors[(pack, scenario)].items()}, {p: row[3] for p, row in base.items()})
        self.assertTrue(all(cell['paired_seeds'] for cell in document['matrix']))
        self.assertEqual(len(document['matrix']), 9)
        # Personas are matched only inside a pack: personas of different packs are never compared with one another.
        self.assertEqual(document['execution']['persona_matching'], 'within each pack only, by persona id')
        # The no-op control is exactly the baseline: zero paired divergence.
        for cell in (c for c in document['matrix'] if c['scenario'] == 'control'):
            self.assertEqual((cell['status'], cell['delta_support_pp'], cell['changed_personas'], cell['flipped']), ('ok', 0.0, 0, False))
            self.assertEqual(cell['display']['changed'], '0 of 256')
        # A real change does move ballots, and the displayed numbers come from the same weighted votes.
        real = [c for c in document['matrix'] if c['scenario'] == 'supplier-delay']
        self.assertTrue(all(c['changed_personas'] > 0 for c in real))
        for cell in document['matrix']:
            base, scen = cell['baseline']['weighted_votes'], cell['scenario_result']['weighted_votes']
            self.assertAlmostEqual(cell['delta_support_pp'], 100 * (scen['support'] / sum(scen.values()) - base['support'] / sum(base.values())), places=6)

    def test_scenario_identity_is_separate_from_the_random_stream_and_old_replay_ids_are_unchanged(self):
        from core.live_replay import persona_seed
        rig = StressRig(self)
        pack = rig.pipeline.swarm.load_pack('finance')
        ids = sorted(agent.id for agent in pack.agents)

        async def seeds(**options):
            async def noop_worker(task):
                return json.dumps(dict(stance='support', confidence=.5, rationale='x'))
            orchestrator = SwarmOrchestrator(noop_worker, concurrency=32)
            with LiveReplayLedger(':memory:') as ledger:
                report = await orchestrator.run_pack('brief', 'finance', ledger=ledger, run_seed=11, step_index=0, **options)
            return {row['id']: row['seed'] for row in report['results']}, report['replay_id']
        legacy_a, id_a = asyncio.run(seeds(branch_id='baseline'))
        legacy_b, id_b = asyncio.run(seeds(branch_id='shock:x'))
        stream_a, sid_a = asyncio.run(seeds(branch_id='baseline', stream_id='s'))
        stream_b, sid_b = asyncio.run(seeds(branch_id='shock:x', stream_id='s'))
        # Without a stream the seed still follows the branch id exactly as before (old replay ids and seeds do not change).
        self.assertEqual(legacy_a, {persona: persona_seed(11, 'baseline', 0, persona) for persona in ids})
        self.assertEqual(legacy_b, {persona: persona_seed(11, 'shock:x', 0, persona) for persona in ids})
        self.assertNotEqual(legacy_a, legacy_b)
        # With a stream, scenario identity no longer changes the draws.
        self.assertEqual(stream_a, stream_b)
        self.assertEqual(stream_a, {persona: persona_seed(11, 's', 0, persona) for persona in ids})
        self.assertNotEqual(stream_a, legacy_a)
        self.assertEqual(len({id_a, id_b}), 2)

    def test_identical_inputs_give_an_identical_canonical_document_and_a_material_change_does_not(self):
        first = StressRig(self).compare()[0]
        second = StressRig(self).compare()[0]
        self.assertEqual(canonical_bytes(first), canonical_bytes(second))
        self.assertEqual(first['comparison_id'], second['comparison_id'])
        self.assertEqual(first['result_digest'], second['result_digest'])
        for forbidden in ('elapsed', 'duration', 'started', 'job_id', str(PROJECT_ROOT), str(self.root)):
            self.assertNotIn(forbidden, canonical_bytes(first).decode())
        other = StressRig(self).compare(StressRig(self).request(seed=8))[0]
        self.assertNotEqual(other['comparison_id'], first['comparison_id'])
        label = StressRig(self).compare(normalized(shocks=[shock('supplier-delay', 'Renamed', 'delay', 'add', 10, 'days'),
                                                             shock('cost-spike', 'Cost spike +15%', 'cost', 'percent_change', 15, 'percent'),
                                                             shock('control', 'No-op control', 'delay', 'add', 0, 'days')]))[0]
        self.assertNotEqual(label['comparison_id'], first['comparison_id'])
        self.assertEqual(label['result_digest'], first['result_digest'], 'a label never changes a measured result')

    def test_a_pack_that_cannot_run_live_falls_back_for_every_branch_and_says_so(self):
        rig = StressRig(self, fail=True)
        document, vectors = rig.compare()
        self.assertEqual(document['execution']['ballot_source'], 'deterministic_reference')
        self.assertEqual(len(document['execution']['downgrades']), 3)
        self.assertTrue(all(item['to'] == 'deterministic_reference' for item in document['execution']['downgrades']))
        self.assertTrue(all(pack['ballot_source'] == 'deterministic_reference' for pack in document['packs']))
        self.assertIn('reference_ballots', document['definitions'])
        # No branch mixes sources, so every cell is comparable and the no-op is still exactly zero.
        self.assertTrue(all(cell['status'] == 'ok' for cell in document['matrix']))
        for cell in (c for c in document['matrix'] if c['scenario'] == 'control'):
            self.assertEqual((cell['delta_support_pp'], cell['changed_personas']), (0.0, 0))
        # Only the signal's own series moves the reference: the cost spike (signal) can change ballots, the delay shock cannot.
        self.assertTrue(all(c['changed_personas'] == 0 for c in document['matrix'] if c['scenario'] == 'supplier-delay'))
        self.assertEqual(len(vectors[('finance', 'baseline')]), 256)

    def test_recorded_mode_replays_only_recorded_branches_and_a_missing_branch_is_a_failed_cell(self):
        rig = StressRig(self)
        live, _ = rig.compare()
        calls = len(rig.calls)
        recorded, _ = rig.compare(rig.request(replay_mode='recorded'))
        self.assertEqual(len(rig.calls), calls + 12, 'recorded replay goes through the recorded-trace path of each branch')
        self.assertEqual(recorded['execution']['ballot_source'], 'recorded')
        self.assertEqual([c['display'] for c in recorded['matrix']], [c['display'] for c in live['matrix']])
        # A comparison nobody ran has nothing to replay: every cell fails, none reads as zero change.
        unseen, _ = rig.compare(rig.request(replay_mode='recorded', seed=99))
        self.assertTrue(all(cell['status'] == 'failed' and cell['delta_support_pp'] is None for cell in unseen['matrix']))
        self.assertTrue(all(cell['display']['delta_pp'] == 'n/a' for cell in unseen['matrix']))
        self.assertEqual(len(unseen['missing']), 9)

    def test_cancellation_before_and_between_branches_leaves_no_worker_or_state_behind(self):
        from core import pipeline
        from models import llm
        rig = StressRig(self)
        with self.assertRaises(llm.GenerationCancelled):
            rig.compare(cancel=lambda: True)
        self.assertEqual(rig.calls, [])
        done = []
        with self.assertRaises(llm.GenerationCancelled):
            rig.compare(cancel=lambda: len(done) >= 2, progress=lambda finished, total, pack: done.append((finished, total, pack)))
        self.assertLess(len(rig.calls), 12)
        self.assertEqual(rig.running, 0)
        self.assertFalse(pipeline.ACTIVE.is_set())
        self.assertFalse([t for t in threading.enumerate() if t.name.startswith('maximus-swarm')])
        self.assertEqual(done[-1][1], 12)

    def test_progress_is_monotonic_and_bounded(self):
        rig = StressRig(self)
        seen = []
        rig.compare(progress=lambda finished, total, pack: seen.append((finished, total, pack)))
        self.assertEqual([item[0] for item in seen], list(range(1, 13)))
        self.assertEqual({item[1] for item in seen}, {12})
        self.assertEqual({item[2] for item in seen}, {'defense', 'finance', 'supply_chain'})


# ====================================================================== frozen inputs, hypothetical isolation, Incognito


def tree_state(path):
    path = Path(path)
    if not path.exists():
        return None
    stat = path.stat()
    return (stat.st_size, stat.st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())


class FrozenInputsAndIsolationTests(Isolated):
    def resolved_rig(self):
        rig = StressRig(self)
        decision = rig.decide(0)
        resolution = rig.resolve(decision['replay_id'], accepted=90)
        return rig, decision, resolution

    def test_weights_and_multipliers_are_frozen_at_the_cutoff_and_excluded_when_later(self):
        rig, _, resolution = self.resolved_rig()
        self.assertGreater(resolution['scored'], 0)
        at = lambda minute: rig.compare(rig.request(cutoff=rig.iso(minute)))[0]
        included = at(90)                                           # acceptance time is inclusive
        excluded = at(89)                                           # evidence accepted a minute later is future evidence
        finance = lambda doc: next(pack for pack in doc['packs'] if pack['id'] == 'finance')
        self.assertNotEqual(finance(included)['frozen']['reliability']['basis'], 'neutral')
        self.assertEqual(finance(included)['frozen']['reliability']['personas_with_evidence'], resolution['scored'])
        self.assertEqual(finance(excluded)['frozen']['reliability']['basis'], 'neutral')
        self.assertEqual(finance(excluded)['frozen']['reliability']['personas_with_evidence'], 0)
        self.assertEqual(finance(excluded)['frozen']['credibility']['basis'], 'prior')
        for pack in ('defense', 'supply_chain'):                    # evidence belongs to one pack version only
            self.assertEqual(next(p for p in included['packs'] if p['id'] == pack)['frozen']['reliability']['basis'], 'neutral')
        self.assertTrue(all(pack['frozen']['cutoff'] == timestamp(rig.iso(90))[0] for pack in included['packs']))
        self.assertNotEqual(included['result_digest'], excluded['result_digest'])

    def test_every_branch_of_a_pack_uses_the_same_frozen_weights(self):
        rig, _, _ = self.resolved_rig()
        _, vectors = rig.compare(rig.request(cutoff=rig.iso(100)))
        base = vectors[('finance', 'baseline')]
        self.assertNotEqual({row[1] for row in base.values()}, {.75 * 1.0})              # real, non-neutral weights are in force
        self.assertEqual(vectors[('finance', 'control')], base, 'a no-op shock reproduces every ballot, weight and seed')
        for scenario in ('supplier-delay', 'cost-spike'):
            self.assertEqual({p: r[1] > 0 for p, r in vectors[('finance', scenario)].items()},
                             {p: r[1] > 0 for p, r in base.items()}, 'the same personas carry weight in every branch')

    def test_a_later_resolution_leaves_a_finished_comparison_unchanged(self):
        rig, _, _ = self.resolved_rig()
        request = rig.request(cutoff=rig.iso(100))
        first = rig.compare(request)[0]
        later = rig.decide(0, prices=[(-20, 91), (-10, 96), (0, 102)])
        rig.resolve(later['replay_id'], accepted=200)
        again = rig.compare(request)[0]
        self.assertEqual(canonical_bytes(first), canonical_bytes(again))
        after = rig.compare(rig.request(cutoff=rig.iso(300)))[0]
        self.assertNotEqual(after['result_digest'], first['result_digest'], 'a cutoff after the new evidence does see it')

    def test_a_comparison_never_writes_the_live_stores(self):
        rig, decision, _ = self.resolved_rig()
        from memory import db
        stores = {name: tree_state(path) for name, path in (('credibility', rig.credibility), ('live ledger', rig.ledger),
                                                              ('graph', rig.root / 'graph.db'))}
        sessions = memory_counts()
        self.assertFalse(rig.stress_ledger.exists())
        document, _ = rig.compare(rig.request(cutoff=rig.iso(100)))
        self.assertEqual({name: tree_state(path) for name, path in (('credibility', rig.credibility), ('live ledger', rig.ledger),
                                                                     ('graph', rig.root / 'graph.db'))}, stores)
        self.assertEqual(memory_counts(), sessions, 'no chat session or message is created or changed')
        self.assertTrue(rig.stress_ledger.exists(), 'branch traces go to the separate comparison ledger')
        connection = sqlite3.connect(rig.stress_ledger.as_uri() + '?mode=ro', uri=True)
        try:
            traces = connection.execute('SELECT replay_id FROM live_traces').fetchall()
        finally:
            connection.close()
        self.assertEqual({row[0] for row in traces} - {c['replay_id'] for c in document['matrix']} - {p['baseline']['replay_id'] for p in document['packs']}, set())
        self.assertNotIn(decision['replay_id'], {row[0] for row in traces})
        live = LiveReplayLedger.open_readonly(rig.ledger)
        try:
            self.assertEqual(live.canonical_trace(decision['replay_id'])['replay_id'], decision['replay_id'])
            for cell in document['matrix']:
                with self.assertRaises(LookupError):
                    live.canonical_trace(cell['replay_id'])
        finally:
            live.close()

    def test_a_hypothetical_branch_cannot_be_resolved_even_when_its_identifier_is_supplied_directly(self):
        rig, _, _ = self.resolved_rig()
        document, _ = rig.compare(rig.request(cutoff=rig.iso(100)))
        branch_id = document['matrix'][0]['replay_id']
        connection = sqlite3.connect(rig.stress_ledger.as_uri() + '?mode=ro', uri=True)
        try:
            key = connection.execute('SELECT request_key FROM live_traces WHERE replay_id=?', (branch_id,)).fetchone()[0]
        finally:
            connection.close()
        with LiveReplayLedger(rig.stress_ledger) as source:
            report = source.canonical_trace(branch_id)
        self.assertTrue(report['provenance']['hypothetical'])
        self.assertEqual(report['provenance']['kind'], 'stress_branch')
        # Plant the hypothetical trace in the LIVE ledger, which is the strongest thing a caller could try.
        with LiveReplayLedger(rig.ledger) as live:
            live.record(key, report)
        before = tree_state(rig.credibility)
        with self.assertRaises(credibility.ResolutionError) as caught:
            rig.resolve(branch_id)
        self.assertEqual(caught.exception.code, 'hypothetical')
        self.assertEqual(tree_state(rig.credibility), before, 'a refused resolution writes nothing')
        # The supported command line refuses it too.
        code, answer = rig.cli(*rig.resolve_args(branch_id))
        self.assertNotEqual(code, 0)
        self.assertIn('hypothetical', json.dumps(answer))

    def test_incognito_comparisons_are_ram_only_unexportable_and_read_no_store(self):
        from utils import export
        rig, _, _ = self.resolved_rig()
        sentinel = AssertionError('Incognito must not open the credibility store')
        stores = (tree_state(rig.credibility), tree_state(rig.ledger))
        with patch.object(credibility.CredibilityStore, 'open_readonly', side_effect=sentinel):
            document, _ = rig.compare(rig.request(cutoff=rig.iso(100)), session='incognito-abc', incognito=True)
        self.assertIs(document['incognito'], True)
        self.assertFalse(rig.stress_ledger.exists(), 'a private comparison ledger lives in memory only')
        self.assertTrue(all(pack['frozen']['reliability']['basis'] == 'neutral' for pack in document['packs']))
        self.assertEqual((tree_state(rig.credibility), tree_state(rig.ledger)), stores)
        normal, _ = rig.compare(rig.request(cutoff=rig.iso(100)))
        self.assertNotIn('incognito', normal)
        # The exporter refuses before it touches the file system at all.
        target = self.root / 'never-created'
        for options in ({}, {'incognito': True}):
            with self.subTest(options=options), patch.object(export.Path, 'mkdir', side_effect=AssertionError('no I/O')), \
                    patch.object(export.os, 'open', side_effect=AssertionError('no I/O')), \
                    patch.object(export.tempfile, 'TemporaryDirectory', side_effect=AssertionError('no I/O')):
                with self.assertRaises(ValueError):
                    export.ExportEngine().export(document if not options else normal, title='T', output_dir=target, **options)
        self.assertFalse(target.exists())


def memory_counts():
    from memory import db
    with db.write_connection() as connection:
        return tuple(connection.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] for table in ('sessions', 'messages'))


# ====================================================================== jobs, the IPC daemon boundary and the HTTP routes


from utils.ipc import exchange as REAL_EXCHANGE


def wait_for(predicate, what, timeout=30.):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(.01)          # bounded readiness poll only; every scenario outcome is asserted on state, not on elapsed time
    raise AssertionError('timed out waiting for ' + what)


class GatedRig(StressRig):
    """A rig whose ballots wait on a gate, so a job can be held mid-run and cancelled, preempted or inspected."""

    def __init__(self, case, **options):
        self.gate = threading.Event()
        self.started = threading.Event()
        super().__init__(case, **options)

    async def ballot(self, task):
        self.started.set()
        while not self.gate.is_set():
            await asyncio.sleep(.002)
        return await super().ballot(task)


class BoundaryBase(Isolated):
    def setUp(self):
        super().setUp()
        fresh_exports(self)
        from core import swarm_jobs
        from utils import ipc
        self.swarm_jobs, self.ipc = swarm_jobs, ipc
        self.installs = 0
        self.rig = StressRig(self)
        self.install(self.rig)
        from memory import db
        from utils import memory
        self.memory = memory
        self.session = memory.create_session('Stress chat')
        self.other = memory.create_session('Another chat')
        self.private = 'incognito-' + str(uuid4())

    def install(self, rig):
        """Real Unix-socket daemon boundary and real job manager; only the ballot worker is injected."""
        from utils import export
        jobs = self.swarm_jobs.SwarmJobs(factory=lambda: rig.pipeline)
        self.jobs = jobs
        self.resources.enter_context(patch.object(self.swarm_jobs, 'JOBS', jobs))
        self.resources.callback(jobs.close)
        self.installs += 1
        path = self.root / f'd{self.installs}.sock'
        server = self.ipc.TextIpcServer(lambda _: 'ready', path, session_handler=lambda text, sid, **options: 'ok')
        server.start()
        self.resources.callback(server.stop)
        self.resources.enter_context(patch.object(self.ipc, 'exchange', side_effect=lambda raw: REAL_EXCHANGE(raw, path)))
        self.resources.enter_context(patch.object(self.ipc, 'SOCKET_PATH', path))
        self.export = export

    def routes(self):
        from fastapi.testclient import TestClient
        from app import web_ui
        self.web = web_ui
        self.http = self.resources.enter_context(TestClient(web_ui.app, base_url='http://127.0.0.1'))
        self.headers = {'X-Maximus-Token': web_ui.TOKEN}
        return web_ui

    def submit(self, session=None, incognito=False, request=None):
        response = self.http.post('/api/stress/comparisons', headers=self.headers, json={
            'session_id': session or self.session, 'incognito': incognito, 'request': request or raw_request()})
        return response

    def finish(self, job, session=None, incognito=False, states=('complete', 'cancelled', 'failed')):
        owner = f'session_id={session or self.session}&incognito={str(incognito).lower()}'
        return wait_for(lambda: (lambda body: body if body['state'] in states else None)(
            self.http.get(f'/api/stress/comparisons/{job}?{owner}', headers=self.headers).json()), 'the comparison to finish')


class JobTests(BoundaryBase):
    def test_a_comparison_job_runs_in_the_background_and_reports_bounded_progress(self):
        request = stress.normalize_request(raw_request(), now_us=now_us())
        job = self.jobs.submit_comparison(self.session, False, request)
        self.assertEqual((job['state'], job['kind'], job['progress']['branches_total']), ('queued', 'comparison', 12))
        public = wait_for(lambda: (lambda state: state if state['state'] == 'complete' else None)(
            self.jobs.comparison(job['id'], self.session)[0]), 'completion')
        self.assertEqual(public['progress']['branches_done'], 12)
        _, document, vectors, private = self.jobs.comparison(job['id'], self.session)
        self.assertFalse(private)
        self.assertEqual(len(document['matrix']), 9)
        self.assertEqual(len(vectors), 12)
        self.assertEqual(self.jobs.get(job['id'], self.session)['state'], 'complete')

    def test_ownership_is_enforced_from_the_stored_session_and_privacy(self):
        request = stress.normalize_request(raw_request(), now_us=now_us())
        job = self.jobs.submit_comparison(self.session, False, request)
        wait_for(lambda: self.jobs.comparison(job['id'], self.session)[0]['state'] == 'complete', 'completion')
        with self.assertRaises(LookupError):
            self.jobs.comparison(job['id'], self.other)
        with self.assertRaises(LookupError):
            self.jobs.discard(job['id'], self.other)
        with self.assertRaises(ValueError):
            self.jobs.comparison(job['id'], self.session, True)                  # a private flag on a normal session is refused
        with self.assertRaises(ValueError):
            self.jobs.submit_comparison('no-such-session', False, request)
        with self.assertRaises(ValueError):
            self.jobs.submit_comparison(self.private, False, request)             # privacy comes from the authoritative session
        with self.assertRaises(ValueError):
            self.jobs.submit_comparison(self.session, True, request)
        with self.assertRaises(LookupError):
            self.jobs.comparison('0' * 32, self.session)
        # An ordinary swarm job id is not a comparison and a comparison id is not an ordinary job.
        with self.assertRaises(LookupError):
            self.jobs.get(job['id'], self.other)

    def test_cancellation_stops_a_running_comparison_and_releases_every_worker(self):
        rig = GatedRig(self)
        self.install(rig)
        job = self.jobs.submit_comparison(self.session, False, stress.normalize_request(raw_request(), now_us=now_us()))
        self.assertTrue(rig.started.wait(30))
        self.assertEqual(self.jobs.discard(job['id'], self.session)['state'], 'running')
        state = wait_for(lambda: (lambda value: value if value['state'] != 'running' else None)(self.jobs.comparison(job['id'], self.session)[0]),
                         'the cancelled comparison')
        self.assertEqual(state['state'], 'cancelled')
        wait_for(lambda: not self.jobs.workers, 'worker release')
        self.assertEqual(rig.running, 0)
        self.assertLess(len(rig.calls), 12)
        _, document, vectors, _ = self.jobs.comparison(job['id'], self.session)
        self.assertEqual((document, vectors), (None, None), 'a cancelled comparison keeps no partial result')
        self.assertEqual(self.jobs.discard(job['id'], self.session)['state'], 'discarded')
        with self.assertRaises(LookupError):
            self.jobs.comparison(job['id'], self.session)
        rig.gate.set()

    def test_queued_comparisons_are_bounded_and_a_queued_one_cancels_immediately(self):
        rig = GatedRig(self)
        self.install(rig)
        request = stress.normalize_request(raw_request(), now_us=now_us())
        accepted = []
        with self.assertRaises(ValueError):
            for _ in range(self.swarm_jobs.MAX_PENDING + 1):
                accepted.append(self.jobs.submit_comparison(self.session, False, request))
        self.assertEqual(len(accepted), self.swarm_jobs.MAX_PENDING)
        self.assertLessEqual(len(self.jobs.workers), self.swarm_jobs.WORKERS)
        queued = next(item for item in accepted if self.jobs.comparison(item['id'], self.session)[0]['state'] == 'queued')
        self.assertEqual(self.jobs.discard(queued['id'], self.session)['state'], 'cancelled')
        rig.gate.set()
        self.assertTrue(self.jobs.close(timeout=20))

    def test_results_expire_and_private_results_expire_sooner(self):
        request = stress.normalize_request(raw_request(), now_us=now_us())
        normal = self.jobs.submit_comparison(self.session, False, request)
        private = self.jobs.submit_comparison(self.private, True, request)
        for job, owner, flag in ((normal, self.session, False), (private, self.private, True)):
            wait_for(lambda: self.jobs.comparison(job['id'], owner, flag)[0]['state'] == 'complete', 'completion')
        self.assertLess(self.swarm_jobs.PRIVATE_COMPARISON_TTL, self.swarm_jobs.COMPARISON_TTL)
        with patch.object(self.swarm_jobs.time, 'monotonic', return_value=time.monotonic() + self.swarm_jobs.PRIVATE_COMPARISON_TTL + 1):
            with self.assertRaises(LookupError):
                self.jobs.comparison(private['id'], self.private, True)
            self.assertEqual(self.jobs.comparison(normal['id'], self.session)[0]['state'], 'complete')
        self.assertTrue(self.jobs.close())
        self.assertEqual(self.jobs.jobs, {}, 'closing the manager drops every private result')


class HttpAndDaemonBoundaryTests(BoundaryBase):
    def setUp(self):
        super().setUp()
        self.routes()

    def test_the_token_origin_and_shape_are_enforced_before_anything_runs(self):
        url = '/api/stress/comparisons'
        body = {'session_id': self.session, 'incognito': False, 'request': raw_request()}
        self.assertEqual(self.http.post(url, json=body).status_code, 403)
        self.assertEqual(self.http.post(url, json=body, headers={**self.headers, 'Origin': 'http://evil.example'}).status_code, 403)
        self.assertEqual(self.http.get(f'{url}/{"0" * 32}?session_id={self.session}').status_code, 403)
        for bad in (dict(body, extra=1), dict(body, incognito='yes'), dict(body, session_id=''), dict(body, request='text'),
                    {k: v for k, v in body.items() if k != 'request'}):
            self.assertEqual(self.http.post(url, json=bad, headers=self.headers).status_code, 422, str(bad)[:60])
        self.assertEqual(self.http.get(f'{url}/not-hex?session_id={self.session}', headers=self.headers).status_code, 422)
        self.assertEqual(self.http.get(f'{url}/{"0" * 32}/cells/nope/x?session_id={self.session}', headers=self.headers).status_code, 422)
        self.assertEqual(self.http.get(f'{url}/{"0" * 32}?session_id={self.session}', headers=self.headers).status_code, 404)
        self.assertEqual(self.jobs.jobs, {})

    def test_validation_errors_reach_the_user_as_422_with_a_safe_message(self):
        for overrides, text in ((dict(shocks=[shock('x', 'X', 'cost', 'percent_change', 15, '%')]), 'percent_change'),
                                (dict(cutoff='2999-01-01T00:00:00Z'), 'future'),
                                (dict(packs=['nope']), 'packs'),
                                (dict(shocks=[shock('x', 'X', 'ghost', 'add', 1, 'usd')]), 'baseline')):
            with self.subTest(text):
                response = self.submit(request=raw_request(**overrides))
                self.assertEqual(response.status_code, 422)
                self.assertIn(text, response.json()['detail'].lower())
                self.assertNotIn(str(PROJECT_ROOT), response.text)
        too_big = raw_request()
        too_big['shocks'][0]['changes'][0]['note'] = 'n' * 60000
        self.assertEqual(self.submit(request=too_big).status_code, 422)
        self.assertEqual(self.jobs.jobs, {})

    def test_submit_status_result_cell_and_export_round_trip(self):
        response = self.submit()
        self.assertEqual(response.status_code, 202)
        job = response.json()['id']
        status = self.finish(job)
        self.assertEqual((status['state'], status['progress']['branches_done'], status['progress']['branches_total']), ('complete', 12, 12))
        result = self.http.get(f'/api/stress/comparisons/{job}/result?session_id={self.session}&incognito=false', headers=self.headers).json()
        document = result['comparison']
        self.assertEqual(document['notice'], stress.NOTICE)
        self.assertEqual(len(document['matrix']), 9)
        cell = self.http.get(f'/api/stress/comparisons/{job}/cells/finance/supplier-delay?session_id={self.session}', headers=self.headers).json()
        self.assertEqual((cell['pack'], cell['scenario'], cell['matched_personas']), ('finance', 'supplier-delay', 256))
        self.assertLessEqual(len(cell['changed']), 64)
        self.assertEqual(cell['changed_personas'] > 64, cell['truncated'])
        self.assertEqual(sum(cell['transitions'].values()), cell['changed_personas'])
        missing = self.http.get(f'/api/stress/comparisons/{job}/cells/finance/not-a-scenario?session_id={self.session}', headers=self.headers)
        self.assertEqual(missing.status_code, 404)
        first = self.http.post(f'/api/stress/comparisons/{job}/export', headers=self.headers, json={'session_id': self.session}).json()
        second = self.http.post(f'/api/stress/comparisons/{job}/export', headers=self.headers, json={'session_id': self.session}).json()
        self.assertEqual(first, second, 'an identical export is idempotent')
        self.assertEqual(first['files'], ['report.md', 'report.html'])
        folder = self.export.EXPORT_ROOT / ('export-' + first['reference'])
        self.assertTrue((folder / 'report.md').is_file() and (folder / 'report.html').is_file())
        self.assertNotIn(str(self.root), json.dumps(first))
        self.assertEqual(sorted(path.name for path in self.export.EXPORT_ROOT.iterdir()), ['export-' + first['reference']])

    def test_another_session_cannot_read_cancel_or_export_a_comparison(self):
        job = self.submit().json()['id']
        self.finish(job)
        probes = (('get', f'/api/stress/comparisons/{job}?session_id={self.other}', None),
                  ('get', f'/api/stress/comparisons/{job}/result?session_id={self.other}', None),
                  ('get', f'/api/stress/comparisons/{job}/cells/finance/control?session_id={self.other}', None),
                  ('delete', f'/api/stress/comparisons/{job}?session_id={self.other}', None),
                  ('post', f'/api/stress/comparisons/{job}/export', {'session_id': self.other}))
        for method, url, body in probes:
            with self.subTest(url=url):
                response = getattr(self.http, method)(url, headers=self.headers, **({'json': body} if body else {}))
                self.assertEqual(response.status_code, 404)
        self.assertFalse(self.export.EXPORT_ROOT.exists() and any(self.export.EXPORT_ROOT.iterdir()))
        self.assertEqual(self.http.get(f'/api/stress/comparisons/{job}?session_id={self.session}', headers=self.headers).json()['state'], 'complete')

    def test_incognito_runs_in_memory_and_can_never_be_exported(self):
        response = self.submit(session=self.private, incognito=True)
        self.assertEqual(response.status_code, 202)
        job = response.json()['id']
        self.assertEqual(self.finish(job, self.private, True)['state'], 'complete')
        result = self.http.get(f'/api/stress/comparisons/{job}/result?session_id={self.private}&incognito=true', headers=self.headers).json()
        self.assertIs(result['comparison']['incognito'], True)
        # Rejected at the authenticated request boundary: no IPC exchange, no exporter, no directory.
        with patch.object(self.web, '_job_exchange', side_effect=AssertionError('reached the daemon')), \
                patch.object(self.export.ExportEngine, 'export', side_effect=AssertionError('reached the exporter')):
            for flag in (True, False):
                response = self.http.post(f'/api/stress/comparisons/{job}/export', headers=self.headers,
                                          json={'session_id': self.private, 'incognito': flag})
                self.assertEqual(response.status_code, 403)
        # The daemon refuses it too, on the job's own privacy, before the exporter is reached.
        with patch.object(self.export.ExportEngine, 'export', side_effect=AssertionError('reached the exporter')):
            with self.assertRaises(PermissionError):
                self.swarm_jobs.handle_stress({'operation': 'stress_export', 'session_id': self.private, 'incognito': True, 'job_id': job})
        # Privacy is bound to the authoritative session: omitting or lying about the flag cannot change it.
        self.assertEqual(self.http.get(f'/api/stress/comparisons/{job}?session_id={self.private}&incognito=false', headers=self.headers).status_code, 422)
        self.assertEqual(self.http.get(f'/api/stress/comparisons/{job}?session_id={self.session}&incognito=true', headers=self.headers).status_code, 422)
        self.assertEqual(self.http.get(f'/api/stress/comparisons/{job}?session_id={self.other}', headers=self.headers).status_code, 404)
        self.assertEqual(self.submit(session=self.private, incognito=False).status_code, 422)
        self.assertEqual(self.submit(session=self.session, incognito=True).status_code, 422)
        self.assertFalse(self.export.EXPORT_ROOT.exists() and any(self.export.EXPORT_ROOT.iterdir()))
        self.assertFalse(self.rig.stress_ledger.exists())
        # Discarding releases the private result immediately.
        self.assertEqual(self.http.delete(f'/api/stress/comparisons/{job}?session_id={self.private}&incognito=true', headers=self.headers).json()['state'], 'discarded')
        self.assertEqual(self.http.get(f'/api/stress/comparisons/{job}?session_id={self.private}&incognito=true', headers=self.headers).status_code, 404)

    def test_an_unfinished_comparison_has_no_result_cell_or_export(self):
        rig = GatedRig(self)
        self.install(rig)
        job = self.submit().json()['id']
        self.assertTrue(rig.started.wait(30))
        self.assertEqual(self.http.get(f'/api/stress/comparisons/{job}?session_id={self.session}', headers=self.headers).json()['state'], 'running')
        self.assertNotIn('comparison', self.http.get(f'/api/stress/comparisons/{job}/result?session_id={self.session}', headers=self.headers).json())
        for method, url, body in (('get', f'/api/stress/comparisons/{job}/cells/finance/control?session_id={self.session}', None),
                                  ('post', f'/api/stress/comparisons/{job}/export', {'session_id': self.session})):
            response = getattr(self.http, method)(url, headers=self.headers, **({'json': body} if body else {}))
            self.assertEqual(response.status_code, 409)
        self.assertEqual(self.http.delete(f'/api/stress/comparisons/{job}?session_id={self.session}', headers=self.headers).json()['state'], 'running')
        self.assertEqual(self.finish(job)['state'], 'cancelled')
        rig.gate.set()

    def test_the_web_process_never_imports_the_daemon_only_core(self):
        code = ("import sys; import app.web_ui; "
                "bad = sorted(m for m in sys.modules if m == 'core' or m.startswith('core.')); assert not bad, bad")
        result = subprocess.run([sys.executable, '-c', code], cwd=PROJECT_ROOT, capture_output=True, text=True,
                                env=dict(os.environ, PYTHONPATH=str(PROJECT_ROOT), MAXIMUS_SILENT='1', MAXIMUS_TTS='0', MAXIMUS_DUCK='0'))
        self.assertEqual(result.returncode, 0, result.stderr[-800:])


# ====================================================================== the executive report


class StressExportTests(Isolated):
    def setUp(self):
        super().setUp()
        fresh_exports(self)

    def exported(self, rig=None, document=None, **options):
        from utils import export
        rig = rig or StressRig(self)
        document = document or rig.compare()[0]
        paths = export.ExportEngine().export(document, title='Multi-Pack Counterfactual Stress Test', **options)
        return document, paths, {name: Path(path).read_bytes() for name, path in paths.items()}

    def test_markdown_and_html_are_deterministic_and_carry_the_required_content(self):
        document, paths, first = self.exported()
        _, again, second = self.exported(StressRig(self))
        self.assertEqual(paths, again, 'independent runs of identical inputs publish to the same place')
        self.assertEqual(first, second, 'and with identical bytes')
        md, page = first['md_path'].decode(), first['html_path'].decode()
        for text in (md.replace('\\', ''), page):
            self.assertIn(stress.NOTICE, text)
            self.assertIn('injected_worker', text)
            self.assertIn(document['comparison_id'], text)
            self.assertIn(document['result_digest'], text)
            self.assertIn('2025-03-01T12:30:00.000000Z', text)                         # the decision cutoff
            self.assertNotIn(str(PROJECT_ROOT), text)
            self.assertNotIn(str(self.root), text)
            for pack in document['packs']:
                self.assertIn(pack['sha256'], text)                                  # pack version
                self.assertIn(pack['name'].replace('&', '&amp;'), text)
            for forbidden in ('elapsed', 'seconds', 'job_id', 'duration'):
                self.assertNotIn(forbidden, text.lower())
        plain = md.replace('\\', '')
        for label in ('Executive summary', 'Baseline and assumptions', 'Hypothetical scenarios', 'Comparison matrix',
                      'Material disagreement between packs', 'Missing data and limitations', 'Execution', 'Definitions', 'Provenance'):
            self.assertIn('## ' + label, md)
        for item in ('percent_change', 'usd', 'days', 'Seed', '256'):
            self.assertIn(item, plain)
        # Every number on screen is a number in both files: display strings are copied, never recomputed.
        for cell in document['matrix']:
            row = ' | '.join(f"{cell['display'][key]}" for key in ('baseline_support', 'scenario_support', 'delta_pp'))
            for text in (plain, page.replace('</td><td>', ' | ')):
                self.assertIn(row, text)
            self.assertIn(cell['display']['changed'], page)
        # One matrix row per scenario for each pack, plus the pack's own row in the execution table.
        self.assertEqual(page.count('<td>Defense &amp; Resilience</td>'), len(document['scenarios']) + 1)

    def test_html_is_standalone_offline_and_escapes_user_text(self):
        hostile = '<script>alert(1)</script> & "quote" | *star* `tick` [link](http://evil.example)'
        rig = StressRig(self)
        request = rig.request(shocks=[shock('hostile', hostile, 'delay', 'add', 5, 'days'), shock('ok', 'Fine', 'cost', 'add', 1, 'usd')])
        document, _, files = self.exported(rig, rig.compare(request)[0])
        md, page = files['md_path'].decode(), files['html_path'].decode()
        self.assertNotIn('<script', page.lower())
        self.assertNotIn('<script', md.lower())
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', page)
        self.assertIn('&quot;quote&quot;', page)
        self.assertIn('\\*star\\*', md)
        self.assertIn('\\|', md)
        self.assertIn('\\[link\\]\\(http://evil.example\\)', md)
        # Standalone and offline: no network resource, script, link tag, import or remote font; a locked-down policy.
        for forbidden in ('<script', '<link', '@import', 'url(', '<img', '<iframe', '<object', 'src=', 'href='):
            self.assertNotIn(forbidden, page.lower())
        self.assertNotRegex(page, r'https?://(?!evil\.example)')
        self.assertIn("default-src 'none'", page)
        self.assertEqual(page.count('<h1>'), 1)
        self.assertTrue(page.startswith('<!doctype html>'))
        self.assertIn('lang="en"', page)

    def test_a_published_export_is_immutable_confined_and_idempotent(self):
        from utils import export
        document, paths, first = self.exported()
        target = Path(paths['md_path']).parent
        self.assertEqual(target.parent, export.EXPORT_ROOT)
        self.assertTrue(target.name.startswith('export-'))
        self.assertEqual(sorted(path.name for path in target.iterdir()), ['report.html', 'report.md'])
        self.assertEqual(sorted(path.name for path in export.EXPORT_ROOT.iterdir()), [target.name])      # no staging leftovers
        self.assertEqual(self.exported(document=document)[1], paths)
        # Confined to the export root: nothing outside it is ever created.
        outside = self.root / 'outside'
        with self.assertRaises(ValueError):
            export.ExportEngine().export(document, title='T', output_dir=outside)
        self.assertFalse(outside.exists())
        # A different body at an existing reference is refused, never overwritten; a planted symlink is refused too.
        (target / 'report.md').write_text('tampered', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.exported(document=document)
        self.assertEqual((target / 'report.md').read_text(encoding='utf-8'), 'tampered')
        (target / 'report.md').write_bytes(first['md_path'])
        moved = target.with_name(target.name + '-moved')
        target.rename(moved)
        target.symlink_to(moved, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.exported(document=document)
        target.unlink()
        moved.rename(target)

    def test_concurrent_identical_exports_publish_exactly_one_complete_directory(self):
        from utils import export
        rig = StressRig(self)
        document = rig.compare()[0]
        workers, barrier, results, failures = 8, threading.Barrier(8), [], []

        def run():
            try:
                barrier.wait(10)
                results.append(export.ExportEngine().export(json.loads(json.dumps(document)), title='Multi-Pack Counterfactual Stress Test'))
            except Exception as error:                          # pragma: no cover - the assertion below reports it
                failures.append(repr(error))
        threads = [threading.Thread(target=run) for _ in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        self.assertEqual(failures, [])
        self.assertEqual(len(results), workers)
        self.assertEqual(len({json.dumps(item, sort_keys=True) for item in results}), 1)
        entries = sorted(path.name for path in export.EXPORT_ROOT.iterdir())
        self.assertEqual(len(entries), 1, entries)
        self.assertEqual(sorted(path.name for path in (export.EXPORT_ROOT / entries[0]).iterdir()), ['report.html', 'report.md'])

    def test_a_failed_export_leaves_no_partial_directory(self):
        from utils import export
        document = StressRig(self).compare()[0]
        with patch.object(export.Path, 'rename', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                export.ExportEngine().export(document, title='T')
        self.assertEqual(sorted(path.name for path in export.EXPORT_ROOT.iterdir()), [], 'neither a target nor a staging directory remains')
        # A rendering failure happens before any directory exists at all.
        fresh = export.EXPORT_ROOT / 'fresh'
        with patch.object(export, '_html', side_effect=ValueError('render')):
            with self.assertRaises(ValueError):
                export.ExportEngine().export(document, title='T', output_dir=fresh)
        self.assertFalse(fresh.exists())

    def test_malformed_comparisons_are_refused_before_any_io(self):
        from utils import export
        document = StressRig(self).compare()[0]
        broken = []
        for mutate in (lambda d: d.pop('notice'), lambda d: d.update(notice='Outcomes are certain.'), lambda d: d.update(schema='other'),
                       lambda d: d.update(version=2), lambda d: d.update(matrix=d['matrix'][:-1]), lambda d: d['packs'].clear(),
                       lambda d: d['matrix'][0].update(status='great'), lambda d: d['matrix'][0].pop('display'),
                       lambda d: d['request']['units'].clear(), lambda d: d['execution'].update(ballot_sources=[]),
                       lambda d: d['scenarios'][0].update(label=''), lambda d: d['matrix'][0]['display'].update(delta_pp=float('nan'))):
            candidate = json.loads(json.dumps(document))
            mutate(candidate)
            broken.append(candidate)
        fresh = export.EXPORT_ROOT / 'untouched'
        with patch.object(export.Path, 'mkdir', side_effect=AssertionError('no I/O')), \
                patch.object(export.os, 'open', side_effect=AssertionError('no I/O')):
            for candidate in broken:
                with self.assertRaises((ValueError, KeyError, TypeError, AttributeError)):
                    export.ExportEngine().export(candidate, title='T', output_dir=fresh)
        self.assertFalse(fresh.exists())


class DaemonProtocolTests(BoundaryBase):
    def raw(self, payload):
        path = self.root / f'd{self.installs}.sock'
        return json.loads(REAL_EXCHANGE(json.dumps(payload).encode() + b'\n', path))

    def test_the_daemon_maps_every_refusal_to_a_status_without_leaking_detail(self):
        good = {'session_id': self.session, 'incognito': False}
        cases = (({'operation': 'stress_everything', **good}, 422), ({'operation': 'stress_submit', **good, 'request': 'x'}, 422),
                 ({'operation': 'stress_submit', **good, 'request': dict(raw_request(), shocks=[])}, 422),
                 ({'operation': 'stress_status', **good, 'job_id': 'x' * 65}, 404), ({'operation': 'stress_status', **good, 'job_id': 7}, 404),
                 ({'operation': 'stress_status', **good, 'job_id': '0' * 32}, 404),
                 ({'operation': 'stress_status', 'session_id': 'nope', 'incognito': False, 'job_id': '0' * 32}, 422),
                 ({'operation': 'stress_status', 'session_id': self.session, 'incognito': 'yes', 'job_id': '0' * 32}, 422),
                 ({'operation': 'stress_cell', **good, 'job_id': '0' * 32, 'pack': 'finance', 'scenario': 'x'}, 404))
        for payload, status in cases:
            with self.subTest(payload=str(payload)[:70]):
                answer = self.raw(payload)
                self.assertEqual(answer.get('status'), status, answer)
                self.assertNotIn(str(PROJECT_ROOT), json.dumps(answer))
                self.assertNotIn('Traceback', json.dumps(answer))
        ok = self.raw({'operation': 'stress_submit', **good, 'request': raw_request()})
        self.assertEqual((ok['state'], ok['kind']), ('queued', 'comparison'))
        job = ok['id']
        wait_for(lambda: self.raw({'operation': 'stress_status', **good, 'job_id': job})['state'] == 'complete', 'completion')
        self.assertEqual(self.raw({'operation': 'stress_cell', **good, 'job_id': job, 'pack': 'nope', 'scenario': 'control'})['status'], 404)
        self.assertEqual(self.raw({'operation': 'stress_cell', **good, 'job_id': job, 'pack': 'finance', 'scenario': 'ghost'})['status'], 404)
        self.assertEqual(self.raw({'operation': 'stress_cell', **good, 'job_id': job, 'pack': 'finance', 'scenario': 'control'})['changed_personas'], 0)
        other = self.raw({'operation': 'stress_result', 'session_id': self.other, 'incognito': False, 'job_id': job})
        self.assertEqual(other.get('status'), 404, 'a result id from another session is simply unknown')
        private = self.raw({'operation': 'stress_export', 'session_id': self.private, 'incognito': True, 'job_id': job})
        self.assertEqual(private.get('status'), 404)

    def test_a_private_job_is_refused_for_export_by_the_daemon_with_403(self):
        request = raw_request()
        job = self.raw({'operation': 'stress_submit', 'session_id': self.private, 'incognito': True, 'request': request})['id']
        wait_for(lambda: self.raw({'operation': 'stress_status', 'session_id': self.private, 'incognito': True, 'job_id': job})['state'] == 'complete', 'completion')
        answer = self.raw({'operation': 'stress_export', 'session_id': self.private, 'incognito': True, 'job_id': job})
        self.assertEqual((answer['status'], answer['error']), (403, 'Incognito comparisons cannot be exported'))
        self.assertFalse(self.export.EXPORT_ROOT.exists() and any(self.export.EXPORT_ROOT.iterdir()))


class AssetAndPackagingTests(unittest.TestCase):
    def setUp(self):
        self.html = (PROJECT_ROOT / 'ui' / 'templates' / 'chat.html').read_text()
        self.script = (PROJECT_ROOT / 'ui' / 'static' / 'stress.js').read_text()

    def test_the_drawer_script_and_bundle_checks_are_registered(self):
        import re
        self.assertIn('<script src="/assets/stress.js" defer></script>', self.html)
        self.assertIn('"static/stress.js"', (PROJECT_ROOT / 'app' / 'desktop.py').read_text())
        self.assertIn("'static/stress.js'", (PROJECT_ROOT / 'tests' / 'check_e2e_deployed.py').read_text())
        wanted = set(re.findall(r"\$\('(stress-[a-z-]+)'\)", self.script)) | {'stress-drawer'}
        present = set(re.findall(r'id="(stress-[a-z-]+)"', self.html))
        self.assertEqual(wanted - present, set(), 'every element the script drives exists in the page')
        self.assertEqual(len(re.findall(r'id="stress-drawer"', self.html)), 1)

    def test_the_script_renders_text_only_and_stores_nothing(self):
        for forbidden in ('innerHTML', 'outerHTML', 'insertAdjacentHTML', 'document.write', 'eval(', 'new Function', 'localStorage',
                          'sessionStorage', 'indexedDB', 'http://', 'https://', 'XMLHttpRequest', 'WebSocket', 'setInterval'):
            self.assertNotIn(forbidden, self.script, forbidden)
        import re
        self.assertEqual(set(re.findall(r"/api/[a-z/]+", self.script)), {'/api/stress/comparisons'})
        self.assertIn('textContent', self.script)

    def test_the_hud_and_the_engine_agree_on_packs_operations_and_limits(self):
        import re
        packs = re.findall(r"\['(finance|defense|supply_chain)', '", self.script)
        self.assertEqual(sorted(packs), list(stress.PACKS))
        self.assertEqual(sorted(re.findall(r"\['(add|set|scale|percent_change)', '", self.script)), sorted(stress.OPERATIONS))
        self.assertEqual(int(re.search(r'MAX_SHOCKS = (\d+)', self.script).group(1)), stress.MAX_SHOCKS)
        web = (PROJECT_ROOT / 'app' / 'web_ui.py').read_text()
        self.assertIn("Literal['finance', 'defense', 'supply_chain']", web)
        self.assertEqual(sorted(stress.PACKS), ['defense', 'finance', 'supply_chain'])


# ====================================================================== the actual HUD, in headless Chrome


class FlagGatedRig(StressRig):
    """Ballots wait until a flag file exists, so the browser can hold a comparison mid-run and then release it."""

    def __init__(self, case, flag, **options):
        self.flag = Path(flag)
        super().__init__(case, **options)

    async def ballot(self, task):
        while not self.flag.exists():
            await asyncio.sleep(.002)
        return await super().ballot(task)


class HudBrowserTests(BoundaryBase):
    def start_web(self):
        import socket
        import uvicorn
        from app import web_ui
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        listener.listen(16)
        server = uvicorn.Server(uvicorn.Config(web_ui.app, log_config=None, access_log=False, timeout_graceful_shutdown=1))
        thread = threading.Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
        thread.start()

        def stop():
            server.should_exit = True
            thread.join(10)
            listener.close()
        self.resources.callback(stop)
        wait_for(lambda: server.started, 'the web server')
        return f'http://127.0.0.1:{listener.getsockname()[1]}'

    def test_the_actual_hud_runs_a_comparison_and_the_exports_match_the_screen(self):
        from utils import export
        node = os.environ.get('MAXIMUS_TEST_NODE') or shutil.which('node')
        if not node:
            bundled = Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node'
            node = str(bundled) if bundled.is_file() else None
        self.assertIsNotNone(node, 'The stress HUD check requires Node and Playwright')
        gate = self.root / 'gate.open'
        rig = FlagGatedRig(self, gate)
        self.install(rig)
        from utils import memory
        with memory_connection() as connection:
            connection.execute('UPDATE sessions SET title=? WHERE session_id=?', ('Stress chat', self.session))
        base = self.start_web()
        shot = self.root / 'stress-MODE.png'
        env = dict(os.environ, MAXIMUS_STRESS_BASE=base, MAXIMUS_STRESS_SESSION=self.session, MAXIMUS_STRESS_GATE=str(gate),
                   MAXIMUS_STRESS_EXPORTS=str(export.EXPORT_ROOT), MAXIMUS_STRESS_SHOT=str(shot), TMPDIR=str(self.root))
        if not env.get('NODE_PATH'):
            env['NODE_PATH'] = str(Path(node).resolve().parents[1] / 'node_modules')
        result = subprocess.run([node, str(PROJECT_ROOT / 'tests' / 'test_stress_browser.js')], capture_output=True, text=True,
                                env=env, cwd=PROJECT_ROOT, timeout=240)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output[-3500:])
        self.assertIn('PASS stress HUD', output)
        for mode in ('desktop', 'mobile'):
            picture = Path(str(shot).replace('MODE', mode))
            self.assertGreater(picture.stat().st_size, 1000)
            shutil.copyfile(picture, BUILD / f'stress-hud-{mode}.png')       # kept (git-ignored) for review
        # The comparison engine never reached a live store, and the cancelled run released its worker.
        wait_for(lambda: not self.jobs.workers or all(not worker.is_alive() for worker in self.jobs.workers), 'worker release')
        self.assertEqual(rig.running, 0)
        self.assertFalse(any(path.exists() and path.stat().st_mtime_ns != self.real_before[path][1] for path in REAL_STORES))


def memory_connection():
    from memory import db
    return db.write_connection()
