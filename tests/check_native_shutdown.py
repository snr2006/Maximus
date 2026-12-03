"""Optional isolated native signal smoke test; no live services or user data.

Run with .venv/bin/python tests/check_native_shutdown.py on macOS.
"""
import json, os, signal, subprocess, sys, tempfile, time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
source=r'''
import os, sys, time
from pathlib import Path
from unittest.mock import Mock, patch
from app import desktop, desktop_hotkey
from memory import db
import webview
root=Path(sys.argv[1])
db.DB_PATH=root/'fixture.db'
real_create=webview.create_window
real_instance=desktop.DesktopInstance
real_tick=desktop_hotkey.CocoaWindow._tick
ready=False

def tick(self, timer):
    global ready
    real_tick(self, timer)
    assert self.controller.window.native.level() == 0, 'Window must use normal macOS level'
    if self.quit_item is not None and not ready:
        (root/'ready').write_text('ready')
        ready=True
    if (root/'terminate').exists():
        (root/'terminate').unlink()
        self.app.terminate_(None)

def create(*args, **kwargs):
    kwargs.update(hidden=True, focus=False)
    return real_create(*args, **kwargs)

with patch.object(desktop, 'configure_runtime', return_value=root), \
     patch.object(desktop, 'DesktopInstance', side_effect=lambda: real_instance(root/'desktop.lock')), \
     patch('utils.logging_config.setup_service_logging'), \
     patch.object(desktop, 'DesktopServices', return_value=Mock()), \
     patch.object(desktop_hotkey.HotkeyMonitor, 'start'), \
     patch.object(desktop_hotkey.CocoaWindow, 'show'), \
     patch.object(desktop_hotkey.CocoaWindow, '_tick', tick), \
     patch.object(webview, 'create_window', create):
    desktop.run_desktop(0)
'''
for mode in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, 'native'):
    with tempfile.TemporaryDirectory(prefix='maximus-native-test-', dir='/tmp') as directory:
        folder=Path(directory)
        proc=subprocess.Popen([sys.executable,'-u','-c',source,directory], cwd=ROOT,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env={**os.environ,'MAXIMUS_SILENT':'1','MAXIMUS_TTS':'0','MAXIMUS_DUCK':'0'})
        try:
            deadline=time.monotonic()+15
            while not (folder/'ready').exists() and time.monotonic()<deadline and proc.poll() is None:
                time.sleep(.05)
            if not (folder/'ready').exists():
                proc.kill()
                out,err=proc.communicate(timeout=3)
                raise RuntimeError(f'native startup failed: {out} {err}')
            start=time.monotonic()
            if mode=='native':
                (folder/'terminate').touch()
            else:
                proc.send_signal(mode)
            out,err=proc.communicate(timeout=2)
            elapsed=time.monotonic()-start
            print(json.dumps({'mode':str(mode),'seconds':round(elapsed,3),'exit':proc.returncode}),flush=True)
            if proc.returncode!=0 or elapsed>=1:
                raise RuntimeError(f'native shutdown failed: {out} {err}')
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate(timeout=2)
