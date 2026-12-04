"""Phase 27: real-dataset benchmark CLI, evaluation report API and HUD reliability drawer.

Synthetic fixtures only; every report, input copy and ledger lives in temporary
directories. No network, audio, osascript or live credibility ledger.
"""

import contextlib
import csv
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

from fastapi.testclient import TestClient

from app import web_ui
from core import backtest, credibility, evaluation, outcomes
from core.backtest import AgentSpec
from core.credibility import CredibilityStore
from core.ingestion import PROJECT_ROOT, project_path
from utils import evaluation_reports, processes

sys.path.insert(0, str(PROJECT_ROOT / 'scripts'))
import run_real_benchmark as benchmark  # noqa: E402

from tests import isolation


def setUpModule():
    isolation.module_setup('realbench')


def tearDownModule():
    isolation.module_teardown('realbench')


SCRIPT = PROJECT_ROOT / 'scripts' / 'run_real_benchmark.py'
REGRESSION = PROJECT_ROOT / 'tests' / 'fixtures' / 'evaluation_synthetic_regression.csv'
CLASSIFICATION = PROJECT_ROOT / 'tests' / 'fixtures' / 'evaluation_synthetic_classification.json'
LIVE_LEDGER = project_path(credibility.CREDIBILITY_PATH)
USER_DATA = [PROJECT_ROOT / 'data' / name for name in
             ('maximus_memory.db', 'memory_bank.db', 'graph_memory.db', 'agent_credibility.db')]
SILENT = dict(MAXIMUS_SILENT='1', MAXIMUS_TTS='0', MAXIMUS_DUCK='0')
DISCLAIMER = ('These results apply only to the historical dataset and evaluation window shown. '
              'They do not establish reliability on other datasets or future outcomes.')


def _stat(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_size, info.st_mtime_ns


def _user_state():
    return {str(path): _stat(path) for path in USER_DATA}


def _rows(count=64):
    with REGRESSION.open(newline='') as stream:
        return list(csv.DictReader(stream))[:count]


def _write_csv(path, rows, fields=('timestamp', 'signal', 'aux', 'actual', 'outcome_timestamp')):
    with path.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(fields), lineterminator='\n', extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)
    return path


def _json_rows(rows):
    return [{'timestamp': row['timestamp'], 'signal': float(row['signal']), 'aux': float(row['aux']),
             'actual': float(row['actual']), 'outcome_timestamp': row['outcome_timestamp']} for row in rows]


class Sandbox:
    """Project-local temp roots (the evaluator only reads project paths) plus a patched ledger."""

    def setUp(self):
        super().setUp()
        work_root = PROJECT_ROOT / 'build' / 'benchmark-tests'
        work_root.mkdir(parents=True, exist_ok=True)
        backtest.REPORT_ROOT.mkdir(parents=True, exist_ok=True)
        work = tempfile.TemporaryDirectory(dir=work_root)
        reports = tempfile.TemporaryDirectory(prefix='test-', dir=backtest.REPORT_ROOT)
        self.addCleanup(work.cleanup)
        self.addCleanup(reports.cleanup)
        self.work, self.reports = Path(work.name), Path(reports.name)
        self.sentinel = self.work / 'sentinel' / 'agent_credibility.db'
        for target in (backtest, credibility):
            ledger = patch.object(target, 'CREDIBILITY_PATH', self.sentinel)
            ledger.start()
            self.addCleanup(ledger.stop)

    def cli(self, *arguments):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                code = benchmark.main(list(arguments))
            except SystemExit as exit:
                code = exit.code
        return code, stdout.getvalue(), stderr.getvalue()


