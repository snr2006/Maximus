"""Real process locks and isolated show-window IPC; never touch live Maximus."""

import os
from pathlib import Path
import select
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from app.desktop_instance import DesktopInstance, request_desktop_show
from core import daemon
from utils.instance_lock import InstanceLock

ROOT = Path(__file__).resolve().parents[1]


class InstanceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='maximus-lock-')
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'desktop.lock'

    def instance(self):
        instance = DesktopInstance(self.path)
        self.addCleanup(instance.close)
        return instance

    def test_duplicate_summons_owner_without_binding_or_unlinking_its_socket(self):
        owner, duplicate = self.instance(), self.instance()
        self.assertTrue(owner.acquire())
        identity = owner.path.stat().st_ino
        self.assertTrue(owner.thread.daemon)
        self.assertEqual(stat.S_IMODE(owner.path.stat().st_mode), 0o600)
        self.assertFalse(duplicate.acquire())
        self.assertTrue(duplicate.summon())
        self.assertTrue(owner.show_requested.wait(1))
        duplicate.close()
        self.assertEqual(owner.path.stat().st_ino, identity)
        self.assertFalse(InstanceLock(self.path).acquire())

    def test_pid_is_informational_and_lock_inode_survives_release(self):
        self.path.write_text('999999999\n')
        first, second = InstanceLock(self.path), InstanceLock(self.path)
        self.addCleanup(first.release)
        self.addCleanup(second.release)
        self.assertTrue(first.acquire())
        self.assertEqual(self.path.read_text(), f'{os.getpid()}\n')
        inode = self.path.stat().st_ino
        self.assertFalse(second.acquire())
        first.release()
        self.assertTrue(second.acquire())
        self.assertEqual(self.path.stat().st_ino, inode)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_rejects_symlink_and_hardlinked_lock_without_modifying_target(self):
        target = self.path.parent / 'unrelated'
        target.write_text('keep')
        self.path.symlink_to(target)
        with self.assertRaises(OSError):
            InstanceLock(self.path).acquire()
        self.path.unlink()
        os.link(target, self.path)
        with self.assertRaises(RuntimeError):
            InstanceLock(self.path).acquire()
        self.assertEqual(target.read_text(), 'keep')

    def test_stale_socket_recovered_but_live_socket_and_unrelated_files_preserved(self):
        endpoint = self.path.with_suffix('.sock')
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as stale:
            stale.bind(str(endpoint))
        owner = self.instance()
        self.assertTrue(owner.acquire())
        owner.close()
        endpoint.write_text('keep')
        with self.assertRaises(RuntimeError):
            self.instance().acquire()
        self.assertEqual(endpoint.read_text(), 'keep')
        endpoint.unlink()
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as live:
            live.bind(str(endpoint))
            inode = endpoint.stat().st_ino
            with self.assertRaises(RuntimeError):
                self.instance().acquire()
            self.assertEqual(endpoint.stat().st_ino, inode)

    def test_control_endpoint_only_accepts_show_and_does_not_delete_replacements(self):
        owner = self.instance()
        owner.acquire()
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as client:
            client.sendto(b'show; execute tool', str(owner.path))
        self.assertFalse(owner.show_requested.wait(0.15))
        self.assertTrue(request_desktop_show(self.path))
        self.assertTrue(owner.show_requested.wait(1))
        owner.path.unlink()
        owner.path.write_text('replacement')
        owner.close()
        self.assertEqual(owner.path.read_text(), 'replacement')

    def test_crashed_owner_releases_flock_and_next_launch_cleans_its_stale_socket(self):
        source = '''
import sys, threading
from app.desktop_instance import DesktopInstance
instance = DesktopInstance(sys.argv[1])
assert instance.acquire()
print('ready', flush=True)
threading.Event().wait()
'''
        process = subprocess.Popen([sys.executable, '-u', '-c', source, str(self.path)],
                                   cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            self.assertTrue(select.select([process.stdout], [], [], 5)[0])
            self.assertEqual(process.stdout.readline().strip(), 'ready')
            self.assertFalse(self.instance().acquire())
            process.kill()
            process.communicate(timeout=2)
            self.assertTrue(self.path.with_suffix('.sock').exists())
            self.assertTrue(self.instance().acquire())
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=2)

    def test_simultaneous_process_launches_elect_exactly_one_owner(self):
        source = '''
import sys
from app.desktop_instance import DesktopInstance
sys.stdin.readline()
instance = DesktopInstance(sys.argv[1])
try:
    owner = instance.acquire()
    if not owner:
        assert instance.summon()
    print(int(owner), flush=True)
    sys.stdin.readline()
finally:
    instance.close()
'''
        children = [subprocess.Popen([sys.executable, '-u', '-c', source, str(self.path)],
                    cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    for _ in range(3)]
        try:
            for child in children:
                child.stdin.write('start\n')
                child.stdin.flush()
            results = []
            for child in children:
                self.assertTrue(select.select([child.stdout], [], [], 5)[0])
                results.append(child.stdout.readline().strip())
            self.assertEqual(sorted(results), ['0', '0', '1'])
            for child in children:
                _, error = child.communicate('done\n', timeout=2)
                self.assertEqual(child.returncode, 0, error)
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                    child.communicate(timeout=2)

    def test_daemon_duplicate_summons_desktop_and_skips_all_runtime_initialization(self):
        first = InstanceLock(self.path)
        self.assertTrue(first.acquire())
        self.addCleanup(first.release)
        with patch.object(daemon, 'DAEMON_LOCK_PATH', self.path), \
                patch('app.desktop_instance.request_desktop_show') as show:
            self.assertIsNone(daemon.claim_instance())
        show.assert_called_once_with()
        from app import main
        with patch.object(main, 'DAEMON_MODE', True), \
                patch.object(main, 'claim_instance', return_value=None), \
                patch.object(main, '_start_runtime') as runtime:
            main.start()
        runtime.assert_not_called()

    def test_daemon_lock_is_released_after_startup_error(self):
        from app import main
        lock = Mock()
        with patch.object(main, 'DAEMON_MODE', True), patch.object(main, 'claim_instance', return_value=lock), \
                patch.object(main, '_start_runtime', side_effect=RuntimeError('startup failed')):
            with self.assertRaisesRegex(RuntimeError, 'startup failed'):
                main.start()
        lock.release.assert_called_once_with()
