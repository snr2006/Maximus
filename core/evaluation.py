"""Phase 26: held-out evaluation and confidence calibration for deterministic replay.

A versioned dataset is split chronologically into a calibration window and a
held-out evaluation window. Calibration maps are fitted on the calibration window
only, frozen, and scored on the evaluation window against naive baselines.
Replays run through the existing ReplayEngine with a disposable credibility
ledger and an empty in-memory graph; the live ledger is never read or written.

Results describe one dataset version and window. They are not a general
guarantee, and synthetic fixtures do not establish real-world accuracy.
Standard library only: no NumPy, SciPy or scikit-learn.
"""

import argparse
import asyncio
import csv
from dataclasses import asdict, dataclass
from datetime import timedelta
from fractions import Fraction
import hashlib
import math
import os
from pathlib import Path
import platform
import resource
import sys
import tempfile
import time

from core import backtest
from core.backtest import (MAX_REPORT_BYTES, ReplayEngine, ReplayExecutionError, _valid_prediction,
                           markdown_cell, publish_report_directory)
from core.graph_memory import GraphMemory
from core.ingestion import MAX_FEED_BYTES, PROJECT_ROOT, DataIngestionEngine, canonical, project_path

SCHEMA_VERSION = 1
ENGINE = 'Phase 26: Held-Out Evaluation & Confidence Calibration'
MODES = ('regression', 'classification')
MIN_CALIBRATION_ROWS = 20
MIN_EVALUATION_ROWS = 20
MAX_FOLDS = 8
CALIBRATION_BINS = 10
CONFORMAL_LEVELS = (.5, .8, .9)
MAX_EMBARGO = timedelta(days=3650)
SCOPE_NOTICE = ('This calibration applies only to this dataset version and the evaluation window(s) reported '
                'below. It is not a general guarantee of calibration or accuracy for any other dataset, period or '
                'configuration. Synthetic fixtures do not establish real-world accuracy.')
LIMITATIONS = (
    SCOPE_NOTICE,
    'Reference agents are versioned deterministic predictors, not live LLM forecasts.',
    'The live chat, HUD and pipeline continue to show uncalibrated heuristic confidence; this report changes none of them.',
    'Each window is replayed from an empty agent history and an empty in-memory graph; evaluation ticks do not see '
    'calibration-window observations as agent history.',
)


# ---------------------------------------------------------------- dataset manifest

@dataclass(frozen=True)
class DatasetManifest:
    sha256: str
    rows: int
    feature_columns: tuple
    timestamp_column: str
    outcome_column: str
    outcome_timestamp_column: str
    mode: str
    first_decision: str
    last_decision: str
    dataset_version: str

    def as_dict(self):
        return dict(asdict(self), feature_columns=list(self.feature_columns))


def _read_bytes(path):
    with path.open('rb') as stream:
        raw = stream.read(MAX_FEED_BYTES + 1)
    if len(raw) > MAX_FEED_BYTES:
        raise ValueError('Feed exceeds 16 MiB')
    return raw


def load_dataset(source, *, feature_columns, mode, timestamp_column='timestamp', outcome_column='actual',
                 outcome_timestamp_column='outcome_timestamp'):
    """Return (DatasetManifest, records) using DataIngestionEngine.load() validation unchanged."""
    if mode not in MODES:
        raise ValueError('Mode must be regression or classification')
    if isinstance(feature_columns, str):
        raise ValueError('Feature columns must be a sequence of column names')
    features = tuple(feature_columns)
    path = project_path(source)
    digest = hashlib.sha256(_read_bytes(path)).hexdigest()
    columns = dict(timestamp_column=timestamp_column, outcome_column=outcome_column,
                   outcome_timestamp_column=outcome_timestamp_column)
    records = DataIngestionEngine().load(path, feature_columns=features, **columns)
    if hashlib.sha256(_read_bytes(path)).hexdigest() != digest:
        raise ValueError('Dataset changed while it was being loaded')
    body = dict(sha256=digest, rows=len(records), feature_columns=list(features), mode=mode,
                first_decision=records[0].timestamp, last_decision=records[-1].timestamp, **columns)
    version = hashlib.sha256(canonical(body).encode()).hexdigest()[:16]
    return DatasetManifest(digest, len(records), features, timestamp_column, outcome_column,
                           outcome_timestamp_column, mode, records[0].timestamp, records[-1].timestamp,
                           version), records


