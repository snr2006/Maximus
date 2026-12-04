"""Point-in-time replay, isolated deterministic agents and local accuracy reports."""

import argparse
import asyncio
from dataclasses import asdict, dataclass
import hashlib
import html
import json
import math
import os
from pathlib import Path
import platform
import tempfile
import time

from core.live_replay import LiveReplayLedger
from core.graph_memory import GRAPH_PATH, GraphMemory, GraphContextError
from core.ingestion import DataIngestionEngine, PROJECT_ROOT, _cell, canonical, project_path, timestamp
from core.credibility import CREDIBILITY_PATH, MULTIPLIER_CEILING, MULTIPLIER_FLOOR, CredibilityStore, credibility
from core.replay_telemetry import ReplayTelemetry
from core.swarm import MAX_AGENTS
from core.swarm_packs import load_pack
from utils.sandbox import SandboxManager

REPORT_ROOT = PROJECT_ROOT / 'data' / 'reports'
MAX_REPLAY_TICKS = 512
MAX_CONTEXT_BYTES = 40000
MAX_REPORT_BYTES = 16 * 1024 * 1024
BATCH_SIZE = 16
MAX_BRANCHES = 8
_AGENT_SOURCE = Path(__file__).with_name('replay_agents.py').read_text(encoding='utf-8')


class ReplayExecutionError(RuntimeError):
    pass


@dataclass(frozen=True)
class AgentSpec:
    strategy: str = 'last'
    window: int = 1
    confidence: float = .5
    graph_node: str = ''
    persona: str = ''


def _number(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value) and abs(value) <= 1e100
    except OverflowError:
        return False


def _check_context_times(value, cutoff):
    """Reject explicit future timestamps even inside selected scalar graph properties."""
    if isinstance(value, str):
        try:
            _, when = timestamp(value)
        except (ValueError, OverflowError):
            return
        if when > cutoff:
            raise ReplayExecutionError('Replay context contains a future timestamp')
    elif isinstance(value, dict):
        for key, child in value.items():
            _check_context_times(key, cutoff)
            _check_context_times(child, cutoff)
    elif isinstance(value, list):
        for child in value:
            _check_context_times(child, cutoff)


def _valid_prediction(value, mode):
    return _number(value) if mode == 'regression' else isinstance(value, str) and 0 < len(value) <= 64


def consensus(forecasts, mode, weights=None, multipliers=None):
    """Confidence × frozen credibility weights × reliability multipliers, with deterministic tie breaking.

    ``weights`` are legacy scores in (0, 1]. ``multipliers`` are the separate live-evidence reliability
    multipliers (neutral 1.0, bounded 0.5..1.5); they are validated on their own scale and applied exactly once.
    """
    weights = [1.] * len(forecasts) if weights is None else weights
    if len(weights) != len(forecasts) or any(not _number(w) or not 0 < w <= 1 for w in weights):
        raise ValueError('Invalid credibility weights')
    multipliers = [1.] * len(forecasts) if multipliers is None else multipliers
    if len(multipliers) != len(forecasts) or any(
            not _number(m) or not MULTIPLIER_FLOOR <= m <= MULTIPLIER_CEILING for m in multipliers):
        raise ValueError('Invalid reliability multipliers')
    participating = [(value, confidence, weight * multiplier)
                     for ((value, confidence), weight), multiplier in zip(zip(forecasts, weights), multipliers)
                     if value is not None and confidence > 0]
    valid = [(value, confidence * weight) for value, confidence, weight in participating]
    participation = len(valid) / len(forecasts) if forecasts else 0
    result = {'prediction': None, 'participation': participation, 'valid_agents': len(valid),
              'agent_confidence': None, 'consensus_confidence': None, 'divergence': None}
    if not valid:
        return result
    total = math.fsum(confidence for _, confidence in valid)
    mean_confidence = math.fsum(confidence for _, confidence, _ in participating) / len(valid)
    result['agent_confidence'] = mean_confidence
    if mode == 'regression':
        prediction = math.fsum(value * (weight / total) for value, weight in valid)
        result.update(prediction=prediction,
            divergence=math.sqrt(math.fsum((weight / total) * (value - prediction) ** 2
                                          for value, weight in valid)),
            consensus_confidence=mean_confidence * participation)
    else:
        labels = sorted({value for value, _ in valid})
        probabilities = {label: math.fsum(weight for value, weight in valid if value == label) / total
                         for label in labels}
        prediction = min(labels, key=lambda label: (-probabilities[label], label))
        share = probabilities[prediction]
        result.update(prediction=prediction, divergence=1 - share, probabilities=probabilities,
                      consensus_confidence=mean_confidence * participation * share)
    return result


