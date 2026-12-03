"""Local, deterministic executive reports for live swarm, historical replay and held-out evaluation results."""

import argparse
import hashlib
import html
import json
import math
import os
from pathlib import Path
import tempfile

from core.ingestion import PROJECT_ROOT, canonical, project_path, timestamp, _unique_object

EXPORT_ROOT = PROJECT_ROOT / 'data' / 'exports'
MAX_INPUT_BYTES = 16 * 1024 * 1024
MAX_EXPORT_BYTES = 8 * 1024 * 1024


def _text(value, limit=1600):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
        raise ValueError('Invalid report text')
    return ' '.join(value.split())


def _number(value, *, optional=True):
    if value is None and optional:
        return value
    if type(value) not in (int, float) or not -1e100 <= value <= 1e100 or not math.isfinite(value):
        raise ValueError('Invalid report metric')
    return value


def _count(value, maximum=256):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError('Invalid report count')
    return value


def _value(value):
    if value is None:
        return 'Not available'
    if isinstance(value, str):
        return _text(value, 16000)
    _number(value)
    if isinstance(value, int):
        return str(value)
    if value and (abs(value) >= 1e7 or abs(value) < .0001):
        return f'{value:.4g}'
    return f'{value:,.4f}'.rstrip('0').rstrip('.')


def _percent(value):
    _number(value)
    if value is not None and not 0 <= value <= 1:
        raise ValueError('Invalid report proportion')
    return 'Not available' if value is None else f'{value * 100:.1f}%'


def _section(title, *, paragraphs=(), headers=(), rows=()):
    return dict(title=title, paragraphs=list(paragraphs), headers=list(headers), rows=list(rows))


def _pack_metadata(source):
    pack = source.get('pack')
    if pack is None:
        return [('Configuration', 'Custom reference agents')]
    if not isinstance(pack, dict) or not isinstance(pack.get('roles'), dict) or len(pack['roles']) > 8:
        raise ValueError('Invalid pack metadata')
    roles = [f'{_text(role, 80)}: {_count(count)}' for role, count in pack['roles'].items()]
    return [('Industry pack', _text(pack.get('name'), 80)), ('Role allocation', ' · '.join(roles))]


