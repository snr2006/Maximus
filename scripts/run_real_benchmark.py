#!/usr/bin/env python3
"""Phase 27: 256-persona held-out benchmark of an industry pack on a local CSV or JSON dataset.

Usage (from any working directory):

  /Applications/MAXIMUS/Maximus/.venv/bin/python /Applications/MAXIMUS/Maximus/scripts/run_real_benchmark.py \\
      PATH --pack {finance,defense,supply_chain} --task {regression,classification} --seed N \\
      --features COL[,COL...] [--signal COL] [--calibration-fraction 0.6] [--embargo-hours 0] \\
      [--folds 1] [--output-dir DIR] [--timestamp-column timestamp] [--outcome-column actual] \\
      [--outcome-timestamp-column outcome_timestamp]

The input is validated completely in memory first: the Phase 26 schema, strictly increasing
decision timestamps in file order (never sorted, filled or dropped), outcome timestamps
strictly later than their decisions, task-compatible values and enough labeled rows for the
chronological split, embargo and folds. Only then is a per-run temporary copy evaluated by
core/evaluation.py with disposable credibility ledgers. Reports publish atomically to
--output-dir (default: this repository's data/reports/).

Exit status: 0 success, 2 invalid input or arguments, 1 evaluation failure.
"""

import argparse
import csv
from datetime import timedelta
import math
import os
from pathlib import Path
import stat
import sys
import tempfile

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core import evaluation  # noqa: E402
from core.backtest import MAX_REPLAY_TICKS, ReplayExecutionError, _valid_prediction  # noqa: E402
from core.ingestion import MAX_FEED_BYTES, DataIngestionEngine  # noqa: E402
from core.swarm_packs import PACK_NAMES, load_pack  # noqa: E402

DEFAULT_OUTPUT = REPO_ROOT / 'data' / 'reports'
TASKS = evaluation.MODES
PERSONAS = 256


class BenchmarkInputError(ValueError):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        sys.stderr.write('benchmark: error: ' + ' '.join(str(message).split()) + '\n')
        raise SystemExit(2)


def _parser():
    parser = _Parser(prog='run_real_benchmark.py', description=__doc__.split('\n\n')[0])
    parser.add_argument('dataset', help='Local CSV or JSON file (any directory)')
    parser.add_argument('--pack', required=True, choices=PACK_NAMES)
    parser.add_argument('--task', required=True, choices=TASKS)
    parser.add_argument('--seed', required=True, type=int, help='Explicit PRNG seed, 0 <= N < 2**63')
    parser.add_argument('--features', required=True, help='Comma-separated feature columns')
    parser.add_argument('--signal', help='Feature the reference personas forecast from (default: first feature)')
    parser.add_argument('--calibration-fraction', type=float, default=.6)
    parser.add_argument('--embargo-hours', type=float, default=0.)
    parser.add_argument('--folds', type=int, default=1)
    parser.add_argument('--output-dir', default=str(DEFAULT_OUTPUT))
    parser.add_argument('--timestamp-column', default='timestamp')
    parser.add_argument('--outcome-column', default='actual')
    parser.add_argument('--outcome-timestamp-column', default='outcome_timestamp')
    return parser


def read_input(path):
    """Read a regular local .csv/.json file once; the evaluated copy is exactly these bytes."""
    path = Path(path).expanduser()
    path = path if path.is_absolute() else Path.cwd() / path
    if path.suffix.lower() not in ('.csv', '.json'):
        raise BenchmarkInputError(f'{path.name}: the dataset must be a .csv or .json file')
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as error:
        raise BenchmarkInputError(f'{path}: cannot open dataset ({error.strerror})') from None
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise BenchmarkInputError(f'{path}: the dataset must be a regular file')
        if info.st_size > MAX_FEED_BYTES:
            raise BenchmarkInputError(f'{path}: the dataset exceeds 16 MiB')
        with os.fdopen(descriptor, 'rb', closefd=False) as stream:
            content = stream.read(MAX_FEED_BYTES + 1)
    finally:
        os.close(descriptor)
    if len(content) > MAX_FEED_BYTES:
        raise BenchmarkInputError(f'{path}: the dataset exceeds 16 MiB')
    return path, content


def validate(content, suffix, *, features, task, signal, seed, pack, calibration_fraction, embargo_hours,
             folds, columns, output_dir):
    """Raise BenchmarkInputError, or return (records, folds, embargo). Creates nothing."""
    if type(seed) is not int or not 0 <= seed < 2**63:
        raise BenchmarkInputError('--seed must be an integer from 0 to 2**63 - 1')
    if pack not in PACK_NAMES or task not in TASKS:
        raise BenchmarkInputError('Unsupported pack or task')
    if len(load_pack(pack).agents) != PERSONAS:
        raise BenchmarkInputError(f'Pack {pack} does not define exactly {PERSONAS} personas')
    if not all(features):
        raise BenchmarkInputError('--features must list non-empty column names')
    signal = features[0] if signal is None else signal
    if signal not in features:
        raise BenchmarkInputError('--signal must be one of --features')
    if not math.isfinite(embargo_hours) or embargo_hours < 0:
        raise BenchmarkInputError('--embargo-hours must be a finite non-negative number')
    embargo = timedelta(hours=embargo_hours)
    if output_dir is not None:
        evaluation._output_root(output_dir)  # Same confinement as the evaluator; resolves only.
    required = ', '.join([columns['timestamp_column'], *features, columns['outcome_column'],
                          columns['outcome_timestamp_column']])
    try:
        records = DataIngestionEngine().parse(content, suffix=suffix, feature_columns=features,
                                              require_order=True, **columns)
    except (ValueError, csv.Error, UnicodeError, RecursionError, OverflowError) as error:
        message = ' '.join(str(error).split())
        if 'missing required fields' in message or 'CSV headers' in message or 'Malformed CSV' in message:
            message += f' (every row needs: {required})'
        elif 'isoformat' in message or 'timezone' in message or 'timestamp' in message.lower():
            message += ' (decision and outcome times must be ISO-8601 with an explicit timezone)'
        raise BenchmarkInputError('Invalid dataset: ' + message) from None
    for index, record in enumerate(records, start=1):
        if record.actual is not None and not _valid_prediction(record.actual, task):
            raise BenchmarkInputError(f'Row {index} ({record.timestamp}): outcome is not a valid {task} target'
                                      + (' (numbers required)' if task == 'regression' else ' (labels up to 64 characters)'))
        value = record.features[signal]
        if value is not None and not _valid_prediction(value, task):
            raise BenchmarkInputError(f'Row {index} ({record.timestamp}): signal {signal!r} is not a valid {task} value')
    try:
        plan = evaluation.split(records, calibration_fraction=calibration_fraction, embargo=embargo, folds=folds)
    except ValueError as error:
        raise BenchmarkInputError(f'Insufficient rows for this split: {error}') from None
    for fold in plan:
        if max(len(fold.calibration), len(fold.evaluation)) > MAX_REPLAY_TICKS:
            raise BenchmarkInputError(f'Fold {fold.index}: each window may contain at most {MAX_REPLAY_TICKS} rows; '
                                      'use more --folds or a shorter dataset')
    return records, plan, embargo, signal