# ---------------------------------------------------------------- chronological split

@dataclass(frozen=True)
class Fold:
    index: int
    calibration: tuple
    evaluation: tuple
    purged: int


def _embargo_us(embargo):
    if not isinstance(embargo, timedelta) or embargo < timedelta(0) or embargo > MAX_EMBARGO:
        raise ValueError('Embargo must be a non-negative timedelta of at most ten years')
    return embargo // timedelta(microseconds=1)


def _labeled(records):
    return sum(record.actual is not None for record in records)


def validate_windows(calibration, evaluation, *, embargo=timedelta(0)):
    """Raise ValueError unless the two windows are leakage-free and large enough."""
    embargo_us = _embargo_us(embargo)
    if not calibration or not evaluation:
        raise ValueError('Calibration and evaluation windows must both be non-empty')
    ordered = tuple(calibration) + tuple(evaluation)
    if any(left.time_us >= right.time_us for left, right in zip(ordered, ordered[1:])):
        raise ValueError('Windows must be chronological and the calibration window must come first')
    if max(record.outcome_us for record in calibration) + embargo_us >= evaluation[0].time_us:
        raise ValueError('Every calibration outcome (plus embargo) must be available strictly before '
                         'the first evaluation decision')
    for name, window, minimum in (('Calibration', calibration, MIN_CALIBRATION_ROWS),
                                  ('Evaluation', evaluation, MIN_EVALUATION_ROWS)):
        if _labeled(window) < minimum:
            raise ValueError(f'{name} window has {_labeled(window)} labeled rows; at least {minimum} are required')


def split(records, *, calibration_fraction=.6, embargo=timedelta(0), folds=1):
    """Chronological expanding-window folds; never shuffled.

    The first `calibration_fraction` of rows (by decision time) calibrates fold 1. The
    remaining rows form `folds` contiguous evaluation blocks; fold k calibrates on all
    rows before its block. Leading block rows decided at or before the latest calibration
    outcome plus `embargo` are purged, so outcomes are knowable before evaluation begins.
    """
    if (type(calibration_fraction) not in (int, float) or not math.isfinite(calibration_fraction)
            or not 0 < calibration_fraction < 1):
        raise ValueError('Calibration fraction must be strictly between 0 and 1')
    if type(folds) is not int or not 1 <= folds <= MAX_FOLDS:
        raise ValueError(f'Folds must be an integer from 1 to {MAX_FOLDS}')
    embargo_us = _embargo_us(embargo)
    records = tuple(sorted(records, key=lambda record: record.time_us))
    cut = math.floor(len(records) * calibration_fraction)
    if cut < 1 or len(records) - cut < folds:
        raise ValueError('Dataset is too short for the requested split')
    size = (len(records) - cut) // folds
    result = []
    for index in range(folds):
        start = cut + index * size
        stop = len(records) if index == folds - 1 else start + size
        calibration, block = records[:start], records[start:stop]
        limit = max(record.outcome_us for record in calibration) + embargo_us
        purged = next((offset for offset, record in enumerate(block) if record.time_us > limit), len(block))
        evaluation = block[purged:]
        try:
            validate_windows(calibration, evaluation, embargo=embargo)
        except ValueError as error:
            raise ValueError(f'Fold {index + 1}: {error}') from None
        result.append(Fold(index + 1, calibration, evaluation, purged))
    return tuple(result)


# ---------------------------------------------------------------- calibration maps

def _probability(value):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError('Confidence must be a finite probability')
    return value


def _bin(probability):
    return min(CALIBRATION_BINS - 1, int(_probability(probability) * CALIBRATION_BINS))


def _bounds(index):
    return index / CALIBRATION_BINS, (index + 1) / CALIBRATION_BINS


