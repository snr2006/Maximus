"""Observe a native say process exit and an owned Ollama runner release its slot."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import signal
import statistics
import sys
import tempfile
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.main import trigger_barge_in
from models import llm
from scripts.benchmark_live_pack import local_server
from tests.voice_pcm import voiced_frame
from utils import tts
from voice.vad import StreamingVAD


def measure(folder, trials=8):
    log = Path(folder) / 'ollama.log'
    if not log.is_file():
        raise RuntimeError('Runner-release timing requires the log of a benchmark-owned local server.')
    voice = tts.get_deep_male_voice()
    speaker = tts.Speaker(voice=voice, enabled=True, duck_enabled=False)
    original_command = tts.build_say_command
    def silent_output(text, **options):
        program, *args = original_command(text, **options)
        return [program, '-o', str(Path(folder) / 'speech.aiff'), *args]
    prompt = [{'role':'user', 'content':'Count upward from one, spelling out each number on its own line.'}]
    observations = []
    with ThreadPoolExecutor(max_workers=1) as pool, patch.object(tts, '_speaker', speaker), \
            patch.object(speaker, 'available', return_value=voice is not None), \
            patch.object(tts, 'build_say_command', side_effect=silent_output):
        for _ in range(trials):
            llm.clear_cancellation()
            streaming = threading.Event()
            future = pool.submit(llm.query_ollama, prompt, None, lambda fragment: streaming.set())
            try:
                if not streaming.wait(14):
                    if future.done():
                        future.result()
                    raise TimeoutError('Local model did not begin streaming')
                detector = StreamingVAD()
                for i in range(9):
                    detector.feed(voiced_frame(i, 1000), playback=True)
                if not speaker.speak('The synthetic local inventory report is ready for review. ' * 40):
                    raise RuntimeError('File-only speech synthesis did not start')
                deadline = time.monotonic() + 2
                while not speaker.is_speaking() and time.monotonic() < deadline:
                    time.sleep(.001)
                child = speaker._process
                if child is None or child.poll() is not None:
                    raise RuntimeError('No active native speech process')
                with log.open('rb') as stream:
                    stream.seek(0, os.SEEK_END)
                    for i in range(9, 21):
                        time.sleep(.01)
                        onset = detector.feed(voiced_frame(i, 6000), playback=True)
                        if onset is not None:
                            break
                    else:
                        raise RuntimeError('Voiced interruption was missed')
                    trigger_barge_in(onset)
                    disconnected_ms = (time.monotonic_ns() - onset) / 1e6
                    if llm.MEMORY_BUDGET.active != 0:
                        raise RuntimeError('Cancelled inference retained its local admission slot')
                    admission_released_ms = (time.monotonic_ns() - onset) / 1e6
                    stopped = released = handler_done = None
                    tail = b''
                    deadline = time.monotonic() + 3
                    while (stopped is None or released is None) and time.monotonic() < deadline:
                        if stopped is None and child.poll() is not None:
                            stopped = (time.monotonic_ns() - onset) / 1e6
                        tail = (tail + stream.read(16384))[-32768:]
                        if handler_done is None and b'[GIN]' in tail and b'/api/chat' in tail:
                            handler_done = (time.monotonic_ns() - onset) / 1e6
                        if released is None and re.search(rb'slot\s+release:.*stop processing', tail):
                            released = (time.monotonic_ns() - onset) / 1e6
                        time.sleep(.001)
                if child.returncode != -signal.SIGKILL or released is None:
                    raise RuntimeError('Native say exit or server-side slot release was unobserved')
                try:
                    future.result(2)
                except llm.GenerationCancelled:
                    observations.append((disconnected_ms, stopped, handler_done, released, admission_released_ms))
                else:
                    raise RuntimeError('Superseded generation completed normally')
            finally:
                llm.request_cancellation(wait_seconds=0)
                speaker.stop()
        llm.clear_cancellation()
    metrics = {}
    for name, samples in zip(('client_disconnect', 'say_waitpid', 'http_handler_exit', 'runner_slot_release',
                             'local_admission_release'),
                             zip(*observations)):
        values = sorted(value for value in samples if value is not None)
        metrics[name] = {'observed': len(values), 'mean_ms': statistics.mean(values) if values else None,
                         'p95_ms': values[(95 * len(values) + 99) // 100 - 1] if values else None}
    return {'backend': detector.backend, 'model': llm.effective_model(), 'trials': trials, **metrics}


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(dir=ROOT/'build', prefix='native-interruption-') as temp:
        with local_server(temp):
            print(json.dumps(measure(temp)), flush=True)
