"""Phase 29: leakage-safe credibility evolution and regime diagnostics.

Everything runs against temporary state under ``build/`` (inside the project, as the stores require): in-RAM chat
databases, fake clocks, seeded fixtures and an injected deterministic ballot worker standing in for the local model
(labelled as such wherever it is used). The live credibility store, replay ledger and watchlist are never opened:
every ``sqlite3.connect`` is guarded so a mistaken open of a real store fails the test *before* SQLite can create
or read it. Nothing here calls a model, the network, audio or ``osascript``.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from urllib.parse import unquote, urlparse
from uuid import uuid4

from core import backtest, credibility, outcomes
from core.credibility import (HALF_LIFE_DAYS, HALF_LIFE_US, MAX_EVIDENCE_ROWS, MULTIPLIER_CEILING, MULTIPLIER_FLOOR,
                              MULTIPLIER_NEUTRAL, REGIMES, SCORE_NEUTRAL, CredibilityStore, ReadOnlyCredibility,
                              ResolutionConflict, ResolutionError)
from core.data_envelope import MaximusDataEnvelope
from core.graph_memory import GraphMemory
from core.ingestion import PROJECT_ROOT, normalize_observations, timestamp
from core.live_replay import LiveReplayLedger
from core.pipeline import ConversationalPipeline
from core.swarm import SwarmOrchestrator
from memory.graph_context import MemoryManager

BUILD = PROJECT_ROOT / 'build'
REAL_STORES = {(PROJECT_ROOT / 'data' / name).resolve() for name in ('agent_credibility.db', 'watchlist.db', 'live_replay.db')}
T0 = datetime(2025, 3, 1, 12, 0, tzinfo=timezone.utc)
PACK_SHA = 'a' * 64
RESOLVER = PROJECT_ROOT / 'scripts' / 'resolve_outcome.py'


def iso(minutes, origin=T0):
    return (origin + timedelta(minutes=minutes)).isoformat().replace('+00:00', 'Z')


def us(minutes, origin=T0):
    return int((origin + timedelta(minutes=minutes)).timestamp()) * 1_000_000


def target_spec(*, evaluate=60, window=600, threshold=100, comparison='at_or_above', origin=T0, **extra):
    return dict(metric='price', comparison=comparison, threshold=threshold, evaluate_at=iso(evaluate, origin),
                window_seconds=window, **extra)


def outcome(value=104.0, observed=61, available=62, source='fixture-feed', origin=T0, **extra):
    return dict(value=value, metric='price', observed_at=iso(observed, origin), available_at=iso(available, origin),
                source=source, **extra)


def fake_report(name, positions=None, *, regime='rising-calm', cutoff=0, decided=None, evaluate=60, window=600, threshold=100,
                personas=('alpha', 'beta', 'gamma', 'delta'), pack_sha=PACK_SHA, **extra):
    """A hand-built canonical trace (a labelled fixture, no model): ``positions`` maps persona to a ballot position."""
    replay = hashlib.sha256(name.encode()).hexdigest()
    positions = positions or {persona: ('support' if index % 2 == 0 else 'oppose') for index, persona in enumerate(personas)}
    target = credibility.normalize_forecast(target_spec(evaluate=evaluate, window=window, threshold=threshold), us(cutoff))
    results = []
    for persona, position in positions.items():
        if position is None:
            results.append({'id': persona, 'assessment': None, 'error': 'unavailable'})
        elif position == 'invalid':
            results.append({'id': persona, 'assessment': None, 'error': 'invalid_ballot'})
        else:
            results.append({'id': persona, 'assessment': {'position': position, 'summary': 'fixture'}})
    report = {'kind': 'swarm_simulation', 'incognito': False, 'replay_source': 'live_seeded', 'model': 'fixture',
              'replay_id': replay, 'pack': {'id': 'finance', 'sha256': pack_sha}, 'results': results,
              'consensus': {'position': 'support'},
              'provenance': {'cutoff': iso(cutoff), 'forecast': {'target': target, 'regime': regime, 'cutoff': iso(cutoff),
                                                                 'decided_at': iso(cutoff if decided is None else decided)}}}
    report.update(extra)
    return report


def evidence_row(persona, quality, *, age_us=0, regime='rising-calm', cutoff_us=us(0), sample=None):
    return (persona, regime, float(quality), cutoff_us - age_us, cutoff_us, sample or uuid4().hex)


class Isolated(unittest.TestCase):
    """Every test: a project-local temp root, a guard on the real stores and no model or network."""

    def setUp(self):
        BUILD.mkdir(exist_ok=True)
        self.resources = ExitStack()
        self.addCleanup(self.resources.close)
        self.root = Path(self.resources.enter_context(tempfile.TemporaryDirectory(dir=BUILD, prefix='p29-'))).resolve()
        self.real_before = {path: (path.exists(), path.stat().st_mtime_ns if path.exists() else None) for path in REAL_STORES}
        real_connect = sqlite3.connect

        def guarded(database, *args, **kwargs):
            text = str(database)
            if text.startswith('file:'):
                text = unquote(urlparse(text).path)
            if text != ':memory:' and Path(text).resolve() in REAL_STORES:
                raise AssertionError(f'A test opened a real store: {Path(text).name}')
            return real_connect(database, *args, **kwargs)
        self.resources.enter_context(patch.object(sqlite3, 'connect', guarded))
        from models import llm
        trap = AssertionError('The local model and the network must never be used by Phase 29 tests')
        self.resources.enter_context(patch.object(llm, '_local_urlopen', side_effect=trap))
        self.resources.enter_context(patch.object(llm, 'query_ollama', side_effect=trap))
        self.addCleanup(self.assert_real_stores_untouched)

    def assert_real_stores_untouched(self):
        after = {path: (path.exists(), path.stat().st_mtime_ns if path.exists() else None) for path in REAL_STORES}
        self.assertEqual(after, self.real_before, 'a live store was created or modified')

    def store(self, name='cred.db'):
        store = CredibilityStore(self.root / name)
        self.addCleanup(store.close)
        return store

    def resolve_fake(self, store, name, raw, accepted, **options):
        resolution, rows = credibility.prepare_resolution(fake_report(name, **options), raw, accepted_us=us(accepted))
        return store.record_resolution(resolution, rows)


class Rig:
    """A temp root with the real ConversationalPipeline and 256-persona swarm. The ballot worker is an injected,
    deterministic stand-in for the local model (a fixture); it is the only substitution."""

    def __init__(self, case, stance=None, confidence=.75, origin=T0, fail=False):
        self.case, self.origin, self.fail = case, origin, fail
        self.root = Path(case.resources.enter_context(tempfile.TemporaryDirectory(dir=BUILD, prefix='p29rig-'))).resolve()
        self.ledger, self.credibility = self.root / 'live.db', self.root / 'cred.db'
        self.briefs, self.confidence = [], confidence
        self.stance = stance or (lambda task: ['support', 'oppose', 'support'][int(hashlib.sha256(task.encode()).hexdigest(), 16) % 3])
        self.manager = MemoryManager(GraphMemory(self.root / 'graph.db'), lexical=lambda _: '')
        case.resources.callback(self.manager.close)
        self.pipeline = ConversationalPipeline(
            memory=self.manager, swarm=SwarmOrchestrator(self.ballot, concurrency=32), ledger_path=self.ledger,
            credibility_path=self.credibility, synthesis=lambda messages, **kwargs: {'content': 'Monitor the signal.'})

    def iso(self, minutes):
        return iso(minutes, self.origin)

    def us(self, minutes):
        return us(minutes, self.origin)

    def outcome(self, value=104.0, observed=61, available=62, **extra):
        return outcome(value, observed, available, origin=self.origin, **extra)

    async def ballot(self, task):
        self.briefs.append(task)
        if self.fail:
            raise RuntimeError('fixture ballot failure')
        return json.dumps(dict(stance=self.stance(task), confidence=self.confidence, rationale='Fixture ballot.'))

    def decide(self, cutoff, prices=None, *, forecast='default', session='rig-session', incognito=False, pack='finance', **forecast_extra):
        prices = prices if prices is not None else [(cutoff - 20, 90), (cutoff - 10, 95), (cutoff, 101)]
        rows = [{'price': value, 'timestamp': self.iso(minute), 'available_at': self.iso(minute)} for minute, value in prices]
        clean, provenance = normalize_observations(rows, as_of=self.iso(cutoff), received_at=self.iso(cutoff))
        if forecast == 'default':
            forecast = target_spec(evaluate=cutoff + 60, origin=self.origin, **forecast_extra)
        question = f'Forecast price using the {pack} pack.'
        envelope = MaximusDataEnvelope(
            session_id=session, incognito=incognito, modality='text', raw_input=question, structured_data=clean,
            graph_context='', intent_mode='hybrid', pack=pack, execution_mode='background', as_of=self.iso(cutoff),
            received_at=self.iso(cutoff), provenance=provenance, question=question, forecast=forecast)
        captured = []
        self.pipeline.run(question, pack, session, incognito=incognito, envelope=envelope, on_result=captured.append)
        return captured[0]

    def resolve(self, replay_id, raw=None, accepted=90):
        return outcomes.resolve_outcome(replay_id, raw or self.outcome(), ledger_path=self.ledger,
                                        credibility_path=self.credibility, clock=lambda: self.us(accepted))

    def cli(self, *arguments, ok=None):
        """The supported operator entry point, run as its own process (real clock). Returns (exit code, parsed output)."""
        result = subprocess.run([sys.executable, '-I', str(RESOLVER), '--ledger', str(self.ledger), '--credibility',
                                 str(self.credibility), *arguments], capture_output=True, text=True, timeout=120, cwd=PROJECT_ROOT,
                                env=dict(os.environ, PYTHONPATH=str(PROJECT_ROOT), MAXIMUS_SILENT='1', MAXIMUS_TTS='0', MAXIMUS_DUCK='0'))
        self.case.assertEqual(result.stdout.count('\n'), 1, result.stdout + result.stderr)     # exactly one line of JSON
        self.case.assertNotIn(str(self.root), result.stdout + result.stderr)
        return result.returncode, json.loads(result.stdout)

    def resolve_args(self, replay_id, value=104.0, observed=61, available=62, source='fixture-feed'):
        return ('resolve', replay_id, '--metric', 'price', '--value', str(value), '--observed-at', self.iso(observed),
                '--available-at', self.iso(available), '--source', source)

    def raw_trace(self, replay_id):
        connection = sqlite3.connect(self.ledger.as_uri() + '?mode=ro', uri=True)
        try:
            return connection.execute('SELECT checksum, report FROM live_traces WHERE replay_id=?', (replay_id,)).fetchone()
        finally:
            connection.close()

    def rows(self, sql, args=()):
        connection = sqlite3.connect(self.credibility.as_uri() + '?mode=ro', uri=True)
        try:
            return connection.execute(sql, args).fetchall()
        finally:
            connection.close()

    def personas(self, minute, **options):
        return outcomes.personas('finance', cutoff=self.iso(minute), credibility_path=self.credibility,
                                 clock=lambda: self.us(10 ** 5), **options)


# ====================================================================== the multiplier and the legacy score


class MultiplierMathTests(unittest.TestCase):
    def test_neutral_multiplier_one_and_legacy_score_half_are_separate_scales(self):
        self.assertEqual((SCORE_NEUTRAL, MULTIPLIER_NEUTRAL), (.5, 1.0))
        self.assertEqual(credibility.credibility(0, 0), .5)                    # legacy: no evidence is 0.5
        self.assertEqual(credibility.multiplier_from_rate(.5), 1.0)              # multiplier: an average persona is 1.0
        self.assertEqual(credibility.multiplier_for(None, 'rising-calm'), MULTIPLIER_NEUTRAL)
        self.assertEqual(credibility.reliability_table([], us(0)), {})
        self.assertEqual((MULTIPLIER_FLOOR, MULTIPLIER_CEILING), (.5, 1.5))
        self.assertEqual(HALF_LIFE_DAYS, 90)
        legacy = credibility.credibility(3, 4)                                   # unchanged formula for backtests
        self.assertEqual(legacy, (1 + 3) / (2 + 4))

    def test_favourable_and_unfavourable_evidence_move_the_multiplier_in_the_right_direction(self):
        hits = [evidence_row('p', 1) for _ in range(20)]
        misses = [evidence_row('p', 0) for _ in range(20)]
        up = credibility.reliability_table(hits, us(0))['p']
        down = credibility.reliability_table(misses, us(0))['p']
        self.assertGreater(up['multiplier'], 1.0)
        self.assertLess(down['multiplier'], 1.0)
        self.assertEqual((up['evidence'], up['samples']), ('measured', 20))
        self.assertAlmostEqual(up['multiplier'], .5 + (20 + 5) / (20 + 10))      # documented formula, age 0
        self.assertAlmostEqual(down['multiplier'], .5 + 5 / 30)

    def test_clamps_never_leave_the_floor_and_ceiling(self):
        many = credibility.reliability_table([evidence_row('p', 1) for _ in range(5000)], us(0))['p']['multiplier']
        none = credibility.reliability_table([evidence_row('p', 0) for _ in range(5000)], us(0))['p']['multiplier']
        self.assertLess(many, MULTIPLIER_CEILING)
        self.assertGreater(many, 1.49)
        self.assertGreater(none, MULTIPLIER_FLOOR)
        self.assertLess(none, .51)
        self.assertEqual(credibility.multiplier_from_rate(1), 1.5)
        self.assertEqual(credibility.multiplier_from_rate(0), .5)
        self.assertEqual((credibility._clamp(9), credibility._clamp(-9)), (1.5, .5))

    def test_sparse_evidence_is_regularised_toward_neutral(self):
        one_hit = credibility.reliability_table([evidence_row('p', 1)], us(0))['p']['multiplier']
        one_miss = credibility.reliability_table([evidence_row('p', 0)], us(0))['p']['multiplier']
        self.assertAlmostEqual(one_hit, .5 + (1 + 5) / 11)
        self.assertAlmostEqual(one_miss, .5 + 5 / 11)
        self.assertLess(abs(one_hit - 1.0), .05)                                 # a single sample barely moves a persona
        ten = credibility.reliability_table([evidence_row('p', 1) for _ in range(10)], us(0))['p']['multiplier']
        self.assertGreater(ten, one_hit)
        self.assertGreater(abs(ten - 1.0), abs(one_hit - 1.0))

    def test_evidence_decays_exponentially_toward_neutral_on_observation_age(self):
        def multiplier(age_days):
            row = evidence_row('p', 1, age_us=int(age_days * 86400 * 1_000_000))
            return credibility.reliability_table([row], us(0))['p']
        fresh, half, old, ancient = multiplier(0), multiplier(90), multiplier(360), multiplier(720)
        self.assertAlmostEqual(half['effective_samples'], .5, places=6)
        self.assertAlmostEqual(old['effective_samples'], .5 ** 4, places=6)
        self.assertAlmostEqual(half['multiplier'], .5 + (.5 + 5) / (.5 + 10), places=6)
        self.assertTrue(fresh['multiplier'] > half['multiplier'] > old['multiplier'] > ancient['multiplier'] > 1.0)
        self.assertLess(ancient['multiplier'] - 1.0, .001)
        self.assertEqual(credibility.decay_weight(0), 1.0)
        self.assertEqual(credibility.decay_weight(-5), 1.0)                      # never a weight above one
        self.assertAlmostEqual(credibility.decay_weight(HALF_LIFE_US), .5)

    def test_estimates_are_deterministic_whatever_the_row_order(self):
        rng = random.Random(29)
        rows = [evidence_row(f'p{rng.randrange(5)}', rng.random() < .6, age_us=rng.randrange(0, 300) * 86400 * 1_000_000,
                             regime=rng.choice(REGIMES), sample=f's{index:03}') for index in range(200)]
        shuffled = list(rows)
        rng.shuffle(shuffled)
        self.assertEqual(credibility.reliability_table(rows, us(0)), credibility.reliability_table(shuffled, us(0)))
        self.assertEqual(json.dumps(credibility.reliability_table(rows, us(0)), sort_keys=True),
                         json.dumps(credibility.reliability_table(list(reversed(rows)), us(0)), sort_keys=True))

    def test_regime_estimates_pool_toward_the_persona_rate_without_double_counting(self):
        rows = ([evidence_row('p', 1, regime='rising-calm') for _ in range(20)]
                + [evidence_row('p', 0, regime='falling-calm') for _ in range(20)])
        entry = credibility.reliability_table(rows, us(0))['p']
        self.assertAlmostEqual(entry['rate'], (20 + 5) / 50)                     # a measured neutral: 0.5 -> 1.0, not "no data"
        self.assertEqual((entry['multiplier'], entry['evidence']), (1.0, 'measured'))
        rising, falling = entry['regimes']['rising-calm'], entry['regimes']['falling-calm']
        self.assertAlmostEqual(rising['rate'], (20 + 5 * .5) / (20 + 5))        # shrinks toward the persona's own rate
        self.assertAlmostEqual(rising['multiplier'], 1.4)
        self.assertAlmostEqual(falling['multiplier'], .6)
        self.assertEqual(credibility.multiplier_for(entry, 'rising-calm'), rising['multiplier'])  # one estimate, never a product
        self.assertEqual(credibility.multiplier_for(entry, 'ranging-calm'), entry['multiplier'])  # no regime evidence: the persona's
        self.assertNotIn('ranging-calm', entry['regimes'])

    def test_non_finite_and_malformed_inputs_are_rejected(self):
        for bad in (float('nan'), float('inf'), -.1, 1.1, True, '0.5', None):
            with self.subTest(rate=bad), self.assertRaises(ValueError):
                credibility.multiplier_from_rate(bad)
        for args in ((float('nan'), 1), (1, float('inf')), (-1, 1), (1, -1)):
            with self.subTest(totals=args), self.assertRaises(ValueError):
                credibility.shrunk_rate(*args)
        for bad in (1.5, '3', None, True):
            with self.subTest(age=bad), self.assertRaises(ValueError):
                credibility.decay_weight(bad)
        with self.assertRaises(ValueError):
            credibility.reliability_table([], 1.5)
        for text in ('tomorrow', '2025-03-01T12:00:00', '', '2025-13-45T00:00:00Z', 'x' * 60, 7):
            with self.subTest(text=text), self.assertRaises((ValueError, ResolutionError)):
                credibility.normalize_forecast(target_spec(evaluate=60) | {'evaluate_at': text}, us(0))
            with self.subTest(outcome=text), self.assertRaises(ResolutionError):
                credibility.normalize_outcome(outcome() | {'observed_at': text},
                                              credibility.normalize_forecast(target_spec(), us(0)))


class RegimeAndForecastTests(unittest.TestCase):
    def rows(self, values):
        return [{'price': value, 'timestamp': iso(index)} for index, value in enumerate(values)]

    def test_regime_is_a_bounded_label_computed_only_from_what_was_known(self):
        cases = {'rising-volatile': [100, 105, 110, 116], 'rising-calm': [100, 100.1, 100.2, 100.3],
                 'falling-volatile': [116, 110, 105, 100], 'falling-calm': [100.3, 100.2, 100.1, 100],
                 'flat-calm': [100, 100, 100, 100], 'ranging-volatile': [100, 110, 100, 110, 100],
                 'ranging-calm': [100, 100.1, 100, 100.1, 100], 'unknown': [100, 101]}
        for expected, values in cases.items():
            with self.subTest(expected=expected):
                label = credibility.derive_regime(self.rows(values), 'price')
                self.assertEqual(label, expected)
                self.assertIn(label, REGIMES)
        history = self.rows([100, 105, 110, 116])
        self.assertEqual(credibility.derive_regime(history, 'price'),
                         credibility.derive_regime(history[:], 'price'))
        # The label cannot depend on a result that has not happened: appending a later row is a different decision.
        self.assertEqual(credibility.derive_regime(history, 'price'), 'rising-volatile')
        self.assertEqual(credibility.derive_regime(None), 'unknown')
        self.assertEqual(credibility.derive_regime([{'price': float('nan')}, 'junk', {'price': 'x'}] * 3, 'price'), 'unknown')
        self.assertEqual(len(REGIMES), len(set(REGIMES)))
        self.assertTrue(all(len(name) <= 16 and name == name.lower() for name in REGIMES))

    def test_a_forecast_is_validated_and_normalises_to_itself(self):
        target = credibility.normalize_forecast(target_spec(unit='USD', regime='flat-calm'), us(0))
        self.assertEqual(credibility.normalize_forecast(target, us(0)), target)
        self.assertEqual((target['kind'], target['comparison'], target['threshold']), ('threshold', 'at_or_above', 100.0))
        bad = [dict(target_spec(), extra=1), dict(target_spec(), comparison='about'), dict(target_spec(), threshold=float('nan')),
               dict(target_spec(), threshold=True), dict(target_spec(), metric='1bad'), dict(target_spec(), window_seconds=-1),
               dict(target_spec(), window_seconds=2_592_001), dict(target_spec(), window_seconds=1.5),
               dict(target_spec(), regime='sideways'), dict(target_spec(), counterfactual='yes'), dict(target_spec(), unit='u' * 17),
               target_spec(evaluate=0), target_spec(evaluate=-5), target_spec(evaluate=60 * 24 * 367), 'text', None, [],
               {k: v for k, v in target_spec().items() if k != 'threshold'}, dict(target, kind='range')]
        for spec in bad:
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                credibility.normalize_forecast(spec, us(0))

    def test_the_forecast_line_states_the_target_and_nothing_about_an_outcome(self):
        line = credibility.forecast_line(credibility.normalize_forecast(target_spec(unit='USD'), us(0)))
        self.assertIn('price', line)
        self.assertIn('at or above 100 USD', line)
        self.assertIn(iso(60).replace('Z', '') [:19], line)
        self.assertIn('support for yes', line)
        self.assertNotIn('outcome was', line)

    def test_outcomes_are_validated_against_the_frozen_target_only(self):
        target = credibility.normalize_forecast(target_spec(unit='USD'), us(0))
        good = credibility.normalize_outcome(outcome(unit='USD'), target)
        self.assertEqual((good['value'], good['unit'], good['source']), (104.0, 'USD', 'fixture-feed'))
        cases = {'incompatible': [outcome(unit='EUR'), outcome(), dict(outcome(unit='USD'), metric='volume')],
                 'invalid_outcome': [dict(outcome(unit='USD'), value=float('nan')), dict(outcome(unit='USD'), value=True),
                                     dict(outcome(unit='USD'), source='/etc/passwd'), dict(outcome(unit='USD'), source='file:///x'),
                                     dict(outcome(unit='USD'), source=''), dict(outcome(unit='USD'), source='x' * 65),
                                     dict(outcome(unit='USD'), evidence_sha256='XYZ'), dict(outcome(unit='USD'), extra=1),
                                     {k: v for k, v in outcome(unit='USD').items() if k != 'available_at'}, 'text',
                                     dict(outcome(unit='USD'), observed_at='2025-03-01T13:01:00')]}
        for code, items in cases.items():
            for item in items:
                with self.subTest(code=code, item=item), self.assertRaises(ResolutionError) as caught:
                    credibility.normalize_outcome(item, target)
                self.assertEqual(caught.exception.code, code)
        self.assertEqual(credibility.normalize_outcome(outcome(), credibility.normalize_forecast(target_spec(), us(0)))['unit'], '')


# ====================================================================== consensus and the vote calculation


class ConsensusContractTests(unittest.TestCase):
    FORECASTS = [('support', .8), ('oppose', .6), ('support', .5), ('oppose', .9)]

    def test_neutral_multipliers_leave_the_vote_exactly_as_it_was(self):
        base = backtest.consensus(self.FORECASTS, 'classification', [.5] * 4)
        self.assertEqual(base, backtest.consensus(self.FORECASTS, 'classification', [.5] * 4, [1.0] * 4))
        self.assertEqual(base, backtest.consensus(self.FORECASTS, 'classification', [.5] * 4, None))
        self.assertEqual(backtest.consensus(self.FORECASTS, 'classification'),
                         backtest.consensus(self.FORECASTS, 'classification', None, [1.0] * 4))

    def test_multipliers_scale_each_persona_once_and_can_change_the_winner(self):
        base = backtest.consensus(self.FORECASTS, 'classification', [.5] * 4)
        self.assertEqual(base['prediction'], 'oppose')                           # .6 + .9 beats .8 + .5
        boosted = backtest.consensus(self.FORECASTS, 'classification', [.5] * 4, [1.5, .5, 1.5, .5])
        # weight x multiplier x confidence, exactly once: support .8*.75 + .5*.75 against oppose .6*.25 + .9*.25
        support, oppose = .5 * 1.5 * .8 + .5 * 1.5 * .5, .5 * .5 * .6 + .5 * .5 * .9
        self.assertAlmostEqual(boosted['probabilities']['support'], support / (support + oppose))
        self.assertEqual(boosted['prediction'], 'support')

    def test_the_two_scales_are_validated_independently(self):
        # A multiplier above 1.0 is valid; a legacy weight above 1.0 is still rejected; nothing outside the bounds is.
        backtest.consensus(self.FORECASTS, 'classification', [1.0] * 4, [1.5, 1.2, 1.0, .5])
        with self.assertRaises(ValueError):
            backtest.consensus(self.FORECASTS, 'classification', [1.5] * 4)
        for bad in ([1.51] * 4, [.49] * 4, [float('nan')] * 4, [float('inf')] * 4, [True] * 4, [1.0] * 3, ['1'] * 4):
            with self.subTest(multipliers=bad), self.assertRaises(ValueError):
                backtest.consensus(self.FORECASTS, 'classification', [.5] * 4, bad)

    def test_run_pack_rejects_out_of_range_multipliers_before_any_ballot(self):
        import asyncio
        from core.swarm_packs import load_pack
        swarm = SwarmOrchestrator(lambda task: None)
        pack = load_pack('finance')
        with LiveReplayLedger(':memory:') as ledger:
            for bad in ({pack.agents[0].id: 1.51}, {pack.agents[0].id: float('nan')}, {pack.agents[0].id: .49}):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    asyncio.run(swarm.run_pack('brief', 'finance', ledger=ledger, run_seed=1, branch_id='b', reliability=bad))


# ====================================================================== resolution contract and timeline


class ResolutionContractTests(Isolated):
    def test_a_resolution_scores_only_what_each_persona_actually_predicted(self):
        store = self.store()
        positions = {'a': 'support', 'b': 'oppose', 'c': 'uncertain', 'd': None, 'e': 'invalid', 'f': 'support'}
        resolution, rows = credibility.prepare_resolution(fake_report('mix', positions), outcome(104), accepted_us=us(70))
        self.assertEqual(resolution['truth'], 1)
        self.assertEqual(sorted((persona, quality) for _, persona, quality in rows), [('a', 1.0), ('b', 0.0), ('f', 1.0)])
        self.assertEqual(json.loads(resolution['skipped']), {'abstained': 1, 'unavailable': 1, 'invalid': 1})
        self.assertEqual(resolution['scored'], 3)
        below, rows_below = credibility.prepare_resolution(fake_report('mix2', positions), outcome(99.99), accepted_us=us(70))
        self.assertEqual(below['truth'], 0)
        self.assertEqual(sorted((persona, quality) for _, persona, quality in rows_below), [('a', 0.0), ('b', 1.0), ('f', 0.0)])
        self.assertEqual(store.record_resolution(resolution, rows), 'recorded')

    def test_comparison_operators_and_the_exact_threshold(self):
        for comparison, value, expected in (('at_or_above', 100, 1), ('above', 100, 0), ('at_or_below', 100, 1), ('below', 100, 0),
                                            ('above', 100.01, 1), ('below', 99.99, 1)):
            with self.subTest(comparison=comparison, value=value):
                target = credibility.normalize_forecast(target_spec(comparison=comparison), us(0))
                self.assertEqual(int(credibility.target_truth(target, value)), expected)

    def test_consensus_agreement_alone_creates_no_evidence(self):
        a = fake_report('same-ballots', consensus={'position': 'support', 'winning_share': .99})
        b = fake_report('same-ballots', consensus={'position': 'oppose', 'winning_share': .51})
        ra, rows_a = credibility.prepare_resolution(a, outcome(104), accepted_us=us(70))
        rb, rows_b = credibility.prepare_resolution(b, outcome(104), accepted_us=us(70))
        self.assertEqual([(p, q) for _, p, q in rows_a], [(p, q) for _, p, q in rows_b])
        unresolved = self.store()
        self.assertEqual(unresolved.live_rows(PACK_SHA, us(10 ** 5)), [])       # no resolution, therefore no evidence
        self.assertEqual(unresolved.live_multipliers(PACK_SHA, ['alpha'], us(10 ** 5), 'rising-calm')[0], {})

    def test_decisions_that_cannot_be_scored_are_refused_with_a_reason(self):
        def refuse(report, code, **options):
            with self.assertRaises(ResolutionError) as caught:
                credibility.prepare_resolution(report, outcome(), accepted_us=us(70))
            self.assertEqual(caught.exception.code, code, caught.exception)
        refuse(fake_report('a', incognito=True), 'ineligible')
        refuse(fake_report('b', replay_source='deterministic_baseline'), 'ineligible')
        refuse(fake_report('c', model='deterministic-reference-v2'), 'ineligible')
        refuse(fake_report('d', kind='something_else'), 'ineligible')
        report = fake_report('e')
        report['provenance'].pop('forecast')
        refuse(report, 'unscorable')                                            # an older replay: no target was ever fixed
        counterfactual = fake_report('f')
        counterfactual['provenance']['forecast']['target']['counterfactual'] = True
        refuse(counterfactual, 'ineligible')
        broken = fake_report('g')
        broken['provenance']['forecast']['regime'] = 'sideways'
        refuse(broken, 'unscorable')
        noisy = fake_report('h')
        noisy['provenance']['forecast']['target']['threshold'] = float('nan')
        refuse(noisy, 'unscorable')
        undated = fake_report('i')
        undated['provenance']['forecast'].pop('decided_at')
        refuse(undated, 'unscorable')
        nopack = fake_report('j')
        nopack['pack'] = {}
        refuse(nopack, 'ineligible')

    def test_timestamp_order_rules(self):
        def attempt(raw, accepted=70, **options):
            return credibility.prepare_resolution(fake_report('order', **options), raw, accepted_us=us(accepted))
        attempt(outcome(observed=61, available=62), 70)                                       # the valid shape
        with self.assertRaisesRegex(ResolutionError, 'after the decision') as caught:        # equality is not "after"
            attempt(outcome(observed=0, available=1), 70, evaluate=0.001, window=3600)
        self.assertEqual(caught.exception.code, 'order')
        with self.assertRaises(ResolutionError) as caught:                                    # observed later than available
            attempt(outcome(observed=65, available=62), 70)
        self.assertEqual(caught.exception.code, 'order')
        with self.assertRaises(ResolutionError) as caught:                                    # future-dated resolution
            attempt(outcome(observed=61, available=500), 70)
        self.assertEqual(caught.exception.code, 'future_dated')
        self.assertIn('rejected', str(caught.exception))
        for observed in (30, 70.5, 59.99):                                                    # outside the frozen window
            with self.subTest(observed=observed), self.assertRaises(ResolutionError) as caught:
                attempt(outcome(observed=observed, available=observed + 1), 80)
            self.assertEqual(caught.exception.code, 'order')
        attempt(outcome(observed=60, available=60), 70)                                       # window edges are inclusive
        attempt(outcome(observed=70, available=70), 70)
        with self.assertRaisesRegex(ResolutionError, 'in the future'):                       # decision later than acceptance
            attempt(outcome(observed=61, available=62), 70, cutoff=100, evaluate=160)
        with self.assertRaises(ResolutionError):                                              # decided after a backdated cutoff
            attempt(outcome(observed=61, available=62), 70, cutoff=0, decided=65)             # observed before it was decided
        with self.assertRaises(ValueError):
            credibility.prepare_resolution(fake_report('order'), outcome(), accepted_us=1.5)

    def test_eligibility_is_point_in_time_and_inclusive_at_the_exact_cutoff(self):
        store = self.store()
        self.resolve_fake(store, 'timeline', outcome(observed=61, available=62), accepted=70)
        for cutoff, expected in ((69.999999, 0), (70, 4), (70.000001, 4), (10 ** 4, 4)):
            with self.subTest(cutoff=cutoff):
                self.assertEqual(len(store.live_rows(PACK_SHA, us(0) + int(cutoff * 60_000_000))), expected)
        self.assertEqual(len(store.live_rows(PACK_SHA, us(70))), 4)                           # exactly the acceptance instant
        self.assertEqual(len(store.live_rows(PACK_SHA, us(70) - 1)), 0)                       # one microsecond earlier

    def test_observed_but_not_yet_available_evidence_is_invisible_until_accepted(self):
        store = self.store()
        # The value was observed at minute 161 but only became knowable at 300 and was accepted at 305.
        self.resolve_fake(store, 'slow', outcome(observed=161, available=300), accepted=305, cutoff=100, evaluate=160)
        self.assertEqual(store.live_rows(PACK_SHA, us(250)), [])                              # observed already, still unknown
        self.assertEqual(store.live_rows(PACK_SHA, us(304)), [])
        self.assertEqual(len(store.live_rows(PACK_SHA, us(305))), 4)

    def test_a_late_import_cannot_rewrite_what_the_system_knew_yesterday(self):
        store = self.store()
        self.resolve_fake(store, 'early', outcome(observed=61, available=62), accepted=70)
        yesterday = us(60 * 24)
        table_before = json.dumps(store.live_table(PACK_SHA, yesterday), sort_keys=True)
        diagnostics_before = outcomes.personas('finance', cutoff=iso(60 * 24), credibility_path=self.root / 'cred.db')
        # Three days later somebody imports an old outcome: observed long ago, but accepted only now.
        self.resolve_fake(store, 'late', outcome(value=50, observed=61, available=62), accepted=60 * 24 * 3, positions={'alpha': 'support'})
        self.assertEqual(json.dumps(store.live_table(PACK_SHA, yesterday), sort_keys=True), table_before)
        self.assertEqual(outcomes.personas('finance', cutoff=iso(60 * 24), credibility_path=self.root / 'cred.db'), diagnostics_before)
        later = store.live_table(PACK_SHA, us(60 * 24 * 3))
        self.assertEqual(later['alpha']['samples'], 2)                                       # visible only from the import moment
        self.assertGreater(later['alpha']['latest_accepted_us'], yesterday)

    def test_a_decision_cannot_consume_its_own_outcome_and_a_later_one_can(self):
        store = self.store()
        decision_cutoff = 70                                                                 # made after acceptance at 70
        self.resolve_fake(store, 'first', outcome(observed=61, available=62), accepted=70)
        equal, _ = store.live_multipliers(PACK_SHA, ['alpha'], us(decision_cutoff) - 1, 'rising-calm')
        later, info = store.live_multipliers(PACK_SHA, ['alpha'], us(decision_cutoff), 'rising-calm')
        self.assertEqual(equal, {})
        self.assertEqual(info['basis'], 'live_resolved')
        self.assertNotEqual(later['alpha'], MULTIPLIER_NEUTRAL)

    def test_evidence_beyond_eight_half_lives_is_not_read(self):
        store = self.store()
        self.resolve_fake(store, 'old', outcome(observed=61, available=62), accepted=70)
        cutoff = us(70) + 8 * HALF_LIFE_US + 1
        self.assertEqual(store.live_rows(PACK_SHA, cutoff), [])
        self.assertEqual(store.live_multipliers(PACK_SHA, ['alpha'], cutoff, 'rising-calm')[0], {})

    def test_a_second_regime_is_tracked_separately(self):
        store = self.store()
        self.resolve_fake(store, 'calm', outcome(observed=61, available=62), accepted=70, regime='rising-calm')
        self.resolve_fake(store, 'wild', outcome(value=50, observed=61, available=62), accepted=71, regime='falling-volatile',
                          positions={'alpha': 'support', 'beta': 'oppose'})
        entry = store.live_table(PACK_SHA, us(100))['alpha']
        self.assertEqual(set(entry['regimes']), {'rising-calm', 'falling-volatile'})
        self.assertEqual(entry['regimes']['rising-calm']['samples'], 1)
        self.assertEqual(entry['regimes']['falling-volatile']['samples'], 1)
        self.assertGreater(entry['regimes']['rising-calm']['multiplier'], 1.0)
        self.assertLess(entry['regimes']['falling-volatile']['multiplier'], 1.0)
        self.assertEqual(entry['samples'], 2)
        with self.assertRaises(ValueError):
            store.live_multipliers(PACK_SHA, ['alpha'], us(100), 'sideways')


# ====================================================================== storage, retries, recovery


class StorageSafetyTests(Isolated):
    def test_identical_retries_are_duplicates_and_conflicts_change_nothing(self):
        store = self.store()
        self.assertEqual(self.resolve_fake(store, 'retry', outcome(), accepted=70), 'recorded')
        before = store.connection.execute('SELECT * FROM live_resolutions').fetchall()
        evidence = store.connection.execute('SELECT * FROM live_evidence ORDER BY sample_id').fetchall()
        self.assertEqual(self.resolve_fake(store, 'retry', outcome(), accepted=999), 'duplicate')       # later clock, same outcome
        with self.assertRaises(ResolutionConflict) as caught:
            self.resolve_fake(store, 'retry', outcome(value=1.0), accepted=1000)
        self.assertEqual(caught.exception.code, 'conflict')
        self.assertEqual(store.connection.execute('SELECT * FROM live_resolutions').fetchall(), before)
        self.assertEqual(store.connection.execute('SELECT * FROM live_evidence ORDER BY sample_id').fetchall(), evidence)
        for variant in (outcome(source='other-feed'), outcome(observed=62, available=63), outcome(available=63)):
            with self.subTest(variant=variant), self.assertRaises(ResolutionConflict):
                self.resolve_fake(store, 'retry', variant, accepted=1000)
        self.assertFalse(store.connection.in_transaction)
        self.assertEqual(store.verify_integrity(), [])

    def test_an_interrupted_application_rolls_back_and_a_retry_completes(self):
        store = self.store()
        resolution, rows = credibility.prepare_resolution(fake_report('interrupt'), outcome(), accepted_us=us(70))
        with self.assertRaises(sqlite3.IntegrityError):
            store.record_resolution(resolution, rows + [('poison', 'omega', 2.0)])   # violates the quality CHECK mid-transaction
        self.assertFalse(store.connection.in_transaction)
        self.assertEqual(store.connection.execute('SELECT COUNT(*) FROM live_resolutions').fetchone()[0], 0)
        self.assertEqual(store.connection.execute('SELECT COUNT(*) FROM live_evidence').fetchone()[0], 0)
        self.assertEqual(store.record_resolution(resolution, rows), 'recorded')
        self.assertEqual(store.verify_integrity(), [])

    def test_a_process_killed_mid_write_leaves_no_partial_resolution(self):
        path = self.root / 'killed.db'
        self.store('killed.db').close()
        program = (f"import os, sys\nsys.path.insert(0, {str(PROJECT_ROOT)!r})\n"
                   "from core.credibility import CredibilityStore\n"
                   f"store = CredibilityStore({str(path)!r})\n"
                   "store.connection.execute('BEGIN IMMEDIATE')\n"
                   "store.connection.execute(\"INSERT INTO live_resolutions VALUES('r','x','p','finance','unknown',1,'{}','d',1.0,1,1,1,1,'s',1,'{}')\")\n"
                   "store.connection.execute(\"INSERT INTO live_evidence VALUES('s','r','x','p','alpha','unknown',1.0,1,1)\")\n"
                   "os._exit(9)\n")
        result = subprocess.run([sys.executable, '-I', '-c', program], capture_output=True, text=True, timeout=60,
                                env=dict(os.environ, PYTHONPATH=str(PROJECT_ROOT), MAXIMUS_SILENT='1', MAXIMUS_TTS='0', MAXIMUS_DUCK='0'))
        self.assertEqual(result.returncode, 9, result.stderr)
        restarted = CredibilityStore(path)
        self.addCleanup(restarted.close)
        self.assertEqual(restarted.resolution('x'), None)
        self.assertEqual(restarted.verify_integrity(), [])
        self.assertEqual(self.resolve_fake(restarted, 'after-crash', outcome(), accepted=70), 'recorded')

    def test_restart_reads_the_same_state_and_reconciliation_detects_damage(self):
        store = self.store()
        self.resolve_fake(store, 'durable', outcome(), accepted=70)
        table = store.live_table(PACK_SHA, us(100))
        store.close()
        reopened = CredibilityStore(self.root / 'cred.db')
        self.addCleanup(reopened.close)
        readonly = CredibilityStore.open_readonly(self.root / 'cred.db')
        self.addCleanup(readonly.close)
        self.assertEqual(reopened.live_table(PACK_SHA, us(100)), table)
        self.assertEqual(readonly.live_table(PACK_SHA, us(100)), table)
        self.assertEqual(reopened.verify_integrity(), [])
        reopened.connection.execute("DELETE FROM live_evidence WHERE persona_id='alpha'")
        reopened.connection.execute("INSERT INTO live_evidence VALUES('orphan','missing','x',?,'zed','unknown',1.0,1,1)", (PACK_SHA,))
        problems = reopened.verify_integrity()
        self.assertIn({'replay_id': fake_report('durable')['replay_id'], 'recorded': 4, 'found': 3}, problems)
        self.assertIn({'replay_id': None, 'recorded': 0, 'found': 1}, problems)

    def test_a_pre_phase_29_database_migrates_additively_and_keeps_its_scores(self):
        path = self.root / 'legacy.db'
        legacy = sqlite3.connect(path)
        legacy.executescript('''
            CREATE TABLE agent_evidence (sample_id TEXT PRIMARY KEY, persona_id TEXT NOT NULL, available_us INTEGER NOT NULL,
                quality REAL NOT NULL CHECK(quality >= 0 AND quality <= 1));
            CREATE TABLE pack_personas (persona_id TEXT NOT NULL, pack_digest TEXT NOT NULL, name TEXT NOT NULL,
                PRIMARY KEY(persona_id,pack_digest,name));
            CREATE INDEX evidence_cutoff ON agent_evidence(persona_id, available_us);
            CREATE TABLE agent_credibility (persona_id TEXT PRIMARY KEY, samples INTEGER NOT NULL, quality_sum REAL NOT NULL,
                agent_credibility_score REAL NOT NULL);''')
        legacy.executemany('INSERT INTO agent_evidence VALUES(?,?,?,?)', [('s1', 'alpha', 10, 1.0), ('s2', 'alpha', 20, 0.0), ('s3', 'alpha', 30, 1.0)])
        legacy.execute("INSERT INTO pack_personas VALUES('alpha',?,'alpha')", (PACK_SHA,))
        legacy.commit()
        legacy.close()
        digest_before = hashlib.sha256(path.read_bytes()).hexdigest()
        view = ReadOnlyCredibility(path)                                                      # a read changes nothing
        snapshot, weights = view.snapshot(['alpha'], 25), view.pack_weights(PACK_SHA, 25)
        self.assertEqual(view.live_rows(PACK_SHA, us(0)), [])
        view.close()
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest_before)
        migrated = CredibilityStore(path)
        self.addCleanup(migrated.close)
        tables = {row[0] for row in migrated.connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({'live_resolutions', 'live_evidence', 'agent_evidence'} <= tables)
        self.assertEqual(migrated.snapshot(['alpha'], 25), snapshot)
        self.assertEqual(migrated.pack_weights(PACK_SHA, 25), weights)
        self.assertEqual(snapshot['alpha']['agent_credibility_score'], (1 + 1) / (2 + 2))    # legacy 0.5-scale maths untouched
        self.assertEqual(migrated.connection.execute('SELECT COUNT(*) FROM agent_evidence').fetchone()[0], 3)
        self.assertEqual(migrated.connection.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
        self.resolve_fake(migrated, 'after-migration', outcome(), accepted=70)
        self.assertEqual(migrated.snapshot(['alpha'], 25), snapshot)                          # live evidence never feeds the 0.5 score

    def test_a_foreign_database_is_refused_unchanged(self):
        path = self.root / 'foreign.db'
        foreign = sqlite3.connect(path)
        foreign.execute('CREATE TABLE users (name TEXT)')
        foreign.execute("INSERT INTO users VALUES('x')")
        foreign.commit()
        foreign.close()
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError, 'non-credibility'):
            CredibilityStore(path)
        with self.assertRaisesRegex(ValueError, 'non-credibility'):
            ReadOnlyCredibility(path)
        with self.assertRaises(ValueError):
            CredibilityStore.open_readonly(path)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before)
        page = outcomes.personas('finance', credibility_path=path, limit=1)                    # diagnostics say so, they do not crash
        self.assertEqual((page['state'], page['evidence'], page['personas'][0]['evidence']), ('unavailable', 'none', 'none'))
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before)

    def test_reads_never_create_the_store_and_open_readonly_returns_none(self):
        missing = self.root / 'never.db'
        self.assertIsNone(CredibilityStore.open_readonly(missing))
        self.assertIsNone(LiveReplayLedger.open_readonly(self.root / 'never-ledger.db'))
        page = outcomes.personas('finance', credibility_path=missing)
        persona = outcomes.persona('finance', 'finance-compliance-001', credibility_path=missing)
        self.assertEqual((page['state'], page['evidence'], page['eligible_samples']), ('ok', 'none', 0))
        self.assertEqual(persona['global']['evidence'], 'none')
        with self.assertRaises(LookupError):
            outcomes.replay_status('0' * 64, ledger_path=self.root / 'never-ledger.db', credibility_path=missing)
        self.assertEqual([path.name for path in self.root.iterdir()], [])

    def test_legacy_baseline_evidence_never_reaches_the_live_multiplier_tables(self):
        store = self.store()
        with store.record([('s1', 'alpha', 10, 1.0), ('s2', 'alpha', 20, 1.0)], pack_members=[('alpha', PACK_SHA, 'alpha')]):
            pass
        self.assertEqual(store.connection.execute('SELECT COUNT(*) FROM live_evidence').fetchone()[0], 0)
        self.assertEqual(store.live_multipliers(PACK_SHA, ['alpha'], us(100), 'unknown')[0], {})
        self.assertGreater(store.pack_weights(PACK_SHA, 100)['alpha'], .5)                    # the legacy score did learn
        self.resolve_fake(store, 'live', outcome(), accepted=70)
        self.assertEqual(store.pack_weights(PACK_SHA, 100)['alpha'], credibility.credibility(2, 2))  # and live evidence did not touch it

    def test_the_default_paths_are_guarded_against_accidental_use(self):
        with self.assertRaises(AssertionError):
            CredibilityStore()                                    # the installed store: refused before SQLite opens it
        with self.assertRaises(AssertionError):
            sqlite3.connect(PROJECT_ROOT / 'data' / 'agent_credibility.db')
        with self.assertRaises(AssertionError):
            sqlite3.connect((PROJECT_ROOT / 'data' / 'watchlist.db').as_uri() + '?mode=ro', uri=True)


class BoundedAccessTests(Isolated):
    def test_cutoff_queries_use_the_index_and_reads_are_bounded(self):
        store = self.store()
        plan = ' '.join(row[3] for row in store.connection.execute(
            'EXPLAIN QUERY PLAN SELECT persona_id FROM live_evidence WHERE pack_digest=? AND accepted_us<=? AND observed_us>=? '
            'ORDER BY observed_us DESC, sample_id LIMIT ?', (PACK_SHA, 1, 0, 5)))
        self.assertIn('live_evidence_cutoff', plan)
        persona_plan = ' '.join(row[3] for row in store.connection.execute(
            'EXPLAIN QUERY PLAN SELECT quality FROM live_evidence WHERE pack_digest=? AND persona_id=? AND accepted_us<=?',
            (PACK_SHA, 'alpha', 1)))
        self.assertIn('live_evidence_persona', persona_plan)
        self.assertEqual(MAX_EVIDENCE_ROWS, 100_000)
        sql = []
        store.connection.set_trace_callback(sql.append)
        store.live_rows(PACK_SHA, us(10))
        self.assertTrue(any('LIMIT' in statement for statement in sql))

    def test_live_rows_have_a_deterministic_order_and_hard_limit(self):
        store = self.store()
        rows = [(f's{index:04}', 'r', 'x', PACK_SHA, f'p{index % 7}', 'unknown', 1.0, us(index), us(index)) for index in range(300)]
        store.connection.executemany('INSERT INTO live_evidence VALUES(?,?,?,?,?,?,?,?,?)', rows)
        first = store.live_rows(PACK_SHA, us(10 ** 4))
        self.assertEqual(first, store.live_rows(PACK_SHA, us(10 ** 4)))
        self.assertEqual([row[3] for row in first], sorted((row[3] for row in first), reverse=True))
        with patch.object(credibility, 'MAX_EVIDENCE_ROWS', 50):
            capped = store.live_rows(PACK_SHA, us(10 ** 4))
        self.assertEqual(len(capped), 50)
        self.assertEqual(capped, first[:50])                                                  # the newest rows win
        self.assertEqual(len(store.live_rows(PACK_SHA, us(10 ** 4), persona='p3')), len([r for r in rows if r[4] == 'p3']))


# ====================================================================== real pipeline and ledger: what may become evidence


class LedgerEligibilityTests(Isolated):
    """Real ConversationalPipeline, real 256-persona swarm and real replay ledger; only the ballot worker is injected."""

    def test_an_eligible_256_persona_decision_freezes_its_target_and_scores_after_resolution(self):
        rig = Rig(self)
        report = rig.decide(0)
        self.assertEqual((report['completed_agents'], len(report['results'])), (256, 256))
        self.assertNotEqual(report.get('replay_source'), 'deterministic_baseline')
        frozen = report['provenance']['forecast']
        self.assertEqual(frozen['target'], credibility.normalize_forecast(target_spec(evaluate=60), us(0)))
        self.assertEqual((frozen['regime'], frozen['cutoff']), ('rising-volatile', iso(0)))
        self.assertEqual(timestamp(frozen['decided_at'])[1], us(0))                          # the real moment it was decided
        self.assertTrue(all('Forecast target' in brief for brief in rig.briefs))              # every persona saw the fixed target
        self.assertTrue(all('reliability_multiplier' not in row for row in report['results']))  # no evidence existed yet
        self.assertFalse(rig.credibility.exists())                                           # a decision never creates the store
        answer = rig.resolve(report['replay_id'])
        self.assertEqual((answer['status'], answer['scored'], answer['truth'], answer['regime']), ('recorded', 256, True, 'rising-volatile'))
        self.assertEqual(rig.rows('SELECT COUNT(*) FROM live_evidence')[0][0], 256)
        positions = {row['id']: row['assessment']['position'] for row in report['results']}
        qualities = dict(rig.rows('SELECT persona_id, quality FROM live_evidence'))
        self.assertEqual(qualities, {persona: 1.0 if position == 'support' else 0.0 for persona, position in positions.items()})

    def test_older_replays_without_a_target_are_preserved_and_reported_unscorable(self):
        rig = Rig(self)
        report = rig.decide(0, forecast=None)
        before = rig.raw_trace(report['replay_id'])
        self.assertNotIn('forecast', report['provenance'])
        self.assertTrue(all('reliability_multiplier' not in row for row in report['results']))
        with self.assertRaises(ResolutionError) as caught:
            rig.resolve(report['replay_id'])
        self.assertEqual(caught.exception.code, 'unscorable')
        status = outcomes.replay_status(report['replay_id'], ledger_path=rig.ledger, credibility_path=rig.credibility)
        self.assertEqual(status['state'], 'unscorable')
        self.assertIn('did not fix a forecast target', status['reason'])
        self.assertEqual(status['weights']['reliability']['basis'], 'neutral')
        self.assertEqual(status['weights']['credibility'], {'basis': 'prior', 'min': .5, 'max': .5})
        self.assertFalse(rig.credibility.exists())                                          # refusing creates nothing
        self.assertEqual(rig.raw_trace(report['replay_id']), before)                         # and rewrites nothing
        with LiveReplayLedger.open_readonly(rig.ledger) as ledger:
            self.assertEqual(ledger.verify(report['replay_id'])['results'], report['results'])

    def test_corrupt_missing_and_comparison_replays_are_refused(self):
        rig = Rig(self)
        report = rig.decide(0)
        for bad, code in (('xyz', 'invalid_replay'), ('F' * 64, 'invalid_replay'), (None, 'invalid_replay'), ('f' * 64, 'unknown_replay')):
            with self.subTest(replay=bad), self.assertRaises(ResolutionError) as caught:
                rig.resolve(bad)
            self.assertEqual(caught.exception.code, code)
        with self.assertRaises(ResolutionError) as caught:                                    # no ledger at all
            outcomes.resolve_outcome('f' * 64, rig.outcome(), ledger_path=self.root / 'none.db', credibility_path=rig.credibility)
        self.assertEqual(caught.exception.code, 'unknown_replay')
        ledger = LiveReplayLedger(rig.ledger)
        self.addCleanup(ledger.close)
        baseline = ledger.baseline(report['request_key'])
        altered = json.loads(json.dumps(baseline))
        altered['results'][0]['assessment']['position'] = 'oppose' if altered['results'][0]['assessment']['position'] == 'support' else 'support'
        comparison = ledger.record_comparison(report['request_key'], altered, baseline)
        self.assertNotEqual(comparison['replay_id'], baseline['replay_id'])
        self.assertTrue(ledger.is_comparison(comparison['replay_id']))
        with self.assertRaises(ResolutionError) as caught:
            rig.resolve(comparison['replay_id'])
        self.assertEqual(caught.exception.code, 'ineligible')
        self.assertEqual(outcomes.replay_status(comparison['replay_id'], ledger_path=rig.ledger, credibility_path=rig.credibility)['state'], 'ineligible')
        self.assertFalse(rig.credibility.exists())
        ledger.connection.execute('UPDATE live_traces SET report=replace(report, ?, ?) WHERE replay_id=?',
                                  ('"completed_agents":256', '"completed_agents":255', report['replay_id']))
        ledger.connection.commit()
        with self.assertRaises(ResolutionError) as caught:
            rig.resolve(report['replay_id'])
        self.assertEqual(caught.exception.code, 'corrupt')
        self.assertEqual(outcomes.replay_status(report['replay_id'], ledger_path=rig.ledger, credibility_path=rig.credibility)['state'], 'corrupt')
        self.assertFalse(rig.credibility.exists())

    def test_a_comparison_observation_never_double_counts_a_decision(self):
        rig = Rig(self)
        report = rig.decide(0)
        rig.resolve(report['replay_id'])
        ledger = LiveReplayLedger(rig.ledger)
        self.addCleanup(ledger.close)
        baseline = ledger.baseline(report['request_key'])
        altered = json.loads(json.dumps(baseline))
        altered['results'][1]['assessment']['position'] = 'oppose' if altered['results'][1]['assessment']['position'] == 'support' else 'support'
        comparison = ledger.record_comparison(report['request_key'], altered, baseline)
        with self.assertRaises(ResolutionError):
            rig.resolve(comparison['replay_id'])
        rig.resolve(report['replay_id'])                                                      # an offline re-read: a duplicate
        self.assertEqual(rig.rows('SELECT COUNT(*) FROM live_evidence')[0][0], 256)
        self.assertEqual(rig.rows('SELECT COUNT(*) FROM live_resolutions')[0][0], 1)

    def test_fallback_reference_decisions_are_recorded_but_never_become_evidence(self):
        rig = Rig(self, fail=True)
        report = rig.decide(0)
        self.assertEqual(report['replay_source'], 'deterministic_baseline')
        self.assertTrue(str(report['model']).startswith('deterministic-reference'))
        with self.assertRaises(ResolutionError) as caught:
            rig.resolve(report['replay_id'])
        self.assertEqual(caught.exception.code, 'ineligible')
        self.assertIn('synthetic', str(caught.exception))
        self.assertEqual(outcomes.replay_status(report['replay_id'], ledger_path=rig.ledger, credibility_path=rig.credibility)['state'], 'ineligible')
        self.assertFalse(rig.credibility.exists())

    def test_counterfactual_targets_are_refused(self):
        rig = Rig(self)
        report = rig.decide(0, counterfactual=True)
        self.assertTrue(report['provenance']['forecast']['target']['counterfactual'])
        with self.assertRaises(ResolutionError) as caught:
            rig.resolve(report['replay_id'])
        self.assertEqual(caught.exception.code, 'ineligible')
        self.assertFalse(rig.credibility.exists())

    def test_incognito_decisions_leave_no_ledger_no_target_and_no_evidence(self):
        rig = Rig(self)
        report = rig.decide(0, incognito=True)
        self.assertNotIn('forecast', report['provenance'])                                    # a private decision freezes nothing
        self.assertFalse(rig.ledger.exists())                                                 # the trace lived only in RAM
        self.assertFalse(rig.credibility.exists())
        with self.assertRaisesRegex(ValueError, 'Incognito'):
            MaximusDataEnvelope.create('Forecast price for the finance pack', 's', incognito=True,
                                       structured_data=[{'price': 1, 'timestamp': iso(0)}], as_of=iso(0), forecast=target_spec())

    def test_abstentions_are_skipped_and_never_scored_as_misses(self):
        rig = Rig(self, stance=lambda task: 'uncertain' if int(hashlib.sha256(task.encode()).hexdigest(), 16) % 5 == 0
                  else ('support' if int(hashlib.sha256(task.encode()).hexdigest(), 16) % 2 else 'oppose'))
        report = rig.decide(0)
        abstained = sum(row['assessment']['position'] == 'uncertain' for row in report['results'])
        self.assertGreater(abstained, 20)
        answer = rig.resolve(report['replay_id'])
        self.assertEqual(answer['skipped'], {'abstained': abstained, 'invalid': 0, 'unavailable': 0})
        self.assertEqual(answer['scored'], 256 - abstained)
        self.assertEqual(rig.rows('SELECT COUNT(*) FROM live_evidence')[0][0], 256 - abstained)

    def test_an_unresolved_decision_produces_no_evidence_whatever_its_consensus(self):
        rig = Rig(self)
        report = rig.decide(0)
        self.assertEqual(report['consensus']['position'], 'support')
        self.assertFalse(rig.credibility.exists())
        self.assertEqual(rig.personas(10_000)['evidence'], 'none')
        self.assertEqual(outcomes.replay_status(report['replay_id'], ledger_path=rig.ledger, credibility_path=rig.credibility)['state'], 'unresolved')

    def test_a_target_cannot_predate_the_moment_the_decision_was_really_made(self):
        row = [{'price': 99.0, 'timestamp': iso(0)}]
        now = datetime.now(timezone.utc)
        with self.assertRaisesRegex(ValueError, 'after the decision'):                        # backdated cutoff, target in the past
            MaximusDataEnvelope.create('Forecast price for the finance pack', 's', structured_data=row, as_of=iso(0),
                                       forecast=target_spec(evaluate=60))
        future = dict(target_spec(), evaluate_at=(now + timedelta(days=2)).isoformat())
        envelope = MaximusDataEnvelope.create('Forecast price for the finance pack', 's', structured_data=row, as_of=iso(0),
                                              forecast=future, execution_mode='background')
        self.assertEqual(envelope.forecast['kind'], 'threshold')
        with self.assertRaisesRegex(ValueError, 'industry pack'):
            MaximusDataEnvelope.create('Summarise my week', 's', forecast=future)

    def test_decisions_are_point_in_time_and_old_replays_keep_their_original_weights(self):
        rig = Rig(self)
        first = rig.decide(0)
        rig.resolve(first['replay_id'], accepted=90)
        before = rig.decide(89)                         # decided one minute before the resolution was accepted
        exact = rig.decide(90)                          # decided exactly when it was accepted: inclusive
        later = rig.decide(91)
        for report in (before,):
            self.assertTrue(all('reliability_multiplier' not in row for row in report['results']))
            self.assertNotIn('reliability', report['provenance'])
        for report in (exact, later):
            self.assertEqual(report['provenance']['reliability']['basis'], 'live_resolved')
            self.assertEqual(report['provenance']['reliability']['personas_with_evidence'], 256)
        self.assertEqual(exact['provenance']['reliability']['cutoff'], iso(90))
        # An older replay always reports the weights it was made with, however much evidence arrives afterwards.
        for report, basis in ((first, 'neutral'), (before, 'neutral'), (exact, 'live_resolved')):
            status = outcomes.replay_status(report['replay_id'], ledger_path=rig.ledger, credibility_path=rig.credibility)
            self.assertEqual(status['weights']['reliability']['basis'], basis, report['replay_id'][:8])
        self.assertEqual(rig.personas(89)['evidence'], 'none')
        self.assertEqual(rig.personas(90)['evidence'], 'measured')


class EndToEndTests(Isolated):
    """Decision, explicit outcome through the documented CLI, then a later decision whose changed multiplier reaches
    the real consensus calculation. The ballot worker is an injected deterministic stand-in for the local model."""

    def run_scenario(self, origin):
        rig = Rig(self, origin=origin)
        first = rig.decide(0)
        trace_before = rig.raw_trace(first['replay_id'])
        code, recorded = rig.cli(*rig.resolve_args(first['replay_id']))
        self.assertEqual((code, recorded['status'], recorded['scored'], recorded['truth']), (0, 'recorded', 256, True))
        code, repeated = rig.cli(*rig.resolve_args(first['replay_id']))
        self.assertEqual((code, repeated['status']), (0, 'duplicate'))
        code, conflict = rig.cli(*rig.resolve_args(first['replay_id'], value=50))
        self.assertEqual((code, conflict['status'], conflict['code']), (3, 'conflict', 'conflict'))
        code, rejected = rig.cli(*rig.resolve_args(first['replay_id'], observed=30, available=31))   # before the frozen window
        self.assertEqual((code, rejected['status'], rejected['code']), (2, 'rejected', 'order'))
        self.assertEqual(rig.raw_trace(first['replay_id']), trace_before)                      # the earlier decision is frozen
        same_regime = rig.decide(390)                                                          # a later decision, same regime
        other_regime = rig.decide(391, prices=[(371, 100), (381, 100), (391, 100)])            # a later decision, different regime
        return rig, first, trace_before, same_regime, other_regime

    def test_resolution_reaches_the_next_decision_and_never_the_earlier_one(self):
        origin = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(hours=6)
        rig, first, trace_before, later, flat = self.run_scenario(origin)
        self.assertEqual(rig.raw_trace(first['replay_id']), trace_before)
        pack_sha = later['pack']['sha256']
        store = CredibilityStore.open_readonly(rig.credibility)
        self.addCleanup(store.close)
        # Which estimate each decision used follows from its regime, computed independently from the store.
        for report, regime in ((later, 'rising-volatile'), (flat, 'flat-calm')):
            self.assertEqual(report['provenance']['forecast']['regime'], regime)
        table_later = store.live_table(pack_sha, rig.us(390))
        table_flat = store.live_table(pack_sha, rig.us(391))
        for report, table, regime in ((later, table_later, 'rising-volatile'), (flat, table_flat, 'flat-calm')):
            expected = {row['id']: credibility.multiplier_for(table.get(row['id']), regime) for row in report['results']}
            self.assertEqual({row['id']: row['reliability_multiplier'] for row in report['results']}, expected)
        multipliers = [row['reliability_multiplier'] for row in later['results']]
        self.assertGreater(len(set(multipliers)), 1)
        self.assertTrue(all(MULTIPLIER_FLOOR <= m <= MULTIPLIER_CEILING for m in multipliers))
        self.assertNotEqual(set(multipliers), {1.0})
        # The regime that had evidence is pooled toward each persona's own rate; the unseen regime falls back to it.
        hit = next(row['id'] for row in first['results'] if row['assessment']['position'] == 'support')
        miss = next(row['id'] for row in first['results'] if row['assessment']['position'] == 'oppose')
        by_id = {row['id']: row['reliability_multiplier'] for row in later['results']}
        flat_by_id = {row['id']: row['reliability_multiplier'] for row in flat['results']}
        self.assertGreater(by_id[hit], 1.0)
        self.assertLess(by_id[miss], 1.0)
        self.assertGreater(flat_by_id[hit], 1.0)                                              # no regime evidence: persona-wide
        self.assertLess(flat_by_id[miss], 1.0)
        entry = table_later[hit]
        self.assertAlmostEqual(by_id[hit], entry['regimes']['rising-volatile']['multiplier'])
        self.assertAlmostEqual(flat_by_id[hit], table_flat[hit]['multiplier'])                  # same persona, persona-wide estimate
        self.assertNotEqual(by_id[hit], flat_by_id[hit])
        # The multiplier reached the actual vote: weight x multiplier x confidence, applied exactly once.
        for row in later['results']:
            self.assertAlmostEqual(row['vote_weight'], row['credibility_weight'] * row['reliability_multiplier']
                                   * row['assessment']['confidence'], places=12)
            self.assertEqual(row['credibility_weight'], .5)                                    # the legacy score is still 0.5-neutral
        votes = {position: math.fsum(row['vote_weight'] for row in later['results'] if row['assessment']['position'] == position)
                 for position in ('support', 'oppose', 'uncertain')}
        for position, total in votes.items():
            self.assertAlmostEqual(later['consensus']['weighted_votes'][position], total, places=12)
        neutral = {position: math.fsum(row['credibility_weight'] * row['assessment']['confidence'] for row in later['results']
                                       if row['assessment']['position'] == position) for position in votes}
        actual_share = votes['support'] / math.fsum(votes.values())
        neutral_share = neutral['support'] / math.fsum(neutral.values())
        self.assertGreater(abs(actual_share - neutral_share), 1e-6)                            # the evidence changed the outcome
        self.assertAlmostEqual(later['consensus']['winning_share'], max(votes.values()) / math.fsum(votes.values()), places=12)
        # The decision records the actual basis, and the request key reflects it.
        basis = later['provenance']['reliability']
        self.assertEqual((basis['basis'], basis['regime'], basis['cutoff'], basis['samples']), ('live_resolved', 'rising-volatile', rig.iso(390), 256))
        self.assertEqual((basis['min'], basis['max']), (min(multipliers), max(multipliers)))
        from core import watchlist
        watch = dict(watch_id='a' * 16, label='L', path='/x.csv', metric='price', pack='finance', seed=7, rule_kind='cross_up', rule_value=100.0)
        trigger = dict(trigger_id='b' * 64, prev_observed_us=1, prev_available_us=1, prev_value=90., cur_observed_us=2,
                       cur_available_us=rig.us(390), cur_value=101., feed_sha256='c' * 64)
        briefing = watchlist.build_briefing(watch, trigger, later)
        self.assertEqual(briefing['reliability'], {'basis': 'live_resolved', 'min': min(multipliers), 'max': max(multipliers),
                                                   'regime': 'rising-volatile'})
        self.assertEqual(briefing['forecast'], {'state': 'scorable', 'evaluate_at': later['provenance']['forecast']['target']['evaluate_at']})
        self.assertEqual(briefing['weights']['basis'], 'prior')                                # 0.5 score basis shown separately
        earlier = watchlist.build_briefing(watch, trigger, first)
        self.assertEqual((earlier['reliability']['basis'], earlier['reliability']['min']), ('neutral', 1.0))
        # Historical views are point-in-time: the evidence did not exist when the earlier decision was made.
        self.assertEqual(rig.personas(0)['evidence'], 'none')
        self.assertEqual(rig.personas(390)['evidence'], 'measured')
        self.assertEqual(outcomes.replay_status(first['replay_id'], ledger_path=rig.ledger, credibility_path=rig.credibility)['state'], 'resolved')

    def test_independent_roots_reproduce_both_decisions_byte_for_byte(self):
        origin = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(hours=6)
        one = self.run_scenario(origin)
        two = self.run_scenario(origin)
        for index in (1, 3, 4):                                                               # first, later, different regime
            kept = ('replay_id', 'request_key', 'results', 'consensus', 'provenance', 'pack', 'model')   # timings are not identity
            self.assertEqual(json.dumps({key: one[index][key] for key in kept}, sort_keys=True),
                             json.dumps({key: two[index][key] for key in kept}, sort_keys=True))
            stored = [json.loads(rig.raw_trace(result['replay_id'])[1]) for rig, result in ((one[0], one[index]), (two[0], two[index]))]
            self.assertEqual(json.dumps({key: stored[0][key] for key in kept}, sort_keys=True),
                             json.dumps({key: stored[1][key] for key in kept}, sort_keys=True))
        self.assertNotEqual(one[1]['replay_id'], one[3]['replay_id'])
        neutral = Rig(self, origin=origin)                                                    # the same later decision, no evidence
        control = neutral.decide(390)
        self.assertNotEqual(control['replay_id'], one[3]['replay_id'])
        self.assertEqual(control['provenance']['forecast'], one[3]['provenance']['forecast'])
        self.assertNotIn('reliability', control['provenance'])

    def test_pre_phase_29_request_keys_are_unchanged_when_no_evidence_or_target_exists(self):
        rig = Rig(self)
        report = rig.decide(0, forecast=None)
        # Golden value computed with the Phase 28 code (commit 664c377) for this exact decision; Phase 29 must not move it.
        self.assertEqual(report['replay_id'], PHASE_28_GOLDEN['replay_id'])
        self.assertEqual(report['request_key'], PHASE_28_GOLDEN['request_key'])


PHASE_28_GOLDEN = {'replay_id': '7149d5ee6a74600e11ac8c3fa40ea7eed82f39c3dbe7ed61fb7e0a0f55f7f61b',
                   'request_key': '6684774ba5408d92ea6744914ebece32e21db90dfed1fefbda5a93c8d4968c0b'}


class ConcurrencyTests(Isolated):
    def race(self, rig, report, values):
        barrier, results = threading.Barrier(len(values)), []
        lock = threading.Lock()

        def worker(value):
            barrier.wait()
            try:
                answer = rig.resolve(report['replay_id'], rig.outcome(value=value))['status']
            except ResolutionConflict:
                answer = 'conflict'
            except Exception as error:                                                        # surfaced by the assertions below
                answer = type(error).__name__
            with lock:
                results.append((value, answer))
        threads = [threading.Thread(target=worker, args=(value,)) for value in values]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        return results

    def test_concurrent_identical_duplicates_record_exactly_once(self):
        rig = Rig(self)
        report = rig.decide(0)
        results = self.race(rig, report, [104.0] * 8)
        self.assertEqual(sorted(answer for _, answer in results), ['duplicate'] * 7 + ['recorded'])
        self.assertEqual(rig.rows('SELECT COUNT(*) FROM live_evidence')[0][0], 256)
        self.assertEqual(rig.rows('SELECT COUNT(*) FROM live_resolutions')[0][0], 1)
        store = CredibilityStore.open_readonly(rig.credibility)
        self.addCleanup(store.close)
        self.assertEqual(store.verify_integrity(), [])
        self.assertEqual(store.resolution(report['replay_id'])['scored'], 256)

    def test_concurrent_conflicting_outcomes_accept_exactly_one_and_surface_the_rest(self):
        rig = Rig(self)
        report = rig.decide(0)
        results = self.race(rig, report, [104.0] * 4 + [50.0] * 4)
        recorded = [value for value, answer in results if answer == 'recorded']
        self.assertEqual(len(recorded), 1, results)
        winner = recorded[0]
        for value, answer in results:
            if value == winner:
                self.assertIn(answer, ('recorded', 'duplicate'))
            else:
                self.assertEqual(answer, 'conflict')
        self.assertEqual(rig.rows('SELECT truth FROM live_resolutions')[0][0], int(winner >= 100))
        self.assertEqual(rig.rows('SELECT COUNT(*) FROM live_evidence')[0][0], 256)
        self.assertEqual(len(rig.rows('SELECT DISTINCT outcome_digest FROM live_resolutions')), 1)


class CliTests(Isolated):
    def run_cli(self, *arguments):
        import contextlib
        import importlib.util
        import io
        spec = importlib.util.spec_from_file_location('resolve_outcome_cli', RESOLVER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = module.main(list(arguments))
        self.assertEqual(out.getvalue().count('\n'), 1)
        return code, json.loads(out.getvalue()), out.getvalue()

    def test_exit_codes_one_line_output_and_no_store_on_refusal(self):
        rig = Rig(self)
        report = rig.decide(0)
        common = ('--ledger', str(rig.ledger), '--credibility', str(rig.credibility))
        code, body, _ = self.run_cli(*common, 'status', report['replay_id'])
        self.assertEqual((code, body['state']), (0, 'unresolved'))
        for arguments, expected_code in ((('resolve', 'zz', '--metric', 'price', '--value', '1', '--observed-at', iso(61),
                                           '--available-at', iso(62), '--source', 's'), 'invalid_replay'),
                                         (('resolve', report['replay_id'], '--metric', 'volume', '--value', '1', '--observed-at', iso(61),
                                           '--available-at', iso(62), '--source', 's'), 'incompatible'),
                                         (('resolve', report['replay_id'], '--metric', 'price', '--value', 'nan', '--observed-at', iso(61),
                                           '--available-at', iso(62), '--source', 's'), 'invalid_outcome'),
                                         (('resolve', report['replay_id'], '--metric', 'price', '--value', '1', '--observed-at', '2025-03-01',
                                           '--available-at', iso(62), '--source', 's'), 'invalid_outcome'),
                                         (('resolve', report['replay_id'], '--metric', 'price', '--value', '1', '--observed-at', iso(61),
                                           '--available-at', iso(62), '--source', '/Users/x/secret.csv'), 'invalid_outcome'),
                                         (('resolve', report['replay_id'], '--metric', 'price', '--value', '1', '--observed-at', iso(61),
                                           '--available-at', iso(60 * 24 * 365 * 6), '--source', 's'), 'future_dated')):
            with self.subTest(code=expected_code):
                code, body, text = self.run_cli(*common, *arguments)
                self.assertEqual((code, body['status'], body['code']), (2, 'rejected', expected_code), text)
                self.assertNotIn('/Users', text)
        self.assertFalse(rig.credibility.exists())
        with patch.object(outcomes, 'resolve_outcome', side_effect=RuntimeError('/private/secret/path')):
            code, body, text = self.run_cli(*common, 'resolve', report['replay_id'], '--metric', 'price', '--value', '1',
                                            '--observed-at', iso(61), '--available-at', iso(62), '--source', 's')
        self.assertEqual((code, body), (1, {'status': 'error', 'code': 'unexpected', 'error': 'RuntimeError'}))
        self.assertNotIn('secret', text)


# ====================================================================== diagnostics


class DiagnosticsTests(Isolated):
    def setUp(self):
        super().setUp()
        from core.swarm_packs import load_pack
        self.pack = load_pack('finance')
        self.ids = sorted(agent.id for agent in self.pack.agents)        # the page order, so the first rows are the first ids
        self.cred = self.root / 'cred.db'

    def seed(self, store, count, persona, *, pack_sha=None, start=0, hit=lambda index: index % 2 == 0, regime='rising-calm'):
        for index in range(count):
            raw = outcome(value=104.0 if hit(index) else 50.0, observed=61, available=62, source='secret-feed-label',
                          evidence_sha256='ab' * 32, unit='')
            self.resolve_fake(store, f'diag-{persona}-{start + index}', raw, accepted=70 + start + index, regime=regime,
                              positions={persona: 'support'}, pack_sha=pack_sha or self.pack.sha256)

    def page(self, **options):
        return outcomes.personas('finance', credibility_path=self.cred, cutoff=iso(10_000), **options)

    def test_zero_evidence_is_distinct_from_a_measured_neutral_score(self):
        store = self.store('cred.db')
        self.seed(store, 10, self.ids[0])                      # five hits and five misses: a measured rate of exactly 0.5
        page = self.page(limit=100)
        by_id = {row['persona_id']: row for row in page['personas']}
        measured, empty = by_id[self.ids[0]], by_id[self.ids[1]]
        self.assertEqual((measured['evidence'], measured['samples'], measured['multiplier']), ('measured', 10, 1.0))
        self.assertEqual((empty['evidence'], empty['samples'], empty['multiplier']), ('none', 0, 1.0))
        self.assertIsNotNone(measured['latest_resolution_at'])
        self.assertIsNone(empty['latest_resolution_at'])
        self.assertEqual((page['evidence'], page['eligible_samples']), ('measured', 10))
        self.assertEqual(page['latest_resolution_at'], iso(70 + 9) .replace('Z', '.000000Z'))
        self.assertEqual(page['scale']['multiplier'], {'min': .5, 'max': 1.5, 'neutral': 1.0})
        self.assertEqual(page['scale']['hit_rate']['neutral'], .5)
        self.assertEqual(page['pack'], {'id': 'finance', 'sha256': self.pack.sha256})
        self.assertEqual(page['cutoff'], iso(10_000).replace('Z', '.000000Z'))

    def test_pages_are_bounded_stably_sorted_and_cover_every_persona_once(self):
        store = self.store('cred.db')
        self.seed(store, 6, self.ids[3], hit=lambda index: True)
        self.seed(store, 6, self.ids[7], hit=lambda index: False)
        seen, offset = [], 0
        while offset is not None:
            page = self.page(limit=100 if offset == 0 else 60, offset=offset, sort='multiplier_desc')
            seen += [row['persona_id'] for row in page['personas']]
            self.assertLessEqual(len(page['personas']), 100)
            offset = page['next_offset']
        self.assertEqual(len(seen), 256)
        self.assertEqual(len(set(seen)), 256)
        self.assertEqual(seen[0], self.ids[3])                                                # strongest first
        self.assertEqual(seen[-1], self.ids[7])                                               # weakest last
        ties = seen[1:-1]
        self.assertEqual(ties, sorted(ties))                                                  # equal multipliers: by id
        self.assertEqual(self.page(limit=100, sort='id'), self.page(limit=100, sort='id'))   # identical reads, identical answers
        ascending = [row['persona_id'] for row in self.page(limit=100, sort='id')['personas']]
        self.assertEqual(ascending, sorted(ascending))
        self.assertEqual(self.page(limit=5, offset=251)['next_offset'], None)
        self.assertEqual(self.page(limit=5, offset=250)['next_offset'], 255)
        most = self.page(limit=3, sort='samples')['personas']
        self.assertEqual({row['persona_id'] for row in most[:2]}, {self.ids[3], self.ids[7]})
        for bad in (dict(limit=101), dict(limit=0), dict(limit=True), dict(offset=-1), dict(offset=257), dict(sort='name'),
                    dict(regime='sideways')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.page(**bad)

    def test_persona_detail_lists_every_regime_in_a_fixed_order(self):
        store = self.store('cred.db')
        persona = self.ids[5]
        self.seed(store, 8, persona, hit=lambda index: True, regime='rising-calm')
        self.seed(store, 8, persona, start=8, hit=lambda index: False, regime='falling-volatile')
        detail = outcomes.persona('finance', persona, credibility_path=self.cred, cutoff=iso(10_000))
        self.assertEqual([row['regime'] for row in detail['regimes']], list(REGIMES))
        rows = {row['regime']: row for row in detail['regimes']}
        self.assertEqual((rows['rising-calm']['evidence'], rows['rising-calm']['samples']), ('measured', 8))
        self.assertGreater(rows['rising-calm']['multiplier'], 1.0)
        self.assertLess(rows['falling-volatile']['multiplier'], 1.0)
        for name in ('flat-calm', 'unknown', 'ranging-volatile'):
            self.assertEqual((rows[name]['evidence'], rows[name]['samples']), ('none', 0))
            self.assertEqual(rows[name]['multiplier'], detail['global']['multiplier'])        # falls back to the persona-wide value
        self.assertEqual(detail['global']['samples'], 16)
        self.assertEqual((detail['persona_id'], detail['pack']['id'], detail['cutoff']), (persona, 'finance', iso(10_000).replace('Z', '.000000Z')))
        filtered = self.page(regime='falling-volatile', limit=100)
        row = next(item for item in filtered['personas'] if item['persona_id'] == persona)
        self.assertEqual((row['evidence'], row['samples']), ('measured', 8))
        other = next(item for item in self.page(regime='ranging-calm', limit=100)['personas'] if item['persona_id'] == persona)
        self.assertEqual((other['evidence'], other['samples'], other.get('basis')), ('none', 0, 'global'))
        for bad in (('finance', 'no-such-persona'), ('nope', persona), ('finance', '../x'), ('finance', ''), ('finance', 7)):
            with self.subTest(bad=bad), self.assertRaises((ValueError, LookupError)):
                outcomes.persona(*bad, credibility_path=self.cred)

    def test_historical_cutoffs_return_what_was_known_then(self):
        store = self.store('cred.db')
        self.seed(store, 4, self.ids[0], hit=lambda index: True)                               # accepted at minutes 70..73
        for minute, expected in ((69, 0), (70, 1), (72, 3), (73, 4), (500, 4)):
            page = outcomes.personas('finance', credibility_path=self.cred, cutoff=iso(minute), limit=100)
            row = next(item for item in page['personas'] if item['persona_id'] == self.ids[0])
            self.assertEqual(row['samples'], expected, minute)
        for bad in ('2999-01-01T00:00:00Z', '2025-03-01T00:00:00', 'yesterday', 5):
            with self.subTest(cutoff=bad), self.assertRaises(ValueError):
                outcomes.personas('finance', credibility_path=self.cred, cutoff=bad)

    def test_responses_expose_no_paths_sources_or_raw_outcome_payloads(self):
        store = self.store('cred.db')
        report = fake_report('leaks', {self.ids[0]: 'support'}, pack_sha=self.pack.sha256)
        resolution, rows = credibility.prepare_resolution(report, outcome(4242.5, source='secret-feed-label', evidence_sha256='ab' * 32), accepted_us=us(70))
        store.record_resolution(resolution, rows)
        ledger = LiveReplayLedger(self.root / 'led.db')
        self.addCleanup(ledger.close)
        page = json.dumps(outcomes.personas('finance', credibility_path=self.cred, cutoff=iso(1000), limit=100))
        detail = json.dumps(outcomes.persona('finance', self.ids[0], credibility_path=self.cred, cutoff=iso(1000)))
        for text in (page, detail):
            for secret in ('secret-feed-label', '4242.5', 'ab' * 32, str(self.root), 'cred.db', 'outcome_value', 'evidence_sha256', '/Users'):
                self.assertNotIn(secret, text)
        self.assertLess(len(page.encode()), 80_000)                                           # a full 100-row page stays small
        self.assertLess(len(detail.encode()), 4000)


class BoundaryBase(Isolated):
    """Fixtures for the daemon boundary, a real Unix-socket IPC server and the authenticated HTTP routes."""

    def setUp(self):
        super().setUp()
        from memory import db
        from utils import memory
        from core.swarm_packs import load_pack
        self.pack = load_pack('finance')
        self.ids = [agent.id for agent in self.pack.agents]
        self.cred, self.ledger = self.root / 'cred.db', self.root / 'live.db'
        self.resources.enter_context(patch.object(db, 'DB_PATH', self.root / 'chat.db'))
        memory.init_db()
        self.session, self.other = 'cred-session', 'cred-other'
        with db.write_connection() as connection:
            for name in (self.session, self.other):
                connection.execute('INSERT INTO sessions VALUES (?, ?, ?, ?)', (name, 'Fixture', memory._now(), memory._now()))
        self.private = 'incognito-' + str(uuid4())
        store = self.store('cred.db')
        report = fake_report('boundary', {self.ids[0]: 'support', self.ids[1]: 'oppose'}, pack_sha=self.pack.sha256)
        resolution, rows = credibility.prepare_resolution(report, outcome(), accepted_us=us(70))
        store.record_resolution(resolution, rows)
        self.clock = lambda: us(5000)                  # the diagnostics' "now" (tests move it; the browser test uses the real one)

    def ask(self, operation, session=None, **fields):
        return outcomes.handle_credibility(dict(operation=operation, session_id=session or self.session, **fields),
                                           credibility_path=self.cred, ledger_path=self.ledger, clock=self.clock)

    def serve(self):
        from utils import ipc
        path = self.root / 'd.sock'
        server = ipc.TextIpcServer(lambda _: 'ready', path, session_handler=lambda text, sid, **options: 'ok')
        server.start()
        self.resources.callback(server.stop)
        real = outcomes.handle_credibility
        self.resources.enter_context(patch.object(outcomes, 'handle_credibility', lambda payload: real(
            payload, credibility_path=self.cred, ledger_path=self.ledger, clock=lambda: self.clock())))
        exchange = ipc.exchange
        self.resources.enter_context(patch.object(ipc, 'exchange', side_effect=lambda raw: exchange(raw, path)))
        self.resources.enter_context(patch.object(ipc, 'SOCKET_PATH', path))
        return path

    def routes(self):
        from fastapi.testclient import TestClient
        from app import web_ui
        self.serve()
        self.http = self.resources.enter_context(TestClient(web_ui.app, base_url='http://127.0.0.1'))
        self.headers = {'X-Maximus-Token': web_ui.TOKEN}
        return web_ui


class BoundaryTests(BoundaryBase):
    """handle_credibility (the daemon boundary), a real Unix-socket IPC server, and the authenticated HTTP routes."""

    def test_the_daemon_boundary_validates_and_scopes_every_request(self):
        page = self.ask('credibility_personas', pack='finance', limit=2)
        self.assertEqual(len(page['personas']), 2)
        self.assertEqual(self.ask('credibility_persona', pack='finance', persona_id=self.ids[0])['global']['samples'], 1)
        with self.assertRaises(LookupError):
            self.ask('credibility_personas', 'no-such-session', pack='finance')
        with self.assertRaises(LookupError):
            self.ask('credibility_replay', replay_id='0' * 64)
        for fields in (dict(pack='nope'), dict(pack='finance', limit=1000), dict(pack='finance', extra=1), dict(), dict(pack='finance', regime='x'),
                       dict(pack='finance', cutoff='2999-01-01T00:00:00Z'), dict(pack='finance', offset='1')):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.ask('credibility_personas', **fields)
        for payload in ({'operation': 'credibility_everything', 'session_id': self.session}, {'operation': 'credibility_personas', 'session_id': 7},
                        {'operation': 'credibility_personas', 'session_id': ''}, {'operation': 'credibility_personas', 'session_id': 'x' * 129},
                        {'operation': 'credibility_personas', 'session_id': self.session, 'incognito': 'yes', 'pack': 'finance'}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                outcomes.handle_credibility(payload, credibility_path=self.cred, ledger_path=self.ledger)

    def test_incognito_is_answered_before_any_store_ledger_pack_or_sqlite_access(self):
        from core.swarm_packs import load_pack
        trap = AssertionError('Incognito must not touch a store, ledger, pack or database')
        with patch.object(CredibilityStore, 'open_readonly', side_effect=trap) as store, \
                patch.object(LiveReplayLedger, 'open_readonly', side_effect=trap) as ledger, \
                patch.object(outcomes, 'load_pack', side_effect=trap) as pack, \
                patch.object(sqlite3, 'connect', side_effect=trap) as connect:
            for operation, fields in (('credibility_personas', dict(pack='finance')),
                                      ('credibility_persona', dict(pack='finance', persona_id=self.ids[0])),
                                      ('credibility_replay', dict(replay_id='0' * 64))):
                for session, flag in ((self.private, {}), (self.session, dict(incognito=True)), (self.private, dict(incognito=True))):
                    with self.subTest(operation=operation, session=session, flag=flag):
                        answer = outcomes.handle_credibility(dict(operation=operation, session_id=session, **flag, **fields),
                                                             credibility_path=self.cred, ledger_path=self.ledger)
                        self.assertEqual(answer, {'private': True, 'state': 'private', 'personas': [], 'regimes': []})
        for mock in (store, ledger, pack, connect):
            mock.assert_not_called()

    def test_unix_socket_round_trip_maps_errors_to_safe_statuses(self):
        from utils import ipc
        path = self.serve()
        ask = lambda **payload: json.loads(ipc.exchange(json.dumps(payload).encode() + b'\n'))
        ok = ask(operation='credibility_personas', session_id=self.session, pack='finance', limit=3)
        self.assertEqual((ok['state'], len(ok['personas']), ok['evidence']), ('ok', 3, 'measured'))
        self.assertEqual(ask(operation='credibility_persona', session_id=self.session, pack='finance', persona_id=self.ids[1])['global']['samples'], 1)
        self.assertEqual(ask(operation='credibility_replay', session_id=self.session, replay_id='0' * 64)['status'], 404)
        self.assertEqual(ask(operation='credibility_personas', session_id='nobody', pack='finance')['status'], 404)
        self.assertEqual(ask(operation='credibility_personas', session_id=self.session, pack='finance', limit=999)['status'], 422)
        self.assertEqual(ask(operation='credibility_personas', session_id=self.session, pack='finance', extra=1)['status'], 422)
        self.assertEqual(ask(operation='credibility_personas', session_id=self.private, pack='finance')['private'], True)
        self.assertEqual(ask(operation='credibility_persona', session_id=self.session, pack='finance', persona_id='nobody')['status'], 404)
        failure = ask(operation='credibility_personas', session_id=self.session, pack='nope')
        self.assertEqual(failure['status'], 422)
        self.assertNotIn(str(self.root), json.dumps(failure))
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_http_routes_authenticate_validate_and_apply_session_rules(self):
        web_ui = self.routes()
        urls = [f'/api/credibility/personas?session_id={self.session}&pack=finance',
                f'/api/credibility/personas/{self.ids[0]}?session_id={self.session}&pack=finance',
                f'/api/credibility/replays/{"0" * 64}?session_id={self.session}']
        for url in urls:
            self.assertEqual(self.http.get(url).status_code, 403, url)                       # no token
            self.assertEqual(self.http.get(url, headers={'X-Maximus-Token': 'wrong'}).status_code, 403)
        page = self.http.get(urls[0] + '&limit=4&sort=multiplier_desc', headers=self.headers)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.headers['cache-control'], 'no-store')
        self.assertEqual([row['persona_id'] for row in page.json()['personas']][0], self.ids[0])
        self.assertEqual(self.http.get(urls[1], headers=self.headers).json()['regimes'][0]['regime'], 'unknown')
        self.assertEqual(self.http.get(urls[2], headers=self.headers).status_code, 404)
        self.assertEqual(self.http.get(urls[0].replace(self.session, 'nobody'), headers=self.headers).status_code, 404)
        invalid = ['&limit=101', '&limit=0', '&offset=-1', '&offset=257', '&sort=name', '&regime=sideways', '&cutoff=' + 'x' * 41,
                   '&pack=nope', '&limit=abc']
        for suffix in invalid:
            url = urls[0].replace('&pack=finance', '') + ('&pack=finance' if 'pack=' not in suffix else '') + suffix
            self.assertEqual(self.http.get(url, headers=self.headers).status_code, 422, suffix)
        for bad in ('..%2Fx', 'a' * 65, '%20', 'x%00y'):
            self.assertIn(self.http.get(f'/api/credibility/personas/{bad}?session_id={self.session}&pack=finance', headers=self.headers).status_code, (404, 422))
        self.assertEqual(self.http.get(f'/api/credibility/replays/{"G" * 64}?session_id={self.session}', headers=self.headers).status_code, 422)
        self.assertEqual(self.http.get(f'/api/credibility/replays/{"0" * 63}?session_id={self.session}', headers=self.headers).status_code, 422)
        self.assertEqual(self.http.get(urls[0].replace(self.session, 'x' * 129), headers=self.headers).status_code, 422)
        self.assertEqual(self.http.get(urls[1].replace(self.ids[0], 'no-such'), headers=self.headers).status_code, 404)
        self.assertEqual(self.http.get(urls[0].replace('pack=finance', ''), headers=self.headers).status_code, 422)
        self.assertIsNotNone(web_ui)

    def test_a_fresh_install_reads_empty_over_ipc_and_http_and_creates_nothing(self):
        self.cred, self.ledger = self.root / 'absent-cred.db', self.root / 'absent-live.db'          # nothing exists yet
        web_ui = self.routes()
        page = self.http.get(f'/api/credibility/personas?session_id={self.session}&pack=finance&limit=100', headers=self.headers)
        self.assertEqual(page.status_code, 200)
        body = page.json()
        self.assertEqual((body['state'], body['evidence'], body['eligible_samples'], body['total']), ('ok', 'none', 0, 256))
        self.assertTrue(all((row['evidence'], row['multiplier'], row['samples']) == ('none', 1.0, 0) for row in body['personas']))
        detail = self.http.get(f'/api/credibility/personas/{self.ids[0]}?session_id={self.session}&pack=finance', headers=self.headers)
        self.assertEqual((detail.status_code, detail.json()['global']['evidence']), (200, 'none'))
        self.assertEqual(self.http.get(f'/api/credibility/replays/{"1" * 64}?session_id={self.session}', headers=self.headers).status_code, 404)
        for name in ('absent-cred.db', 'absent-live.db'):
            self.assertFalse((self.root / name).exists(), name)
        self.assertIsNotNone(web_ui)

    def test_http_incognito_never_reaches_ipc_or_the_stores(self):
        web_ui = self.routes()
        trap = AssertionError('Incognito must not reach IPC')
        with patch.object(web_ui, '_job_exchange', side_effect=trap) as exchange, \
                patch.object(web_ui.memory, 'get_session', side_effect=trap):
            for url in (f'/api/credibility/personas?pack=finance&session_id={self.session}&incognito=true',
                        f'/api/credibility/personas?pack=finance&session_id={self.private}',
                        f'/api/credibility/personas/{self.ids[0]}?pack=finance&session_id={self.private}',
                        f'/api/credibility/replays/{"0" * 64}?session_id={self.private}&incognito=true'):
                answer = self.http.get(url, headers=self.headers)
                self.assertEqual((answer.status_code, answer.json()), (200, {'private': True, 'state': 'private', 'personas': [], 'regimes': []}), url)
            exchange.assert_not_called()

    def test_forecast_targets_are_rejected_on_chat_endpoints_and_accepted_on_jobs(self):
        web_ui = self.routes()
        forecast = dict(metric='price', comparison='above', threshold=100, evaluate_at='2999-01-01T00:00:00Z')
        trap = AssertionError('A chat message must not carry a forecast target')
        with patch.object(web_ui, 'send_session_command', side_effect=trap) as send:
            for url, body in (('/api/chat', dict(session_id=self.session, command='hello', forecast=forecast)),
                              (f'/api/sessions/{self.session}/messages', dict(command='hello', forecast=forecast))):
                self.assertEqual(self.http.post(url, json=body, headers=self.headers).status_code, 422, url)
            send.assert_not_called()
        captured = []
        with patch.object(web_ui, '_job_exchange', side_effect=lambda payload: captured.append(payload) or {'id': 'j', 'state': 'queued'}):
            body = dict(session_id=self.session, command='Forecast price using the finance pack', structured_data=[{'price': 1}],
                        forecast=forecast, execution_mode='background')
            self.assertEqual(self.http.post('/api/swarm/jobs', json=body, headers=self.headers).status_code, 202)
            self.assertEqual(captured[0]['forecast']['metric'], 'price')
            self.assertEqual(captured[0]['forecast']['window_seconds'], 3600)
            self.assertNotIn('unit', captured[0]['forecast'])
            for bad in (dict(forecast, extra=1), dict(forecast, comparison='about'), dict(forecast, window_seconds=-1), dict(forecast, regime='x'),
                        dict(forecast, counterfactual=True), dict(forecast, threshold='high')):
                self.assertEqual(self.http.post('/api/swarm/jobs', json=dict(body, forecast=bad), headers=self.headers).status_code, 422, bad)
            raw = self.http.post('/api/swarm/jobs', content=json.dumps(body).replace('100', 'NaN'),
                                 headers=dict(self.headers, **{'Content-Type': 'application/json'}))
            self.assertEqual(raw.status_code, 422)
            self.assertEqual(self.http.post('/api/swarm/jobs', json=dict(body, session_id=self.private), headers=self.headers).status_code, 422)
            self.assertEqual(self.http.post('/api/swarm/jobs', json=dict(body, incognito=True), headers=self.headers).status_code, 422)
        self.assertEqual(len(captured), 1)

    def test_watch_horizon_and_forecast_models_match_the_core_contract(self):
        import typing
        from app import web_ui
        regimes = typing.get_args(web_ui.RegimeName)
        self.assertEqual(regimes, REGIMES)
        self.assertEqual(typing.get_args(web_ui.ForecastInput.model_fields['comparison'].annotation), tuple(sorted(credibility.COMPARISONS, key=['above', 'at_or_above', 'below', 'at_or_below'].index)))
        from core import pipeline, watchlist
        self.assertEqual(outcomes.LEDGER_PATH, pipeline.LEDGER_PATH)
        self.assertEqual(credibility.CREDIBILITY_PATH, outcomes.CREDIBILITY_PATH)
        self.assertEqual((watchlist.HORIZON_MIN, watchlist.HORIZON_MAX), (60, 2_592_000))
        field = web_ui.WatchInput.model_fields['horizon_seconds']
        bounds = {name: getattr(item, name) for item in field.metadata for name in ('ge', 'le') if hasattr(item, name)}
        self.assertEqual(bounds, {'ge': 60, 'le': 2_592_000})


class AssetAndBundleTests(unittest.TestCase):
    def test_the_drawer_markup_script_and_self_test_asset_are_wired(self):
        html = (PROJECT_ROOT / 'ui' / 'templates' / 'chat.html').read_text()
        for name in ('reliability-drawer', 'reliability-pack', 'reliability-regime', 'reliability-sort', 'reliability-cutoff',
                     'reliability-personas', 'reliability-detail', 'reliability-replay', 'reliability-lookup', 'reliability-state'):
            self.assertEqual(html.count(f'id="{name}"'), 1, name)
        self.assertIn('<script src="/assets/reliability.js" defer></script>', html)
        self.assertIn('id="watch-horizon"', html)
        self.assertIn('"static/reliability.js"', (PROJECT_ROOT / 'app' / 'desktop.py').read_text())
        self.assertIn("'static/reliability.js'", (PROJECT_ROOT / 'tests' / 'check_e2e_deployed.py').read_text())

    def test_the_hud_script_never_renders_markup_or_persists_anything(self):
        source = (PROJECT_ROOT / 'ui' / 'static' / 'reliability.js').read_text()
        for forbidden in ('innerHTML', 'outerHTML', 'insertAdjacentHTML', 'document.write', 'eval(', 'new Function', 'localStorage',
                          'sessionStorage', 'indexedDB', 'XMLHttpRequest', 'WebSocket'):
            self.assertNotIn(forbidden, source, forbidden)
        self.assertIn("'X-Maximus-Token': token()", source)
        self.assertIn('AbortController', source)
        self.assertIn('maximus-mode', source)
        self.assertIn('maximus-session', source)
        self.assertNotIn('POST', source)                                                      # the drawer only reads
        self.assertNotIn("method:", source)

    def test_the_web_layer_serves_credibility_routes_without_the_daemon_only_core_package(self):
        program = (
            "import sys, importlib.abc\n"
            f"sys.path.insert(0, {str(PROJECT_ROOT)!r})\n"
            "class Block(importlib.abc.MetaPathFinder):\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        if name == 'core' or name.startswith('core.'):\n"
            "            raise ImportError('core is excluded from the desktop bundle')\n"
            "sys.meta_path.insert(0, Block())\n"
            "import app.web_ui as web, utils.ipc\n"
            "from fastapi.testclient import TestClient\n"
            "web.memory.get_session = lambda sid: {'session_id': sid}\n"
            "def down(raw): raise OSError('no daemon')\n"
            "utils.ipc.exchange = down\n"
            "client = TestClient(web.app, base_url='http://127.0.0.1')\n"
            "head = {'X-Maximus-Token': web.TOKEN}\n"
            "private = client.get('/api/credibility/personas?pack=finance&session_id=s&incognito=true', headers=head)\n"
            "assert (private.status_code, private.json()['private']) == (200, True), private.text\n"
            "unavailable = client.get('/api/credibility/personas?pack=finance&session_id=s', headers=head)\n"
            "assert unavailable.status_code == 503, unavailable.text\n"
            "assert client.get('/api/credibility/personas?pack=zzz&session_id=s', headers=head).status_code == 422\n"
            "assert not any(m == 'core' or m.startswith('core.') for m in sys.modules), 'core leaked'\n"
            "print('ok')\n")
        result = subprocess.run([sys.executable, '-I', '-c', program], cwd=PROJECT_ROOT, capture_output=True, text=True,
                                env=dict(os.environ, PYTHONPATH=str(PROJECT_ROOT), MAXIMUS_SILENT='1', MAXIMUS_TTS='0', MAXIMUS_DUCK='0'),
                                timeout=90)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, 'ok'), result.stderr[-800:])


class HudBrowserTests(BoundaryBase):
    """Headless Chrome against an isolated real server: FastAPI + Unix-socket daemon + real 256-persona traces in a temp
    ledger and a temp credibility store (the ballot worker is an injected fixture)."""

    def setUp(self):
        super().setUp()
        origin = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(hours=6)
        self.rig = Rig(self, origin=origin)
        self.resolved = self.rig.decide(0)
        self.rig.resolve(self.resolved['replay_id'], accepted=64)
        self.unresolved = self.rig.decide(10)
        self.unscorable = self.rig.decide(20, forecast=None)
        self.origin_text = self.rig.iso(30)           # after the decisions, before the 64-minute acceptance
        self.cred, self.ledger = self.rig.credibility, self.rig.ledger
        self.clock = outcomes._now_us                  # the page reads "now" like the installed daemon would
        from memory import db
        with db.write_connection() as connection:
            connection.execute('UPDATE sessions SET title=? WHERE session_id=?', ('Cred chat', self.session))

    def start_web(self):
        import socket
        import time
        import uvicorn
        from app import web_ui
        self.serve()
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
        deadline = time.monotonic() + 15
        while not server.started and time.monotonic() < deadline:
            time.sleep(.02)  # A bounded readiness wait for the socket only; the scenario is driven by DOM state.
        self.assertTrue(server.started)
        return f'http://127.0.0.1:{listener.getsockname()[1]}'

    def test_a_fixture_backed_regime_breakdown_renders_in_headless_chrome(self):
        node = os.environ.get('MAXIMUS_TEST_NODE') or shutil.which('node')
        if not node:
            bundled = Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node'
            node = str(bundled) if bundled.is_file() else None
        self.assertIsNotNone(node, 'The reliability HUD check requires Node and Playwright')
        base = self.start_web()
        shot = self.root / 'reliability-mobile.png'
        env = dict(os.environ, MAXIMUS_CRED_BASE=base, MAXIMUS_CRED_SESSION=self.session, MAXIMUS_CRED_RESOLVED=self.resolved['replay_id'],
                   MAXIMUS_CRED_UNRESOLVED=self.unresolved['replay_id'], MAXIMUS_CRED_UNSCORABLE=self.unscorable['replay_id'],
                   MAXIMUS_CRED_ORIGIN=self.origin_text, MAXIMUS_CRED_SHOT=str(shot), TMPDIR=str(self.root))
        if not env.get('NODE_PATH'):
            env['NODE_PATH'] = str(Path(node).resolve().parents[1] / 'node_modules')
        result = subprocess.run([node, str(PROJECT_ROOT / 'tests' / 'test_reliability_browser.js')], capture_output=True, text=True,
                                env=env, cwd=PROJECT_ROOT, timeout=170)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output[-3500:])
        self.assertIn('PASS reliability HUD', output)
        for mode in ('desktop', 'mobile'):
            picture = Path(str(shot).replace('mobile', mode))
            self.assertGreater(picture.stat().st_size, 1000)
            shutil.copyfile(picture, BUILD / f'reliability-hud-{mode}.png')   # kept (git-ignored) for review
        self.assertFalse(any(path.exists() and path.stat().st_mtime_ns != self.real_before[path][1] for path in REAL_STORES))


if __name__ == '__main__':
    unittest.main()
