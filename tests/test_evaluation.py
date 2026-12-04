"""Phase 26 held-out evaluation: synthetic fixtures only, all output inside Maximus temp dirs.

No network, audio or osascript. Replays use the existing sandboxed ReplayEngine.
"""

import contextlib
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import io
import json
import math
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
from types import MappingProxyType
import unittest
from unittest.mock import patch

from core import backtest, credibility, evaluation
from core.backtest import AgentSpec
from core.credibility import CredibilityStore
from core.evaluation import (apply_histogram_calibration, fit_conformal, fit_histogram_calibration,
                             load_dataset, majority_baseline, mean_baseline, persistence_baseline, reliability,
                             skill, split, summarize_classification, validate_windows)
from core.ingestion import PROJECT_ROOT, HistoricalRecord, project_path, timestamp
from utils import export

from tests import isolation


def setUpModule():
    isolation.module_setup('evaluation')


def tearDownModule():
    isolation.module_teardown('evaluation')


FIXTURES = PROJECT_ROOT / 'tests' / 'fixtures'
REGRESSION = FIXTURES / 'evaluation_synthetic_regression.csv'
CLASSIFICATION = FIXTURES / 'evaluation_synthetic_classification.json'
LIVE_LEDGER = project_path(credibility.CREDIBILITY_PATH)
REGRESSION_AGENTS = [AgentSpec('last', 1, .6), AgentSpec('mean', 4, .5), AgentSpec('trend', 3, .4)]
CLASSIFICATION_AGENTS = [AgentSpec('last', 1, .7), AgentSpec('majority', 5, .5), AgentSpec('majority', 12, .4)]
SILENT = dict(MAXIMUS_SILENT='1', MAXIMUS_TTS='0', MAXIMUS_DUCK='0')
START = datetime(2022, 3, 1, tzinfo=timezone.utc)


def records(count, *, lag=timedelta(days=1), step=timedelta(days=1), labeled=lambda index: True):
    result = []
    for index in range(count):
        now, now_us = timestamp((START + index * step).isoformat())
        outcome, outcome_us = timestamp((START + index * step + lag).isoformat())
        result.append(HistoricalRecord(now, now_us, MappingProxyType({'signal': float(index)}),
                                       float(index + 1) if labeled(index) else None, outcome, outcome_us))
    return tuple(result)