def fit_histogram_calibration(pairs):
    """Fit 10 equal-width bins on [0, 1]; Laplace-smoothed (correct + 1) / (n + 2)."""
    counts, hits = [0] * CALIBRATION_BINS, [0] * CALIBRATION_BINS
    pairs = list(pairs)
    if not pairs:
        raise ValueError('Calibration window produced no scored predictions')
    for probability, correct in pairs:
        index = _bin(probability)
        counts[index] += 1
        hits[index] += bool(correct)
    fallback = (sum(hits) + 1) / (len(pairs) + 2)
    bins = []
    for index in range(CALIBRATION_BINS):
        lower, upper = _bounds(index)
        bins.append(dict(lower=lower, upper=upper, count=counts[index], correct=hits[index],
                         calibrated=(hits[index] + 1) / (counts[index] + 2) if counts[index] else fallback))
    return dict(method='histogram-binning-v1', bins=bins, fallback=fallback, samples=len(pairs),
                smoothing='laplace (correct + 1) / (n + 2); empty bins use the smoothed global accuracy')


def apply_histogram_calibration(calibration, probability):
    return calibration['bins'][_bin(probability)]['calibrated']


def reliability(pairs):
    """Top-label reliability table, ECE (10 bins) and maximum calibration error."""
    pairs = list(pairs)
    groups = [[] for _ in range(CALIBRATION_BINS)]
    for probability, correct in pairs:
        groups[_bin(probability)].append((probability, bool(correct)))
    table, gaps = [], []
    for index, group in enumerate(groups):
        lower, upper = _bounds(index)
        predicted = _mean(p for p, _ in group)
        observed = _mean(float(c) for _, c in group)
        table.append(dict(lower=lower, upper=upper, count=len(group), mean_predicted=predicted,
                          observed_accuracy=observed))
        if group:
            gaps.append((len(group), abs(predicted - observed)))
    return dict(samples=len(pairs),
                ece=math.fsum(count / len(pairs) * gap for count, gap in gaps) if pairs else None,
                mce=max(gap for _, gap in gaps) if gaps else None, table=table)


def fit_conformal(residuals, levels=CONFORMAL_LEVELS):
    """Split-conformal radii: the ceil((n + 1) * level)-th smallest absolute residual, clamped to n."""
    ordered = sorted(abs(value) for value in residuals)
    if not ordered or any(not math.isfinite(value) for value in ordered):
        raise ValueError('Calibration window produced no finite residuals')
    radii = []
    for level in levels:
        if not 0 < level < 1:
            raise ValueError('Conformal levels must be strictly between 0 and 1')
        rank = min(len(ordered), math.ceil((len(ordered) + 1) * Fraction(str(level))))
        radii.append(dict(nominal=level, rank=rank, radius=ordered[rank - 1]))
    return dict(method='split-conformal-absolute-residual-v1', samples=len(ordered), levels=radii)


# ---------------------------------------------------------------- baselines and skill

def persistence_baseline(records, before_us):
    """The most recently observed label whose outcome time is strictly before `before_us`."""
    best = None
    for record in records:
        if record.actual is None or record.outcome_us >= before_us:
            continue
        key = (record.outcome_us, record.time_us)
        if best is None or key > best[0]:
            best = (key, record.actual)
    return None if best is None else best[1]


def _known(records, before_us):
    return [record.actual for record in records if record.actual is not None and record.outcome_us < before_us]


def mean_baseline(records, before_us):
    values = _known(records, before_us)
    return _mean(values)


def majority_baseline(records, before_us):
    counts = {}
    for label in _known(records, before_us):
        counts[label] = counts.get(label, 0) + 1
    return min(counts, key=lambda label: (-counts[label], label)) if counts else None


def skill(swarm, baseline):
    """1 - swarm / baseline for error metrics; None (JSON null) when undefined."""
    if swarm is None or baseline is None or baseline == 0:
        return None
    return 1 - swarm / baseline


def _difference(swarm, baseline):
    return None if swarm is None or baseline is None else swarm - baseline


def _mean(values):
    values = list(values)
    return math.fsum(values) / len(values) if values else None


# ---------------------------------------------------------------- summaries

def _errors(rows, field):
    errors = [row[field] - row['actual'] for row in rows]
    return dict(mae=_mean(abs(error) for error in errors),
                rmse=math.sqrt(_mean(error ** 2 for error in errors)) if errors else None,
                bias=_mean(errors))