def score_ticks(ticks, mode):
    labeled = [tick for tick in ticks if tick['actual'] is not None]
    scored = [tick for tick in labeled if tick['consensus']['prediction'] is not None]
    result = {'ticks': len(ticks), 'labeled_ticks': len(labeled), 'scored_ticks': len(scored),
              'coverage': len(scored) / len(labeled) if labeled else None}
    if mode == 'regression':
        errors = [tick['consensus']['prediction'] - tick['actual'] for tick in scored]
        result.update(mae=math.fsum(abs(error) / len(errors) for error in errors) if errors else None,
                      rmse=math.sqrt(math.fsum(error ** 2 / len(errors) for error in errors)) if errors else None,
                      bias=math.fsum(error / len(errors) for error in errors) if errors else None)
    else:
        correct = sum(tick['actual'] == tick['consensus']['prediction'] for tick in scored)
        confusion = {}
        brier = []
        for tick in scored:
            actual, prediction = tick['actual'], tick['consensus']['prediction']
            confusion.setdefault(actual, {})[prediction] = confusion.get(actual, {}).get(prediction, 0) + 1
            probabilities = tick['consensus']['probabilities']
            brier.append(math.fsum((probabilities.get(label, 0) - int(label == actual)) ** 2
                                  for label in sorted(set(probabilities) | {actual})))
        result.update(accuracy=correct / len(scored) if scored else None,
                      overall_accuracy=correct / len(labeled) if labeled else None,
                      brier_score=math.fsum(value / len(brier) for value in brier) if brier else None,
                      confusion_matrix=confusion)
    for source, destination in [('divergence', 'mean_divergence'), ('agent_confidence', 'mean_agent_confidence')]:
        values = [tick['consensus'][source] for tick in ticks if tick['consensus'][source] is not None]
        result[destination] = math.fsum(value / len(values) for value in values) if values else None
    return result