class InputValidationTests(Sandbox, unittest.TestCase):
    def assert_rejected(self, dataset, *extra, task='regression', features='signal,aux', code=2):
        before = sorted(os.listdir(backtest.REPORT_ROOT))
        inputs = PROJECT_ROOT / 'build' / 'benchmark-inputs'
        staged = sorted(os.listdir(inputs)) if inputs.exists() else []
        with patch.object(evaluation, 'evaluate', side_effect=AssertionError('evaluation must not start')) as run, \
                patch.object(CredibilityStore, '__init__', side_effect=AssertionError('no ledger may open')):
            result, stdout, stderr = self.cli(str(dataset), '--pack', 'finance', '--task', task, '--seed', '7',
                                             '--features', features, '--output-dir', str(self.reports), *extra)
        run.assert_not_called()
        self.assertEqual(result, code, stderr)
        self.assertEqual(stdout, '')
        self.assertEqual(stderr.count('\n'), 1, stderr)
        self.assertTrue(stderr.startswith('benchmark: '), stderr)
        self.assertEqual(sorted(os.listdir(backtest.REPORT_ROOT)), before)
        self.assertEqual(list(self.reports.iterdir()), [])
        self.assertEqual(sorted(os.listdir(inputs)) if inputs.exists() else [], staged)
        self.assertFalse(self.sentinel.exists())
        return stderr

    def test_malformed_files_and_missing_columns(self):
        bad_json = self.work / 'bad.json'
        bad_json.write_text('[{"timestamp": "2021-01-01T00:00:00Z",')
        self.assert_rejected(bad_json)
        duplicate_header = self.work / 'dup.csv'
        duplicate_header.write_text('timestamp,timestamp,signal,actual,outcome_timestamp\n')
        self.assert_rejected(duplicate_header, features='signal')
        missing = _write_csv(self.work / 'missing.csv', _rows(), ('timestamp', 'signal', 'actual'))
        self.assertIn('every row needs: timestamp, signal, actual, outcome_timestamp',
                      self.assert_rejected(missing, features='signal'))
        self.assert_rejected(self.work / 'absent.csv')
        text = self.work / 'data.txt'
        text.write_text('x')
        self.assert_rejected(text)
        self.assert_rejected(self.work)  # A directory is not a regular dataset file.
        fifo = self.work / 'pipe.csv'
        os.mkfifo(fifo)
        self.assert_rejected(fifo)

    def test_timestamps_order_and_outcome_availability(self):
        rows = _rows()
        cases = {
            'naive': [dict(rows[0], timestamp='2021-01-04T00:00:00')] + rows[1:],
            'garbage': [dict(rows[0], timestamp='yesterday')] + rows[1:],
            'missing_outcome_time': [dict(rows[0], outcome_timestamp='')] + rows[1:],
            'unordered': [rows[1], rows[0]] + rows[2:],
            'duplicate': [rows[0], dict(rows[1], timestamp=rows[0]['timestamp'])] + rows[2:],
            'same_instant_other_zone': [rows[0], dict(rows[1], timestamp='2021-01-04T05:30:00+05:30')] + rows[2:],
            'outcome_equal': [dict(rows[0], outcome_timestamp=rows[0]['timestamp'])] + rows[1:],
            'outcome_before': [dict(rows[0], outcome_timestamp='2021-01-03T00:00:00Z')] + rows[1:],
        }
        for name, data in cases.items():
            with self.subTest(case=name):
                message = self.assert_rejected(_write_csv(self.work / f'{name}.csv', data))
                if name in ('unordered', 'duplicate', 'same_instant_other_zone'):
                    self.assertIn('not strictly later than the previous row', message)
                if name.startswith('outcome'):
                    self.assertIn('strictly after', message)
        unordered = self.work / 'unordered.json'
        unordered.write_text(json.dumps(list(reversed(_json_rows(rows)))))
        self.assert_rejected(unordered)

    def test_task_values_and_split_capacity(self):
        rows = _rows()
        self.assert_rejected(_write_csv(self.work / 'text.csv', [dict(rows[0], actual='"high"')] + rows[1:]))
        self.assertIn('Insufficient rows', self.assert_rejected(_write_csv(self.work / 'short.csv', rows[:30])))
        self.assertIn('Insufficient rows', self.assert_rejected(
            _write_csv(self.work / 'folds.csv', rows), '--folds', '3'))
        self.assert_rejected(_write_csv(self.work / 'embargo.csv', rows), '--embargo-hours', str(24 * 20))
        self.assert_rejected(_write_csv(self.work / 'negative.csv', rows), '--embargo-hours', '-1')
        self.assert_rejected(REGRESSION, task='classification')
        # Boundary equality: outcome exactly at the first evaluation decision is purged, never used.
        plan = benchmark.validate(REGRESSION.read_bytes(), '.csv', features=['signal', 'aux'], task='regression',
                                  signal=None, seed=0, pack='finance', calibration_fraction=.6, embargo_hours=0,
                                  folds=1, columns=dict(timestamp_column='timestamp', outcome_column='actual',
                                  outcome_timestamp_column='outcome_timestamp'), output_dir=None)[1]
        fold, = plan
        self.assertEqual(fold.purged, 1)
        self.assertLess(max(row.outcome_us for row in fold.calibration), fold.evaluation[0].time_us)

    def test_pack_task_seed_and_output_arguments(self):
        for extra in (('--pack', 'retail'), ('--task', 'ranking'), ('--seed', 'abc'), ('--seed', '-1'),
                      ('--seed', str(2**63))):
            arguments = dict(zip(extra[::2], extra[1::2]))
            options = {'--pack': 'finance', '--task': 'regression', '--seed': '1', **arguments}
            with self.subTest(extra=extra), patch.object(evaluation, 'evaluate') as run:
                code, stdout, stderr = self.cli(str(REGRESSION), '--features', 'signal,aux', '--output-dir',
                                                str(self.reports), *[item for pair in options.items() for item in pair])
                run.assert_not_called()
                self.assertEqual(code, 2)
                self.assertEqual(stderr.count('\n'), 1)
        with patch.object(evaluation, 'evaluate') as run:
            code, _, stderr = self.cli(str(REGRESSION), '--pack', 'finance', '--task', 'regression', '--seed', '1',
                                       '--features', 'signal', '--output-dir', str(PROJECT_ROOT / 'core'))
        run.assert_not_called()
        self.assertEqual(code, 2)
        code, _, stderr = self.cli('--pack', 'finance')
        self.assertEqual(code, 2)
        self.assertEqual(stderr.count('\n'), 1)

    def test_failed_evaluation_exits_one_without_reports(self):
        before = sorted(os.listdir(backtest.REPORT_ROOT))
        with patch.object(evaluation, 'evaluate',
                          side_effect=backtest.ReplayExecutionError('A replay worker failed; no accuracy report was published')):
            code, stdout, stderr = self.cli(str(REGRESSION), '--pack', 'defense', '--task', 'regression', '--seed', '3',
                                            '--features', 'signal,aux', '--output-dir', str(self.reports))
        self.assertEqual((code, stdout), (1, ''))
        self.assertEqual(stderr, 'benchmark: evaluation failed: A replay worker failed; no accuracy report was published\n')
        self.assertEqual(sorted(os.listdir(backtest.REPORT_ROOT)), before)
        self.assertEqual(list(self.reports.iterdir()), [])