def summarize_regression(rows, levels=CONFORMAL_LEVELS):
    scored = [row for row in rows if row['prediction'] is not None]
    metrics = dict(labeled_ticks=len(rows), scored_ticks=len(scored),
                   coverage=len(scored) / len(rows) if rows else None, **_errors(scored, 'prediction'))
    metrics['conformal'] = [dict(nominal=level,
        empirical_coverage=_mean(float(abs(row['prediction'] - row['actual']) <= row['radii'][index]) for row in scored),
        mean_width=_mean(2 * row['radii'][index] for row in scored)) for index, level in enumerate(levels)]
    baselines, skills = {}, {}
    for name in ('persistence', 'calibration_mean'):
        usable = [row for row in scored if row[name] is not None]
        baselines[name] = dict(ticks=len(usable), **_errors(usable, name))
        swarm = _errors(usable, 'prediction')
        skills[name] = dict(mae_skill=skill(swarm['mae'], baselines[name]['mae']),
                            rmse_skill=skill(swarm['rmse'], baselines[name]['rmse']))
    return dict(metrics=metrics, baselines=baselines, skill=skills)


def summarize_classification(rows):
    scored = [row for row in rows if row['prediction'] is not None]
    raw = reliability((row['raw_confidence'], row['correct']) for row in scored)
    calibrated = reliability((row['calibrated_confidence'], row['correct']) for row in scored)
    metrics = dict(labeled_ticks=len(rows), scored_ticks=len(scored),
                   coverage=len(scored) / len(rows) if rows else None,
                   accuracy=_mean(float(row['correct']) for row in scored),
                   brier_score=_mean(row['brier'] for row in scored),
                   brier_top_label_raw=_mean((row['raw_confidence'] - row['correct']) ** 2 for row in scored),
                   brier_top_label_calibrated=_mean((row['calibrated_confidence'] - row['correct']) ** 2
                                                    for row in scored),
                   ece_raw=raw['ece'], ece_calibrated=calibrated['ece'],
                   mce_raw=raw['mce'], mce_calibrated=calibrated['mce'],
                   reliability_raw=raw['table'], reliability_calibrated=calibrated['table'])
    baselines, skills = {}, {}
    for name in ('persistence', 'majority'):
        usable = [row for row in scored if row[name] is not None]
        # One-hot baseline forecast: multi-class Brier is 0 when right and 2 when wrong.
        baselines[name] = dict(ticks=len(usable), accuracy=_mean(float(row[name] == row['actual']) for row in usable),
                               brier_score=_mean(0. if row[name] == row['actual'] else 2. for row in usable))
        skills[name] = dict(
            accuracy_difference=_difference(_mean(float(row['correct']) for row in usable), baselines[name]['accuracy']),
            brier_skill=skill(_mean(row['brier'] for row in usable), baselines[name]['brier_score']))
    return dict(metrics=metrics, baselines=baselines, skill=skills)


def _multiclass_brier(probabilities, actual):
    return math.fsum((probabilities.get(label, 0) - int(label == actual)) ** 2
                     for label in sorted(set(probabilities) | {actual}))


def _window(records):
    latest = max(records, key=lambda record: (record.outcome_us, record.time_us))
    return dict(rows=len(records), labeled_rows=_labeled(records), first_decision=records[0].timestamp,
                last_decision=records[-1].timestamp, last_outcome=latest.outcome_timestamp)


def _ticks(report, records):
    ticks = report['ticks']
    if len(ticks) != len(records) or any(tick['timestamp'] != record.timestamp
                                         for tick, record in zip(ticks, records)):
        raise ReplayExecutionError('Replay ticks do not match the evaluation window')
    return ticks


