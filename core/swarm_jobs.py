"""Bounded session-owned background simulations; private jobs exist only in RAM."""
from collections import OrderedDict
import json
import sqlite3
import threading
import time
import uuid

from core import events
from core.data_envelope import MaximusDataEnvelope

MAX_JOBS = 32
MAX_PENDING = 8
WORKERS = 2
RESULT_TTL = 300.
COMPARISON_TTL = 3600.          # a finished comparison stays readable (and exportable) for an hour
PRIVATE_COMPARISON_TTL = 300.   # an Incognito comparison lives only in RAM and only briefly
LEAD_TTL = 3600.                 # a finished lead persona simulation stays readable for an hour
PRIVATE_LEAD_TTL = 300.          # an Incognito one, with its RAM-only replay ledger, only briefly
PACK_TTL = 3600.                 # a finished search-bar pack run stays readable for an hour
PRIVATE_PACK_TTL = 300.          # an Incognito one only briefly


def validate_session(session_id, incognito):
    from utils.memory import is_incognito_session, get_session
    if type(incognito) is not bool or not isinstance(session_id, str) or not 1 <= len(session_id) <= 128:
        raise ValueError('Invalid job session')
    if is_incognito_session(session_id) != incognito:
        raise ValueError('Temporary jobs require a separate Incognito session')
    if not incognito and get_session(session_id) is None:
        raise ValueError('Chat session does not exist')


