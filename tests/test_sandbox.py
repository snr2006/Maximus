"""Real isolated Python workers; no model calls, credentials or host mutations."""

import asyncio
import contextlib
import io
import json
import os
from pathlib import Path
import signal
import socket
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from core import swarm
from utils import processes, sandbox


class SandboxTests(unittest.IsolatedAsyncioTestCase):
    def assert_reaped(self, pid):
        with self.assertRaises(ChildProcessError):
            os.waitpid(pid, os.WNOHANG)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        with self.assertRaises(ProcessLookupError):
            os.killpg(pid, 0)
        self.assertFalse(any(p.pid == pid for p in processes.CHILD_PROCESSES))

    async def test_math_filtering_and_seeded_simulation(self):
        code = '''import json, math, random, statistics
random.seed(17)
values = [random.randrange(10) for _ in range(100)]
print(json.dumps([math.factorial(8), statistics.mean([2,4,6]), sum(x for x in values if x % 2 == 0)]))'''
        result = await sandbox.SandboxManager().execute_python(code)
        self.assertEqual(result['exit_code'], 0, result)
        self.assertEqual(result['stderr'], '')
        self.assertEqual(json.loads(result['stdout'])[:2], [40320, 4])
        self.assertGreater(json.loads(result['stdout'])[2], 0)
        self.assertFalse(result['timed_out'])

    async def test_environment_is_allowlisted_and_python_is_isolated(self):
        code = '''import json, os, sys
print(json.dumps({'env':dict(os.environ),'isolated':sys.flags.isolated,
 'no_site':sys.flags.no_site,'no_bytecode':sys.dont_write_bytecode,'path':sys.path}))'''
        with patch.dict(os.environ, {'HOME': '/host-private-home', 'API_KEY': 'secret-fixture',
                                     'PYTHONPATH': '/host-private-path', 'MAXIMUS_SILENT': '0'}):
            result = await sandbox.SandboxManager().execute_python(code)
        self.assertEqual(result['exit_code'], 0, result)
        data = json.loads(result['stdout'])
        self.assertEqual(set(data['env']), {'PATH','LANG','LC_ALL','TZ','TMPDIR','MAXIMUS_SILENT'})
        self.assertEqual(data['env']['PATH'], '/usr/bin:/bin')
        self.assertEqual(data['env']['MAXIMUS_SILENT'], '1')
        self.assertTrue(data['isolated'] and data['no_site'] and data['no_bytecode'])
        self.assertNotIn('site-packages', str(data['path']))
        self.assertNotIn('secret-fixture', str(result))
        self.assertNotIn('/host-private', str(data))

    async def test_workspace_removed_and_successful_child_reaped(self):
        result = await sandbox.SandboxManager().execute_python(
            'import os, json; assert os.listdir() == ["runner.py"]; print(json.dumps([os.getcwd(), os.getpid()]))')
        self.assertEqual(result['exit_code'], 0, result)
        workspace, pid = json.loads(result['stdout'])
        self.assertFalse(Path(workspace).exists())
        self.assert_reaped(pid)

    async def test_host_files_and_native_file_access_are_denied(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'private-fixture'
            target.write_text('untouched')
            code = f'''import ctypes, os
path = {str(target)!r}
for mode in ['r','w']:
    try:
        open(path, mode)
    except PermissionError:
        print('denied')
    else:
        raise AssertionError('host file accessible')
libc = ctypes.CDLL(None, use_errno=True)
for flags in [os.O_RDONLY, os.O_WRONLY]:
    assert libc.open(path.encode(), flags) == -1
print('native denied')
try:
    open('scratch.txt', 'w')
except PermissionError:
    print('writes denied')
else:
    raise AssertionError('filesystem writes allowed')
'''
            result = await sandbox.SandboxManager().execute_python(code)
            self.assertEqual(result['exit_code'], 0, result)
            self.assertEqual(target.read_text(), 'untouched')
            self.assertEqual(result['stdout'], 'denied\ndenied\nnative denied\nwrites denied\n')

    async def test_python_network_and_dns_are_denied(self):
        result = await sandbox.SandboxManager().execute_python('''import socket, _socket
for operation in [socket.socket, _socket.socket, lambda: socket.getaddrinfo('localhost', 80)]:
    try:
        operation()
    except PermissionError:
        print('denied')
    else:
        raise AssertionError('network allowed')''')
        self.assertEqual(result['exit_code'], 0, result)
        self.assertEqual(result['stdout'], 'denied\ndenied\ndenied\n')

    async def test_native_tcp_and_unix_connections_are_blocked_by_kernel(self):
        with tempfile.TemporaryDirectory() as directory, \
                socket.socket() as tcp, socket.socket(socket.AF_UNIX) as unix:
            tcp.bind(('127.0.0.1', 0))
            tcp.listen(1)
            path = str(Path(directory) / 'isolated.sock')
            unix.bind(path)
            unix.listen(1)
            port = tcp.getsockname()[1]
            code = f'''import ctypes, errno, socket, struct
libc = ctypes.CDLL(None, use_errno=True)
addresses = [
 (socket.AF_INET, struct.pack('BBH4s8x',16,socket.AF_INET,socket.htons({port}),socket.inet_aton('127.0.0.1'))),
 (socket.AF_UNIX, bytes([len({path!r}.encode())+3,socket.AF_UNIX])+{path!r}.encode()+b'\\0')]
for family, address in addresses:
    fd = libc.socket(family, socket.SOCK_STREAM, 0)
    if fd >= 0:
        assert libc.connect(fd, address, len(address)) == -1, 'native network escaped'
        assert ctypes.get_errno() in (errno.EPERM, errno.EACCES), ctypes.get_errno()
        libc.close(fd)
    else:
        assert ctypes.get_errno() in (errno.EPERM, errno.EACCES), ctypes.get_errno()
    print('native denied')'''
            result = await sandbox.SandboxManager().execute_python(code)
            self.assertEqual(result['exit_code'], 0, result)
            self.assertEqual(result['stdout'], 'native denied\nnative denied\n')
            for listener in (tcp, unix):
                listener.settimeout(.02)
                with self.assertRaises(socket.timeout):
                    listener.accept()

    async def test_fork_exec_and_host_signals_are_blocked(self):
        code = '''import ctypes, os, subprocess, sys
for operation in [os.fork, lambda: subprocess.run(['/bin/echo','escaped']),
                  lambda: os.kill(os.getppid(), 0)]:
    try:
        operation()
    except PermissionError:
        print('denied')
    else:
        raise AssertionError('host operation allowed')
libc = ctypes.CDLL(None, use_errno=True)
pid = libc.fork()
if pid == 0:
    os._exit(0)
if pid > 0:
    os.waitpid(pid, 0)
assert pid == -1, 'native fork allowed'
assert libc.execl(b'/bin/echo', b'echo', b'escaped', ctypes.c_void_p()) == -1
size = ctypes.c_size_t()
process_args = (ctypes.c_int * 3)(1, 49, os.getppid())
assert libc.sysctl(process_args, 3, None, ctypes.byref(size), None, 0) == -1
print('native denied')'''
        result = await sandbox.SandboxManager().execute_python(code)
        self.assertEqual(result['exit_code'], 0, result)
        self.assertEqual(result['stdout'], 'denied\ndenied\ndenied\nnative denied\n')

    async def test_cpu_file_descriptor_and_core_limits_are_irreversible(self):
        code = '''import resource
for kind, maximum in [(resource.RLIMIT_CPU,2),(resource.RLIMIT_NOFILE,32),
                      (resource.RLIMIT_CORE,0),(resource.RLIMIT_FSIZE,0)]:
    soft, hard = resource.getrlimit(kind)
    assert soft <= maximum and hard <= maximum
    try:
        resource.setrlimit(kind, (hard+1,hard+1))
    except (ValueError,OSError):
        pass
    else:
        raise AssertionError('limit raised')
print('capped')'''
        result = await sandbox.SandboxManager().execute_python(code, timeout=2)
        self.assertEqual(result['exit_code'], 0, result)
        self.assertEqual(result['stdout'], 'capped\n')

    async def test_native_queries_cannot_read_a_peers_fake_credentials(self):
        peer = processes.Popen([sys.executable, '-I', '-S', '-B', '-c',
                                'import time; time.sleep(10)'],
            env={'PATH':'/usr/bin:/bin', 'API_KEY':'fake-peer-secret'},
            stdin=processes.DEVNULL, stdout=processes.DEVNULL, stderr=processes.DEVNULL)
        try:
            result = await sandbox.SandboxManager().execute_python(f'''import ctypes, errno
libc = ctypes.CDLL(None, use_errno=True)
size = ctypes.c_size_t()
mib = (ctypes.c_int * 3)(1, 49, {peer.pid})
status = libc.sysctl(mib, 3, None, ctypes.byref(size), None, 0)
if status == 0:
    buffer = ctypes.create_string_buffer(min(size.value, 512*1024))
    status = libc.sysctl(mib, 3, buffer, ctypes.byref(size), None, 0)
assert status == -1 and ctypes.get_errno() in (errno.EPERM, errno.EACCES)
print('inspection denied')''')
            self.assertEqual(result['exit_code'], 0, result)
            self.assertEqual(result['stdout'], 'inspection denied\n')
        finally:
            self.assertTrue(processes.kill_and_reap(peer))
        self.assert_reaped(peer.pid)

    async def test_wall_timeout_kills_group_reaps_and_wipes(self):
        result = await sandbox.SandboxManager().execute_python(
            'import os, json, time; print(json.dumps([os.getcwd(),os.getpid()])); time.sleep(30)', timeout=.3)
        self.assertTrue(result['timed_out'], result)
        self.assertEqual(result['exit_code'], -signal.SIGKILL)
        workspace, pid = json.loads(result['stdout'])
        self.assertFalse(Path(workspace).exists())
        self.assert_reaped(pid)

    async def test_memory_watchdog_kills_and_reaps(self):
        result = await sandbox.SandboxManager().execute_python('''import os, time
print(os.getpid())
blocks = []
while True:
    blocks.append(bytearray(4*1024*1024))
    time.sleep(.02)''', timeout=3, max_memory_mb=64)
        self.assertEqual(result.get('error'), 'memory_limit', result)
        self.assertFalse(result['timed_out'])
        self.assertIn(result['exit_code'], [-signal.SIGKILL, 79])
        self.assert_reaped(int(result['stdout'].strip()))

    async def test_output_flood_is_bounded_and_reaped(self):
        owned = []
        original = processes.Popen
        def spawn(*args, **kwargs):
            child = original(*args, **kwargs)
            owned.append(child)
            return child
        with patch.object(processes, 'Popen', side_effect=spawn):
            result = await sandbox.SandboxManager().execute_python(
                "import os; data=b'x'*4096\nwhile True: os.write(1,data)")
        self.assertEqual(result['error'], 'output_limit', result)
        self.assertLessEqual(len(result['stdout'].encode()), sandbox.MAX_OUTPUT_BYTES)
        self.assert_reaped(owned[0].pid)

    async def test_cancellation_and_global_capacity_release_all_resources(self):
        owned, workspaces = [], []
        ready = asyncio.Event()
        original = processes.Popen
        def spawn(*args, **kwargs):
            child = original(*args, **kwargs)
            owned.append(child)
            workspaces.append(kwargs['cwd'])
            if len(owned) == 2:
                ready.set()
            return child
        with patch.object(processes, 'Popen', side_effect=spawn):
            tasks = [asyncio.create_task(sandbox.SandboxManager().execute_python(
                'import time; time.sleep(20)')) for _ in range(2)]
            try:
                await asyncio.wait_for(ready.wait(), 2)
                busy = await sandbox.SandboxManager().execute_python('print(1)')
                self.assertEqual(busy['error'], 'sandbox_busy')
            finally:
                for task in tasks:
                    task.cancel()
                outcomes = await asyncio.gather(*tasks, return_exceptions=True)
            self.assertTrue(all(isinstance(outcome, asyncio.CancelledError) for outcome in outcomes))
        for child, workspace in zip(owned, workspaces):
            self.assert_reaped(child.pid)
            self.assertFalse(Path(workspace).exists())
            self.assertTrue(child.stdin.closed and child.stdout.closed and child.stderr.closed)
        self.assertEqual((await sandbox.SandboxManager().execute_python('print(42)'))['stdout'], '42\n')

    async def test_failures_and_invalid_limits_are_structured(self):
        for code in ['1/0', 'def broken(', 'raise SystemExit(5)']:
            result = await sandbox.SandboxManager().execute_python(code)
            self.assertNotEqual(result['exit_code'], 0, result)
            self.assertFalse(result['timed_out'])
        with patch.object(processes, 'Popen') as spawn:
            for code, options in [('', {}), (None, {}), ('x'*65537, {}),
                                  ('print(1)', {'timeout': float('nan')}),
                                  ('print(1)', {'timeout': -1}), ('print(1)', {'timeout': 31}),
                                  ('print(1)', {'max_memory_mb': 1024}),
                                  ('print(1)', {'max_memory_mb': True})]:
                result = await sandbox.SandboxManager().execute_python(code, **options)
                self.assertEqual(result['error'], 'invalid_request')
            spawn.assert_not_called()

    async def test_unavailable_monitor_or_platform_never_spawns_unisolated_code(self):
        with patch.object(processes, 'Popen') as spawn:
            with patch.object(sandbox.sys, 'platform', 'unsupported'):
                result = await sandbox.SandboxManager().execute_python('print(1)')
                self.assertEqual(result['error'], 'isolation_unavailable')
            with patch.object(sandbox, '_memory_reader', side_effect=OSError('fixture')):
                result = await sandbox.SandboxManager().execute_python('print(1)')
                self.assertEqual(result['error'], 'sandbox_unavailable')
            spawn.assert_not_called()

    async def test_monitor_failure_after_spawn_kills_and_reaps_worker(self):
        owned = []
        original = processes.Popen
        def spawn(*args, **kwargs):
            child = original(*args, **kwargs)
            owned.append(child)
            return child
        with patch.object(processes, 'Popen', side_effect=spawn), \
                patch.object(sandbox, '_memory_reader', return_value=Mock(side_effect=OSError('fixture'))):
            result = await sandbox.SandboxManager().execute_python('while True: pass')
        self.assertEqual(result['error'], 'monitor_unavailable')
        self.assertEqual(result['exit_code'], -signal.SIGKILL)
        self.assert_reaped(owned[0].pid)

    async def test_transient_monitor_sample_failures_do_not_discard_a_good_result(self):
        # Seen as err=monitor_unavailable with exit 0: sampling fails while a worker is exiting.
        samples = []
        def flaky(pid):
            samples.append(pid)
            if len(samples) <= sandbox.MONITOR_GRACE_SAMPLES - 1:
                raise OSError('fixture')
            return 1024
        with patch.object(sandbox, '_memory_reader', return_value=flaky):
            result = await sandbox.SandboxManager().execute_python('import time; time.sleep(.4); print(7)')
        self.assertIsNone(result.get('error'))
        self.assertEqual((result['exit_code'], result['stdout'].strip()), (0, '7'))
        self.assertGreater(len(samples), sandbox.MONITOR_GRACE_SAMPLES - 1)

    async def test_failed_spawn_wipes_workspace_and_releases_slot(self):
        workspaces = []
        def fail(*args, **kwargs):
            workspaces.append(kwargs['cwd'])
            raise OSError('fixture')
        with patch.object(processes, 'Popen', side_effect=fail):
            result = await sandbox.SandboxManager().execute_python('print(1)')
        self.assertEqual(result['error'], 'sandbox_unavailable')
        self.assertFalse(Path(workspaces[0]).exists())
        self.assertEqual((await sandbox.SandboxManager().execute_python('print(1)'))['exit_code'], 0)

    def test_runner_never_executes_payload_when_isolation_fails(self):
        from utils import _sandbox_runner as runner
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            payload = io.TextIOWrapper(io.BytesIO(json.dumps(
                {'code': 'print("MUST NOT EXECUTE")', 'memory_mb': 64, 'timeout': 1}).encode()))
            stdout, stderr = io.StringIO(), io.StringIO()
            with patch.object(runner.Path, 'cwd', return_value=workspace), \
                    patch.object(runner, '_isolate', side_effect=RuntimeError('fixture')), \
                    patch.object(runner.sys, 'stdin', payload), \
                    contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                self.assertEqual(runner.main(), 78)
            self.assertEqual(stdout.getvalue(), '')
            self.assertIn('code was not executed', stderr.getvalue())
            payload.close()


class SwarmSandboxTests(unittest.IsolatedAsyncioTestCase):
    def test_invalid_swarm_deadlines_cannot_disable_execution_bounds(self):
        for timeout in (float('nan'), float('inf'), 0, -1, True):
            with self.assertRaises(ValueError):
                swarm.SwarmOrchestrator(timeout=timeout)

    async def test_real_calculation_timeout_receipt_precedes_swarm_deadline(self):
        async def worker(task):
            return '{"tool":"execute_python","code":"import time; time.sleep(10)"}'
        states = []
        results = await swarm.SwarmOrchestrator(worker, timeout=.4).run(['calculate'], states.append)
        receipt = json.loads(results[0])['receipt']
        self.assertTrue(receipt['timed_out'])
        self.assertEqual(receipt['exit_code'], -signal.SIGKILL)
        self.assertEqual(states[-1]['state'], 'partial')

    async def test_real_calculation_receipts_and_errors_reach_aggregator_in_order(self):
        async def worker(task):
            return json.dumps({'tool': 'execute_python', 'code': task})
        states = []
        results = await swarm.SwarmOrchestrator(worker, timeout=3).run(
            ['print(sum(range(11)))', '1/0', 'import socket; socket.socket()'], states.append)
        receipts = [json.loads(value)['receipt'] for value in results]
        self.assertEqual(receipts[0]['stdout'], '55\n')
        self.assertEqual(receipts[0]['exit_code'], 0)
        self.assertTrue(all(r['exit_code'] != 0 for r in receipts[1:]))
        self.assertEqual(states[-1]['state'], 'partial')
        self.assertEqual(states[-1]['active'], 0)

    async def test_timeout_and_unexpected_sandbox_failure_do_not_crash_pool(self):
        async def worker(task):
            return json.dumps({'tool': 'execute_python', 'code': 'print(1)'}) if task else 'draft'
        for outcome in [{'stdout':'','stderr':'','exit_code':-9,'timed_out':True,'error':'timeout'},
                        RuntimeError('fixture')]:
            execute = AsyncMock(side_effect=outcome if isinstance(outcome, Exception) else None,
                                return_value=outcome)
            with patch.object(sandbox.SandboxManager, 'execute_python', execute):
                results = await swarm.SwarmOrchestrator(worker).run([True, False])
            self.assertEqual(results[1], 'draft')
            self.assertIn('error', json.loads(results[0])['receipt'])

    async def test_explicit_request_only_and_bounded_calculation_budget(self):
        values = ['```python\nprint(1)\n```', '{bad json', '{"tool":"shell","code":"bad"}',
                  'Calculate 2+2']
        async def worker(task):
            return task
        with patch.object(sandbox.SandboxManager, 'execute_python', AsyncMock()) as execute:
            self.assertEqual(await swarm.SwarmOrchestrator(worker).run(values), values)
            execute.assert_not_called()
        with patch.object(sandbox.SandboxManager, 'execute_python', AsyncMock(return_value={
                'stdout':'1','stderr':'','exit_code':0,'timed_out':False})) as execute:
            results = await swarm.SwarmOrchestrator(worker).run(
                ['{"tool":"execute_python","code":"print(1)"}'] * 6)
        self.assertEqual(execute.await_count, swarm.MAX_SANDBOX_RUNS)
        self.assertEqual(json.loads(results[-1])['receipt']['error'], 'sandbox_budget')

    async def test_swarm_cancellation_reaps_actual_sandbox_worker(self):
        started = asyncio.Event()
        owned = []
        original = processes.Popen
        def spawn(*args, **kwargs):
            child = original(*args, **kwargs)
            owned.append(child)
            started.set()
            return child
        async def worker(task):
            return '{"tool":"execute_python","code":"while True: pass"}'
        with patch.object(processes, 'Popen', side_effect=spawn):
            run = asyncio.create_task(swarm.SwarmOrchestrator(worker).run(['calculate']))
            await asyncio.wait_for(started.wait(), 2)
            run.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await run
        self.assertEqual(owned[0].returncode, -signal.SIGKILL)
        with self.assertRaises(ChildProcessError):
            os.waitpid(owned[0].pid, os.WNOHANG)

    def test_receipt_and_aggregation_size_limits_preserve_json(self):
        receipt = {'stdout':'\x00'*8192, 'stderr':'\x01'*8192, 'exit_code':0, 'timed_out':False}
        formatted = swarm._sandbox_result(receipt)
        self.assertLessEqual(len(formatted), 4000)
        self.assertTrue(json.loads(formatted)['receipt']['output_truncated'])
        async def worker(task):
            return formatted
        orchestrator = swarm.SwarmOrchestrator(worker)
        with patch.object(swarm, 'chunk_prompt', return_value=['task']*10):
            text = orchestrator.analyze('tasks', 'test-sandbox')
        self.assertLessEqual(len(text), 24000)
        for fragment in text.split('\n\n'):
            self.assertIn('receipt', json.loads(fragment.split(': ', 1)[1]))