class ReplayEngine:
    def __init__(self, *, agents=None, agent_count=256, mode='regression', seed=0,
                 history_limit=32, graph_limit=64, graph=None, tick_timeout=10.0, run_timeout=120.0,
                 credibility_path=None, telemetry_path=Path('/tmp/maximus.sock'), pack=None):
        if mode not in ('regression', 'classification'):
            raise ValueError('Mode must be regression or classification')
        if type(agent_count) is not int or not 1 <= agent_count <= MAX_AGENTS:
            raise ValueError('Replay supports 1–256 agents')
        if type(seed) is not int or not 0 <= seed < 2**63:
            raise ValueError('Invalid deterministic seed')
        if any(type(value) is not int or not 1 <= value <= 128 for value in (history_limit, graph_limit)):
            raise ValueError('Invalid context window')
        if any(type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= maximum
               for value, maximum in ((tick_timeout, 30), (run_timeout, 3600))):
            raise ValueError('Invalid execution deadline')
        self.pack = None
        if pack is not None:
            if agents is not None or agent_count != 256:
                raise ValueError('Industry packs define their own 256 agents')
            configuration = load_pack(pack)
            self.pack = configuration.metadata()
            agents = [AgentSpec(strategy=agent.regression_strategy if mode == 'regression' else agent.classification_strategy,
                                window=agent.window, confidence=agent.confidence, persona=agent.id)
                      for agent in configuration.agents]
        if agents is None:
            agents = [AgentSpec('majority' if mode == 'classification' else ('last','mean','trend')[i % 3],
                                i % history_limit + 1) for i in range(agent_count)]
        self.agents = tuple(agents)
        if not 1 <= len(self.agents) <= MAX_AGENTS:
            raise ValueError('Replay supports 1–256 agent specifications')
        for agent in self.agents:
            if (not isinstance(agent, AgentSpec) or agent.strategy not in {'last','mean','trend','majority','graph'}
                    or type(agent.window) is not int or not 1 <= agent.window <= 128
                    or not _number(agent.confidence) or not 0 <= agent.confidence <= 1
                    or not isinstance(agent.graph_node, str) or len(agent.graph_node) > 256
                    or not isinstance(agent.persona, str) or len(agent.persona) > 64
                    or (agent.strategy == 'graph' and not agent.graph_node)
                    or (mode == 'regression' and agent.strategy == 'majority')
                    or (mode == 'classification' and agent.strategy in ('mean', 'trend'))):
                raise ValueError('Invalid deterministic agent specification')
        self.mode, self.seed, self.graph = mode, seed, graph
        self.history_limit, self.graph_limit = history_limit, graph_limit
        self.tick_timeout, self.run_timeout = tick_timeout, run_timeout
        self.credibility_path = project_path(credibility_path or CREDIBILITY_PATH)
        self.telemetry_path = telemetry_path
        self._injections, self._running, self._next_tick = [], False, 0
        self._records = ()

    def inject_counterfactual(self, event_data, tick):
        """Queue an independent timeline before a zero-based tick (or exact UTC time).

        Features replace observations at that tick only, then enter branch history.
        Optional graph_nodes persist as versioned scenario nodes. No target overrides
        or executable code are accepted. During a run, only unstarted ticks are valid.
        """
        if (not isinstance(event_data, dict) or not event_data
                or set(event_data) - {'features', 'graph_nodes'}):
            raise ValueError('Counterfactual accepts features and/or graph_nodes only')
        event = json.loads(canonical(event_data))
        features, nodes = event.get('features', {}), event.get('graph_nodes', [])
        if not isinstance(features, dict) or len(features) > 64 or not isinstance(nodes, list) or len(nodes) > 32:
            raise ValueError('Counterfactual exceeds context bounds')
        for name, value in features.items():
            if not isinstance(name, str) or not 1 <= len(name) <= 64:
                raise ValueError('Invalid counterfactual feature')
            _cell(value)
        if any(not isinstance(node, dict) or set(node) != {'id', 'properties'}
               or not isinstance(node['id'], str) or not 1 <= len(node['id']) <= 256
               or not isinstance(node['properties'], dict) for node in nodes):
            raise ValueError('Invalid counterfactual graph node')
        if (not features and not nodes) or len(canonical(event).encode()) > 8192:
            raise ValueError('Empty or oversized counterfactual')
        if type(tick) is int:
            if not 0 <= tick < MAX_REPLAY_TICKS:
                raise ValueError('Invalid counterfactual tick')
        else:
            tick = timestamp(tick)[0]
        if self._running:
            index = self._resolve_tick(tick, self._records)
            if index < self._next_tick:
                raise ValueError('Cannot inject into a tick that has already started')
        identity = 'nexus-' + hashlib.sha256(canonical([tick, event]).encode()).hexdigest()[:16]
        if any(item['id'] == identity for item in self._injections):
            return identity
        if len(self._injections) >= MAX_BRANCHES:
            raise ValueError('At most eight parallel counterfactual timelines are supported')
        self._injections.append({'id': identity, 'tick': tick, 'event': event})
        return identity

    @staticmethod
    def _resolve_tick(tick, records):
        if type(tick) is int and tick < len(records):
            return tick
        for index, record in enumerate(records):
            if record.timestamp == tick:
                return index
        raise ValueError('Counterfactual tick is not in the historical timeline')

    async def _execute_batch(self, view, agents):
        # No complete feed, filename, future target time, DB handle, model context
        # or report path crosses the process boundary. Code is fixed, not model-generated.
        payload = canonical({'view': view, 'agents': agents})
        code = (_AGENT_SOURCE + '\nimport json\n_payload = json.loads(' + repr(payload) + ')\n'
                'print(json.dumps(predict_batch(_payload["view"], _payload["agents"]),'
                'ensure_ascii=False, allow_nan=False, separators=(",", ":")))\n')
        sandbox = SandboxManager(workspace_root=PROJECT_ROOT / 'build' / 'replay-workers')
        receipt = await sandbox.execute_python(code, timeout=max(.001, self.tick_timeout - .1))
        if receipt.get('error') or receipt['exit_code'] != 0 or receipt['timed_out']:
            raise ReplayExecutionError('A replay worker failed; no accuracy report was published')
        try:
            predictions = json.loads(receipt['stdout'])
            if not isinstance(predictions, list) or len(predictions) != len(agents):
                raise ValueError('Wrong prediction count')
            for pair in predictions:
                if (not isinstance(pair, list) or len(pair) != 2
                        or (pair[0] is not None and not _valid_prediction(pair[0], self.mode))
                        or not _number(pair[1]) or not 0 <= pair[1] <= 1):
                    raise ValueError('Invalid prediction')
            return predictions
        except (ValueError, TypeError, RecursionError) as error:
            raise ReplayExecutionError('Invalid replay prediction receipt') from error

    async def _forecast(self, view, cancelled):
        agents = []
        for index, spec in enumerate(self.agents):
            seed_material = f'{self.seed}:{view["timestamp"]}:{index}'.encode()
            agents.append({**asdict(spec), 'seed': int.from_bytes(hashlib.sha256(seed_material).digest()[:8], 'big')})
        # Classification strings can be up to 64 Unicode characters. Keep their
        # worst-case receipts within the sandbox output limit.
        size = 32 if self.mode == 'regression' else BATCH_SIZE
        batches = iter(range(0, len(agents), size))
        results = [None] * len(agents)
        async def lane():
            for start in batches:
                if cancelled():
                    raise asyncio.CancelledError
                chunk = agents[start:start+size]
                values = await self._execute_batch(view, chunk)
                results[start:start+len(chunk)] = values
        workers = [asyncio.create_task(lane()) for _ in range(min(2, math.ceil(len(agents)/size)))]
        deadline = time.monotonic() + self.tick_timeout
        try:
            pending = set(workers)
            while pending:
                if cancelled():
                    raise asyncio.CancelledError
                wait = deadline-time.monotonic()
                if wait <= 0:
                    raise ReplayExecutionError('Replay tick timed out; no report was published')
                done, pending = await asyncio.wait(pending, timeout=min(.05, wait), return_when=asyncio.FIRST_COMPLETED)
                for item in done:
                    item.result()
            return results
        finally:
            for task in workers:
                task.cancel()
            await asyncio.gather(*workers, return_exceptions=True)

    async def run(self, source, *, feature_columns, signal_field, report_dir=REPORT_ROOT,
                  cancelled=lambda: False, **columns):
        if self._running:
            raise ReplayExecutionError('This replay engine is already running')
        self._running, self._next_tick = True, 0
        try:
            return await self._run(source, feature_columns=feature_columns, signal_field=signal_field,
                                   report_dir=report_dir, cancelled=cancelled, **columns)
        finally:
            self._running, self._records = False, ()

    async def _run(self, source, *, feature_columns, signal_field, report_dir, cancelled, **columns):
        report_dir = project_path(report_dir)
        if not report_dir.is_relative_to(project_path(REPORT_ROOT)):
            raise ValueError('Reports must stay inside data/reports')
        feature_columns = tuple(feature_columns)
        if signal_field not in feature_columns:
            raise ValueError('Signal field must be an explicitly selected feature')
        records = DataIngestionEngine().load(source, feature_columns=feature_columns, **columns)
        self._records = records
        if len(records) > MAX_REPLAY_TICKS:
            raise ValueError('Replay exceeds 512 ticks; split the feed explicitly')
        for record in records:
            if record.actual is not None and not _valid_prediction(record.actual, self.mode):
                raise ValueError('Invalid historical target for the selected mode')
            value = record.features[signal_field]
            if value is not None and not _valid_prediction(value, self.mode):
                raise ValueError('Invalid signal observation for the selected mode')
        for injection in self._injections:
            self._validate_injection(injection, records, feature_columns, signal_field)
        if cancelled():
            raise asyncio.CancelledError
        owned = None
        if self.graph is None:
            owned = GraphMemory(GRAPH_PATH) if GRAPH_PATH.exists() else GraphMemory(':memory:')
        source_graph = self.graph if self.graph is not None else owned
        try:
            baseline_graph = source_graph.fork()
        finally:
            if owned is not None:
                owned.close()
        timelines = [dict(id='baseline', start=0, graph=baseline_graph, ticks=[], history=[], event=None)]
        store = None
        telemetry = ReplayTelemetry(self.telemetry_path)
        predictor_hash = hashlib.sha256(_AGENT_SOURCE.encode()).hexdigest()
        personas = [hashlib.sha256(canonical(dict(spec=asdict(agent), index=index,
                    mode=self.mode, signal=signal_field, seed=self.seed, predictor=predictor_hash)).encode()).hexdigest()
                    for index, agent in enumerate(self.agents)]
        try:
            store = CredibilityStore(self.credibility_path)
            initial = store.snapshot(personas, records[0].time_us)
            weights = [initial[persona]['agent_credibility_score'] for persona in personas]
            graph_fingerprint = baseline_graph.fingerprint()
            async with asyncio.timeout(self.run_timeout):
                for index, record in enumerate(records):
                    if cancelled():
                        raise asyncio.CancelledError
                    # A concurrent caller can still inject at a later, unstarted tick.
                    self._next_tick = index + 1
                    for injection in tuple(self._injections):
                        start = self._validate_injection(injection, records, feature_columns, signal_field)
                        if start == index:
                            timelines.append(dict(id=injection['id'], start=index, event=injection['event'],
                                graph=baseline_graph.fork(), ticks=json.loads(canonical(timelines[0]['ticks'])),
                                history=json.loads(canonical(timelines[0]['history']))))
                    for timeline in timelines:
                        await self._mature(timeline, records, record.time_us, telemetry)
                        features = dict(record.features)
                        event = timeline['event'] if timeline['start'] == index else None
                        if event:
                            features.update(event.get('features', {}))
                        branch = timeline['graph']
                        # Savepoints commit successful ticks only in disposable RAM databases;
                        # every failed/cancelled tick rolls back before its branch is closed.
                        with branch.savepoint(commit=True):
                            for previous_index, previous in enumerate(records[:index]):
                                if previous.actual is None or previous.outcome_us > record.time_us:
                                    continue
                                if timeline['event'] and previous_index >= timeline['start']:
                                    continue  # A counterfactual has no observed post-intervention outcomes.
                                branch.upsert_node('replay:outcome:' + previous.timestamp,
                                    {'decision_timestamp': previous.timestamp, 'actual': previous.actual},
                                    observed_at=previous.outcome_timestamp, available_at=previous.outcome_timestamp)
                            _check_context_times(features, record.time_us)
                            observation_node = features if len(canonical(features).encode()) <= 8192 else {signal_field: features[signal_field]}
                            branch.upsert_node('replay:observation:' + record.timestamp, observation_node,
                                               observed_at=record.timestamp, available_at=record.timestamp)
                            if event:
                                for node in event.get('graph_nodes', []):
                                    branch.upsert_node(node['id'], node['properties'],
                                                      observed_at=record.timestamp, available_at=record.timestamp)
                            try:
                                graph_view = branch.snapshot(record.timestamp, limit=self.graph_limit,
                                    protected_ids=[a.graph_node for a in self.agents if a.strategy == 'graph'],
                                    property_keys=(signal_field,))
                            except GraphContextError as error:
                                raise ReplayExecutionError(str(error)) from error
                            view = {'timestamp': record.timestamp, 'mode': self.mode, 'signal_field': signal_field,
                                    'observation': features, 'history': timeline['history'][-self.history_limit:],
                                    'graph': graph_view}
                            # Check the full selected data before any lossy projection.
                            _check_context_times(view, record.time_us)
                            if len(canonical(view).encode()) > MAX_CONTEXT_BYTES:
                                # Reference predictors consume only the selected signal.
                                # Preserve every signal/history point and disclose pruning.
                                view['history'] = [{'timestamp': row['timestamp'],
                                    'features': {signal_field: row['features'][signal_field]}} for row in view['history']]
                                view['observation'] = {signal_field: features[signal_field]}
                                view['context_compression'] = {'method': 'signal-projection-v1',
                                    'omitted_feature_columns': sorted(set(features) - {signal_field})}
                            encoded = canonical(view)
                            if len(encoded.encode()) > MAX_CONTEXT_BYTES:
                                raise ReplayExecutionError('Replay context exceeds its bound; narrow selected features')
                            _check_context_times(view, record.time_us)
                            forecasts = await self._forecast(view, cancelled)
                            tick = {'timestamp': record.timestamp,
                                    'context_sha256': hashlib.sha256(encoded.encode()).hexdigest(),
                                    'forecasts': forecasts, 'consensus': consensus(forecasts, self.mode, weights)}
                            timeline['ticks'].append(tick)
                            timeline['history'].append({'timestamp': record.timestamp, 'features': features})
                        await self._emit(telemetry, timeline['id'], tick, record.timestamp, 'predicted')
                # Advance the replay clock through remaining label availability, never send
                # these targets to agents. Pending targets can mature out of decision order.
                for cutoff in sorted({row.outcome_us for row in records}):
                    for timeline in timelines:
                        await self._mature(timeline, records, cutoff, telemetry)
                if cancelled():
                    raise asyncio.CancelledError
        except BaseException as error:
            await self._emit(telemetry, 'baseline', {'timestamp': records[0].timestamp, 'consensus': {'prediction': None}},
                             records[0].timestamp, 'cancelled' if isinstance(error, asyncio.CancelledError) else 'failed')
            if store:
                store.close()
            if isinstance(error, TimeoutError):
                raise ReplayExecutionError('Replay deadline exceeded; no report was published') from error
            raise
        finally:
            for timeline in timelines:
                timeline['graph'].close()
        try:
            ticks = timelines[0]['ticks']
            evidence, evolution = [], []
            for index, persona in enumerate(personas):
                qualities = []
                for tick, record in zip(ticks, records):
                    prediction, confidence = tick['forecasts'][index]
                    if record.actual is None or prediction is None or confidence <= 0:
                        continue
                    quality = (1 / (1 + abs(prediction - record.actual) / max(1, abs(record.actual)))
                               if self.mode == 'regression' else float(prediction == record.actual))
                    # Evidence identity excludes forecasts and full-feed hashes: rerunning or
                    # extending the same observation cannot count it as another training sample.
                    sample = hashlib.sha256(canonical([persona, record.timestamp, dict(record.features),
                        record.outcome_timestamp, record.actual]).encode()).hexdigest()
                    evidence.append((sample, persona, record.outcome_us, quality))
                    qualities.append(quality)
                before = initial[persona]
                after = credibility(before['quality_sum'] + math.fsum(qualities), before['samples'] + len(qualities))
                evolution.append(dict(persona_id=persona, persona=self.agents[index].persona or f'agent-{index:03}',
                    agent_index=index, samples=len(qualities), starting_credibility=weights[index],
                    agent_credibility_score=after,
                    change='promoted' if after > weights[index] else 'demoted' if after < weights[index] else 'unchanged'))
            selected_feed = [{'timestamp': row.timestamp, 'features': dict(row.features), 'actual': row.actual,
                              'outcome_timestamp': row.outcome_timestamp} for row in records]
            report = {'schema_version': 2,
                      'engine': 'Phase 23: Deterministic Backtesting, Nexus Branching, and Swarm Evolution',
                      'mode': self.mode, 'seed': self.seed, 'agent_count': len(self.agents),
                      'agents': [asdict(agent) for agent in self.agents], 'history_limit': self.history_limit,
                      'graph_limit': self.graph_limit, 'signal_field': signal_field,
                      'python_version': platform.python_version(), 'graph_sha256': graph_fingerprint,
                      'predictor_sha256': predictor_hash,
                      'dataset_sha256': hashlib.sha256(canonical(selected_feed).encode()).hexdigest(),
                      'credibility_as_of': records[0].timestamp, 'consensus_weights': weights,
                      'evolution': evolution, 'metrics': score_ticks(ticks, self.mode), 'ticks': ticks,
                      'branches': []}
            if self.pack is not None:
                report['pack'] = self.pack
            for timeline in timelines[1:]:
                differences = []
                for base, alternative in zip(ticks, timeline['ticks']):
                    left, right = base['consensus']['prediction'], alternative['consensus']['prediction']
                    differences.append(None if left is None or right is None else
                                       right - left if self.mode == 'regression' else int(right != left))
                report['branches'].append(dict(timeline=timeline['id'], fork_tick=timeline['start'],
                    event=timeline['event'], comparison='Historical reference only; counterfactual outcomes are unknown',
                    prediction_delta=differences, metrics=score_ticks(timeline['ticks'], self.mode), ticks=timeline['ticks']))
            # Failure to publish a complete report also rolls back all credibility changes.
            members = [(key,self.pack['sha256'],spec.persona) for key,spec in zip(personas,self.agents)] if self.pack else ()
            with store.record(evidence, pack_members=members):
                json_path, markdown_path = write_report(report, report_dir)
            await self._emit(telemetry, 'baseline', ticks[-1],
                             max(records, key=lambda row: row.outcome_us).outcome_timestamp, 'complete')
            return {'report': report, 'json_path': str(json_path), 'markdown_path': str(markdown_path),
                    'telemetry': {'delivered': telemetry.delivered, 'failed': telemetry.failed}}
        finally:
            store.close()

    def _validate_injection(self, injection, records, features, signal):
        index = self._resolve_tick(injection['tick'], records)
        event = injection['event']
        if set(event.get('features', {})) - set(features):
            raise ValueError('Counterfactual may only override selected observation features')
        value = event.get('features', {}).get(signal)
        if value is not None and not _valid_prediction(value, self.mode):
            raise ValueError('Invalid counterfactual signal')
        _check_context_times(event, records[index].time_us)
        return index

    async def _mature(self, timeline, records, cutoff, telemetry):
        for index in sorted(range(len(timeline['ticks'])), key=lambda i: (records[i].outcome_us, records[i].time_us)):
            tick, record = timeline['ticks'][index], records[index]
            if 'actual' in tick or record.outcome_us > cutoff:
                continue
            tick.update(actual=record.actual, outcome_timestamp=record.outcome_timestamp)
            predicted = tick['consensus']['prediction']
            tick['error'] = (predicted - record.actual if self.mode == 'regression' else int(predicted != record.actual)) \
                if predicted is not None and record.actual is not None else None
            if timeline['id'] == 'baseline' or index >= timeline['start']:
                await self._emit(telemetry, timeline['id'], tick, record.outcome_timestamp, 'scored')

    async def _emit(self, telemetry, timeline, tick, now, state):
        error, actual = tick.get('error'), tick.get('actual')
        drift = (min(1., abs(error) / max(1, abs(actual))) if self.mode == 'regression' else float(error)) \
            if error is not None else None
        await telemetry.emit(timeline=timeline, state=state, timestamp=now, decision_timestamp=tick['timestamp'],
            agent_count=len(self.agents), predicted=tick['consensus']['prediction'], actual=actual,
            divergence_delta=error, drift=drift)