def _replay_document(source):
    mode, ticks = source.get('mode'), source.get('ticks')
    if (source.get('schema_version') not in (1, 2) or mode not in ('regression', 'classification')
            or not isinstance(ticks, list) or not 1 <= len(ticks) <= 512):
        raise ValueError('Expected a Phase 23 replay report')
    agent_count = _count(source.get('agent_count'))
    if agent_count == 0:
        raise ValueError('Replay must include agents')
    metrics = source.get('metrics')
    if not isinstance(metrics, dict):
        raise ValueError('Replay metrics are required')
    labeled = _count(metrics.get('labeled_ticks'), 512)
    scored = _count(metrics.get('scored_ticks'), 512)
    if not scored <= labeled <= len(ticks) or metrics.get('ticks') != len(ticks):
        raise ValueError('Replay coverage counts do not match the timeline')
    coverage = _percent(metrics.get('coverage'))
    primary = ('Mean absolute error', _value(metrics.get('mae'))) if mode == 'regression' else (
        'Scored accuracy', _percent(metrics.get('accuracy')))
    rows, previous = [], None
    for tick in ticks:
        if not isinstance(tick, dict) or not isinstance(tick.get('consensus'), dict):
            raise ValueError('Invalid replay tick')
        now, micros = timestamp(tick.get('timestamp'))
        _, available = timestamp(tick.get('outcome_timestamp'))
        if available <= micros or (previous is not None and micros <= previous):
            raise ValueError('Invalid chronological replay data')
        previous = micros
        predicted, actual = tick['consensus'].get('prediction'), tick.get('actual')
        for value in (predicted, actual):
            if value is not None:
                _number(value, optional=False) if mode == 'regression' else _text(value, 64)
        error = None if predicted is None or actual is None else predicted - actual if mode == 'regression' else int(predicted != actual)
        display_time = now.removesuffix('Z').replace('T', ' ').replace('.000000', '')
        rows.append([display_time, _value(predicted), _value(actual), _value(error), _percent(tick['consensus'].get('participation'))])
    metric_labels = {'mae':'Mean absolute error', 'rmse':'Root mean square error', 'bias':'Mean signed error',
                     'accuracy':'Scored accuracy', 'overall_accuracy':'Accuracy including abstentions',
                     'brier_score':'Brier score', 'mean_divergence':'Mean agent disagreement',
                     'mean_agent_confidence':'Mean stated confidence'}
    for key in metric_labels:
        if key in metrics:
            _number(metrics[key])
    metric_rows = [[label, _percent(metrics[key]) if 'accuracy' in key else _value(metrics[key])]
                   for key, label in metric_labels.items() if key in metrics]
    sections = [
        _section('Executive summary', paragraphs=[
            f'The historical replay evaluated {len(ticks)} decision ticks with {agent_count} reference agents per tick. '
            f'{scored} ticks received a consensus prediction and an available historical outcome. '
            f'Coverage of labeled ticks was {coverage}.',
            'Results measure this supplied historical sample. Reference predictors and configured confidence do not establish future forecast quality.']),
        _section('Performance', headers=['Measure', 'Result'], rows=metric_rows),
        _section('Decision timeline', paragraphs=[
            'Divergence Delta is predicted minus actual for regression, or 0/1 mismatch for classification. All times are UTC.'],
            headers=['Decision time', 'Consensus', 'Historical outcome', 'Divergence Delta', 'Participation'], rows=rows)]
    branches = source.get('branches', [])
    if not isinstance(branches, list) or len(branches) > 8:
        raise ValueError('Invalid Nexus branches')
    branch_rows = []
    for branch in branches:
        if not isinstance(branch, dict) or not isinstance(branch.get('metrics'), dict):
            raise ValueError('Invalid Nexus metrics')
        branch_rows.append([_text(branch.get('timeline'), 80), str(_count(branch.get('fork_tick'), len(ticks)-1)),
            _value(branch['metrics'].get('mae')) if mode == 'regression' else _percent(branch['metrics'].get('accuracy'))])
    if branches:
        sections.append(_section('Nexus scenario comparison', paragraphs=[
            'These alternative timelines are compared with the historical reference. Actual counterfactual outcomes are unknown. '
            'Scenario comparisons do not train agent credibility.'],
            headers=['Timeline', 'Fork tick (zero-based)', primary[0]], rows=branch_rows))
    evolution = source.get('evolution', [])
    if not isinstance(evolution, list) or len(evolution) > 256:
        raise ValueError('Invalid agent evolution')
    changes = []
    for row in evolution:
        if not isinstance(row, dict):
            raise ValueError('Invalid agent evolution row')
        before, after = row.get('starting_credibility'), row.get('agent_credibility_score')
        _percent(before); _percent(after)
        if before is None or after is None:
            raise ValueError('Missing credibility scores')
        changes.append((after-before, _text(row.get('persona'), 80), before, after, _count(row.get('samples'), 512)))
    if changes:
        ordered = sorted(changes, key=lambda row: (-row[0], row[1]))
        selected = ordered if len(ordered) <= 20 else ordered[:10] + ordered[-10:]
        sections.append(_section('Agent credibility', paragraphs=[
            f'{len(changes)} personas evaluated; {sum(row[0] > 0 for row in changes)} promoted and '
            f'{sum(row[0] < 0 for row in changes)} demoted. Showing {len(selected)} entries spanning the strongest and weakest changes. '
            'Scores project this run onto its point-in-time starting evidence; they are not probabilities of correctness.'],
            headers=['Persona', 'Starting score', 'Projected score', 'Scored samples'],
            rows=[[name, _value(before), _value(after), str(samples)] for _, name, before, after, samples in selected]))
    provenance = [('Decision period (UTC)', ticks[0]['timestamp'] + ' — ' + ticks[-1]['timestamp']),
                  ('Mode', mode), ('Agents per tick', str(agent_count)), *_pack_metadata(source)]
    for key, label in [('dataset_sha256','Dataset fingerprint'), ('graph_sha256','Graph fingerprint'),
                       ('predictor_sha256','Predictor fingerprint'), ('credibility_as_of','Credibility cutoff')]:
        if key in source:
            provenance.append((label, _text(source[key], 100)))
    sections.append(_section('Method & provenance', paragraphs=[
        'Agent inputs are projected at each historical decision. Outcomes are released at their availability time. '
        'Credibility weights are frozen from evidence available at replay start; only baseline outcomes update the ledger. '
        'The full local JSON replay retains the ordered forecasts and detailed scenario traces.'],
        headers=['Reference', 'Value'], rows=provenance))
    return dict(kind='Historical replay', cards=[('Decision ticks', str(len(ticks))), primary, ('Labeled coverage', coverage)], sections=sections)


