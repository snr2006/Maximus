"""Integrated macOS audit. Synthetic inputs, real SQLite, Unix IPC, say and Seatbelt.

All generated test data is placed in temporary directories below the project.
The deployment run repeats the swarm and replay transports on the installed socket.
"""
import asyncio
from contextlib import closing, contextmanager
from html.parser import HTMLParser
import io
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import sqlite3
import stat
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

from core import assistant, backtest, hardware, swarm
from core.graph_memory import LocalGraphMemory
from core.ingestion import DataIngestionEngine, PROJECT_ROOT, canonical
from core.replay_telemetry import validate as validate_replay
from memory import db, memory_manager
from models.local_config import configured_model
from utils import ipc, memory, processes, tts
from utils import export as export_utils
from utils.export import ExportEngine
from utils.sandbox import SandboxManager
from voice import stt

T1, T2, T3, T4 = (f'2020-01-0{day}T00:00:00Z' for day in range(1, 5))
from tests import isolation


def setUpModule():
    isolation.module_setup('e2eaudit')


def tearDownModule():
    isolation.module_teardown('e2eaudit')


FIXTURE = PROJECT_ROOT / 'tests/fixtures/backtest_synthetic.json'


def scratch(parent=None):
    parent = parent or PROJECT_ROOT / 'build'
    parent.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(dir=parent, prefix='audit-')


def packet(path, operation, **fields):
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
        raise ValueError('Expected an owned private Unix socket')
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(2)
        client.connect(str(path))
        client.sendall(canonical(dict(operation=operation, **fields)).encode() + b'\n')
        result = bytearray()
        while chunk := client.recv(1024):
            result.extend(chunk)
            if len(result) > 4096:
                raise ValueError('Oversized telemetry response')
        return json.loads(result)


@contextmanager
def listener(path, session_handler=None):
    def unexpected(*args):
        raise AssertionError('Telemetry invoked the chat handler')
    server = ipc.TextIpcServer(unexpected, path, session_handler=session_handler)
    server.start()
    try:
        yield server
    finally:
        server.stop(timeout=2)
        if server._thread.is_alive() or path.exists():
            raise AssertionError('IPC server did not shut down')


def check_group_reaped(pid):
    try:
        os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        pass
    else:
        raise AssertionError(f'Child {pid} was not previously reaped')
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return
    raise AssertionError(f'Owned process group {pid} still exists')


def audit_sample():
    stages = []
    read = hardware._read
    def record(command):
        stages.append(command[0])
        return read(command)
    with patch.object(hardware, '_read', side_effect=record):
        sample = hardware.ResourceMonitor().sample()
    assert '/usr/bin/vm_stat' in stages and '/usr/bin/memory_pressure' in stages
    assert sample.memory_pressure is not None and 0 <= sample.memory_pressure <= 1
    assert sample.cpu_load is not None and sample.thermal_limit is not None
    return sample


