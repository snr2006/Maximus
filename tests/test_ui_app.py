"""Exercise the compiled macOS app's worker without dialogs or notifications.

Run: python3 -m unittest tests.test_ui_app
Uses an isolated socket and the real text client; never contacts the live daemon.
"""

import os
import plistlib
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from utils.ipc import TextIpcServer


ROOT = Path(__file__).resolve().parents[1]
HARNESS = '''
on run argv
    set uiScript to load script (POSIX file (item 1 of argv))
    uiScript's configure(item 2 of argv, item 3 of argv)
    if not uiScript's startRequest(item 4 of argv) then return "SKIPPED"
    -- The test server waits for this: a synchronous worker would deadlock.
    do shell script "/usr/bin/touch " & quoted form of (item 5 of argv)
    repeat 200 times
        if uiScript's requestFinished() then
            set resultText to uiScript's collectOutput()
            if uiScript's requestDirectory is not "" then error "Request was not cleaned up"
            return resultText
        end if
        delay 0.05
    end repeat
    uiScript's cleanRequest()
    error "Worker timed out"
end run
'''


@unittest.skipUnless(sys.platform == "darwin", "Requires native macOS AppleScript")
class DockAppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="maximus-ui-test-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.base = Path(cls.temporary.name)
        cls.project = cls.base / 'Boss\'s "Maximus" $dollar \\ path'
        scripts = cls.project / "scripts"
        scripts.mkdir(parents=True)
        cls.socket_path = cls.base / "ipc.sock"
        cls.release = cls.base / "release"
        cls.builder = scripts / "build_ui_app.sh"
        shutil.copyfile(ROOT / "scripts/build_ui_app.sh", cls.builder)
        # Only redirect the real text client to the isolated test socket.
        client = (ROOT / "scripts/text_mode.py").read_text()
        assert 'from utils.ipc import SOCKET_PATH, exchange, send_session_command' in client
        client = client.replace('from utils.ipc import SOCKET_PATH, exchange, send_session_command',
                                'from utils.ipc import exchange, send_session_command\n'
                                f'SOCKET_PATH = Path({str(cls.socket_path)!r})')
        (scripts / "text_mode.py").write_text(client)
        (cls.project / "utils").mkdir()
        for name in ("__init__.py", "ipc.py"):
            shutil.copyfile(ROOT / "utils" / name, cls.project / "utils" / name)
        venv_bin = cls.project / ".venv" / "bin"
        venv_bin.mkdir(parents=True)
        (venv_bin / "python3").symlink_to(sys.executable)
        cls.build()
        # Rebuilding an existing app must also work.
        cls.build()
        cls.app = cls.project / "MaximusUI.app"
        cls.resources = cls.app / "Contents" / "Resources"

    @classmethod
    def build(cls):
        subprocess.run(["/bin/bash", str(cls.builder)], cwd="/", check=True,
                       capture_output=True, text=True, timeout=30)

    def setUp(self):
        self.release.unlink(missing_ok=True)

    def request(self, text):
        completed = subprocess.run(
            ["/usr/bin/osascript", "-", str(self.resources / "Scripts" / "main.scpt"),
             str(self.resources / "project-path"), str(self.resources / "python-path"),
             text, str(self.release)], input=HARNESS, text=True, capture_output=True,
            timeout=20, env={**os.environ, "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip()

    def test_bundle_and_permissions(self):
        with (self.app / "Contents" / "Info.plist").open("rb") as source:
            info = plistlib.load(source)
        self.assertEqual(info["CFBundleIdentifier"], "com.maximus.ui")
        self.assertTrue(info["OSAAppletStayOpen"])
        self.assertTrue(self.builder.stat().st_mode & stat.S_IXUSR)
        self.assertEqual((self.resources / "project-path").read_text(), str(self.project))
        subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(self.app)],
                       check=True, capture_output=True, timeout=10)

    def test_background_round_trip_and_literal_input(self):
        received = []

        def handle(text):
            received.append(text)
            for _ in range(100):
                if self.release.exists():
                    return "Reply: " + text
                time.sleep(0.05)
            return "Background dispatch failed"

        server = TextIpcServer(handle, self.socket_path)
        server.start()
        try:
            command = 'Sire\'s "café"; $(touch INJECTED) `touch INJECTED` & \\ 你好'
            self.assertEqual(self.request(command), "Reply: " + command)
            self.assertEqual(received, [command])
            self.assertFalse((self.project / "INJECTED").exists())
        finally:
            server.stop()

    def test_missing_daemon_is_reported(self):
        self.assertIn("Maximus daemon is not running", self.request("time"))

    def test_empty_reply_is_reported(self):
        server = TextIpcServer(lambda text: "", self.socket_path)
        server.start()
        try:
            self.assertEqual(self.request("time"), "Maximus returned no text.")
        finally:
            server.stop()

    def test_blank_input_does_not_start_client(self):
        self.assertEqual(self.request(" \t "), "SKIPPED")
        self.assertFalse(self.release.exists())


if __name__ == "__main__":
    unittest.main()