def _evaluation_document(source):
    """Phase 26 held-out evaluation: reliability or coverage, baseline skill and scope."""
    mode, dataset, folds = source.get('parameters', {}).get('mode'), source.get('dataset'), source.get('folds')
    aggregate = source.get('aggregate')
    if (source.get('schema_version') != 1 or mode not in ('regression', 'classification')
            or not isinstance(dataset, dict) or not isinstance(aggregate, dict)
            or not isinstance(folds, list) or not 1 <= len(folds) <= 8):
        raise ValueError('Expected a Phase 26 held-out evaluation report')
    metrics, baselines, skills = aggregate.get('metrics'), aggregate.get('baselines'), aggregate.get('skill')
    if not all(isinstance(item, dict) for item in (metrics, baselines, skills)) or set(baselines) != set(skills):
        raise ValueError('Evaluation metrics are required')
    version, rows = _text(dataset.get('dataset_version'), 16), _count(dataset.get('rows'), 10000)
    labeled, scored = _count(metrics.get('labeled_ticks'), 10000), _count(metrics.get('scored_ticks'), 10000)
    if scored > labeled:
        raise ValueError('Evaluation coverage counts are inconsistent')
    labels = {'mae': 'Mean absolute error', 'rmse': 'Root mean square error', 'bias': 'Mean signed error',
              'accuracy': 'Held-out accuracy', 'brier_score': 'Brier score (raw probabilities)',
              'brier_top_label_raw': 'Top-label Brier, raw confidence',
              'brier_top_label_calibrated': 'Top-label Brier, calibrated', 'ece_raw': 'Expected calibration error, raw',
              'ece_calibrated': 'Expected calibration error, calibrated', 'mce_raw': 'Maximum calibration error, raw',
              'mce_calibrated': 'Maximum calibration error, calibrated', 'coverage': 'Scored coverage of labeled ticks'}
    performance = []
    for key, label in labels.items():
        if key in metrics:
            _number(metrics[key])
            performance.append([label, _percent(metrics[key]) if key in ('accuracy', 'coverage') else _value(metrics[key])])
    skill_rows = []
    for name in sorted(baselines):
        values, gains = baselines[name], skills[name]
        if not isinstance(values, dict) or not isinstance(gains, dict):
            raise ValueError('Invalid evaluation baseline')
        _count(values.get('ticks'), 10000)
        for key, gain in sorted(gains.items()):
            measure = {'mae_skill': 'mae', 'rmse_skill': 'rmse', 'brier_skill': 'brier_score',
                       'accuracy_difference': 'accuracy'}.get(key)
            if measure is None:
                raise ValueError('Unknown evaluation skill measure')
            _number(gain)
            skill_rows.append([_text(name, 40).replace('_', ' '), measure.replace('_', ' '),
                               _value(metrics.get(measure)), _value(_number(values.get(measure))), _value(gain)])
    primary = ('Held-out MAE', _value(metrics.get('mae'))) if mode == 'regression' else (
        'Held-out accuracy', _percent(metrics.get('accuracy')))
    scope = ('This calibration applies only to this dataset version and the evaluation window(s) reported here. '
             'It is not a general guarantee of calibration or accuracy. Synthetic fixtures do not establish real-world accuracy.')
    sections = [
        _section('Executive summary', paragraphs=[
            f'Held-out evaluation of dataset version {version} ({rows} rows) across {len(folds)} chronological fold(s). '
            f'{scored} of {labeled} labeled evaluation ticks received a consensus prediction.', scope]),
        _section('Held-out performance', headers=['Measure', 'Result'], rows=performance),
        _section('Baseline skill', paragraphs=[
            'Skill is 1 − swarm/baseline for error measures and the difference for accuracy. '
            '"Not available" means undefined, for example a zero baseline error.'],
            headers=['Baseline', 'Measure', 'Swarm', 'Baseline', 'Skill'], rows=skill_rows)]
    if mode == 'regression':
        conformal = metrics.get('conformal')
        if not isinstance(conformal, list) or len(conformal) > 8:
            raise ValueError('Invalid conformal coverage')
        sections.append(_section('Conformal interval coverage', paragraphs=[
            'Interval radii were fitted on each calibration window and frozen before the held-out window.'],
            headers=['Nominal level', 'Empirical coverage', 'Mean interval width'],
            rows=[[_percent(row.get('nominal')), _percent(row.get('empirical_coverage')), _value(_number(row.get('mean_width')))]
                  for row in conformal]))
    else:
        for key, title in (('reliability_raw', 'Reliability before calibration'),
                           ('reliability_calibrated', 'Reliability after frozen calibration')):
            table = metrics.get(key)
            if not isinstance(table, list) or len(table) != 10:
                raise ValueError('Invalid reliability table')
            sections.append(_section(title, headers=['Confidence bin', 'Ticks', 'Mean predicted', 'Observed accuracy'],
                rows=[[f'{_value(_number(row.get("lower"), optional=False))}–{_value(_number(row.get("upper"), optional=False))}',
                       str(_count(row.get('count'), 10000)), _percent(row.get('mean_predicted')),
                       _percent(row.get('observed_accuracy'))] for row in table]))
    fold_rows = []
    for fold in folds:
        if not isinstance(fold, dict) or not isinstance(fold.get('calibration'), dict) or not isinstance(fold.get('evaluation'), dict):
            raise ValueError('Invalid evaluation fold')
        windows = []
        for window in (fold['calibration'], fold['evaluation']):
            start, end = timestamp(window.get('first_decision'))[0], timestamp(window.get('last_decision'))[0]
            windows.append(start + ' — ' + end)
        fold_rows.append([str(_count(fold.get('fold'), 8)), *windows, str(_count(fold.get('purged_rows'), 10000)),
                          timestamp(fold.get('credibility_as_of'))[0]])
    sections.append(_section('Chronological folds', paragraphs=[
        'Calibration windows precede evaluation windows; every calibration outcome is available before evaluation begins. '
        'Credibility is frozen at the end of each calibration window. All times are UTC.'],
        headers=['Fold', 'Calibration decisions', 'Evaluation decisions', 'Purged rows', 'Credibility frozen at'], rows=fold_rows))
    provenance = [('Dataset version', version), ('Dataset SHA-256', _text(dataset.get('sha256'), 64)), ('Mode', mode)]
    for key, label in (('predictor_sha256', 'Predictor fingerprint'), ('agents_sha256', 'Agent configuration fingerprint')):
        if key in source['parameters']:
            provenance.append((label, _text(source['parameters'][key], 64)))
    provenance.append(('Report SHA-256', _text(source.get('report_sha256'), 64)))
    sections.append(_section('Method & provenance', paragraphs=[
        'Rows are never shuffled. Calibration maps are fitted on calibration-window replay ticks only. '
        'Baselines use only labels whose outcome time precedes the predicted tick.'],
        headers=['Reference', 'Value'], rows=provenance))
    return dict(kind='Held-out evaluation', cards=[('Dataset version', version), primary, ('Folds', str(len(folds)))],
                sections=sections)


