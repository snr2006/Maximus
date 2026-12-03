"""Run an isolated 256-persona local model benchmark and verify its trace on disk."""
import asyncio
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.backtest import LiveReplayLedger
from core.ingestion import canonical
from core.swarm import SwarmOrchestrator
from models.runtime import inspect_ollama_runtime


@contextmanager
def local_server(temp):
    if inspect_ollama_runtime()['available']:
        yield
        return
    binary = shutil.which('ollama')
    if not binary:
        raise RuntimeError('Ollama executable unavailable')
    env = dict(os.environ, OLLAMA_HOST='127.0.0.1:11434', OLLAMA_NO_CLOUD='1',
               OLLAMA_NOPRUNE='1', OLLAMA_NOHISTORY='1',
               OLLAMA_NUM_PARALLEL='2', OLLAMA_MAX_LOADED_MODELS='1', TMPDIR=temp)
    with open(Path(temp)/'ollama.log','wb') as log:
        server = subprocess.Popen([binary, 'serve'], start_new_session=True, stdin=subprocess.DEVNULL,
                                  stdout=log, stderr=log, env=env)
        try:
            for _ in range(60):
                if server.poll() is not None:
                    raise RuntimeError(f'Local Ollama exited during startup ({server.returncode})')
                if inspect_ollama_runtime()['available']:
                    break
                time.sleep(.1)
            else:
                raise TimeoutError('Local model server did not become ready')
            yield
        finally:
            try:
                os.killpg(server.pid, signal.SIGTERM)
            except ProcessLookupError:
                server.poll()
            try:
                server.wait(5)
            except subprocess.TimeoutExpired:
                os.killpg(server.pid, signal.SIGKILL)
                server.wait(2)


async def benchmark(temp):
    inventory = inspect_ollama_runtime()
    print('Installed local tags', inventory['tags'], flush=True)
    if not any('14b' in tag.lower() for tag in inventory['tags']):
        raise RuntimeError('This benchmark requires installed local 14B weights')
    emitted = -1
    def progress(state):
        nonlocal emitted
        completed = state['completed']
        if completed % 32 == 0 and completed > emitted:
            emitted = completed
            print(f'{completed}/256 returned', flush=True)
    prompt = ('A synthetic distributor can reserve 20 units from a second supplier at a 2% premium. '
              'Its current supplier can deliver 80 of the 100 units due Friday. Assess the proposed reservation.')
    with LiveReplayLedger(Path(temp)/'trace.db') as ledger:
        options = dict(ledger=ledger, run_seed=25, branch_id='local-benchmark')
        operator = SwarmOrchestrator()
        result = await operator.run_pack(prompt, 'supply_chain', on_update=progress, **options)
        recorded = await operator.run_pack(prompt, 'supply_chain', replay_mode='recorded', **options)
        print(json.dumps(dict(model=result['model'], valid=result['completed_agents'],
                              recorded_exact=canonical(result)==canonical(recorded), **result['metrics'])), flush=True)
        if result['status'] != 'complete' or canonical(result) != canonical(recorded):
            raise RuntimeError('Incomplete live ballots or recorded replay mismatch')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(dir=ROOT/'build', prefix='live-pack-') as temp:
        with local_server(temp):
            asyncio.run(benchmark(temp))