def score_fold(fold, records, calibration_report, evaluation_report, mode):
    """Fit on calibration ticks only, freeze, then score held-out ticks and baselines."""
    calibration_ticks = _ticks(calibration_report, fold.calibration)
    evaluation_ticks = _ticks(evaluation_report, fold.evaluation)
    start = fold.evaluation[0].time_us
    scored = [(tick['consensus'], record) for tick, record in zip(calibration_ticks, fold.calibration)
              if record.actual is not None and tick['consensus']['prediction'] is not None]
    rows = []
    if mode == 'regression':
        fitted = fit_conformal(vote['prediction'] - record.actual for vote, record in scored)
        radii = [level['radius'] for level in fitted['levels']]
        center = mean_baseline(fold.calibration, start)
        for tick, record in zip(evaluation_ticks, fold.evaluation):
            if record.actual is None:
                continue
            prediction = tick['consensus']['prediction']
            rows.append(dict(timestamp=record.timestamp, actual=record.actual, prediction=prediction,
                             error=None if prediction is None else prediction - record.actual, radii=radii,
                             persistence=persistence_baseline(records, record.time_us), calibration_mean=center))
        summary = summarize_regression(rows)
    else:
        fitted = fit_histogram_calibration((vote['consensus_confidence'], vote['prediction'] == record.actual)
                                           for vote, record in scored)
        majority = majority_baseline(fold.calibration, start)
        for tick, record in zip(evaluation_ticks, fold.evaluation):
            if record.actual is None:
                continue
            vote = tick['consensus']
            prediction = vote['prediction']
            raw = vote['consensus_confidence'] if prediction is not None else None
            rows.append(dict(timestamp=record.timestamp, actual=record.actual, prediction=prediction,
                             correct=None if prediction is None else prediction == record.actual,
                             raw_confidence=raw,
                             calibrated_confidence=None if raw is None else apply_histogram_calibration(fitted, raw),
                             brier=None if prediction is None else _multiclass_brier(vote['probabilities'], record.actual),
                             persistence=persistence_baseline(records, record.time_us), majority=majority))
        summary = summarize_classification(rows)
    weights = evaluation_report['consensus_weights']
    return dict(fold=fold.index, calibration=dict(_window(fold.calibration), scored_rows=len(scored)),
                purged_rows=fold.purged, evaluation=_window(fold.evaluation),
                credibility_as_of=evaluation_report['credibility_as_of'],
                credibility_weights=dict(minimum=min(weights), mean=_mean(weights), maximum=max(weights)),
                calibration_map=fitted, **summary, ticks=rows)


# ---------------------------------------------------------------- replay orchestration

def _work_root():
    root = project_path(backtest.REPORT_ROOT)
    root.mkdir(parents=True, exist_ok=True)
    return root


async def _replay(window, work, name, *, agents, pack, mode, seed, feature_columns, signal_field, columns):
    path = work / (name + '.json')
    rows = [{columns['timestamp_column']: record.timestamp, **dict(record.features),
             columns['outcome_column']: record.actual,
             columns['outcome_timestamp_column']: record.outcome_timestamp} for record in window]
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
        stream.write(canonical(rows))
    graph = GraphMemory(':memory:')
    try:
        engine = ReplayEngine(agents=agents, mode=mode, seed=seed, pack=pack, graph=graph,
                              credibility_path=work / 'credibility.db', telemetry_path=None, run_timeout=3600)
        result = await engine.run(path, feature_columns=feature_columns, signal_field=signal_field,
                                  report_dir=work / 'replay', **columns)
    finally:
        graph.close()
    return result['report']


def _output_root(output_dir):
    if output_dir is None:
        return _work_root()
    root = Path(output_dir).expanduser().resolve()
    if root.is_relative_to(PROJECT_ROOT) and not any(
            root.is_relative_to(project_path(allowed)) for allowed in (backtest.REPORT_ROOT, PROJECT_ROOT / 'build')):
        raise ValueError('Inside the project, evaluation reports must stay under data/reports or build')
    return root