def _live_document(source):
    if source.get('schema_version') != 1 or source.get('kind') != 'swarm_simulation':
        raise ValueError('Expected a live swarm simulation result')
    total, completed = _count(source.get('agent_count')), _count(source.get('completed_agents'))
    failed = _count(source.get('failed_agents'))
    if total != 256 or completed + failed != total:
        raise ValueError('Invalid live swarm participation counts')
    status, consensus, results = source.get('status'), source.get('consensus'), source.get('results')
    if (status not in ('complete', 'partial', 'timed_out', 'cancelled', 'failed') or not isinstance(consensus, dict)
            or not isinstance(results, list) or len(results) != total
            or consensus.get('position') not in ('support', 'oppose', 'uncertain')):
        raise ValueError('Invalid live swarm result')
    coverage, participation = _percent(consensus.get('coverage')), _percent(consensus.get('participation'))
    votes = consensus.get('weighted_votes')
    if not isinstance(votes, dict) or set(votes) != {'support', 'oppose', 'uncertain'}:
        raise ValueError('Invalid consensus votes')
    for weight in votes.values():
        if _number(weight, optional=False) < 0:
            raise ValueError('Negative vote weight')
    sections = [
        _section('Executive summary', paragraphs=[
            f'The swarm position is {consensus["position"]}. {completed} of {total} personas returned valid assessments; '
            f'{failed} were unavailable or invalid. Run status: {status}.',
            'This consensus measures stated agreement across analytical roles. No historical outcomes were supplied, so accuracy is not scored.']),
        _section('Decision brief', paragraphs=[_text(source.get('brief'), 12000)]),
        _section('Consensus & participation', headers=['Measure', 'Result'], rows=[
            ['Valid assessment coverage', coverage], ['Non-abstaining participation', participation],
            ['Largest weighted vote share', _percent(consensus.get('winning_share'))],
            ['Weighted vote tie', 'Yes' if consensus.get('tied') else 'No'],
            *[[position.title() + ' vote weight', _value(weight)] for position, weight in votes.items()]])]
    representatives, risks, count, identities = {}, [], 0, set()
    ballots = []
    for row in results:
        if not isinstance(row, dict):
            raise ValueError('Invalid live assessment')
        identity, role = _text(row.get('id'), 64), _text(row.get('role'), 80)
        if identity in identities:
            raise ValueError('Duplicate live persona')
        identities.add(identity)
        assessment = row.get('assessment')
        if assessment is None:
            continue
        if not isinstance(assessment, dict) or assessment.get('position') not in ('support', 'oppose', 'uncertain'):
            raise ValueError('Invalid persona assessment')
        count += 1
        confidence = _number(assessment.get('confidence'), optional=False)
        _percent(confidence)
        credibility = _number(row.get('credibility_weight', 1.), optional=False)
        if not 0 <= credibility <= 1:
            raise ValueError('Invalid persona credibility')
        weight = confidence * credibility
        if row.get('vote_weight', weight) != weight:
            raise ValueError('Vote weight does not match persona evidence')
        ballots.append((assessment['position'], weight))
        summary = _text(assessment.get('summary'), 1600)
        candidate = (confidence, identity, assessment['position'], summary)
        if role not in representatives or (-confidence, identity) < (-representatives[role][0], representatives[role][1]):
            representatives[role] = candidate
        items = assessment.get('risks')
        if not isinstance(items, list) or len(items) > 6:
            raise ValueError('Invalid assessment risks')
        for risk in items:
            risk = _text(risk, 240)
            if risk not in risks:
                risks.append(risk)
    if count != completed or len(representatives) > 8:
        raise ValueError('Assessment counts do not match the result')
    expected_votes = {position: math.fsum(weight for choice, weight in ballots if choice == position) for position in votes}
    weight_sum = math.fsum(expected_votes.values())
    leaders = [position for position, weight in expected_votes.items() if weight == max(expected_votes.values())] if weight_sum else []
    expected_position = leaders[0] if len(leaders) == 1 else 'uncertain'
    expected_share = max(expected_votes.values()) / weight_sum if weight_sum else None
    if (votes != expected_votes or consensus['position'] != expected_position
            or consensus.get('winning_share') != expected_share or consensus.get('tied') != (len(leaders) > 1)
            or consensus.get('coverage') != count / total
            or consensus.get('participation') != sum(weight > 0 for _, weight in ballots) / total
            or (status == 'complete' and completed != total)):
        raise ValueError('Consensus does not match the supplied assessments')
    sections.append(_section('Representative role assessments', paragraphs=[
        'One assessment per role, selected by stated confidence with a stable persona-ID tie-break. These are individual views, not verified facts.'],
        headers=['Role / persona', 'Position', 'Assessment'],
        rows=[[role + ' / ' + identity, position, summary] for role, (_, identity, position, summary) in representatives.items()]))
    sections.append(_section('Issues to resolve', paragraphs=[
        f'{len(risks)} distinct issues were raised. Showing the first {min(12, len(risks))} in persona order.'] +
        (risks[:12] if risks else ['No issues were supplied by valid assessments.'])))
    sections.append(_section('Method & configuration', paragraphs=[
        '256 configured personas share the existing bounded scheduler. Confidence-weighted votes use only valid structured assessments. '
        'Invalid responses and unavailable workers abstain. Partial or timed-out runs are reported explicitly.'],
        headers=['Reference', 'Value'], rows=_pack_metadata(source)))
    return dict(kind='Live swarm simulation', cards=[('Swarm position', consensus['position'].title()),
                ('Valid assessments', f'{completed} / {total}'), ('Run status', status.replace('_', ' ').title())], sections=sections)