class PublicationTests(Sandbox, unittest.TestCase):
    AGENTS = [AgentSpec('last', 1, .6), AgentSpec('mean', 4, .5), AgentSpec('trend', 3, .4)]

    def run_small(self, output):
        return evaluation.evaluate(REGRESSION, feature_columns=['signal', 'aux'], mode='regression',
                                   agents=self.AGENTS, seed=4, output_dir=output)

    def test_interrupted_publication_exposes_no_partial_report(self):
        original = Path.rename

        def interrupted(path, target):
            if Path(target).name.startswith('evaluation-'):
                raise OSError('simulated interruption')
            return original(path, target)
        with patch.object(Path, 'rename', interrupted), self.assertRaises(OSError):
            self.run_small(self.reports)
        self.assertEqual(list(self.reports.iterdir()), [])
        self.assertEqual(evaluation_reports.list_reports(self.reports), [])

    def test_identical_concurrent_publication_converges_without_overwrite(self):
        result = self.run_small(self.reports)
        target = Path(result['json_path']).parent
        runtime = (target / 'runtime.json').read_bytes()
        files = {name: (target / name).read_text() for name in ('report.json', 'report.md')}
        files['runtime.json'] = '{"other":"run"}\n'
        # A concurrent identical run that loses the rename race verifies instead of overwriting.
        original = Path.rename

        def racing(path, destination):
            if Path(destination) == target:
                raise FileExistsError(66, 'Directory not empty')
            return original(path, destination)
        with patch.object(Path, 'rename', racing):
            same = backtest.publish_report_directory(self.reports, target.name, files, prefix='.evaluation-publish-')
        self.assertEqual(same, target)
        self.assertEqual((target / 'runtime.json').read_bytes(), runtime)
        files['report.md'] = 'different'
        with self.assertRaises(ValueError):
            backtest.publish_report_directory(self.reports, target.name, files, prefix='.evaluation-publish-')
        self.assertEqual([path.name for path in self.reports.iterdir()], [target.name])