def render_markdown(report):
    cell = markdown_cell
    dataset, parameters, aggregate = report['dataset'], report['parameters'], report['aggregate']
    metrics, mode = aggregate['metrics'], parameters['mode']
    lines = ['# Held-Out Evaluation & Confidence Calibration Report', '',
             f'Dataset version: {cell(dataset["dataset_version"])} (SHA-256 {cell(dataset["sha256"])}). '
             f'Mode: {cell(mode)}. Rows: {cell(dataset["rows"])}. Seed: {cell(parameters["seed"])}. '
             f'Agents per tick: {cell(parameters["agent_count"])}. Folds: {cell(parameters["folds"])}.', '',
             '**Scope.** ' + SCOPE_NOTICE, '',
             '## Leakage controls', '']
    lines += ['- ' + rule for rule in report['method']['leakage_controls']]
    lines += ['', '## Held-out metrics (all folds pooled)', '', '| Metric | Value |', '| --- | --- |']
    lines += [f'| {cell(key)} | {cell(value)} |' for key, value in metrics.items()
              if key not in ('conformal', 'reliability_raw', 'reliability_calibrated')]
    lines += ['', '## Baseline skill', '', 'Skill is 1 − swarm/baseline for MAE, RMSE and Brier score and the '
              'accuracy difference for accuracy. Null means undefined (for example, a zero baseline error).', '',
              '| Baseline | Ticks | Baseline metrics | Swarm skill |', '| --- | --- | --- | --- |']
    for name, values in aggregate['baselines'].items():
        shown = ', '.join(f'{key} {value}' for key, value in values.items() if key != 'ticks')
        gains = ', '.join(f'{key} {value}' for key, value in aggregate['skill'][name].items())
        lines.append(f'| {cell(name)} | {cell(values["ticks"])} | {cell(shown)} | {cell(gains)} |')
    if mode == 'regression':
        lines += ['', '## Conformal interval coverage', '',
                  'Radii were fitted on each fold\'s calibration window and frozen before evaluation.', '',
                  '| Nominal level | Empirical coverage | Mean interval width |', '| --- | --- | --- |']
        lines += [f'| {cell(row["nominal"])} | {cell(row["empirical_coverage"])} | {cell(row["mean_width"])} |'
                  for row in metrics['conformal']]
    else:
        for key, title in (('reliability_raw', 'Reliability before calibration (top label)'),
                           ('reliability_calibrated', 'Reliability after frozen histogram calibration (top label)')):
            lines += ['', '## ' + title, '', '| Bin | Ticks | Mean predicted | Observed accuracy |',
                      '| --- | --- | --- | --- |']
            lines += [f'| {cell(row["lower"])}–{cell(row["upper"])} | {cell(row["count"])} | '
                      f'{cell(row["mean_predicted"])} | {cell(row["observed_accuracy"])} |' for row in metrics[key]]
    lines += ['', '## Folds', '', '| Fold | Calibration decisions | Evaluation decisions | Purged | '
              'Credibility frozen at | Primary metric |', '| --- | --- | --- | --- | --- | --- |']
    for fold in report['folds']:
        primary = fold['metrics']['mae'] if mode == 'regression' else fold['metrics']['accuracy']
        lines.append('| ' + ' | '.join(cell(value) for value in (
            fold['fold'], f'{fold["calibration"]["first_decision"]} to {fold["calibration"]["last_decision"]}',
            f'{fold["evaluation"]["first_decision"]} to {fold["evaluation"]["last_decision"]}',
            fold['purged_rows'], fold['credibility_as_of'],
            ('MAE ' if mode == 'regression' else 'accuracy ') + str(primary))) + ' |')
    lines += ['', '## Limitations', '']
    lines += ['- ' + cell(text) for text in report['limitations']]
    lines += ['', 'Report SHA-256: ' + cell(report['report_sha256']), '']
    return '\n'.join(lines)


def _peak_rss():
    scale = 1 if sys.platform == 'darwin' else 1024  # macOS reports bytes, Linux kilobytes.
    return (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale,
            resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * scale)