def markdown_cell(value):
    """Escape one untrusted value for a Markdown table cell or inline text."""
    value = html.escape(str(value) if value is not None else '—').replace('\n', ' ').replace('\r', ' ')
    for character in ('\\', '|', '`', '[', ']', '*', '_', '(', ')'):
        value = value.replace(character, '\\' + character)
    return value


def _markdown(report):
    cell = markdown_cell
    metrics = report['metrics']
    lines = ['# Evolution & Accuracy Report', '',
             f'Mode: {report["mode"]}. Agents per tick: {report["agent_count"]}. Seed: {report["seed"]}.', '',
             'Reference predictors only; configured confidence is not calibrated probability of correctness.',
             'Divergence Delta is predicted minus actual (or classification mismatch). Agent disagreement is reported separately.',
             'Credibility is frozen at replay start; hypothetical branches never train the evidence ledger.', '',
             '| Metric | Value |', '| --- | --- |']
    lines += [f'| {key} | {cell(value)} |' for key, value in metrics.items() if key != 'confusion_matrix']
    lines += ['', '| Decision (UTC) | Predicted | Actual | Error | Divergence | Agent confidence | Participation |',
              '| --- | --- | --- | --- | --- | --- | --- |']
    for tick in report['ticks']:
        vote = tick['consensus']
        values = [tick['timestamp'], vote['prediction'], tick['actual'], tick['error'],
                  vote['divergence'], vote['agent_confidence'], vote['participation']]
        lines.append('| ' + ' | '.join(cell(value) for value in values) + ' |')
    lines += ['', '## Darwinian evolution', '',
              'Scores below project this run onto its point-in-time starting evidence; repeated samples are stored only once.', '',
              '| Persona | Scored samples | Starting credibility | Resulting credibility | Change |',
              '| --- | --- | --- | --- | --- |']
    for agent in report.get('evolution', []):
        lines.append('| ' + ' | '.join(cell(agent[key]) for key in
                     ('persona', 'samples', 'starting_credibility', 'agent_credibility_score', 'change')) + ' |')
    for branch in report.get('branches', []):
        lines += ['', '## Nexus ' + cell(branch['timeline']), '',
                  'Fork tick: ' + str(branch['fork_tick']) + '. ' + branch['comparison'] + '.', '',
                  '| Decision (UTC) | Predicted | Historical reference | Delta from baseline |',
                  '| --- | --- | --- | --- |']
        for tick, delta in zip(branch['ticks'], branch['prediction_delta']):
            lines.append('| ' + ' | '.join(cell(value) for value in
                (tick['timestamp'], tick['consensus']['prediction'], tick['actual'], delta)) + ' |')
    return '\n'.join(lines) + '\n'