class SwarmJobs:
    def __init__(self, factory=None, lead_factory=None):
        self.factory = factory
        self.lead_factory = lead_factory
        self.pack_worker = None      # tests replace the local model for search-bar pack runs here
        self.lock = threading.RLock()
        self.jobs = OrderedDict()
        self.workers = set()
        self.closed = False

    def _prune(self):
        now = time.monotonic()
        for key, job in list(self.jobs.items()):
            if job['state'] in ('complete', 'partial', 'cancelled', 'failed') and now-job['updated'] > job.get('ttl', RESULT_TTL):
                self._drop(key)

    def _drop(self, key):
        """Remove a finished job; a private lead job's RAM-only replay ledger is closed with it."""
        job = self.jobs.pop(key, None)
        if job is not None and job.get('ledger') is not None:
            job['ledger'].close()
            job['ledger'] = None

    def submit(self, envelope, *, persist=True, on_done=None):
        """persist=False keeps the reply out of saved chat; on_done(state, report) runs once the job ends."""
        validate_session(envelope.session_id, envelope.incognito)
        if envelope.pack is None:
            raise ValueError('Background jobs require a prediction or dataset')
        envelope.execution_mode = 'background'
        with self.lock:
            self._prune()
            if self.closed or sum(j['state'] in ('queued', 'running') for j in self.jobs.values()) >= MAX_PENDING:
                raise ValueError('Background queue is full or stopping; use inline prediction')
            while len(self.jobs) >= MAX_JOBS:
                completed = next((key for key, job in self.jobs.items() if job['state'] not in ('queued', 'running')), None)
                if completed is None:
                    raise ValueError('Background queue is full')
                del self.jobs[completed]
            key = uuid.uuid4().hex
            self.jobs[key] = dict(id=key, state='queued', session_id=envelope.session_id, incognito=envelope.incognito,
                envelope=envelope, stop=threading.Event(), updated=time.monotonic(), response=None, report=None,
                persist=persist, on_done=on_done)
            while len(self.workers) < min(WORKERS, sum(j['state'] in ('queued', 'running') for j in self.jobs.values())):
                worker = threading.Thread(target=self._work, name='maximus-swarm-job', daemon=True)
                self.workers.add(worker)
                try:
                    worker.start()
                except RuntimeError:
                    self.workers.discard(worker)
                    del self.jobs[key]
                    raise ValueError('Background worker unavailable') from None
            if persist:  # Daemon-owned jobs (watchlist) have no chat reply, so the chat never hears about them.
                events.emit(envelope.session_id, 'swarm_job', job_id=key, state='queued')
            return self._public(self.jobs[key])

    def submit_comparison(self, session_id, incognito, request):
        """Queue a validated stress comparison through the same bounded admission as every background job.

        ``request`` is the output of ``core.stress.normalize_request``. The job holds its result in RAM only; nothing
        about a comparison is written to a saved chat, and an Incognito comparison never leaves memory.
        """
        validate_session(session_id, incognito)
        total = len(request['packs']) * (1 + len(request['shocks']))
        with self.lock:
            self._prune()
            if self.closed or sum(j['state'] in ('queued', 'running') for j in self.jobs.values()) >= MAX_PENDING:
                raise ValueError('Background queue is full or stopping; try again shortly')
            while len(self.jobs) >= MAX_JOBS:
                completed = next((key for key, job in self.jobs.items() if job['state'] not in ('queued', 'running')), None)
                if completed is None:
                    raise ValueError('Background queue is full')
                del self.jobs[completed]
            key = uuid.uuid4().hex
            self.jobs[key] = dict(id=key, kind='comparison', state='queued', session_id=session_id, incognito=incognito,
                envelope=None, request=request, stop=threading.Event(), updated=time.monotonic(), response=None, report=None,
                persist=False, on_done=None, progress={'branches_done': 0, 'branches_total': total, 'pack': None},
                comparison=None, vectors=None, ttl=PRIVATE_COMPARISON_TTL if incognito else COMPARISON_TTL)
            while len(self.workers) < min(WORKERS, sum(j['state'] in ('queued', 'running') for j in self.jobs.values())):
                worker = threading.Thread(target=self._work, name='maximus-swarm-job', daemon=True)
                self.workers.add(worker)
                try:
                    worker.start()
                except RuntimeError:
                    self.workers.discard(worker)
                    del self.jobs[key]
                    raise ValueError('Background worker unavailable') from None
            return self._public(self.jobs[key])

    def comparison(self, key, session_id, incognito=False):
        """(public job, document, vectors) for a job this session owns. Ownership is by the stored session, never a flag."""
        validate_session(session_id, incognito)
        with self.lock:
            self._prune()
            job = self.jobs.get(key)
            if job is None or job.get('kind') != 'comparison' or (job['session_id'], job['incognito']) != (session_id, incognito):
                raise LookupError('Unknown comparison for this session')
            return self._public(job), job['comparison'], job['vectors'], job['incognito']

    def discard(self, key, session_id, incognito=False):
        """Cancel a running comparison and release a finished one (its result leaves RAM at once)."""
        validate_session(session_id, incognito)
        with self.lock:
            job = self.jobs.get(key)
            if job is None or job.get('kind') != 'comparison' or (job['session_id'], job['incognito']) != (session_id, incognito):
                raise LookupError('Unknown comparison for this session')
            if job['state'] in ('queued', 'running'):
                job['stop'].set()
                if job['state'] == 'queued':
                    job.update(state='cancelled', response='Comparison cancelled.', request=None, updated=time.monotonic())
                return self._public(job)
            self.jobs.pop(key, None)
            return {'id': key, 'state': 'discarded', 'session_id': session_id, 'incognito': incognito, 'kind': 'comparison'}

    # -- Lead persona simulations: the same bounded queue, workers and admission as every background job.

    def submit_lead(self, session_id, incognito, request, snapshot):
        """Queue a validated lead persona simulation on its frozen pack snapshot.

        A newer run in the same chat supersedes an older one that is still queued or running, so a late result can never
        replace it. Results stay in RAM; an Incognito run's replay ledger is RAM-only and leaves with the job.
        """
        validate_session(session_id, incognito)
        from core.lead_persona import REVIEWERS, LeadReplayLedger
        with self.lock:
            self._prune()
            for job in self.jobs.values():
                if job.get('kind') == 'lead' and (job['session_id'], job['incognito']) == (session_id, incognito) \
                        and job['state'] in ('queued', 'running'):
                    job['stop'].set()
                    if job['state'] == 'queued':
                        job.update(state='cancelled', request=None, snapshot=None, updated=time.monotonic())
            if self.closed or sum(j['state'] in ('queued', 'running') for j in self.jobs.values()) >= MAX_PENDING:
                raise ValueError('Background queue is full or stopping; try again shortly')
            while len(self.jobs) >= MAX_JOBS:
                completed = next((key for key, job in self.jobs.items() if job['state'] not in ('queued', 'running')), None)
                if completed is None:
                    raise ValueError('Background queue is full')
                self._drop(completed)
            key = uuid.uuid4().hex
            self.jobs[key] = dict(id=key, kind='lead', state='queued', session_id=session_id, incognito=incognito,
                envelope=None, request=request, snapshot=snapshot, stop=threading.Event(), updated=time.monotonic(),
                response=None, report=None, persist=False, on_done=None,
                progress={'stage': 'queued', 'reviewed': 0, 'returned': 0, 'unavailable': 0, 'assigned': REVIEWERS},
                ledger=LeadReplayLedger(':memory:') if incognito else None,
                ttl=PRIVATE_LEAD_TTL if incognito else LEAD_TTL)
            while len(self.workers) < min(WORKERS, sum(j['state'] in ('queued', 'running') for j in self.jobs.values())):
                worker = threading.Thread(target=self._work, name='maximus-swarm-job', daemon=True)
                self.workers.add(worker)
                try:
                    worker.start()
                except RuntimeError:
                    self.workers.discard(worker)
                    self._drop(key)
                    raise ValueError('Background worker unavailable') from None
            return self._public(self.jobs[key])

    def lead(self, key, session_id, incognito=False):
        """(public job, report) for a lead simulation this session owns; ownership is the stored session and privacy."""
        validate_session(session_id, incognito)
        with self.lock:
            self._prune()
            job = self.jobs.get(key)
            if job is None or job.get('kind') != 'lead' or (job['session_id'], job['incognito']) != (session_id, incognito):
                raise LookupError('Unknown simulation for this session')
            return self._public(job), job['report']

    def discard_lead(self, key, session_id, incognito=False):
        """Cancel a queued or running simulation (it reports what it finished), or release a finished one at once."""
        validate_session(session_id, incognito)
        with self.lock:
            job = self.jobs.get(key)
            if job is None or job.get('kind') != 'lead' or (job['session_id'], job['incognito']) != (session_id, incognito):
                raise LookupError('Unknown simulation for this session')
            if job['state'] in ('queued', 'running'):
                job['stop'].set()
                if job['state'] == 'queued':
                    job.update(state='cancelled', request=None, snapshot=None, updated=time.monotonic())
                return self._public(job)
            self._drop(key)
            return {'id': key, 'state': 'discarded', 'session_id': session_id, 'incognito': incognito, 'kind': 'lead'}

    def lead_replay(self, replay_id, session_id):
        """A private (Incognito) replay, only from this session's own jobs and their RAM-only ledgers."""
        validate_session(session_id, True)
        from core.lead_persona import replay_summary
        with self.lock:
            self._prune()
            for job in self.jobs.values():
                if (job.get('kind') == 'lead' and (job['session_id'], job['incognito']) == (session_id, True)
                        and job['ledger'] is not None and (job['report'] or {}).get('replay_id') == replay_id):
                    try:
                        return replay_summary(job['ledger'].verify(replay_id, owner=session_id), private=True)
                    except ValueError:
                        return {'replay_id': replay_id, 'verified': False, 'reason': 'The recorded trace failed its integrity check.'}
        raise LookupError('Unknown simulation replay for this session')

    # -- Search-bar pack runs: the same bounded queue, workers and admission as every background job.

    def submit_pack(self, session_id, incognito, prepared, pack):
        """Queue a reviewed request on its pack snapshot. One pack run at a time per chat; results stay in RAM."""
        validate_session(session_id, incognito)
        from utils.seed_readers import SeedError
        with self.lock:
            self._prune()
            active = [job for job in self.jobs.values() if job['state'] in ('queued', 'running')]
            if any(job.get('kind') == 'pack' and job['session_id'] == session_id for job in active):
                raise SeedError('A pack run is already going in this chat. Wait for it or cancel it first.')
            if self.closed or len(active) >= MAX_PENDING:
                raise SeedError('Too many background runs are waiting. Try again shortly.')
            while len(self.jobs) >= MAX_JOBS:
                self._drop(next(key for key, job in self.jobs.items() if job['state'] not in ('queued', 'running')))
            key = uuid.uuid4().hex
            self.jobs[key] = dict(id=key, kind='pack', state='queued', session_id=session_id, incognito=incognito,
                envelope=None, request=prepared, snapshot=pack, stop=threading.Event(), updated=time.monotonic(),
                response=None, report=None, persist=False, on_done=None,
                progress={'completed': 0, 'failed': 0, 'total': len(pack.agents)},
                ttl=PRIVATE_PACK_TTL if incognito else PACK_TTL)
            while len(self.workers) < min(WORKERS, sum(j['state'] in ('queued', 'running') for j in self.jobs.values())):
                worker = threading.Thread(target=self._work, name='maximus-swarm-job', daemon=True)
                self.workers.add(worker)
                try:
                    worker.start()
                except RuntimeError:
                    self.workers.discard(worker)
                    self._drop(key)
                    raise SeedError('The run could not be started. Try again shortly.') from None
            return self._public(self.jobs[key])

    def pack_run(self, key, session_id, incognito=False, *, cancel=False):
        """(public job, result) for a pack run this session owns; ``cancel`` stops one that is queued or running."""
        validate_session(session_id, incognito)
        with self.lock:
            self._prune()
            job = self.jobs.get(key)
            if job is None or job.get('kind') != 'pack' or (job['session_id'], job['incognito']) != (session_id, incognito):
                raise LookupError('Unknown pack run for this session')
            if cancel and job['state'] in ('queued', 'running'):
                job['stop'].set()
                if job['state'] == 'queued':
                    job.update(state='cancelled', request=None, snapshot=None, updated=time.monotonic())
            return self._public(job), job['report']

    @staticmethod
    def _public(job, result=False):
        value = {key: job[key] for key in ('id', 'state', 'session_id', 'incognito')}
        if job.get('kind') == 'comparison':
            value.update(kind='comparison', progress=dict(job['progress']))
            return value
        if job.get('kind') == 'lead':
            value.update(kind='lead', progress=dict(job['progress']))
            return value
        if job.get('kind') == 'pack':
            value.update(kind='pack', progress=dict(job['progress']))
            return value
        if result and job['state'] in ('complete', 'failed', 'cancelled'):
            value['response'] = job['response']
            if job['report']:
                value.update({key: job['report'][key] for key in
                              ('replay_id', 'consensus', 'provenance') if key in job['report']})
        return value

    def get(self, key, session_id, incognito=False, *, result=False, cancel=False):
        validate_session(session_id, incognito)
        with self.lock:
            self._prune()
            job = self.jobs.get(key)
            if job is None or (job['session_id'], job['incognito']) != (session_id, incognito):
                raise LookupError('Unknown job for this session')
            if cancel and job['state'] in ('queued', 'running'):
                job['stop'].set()
                if job['state'] == 'queued':
                    job.update(state='cancelled', response='Prediction cancelled.', envelope=None, updated=time.monotonic())
                    if job['persist']:
                        events.emit(job['session_id'], 'swarm_job', state='cancelled', job_id=key)
            return self._public(job, result)

    def _work(self):
        try:
            while True:
                with self.lock:
                    job = next((job for job in self.jobs.values() if job['state'] == 'queued'), None)
                    if self.closed or job is None:
                        self.workers.discard(threading.current_thread())
                        return
                    job['state'] = 'running'
                if job.get('kind') == 'comparison':
                    self._work_comparison(job)
                    continue
                if job.get('kind') == 'lead':
                    self._work_lead(job)
                    continue
                if job.get('kind') == 'pack':
                    self._work_pack(job)
                    continue
                marker = events.JOB_ID.set(job['id'])
                try:
                    from core.pipeline import ConversationalPipeline
                    from models.llm import GenerationCancelled
                    envelope = job['envelope']
                    if job['persist']:
                        events.emit(job['session_id'], 'swarm_job', state='running')
                    flow = self.factory() if self.factory else ConversationalPipeline()
                    report = []
                    reply = flow.run(envelope.raw_input, envelope.pack, envelope.session_id,
                        incognito=envelope.incognito, envelope=envelope, cancel=job['stop'].is_set,
                        on_result=report.append)
                    if job['stop'].is_set():
                        raise GenerationCancelled('Prediction cancelled')
                    if not job['incognito'] and job['persist']:
                        from utils.memory import add_message, get_session
                        if get_session(job['session_id']) is not None:
                            add_message(job['session_id'], 'assistant', reply, 'text')
                    with self.lock:
                        summary = {name: report[0][name] for name in ('replay_id', 'consensus', 'provenance')
                                   if report and name in report[0]}
                        job.update(state='complete', response=reply, report=summary)
                        job['full_report'] = report[0] if report else None
                except GenerationCancelled:
                    with self.lock:
                        job.update(state='cancelled', response='Prediction cancelled.')
                except Exception:
                    # Neither prompts nor private exception details reach logs or other sessions.
                    with self.lock:
                        job.update(state='failed', response='The background prediction could not be verified. Try inline mode.')
                finally:
                    with self.lock:
                        job.update(updated=time.monotonic(), envelope=None)
                        callback, final = job['on_done'], job.pop('full_report', None)
                    if job['persist']:
                        events.emit(job['session_id'], 'swarm_job', state=job['state'])
                    events.JOB_ID.reset(marker)
                    if callback is not None:
                        try:
                            callback(job['state'], final)
                        except Exception:
                            pass  # A consumer's failure never becomes the job's failure.
        finally:
            with self.lock:
                self.workers.discard(threading.current_thread())

    def _work_comparison(self, job):
        marker = events.JOB_ID.set(job['id'])
        try:
            from core.pipeline import ConversationalPipeline
            from models.llm import GenerationCancelled
            flow = self.factory() if self.factory else ConversationalPipeline()

            def progress(done, total, pack):
                with self.lock:
                    job['progress'] = {'branches_done': done, 'branches_total': total, 'pack': pack}
            try:
                document, vectors = flow.compare(job['request'], job['session_id'], incognito=job['incognito'],
                                                 cancel=job['stop'].is_set, progress=progress)
                if job['stop'].is_set():
                    raise GenerationCancelled('Comparison cancelled')
                with self.lock:
                    job.update(state='complete', comparison=document, vectors=vectors, response='Comparison complete.')
            except GenerationCancelled:
                with self.lock:
                    job.update(state='cancelled', response='Comparison cancelled.')
            except Exception:
                # Neither inputs nor private exception details reach logs or other sessions.
                with self.lock:
                    job.update(state='failed', response='The comparison could not be completed.')
        finally:
            with self.lock:
                job.update(updated=time.monotonic(), request=None)
            events.JOB_ID.reset(marker)

    def _work_lead(self, job):
        marker = events.JOB_ID.set(job['id'])
        session_id = job['session_id']
        try:
            import asyncio
            from contextlib import nullcontext
            from core.lead_persona import LeadSimulator, open_ledger
            from core.pipeline import strategic_activity
            from core.swarm import publish
            simulator = self.lead_factory() if self.lead_factory else LeadSimulator()

            def progress(**values):
                with self.lock:
                    if job['state'] == 'running':
                        job['progress'].update(values)
            try:
                events.emit(session_id, 'stage_update', stage='swarm', pack=job['request']['pack'])
            except ValueError:
                pass
            with strategic_activity(), (nullcontext(job['ledger']) if job['incognito'] else open_ledger(simulator.ledger_path)) as ledger:
                report = asyncio.run(simulator.run(job['request'], job['snapshot'], session_id=session_id,
                                                   incognito=job['incognito'], cancelled=job['stop'].is_set,
                                                   progress=progress, ledger=ledger, publish=publish))
            with self.lock:
                # A cancellation (or a newer run) always wins over a result that finished at the same moment.
                state = 'cancelled' if job['stop'].is_set() else report['status']
                job.update(state=state, report=report, response=None)
        except Exception:
            # Neither inputs nor private exception details reach logs or other sessions.
            with self.lock:
                job.update(state='cancelled' if job['stop'].is_set() else 'failed', report=None)
        finally:
            with self.lock:
                job.update(updated=time.monotonic(), request=None, snapshot=None)
            try:
                events.emit(session_id, 'stage_end', stage='idle')
            except ValueError:
                pass
            events.JOB_ID.reset(marker)

    def _work_pack(self, job):
        marker = events.JOB_ID.set(job['id'])
        session_id = job['session_id']
        try:
            import asyncio
            from core import pack_runs, pack_tools
            from core.pipeline import strategic_activity
            from core.swarm import publish

            def progress(state):
                with self.lock:
                    job['progress'].update({key: state[key] for key in ('stage', 'completed', 'failed', 'total') if key in state and (key != 'total' or 'stage' in state)})
                publish(session_id, state)
            try:
                events.emit(session_id, 'stage_update', stage='swarm', pack=job['request']['pack']['id'])
            except ValueError:
                pass
            with strategic_activity():
                document = asyncio.run(pack_tools.run(job['request'], job['snapshot'], worker=self.pack_worker,
                    incognito=job['incognito'], cancelled=job['stop'].is_set, progress=progress))
            if document['status'] == 'complete' and not job['stop'].is_set():
                chat = pack_tools.chat_summary(document)
                if job['incognito']:
                    from utils import pack_ledger
                    pack_ledger.told.add(session_id)
                if not job['incognito']:
                    from utils import pack_ledger
                    from utils.memory import add_message, get_session
                    try:
                        if get_session(session_id) is not None:      # a deleted chat keeps no result
                            document = pack_runs.save(document, session_id)
                        if get_session(session_id) is None:          # deleted while it was being saved
                            pack_ledger.forget(session_id)
                    except (OSError, ValueError, sqlite3.Error):
                        pass             # the result is still shown; without a run ID the screen says it was not saved
                    if get_session(session_id) is not None:
                        add_message(session_id, 'assistant', chat, 'text')
                document = dict(document, chat=chat)
            with self.lock:
                stopped = job['stop'].is_set()
                kept = document if not stopped or document.get('compare', 0) is None and document['finished'] else None      # one finished half of a What if is still shown
                job.update(state='cancelled' if stopped else document['status'], report=kept)
        except (Exception, asyncio.CancelledError):
            # Neither inputs nor private exception details reach logs or other sessions.
            with self.lock:
                job.update(state='cancelled' if job['stop'].is_set() else 'failed', report=None)
        finally:
            with self.lock:
                job.update(updated=time.monotonic(), request=None, snapshot=None)
            try:
                events.emit(session_id, 'stage_end', stage='idle')
            except ValueError:
                pass
            events.JOB_ID.reset(marker)

    def running(self):
        with self.lock:
            return sum(job['state'] in ('queued', 'running') for job in self.jobs.values())

    def close(self, timeout=3.):
        with self.lock:
            self.closed = True
            for job in self.jobs.values():
                job['stop'].set()
            workers = tuple(self.workers)
        deadline = time.monotonic() + timeout
        for worker in workers:
            worker.join(max(0., deadline-time.monotonic()))
        with self.lock:
            for key in list(self.jobs):
                self._drop(key)
        return all(not worker.is_alive() for worker in workers)