async def evaluate_async(dataset, *, feature_columns, mode, signal_field=None, pack=None, agents=None, seed=0,
                         calibration_fraction=.6, embargo=timedelta(0), folds=1, output_dir=None,
                         timestamp_column='timestamp', outcome_column='actual',
                         outcome_timestamp_column='outcome_timestamp', source_label=None):
    """`source_label` only names the original input in unhashed runtime.json."""
    began = time.perf_counter()
    timings = {}
    if isinstance(feature_columns, str):
        raise ValueError('Feature columns must be a sequence of column names')
    feature_columns = tuple(feature_columns)
    signal_field = feature_columns[0] if signal_field is None and feature_columns else signal_field
    if signal_field not in feature_columns:
        raise ValueError('Signal field must be one of the selected feature columns')
    columns = dict(timestamp_column=timestamp_column, outcome_column=outcome_column,
                   outcome_timestamp_column=outcome_timestamp_column)
    manifest, records = load_dataset(dataset, feature_columns=feature_columns, mode=mode, **columns)
    for record in records:
        if record.actual is not None and not _valid_prediction(record.actual, mode):
            raise ValueError(f'Outcome at {record.timestamp} is not a valid {mode} target')
        value = record.features[signal_field]
        if value is not None and not _valid_prediction(value, mode):
            raise ValueError(f'Signal at {record.timestamp} is not a valid {mode} observation')
    plan = split(records, calibration_fraction=calibration_fraction, embargo=embargo, folds=folds)
    # Validate the engine configuration before any worker starts.
    ReplayEngine(agents=agents, mode=mode, seed=seed, pack=pack, telemetry_path=None, credibility_path=None)
    output_root = _output_root(output_dir)
    timings['load_and_split'] = time.perf_counter() - began
    settings = dict(agents=agents, pack=pack, mode=mode, seed=seed, feature_columns=feature_columns,
                    signal_field=signal_field, columns=columns)
    results, configuration = [], None
    for fold in plan:
        # A fresh disposable ledger per fold: evaluation weights see only this fold's calibration evidence.
        with tempfile.TemporaryDirectory(prefix='.evaluation-', dir=_work_root()) as temporary:
            work = Path(temporary)
            clock = time.perf_counter()
            calibration_report = await _replay(fold.calibration, work, 'calibration', **settings)
            timings[f'fold_{fold.index}_calibration_replay'] = time.perf_counter() - clock
            clock = time.perf_counter()
            evaluation_report = await _replay(fold.evaluation, work, 'evaluation', **settings)
            timings[f'fold_{fold.index}_evaluation_replay'] = time.perf_counter() - clock
        clock = time.perf_counter()
        results.append(score_fold(fold, records, calibration_report, evaluation_report, mode))
        timings[f'fold_{fold.index}_scoring'] = time.perf_counter() - clock
        configuration = configuration or dict(
            agent_count=calibration_report['agent_count'], pack=calibration_report.get('pack'),
            predictor_sha256=calibration_report['predictor_sha256'],
            agents_sha256=hashlib.sha256(canonical(calibration_report['agents']).encode()).hexdigest())
    pooled = [row for fold in results for row in fold['ticks']]
    aggregate = summarize_regression(pooled) if mode == 'regression' else summarize_classification(pooled)
    payload = dict(
        schema_version=SCHEMA_VERSION, kind='held_out_evaluation', engine=ENGINE, dataset=manifest.as_dict(),
        parameters=dict(mode=mode, seed=seed, signal_field=signal_field, calibration_fraction=calibration_fraction,
                        embargo_microseconds=_embargo_us(embargo), folds=folds,
                        minimum_calibration_rows=MIN_CALIBRATION_ROWS, minimum_evaluation_rows=MIN_EVALUATION_ROWS,
                        calibration_bins=CALIBRATION_BINS, conformal_levels=list(CONFORMAL_LEVELS), **configuration),
        method=dict(
            calibration='histogram-binning-v1' if mode == 'classification' else 'split-conformal-absolute-residual-v1',
            leakage_controls=[
                'Windows are chronological by decision time; rows are never shuffled.',
                'Every calibration outcome (plus any embargo) is available strictly before the first evaluation decision; '
                'evaluation rows decided earlier are purged.',
                'Calibration maps are fitted on calibration-window replay ticks only and frozen before evaluation.',
                'Evaluation ticks use agent credibility frozen at the end of the calibration window in a disposable ledger.',
                'Persistence baselines use only labels whose outcome time is strictly before the tick being predicted.',
            ]),
        folds=results, aggregate=aggregate, limitations=list(LIMITATIONS))
    report = dict(payload, report_sha256=hashlib.sha256(canonical(payload).encode()).hexdigest())
    body, markdown = canonical(report) + '\n', render_markdown(report)
    if max(len(body.encode()), len(markdown.encode())) > MAX_REPORT_BYTES:
        raise ValueError('Evaluation report exceeds 16 MiB')
    timings['total'] = time.perf_counter() - began
    peak, child_peak = _peak_rss()
    runtime = dict(note='Unhashed run metadata; excluded from report_sha256.', timings_seconds=timings,
                   python_version=platform.python_version(), peak_rss_bytes=peak, peak_child_rss_bytes=child_peak,
                   source=(str(project_path(dataset).relative_to(PROJECT_ROOT)) if source_label is None
                           else str(source_label)))
    target = publish_report_directory(output_root, 'evaluation-' + report['report_sha256'],
        {'report.json': body, 'report.md': markdown, 'runtime.json': canonical(runtime) + '\n'},
        prefix='.evaluation-publish-', mismatch='Existing evaluation report does not match this run')
    return dict(report=report, runtime=runtime, json_path=str(target / 'report.json'),
                markdown_path=str(target / 'report.md'), runtime_path=str(target / 'runtime.json'))


