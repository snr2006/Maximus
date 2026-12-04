"""Bounded session-owned background simulations; private jobs exist only in RAM."""
from collections import OrderedDict
import threading
import time
import uuid

from core import events
from core.data_envelope import MaximusDataEnvelope

MAX_JOBS = 32
MAX_PENDING = 8
WORKERS = 2
RESULT_TTL = 300.


def validate_session(session_id, incognito):
    from utils.memory import is_incognito_session, get_session
    if type(incognito) is not bool or not isinstance(session_id, str) or not 1 <= len(session_id) <= 128:
        raise ValueError('Invalid job session')
    if is_incognito_session(session_id) != incognito:
        raise ValueError('Temporary jobs require a separate Incognito session')
    if not incognito and get_session(session_id) is None:
        raise ValueError('Chat session does not exist')


class SwarmJobs:
    def __init__(self, factory=None):
        self.factory = factory
        self.lock = threading.RLock()
        self.jobs = OrderedDict()
        self.workers = set()
        self.closed = False

    def _prune(self):
        now = time.monotonic()
        for key, job in list(self.jobs.items()):
            if job['state'] in ('complete', 'cancelled', 'failed') and now-job['updated'] > RESULT_TTL:
                del self.jobs[key]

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

    @staticmethod
    def _public(job, result=False):
        value = {key: job[key] for key in ('id', 'state', 'session_id', 'incognito')}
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
            self.jobs.clear()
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