def _stat(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_size, info.st_mtime_ns


class Workspace:
    def setUp(self):
        super().setUp()
        root = PROJECT_ROOT / 'build' / 'evaluation-tests'
        root.mkdir(parents=True, exist_ok=True)
        backtest.REPORT_ROOT.mkdir(parents=True, exist_ok=True)
        work = tempfile.TemporaryDirectory(dir=root)
        reports = tempfile.TemporaryDirectory(prefix='test-', dir=backtest.REPORT_ROOT)
        self.addCleanup(work.cleanup)
        self.addCleanup(reports.cleanup)
        self.work, self.reports = Path(work.name), Path(reports.name)
        # Any accidental use of the default ledger would create this sentinel instead of the live one.
        self.sentinel = self.work / 'sentinel' / 'agent_credibility.db'
        for target in (backtest, credibility):
            ledger = patch.object(target, 'CREDIBILITY_PATH', self.sentinel)
            ledger.start()
            self.addCleanup(ledger.stop)

    def output(self, name):
        path = self.reports / name
        path.mkdir()
        return path


class ManifestTests(Workspace, unittest.TestCase):
    def test_version_tracks_exact_bytes(self):
        raw = REGRESSION.read_bytes()
        first, second, changed = self.work / 'a.csv', self.work / 'b.csv', self.work / 'c.csv'
        first.write_bytes(raw)
        second.write_bytes(raw)
        index = raw.index(b'101.732')
        changed.write_bytes(raw[:index] + b'101.733' + raw[index + 7:])
        options = dict(feature_columns=['signal', 'aux'], mode='regression')
        left, records_left = load_dataset(first, **options)
        right, _ = load_dataset(second, **options)
        other, _ = load_dataset(changed, **options)
        self.assertEqual(left, right)
        self.assertEqual(len(left.dataset_version), 16)
        self.assertNotEqual(left.dataset_version, other.dataset_version)
        self.assertNotEqual(left.sha256, other.sha256)
        self.assertEqual((left.rows, left.first_decision), (64, records_left[0].timestamp))
        self.assertNotEqual(left.dataset_version,
                            load_dataset(first, feature_columns=['signal'], mode='regression')[0].dataset_version)
        with self.assertRaises(ValueError):
            load_dataset(first, feature_columns=['signal'], mode='ranking')


class SplitTests(unittest.TestCase):
    def test_outcome_at_or_after_first_evaluation_decision_is_rejected(self):
        rows = records(60)
        with self.assertRaisesRegex(ValueError, 'strictly before'):
            validate_windows(rows[:30], rows[30:])  # Last calibration outcome equals the first decision.
        validate_windows(rows[:30], rows[31:])
        late = rows[:29] + (replace(rows[29], outcome_timestamp=rows[40].timestamp, outcome_us=rows[40].time_us),)
        with self.assertRaises(ValueError):
            validate_windows(late, rows[31:])

    def test_embargo_is_honoured(self):
        rows = records(60)
        with self.assertRaises(ValueError):
            validate_windows(rows[:30], rows[31:], embargo=timedelta(days=1))
        validate_windows(rows[:30], rows[32:], embargo=timedelta(days=1))
        fold, = split(rows, calibration_fraction=.5)
        self.assertEqual((len(fold.calibration), fold.purged, fold.evaluation[0]), (30, 1, rows[31]))
        fold, = split(rows, calibration_fraction=.5, embargo=timedelta(days=2))
        self.assertEqual((fold.purged, fold.evaluation[0]), (3, rows[33]))
        self.assertLess(fold.calibration[-1].outcome_us + 2 * 86400 * 10**6, fold.evaluation[0].time_us)
        for embargo in (timedelta(days=-1), 3600, timedelta(days=40)):
            with self.subTest(embargo=embargo), self.assertRaises(ValueError):
                split(rows, calibration_fraction=.5, embargo=embargo)

    def test_minimum_labeled_rows_and_chronological_order_without_shuffle(self):
        with self.assertRaisesRegex(ValueError, 'Calibration window has 15'):
            split(records(30), calibration_fraction=.5)
        with self.assertRaisesRegex(ValueError, 'Evaluation window has'):
            split(records(60, labeled=lambda index: index < 35), calibration_fraction=.5)
        for fraction in (0, 1, 1.5, float('nan'), '0.5'):
            with self.subTest(fraction=fraction), self.assertRaises(ValueError):
                split(records(60), calibration_fraction=fraction)
        ordered = records(60)
        shuffled = list(ordered)
        random.Random(3).shuffle(shuffled)
        fold, = split(shuffled, calibration_fraction=.5)
        joined = fold.calibration + fold.evaluation
        self.assertEqual(fold.calibration, ordered[:30])
        self.assertEqual(list(joined), sorted(joined, key=lambda row: row.time_us))
        self.assertEqual(split(shuffled, calibration_fraction=.5), split(ordered, calibration_fraction=.5))

    def test_walk_forward_folds_expand_without_leakage(self):
        rows = records(120)
        folds = split(rows, calibration_fraction=.4, folds=3, embargo=timedelta(hours=12))
        self.assertEqual([fold.index for fold in folds], [1, 2, 3])
        for previous, fold in zip(folds, folds[1:]):
            self.assertLess(len(previous.calibration), len(fold.calibration))
            self.assertEqual(fold.calibration[:len(previous.calibration)], previous.calibration)
            self.assertTrue({row.timestamp for row in previous.evaluation}
                            <= {row.timestamp for row in fold.calibration})
        for fold in folds:
            self.assertLess(max(row.outcome_us for row in fold.calibration) + 12 * 3600 * 10**6,
                            fold.evaluation[0].time_us)
            validate_windows(fold.calibration, fold.evaluation, embargo=timedelta(hours=12))
        for count in (0, 9, 2.0):
            with self.subTest(folds=count), self.assertRaises(ValueError):
                split(rows, calibration_fraction=.4, folds=count)


class CalibrationTests(unittest.TestCase):
    def test_histogram_binning_calibrates_well_and_over_confident_streams(self):
        rng = random.Random(26)
        stream = lambda n: [(p, rng.random() < p) for p in (rng.random() for _ in range(n))]
        fitted = fit_histogram_calibration(stream(20000))
        held_out = stream(20000)
        calibrated = [(apply_histogram_calibration(fitted, p), ok) for p, ok in held_out]
        self.assertLessEqual(reliability(calibrated)['ece'], .02)
        confident = lambda n: [(rng.uniform(.85, .99), rng.random() < .6) for _ in range(n)]
        fitted = fit_histogram_calibration(confident(5000))
        held_out = confident(5000)
        raw = reliability(held_out)
        after = reliability([(apply_histogram_calibration(fitted, p), ok) for p, ok in held_out])
        self.assertGreater(raw['ece'], .25)
        self.assertGreater(raw['ece'], after['ece'])
        self.assertLess(after['ece'], .03)
        self.assertGreaterEqual(raw['mce'], raw['ece'])

    def test_laplace_smoothing_and_empty_bin_fallback(self):
        fitted = fit_histogram_calibration([(.95, True), (.95, True), (.05, False)])
        self.assertEqual(fitted['bins'][9]['calibrated'], 3 / 4)
        self.assertEqual(fitted['bins'][0]['calibrated'], 1 / 3)
        self.assertEqual(fitted['fallback'], 3 / 5)
        self.assertEqual(apply_histogram_calibration(fitted, .5), 3 / 5)
        self.assertEqual(apply_histogram_calibration(fitted, 1.0), 3 / 4)
        for invalid in ([], [(1.5, True)], [(float('nan'), True)]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                fit_histogram_calibration(invalid)
        self.assertIsNone(reliability([])['ece'])

    def test_conformal_coverage_on_iid_residuals(self):
        rng = random.Random(7)
        fitted = fit_conformal(rng.gauss(0, 1) for _ in range(1000))
        held_out = [rng.gauss(0, 1) for _ in range(5000)]
        for level in fitted['levels']:
            coverage = sum(abs(value) <= level['radius'] for value in held_out) / len(held_out)
            with self.subTest(level=level['nominal']):
                self.assertLessEqual(abs(coverage - level['nominal']), .08)

    def test_conformal_rank_uses_exact_arithmetic_and_clamps(self):
        fitted = fit_conformal(range(1, 30))  # n = 29: ceil(30 * 0.9) = 27 exactly, not 28.
        self.assertEqual([level['rank'] for level in fitted['levels']], [15, 24, 27])
        self.assertEqual(fitted['levels'][2]['radius'], 27)
        clamped = fit_conformal([3, -1, 2])
        self.assertEqual([level['rank'] for level in clamped['levels']], [2, 3, 3])
        self.assertEqual(clamped['levels'][2]['radius'], 3)
        with self.assertRaises(ValueError):
            fit_conformal([])


class BaselineTests(unittest.TestCase):
    def test_zero_metric_baseline_yields_null_skill(self):
        self.assertIsNone(skill(.5, 0))
        self.assertIsNone(skill(None, 1))
        self.assertEqual(skill(1, 4), .75)
        rows = [dict(timestamp=str(index), actual='up', prediction='down', correct=False, raw_confidence=.6,
                     calibrated_confidence=.5, brier=2., persistence='up', majority='up') for index in range(3)]
        summary = summarize_classification(rows)
        self.assertEqual(summary['baselines']['majority']['brier_score'], 0)
        self.assertIsNone(summary['skill']['majority']['brier_skill'])
        self.assertEqual(summary['skill']['majority']['accuracy_difference'], -1)
        self.assertIn('"brier_skill":null', evaluation.canonical(summary))

    def test_baselines_never_use_labels_at_or_after_the_predicted_tick(self):
        rows = records(10, lag=timedelta(days=2))
        tick = rows[5].time_us  # Row 3's outcome lands exactly at this decision.
        self.assertEqual(rows[3].outcome_us, tick)
        self.assertEqual(persistence_baseline(rows, tick), rows[2].actual)
        self.assertEqual(persistence_baseline(rows, tick + 1), rows[3].actual)
        self.assertIsNone(persistence_baseline(rows, rows[1].time_us))
        self.assertEqual(mean_baseline(rows, tick), math.fsum(row.actual for row in rows[:3]) / 3)
        labels = [replace(rows[index], actual=label) for index, label in enumerate(['a', 'b', 'b', 'c', 'c', 'c'])]
        self.assertEqual(majority_baseline(labels, labels[5].time_us), 'b')  # Only a, b, b are known.
        self.assertEqual(majority_baseline(labels, labels[4].outcome_us), 'b')  # c at this instant is excluded.
        self.assertEqual(majority_baseline(labels, labels[4].outcome_us + 1), 'b')  # b/c tie → lexical.
        self.assertEqual(majority_baseline(labels, 10**18), 'c')


class EvaluationRunTests(Workspace, unittest.TestCase):
    def run_regression(self, output):
        return evaluation.evaluate(REGRESSION, feature_columns=['signal', 'aux'], mode='regression',
                                   agents=REGRESSION_AGENTS, seed=11, output_dir=output)

    def test_determinism_markdown_scope_and_point_in_time_baselines(self):
        first, second = self.run_regression(self.output('first')), self.run_regression(self.output('second'))
        self.assertEqual(first['report']['report_sha256'], second['report']['report_sha256'])
        for key in ('json_path', 'markdown_path'):
            self.assertEqual(Path(first[key]).read_bytes(), Path(second[key]).read_bytes())
        report = json.loads(Path(first['json_path']).read_text())
        self.assertEqual(report, first['report'])
        payload = {key: value for key, value in report.items() if key != 'report_sha256'}
        self.assertEqual(report['report_sha256'],
                         evaluation.hashlib.sha256(evaluation.canonical(payload).encode()).hexdigest())
        self.assertNotIn('timings', Path(first['json_path']).read_text())
        self.assertIn('timings_seconds', json.loads(Path(first['runtime_path']).read_text()))
        # Persistence is recomputed independently: latest label strictly before each tick.
        _, rows = load_dataset(REGRESSION, feature_columns=['signal', 'aux'], mode='regression')
        fold = report['folds'][0]
        for tick in fold['ticks']:
            now = timestamp(tick['timestamp'])[1]
            known = [row for row in rows if row.outcome_us < now]
            self.assertEqual(tick['persistence'], max(known, key=lambda row: row.outcome_us).actual)
        self.assertLess(timestamp(fold['calibration']['last_outcome'])[1],
                        timestamp(fold['evaluation']['first_decision'])[1])
        self.assertEqual(fold['credibility_as_of'], fold['evaluation']['first_decision'])
        self.assertEqual(len(report['aggregate']['metrics']['conformal']), 3)
        markdown = Path(first['markdown_path']).read_text()
        self.assertIn(report['dataset']['dataset_version'], markdown)
        self.assertIn('applies only to this dataset version', markdown)
        self.assertIn('Synthetic fixtures do not establish real-world accuracy', markdown)
        for claim in ('is calibrated', 'are calibrated', 'empirically calibrated', 'generally calibrated',
                      'guaranteed', 'real-world accuracy is'):
            self.assertNotIn(claim, markdown.lower())

    def test_classification_calibration_uses_isolated_frozen_credibility(self):
        opened = []
        original = CredibilityStore.__init__

        def spy(store, path=credibility.CREDIBILITY_PATH):
            opened.append(project_path(path))
            original(store, path)
        live_before = _stat(LIVE_LEDGER)
        live_calls = []   # Phase 29: held-out evaluation must never read or promote live resolved evidence.

        def sentinel(name):
            def refuse(*args, **kwargs):
                live_calls.append(name)
                raise AssertionError('evaluation touched live resolved evidence: ' + name)
            return refuse
        with patch.object(CredibilityStore, '__init__', spy), \
                patch.object(credibility._Reader, 'live_rows', sentinel('live_rows')), \
                patch.object(credibility._Reader, 'live_table', sentinel('live_table')), \
                patch.object(credibility._Reader, 'live_multipliers', sentinel('live_multipliers')), \
                patch.object(CredibilityStore, 'record_resolution', sentinel('record_resolution')):
            result = evaluation.evaluate(CLASSIFICATION, feature_columns=['regime', 'volume'], mode='classification',
                                         agents=CLASSIFICATION_AGENTS, output_dir=self.output('classification'))
        self.assertEqual(live_calls, [])
        self.assertEqual(len(opened), 2)  # One calibration and one evaluation replay.
        self.assertEqual(opened[0], opened[1])
        work = opened[0].parent
        self.assertTrue(work.name.startswith('.evaluation-'))
        self.assertEqual(work.parent, project_path(backtest.REPORT_ROOT))
        self.assertFalse(work.exists())
        self.assertNotIn(LIVE_LEDGER, opened)
        self.assertFalse(self.sentinel.exists())
        self.assertFalse(self.sentinel.parent.exists())
        self.assertEqual(_stat(LIVE_LEDGER), live_before)
        report = result['report']
        fold = report['folds'][0]
        self.assertEqual(fold['credibility_as_of'], fold['evaluation']['first_decision'])
        self.assertNotEqual(fold['credibility_weights']['mean'], .5)  # Calibration evidence was used.
        metrics = report['aggregate']['metrics']
        for key in ('accuracy', 'brier_score', 'brier_top_label_raw', 'brier_top_label_calibrated',
                    'ece_raw', 'ece_calibrated', 'mce_raw', 'mce_calibrated'):
            self.assertIsInstance(metrics[key], float, key)
        self.assertEqual(len(metrics['reliability_raw']), 10)
        self.assertEqual(sum(row['count'] for row in metrics['reliability_raw']), metrics['scored_ticks'])
        self.assertEqual(set(report['aggregate']['skill']), {'persistence', 'majority'})
        calibration_map = fold['calibration_map']
        for tick in fold['ticks']:
            self.assertEqual(tick['calibrated_confidence'],
                             apply_histogram_calibration(calibration_map, tick['raw_confidence']))
        # The executive export renders the same report with escaping and no external assets.
        export.EXPORT_ROOT.mkdir(parents=True, exist_ok=True)
        exports = tempfile.TemporaryDirectory(prefix='test-', dir=export.EXPORT_ROOT)
        self.addCleanup(exports.cleanup)
        paths = export.export_report(result['json_path'], title='Evaluation <b>review</b>', output_dir=exports.name)
        html = Path(paths['html_path']).read_text()
        self.assertIn(report['dataset']['dataset_version'], html)
        self.assertIn('Reliability after frozen calibration', html)
        self.assertIn('&lt;b&gt;review&lt;/b&gt;', html)
        self.assertNotIn('<script', html)
        self.assertIn('Baseline skill', Path(paths['md_path']).read_text())

    def test_reports_cannot_be_written_into_tracked_project_directories(self):
        for target in (PROJECT_ROOT / 'core', PROJECT_ROOT / 'tests' / 'fixtures'):
            with self.subTest(target=target), self.assertRaises(ValueError):
                evaluation._output_root(target)
        self.assertEqual(evaluation._output_root(self.reports), self.reports.resolve())


class CommandLineTests(Workspace, unittest.TestCase):
    def cli(self, *arguments):
        stderr, stdout = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(stdout):
            try:
                code = evaluation.main(list(arguments))
            except SystemExit as exit:
                code = exit.code
        return code, stdout.getvalue(), stderr.getvalue()

    def test_validation_failures_exit_non_zero_with_one_line(self):
        short = self.work / 'short.csv'
        short.write_text(''.join(REGRESSION.read_text().splitlines(keepends=True)[:26]))
        cases = [
            ('--dataset', str(REGRESSION), '--features', 'missing', '--mode', 'regression'),
            ('--dataset', str(REGRESSION), '--features', 'signal', '--mode', 'ranking'),
            ('--dataset', str(short), '--features', 'signal', '--mode', 'regression'),
            ('--dataset', str(REGRESSION), '--features', 'signal', '--mode', 'classification'),
            ('--dataset', str(REGRESSION), '--features', 'signal', '--mode', 'regression', '--folds', '9'),
            ('--dataset', str(REGRESSION), '--features', 'signal', '--mode', 'regression', '--embargo-hours', '-1'),
            ('--dataset', '/etc/hosts', '--features', 'signal', '--mode', 'regression'),
        ]
        before = sorted(os.listdir(backtest.REPORT_ROOT))
        for arguments in cases:
            with self.subTest(arguments=arguments):
                code, stdout, stderr = self.cli(*arguments, '--output-dir', str(self.reports))
                self.assertNotEqual(code, 0)
                self.assertEqual(stdout, '')
                self.assertEqual(stderr.count('\n'), 1)
                self.assertTrue(stderr.startswith('evaluation: error: '))
        self.assertEqual(sorted(os.listdir(backtest.REPORT_ROOT)), before)
        self.assertEqual(list(self.reports.iterdir()), [])
        self.assertFalse(self.sentinel.exists())


class FullSwarmCommandLineTests(unittest.TestCase):
    """One real 256-agent CLI evaluation in a child process; peak RSS is read with getrusage."""

    @classmethod
    def setUpClass(cls):
        backtest.REPORT_ROOT.mkdir(parents=True, exist_ok=True)
        root = PROJECT_ROOT / 'build' / 'evaluation-tests'
        root.mkdir(parents=True, exist_ok=True)
        cls._work = tempfile.TemporaryDirectory(dir=root)
        cls._reports = tempfile.TemporaryDirectory(prefix='test-', dir=backtest.REPORT_ROOT)
        cls.output = Path(cls._reports.name)
        usage = Path(cls._work.name) / 'usage.json'
        cls.before = sorted(name for name in os.listdir(backtest.REPORT_ROOT) if name != cls.output.name)
        cls.live_before = _stat(LIVE_LEDGER)
        wrapper = ('import json, resource, runpy, sys\n'
                   'usage_path = sys.argv.pop(1)\n'
                   'status = 0\n'
                   'try:\n'
                   '    runpy.run_module("core.evaluation", run_name="__main__", alter_sys=True)\n'
                   'except SystemExit as exit:\n'
                   '    status = exit.code or 0\n'
                   'scale = 1 if sys.platform == "darwin" else 1024\n'
                   'with open(usage_path, "w") as stream:\n'
                   '    json.dump({"self": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale,\n'
                   '               "children": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * scale}, stream)\n'
                   'sys.exit(status)\n')
        cls.process = subprocess.run(
            [sys.executable, '-c', wrapper, str(usage), '--dataset', 'tests/fixtures/evaluation_synthetic_regression.csv',
             '--features', 'signal,aux', '--mode', 'regression', '--seed', '0', '--output-dir', str(cls.output)],
            cwd=PROJECT_ROOT, env=isolation.child_environment(isolation.module_root('evaluation'), dict(os.environ, **SILENT)),
            capture_output=True, text=True, timeout=600)
        cls.usage = json.loads(usage.read_text()) if usage.exists() else None
        cls.after = sorted(name for name in os.listdir(backtest.REPORT_ROOT) if name != cls.output.name)

    @classmethod
    def tearDownClass(cls):
        cls._reports.cleanup()
        cls._work.cleanup()

    def test_valid_cli_run_writes_only_json_and_markdown_into_output_dir(self):
        self.assertEqual(self.process.returncode, 0, self.process.stderr)
        self.assertEqual(self.process.stderr, '')
        summary = json.loads(self.process.stdout)
        target, = self.output.iterdir()
        self.assertEqual(target.name, 'evaluation-' + summary['report_sha256'])
        self.assertEqual(sorted(path.name for path in target.iterdir()), ['report.json', 'report.md', 'runtime.json'])
        self.assertTrue(all(path.suffix in ('.json', '.md') and path.stat().st_mode & 0o077 == 0
                            for path in target.iterdir()))
        report = json.loads((target / 'report.json').read_text())
        self.assertEqual(report['parameters']['agent_count'], 256)
        self.assertEqual(report['dataset']['dataset_version'], summary['dataset_version'])
        self.assertEqual(self.before, self.after)  # Disposable replay workspaces were removed.
        self.assertEqual(_stat(LIVE_LEDGER), self.live_before)

    def test_256_agent_evaluation_peak_rss_under_512_mib(self):
        self.assertEqual(self.process.returncode, 0, self.process.stderr)
        self.assertIsNotNone(self.usage)
        limit = 512 * 1024 * 1024
        self.assertLess(self.usage['self'], limit)
        self.assertLess(self.usage['children'], limit)


if __name__ == '__main__':
    unittest.main()
