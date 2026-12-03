"""Optional macOS window/duplicate-launch check using temporary data and no hotkeys.

Run: .venv/bin/python tests/check_native_desktop.py
Briefly shows only its own test window. No live Maximus services or user data are used.
"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
SOURCE = r'''
import json, os, sys, time
from pathlib import Path
from unittest.mock import Mock, patch
from app import desktop, desktop_hotkey
from memory import db
import webview
root = Path(sys.argv[1])
db.DB_PATH = root / 'fixture.db'
real_instance, real_create = desktop.DesktopInstance, webview.create_window
real_tick, real_show = desktop_hotkey.CocoaWindow._tick, desktop_hotkey.CocoaWindow.show
ready = False
pending = None

def show(self):
    if ready:
        real_show(self)

def evaluate(self, script, callback):
    self.controller.window.native.contentView().evaluateJavaScript_completionHandler_(script, callback)

def tick(self, timer):
    global ready, pending
    real_tick(self, timer)
    window = self.controller.window
    if not ready and window.real_url and window.real_url.startswith('http://127.0.0.1:') and window.events.loaded.is_set():
        ready = True
        (root/'ready').write_text('ready')
    command = root/'command.json'
    if ready and command.exists() and pending is None:
        request = json.loads(command.read_text())
        command.unlink()
        op = request['op']
        if op == 'toggle':
            self.controller.toggle()
        elif op == 'minimize':
            window.native.miniaturize_(None)
        elif op == 'seed':
            evaluate(self, "document.getElementById('chat-input').value = 'unsent fixture draft'; document.getElementById('new-chat').focus();", lambda *_: None)
        elif op != 'state':
            raise RuntimeError(op)
        pending = (time.monotonic() + 0.35, request['reply'])
    if pending and time.monotonic() >= pending[0]:
        reply = pending[1]
        pending = None
        state = {'level': window.native.level(), 'visible': bool(window.native.isVisible()),
                 'minimized': bool(window.native.isMiniaturized()), 'focused': self.focused(), 'pid': os.getpid()}
        def complete(value, error):
            state['dom'] = json.loads(value) if value is not None else None
            state['error'] = str(error) if error else None
            (root/reply).write_text(json.dumps(state))
        evaluate(self, "JSON.stringify({focus: document.activeElement?.id, draft: document.getElementById('chat-input')?.value})", complete)

def create(*args, **kwargs):
    kwargs.update(hidden=True)
    return real_create('Maximus desktop verification', **kwargs)

with patch.object(desktop, 'configure_runtime', return_value=root), \
     patch.object(desktop, 'DesktopInstance', side_effect=lambda: real_instance(root/'desktop.lock')), \
     patch('utils.logging_config.setup_service_logging'), \
     patch.object(desktop, 'DesktopServices', return_value=Mock()), \
     patch.object(desktop_hotkey.HotkeyMonitor, 'start'), \
     patch.object(desktop_hotkey.CocoaWindow, 'show', show), \
     patch.object(desktop_hotkey.CocoaWindow, '_tick', tick), \
     patch.object(webview, 'create_window', create):
    desktop.run_desktop(0)
'''
DUPLICATE = r'''
import sys
from pathlib import Path
from unittest.mock import patch
from app import desktop
from app.desktop_instance import DesktopInstance
with patch.object(desktop, 'DesktopInstance', side_effect=lambda: DesktopInstance(Path(sys.argv[1])/'desktop.lock')), \
     patch.object(desktop, '_run_desktop', side_effect=AssertionError('duplicate GUI started')):
    desktop.run_desktop(0)
'''


def main():
    with tempfile.TemporaryDirectory(prefix='maximus-desktop-test-', dir='/tmp') as directory:
        root = Path(directory)
        process = subprocess.Popen([sys.executable, '-u', '-c', SOURCE, directory], cwd=ROOT,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env={**os.environ, 'MAXIMUS_SILENT':'1', 'MAXIMUS_TTS':'0', 'MAXIMUS_DUCK':'0'})
        try:
            def wait(path):
                deadline = time.monotonic() + 15
                while not path.exists() and time.monotonic() < deadline and process.poll() is None:
                    time.sleep(0.03)
                if not path.exists():
                    raise RuntimeError('Native fixture did not respond')
                return path.read_text()
            wait(root/'ready')
            sequence = 0
            def command(op):
                nonlocal sequence
                sequence += 1
                name = f'reply-{sequence}.json'
                temporary = root/'command.tmp'
                temporary.write_text(json.dumps({'op': op, 'reply': name}))
                temporary.replace(root/'command.json')
                state = json.loads(wait(root/name))
                assert state['error'] is None, state
                assert state['level'] == 0 and state['pid'] == process.pid, state
                return state
            def summon():
                start = time.monotonic()
                result = subprocess.run([sys.executable, '-c', DUPLICATE, directory], cwd=ROOT,
                                        capture_output=True, text=True, timeout=2)
                assert result.returncode == 0, result.stderr
                assert time.monotonic() - start < 1.0
                state = command('state')
                assert state['visible'] and not state['minimized'] and state['focused'], state
                assert state['dom']['focus'] == 'chat-input', state
                assert state['dom']['draft'] == 'unsent fixture draft', state
            command('seed')
            summon()
            assert not command('toggle')['visible']
            summon()
            assert command('minimize')['minimized']
            summon()
            assert not command('toggle')['visible']
            start = time.monotonic()
            process.send_signal(signal.SIGTERM)
            output, error = process.communicate(timeout=2)
            assert process.returncode == 0, (output, error)
            assert time.monotonic() - start < 1.0
            assert not (root/'desktop.sock').exists()
            print('PASS normal window level; one process; duplicate summon; active hide; minimized restore; chat focus/draft retention; clean SIGTERM.')
        finally:
            if process.poll() is None:
                process.kill()
                output, error = process.communicate(timeout=2)
                if error:
                    print(error, file=sys.stderr)


if __name__ == '__main__':
    main()