async def exercise_pack(path, sid, *, controlled):
    """Live production scheduler, synthetic ballots and real publish/read round trips."""
    gate = hardware.AdaptiveGate()
    monitor = hardware.ResourceMonitor()
    if controlled:
        gate.policy = hardware.LanePolicy(4)
        class Trace:
            def __init__(self):
                self.index = 0

            async def read(self):
                self.index += 1
                high = self.index == 1 or self.index >= 16
                return hardware.ResourceSample(.91 if high else .30, .15, 1., 16 * 1024**3, 0)
        monitor = Trace()
    samples, errors, lanes, peak = [], [], set(), 0
    next_count = 0
    sentinel = object()
    previous = sentinel

    def update(state):
        nonlocal next_count, previous, peak
        if 'inference_lanes' in state:
            lanes.add(state['inference_lanes'])
        peak = max(peak, state['active'])
        if state['completed'] < next_count and 'aligned' not in state:
            return
        if previous == state:
            return
        previous = dict(state)
        next_count = state['completed'] + 32
        try:
            if packet(path, 'swarm_publish', session_id=sid, metrics=state) != {'ok':True}:
                raise ValueError('Swarm publish rejected')
            observed = packet(path, 'swarm_snapshot', session_id=sid)
            if observed != state:
                raise ValueError('Published swarm metrics changed in transit')
            samples.append(observed)
        except Exception as exc:
            errors.append(str(exc))  # The production observer intentionally isolates failures.

    async def ballot(_):
        await asyncio.sleep(.008 if controlled else .002)
        return '{"position":"support","confidence":0.75,"summary":"Synthetic operating case.","risks":[]}'
    operator = swarm.SwarmOrchestrator(ballot, 4, 20, adaptive=True, resource_monitor=monitor, gate=gate)
    if controlled:
        with patch.object(hardware, 'SAMPLE_INTERVAL', .012), patch.object(swarm, 'SAMPLE_INTERVAL', .012):
            result = await operator.run_pack('Evaluate the synthetic delivery plan.', 'finance', on_update=update)
    else:
        result = await operator.run_pack('Evaluate the synthetic delivery plan.', 'finance', on_update=update)
    assert not errors, errors
    assert result['completed_agents'] == 256 and result['consensus']['winning_share'] == 1
    assert len(samples) >= 8 and samples[-1]['aligned'] == 256 and samples[-1]['active'] == 0
    assert gate.active == 0 and peak <= 4
    if controlled:
        assert lanes == {1, 2, 3, 4} and peak == 4, (lanes, peak)
        assert gate.policy.lanes == 1
    return result, samples


async def exercise_replay(path, root, reports):
    """Record what actually enters sandbox batches, inject after the first tick starts."""
    rows = json.loads(FIXTURE.read_text())
    # Unique sentinels distinguish current labels from known prior labels/observations.
    for row, target in zip(rows, [8001, 8002, 8003]):
        row['actual'] = target
    feed = root / 'feed.json'
    feed.write_text(json.dumps(rows))
    db_path = root / 'credibility.db'
    graph_sizes = []
    with LocalGraphMemory(':memory:') as graph:
        for i in range(384):
            graph.upsert_node(f'archive:{i:03}', {'value':i, 'detail':'synthetic warehouse evidence'},
                              observed_at=T1, available_at=T1)
        graph.upsert_node('late-only', {'secret':'FUTURE-NODE'}, observed_at=T1, available_at=T4)
        fingerprint = graph.fingerprint()
        engine = backtest.ReplayEngine(pack='finance', seed=25, graph=graph, credibility_path=db_path, telemetry_path=path)
        original = engine._execute_batch
        branch_id = None
        saw_injected = False
        async def inspect(view, agents):
            nonlocal branch_id, saw_injected
            tick = next(i for i, row in enumerate(rows) if row['timestamp'][:10] == view['timestamp'][:10])
            data = canonical(view)
            assert 'FUTURE-NODE' not in data and 'late-only' not in data
            assert all(str(row['actual']) not in data for row in rows[tick:])
            if tick == 0 and branch_id is None:
                branch_id = engine.inject_counterfactual({'features':{'signal':40}}, 1)
            if tick == 1 and view['observation']['signal'] == 40:
                saw_injected = True
            assert view['graph']['compression']['source_nodes'] >= 384
            graph_sizes.append(len(canonical(view['graph']).encode()))
            return await original(view, agents)
        with patch.object(engine, '_execute_batch', side_effect=inspect):
            run = await engine.run(feed, feature_columns=['signal'], signal_field='signal', report_dir=reports)
        assert graph.fingerprint() == fingerprint
        assert saw_injected and max(graph_sizes) <= 2048
    report = run['report']
    branch = report['branches'][0]
    assert branch['timeline'] == branch_id and branch['ticks'][0] == report['ticks'][0]
    assert branch['prediction_delta'][1] != 0 and run['telemetry'] == {'delivered':11,'failed':0}
    with closing(sqlite3.connect(db_path)) as conn:
        aggregate = conn.execute('SELECT count(*),min(samples),max(samples),min(agent_credibility_score),max(agent_credibility_score) FROM agent_credibility').fetchone()
        assert aggregate[:3] == (256, 3, 3), aggregate
        assert aggregate[3] != .5 and 0 < aggregate[3] <= aggregate[4] <= 1
        assert conn.execute('SELECT count(*) FROM agent_evidence').fetchone()[0] == 768
    last = validate_replay(packet(path, 'replay_snapshot'))
    assert last['state'] == 'complete' and last['actual'] == 8003 and last['agent_count'] == 256
    assert last['divergence_delta'] == last['predicted'] - last['actual']
    return run, max(graph_sizes), last