def _format(value):
    if value is None:
        return 'unavailable'
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    return f'{value:.4g}'


def summary_lines(result, source, pack, task, seed):
    report = result['report']
    dataset, aggregate = report['dataset'], report['aggregate']
    metrics = aggregate['metrics']
    lines = [f'Benchmark complete — input {source}',
             f'dataset_version {dataset["dataset_version"]}  sha256 {dataset["sha256"]}  rows {dataset["rows"]} '
             f'({dataset["first_decision"]} → {dataset["last_decision"]})',
             f'pack {pack} ({report["parameters"]["agent_count"]} personas)  task {task}  seed {seed}  '
             f'folds {report["parameters"]["folds"]}']
    for fold in report['folds']:
        lines.append(f'fold {fold["fold"]}: calibration {fold["calibration"]["rows"]} rows, purged {fold["purged_rows"]}, '
                     f'evaluation {fold["evaluation"]["rows"]} rows ({fold["evaluation"]["first_decision"]} → '
                     f'{fold["evaluation"]["last_decision"]})')
    if task == 'regression':
        shown = {key: metrics[key] for key in ('mae', 'rmse', 'bias', 'coverage')}
        shown.update({f'coverage@{row["nominal"]}': row['empirical_coverage'] for row in metrics['conformal']})
    else:
        shown = {key: metrics[key] for key in ('accuracy', 'brier_score', 'ece_raw', 'ece_calibrated', 'coverage')}
    lines.append(f'held-out ({metrics["labeled_ticks"]} labeled ticks): '
                 + '  '.join(f'{key}={_format(value)}' for key, value in shown.items()))
    for name, values in aggregate['skill'].items():
        lines.append(f'skill vs {name}: ' + '  '.join(f'{key}={_format(value)}' for key, value in values.items()))
    lines += [f'report_id {report["report_sha256"]}',
              f'artifacts: {result["json_path"]}', f'           {result["markdown_path"]}',
              f'           {result["runtime_path"]}',
              'These results apply only to this dataset version and evaluation window.']
    return lines


def main(argv=None):
    args = _parser().parse_args(argv)
    features = [name.strip() for name in args.features.split(',')]
    columns = dict(timestamp_column=args.timestamp_column, outcome_column=args.outcome_column,
                   outcome_timestamp_column=args.outcome_timestamp_column)
    try:
        source, content = read_input(args.dataset)
        _, _, embargo, signal = validate(
            content, source.suffix, features=features, task=args.task, signal=args.signal, seed=args.seed,
            pack=args.pack, calibration_fraction=args.calibration_fraction, embargo_hours=args.embargo_hours,
            folds=args.folds, columns=columns, output_dir=args.output_dir)
    except BenchmarkInputError as error:
        sys.stderr.write('benchmark: invalid input: ' + ' '.join(str(error).split()) + '\n')
        return 2
    except ValueError as error:
        sys.stderr.write('benchmark: invalid input: ' + ' '.join(str(error).split()) + '\n')
        return 2
    try:
        work_root = REPO_ROOT / 'build' / 'benchmark-inputs'
        work_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='run-', dir=work_root) as temporary:
            copy = Path(temporary) / ('dataset' + source.suffix.lower())
            descriptor = os.open(copy, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(descriptor, 'wb') as stream:
                stream.write(content)
            result = evaluation.evaluate(copy, feature_columns=features, mode=args.task, signal_field=signal,
                                         pack=args.pack, seed=args.seed, calibration_fraction=args.calibration_fraction,
                                         embargo=embargo, folds=args.folds, output_dir=args.output_dir,
                                         source_label=str(source), **columns)
        parameters = result['report']['parameters']
        if parameters['agent_count'] != PERSONAS or (parameters.get('pack') or {}).get('id') != args.pack:
            raise ReplayExecutionError('The evaluation did not run the selected 256-persona pack')
    except (ValueError, TypeError, KeyError, OSError, OverflowError, csv.Error, ReplayExecutionError) as error:
        message = ' '.join(str(error).split()) or type(error).__name__
        sys.stderr.write('benchmark: evaluation failed: ' + message + '\n')
        return 1
    print('\n'.join(summary_lines(result, source, args.pack, args.task, args.seed)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