def write_report(report, directory=REPORT_ROOT):
    directory = project_path(directory)
    if not directory.is_relative_to(project_path(REPORT_ROOT)):
        raise ValueError('Reports must stay inside data/reports')
    body = canonical(report) + '\n'
    if len(body.encode()) > MAX_REPORT_BYTES:
        raise ValueError('Replay report exceeds 16 MiB')
    markdown = _markdown(report)
    name = 'replay-' + hashlib.sha256(body.encode()).hexdigest()
    target = publish_report_directory(directory, name, {'report.json': body, 'report.md': markdown},
                                      prefix='.replay-', mismatch='Existing report does not match this replay')
    return target / 'report.json', target / 'report.md'


def publish_report_directory(directory, name, files, *, verify=('report.json', 'report.md'),
                             prefix='.replay-', mismatch='Existing report does not match this replay'):
    """Publish every file together via one atomic directory rename.

    An existing directory is checked rather than overwritten: it must be a real
    directory whose `verify` files are regular (non-symlink) and byte-identical.
    Callers are responsible for size caps and directory confinement.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name

    def existing():
        if (target.is_symlink() or not target.is_dir()
                or any((target / filename).is_symlink() for filename in verify)
                or any((target / filename).read_text() != files[filename] for filename in verify)):
            raise ValueError(mismatch)
        return target

    if target.exists() or target.is_symlink():
        return existing()
    # Publish all formats atomically, without partially replacing an existing report.
    with tempfile.TemporaryDirectory(prefix=prefix, dir=directory) as temporary:
        staging = Path(temporary)
        for filename, content in files.items():
            descriptor = os.open(staging / filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
                stream.write(content)
        try:
            staging.rename(target)
        except OSError:
            # A concurrent identical run published first (rename never replaces a
            # non-empty directory): converge on it only if it matches byte for byte.
            if not (target.exists() or target.is_symlink()):
                raise
            return existing()
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', help='Project-local CSV or JSON feed')
    parser.add_argument('--features', required=True, nargs='+', help='Explicit observation columns')
    parser.add_argument('--signal', required=True, help='Observation used by the reference predictors')
    parser.add_argument('--mode', choices=('regression','classification'), default='regression')
    parser.add_argument('--seed', type=int, default=0)
    parser.add_argument('--pack', choices=('finance', 'defense', 'supply_chain'), help='Load an industry reference-agent configuration')
    parser.add_argument('--inject', action='append', nargs=2, default=[], metavar=('TICK', 'EVENT_JSON'),
                        help='Fork at a zero-based tick using feature/graph_nodes overrides')
    parser.add_argument('--no-telemetry', action='store_true', help='Disable local HUD updates')
    args = parser.parse_args()
    engine = ReplayEngine(mode=args.mode, seed=args.seed, pack=args.pack,
                          telemetry_path=None if args.no_telemetry else Path('/tmp/maximus.sock'))
    for tick, event in args.inject:
        engine.inject_counterfactual(json.loads(event), int(tick) if tick.isdecimal() else tick)
    result = asyncio.run(engine.run(
        args.source, feature_columns=args.features, signal_field=args.signal))
    print(canonical({key: result[key] for key in ('json_path', 'markdown_path', 'telemetry')}))


if __name__ == '__main__':
    main()