class DocumentTags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags, self.assets, self.ids = [], [], []
    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        self.tags.append(tag)
        if 'id' in fields:
            self.ids.append(fields['id'])
        if tag == 'script' and 'src' in fields:
            self.assets.append(fields['src'])


def check_export(data, target):
    paths = ExportEngine().export(data, output_dir=target, title='Synthetic Audit Review')
    html = Path(paths['html_path'])
    md = Path(paths['md_path'])
    assert html.is_relative_to(target) and md.parent == html.parent
    parsed = DocumentTags()
    parsed.feed(html.read_text())
    assert parsed.tags.count('h1') == 1 and 'article' in parsed.tags and parsed.tags.count('section') >= 4
    assert not {'script','iframe','form'}.intersection(parsed.tags)
    assert md.read_text().startswith('# Synthetic Audit Review') and '## ' in md.read_text()
    assert stat.S_IMODE(html.stat().st_mode) == stat.S_IMODE(md.stat().st_mode) == 0o600


class FullStackAudit(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(scratch()))

    def test_saved_and_private_commands_through_real_socket_and_sqlite_restart(self):
        bank = memory_manager.MemoryBank(self.root/'facts.db')
        self.enterContext(patch.object(db, 'DB_PATH', self.root/'chat.db'))
        self.enterContext(patch.object(memory_manager, '_default_bank', bank))
        self.enterContext(patch.object(assistant, 'is_online', return_value=True))
        self.enterContext(patch.object(assistant, 'query_ollama', return_value={'content':'Synthetic answer.'}))
        first = assistant.MaximusAssistant()
        bank.remember_fact('testing','audit','Persisted test fact')
        sid = memory.create_session('Audit scratch')
        path = self.root/'ipc.sock'
        def handler(command, session_id, **options):
            return first.process_input(command, session_id=session_id, modality='text', **options)
        with listener(path, handler):
            self.assertEqual(ipc.send_session_command('Explain quarterly planning.', sid, path), 'Synthetic answer.')
            def dumps():
                with closing(sqlite3.connect(db.DB_PATH)) as chat, closing(sqlite3.connect(bank.path)) as facts:
                    return list(chat.iterdump()), list(facts.iterdump())
            before = dumps()
            private = 'incognito-' + str(uuid.uuid4())
            with patch.object(db,'_connect',side_effect=AssertionError('Incognito opened chat DB')), \
                 patch.object(bank,'_connect',side_effect=AssertionError('Incognito opened fact DB')):
                self.assertEqual(ipc.send_session_command('Explain private marker 394.', private, path, incognito=True), 'Synthetic answer.')
            self.assertEqual(dumps(), before)
        first = assistant.MaximusAssistant()
        with listener(path, handler):
            self.assertEqual(ipc.send_session_command('Explain saved planning again.', sid, path), 'Synthetic answer.')
            self.assertEqual([m['content'] for m in memory.get_session_messages(sid)],
                ['Explain quarterly planning.', 'Synthetic answer.', 'Explain saved planning again.', 'Synthetic answer.'])
            self.assertIn('Persisted test fact', memory_manager.MemoryBank(bank.path).list_all_facts())
            self.assertEqual(packet(path,'swarm_snapshot',session_id=sid)['state'],'idle')

    def test_invalid_particle_publish_does_not_replace_last_good_snapshot(self):
        path = self.root/'ipc.sock'
        sid = 'audit-' + uuid.uuid4().hex
        state = dict(state='running',total=256,active=2,completed=64,progress=.25)
        with listener(path):
            self.assertEqual(packet(path,'swarm_publish',session_id=sid,metrics=state), {'ok':True})
            for invalid in (dict(state,private_text='synthetic'), dict(state,active=256), dict(state,aligned=65)):
                self.assertIn('error',packet(path,'swarm_publish',session_id=sid,metrics=invalid))
                self.assertEqual(packet(path,'swarm_snapshot',session_id=sid),state)

    def test_native_voice_interrupt_echo_tail_and_reaping(self):
        voice = tts.get_deep_male_voice('Absent Audit Voice')
        self.assertIn(voice.split(' (')[0] if voice else None, tts.DEEP_MALE_VOICES)
        speaker = tts.Speaker(voice=voice, enabled=True, duck_enabled=False)
        # Route actual macOS synthesis to a disposable file. No sound-device or volume operation.
        original = tts.build_say_command
        def file_command(text, **kwargs):
            command = original(text, **kwargs)
            capture = self.root/'silent.aiff'
            return ['/usr/bin/say', '-o', str(capture), '-r', '10', *command[1:]]
        phrase = 'The archived synthetic delivery report is ready for review. ' * 30
        with patch.object(tts, 'build_say_command', side_effect=file_command), patch.object(speaker, 'available', return_value=True):
            self.addCleanup(speaker.stop)
            self.assertTrue(speaker.speak(phrase))
            deadline = time.monotonic() + 3
            while speaker.currently_speaking() is None and time.monotonic() < deadline:
                time.sleep(.001)
            child = speaker._process
            self.assertIsNotNone(child)
            worker = speaker._worker
            current, recent = speaker.echo_candidates()
            self.assertTrue(stt.is_echo('archived synthetic delivery report', recent, current=current))
            action = stt.decide_heard('stop',active=True,speaking=True,current=current,recent=recent,speech_confirmed=True)
            self.assertEqual(action[0], stt.BARGE_IN)
            start = time.perf_counter()
            speaker.stop()
            self.assertEqual(child.wait(timeout=.05), -signal.SIGKILL)
            elapsed = (time.perf_counter() - start) * 1000
            self.assertLess(elapsed, 50)
            self.assertTrue(speaker.echo_guard_active())
            self.assertTrue(stt.is_echo('archived synthetic delivery report', speaker.recently_spoken()))
            time.sleep(.46)
            self.assertTrue(speaker.echo_guard_active())
            time.sleep(.08)
            self.assertFalse(speaker.echo_guard_active())
            check_group_reaped(child.pid)
            worker.join(timeout=tts.WORKER_IDLE_SECONDS + 1)
            self.assertIsNone(speaker._worker)
            print(f'AUDIT voice={voice} kill_to_waitpid_ms={elapsed:.2f} echo_tail_s={tts.ECHO_TAIL_SECONDS:.3f}', flush=True)

    def test_native_monitor_and_256_agent_pressure_trace_to_ipc_and_export(self):
        sample = audit_sample()
        for name in ('finance','defense','supply_chain'):
            pack = swarm.SwarmOrchestrator.load_pack(name)
            self.assertEqual(len({a.id for a in pack.agents}), 256)
        path = self.root/'ipc.sock'
        with listener(path), scratch(export_utils.EXPORT_ROOT) as dest:
            result, states = asyncio.run(exercise_pack(path, 'audit-pack-' + uuid.uuid4().hex, controlled=True))
            self.assertEqual(result['status'], 'complete')
            self.assertTrue(all('brief' not in state for state in states))
            check_export(result, Path(dest))
        self.assertFalse(Path(dest).exists())
        print(f'AUDIT native_pressure={sample.memory_pressure:.3f} cpu={sample.cpu_load:.3f} thermal={sample.thermal_limit:.2f} lanes=1,2,3,4', flush=True)

    def test_real_sandbox_success_timeout_and_memory_ceiling(self):
        manager = SandboxManager(workspace_root=self.root/'workers')
        prefix = "import os, time, json\nprint(json.dumps([os.getpid(), os.getcwd()]),flush=True)\n"
        jobs = [('print(sum(i*i for i in range(100)))', 2, 128, None),
                ('time.sleep(5)', .35, 128, 'timeout'),
                ('chunks=[]\nwhile True:\n chunks.append(bytearray(2*1024*1024))\n time.sleep(.015)', 3, 64, 'memory_limit')]
        for body, timeout, cap, error in jobs:
            # The parent's PID receipt also exists if a busy Mac kills the worker
            # before Python reaches the first user statement.
            from utils import processes
            spawned = []
            launch = processes.Popen
            def observe(*args, **kwargs):
                child = launch(*args, **kwargs)
                spawned.append((child.pid, str(kwargs['cwd'])))
                return child
            with patch.object(processes, 'Popen', side_effect=observe):
                result = asyncio.run(manager.execute_python(prefix+body, timeout=timeout, max_memory_mb=cap))
            self.assertEqual(result.get('error'),error,result)
            lines = result['stdout'].splitlines()
            (pid, working), = spawned
            if lines or error != 'timeout':
                self.assertEqual(json.loads(lines[0]), [pid, working])
            self.assertFalse(Path(working).exists())
            check_group_reaped(pid)
            if error is None:
                self.assertEqual(int(lines[1]),328350)
            elif error == 'timeout':
                self.assertTrue(result['timed_out'])
                self.assertEqual(result['exit_code'], -signal.SIGKILL)
        self.assertEqual(list((self.root/'workers').iterdir()), [])

    def test_pull_push_multihop_corrections_and_high_node_compression(self):
        ingest = DataIngestionEngine()
        data = {'finance': b'<Envelope><Cube><Cube time="2020-01-01"><Cube currency="USD" rate="1.2"/></Cube></Cube></Envelope>',
                'weather': json.dumps({'current':{'time':1577836800,'temperature_2m':23.5},
                                       'current_units':{'temperature_2m':'°C'}}).encode()}
        def response(req, timeout):
            self.assertLessEqual(timeout, 5)
            feed = 'finance' if req.full_url.startswith('https://www.ecb.europa.eu/') else 'weather'
            return io.BytesIO(data[feed])
        fx = ingest.pull('finance', opener=response, clock=lambda:T2)
        weather = ingest.pull('weather', latitude=12,longitude=77,opener=response,clock=lambda:T2)
        self.assertEqual((fx.value,weather.value),(1.2,23.5))
        self.assertEqual(fx.available_at[:10],T2[:10])
        with self.assertRaises(ValueError):
            ingest.pull('finance', opener=response, clock=lambda:'2019-01-01T00:00:00Z')
        with self.assertRaises(ValueError):
            ingest.pull('weather',latitude=0,longitude=0,opener=lambda *_args, **_kw: io.BytesIO(b'x'*262145))
        graph_path = self.root/'graph.db'
        with LocalGraphMemory(graph_path) as graph:
            for observation in (fx,weather): observation.store(graph)
            graph.upsert_node('port',{'name':'Port'},observed_at=T1,available_at=T2)
            def edge(identity, a, b):
                graph.upsert_edge(identity,a,b,'relates',observed_at=T1,available_at=T2)
            edge('a',fx.entity,'port'); edge('b','port',weather.entity); edge('c',weather.entity,fx.entity)
            self.assertEqual(graph.traverse(fx.entity,T1)['nodes'],[])
            graph.delete('b',kind='edge',observed_at=T3,available_at=T3)
            for i in range(1000):
                graph.upsert_node(f'cold:{i}', {'text':'Historical synthetic evidence '*8},observed_at=T1,available_at=T1)
            before = graph.fingerprint()
            summary = graph.snapshot(T2)
            self.assertLessEqual(len(canonical(summary).encode()),2048)
            self.assertGreater(summary['compression']['compressed_nodes'],900)
            self.assertTrue(all(len(c['vector'])==32 for c in summary['compression']['clusters']))
        with LocalGraphMemory(graph_path) as graph:
            self.assertEqual(graph.fingerprint(),before)
            self.assertEqual(graph.traverse(fx.entity,T2,max_hops=2)['nodes'][-1],{'id':weather.entity,'hops':2})
            self.assertEqual(len(graph.traverse(fx.entity,T3)['nodes']),2)
        csv_file = self.root/'feed.csv'
        csv_file.write_text('timestamp,signal,actual,outcome_timestamp\n' + '\n'.join(
            ','.join(str(row[k]) for k in ('timestamp','signal','actual','outcome_timestamp')) for row in json.loads(FIXTURE.read_text())))
        self.assertEqual(ingest.push(csv_file,feature_columns=['signal']), ingest.push(FIXTURE,feature_columns=['signal']))

    def test_real_nexus_workers_temporal_isolation_ledger_score_and_reports(self):
        path = self.root/'ipc.sock'
        with listener(path), scratch(backtest.REPORT_ROOT) as reports, scratch(export_utils.EXPORT_ROOT) as dest:
            run, size, _ = asyncio.run(exercise_replay(path, self.root, Path(reports)))
            check_export(run,Path(dest))
            print(f'AUDIT graph_context_max_bytes={size} sandbox_forecasts=1280 telemetry=11/11', flush=True)
        self.assertFalse(Path(dest).exists())
        self.assertFalse(Path(reports).exists())

    def test_hud_assets_javascript_syntax_actual_render_and_browser_cleanup(self):
        markup = DocumentTags()
        markup.feed((PROJECT_ROOT/'ui/templates/chat.html').read_text())
        self.assertEqual(len(markup.ids),len(set(markup.ids)))
        self.assertTrue({'hud-core','divergence-line','swarm-status'} <= set(markup.ids))
        node = os.environ.get('MAXIMUS_TEST_NODE') or shutil.which('node')
        if not node:
            bundled = Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node'
            node = str(bundled) if bundled.is_file() else None
        self.assertIsNotNone(node, 'Full rendering audit requires Node and Playwright')
        env = dict(os.environ, TMPDIR=str(self.root), MAXIMUS_TEST_OUTPUT=str(self.root))
        if not env.get('NODE_PATH'):
            env['NODE_PATH'] = str(Path(node).resolve().parents[1]/'node_modules')
        for url in markup.assets:
            self.assertTrue(url.startswith('/assets/'))
            processes.run([node,'--check',str(PROJECT_ROOT/'ui/static'/url.removeprefix('/assets/'))],
                          capture_output=True,check=True,timeout=5,env=env)
        for script in ('test_incognito_frontend.js', 'test_optimization_frontend.js', 'test_hud_browser.js'):
            r = processes.run([node,str(PROJECT_ROOT/'tests'/script)],capture_output=True,text=True,timeout=55,env=env)
            self.assertEqual(r.returncode,0,r.stderr)
            if script == 'test_hud_browser.js':
                self.assertIn('PASS WebGL:', r.stdout)
                print('AUDIT ' + r.stdout.splitlines()[0],flush=True)
        self.assertTrue(all((self.root/f'hud-three-{mode}.png').stat().st_size > 1000 for mode in ('desktop','mobile','light')))

    def test_model_configuration_is_literal_and_has_explicit_precedence(self):
        path = self.root/'.env'
        path.write_text('ANOTHER=value\nLLM_MODEL="audit:one"\n')
        with patch.dict(os.environ):
            os.environ.pop('LLM_MODEL',None)
            self.assertEqual(configured_model(path),'audit:one')
            os.environ['LLM_MODEL']='audit:two'
            self.assertEqual(configured_model(path),'audit:two')
            os.environ['LLM_MODEL']='$(not-a-command)'
            with self.assertRaises(ValueError): configured_model(path)


if __name__ == '__main__':
    unittest.main()