class FullBenchmarkTests(unittest.TestCase):
    """Real 256-persona runs through scripts/run_real_benchmark.py and core/evaluation.py."""

    @classmethod
    def setUpClass(cls):
        backtest.REPORT_ROOT.mkdir(parents=True, exist_ok=True)
        cls._reports = tempfile.TemporaryDirectory(prefix='test-', dir=backtest.REPORT_ROOT)
        cls._outside = tempfile.TemporaryDirectory()  # A working directory outside the repository.
        root = Path(cls._reports.name)
        cls.first, cls.second, cls.json_out = root / 'first', root / 'second', root / 'json'
        for path in (cls.first, cls.second, cls.json_out):
            path.mkdir()
        cls.user_before = _user_state()
        cls.inputs_before = sorted(os.listdir(PROJECT_ROOT / 'build' / 'benchmark-inputs')) \
            if (PROJECT_ROOT / 'build' / 'benchmark-inputs').exists() else []
        cls.json_input = Path(cls._outside.name) / 'synthetic_regression.json'
        cls.json_input.write_text(json.dumps(_json_rows(_rows(44)), indent=1))
        arguments = ['--pack', 'finance', '--task', 'regression', '--seed', '7', '--features', 'signal,aux']
        # Run 1 in-process from the outside directory with spies on ledgers and SQLite.
        cls.ledgers, cls.connections = [], []
        original_store, original_connect = CredibilityStore.__init__, sqlite3.connect

        def store(instance, path=credibility.CREDIBILITY_PATH):
            cls.ledgers.append(project_path(path))
            original_store(instance, path)

        def connect(database, *args, **kwargs):
            cls.connections.append(str(database))
            return original_connect(database, *args, **kwargs)
        previous = os.getcwd()
        stdout, stderr = io.StringIO(), io.StringIO()
        cls.live_calls = []   # Phase 29: a benchmark must never read or write live resolved evidence.

        def sentinel(name):
            def refuse(*args, **kwargs):
                cls.live_calls.append(name)
                raise AssertionError('benchmark touched live resolved evidence: ' + name)
            return refuse
        sentinels = [patch.object(credibility._Reader, name, sentinel(name)) for name in ('live_rows', 'live_table', 'live_multipliers')]
        sentinels += [patch.object(CredibilityStore, 'record_resolution', sentinel('record_resolution')),
                      patch.object(outcomes, 'resolve_outcome', sentinel('resolve_outcome'))]
        try:
            os.chdir(cls._outside.name)
            with contextlib.ExitStack() as guards:
                for guard in sentinels:
                    guards.enter_context(guard)
                guards.enter_context(patch.object(CredibilityStore, '__init__', store))
                guards.enter_context(patch.object(sqlite3, 'connect', connect))
                guards.enter_context(patch('utils.memory.init_db', side_effect=AssertionError('user memory must not initialise')))
                guards.enter_context(contextlib.redirect_stdout(stdout))
                guards.enter_context(contextlib.redirect_stderr(stderr))
                cls.first_code = benchmark.main([str(REGRESSION), *arguments, '--output-dir', str(cls.first)])
        finally:
            os.chdir(previous)
        cls.first_stdout, cls.first_stderr = stdout.getvalue(), stderr.getvalue()
        # Run 2 as a child process from the same outside directory: same input and seed.
        environment = isolation.child_environment(isolation.module_root('realbench'), dict(os.environ, **SILENT))
        cls.second_run = subprocess.run([sys.executable, str(SCRIPT), str(REGRESSION), *arguments,
                                         '--output-dir', str(cls.second)], cwd=cls._outside.name, env=environment,
                                        capture_output=True, text=True, timeout=600)
        # Run 3: JSON input that lives outside the repository, relative path from that directory.
        cls.json_run = subprocess.run([sys.executable, str(SCRIPT), cls.json_input.name, '--pack', 'supply_chain',
                                       '--task', 'regression', '--seed', '11', '--features', 'signal',
                                       '--calibration-fraction', '0.5', '--output-dir', str(cls.json_out)],
                                      cwd=cls._outside.name, env=environment, capture_output=True, text=True, timeout=600)
        cls.user_after = _user_state()

    @classmethod
    def tearDownClass(cls):
        cls._reports.cleanup()
        cls._outside.cleanup()

    def published(self, root):
        target, = root.iterdir()
        return target, json.loads((target / 'report.json').read_text())

    def test_256_persona_runs_are_deterministic_from_outside_the_repository(self):
        self.assertEqual(self.first_code, 0, self.first_stderr)
        self.assertEqual(self.second_run.returncode, 0, self.second_run.stderr)
        self.assertEqual((self.first_stderr, self.second_run.stderr), ('', ''))
        first_dir, first = self.published(self.first)
        second_dir, second = self.published(self.second)
        self.assertEqual(first['report_sha256'], second['report_sha256'])
        for name in ('report.json', 'report.md'):
            self.assertEqual((first_dir / name).read_bytes(), (second_dir / name).read_bytes())
        self.assertEqual(sorted(path.name for path in first_dir.iterdir()), ['report.json', 'report.md', 'runtime.json'])
        runtime = json.loads((first_dir / 'runtime.json').read_text())
        self.assertEqual(runtime['source'], str(REGRESSION))
        self.assertIn('timings_seconds', runtime)
        self.assertNotIn(str(PROJECT_ROOT), (first_dir / 'report.json').read_text())
        parameters = first['parameters']
        self.assertEqual((parameters['agent_count'], parameters['pack']['id'], parameters['seed']), (256, 'finance', 7))
        self.assertEqual(first['dataset']['sha256'], evaluation.hashlib.sha256(REGRESSION.read_bytes()).hexdigest())
        for output in (self.first_stdout, self.second_run.stdout):
            self.assertIn('pack finance (256 personas)  task regression  seed 7', output)
            self.assertIn('report_id ' + first['report_sha256'], output)
            self.assertIn('dataset_version ' + first['dataset']['dataset_version'], output)
            self.assertIn('skill vs persistence: mae_skill=', output)
        self.assertEqual(evaluation_reports.list_reports(self.first)[0]['report_id'], first['report_sha256'])

    def test_json_input_outside_the_repository(self):
        self.assertEqual(self.json_run.returncode, 0, self.json_run.stderr)
        target, report = self.published(self.json_out)
        self.assertEqual(report['parameters']['pack']['id'], 'supply_chain')
        self.assertEqual(report['parameters']['agent_count'], 256)
        self.assertEqual(report['dataset']['rows'], 44)
        self.assertEqual(json.loads((target / 'runtime.json').read_text())['source'], str(self.json_input.resolve()))

    def test_isolated_ledgers_and_no_user_memory_access(self):
        self.assertEqual(self.first_code, 0, self.first_stderr)
        self.assertEqual(len(self.ledgers), 2)  # Calibration and evaluation replays of one fold.
        for ledger in self.ledgers:
            self.assertTrue(ledger.parent.name.startswith('.evaluation-'))
            self.assertFalse(ledger.parent.exists())
        self.assertNotIn(LIVE_LEDGER, self.ledgers)
        self.assertEqual(self.live_calls, [], 'a benchmark never reads or writes live resolved evidence')
        for database in self.connections:
            self.assertTrue(database == ':memory:' or database in map(str, self.ledgers), database)
        self.assertEqual(self.user_before, self.user_after)
        inputs = PROJECT_ROOT / 'build' / 'benchmark-inputs'
        self.assertEqual(sorted(os.listdir(inputs)), self.inputs_before)
        self.assertEqual([name for name in os.listdir(backtest.REPORT_ROOT) if name.startswith('.evaluation')], [])


class ReportApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work_root = PROJECT_ROOT / 'build' / 'benchmark-tests'
        work_root.mkdir(parents=True, exist_ok=True)
        backtest.REPORT_ROOT.mkdir(parents=True, exist_ok=True)
        cls._sources = tempfile.TemporaryDirectory(prefix='test-', dir=backtest.REPORT_ROOT)
        sources = Path(cls._sources.name)
        with patch.object(backtest, 'CREDIBILITY_PATH', Path(work_root) / 'never' / 'agent_credibility.db'):
            cls.regression = evaluation.evaluate(REGRESSION, feature_columns=['signal', 'aux'], mode='regression',
                agents=PublicationTests.AGENTS, seed=5, output_dir=sources)
            cls.classification = evaluation.evaluate(CLASSIFICATION, feature_columns=['regime', 'volume'],
                mode='classification', agents=[AgentSpec('last', 1, .7), AgentSpec('majority', 5, .5)],
                seed=5, output_dir=sources)
        cls.directories = {result['report']['report_sha256']: Path(result['json_path']).parent
                           for result in (cls.regression, cls.classification)}

    @classmethod
    def tearDownClass(cls):
        cls._sources.cleanup()

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / 'reports'
        self.root.mkdir()
        for report_id, source in self.directories.items():
            shutil.copytree(source, self.root / source.name)
        location = patch.object(evaluation_reports, 'REPORTS_ROOT', self.root)
        location.start()
        self.addCleanup(location.stop)
        evaluation_reports._cache.clear()
        self.client = TestClient(web_ui.app, base_url='http://127.0.0.1')
        self.headers = {'X-Maximus-Token': web_ui.TOKEN}

    def get(self, url, **kwargs):
        return self.client.get(url, headers=kwargs.pop('headers', self.headers), **kwargs)

    def ids(self):
        return [item['report_id'] for item in self.get('/api/evaluation/reports').json()]

    def test_listing_order_summary_and_detail(self):
        response = self.get('/api/evaluation/reports')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        listing = response.json()
        self.assertEqual(len(listing), 2)
        self.assertEqual(listing, self.get('/api/evaluation/reports').json())
        expected = sorted(listing, key=lambda item: item['report_id'])
        expected.sort(key=lambda item: item['evaluation_last_decision'], reverse=True)
        self.assertEqual(listing, expected)
        tasks = {item['task']: item for item in listing}
        self.assertEqual(set(tasks), {'regression', 'classification'})
        summary = tasks['regression']
        report = self.regression['report']
        self.assertEqual(summary['dataset_version'], report['dataset']['dataset_version'])
        self.assertEqual(summary['held_out_ticks'], report['aggregate']['metrics']['labeled_ticks'])
        self.assertEqual(summary['evaluation_first_decision'], report['folds'][0]['evaluation']['first_decision'])
        self.assertNotIn(str(self.root), response.text)
        detail = self.get('/api/evaluation/reports/' + summary['report_id'])
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.headers['cache-control'], 'no-store')
        self.assertTrue(detail.headers['content-type'].startswith('application/json'))
        self.assertEqual(detail.content, Path(self.regression['json_path']).read_bytes())

    def test_missing_and_empty_roots(self):
        shutil.rmtree(self.root)
        self.assertEqual(self.get('/api/evaluation/reports').json(), [])
        self.root.mkdir()
        self.assertEqual(self.get('/api/evaluation/reports').json(), [])
        (self.root / ('replay-' + '0' * 64)).mkdir()
        (self.root / 'notes.json').write_text('{}')
        self.assertEqual(self.get('/api/evaluation/reports').json(), [])

    def assert_not_found(self, response, *, routed=True):
        # routed=False: the client removed dot segments, so the router (not the report
        # route) answers; it must be an equally generic 404.
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {'detail': 'Report not found.' if routed else 'Not Found'})
        self.assertEqual(response.headers['cache-control'], 'no-store')
        for leak in (str(self.root), 'report.json', 'Traceback', 'Error'):
            self.assertNotIn(leak, response.text)

    def test_corrupt_oversized_malformed_and_incomplete_reports_are_isolated(self):
        regression_id = self.regression['report']['report_sha256']
        classification_id = self.classification['report']['report_sha256']
        path = self.root / ('evaluation-' + regression_id) / 'report.json'
        path.write_bytes(path.read_bytes().replace(b'"mae":', b'"mae" :', 1))  # Non-canonical / edited.
        self.assertEqual(self.ids(), [classification_id])
        self.assert_not_found(self.get('/api/evaluation/reports/' + regression_id))
        path.write_text('{"kind": "held_out_evaluation", ')
        self.assertEqual(self.ids(), [classification_id])
        path.write_bytes(Path(self.regression['json_path']).read_bytes())
        self.assertEqual(len(self.ids()), 2)
        with patch.object(evaluation_reports, 'MAX_REPORT_JSON_BYTES', 1024):
            evaluation_reports._cache.clear()
            self.assertEqual(self.ids(), [])
            self.assert_not_found(self.get('/api/evaluation/reports/' + regression_id))
        evaluation_reports._cache.clear()
        (self.root / ('evaluation-' + classification_id) / 'report.md').unlink()  # Incomplete publication.
        self.assertEqual(self.ids(), [regression_id])
        self.assert_not_found(self.get('/api/evaluation/reports/' + classification_id))
        staging = self.root / '.evaluation-publish-abc123'
        shutil.copytree(self.root / ('evaluation-' + regression_id), staging)
        wrong = self.root / ('evaluation-' + 'a' * 64)
        shutil.copytree(self.root / ('evaluation-' + regression_id), wrong)  # ID does not match its content.
        self.assertEqual(self.ids(), [regression_id])
        self.assert_not_found(self.get('/api/evaluation/reports/' + 'a' * 64))

    def test_unknown_ids_traversal_symlinks_and_special_files(self):
        regression_id = self.regression['report']['report_sha256']
        for candidate in ('b' * 64, regression_id.upper(), regression_id[:63], regression_id + '0',
                          'evaluation-' + regression_id, '%2e%2e', '..%2F..%2Fetc%2Fpasswd',
                          '%252e%252e%252f', '%2Fetc%2Fpasswd', '..%5C..%5Cwindows', regression_id + '%00',
                          regression_id + '%2Freport.json', '%2e%2e%2f%2e%2e%2fdata%2fmaximus_memory.db'):
            with self.subTest(candidate=candidate):
                self.assert_not_found(self.get('/api/evaluation/reports/' + candidate))
        self.assert_not_found(self.get(f'/api/evaluation/reports/{regression_id}/report.json'))
        for normalized in ('..', f'../../{regression_id}'):
            self.assert_not_found(self.get('/api/evaluation/reports/' + normalized), routed=False)
        # Symlinked report directory and symlinked report.json are refused.
        target = self.root / ('evaluation-' + regression_id)
        moved = self.root.parent / 'elsewhere'
        target.rename(moved)
        target.symlink_to(moved, target_is_directory=True)
        self.assert_not_found(self.get('/api/evaluation/reports/' + regression_id))
        self.assertNotIn(regression_id, self.ids())
        target.unlink()
        target.mkdir()
        for name in ('report.md', 'runtime.json'):
            shutil.copy(moved / name, target / name)
        (target / 'report.json').symlink_to(moved / 'report.json')
        self.assert_not_found(self.get('/api/evaluation/reports/' + regression_id))
        (target / 'report.json').unlink()
        os.mkfifo(target / 'report.json')  # A FIFO must not block the request.
        self.assert_not_found(self.get('/api/evaluation/reports/' + regression_id))
        (target / 'report.json').unlink()
        (target / 'report.json').mkdir()
        self.assert_not_found(self.get('/api/evaluation/reports/' + regression_id))
        self.assertNotIn(regression_id, self.ids())
        # A symlinked reports root is refused as a whole.
        link = self.root.parent / 'linked-root'
        link.symlink_to(self.root, target_is_directory=True)
        with patch.object(evaluation_reports, 'REPORTS_ROOT', link):
            self.assertEqual(self.get('/api/evaluation/reports').json(), [])

    def test_authentication_origin_and_parameter_rules(self):
        regression_id = self.regression['report']['report_sha256']
        for url in ('/api/evaluation/reports', '/api/evaluation/reports/' + regression_id):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(self.get(url, headers={'X-Maximus-Token': 'wrong'}).status_code, 403)
                self.assertEqual(self.get(url, headers={**self.headers, 'Origin': 'http://evil.example'}).status_code, 403)
                self.assertEqual(self.get(url, params={'incognito': 'perhaps'}).status_code, 422)
        self.assertEqual(TestClient(web_ui.app, base_url='http://localhost').get(
            '/api/evaluation/reports', headers=self.headers).status_code, 400)

    def test_reader_is_stdlib_only_for_the_desktop_bundle(self):
        # The signed bundle serves app.web_ui in-process and excludes `core` (build_desktop_app.sh).
        probe = ('import sys; import app.web_ui; '
                 'print(sorted(m for m in sys.modules if m == "core" or m.startswith("core.")))')
        result = processes.run([sys.executable, '-c', probe], cwd=PROJECT_ROOT, capture_output=True, text=True,
                               timeout=60, env=dict(os.environ, **SILENT))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), '[]')
        from core.ingestion import canonical
        report = json.loads(Path(self.directories[self.regression['report']['report_sha256']], 'report.json').read_text())
        self.assertEqual(evaluation_reports.canonical(report), canonical(report))

    def test_incognito_returns_empty_without_any_report_access(self):
        regression_id = self.regression['report']['report_sha256']
        self.get('/api/evaluation/reports')  # Warm the cache, then forbid any access to it or the disk.
        trap = AssertionError('Incognito must not touch reports')
        private = 'incognito-' + str(uuid.uuid4())
        with patch.object(evaluation_reports, 'list_reports', side_effect=trap), \
                patch.object(evaluation_reports, 'read_report', side_effect=trap), \
                patch.object(evaluation_reports, '_cache', new=None), \
                patch.object(evaluation_reports.os, 'open', side_effect=trap), \
                patch.object(evaluation_reports.os, 'scandir', side_effect=trap):
            for params in ({'incognito': 'true'}, {'session_id': private}, {'incognito': '1', 'session_id': private}):
                for url in ('/api/evaluation/reports', '/api/evaluation/reports/' + regression_id,
                            '/api/evaluation/reports/..%2F..%2Fetc'):
                    with self.subTest(url=url, params=params):
                        response = self.get(url, params=params)
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(response.json(), [])
                        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertEqual(len(self.ids()), 2)  # Normal mode still works afterwards.


