"""Run an isolated 256-persona local model benchmark and verify its trace on disk."""
import asyncio
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.backtest import LiveReplayLedger
from core.ingestion import canonical
from core.swarm import SwarmOrchestrator
from models import llm, runtime
from models.runtime import inspect_ollama_runtime
from tests.probe_support import memory_state


SHARED_PORT = 11434
OWNED_PORTS = range(11435, 11461)
MIN_FREE_PERCENT = 35   # kern.memorystatus_level an isolated 14B runner may be started under
MAX_SWAP_MIB = 8192   # macOS keeps stale swap; only a pathological level blocks a start


class LocalServer:
    """Where a benchmark's inference goes. `log_path` exists only for a server this run owns."""

    def __init__(self, owned, port, log_path=None, version=None, config=None):
        self.owned, self.port, self.log_path = owned, port, log_path
        self.version, self.config = version, config or {}

    @property
    def origin(self):
        return f'http://127.0.0.1:{self.port}'

    @property
    def chat_url(self):
        return f'{self.origin}/api/chat'


def _json_get(origin, endpoint, timeout=1.0):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f'{origin}/api/{endpoint}', timeout=timeout) as response:
        return json.loads(response.read(262145))


def _free_port():
    for port in OWNED_PORTS:
        with socket.socket() as probe:
            try:
                probe.bind(('127.0.0.1', port))
            except OSError:
                continue
            return port
    raise RuntimeError('No free loopback port for an isolated Ollama server')


def _stop_group(server):
    try:
        os.killpg(server.pid, signal.SIGTERM)
    except ProcessLookupError:
        server.poll()
    try:
        server.wait(5)
    except subprocess.TimeoutExpired:
        os.killpg(server.pid, signal.SIGKILL)
        server.wait(2)


def _environment(port, temp, num_parallel, keep_alive):
    return dict(os.environ, OLLAMA_HOST=f'127.0.0.1:{port}', OLLAMA_NO_CLOUD='1', OLLAMA_NOPRUNE='1',
                OLLAMA_NOHISTORY='1', OLLAMA_NUM_PARALLEL=str(num_parallel), OLLAMA_MAX_LOADED_MODELS='1',
                OLLAMA_KEEP_ALIVE=keep_alive, TMPDIR=str(temp))


def _start(binary, port, temp, num_parallel, keep_alive):
    log_path = Path(temp) / 'ollama.log'
    with open(log_path, 'wb') as log:
        server = subprocess.Popen([binary, 'serve'], start_new_session=True, stdin=subprocess.DEVNULL,
                                  stdout=log, stderr=log, env=_environment(port, temp, num_parallel, keep_alive))
    try:
        for _ in range(100):
            if server.poll() is not None:
                raise RuntimeError(f'Local Ollama exited during startup ({server.returncode})')
            try:
                version = _json_get(f'http://127.0.0.1:{port}', 'version')['version']
                return server, log_path, version
            except (OSError, ValueError, KeyError):
                time.sleep(.1)
        raise TimeoutError('Local model server did not become ready')
    except BaseException:
        _stop_group(server)
        raise


@contextmanager
def local_server(temp, *, mode='auto', num_parallel=2, keep_alive='15m'):
    """Provide a loopback Ollama endpoint and say who owns it.

    auto    reuse the user's server on 11434 when it answers, otherwise start one this run owns there
            (the swarm worker's own client is bound to 11434, so the live pack uses auto or shared)
    shared  require the user's server; only request-attributable client observations are possible
    owned   an isolated server on its own loopback port with its own log; this process's endpoints are
            redirected to it. Refused while the shared server holds a loaded model (two 14B runners would
            compete for unified memory) or when free memory / swap is outside the stated guard.
    The user's server is never restarted, unloaded or reconfigured; only a process started here is stopped.
    """
    if mode not in {'auto', 'shared', 'owned'}:
        raise ValueError('mode must be auto, shared or owned')
    shared = inspect_ollama_runtime()
    if mode in {'auto', 'shared'} and shared['available']:
        try:
            version = _json_get(f'http://127.0.0.1:{SHARED_PORT}', 'version')['version']
        except (OSError, ValueError, KeyError):
            version = None
        yield LocalServer(False, SHARED_PORT, None, version, {'num_parallel': None})
        return
    if mode == 'shared':
        raise RuntimeError('The shared Ollama server is not available')
    binary = shutil.which('ollama')
    if not binary:
        raise RuntimeError('Ollama executable unavailable')
    if mode == 'auto':
        server, log_path, version = _start(binary, SHARED_PORT, temp, num_parallel, keep_alive)
        try:
            yield LocalServer(True, SHARED_PORT, log_path, version, {'num_parallel': num_parallel})
        finally:
            _stop_group(server)
        return
    if shared['available'] and shared['loaded']:
        raise RuntimeError('The shared Ollama server already holds a loaded model; an isolated runner would '
                           'compete with it for memory')
    state = memory_state()
    if state['free_percent'] is not None and state['free_percent'] < MIN_FREE_PERCENT:
        raise RuntimeError(f"Free memory {state['free_percent']}% is below the {MIN_FREE_PERCENT}% guard")
    if state['swap_used_mib'] is not None and state['swap_used_mib'] > MAX_SWAP_MIB:
        raise RuntimeError(f"Swap use {state['swap_used_mib']:.0f} MiB is above the {MAX_SWAP_MIB} MiB guard")
    port = _free_port()
    server, log_path, version = _start(binary, port, temp, num_parallel, keep_alive)
    handle = LocalServer(True, port, log_path, version, {'num_parallel': num_parallel, 'keep_alive': keep_alive,
                                                         'memory_before': state})
    runtime._cache = (0., None)
    try:
        with patch.object(runtime, 'OLLAMA_ORIGIN', handle.origin), \
                patch.object(llm, 'OLLAMA_URL', handle.chat_url), \
                patch.object(llm, '_revive_ollama', lambda: None):
            yield handle
    finally:
        runtime._cache = (0., None)
        _stop_group(server)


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
