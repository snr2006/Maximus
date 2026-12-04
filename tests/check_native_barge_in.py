"""Measure the interruption of one local generation, endpoint by endpoint.

Every timing is relative to the synthetic voice onset (monotonic clock, `StreamingVAD` onset) and is
labelled with what was observed:

  direct       an instrumented event inside this process (patched wrappers, no log or poll involved)
  observed_at  the moment a log line was first read from a benchmark-owned Ollama server (1 ms poll),
               an upper bound on when the server wrote it
  proxy        a client-visible consequence (first token of the next request); it says how soon the
               user is served again, not when the backend runner released its slot

Run on a benchmark-owned server (default) to get Ollama's handler exit and runner slot release from its
own log. `--server shared` uses the user's server read-only: those two endpoints are then reported as
unavailable instead of being guessed. The user's server is never restarted, unloaded or reconfigured.

    .venv/bin/python tests/check_native_barge_in.py [--server owned|shared] [--trials 8] [--warmups 2]
                                                    [--no-followup] [--label NAME] [--output FILE]
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import select
import sys
import tempfile
import threading
import time
import urllib.request
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import main as app_main
from core.hardware import AdmissionLease
from models import llm
from scripts.benchmark_live_pack import local_server
from tests.probe_support import LogEvents, correlate_trial, memory_state, power_state, summarize
from tests.voice_pcm import voiced_frame
from utils import tts
from voice.vad import StreamingVAD

CLOCK = time.monotonic_ns
PROMPT = [{'role': 'user', 'content': 'Count upward from one, spelling out each number on its own line.'}]
FOLLOWUP = [{'role': 'user', 'content': 'Reply with the single word ready.'}]
SPEECH = 'The synthetic local inventory report is ready for review. ' * 40
ENDPOINTS = {
    'onset_to_trigger_entry': ('direct', 'start of voice onset to entry of app.main.trigger_barge_in (includes the '
                                         'two-slice onset qualification)'),
    'playback_flush': ('direct', 'return of Speaker.stop(): queue emptied, SIGKILL sent to the say process group'),
    'say_exit': ('direct', 'kqueue NOTE_EXIT wake-up for the file-only say child (event-driven, not polled)'),
    'client_shutdown': ('direct', 'return of the first socket shutdown of the cancelled request (llm._close_socket)'),
    'admission_release': ('direct', 'return of the first effective AdmissionLease.release after the cancel'),
    'trigger_return': ('direct', 'return of app.main.trigger_barge_in'),
    'generation_terminated': ('direct', 'done-callback of the cancelled query_ollama call (GenerationCancelled)'),
    'http_handler_exit': ('observed_at', 'first [GIN] /api/chat line read from the owned server log'),
    'runner_slot_release': ('observed_at', 'first llama-server "slot release ... stop processing" line read'),
    'followup_first_token': ('proxy', 'first streamed fragment of an immediate follow-up request; not runner release'),
    'followup_wait': ('proxy', 'follow-up submit to its first fragment, right after the cancel (user-facing wait)'),
    'followup_control_wait': ('proxy', 'the same request on an idle warm runner, no cancel before it (control)'),
}
LOG_ENDPOINTS = ('http_handler_exit', 'runner_slot_release')


def loaded_models(origin):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f'{origin}/api/ps', timeout=2) as response:
            return sorted(item.get('name', '?') for item in json.loads(response.read(262145)).get('models', []))
    except (OSError, ValueError):
        return None


def preload(server, keep_alive, timeout=240):
    """Load the model without generating anything, so measured trials are warm."""
    payload = {'model': llm.effective_model(), 'messages': []}
    if keep_alive:
        payload['keep_alive'] = keep_alive
    request = urllib.request.Request(server.chat_url, data=json.dumps(payload).encode(),
                                     headers={'Content-Type': 'application/json'})
    started = CLOCK()
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout) as response:
        response.read(65536)
    return (CLOCK() - started) / 1e6


class Tailer(threading.Thread):
    """Reads a benchmark-owned server log and stamps each complete line with its first-read time."""

    def __init__(self, path):
        super().__init__(name='ollama-log-tailer', daemon=True)
        self.path, self.parsed, self.halt = path, LogEvents(), threading.Event()
        self.ready = threading.Event()

    def run(self):
        with open(self.path, 'rb') as stream:
            stream.seek(0, os.SEEK_END)
            self.ready.set()
            while not self.halt.is_set():
                data = stream.read(65536)
                if data:
                    self.parsed.feed(data, CLOCK())
                else:
                    self.halt.wait(.001)

    def events(self):
        return list(self.parsed.events)


def ms(start, value):
    return None if value is None else (value - start) / 1e6


def run_trial(index, warmup, folder, speaker, pool, tailer, followup):
    recorded = SimpleNamespace(sockets=[], admissions=[], cancel_calls=[], stop_calls=[], late=[], tokens=0,
                               first_token=None, request_id=None, follow_first=None, follow_request=None)
    def on_text(fragment):
        now = CLOCK()
        recorded.tokens += 1
        if recorded.first_token is None:
            recorded.first_token = now
            recorded.request_id = llm._current_request.get().request_id
            streaming.set()
        elif recorded.trigger_call is not None and now >= recorded.trigger_call:
            recorded.late.append(now)
    def on_follow(fragment):
        if recorded.follow_first is None:
            recorded.follow_first = CLOCK()
            recorded.follow_request = llm._current_request.get().request_id
    recorded.trigger_call = recorded.follow_submit = None
    original_close, original_release, original_stop = llm._close_socket, AdmissionLease.release, speaker.stop
    def timed_close(connection):
        entry = CLOCK()
        try:
            return original_close(connection)
        finally:
            recorded.sockets.append((entry, CLOCK()))
    def timed_release(self):
        entry = CLOCK()
        effective = original_release(self)
        recorded.admissions.append((entry, CLOCK(), effective))
        return effective
    def timed_stop():
        entry = CLOCK()
        try:
            return original_stop()
        finally:
            recorded.stop_calls.append((entry, CLOCK()))
    streaming = threading.Event()
    done = {}
    trial_start = CLOCK()
    llm.clear_cancellation()
    with patch.object(llm, '_close_socket', timed_close), patch.object(AdmissionLease, 'release', timed_release), \
            patch.object(speaker, 'stop', timed_stop):
        future = pool.submit(llm.query_ollama, PROMPT, None, on_text)
        future.add_done_callback(lambda f: done.setdefault('cancelled', CLOCK()))
        follow = None
        try:
            if not streaming.wait(14):
                if future.done():
                    future.result()
                raise TimeoutError('Local model did not begin streaming')
            detector = StreamingVAD()
            for i in range(9):
                detector.feed(voiced_frame(i, 1000), playback=True)
            if not speaker.speak(SPEECH):
                raise RuntimeError('File-only speech synthesis did not start')
            deadline = time.monotonic() + 2
            while not speaker.is_speaking() and time.monotonic() < deadline:
                time.sleep(.001)
            child = speaker._process
            if child is None or child.poll() is not None:
                raise RuntimeError('No active native speech process')
            exit_ns, armed = {}, threading.Event()
            def watch(pid=child.pid):
                queue = select.kqueue()
                try:
                    event = select.kevent(pid, filter=select.KQ_FILTER_PROC, flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                                          fflags=select.KQ_NOTE_EXIT)
                    queue.control([event], 0, 0)
                    armed.set()
                    if queue.control(None, 1, 5):
                        exit_ns['at'] = CLOCK()
                except OSError:
                    armed.set()  # the process was already gone: the exit stays unobserved rather than guessed
                finally:
                    queue.close()
            threading.Thread(target=watch, name='say-exit-watch', daemon=True).start()
            if not armed.wait(1):
                raise RuntimeError('Exit watcher did not arm')
            for i in range(9, 21):
                time.sleep(.01)
                onset = detector.feed(voiced_frame(i, 6000), playback=True)
                if onset is not None:
                    break
            else:
                raise RuntimeError('Voiced interruption was missed')
            recorded.trigger_call = CLOCK()
            app_main.trigger_barge_in(onset)
            trigger_return = CLOCK()
            if followup:
                llm.clear_cancellation()
                recorded.follow_submit = CLOCK()
                follow = pool.submit(llm.query_ollama, FOLLOWUP, None, on_follow)
            try:
                future.result(5)
            except llm.GenerationCancelled:
                pass
            else:
                raise RuntimeError('Superseded generation completed normally')
            if follow is not None:
                follow.result(30)
            # Give the owned server's log time to show both requests' lines before attributing them.
            if tailer is not None:
                expected = 2 if followup else 1
                deadline = time.monotonic() + 3
                def seen():
                    after = [e for e in tailer.events() if e.arrived_ns >= onset]
                    return (sum(e.kind == 'release' for e in after) >= expected
                            and sum(e.kind == 'handler' and e.path == '/api/chat' for e in after) >= expected)
                while not seen() and time.monotonic() < deadline:
                    time.sleep(.005)
            if child.poll() is None and not exit_ns:
                time.sleep(.05)
            result = {'trial': index, 'warmup': warmup, 'request_id': recorded.request_id,
                      'followup_request_id': recorded.follow_request, 'ms': {}, 'status': {}}
            after_cancel = [e for e in recorded.sockets if e[0] >= recorded.trigger_call]
            release = [e for e in recorded.admissions if e[0] >= recorded.trigger_call and e[2]]
            measured = {
                'onset_to_trigger_entry': recorded.trigger_call,
                'playback_flush': recorded.stop_calls[0][1] if recorded.stop_calls else None,
                'say_exit': exit_ns.get('at'),
                'client_shutdown': after_cancel[0][1] if after_cancel else None,
                'admission_release': release[0][1] if release else None,
                'trigger_return': trigger_return,
                'generation_terminated': done.get('cancelled'),
                'followup_first_token': recorded.follow_first if followup else None,
            }
            wait = ms(recorded.follow_submit, recorded.follow_first) if followup and recorded.follow_first else None
            for name, value in measured.items():
                result['ms'][name] = ms(onset, value)
                result['status'][name] = 'observed' if value is not None else 'missing'
            result['ms']['followup_wait'] = wait
            result['status']['followup_wait'] = 'observed' if wait is not None else 'missing'
            if tailer is not None:
                found = correlate_trial(tailer.events(), trial_start_ns=trial_start, onset_ns=onset,
                                        followup_first_token_ns=recorded.follow_first)
                for name, key in (('http_handler_exit', 'handler'), ('runner_slot_release', 'release')):
                    status, arrived = found[key][0], found[key][1]
                    result['ms'][name] = ms(onset, arrived)
                    result['status'][name] = status
                result['runner_task'] = found['release'][2]
            else:
                for name in LOG_ENDPOINTS:
                    result['ms'][name] = None
                    result['status'][name] = 'unavailable'
            result['fragments_after_cancel'] = len(recorded.late)
            result['fragments_before_cancel'] = recorded.tokens - len(recorded.late)
            result['say_returncode'] = child.returncode
            result['onset_to_trigger_ms'] = ms(onset, recorded.trigger_call)
            result['trigger_to_shutdown_ms'] = (ms(recorded.trigger_call, after_cancel[0][0]) if after_cancel else None)
            result['admissions_active_after'] = llm.MEMORY_BUDGET.active
            return result
        finally:
            llm.request_cancellation(wait_seconds=0)
            speaker.stop()
            for pending in (future, follow):
                if pending is not None:
                    try:
                        pending.result(20)
                    except Exception:
                        pass


def control_waits(pool, count):
    """Submit-to-first-token of the follow-up request on an idle warm runner, with no cancel before it."""
    waits = []
    for _ in range(count):
        first = []
        llm.clear_cancellation()
        started = CLOCK()
        future = pool.submit(llm.query_ollama, FOLLOWUP, None, lambda fragment: first or first.append(CLOCK()))
        try:
            future.result(30)
        except Exception:
            continue
        if first:
            waits.append(ms(started, first[0]))
        time.sleep(.3)
    return waits


def measure(folder, server, trials=8, warmups=2, followup=True):
    voice = tts.get_deep_male_voice()
    speaker = tts.Speaker(voice=voice, enabled=True, duck_enabled=False)
    original_command = tts.build_say_command
    def silent_output(text, **options):
        program, *args = original_command(text, **options)
        return [program, '-o', str(Path(folder) / 'speech.aiff'), *args]
    tailer = Tailer(server.log_path) if server.owned and server.log_path else None
    results, errors, controls = [], [], []
    memory = {'before_load': memory_state()}
    shared_before = loaded_models(f'http://127.0.0.1:11434') if server.owned and server.port != 11434 else None
    preload_ms = preload(server, '15m' if server.owned else None)
    loaded = loaded_models(server.origin)
    memory['after_load'] = memory_state()
    if tailer is not None:
        tailer.start()
        tailer.ready.wait(2)
    with ThreadPoolExecutor(max_workers=2) as pool, patch.object(tts, '_speaker', speaker), \
            patch.object(speaker, 'available', return_value=voice is not None), \
            patch.object(tts, 'build_say_command', side_effect=silent_output):
        try:
            for index in range(-warmups, trials):
                try:
                    results.append(run_trial(index, index < 0, folder, speaker, pool, tailer, followup))
                except Exception as error:  # a failed trial lowers its denominators; it is never dropped silently
                    errors.append({'trial': index, 'error': f'{type(error).__name__}: {error}'})
            if followup:
                controls = control_waits(pool, trials)
        finally:
            llm.request_cancellation(wait_seconds=0)
            speaker.stop()
            llm.clear_cancellation()
            if tailer is not None:
                tailer.halt.set()
                tailer.join(2)
    memory['after_trials'] = memory_state()
    measured = [row for row in results if not row['warmup']]
    endpoints = {}
    for name, (kind, source) in ENDPOINTS.items():
        rows = measured
        if name == 'followup_control_wait':
            info = summarize(controls, trials if followup else 0)
            info.update(kind=kind, source=source, ambiguous=0, unavailable=None if followup else 'followup_disabled')
            endpoints[name] = info
            continue
        values = [row['ms'][name] for row in rows if row['status'][name] == 'observed']
        info = summarize(values, trials)
        statuses = [row['status'][name] for row in rows]
        info.update(kind=kind, source=source,
                    ambiguous=statuses.count('ambiguous'),
                    unavailable=('shared_server_log_not_read' if name in LOG_ENDPOINTS and tailer is None else None))
        endpoints[name] = info
    detector = StreamingVAD()
    return {'schema': 'maximus.native_barge_in/2', 'trials': trials, 'warmups': warmups, 'completed_trials': len(measured),
            'errors': errors, 'backend': detector.backend, 'model': llm.effective_model(),
            'server': {'owned': server.owned, 'port': server.port, 'version': server.version,
                       'config': server.config, 'loaded_after_preload': loaded, 'preload_ms': preload_ms,
                       'warm': True, 'concurrency': {'maximus_inference_lanes': 2, 'probe_in_flight': 1 if not followup else 2},
                       'shared_loaded_before': shared_before,
                       'shared_loaded_after': loaded_models('http://127.0.0.1:11434') if server.owned and server.port != 11434 else None},
            'workload': {'cancelled': 'synthetic counting prompt, streaming', 'followup': FOLLOWUP[0]['content'] if followup else None,
                         'speech': 'file-only say',
                         'onset': f'StreamingVAD {detector.backend} onset (two qualifying 10 ms slices inside its frame)'},
            'power': power_state(), 'memory': memory, 'endpoints': endpoints,
            'fragments_after_cancel': [row['fragments_after_cancel'] for row in measured],
            'admissions_active_after': [row['admissions_active_after'] for row in measured],
            'say_returncodes': sorted({row['say_returncode'] for row in measured}),
            'trial_rows': results}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--server', choices=('owned', 'shared'), default='owned')
    parser.add_argument('--trials', type=int, default=8)
    parser.add_argument('--warmups', type=int, default=2)
    parser.add_argument('--no-followup', action='store_true')
    parser.add_argument('--label', default='run')
    parser.add_argument('--output')
    args = parser.parse_args(argv)
    if not 1 <= args.trials <= 64 or not 0 <= args.warmups <= 8:
        parser.error('trials must be 1-64 and warmups 0-8')
    (ROOT / 'build').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / 'build', prefix='native-interruption-') as temp:
        with local_server(temp, mode=args.server) as server:
            report = measure(temp, server, args.trials, args.warmups, not args.no_followup)
    report['label'] = args.label
    text = json.dumps(report)
    if args.output:
        Path(args.output).write_text(text + '\n')
    print(text, flush=True)
    complete = report['completed_trials'] == args.trials and not report['errors']
    return 0 if complete else 2


if __name__ == '__main__':
    raise SystemExit(main())