JOBS = SwarmJobs()


def handle_job(payload):
    """Identical ownership and input checks on IPC and the HTTP proxy."""
    operation = payload.get('operation')
    sid, private = payload.get('session_id'), payload.get('incognito', False)
    validate_session(sid, private)
    if operation == 'swarm_job_submit':
        options = {key: payload[key] for key in ('structured_data', 'source_path', 'provider', 'as_of', 'forecast') if key in payload}
        envelope = MaximusDataEnvelope.create(payload.get('command'), sid, incognito=private,
                                              execution_mode='background', **options)
        return JOBS.submit(envelope)
    if operation not in ('swarm_job_status', 'swarm_job_result', 'swarm_job_cancel'):
        raise ValueError('Unknown job operation')
    return JOBS.get(payload.get('job_id'), sid, private, result=operation == 'swarm_job_result',
                    cancel=operation == 'swarm_job_cancel')


STRESS_OPERATIONS = ('stress_submit', 'stress_status', 'stress_result', 'stress_cell', 'stress_cancel', 'stress_export')


def handle_stress(payload, *, export_root=None):
    """The daemon side of every comparison operation: identical ownership and privacy rules on IPC and HTTP.

    Ownership is enforced from the job's own stored session and privacy; nothing a caller supplies can widen it, so a
    result id from another session is simply unknown and an omitted ``incognito`` flag cannot make a private result
    exportable. Raises LookupError (404), PermissionError (403) or ValueError/StressError (422).
    """
    import time as _time
    from core import stress
    operation = payload.get('operation')
    if operation not in STRESS_OPERATIONS:
        raise ValueError('Unknown comparison operation')
    sid, private = payload.get('session_id'), payload.get('incognito', False)
    validate_session(sid, private)
    if operation == 'stress_submit':
        request = stress.normalize_request(payload.get('request'), now_us=_time.time_ns() // 1000)
        return JOBS.submit_comparison(sid, private, request)
    job_id = payload.get('job_id')
    if not isinstance(job_id, str) or not 1 <= len(job_id) <= 64:
        raise LookupError('Unknown comparison for this session')
    if operation == 'stress_cancel':
        return JOBS.discard(job_id, sid, private)
    public, document, vectors, owner_private = JOBS.comparison(job_id, sid, private)
    if operation == 'stress_status':
        return public
    if public['state'] != 'complete':
        if operation == 'stress_result':
            return public
        return {'error': 'The comparison has not completed', 'status': 409}
    if operation == 'stress_result':
        return dict(public, comparison=json.loads(json.dumps(document)))
    if operation == 'stress_cell':
        pack, scenario = payload.get('pack'), payload.get('scenario')
        if pack not in stress.PACKS or not isinstance(scenario, str):
            raise LookupError('No result for that pack and scenario')
        return stress.cell_detail(vectors, pack, scenario)
    # stress_export: the job's own privacy decides, before any exporter, directory or file is touched.
    if owner_private or private:
        raise PermissionError('Incognito comparisons cannot be exported')
    from utils import export
    options = {} if export_root is None else {'output_dir': export_root}
    paths = export.ExportEngine().export(json.loads(json.dumps(document)), title=stress_title(), formats=('md', 'html'), **options)
    from core.ingestion import PROJECT_ROOT
    from pathlib import Path
    folder = Path(paths['md_path']).parent
    try:
        location = str(folder.relative_to(PROJECT_ROOT))
    except ValueError:
        location = folder.name
    return {'id': job_id, 'state': 'exported', 'files': ['report.md', 'report.html'], 'location': location,
            'reference': folder.name.removeprefix('export-')}


def stress_title():
    return 'Multi-Pack Counterfactual Stress Test'


LEAD_OPERATIONS = ('lead_personas', 'lead_submit', 'lead_status', 'lead_result', 'lead_cancel', 'lead_replay')


def handle_lead(payload, *, ledger_path=None):
    """The daemon side of every lead persona operation, with the same ownership and privacy rules on IPC and HTTP.

    Raises LookupError (404), LeadError (422 with a safe message) or ValueError (422).
    """
    from core import lead_persona
    operation = payload.get('operation')
    if operation not in LEAD_OPERATIONS:
        raise ValueError('Unknown simulation operation')
    sid, private = payload.get('session_id'), payload.get('incognito', False)
    validate_session(sid, private)
    if operation == 'lead_personas':
        return lead_persona.catalog(payload.get('pack'))
    if operation == 'lead_submit':
        request = lead_persona.normalize_request(payload.get('request'))
        # One pack snapshot for the whole run, loaded here, and the lead must belong to it.
        return JOBS.submit_lead(sid, private, request, lead_persona.snapshot(request))
    if operation == 'lead_replay':
        replay_id = payload.get('replay_id')
        if not isinstance(replay_id, str) or not lead_persona.REPLAY_ID.fullmatch(replay_id):
            raise LookupError('Unknown simulation replay for this session')
        if private:
            return JOBS.lead_replay(replay_id, sid)
        return lead_persona.replay(replay_id, owner=sid, path=ledger_path or lead_persona.LEDGER_PATH)
    job_id = payload.get('job_id')
    if not isinstance(job_id, str) or not 1 <= len(job_id) <= 64:
        raise LookupError('Unknown simulation for this session')
    if operation == 'lead_cancel':
        return JOBS.discard_lead(job_id, sid, private)
    public, report = JOBS.lead(job_id, sid, private)
    if operation == 'lead_status' or public['state'] in ('queued', 'running'):
        return public
    return dict(public, simulation=json.loads(json.dumps(lead_persona.document(report, public), allow_nan=False)))


PACK_OPERATIONS = ('pack_active', 'pack_list', 'pack_read', 'pack_file', 'pack_preview', 'pack_correct', 'pack_submit', 'pack_status', 'pack_result', 'pack_cancel',
                   'pack_saved', 'pack_replay', 'pack_delete')


def handle_pack(payload, *, ledger_path=None):
    """The daemon side of the search-bar packs. Reading and previewing pasted data starts nothing and saves nothing.

    Raises LookupError (404), SeedError (422 with a safe message) or ValueError (422).
    """
    operation = payload.get('operation')
    if operation not in PACK_OPERATIONS:
        raise ValueError('Unknown pack operation')
    if operation == 'pack_active':                          # any kind of run, for the question before a restart or quit
        return {'running': JOBS.running()}
    if operation == 'pack_list':
        from core.swarm_packs import catalog
        return catalog()
    from core import pack_tools, seed_input
    if operation == 'pack_read':
        return seed_input.prepare(seed_input.translate(payload.get('text'), payload.get('input_type'),
                                                       payload.get('pack'), payload.get('question', '')))
    if operation == 'pack_file':
        return _on_card(pack_tools.read(payload))
    if operation == 'pack_preview':
        return _on_card(pack_tools.preview(payload.get('fields'), payload.get('tool')))
    if operation == 'pack_correct':
        return pack_tools.correct(payload)
    from core import pack_runs, simple_words
    sid, private = payload.get('session_id'), payload.get('incognito', False)
    validate_session(sid, private)
    if operation == 'pack_submit':
        return _submit_pack(payload, sid, private)
    if operation == 'pack_saved':
        return {'runs': [] if private else pack_runs.saved(sid, ledger_path)}
    if operation in ('pack_replay', 'pack_delete'):
        run_id = payload.get('run_id')
        if private or not isinstance(run_id, str):
            raise LookupError('Unknown pack run for this session')
        if operation == 'pack_delete':
            return pack_runs.delete(run_id, sid, ledger_path)
        saved = pack_runs.replay(run_id, sid, ledger_path)
        return dict(saved, simple=simple_words.result(saved))
    public, document = JOBS.pack_run(payload.get('job_id'), sid, private, cancel=operation == 'pack_cancel')
    if box := simple_words.stopped(public['state']):
        public['simple'] = box
    return dict(public, result=document and dict(document, simple=simple_words.result(document))) if operation == 'pack_result' else public


def _on_card(body):
    """The card with its box in simple words. A question about which sheet or which tool has no figures yet."""
    from core import simple_words
    return body if 'choose' in body else simple_words.on_card(body)


def _submit_pack(payload, session_id, private):
    """Start exactly what the review card showed: the text is rebuilt here and must match what was approved."""
    from core import pack_tools, seed_input
    from models.runtime import inspect_ollama_runtime
    from utils.seed_readers import SeedError
    prepared = pack_tools.preview(payload.get('fields'), payload.get('tool'))
    pack = seed_input.find_pack(prepared['fields']['pack'])
    if prepared['missing']:
        raise SeedError('Something is still missing: ' + prepared['missing'][0]['message'])
    if payload.get('pack_sha256') != pack.sha256 or prepared['pack']['sha256'] != pack.sha256:
        raise SeedError('This pack changed after you reviewed it. Check the review card again.')
    if payload.get('text_sha256') != prepared['text_sha256']:
        raise SeedError('The text no longer matches what you reviewed. Check the review card again.')
    if JOBS.pack_worker is None and not inspect_ollama_runtime()['available']:
        raise SeedError('Ollama is not running, so the personas cannot answer. Open Ollama, then press Run again.')
    return JOBS.submit_pack(session_id, private, prepared, pack)