def _markdown(document):
    def safe(value):
        value = html.escape(str(value), quote=False).replace('\\', '\\\\')
        for character in ('`', '*', '_', '{', '}', '[', ']', '(', ')', '#', '+', '-', '!', '|'):
            value = value.replace(character, '\\' + character)
        return ' '.join(value.split())
    lines = ['# ' + safe(document['title']), '',
             '**MAXIMUS CORE v1.0** · ' + safe(document['kind']), '',
             safe(document['audience']) + ' · ' + safe(document['classification']), '',
             '| Overview | Result |', '| --- | --- |']
    lines.extend('| ' + safe(key) + ' | ' + safe(value) + ' |' for key, value in document['cards'])
    for section in document['sections']:
        lines += ['', '## ' + section['title'], '']
        for paragraph in section['paragraphs']:
            lines += [safe(paragraph), '']
        if section['headers']:
            lines += ['| ' + ' | '.join(map(safe, section['headers'])) + ' |',
                      '| ' + ' | '.join('---' for _ in section['headers']) + ' |']
            lines.extend('| ' + ' | '.join(map(safe, row)) + ' |' for row in section['rows'])
    lines += ['', 'Report reference: ' + document['reference'], '']
    return '\n'.join(lines)


REPORT_CSS = '''
:root{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:#202b38;background:#edf0f3;font-size:15px}
*{box-sizing:border-box}body{margin:0;padding:48px 20px}article{max-width:1040px;margin:auto;background:white;padding:56px 64px;border-top:5px solid #247a78;box-shadow:0 12px 48px #24314512}
.brand{font-size:11px;letter-spacing:2.5px;font-weight:700;color:#426068}.eyebrow{margin:36px 0 12px;font-size:12px;text-transform:uppercase;letter-spacing:1.5px;color:#567078}
h1{font-size:38px;line-height:1.15;letter-spacing:-1px;margin:0 0 20px;font-weight:600;overflow-wrap:anywhere}.meta{color:#667380;font-size:12px;padding-bottom:24px;border-bottom:1px solid #dce3e8}
.cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:28px 0 38px}.card{background:#f4f7f8;border:1px solid #e4ebed;border-radius:6px;padding:18px}.card small{display:block;color:#5c6d75;font-size:11px;margin-bottom:9px}.card strong{font-size:23px;font-weight:600;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
section{margin-top:32px}h2{font-size:18px;font-weight:600;margin:0 0 14px;border-bottom:1px solid #dce3e8;padding-bottom:10px}p{line-height:1.7;color:#465563;margin:0 0 12px;overflow-wrap:anywhere}
.table-wrap{overflow-x:auto}table{width:100%;border-collapse:collapse;margin:16px 0;font-size:12px;line-height:1.55;table-layout:fixed}th{text-align:left;background:#edf3f4;font-size:11px;color:#36555b}td,th{padding:10px 12px;border-bottom:1px solid #e2e8eb;vertical-align:top;overflow-wrap:anywhere}tr:nth-child(even) td{background:#fafbfc}td{font-variant-numeric:tabular-nums}footer{margin-top:36px;padding-top:16px;border-top:1px solid #dce3e8;font-size:10px;color:#647580;overflow-wrap:anywhere}
@media(max-width:640px){body{padding:12px}article{padding:28px 20px}h1{font-size:29px}.cards{grid-template-columns:1fr}.card{padding:14px}td,th{padding:8px 6px}}
@page{size:A4;margin:18mm}@media print{:root{background:white;font-size:10pt}body{padding:0}article{max-width:none;padding:0;box-shadow:none}h1{font-size:26pt}.cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));margin:18px 0}.card{break-inside:avoid}h2{break-after:avoid}tr{break-inside:avoid}thead{display:table-header-group}.table-wrap{overflow:visible}table{font-size:8pt}footer{font-size:8pt}}
'''


