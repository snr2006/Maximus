"""Bounded stateless reasoning with optional isolated Python calculations."""
import asyncio
import json
import math
import re
import statistics
import threading
import time
from collections import OrderedDict
from itertools import islice

from utils.sandbox import SandboxManager
from utils.ipc import PACK_TIMEOUT
from core import ballots as ballot_format
from core.ingestion import canonical
from core.live_replay import digest, persona_seed
from core.hardware import get_non_llm_rss_mb, INFERENCE_GATE, MEMORY_BUDGET, ResourceMonitor, SAMPLE_INTERVAL

MAX_AGENTS = 256
MODEL_CONCURRENCY = 2
RUN_TIMEOUT = 6.0
MAX_SANDBOX_RUNS = 4
_lock = threading.Lock()
_states = OrderedDict()


def snapshot(session_id):
    with _lock:
        entry = _states.get(session_id)
        if entry is None or time.monotonic() - entry[0] > 60:
            _states.pop(session_id, None)
            return {'state': 'idle', 'active': 0, 'completed': 0, 'total': 0, 'progress': 0}
        return dict(entry[1])


def publish(session_id, state):
    if not session_id:
        return
    with _lock:
        _states[session_id] = (time.monotonic(), telemetry_state(state))
        _states.move_to_end(session_id)
        while len(_states) > 64:
            _states.popitem(last=False)


def telemetry_state(state):
    """Only aggregate counters cross IPC; never prompts, results or persona text."""
    result = {'state': state.get('state', 'idle')}
    if result['state'] not in ('idle', 'running', 'complete', 'partial', 'failed', 'timed_out', 'cancelled'):
        raise ValueError('Invalid swarm state')
    for key in ('active', 'completed', 'failed', 'total', 'aligned', 'inference_lanes'):
        if key in state:
            value = state[key]
            if type(value) is not int or not 0 <= value <= (4 if key == 'inference_lanes' else MAX_AGENTS):
                raise ValueError('Invalid swarm counter')
            result[key] = value
    if 'progress' in state:
        value = state['progress']
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError('Invalid swarm progress')
        result['progress'] = value
    return result


def should_dispatch(prompt, tier):
    return tier == 1 and len(prompt) >= 1200 and bool(re.match(
        r'\s*(?:analy[sz]e|compare|explain|design|plan|review|summari[sz]e)\b', prompt, re.I))


