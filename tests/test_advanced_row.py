"""The "Advanced" row: the monitor is hidden behind it, never deleted, and it reports what a closed monitor would hide."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from utils import processes

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class AdvancedRowTests(unittest.TestCase):
    def test_the_row_in_a_headless_browser(self):
        node = os.environ.get('MAXIMUS_TEST_NODE') or shutil.which('node')
        if not node:
            bundled = Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node'
            node = str(bundled) if bundled.is_file() else None
        self.assertIsNotNone(node, 'The Advanced row check requires Node and Playwright')
        shots = PROJECT_ROOT / 'build' / 'advanced-row'                  # kept (git-ignored) for review
        shots.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as directory:
            env = dict(os.environ, MAXIMUS_ADVANCED_SHOT=str(shots / 'MODE.png'), TMPDIR=directory)
            if not env.get('NODE_PATH'):
                env['NODE_PATH'] = str(Path(node).resolve().parents[1] / 'node_modules')
            result = processes.run([node, str(PROJECT_ROOT / 'tests' / 'test_advanced_row_browser.js')],
                                   capture_output=True, text=True, timeout=180, env=env)
        self.assertEqual(result.returncode, 0, (result.stderr + result.stdout)[-4000:])
        self.assertIn('PASS advanced row', result.stdout)


if __name__ == '__main__':
    unittest.main()