def _html(document):
    def safe(value):
        return html.escape(str(value), quote=True)
    sections = []
    for section in document['sections']:
        body = ''.join('<p>' + safe(text) + '</p>' for text in section['paragraphs'])
        if section['headers']:
            head = ''.join('<th scope="col">' + safe(label) + '</th>' for label in section['headers'])
            rows = ''.join('<tr>' + ''.join('<td>' + safe(value) + '</td>' for value in row) + '</tr>' for row in section['rows'])
            body += '<div class="table-wrap"><table><thead><tr>' + head + '</tr></thead><tbody>' + rows + '</tbody></table></div>'
        sections.append('<section><h2>' + safe(section['title']) + '</h2>' + body + '</section>')
    cards = ''.join('<div class="card"><small>' + safe(label) + '</small><strong>' + safe(value) + '</strong></div>' for label, value in document['cards'])
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">'
        '<meta name="referrer" content="no-referrer"><title>' + safe(document['title']) + '</title><style>' + REPORT_CSS + '</style></head><body><article>'
        '<header><div class="brand">MAXIMUS CORE / v1.0</div><div class="eyebrow">' + safe(document['kind']) + '</div><h1>' + safe(document['title']) + '</h1>'
        '<div class="meta">' + safe(document['audience']) + ' · ' + safe(document['classification']) + '</div></header><div class="cards">' + cards + '</div>' + ''.join(sections) +
        '<footer>Prepared locally with MAXIMUS Core · Report reference ' + document['reference'] + '</footer></article></body></html>\n')