def chunk_prompt(prompt):
    # Preserve every character and ordering; workers see no saved personal context.
    if len(prompt) > MAX_AGENTS * 1800:
        raise ValueError('Prompt exceeds swarm budget')
    chunks = []
    size = max(600, min(1800, (len(prompt) + 3) // 4))
    while prompt:
        end = min(size, len(prompt))
        if end < len(prompt):
            boundary = max(prompt.rfind('\n', size // 2, end), prompt.rfind('. ', size // 2, end))
            if boundary >= size // 2 and len(chunks) < MAX_AGENTS - 1:
                end = boundary + 1
        chunks.append(prompt[:end])
        prompt = prompt[end:]
    return chunks


async def local_reason(task, *, ballot_request=None):
    """Independent Ollama request; no host tools, saved context or voice state."""
    loop = asyncio.get_running_loop()
    while True:
        yielded, work = threading.Event(), None
        def preempt():
            yielded.set()
            if work is not None:
                loop.call_soon_threadsafe(work.cancel)
        lease = await MEMORY_BUDGET.acquire_async(on_preempt=preempt)
        async def request():
            from models.llm import effective_model
            model = ballot_request['model'] if ballot_request else await asyncio.to_thread(effective_model)
            return await _local_request(task, model, ballot_request)
        try:
            work = asyncio.create_task(request())
            if yielded.is_set():
                work.cancel()
            return await work
        except asyncio.CancelledError:
            if not yielded.is_set() or asyncio.current_task().cancelling():
                raise
        finally:
            if work is not None and not work.done():
                work.cancel()
                await asyncio.gather(work, return_exceptions=True)
            lease.release()
        await asyncio.sleep(.01)  # Foreground admission owns the next available slot.


async def _local_request(task, model, ballot_request=None):
    # UTF-8 bytes conservatively upper-bound byte-fallback tokens. Reserve space
    # for the fixed system prompt, message wrappers and 384 output tokens.
    raw = task.encode('utf-8')
    if len(raw) > 2400:
        task = (raw[:1700].decode('utf-8', errors='ignore') +
                '\n[Middle omitted to fit the local context budget; do not infer missing facts.]\n' +
                raw[-600:].decode('utf-8', errors='ignore'))
    reader, writer = await asyncio.open_connection('127.0.0.1', 11434)
    try:
        body = json.dumps(ballot_request or {'model': model, 'stream': False, 'messages': [
            {'role': 'system', 'content': (
                'Analyze this task fragment. Return concise useful observations, uncertainties and constraints. '
                'For quantitative calculation, filtering inline data or simulation, you may instead return exactly '
                'one JSON object: {"tool":"execute_python","code":"..."}. The code must be a self-contained '
                'Python standard-library calculation that prints its result, with inputs only from this fragment. '
                'Execution has bounded time/memory and no files, network, subprocesses, installed packages or '
                'personal memory. No markdown fences. Do not claim execution before receiving a receipt. '
                'Never request host actions or invent missing input data.')},
            {'role': 'user', 'content': task}],
            'options': {'num_ctx': 4096, 'num_predict': 384, 'temperature': 0.1}}).encode()
        writer.write(b'POST /api/chat HTTP/1.0\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: ' + str(len(body)).encode() + b'\r\n\r\n' + body)
        await writer.drain()
        headers = await reader.readuntil(b'\r\n\r\n')
        if headers.split(b'\r\n', 1)[0].split()[1] != b'200':
            raise ValueError('Inference unavailable')
        data = bytearray()
        while True:
            chunk = await reader.read(16384)
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > 262144:
                raise ValueError('Inference response too large')
        result = json.loads(data)['message']['content']
        if not isinstance(result, str):
            raise ValueError('Invalid inference response')
        return result[:4000]
    finally:
        writer.close()
        try:
            await asyncio.wait_for(writer.wait_closed(), .2)
        except (OSError, asyncio.TimeoutError):
            pass


class SwarmOrchestrator:
    def __init__(self, worker=local_reason, concurrency=None, timeout=None, *,
                 adaptive=None, resource_monitor=None, gate=None):
        self.live = worker is local_reason
        self.pack_timeout = PACK_TIMEOUT if timeout is None and self.live else timeout or RUN_TIMEOUT
        timeout = RUN_TIMEOUT if timeout is None else timeout
        self.adaptive = worker is local_reason if adaptive is None else adaptive
        if type(self.adaptive) is not bool:
            raise ValueError('adaptive must be a boolean')
        if concurrency is None:
            concurrency = 4 if self.adaptive else MODEL_CONCURRENCY
        if (type(concurrency) is not int or not 1 <= concurrency <= MAX_AGENTS
                or isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                or not math.isfinite(timeout) or timeout <= 0):
            raise ValueError('Invalid swarm limits')
        self.worker, self.concurrency, self.timeout = worker, concurrency, timeout
        self.monitor = resource_monitor or ResourceMonitor()
        self.gate = gate or INFERENCE_GATE

    @staticmethod
    def load_pack(name):
        from core.swarm_packs import load_pack
        return load_pack(name)

    async def run_pack(self, prompt, pack, *, on_update=lambda state: None,
                       cancelled=lambda: False, incognito=False, run_seed=0,
                       branch_id='baseline', step_index=0, replay_mode='live_seeded',
                       ledger=None, credibility=None, deadline_seconds=None, provenance=None, reliability=None,
                       stream_id=None):
        """Run one canonical pack ballot per persona, with an optional immutable baseline.

        ``credibility`` holds legacy 0..1 scores; ``reliability`` holds the separate live-evidence multipliers
        (neutral 1.0, bounded 0.5..1.5). Each is applied once: vote weight = score x multiplier x confidence.

        ``branch_id`` names the scenario; ``stream_id`` names the random stream the persona seeds are drawn from and
        defaults to ``branch_id`` (every existing caller, and every existing replay ID, is unchanged). A paired comparison
        gives its branches different ``branch_id`` values and one shared ``stream_id`` so they use the same random draws.
        """
        if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 12000:
            raise ValueError('A simulation brief of 1–12000 characters is required')
        if (type(incognito) is not bool or type(run_seed) is not int or type(step_index) is not int
                or not 0 <= run_seed < 2**63 or not 0 <= step_index <= 2**31-1 or not isinstance(branch_id, str)
                or not 1 <= len(branch_id) <= 128 or replay_mode not in ('recorded', 'live_seeded')
                or stream_id is not None and (not isinstance(stream_id, str) or not 1 <= len(stream_id) <= 128)
                or incognito and ledger is not None and not ledger.private):
            raise ValueError('Invalid replay parameters or private ledger')
        if cancelled():
            raise asyncio.CancelledError
        configuration = self.load_pack(pack)
        agents = sorted(configuration.agents, key=lambda agent: agent.id)
        tasks = [ballot_format.task(prompt, agent, configuration.instructions) for agent in agents]
        seeds = [persona_seed(run_seed, branch_id if stream_id is None else stream_id, step_index, agent.id) for agent in agents]
        weights = [1. if credibility is None else credibility.get(a.id, .5) for a in agents]
        if any(type(w) not in (int, float) or not 0 <= w <= 1 for w in weights):
            raise ValueError('Invalid persona credibility')
        multipliers = None
        if reliability is not None:
            from core.credibility import MULTIPLIER_CEILING, MULTIPLIER_FLOOR
            multipliers = [reliability.get(a.id, 1.) for a in agents]
            if any(type(m) not in (int, float) or not math.isfinite(m) or not MULTIPLIER_FLOOR <= m <= MULTIPLIER_CEILING
                   for m in multipliers):
                raise ValueError('Invalid persona reliability')
        from models.local_config import configured_model
        from models.runtime import runtime_snapshot, select_model
        primary = configured_model() if self.live else 'injected-worker'
        key = digest([configuration.sha256, prompt, seeds, weights, primary, tasks,
                      ballot_format.request('', primary, 0), ballot_format.REPAIR, incognito])
        if multipliers is not None:
            key = digest([key, 'reliability-v1', multipliers])
        if provenance is not None:
            key = digest([key, provenance])
        baseline = ledger.baseline(key) if ledger else None
        if replay_mode == 'recorded':
            if baseline is None:
                raise LookupError('No matching recorded simulation')
            return baseline
        inventory = await asyncio.to_thread(runtime_snapshot) if self.live else None
        if self.live and not inventory['available'] and baseline:
            return dict(baseline, replay_source='recorded_offline', exact_agreement_rate=None)
        model = select_model(primary, inventory) if self.live else primary
        model_hash = inventory['digests'].get(model, '') if self.live else ''
        requests = [ballot_format.request(task, model, seed) for task, seed in zip(tasks, seeds)]
        identities = [digest([call, model_hash]) for call in requests]
        attempts = [[] for _ in tasks]
        final_state, times, invalid = {}, [], set()
        retries = 0
        def track(state):
            final_state.update(state)
            on_update(state)

        async def ballot_worker(index):
            nonlocal retries
            start = time.monotonic()
            try:
                for attempt in range(2):
                    text = (ballot_format.REPAIR if attempt else '') + tasks[index]
                    call = ballot_format.request(text, model, seeds[index]) if attempt else requests[index]
                    attempts[index].append(digest([call, model_hash]) if attempt else identities[index])
                    raw = (await local_reason(text, ballot_request=call) if self.live else await self.worker(text))
                    try:
                        return canonical(ballot_format.validate(raw))
                    except (ValueError, TypeError, RecursionError):
                        if attempt == 0:
                            retries += 1
                invalid.add(index)
                return ''
            finally:
                times.append(1000 * (time.monotonic() - start))

        started = time.monotonic()
        peak = await asyncio.to_thread(get_non_llm_rss_mb)
        async def sample_rss():
            nonlocal peak
            while True:
                await asyncio.sleep(1)
                peak = max(peak, await asyncio.to_thread(get_non_llm_rss_mb))
        monitor = asyncio.create_task(sample_rss())
        try:
            slots = min(self.concurrency, MODEL_CONCURRENCY) if self.live else self.concurrency
            outputs = await SwarmOrchestrator(ballot_worker, slots,
                min(self.pack_timeout, deadline_seconds) if deadline_seconds is not None else self.pack_timeout,
                adaptive=self.adaptive, resource_monitor=self.monitor, gate=self.gate).run(
                range(len(tasks)), on_update=track, cancelled=cancelled)
        finally:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
        if cancelled():
            raise asyncio.CancelledError
        elapsed = time.monotonic() - started
        peak = max(peak, await asyncio.to_thread(get_non_llm_rss_mb))
        results, ballots = [], []
        for i, (agent, output) in enumerate(zip(agents, outputs)):
            row = {'id': agent.id, 'role': agent.role_label, 'focus': agent.focus,
                   'seed': seeds[i], 'input_digest': identities[i], 'attempt_digests': attempts[i], 'credibility_weight': weights[i], 'vote_weight': 0., 'assessment': None}
            if multipliers is not None:
                row['reliability_multiplier'] = multipliers[i]
            if output:
                assessment = json.loads(output)
                row.update(assessment=assessment, vote_weight=weights[i] * (1. if multipliers is None else multipliers[i])
                           * assessment['confidence'])
                ballots.append(row)
            else:
                row['error'] = 'invalid_ballot' if i in invalid else 'unavailable'
            results.append(row)
        votes = {pos: math.fsum(b['vote_weight'] for b in ballots if b['assessment']['position'] == pos)
                 for pos in ('support', 'oppose', 'uncertain')}
        total = math.fsum(votes.values())
        leaders = [key for key in votes if votes[key] == max(votes.values())] if total else []
        position = leaders[0] if len(leaders) == 1 else 'uncertain'
        share = max(votes.values()) / total if total else None
        status = final_state.get('state', 'failed')
        if status not in ('timed_out', 'cancelled'):
            status = 'complete' if len(ballots) == 256 else 'partial' if ballots else 'failed'
        try:
            on_update({'state': status, 'active': 0, 'completed': len(ballots), 'failed': 256-len(ballots),
                       'total': 256, 'progress': len(ballots)/256,
                       'aligned': sum(b['assessment']['position'] == position and b['vote_weight'] > 0 for b in ballots)})
        except Exception:
            # An unreachable HUD cannot invalidate a completed ballot.
            final_state['telemetry_unavailable'] = True
        ordered = sorted(times)
        report = {'schema_version': 1, 'kind': 'swarm_simulation', 'status': status,
                  'pack': configuration.metadata(), 'incognito': incognito, 'brief': prompt,
                  'model': model, 'model_digest': model_hash, 'request_key': key,
                  'agent_count': 256, 'completed_agents': len(ballots), 'failed_agents': 256-len(ballots),
                  'consensus': {'position': position, 'weighted_votes': votes, 'winning_share': share,
                                'tied': len(leaders) > 1, 'participation': sum(b['vote_weight'] > 0 for b in ballots)/256,
                                'coverage': len(ballots)/256, 'divergence': 1-share if share is not None else None},
                  'metrics': {'personas_per_sec': len(ballots)/max(elapsed, 1e-9), 'elapsed_seconds': elapsed,
                              'p50_latency_ms': statistics.median(ordered) if ordered else None,
                              'p95_latency_ms': ordered[math.ceil(.95*len(ordered))-1] if ordered else None,
                              'peak_non_llm_rss_mb': peak, 'quality_pass_rate': len(ballots)/256, 'retries': retries},
                  'results': results}
        if provenance is not None:
            report['provenance'] = provenance
        if ledger and not baseline and len(ballots)+len(invalid) == 256:
            baseline = ledger.record(key, report)
            if baseline['results'] == results:
                return baseline
        if baseline:
            if self.live and not ballots and not invalid:
                from models.runtime import inspect_ollama_runtime
                if not (await asyncio.to_thread(inspect_ollama_runtime))['available']:
                    return dict(baseline, replay_source='recorded_offline', exact_agreement_rate=None)
            return ledger.record_comparison(key, report, baseline)
        return report

    async def run(self, tasks, on_update=lambda state: None, cancelled=lambda: False):
        tasks = list(islice(tasks, MAX_AGENTS + 1))
        if len(tasks) > MAX_AGENTS:
            raise ValueError('Too many micro-tasks')
        results = [None] * len(tasks)
        state = {'state': 'running', 'active': 0, 'completed': 0, 'failed': 0,
                 'total': len(tasks), 'progress': 0}
        slots = asyncio.Semaphore(self.concurrency)
        sandbox_runs = 0
        deadline = asyncio.get_running_loop().time() + self.timeout
        def emit():
            state['progress'] = state['completed'] / len(tasks) if tasks else 1
            if self.adaptive:
                state['inference_lanes'] = min(self.concurrency, self.gate.policy.lanes)
            try:
                on_update(dict(state))
            except Exception:
                pass  # Observers cannot crash execution.
        async def one(index, task):
            nonlocal sandbox_runs
            async with slots:
                if self.adaptive:
                    await self.gate.acquire()
                state['active'] += 1
                emit()
                try:
                    value = await self.worker(task)
                    if not isinstance(value, str):
                        raise ValueError('Invalid agent result')
                    try:
                        request = json.loads(value) if len(value) <= 65536 else None
                    except (ValueError, RecursionError):
                        request = None
                    if isinstance(request, dict) and request.get('tool') == 'execute_python':
                        if sandbox_runs >= MAX_SANDBOX_RUNS:
                            receipt = {'stdout': '', 'stderr': 'Calculation budget exhausted.',
                                       'exit_code': None, 'timed_out': False, 'error': 'sandbox_budget'}
                        else:
                            sandbox_runs += 1
                            try:
                                remaining = deadline - asyncio.get_running_loop().time() - .05
                                if remaining <= 0:
                                    receipt = {'stdout': '', 'stderr': 'No calculation time remains.',
                                               'exit_code': None, 'timed_out': True, 'error': 'timeout'}
                                else:
                                    receipt = await SandboxManager().execute_python(
                                        request.get('code'), timeout=min(10.0, remaining))
                            except Exception:
                                receipt = {'stdout': '', 'stderr': 'Calculation unavailable.',
                                           'exit_code': None, 'timed_out': False, 'error': 'sandbox_failed'}
                        if receipt.get('error') or receipt['exit_code'] != 0:
                            state['failed'] += 1
                        results[index] = _sandbox_result(receipt)
                    else:
                        results[index] = value[:4000]
                except Exception:
                    state['failed'] += 1
                finally:
                    if self.adaptive:
                        self.gate.release()
                    state['active'] -= 1
                    if results[index] is not None:
                        state['completed'] += 1
                    emit()
        workers, monitor_task = [], None
        async def monitor():
            while True:
                await asyncio.sleep(SAMPLE_INTERVAL)
                await self.gate.refresh(self.monitor)
                emit()
        try:
            if self.adaptive and tasks and not cancelled():
                await self.gate.refresh(self.monitor)
                monitor_task = asyncio.create_task(monitor())
            workers = [asyncio.create_task(one(i, task)) for i, task in enumerate(tasks)]
            emit()
            pending = set(workers)
            while pending:
                if cancelled():
                    state['state'] = 'cancelled'
                    break
                if asyncio.get_running_loop().time() >= deadline:
                    state['state'] = 'timed_out'
                    break
                _, pending = await asyncio.wait(pending, timeout=.02, return_when=asyncio.FIRST_COMPLETED)
            else:
                state['state'] = 'complete' if not state['failed'] else 'partial'
        except asyncio.CancelledError:
            state['state'] = 'cancelled'
            raise
        finally:
            if monitor_task is not None:
                monitor_task.cancel()
                await asyncio.gather(monitor_task, return_exceptions=True)
            for worker in workers:
                if not worker.done():
                    worker.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
            state['active'] = 0
            emit()
        return results

    def analyze(self, prompt, session_id, cancelled=lambda: False):
        results = asyncio.run(self.run(chunk_prompt(prompt),
            lambda state: publish(session_id, state), cancelled))
        fragments, length = [], 0
        for i, value in enumerate(results):
            if value:
                fragment = f'Fragment {i + 1}: {value}'
                if length + len(fragment) + 2 > 24000:
                    break  # Never cut a structured receipt mid-JSON.
                fragments.append(fragment)
                length += len(fragment) + 2
        return '\n\n'.join(fragments)


def _sandbox_result(receipt):
    """Keep JSON valid under the draft budget, including heavily escaped output."""
    receipt = dict(receipt)
    while True:
        value = json.dumps({'kind': 'sandbox_result', 'receipt': receipt}, ensure_ascii=False)
        if len(value) <= 4000:
            return value
        for field in ('stdout', 'stderr'):
            receipt[field] = receipt[field][:len(receipt[field]) // 2]
        receipt['output_truncated'] = True