def evaluate(dataset, **options):
    return asyncio.run(evaluate_async(dataset, **options))


# ---------------------------------------------------------------- CLI

class _Parser(argparse.ArgumentParser):
    def error(self, message):
        sys.stderr.write('evaluation: error: ' + ' '.join(str(message).split()) + '\n')
        raise SystemExit(2)


def _headline(report):
    metrics, skills = report['aggregate']['metrics'], report['aggregate']['skill']
    if report['parameters']['mode'] == 'regression':
        keys = ('mae', 'rmse', 'bias', 'coverage')
        result = {key: metrics[key] for key in keys}
        result['conformal'] = {str(row['nominal']): row['empirical_coverage'] for row in metrics['conformal']}
    else:
        keys = ('accuracy', 'brier_score', 'ece_raw', 'ece_calibrated', 'mce_raw', 'mce_calibrated', 'coverage')
        result = {key: metrics[key] for key in keys}
    result['skill'] = skills
    return result


def main(argv=None):
    parser = _Parser(prog='python -m core.evaluation', description=__doc__.split('\n\n')[0])
    parser.add_argument('--dataset', required=True, help='Project-local CSV or JSON dataset')
    parser.add_argument('--features', required=True, help='Comma-separated feature columns')
    parser.add_argument('--mode', required=True, choices=MODES)
    parser.add_argument('--signal', help='Feature used by the reference predictors (default: first feature)')
    parser.add_argument('--pack', choices=('finance', 'defense', 'supply_chain'))
    parser.add_argument('--seed', type=int, default=0)
    parser.add_argument('--calibration-fraction', type=float, default=.6)
    parser.add_argument('--embargo-hours', type=float, default=0.)
    parser.add_argument('--folds', type=int, default=1)
    parser.add_argument('--output-dir', help='Report directory (default: data/reports)')
    parser.add_argument('--timestamp-column', default='timestamp')
    parser.add_argument('--outcome-column', default='actual')
    parser.add_argument('--outcome-timestamp-column', default='outcome_timestamp')
    args = parser.parse_args(argv)
    try:
        features = [name.strip() for name in args.features.split(',')]
        if not all(features):
            raise ValueError('Feature names must be non-empty')
        if not math.isfinite(args.embargo_hours) or args.embargo_hours < 0:
            raise ValueError('Embargo hours must be a finite non-negative number')
        result = evaluate(args.dataset, feature_columns=features, mode=args.mode, signal_field=args.signal,
                          pack=args.pack, seed=args.seed, calibration_fraction=args.calibration_fraction,
                          embargo=timedelta(hours=args.embargo_hours), folds=args.folds, output_dir=args.output_dir,
                          timestamp_column=args.timestamp_column, outcome_column=args.outcome_column,
                          outcome_timestamp_column=args.outcome_timestamp_column)
    except (ValueError, TypeError, KeyError, OSError, OverflowError, csv.Error, ReplayExecutionError) as error:
        message = ' '.join(str(error).split()) or type(error).__name__
        sys.stderr.write('evaluation: error: ' + message + '\n')
        return 2
    report = result['report']
    print(canonical(dict(json_path=result['json_path'], markdown_path=result['markdown_path'],
                         runtime_path=result['runtime_path'], report_sha256=report['report_sha256'],
                         dataset_version=report['dataset']['dataset_version'], summary=_headline(report),
                         seconds=round(result['runtime']['timings_seconds']['total'], 3))))
    return 0


if __name__ == '__main__':
    sys.exit(main())