class ExportEngine:
    def export(self, source, *, title='Executive Scenario Review', audience='Leadership review',
               classification='Confidential · Local analysis', formats=('md', 'html'), output_dir=EXPORT_ROOT,
               incognito=False):
        """Accept a result dict, ReplayEngine envelope, or project-local JSON path.

        Exports are explicit. Private results cannot be persisted through this API.
        The output directory is atomic, immutable and confined to data/exports.
        """
        if incognito:
            raise ValueError('Incognito results cannot be exported')
        if isinstance(source, (str, Path)):
            path = project_path(source)
            if path.suffix.lower() != '.json':
                raise ValueError('Export input must be a JSON result')
            with path.open('rb') as stream:
                raw = stream.read(MAX_INPUT_BYTES + 1)
            if len(raw) > MAX_INPUT_BYTES:
                raise ValueError('Export input exceeds 16 MiB')
            source = json.loads(raw, object_pairs_hook=_unique_object)
        if not isinstance(source, dict) or source.get('incognito'):
            raise ValueError('A non-private simulation result is required')
        if 'report' in source:
            source = source['report']
        if not isinstance(source, dict) or source.get('incognito'):
            raise ValueError('A non-private simulation result is required')
        try:
            encoded = canonical(source)
        except (ValueError, TypeError, RecursionError) as error:
            raise ValueError('Result must be finite JSON data') from error
        if len(encoded.encode()) > MAX_INPUT_BYTES:
            raise ValueError('Export input exceeds 16 MiB')
        # Detach from mutable caller state before validation/rendering.
        source = json.loads(encoded)
        formats = (formats,) if isinstance(formats, str) else tuple(formats)
        if not formats or len(formats) != len(set(formats)) or set(formats) - {'md', 'html'}:
            raise ValueError('Select md and/or html export formats')
        directory = project_path(output_dir)
        if not directory.is_relative_to(project_path(EXPORT_ROOT)):
            raise ValueError('Exports must stay inside data/exports')
        document = (_live_document(source) if source.get('kind') == 'swarm_simulation' else
                    _evaluation_document(source) if source.get('kind') == 'held_out_evaluation' else
                    _replay_document(source))
        document.update(title=_text(title, 160), audience=_text(audience, 160), classification=_text(classification, 160))
        identity = hashlib.sha256(canonical({'source':source, 'document':document, 'formats':sorted(formats), 'export_schema':1}).encode()).hexdigest()
        document['reference'] = identity
        files = {}
        for extension in formats:
            body = _markdown(document) if extension == 'md' else _html(document)
            if len(body.encode()) > MAX_EXPORT_BYTES:
                raise ValueError('Rendered export exceeds 8 MiB')
            files['report.' + extension] = body
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / ('export-' + identity)
        if target.exists() or target.is_symlink():
            if target.is_symlink() or not target.is_dir() or any(
                (target / name).is_symlink() or not (target / name).is_file()
                or (target / name).read_text(encoding='utf-8') != body for name, body in files.items()):
                raise ValueError('Existing export differs; refusing to overwrite it')
        else:
            with tempfile.TemporaryDirectory(prefix='.export-', dir=directory) as temporary:
                staging = Path(temporary)
                for name, body in files.items():
                    descriptor = os.open(staging / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                    with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
                        stream.write(body)
                staging.rename(target)
        return {extension + '_path': str(target / ('report.' + extension)) for extension in formats}


def export_report(source, **options):
    return ExportEngine().export(source, **options)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', help='Project-local live swarm result, replay or evaluation report JSON')
    parser.add_argument('--title', default='Executive Scenario Review')
    parser.add_argument('--format', choices=('md', 'html'), action='append', dest='formats')
    args = parser.parse_args()
    print(canonical(export_report(args.source, title=args.title, formats=args.formats or ('md', 'html'))))


if __name__ == '__main__':
    main()