class DrawerBrowserTests(unittest.TestCase):
    def test_reliability_drawer_in_headless_chrome(self):
        node = os.environ.get('MAXIMUS_TEST_NODE') or shutil.which('node')
        if not node:
            bundled = Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node'
            node = str(bundled) if bundled.is_file() else None
        self.assertIsNotNone(node, 'The drawer browser check requires Node and Playwright')
        backtest.REPORT_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='test-', dir=backtest.REPORT_ROOT) as directory:
            directory = Path(directory)
            with patch.object(backtest, 'CREDIBILITY_PATH', directory / 'never' / 'agent_credibility.db'):
                regression = evaluation.evaluate(REGRESSION, feature_columns=['signal', 'aux'], mode='regression',
                    agents=PublicationTests.AGENTS, seed=6, output_dir=directory)['report']
                classification = evaluation.evaluate(CLASSIFICATION, feature_columns=['regime', 'volume'],
                    mode='classification', agents=[AgentSpec('last', 1, .7), AgentSpec('majority', 5, .5)],
                    seed=6, output_dir=directory)['report']
            # Fixture edits for display edge cases: a valid zero, a null skill and markup-like text.
            classification['aggregate']['metrics']['ece_calibrated'] = 0
            classification['aggregate']['skill']['majority']['brier_skill'] = None
            classification['dataset']['feature_columns'] = ['<b>regime</b>', 'volume']
            fixtures = dict(regression=regression, classification=classification,
                            regression_summary=evaluation_reports.summarize(regression),
                            classification_summary=evaluation_reports.summarize(classification))
            path = directory / 'drawer-fixtures.json'
            path.write_text(json.dumps(fixtures))
            env = dict(os.environ, MAXIMUS_DRAWER_FIXTURES=str(path), TMPDIR=str(directory))
            if not env.get('NODE_PATH'):
                env['NODE_PATH'] = str(Path(node).resolve().parents[1] / 'node_modules')
            result = processes.run([node, str(PROJECT_ROOT / 'tests' / 'test_calibration_drawer_browser.js')],
                                   capture_output=True, text=True, timeout=90, env=env)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn('PASS calibration drawer', result.stdout)
        markup = (PROJECT_ROOT / 'ui' / 'templates' / 'chat.html').read_text()
        self.assertIn('id="calibration-drawer"', markup)
        self.assertIn(DISCLAIMER, (PROJECT_ROOT / 'ui' / 'static' / 'replay.js').read_text())


if __name__ == '__main__':
    unittest.main()
