"""Seed input: the search-bar pack dropdown, the CSV/JSON translator, the review card and pack runs.

Everything runs against temporary state under ``build/`` through the real FastAPI app, the real Unix-socket boundary and
the real job manager. The only stand-in is the model. No network, audio or ``osascript`` is used.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch

from core import swarm_packs
from core.ingestion import PROJECT_ROOT
from tests import isolation
from tests.test_lead_persona import BrowserTests as LeadBrowser, Boundary as LeadBoundary

start_web = LeadBrowser.start_web
del LeadBrowser                 # its own test belongs to its own module


def setUpModule():
    isolation.module_setup('packs', chat=True)


def tearDownModule():
    isolation.module_teardown('packs')


class Boundary(LeadBoundary):
    def pack_folder(self, **extra):
        """A temporary packs folder: the three shipped packs plus any extra file, given as a payload or raw text."""
        folder = self.root / 'personas'
        shutil.copytree(swarm_packs.PACK_ROOT, folder)
        for name, payload in extra.items():
            (folder / f'{name}_pack.json').write_text(payload if isinstance(payload, str) else json.dumps(payload))
        self.resources.enter_context(patch.object(swarm_packs, 'PACK_ROOT', folder))
        return folder

    @staticmethod
    def fake_pack(pack_id, personas=256):
        payload = json.loads((swarm_packs.PACK_ROOT / 'finance_pack.json').read_text())
        return dict(payload, id=pack_id, name='Fixture pack', agents=payload['agents'][:personas])

    def get(self, path, **params):
        return self.http.get(path, headers=self.headers, params=params)


# ====================================================================== part 1: the dropdown


class DropdownTests(Boundary):
    def test_the_list_comes_from_the_packs_folder_and_a_new_pack_appears_by_itself(self):
        packs = self.get('/api/packs').json()['packs']
        self.assertEqual([(pack['id'], pack['label'], pack['personas']) for pack in packs],
                         [('finance', 'Finance', 256), ('defense', 'Defense', 256), ('supply_chain', 'Supply chain', 256)])
        self.pack_folder(retail_growth=self.fake_pack('retail_growth'))
        packs = self.get('/api/packs').json()['packs']
        self.assertEqual([pack['label'] for pack in packs], ['Finance', 'Defense', 'Supply chain', 'Retail growth'])

    def test_packs_without_256_valid_personas_are_hidden(self):
        folder = self.pack_folder(empty=self.fake_pack('empty', 0), short=self.fake_pack('short', 255), broken='{',
                                  wrong_id=self.fake_pack('other'), **{'Bad-Name': self.fake_pack('Bad-Name')})
        (folder / 'linked_pack.json').symlink_to(folder / 'finance_pack.json')
        self.assertEqual([pack['id'] for pack in self.get('/api/packs').json()['packs']], ['finance', 'defense', 'supply_chain'])

    def test_a_new_pack_does_not_change_what_the_existing_panels_accept(self):
        self.pack_folder(retail=self.fake_pack('retail'))
        self.assertEqual(swarm_packs.PACK_NAMES, ('finance', 'defense', 'supply_chain'))
        with self.assertRaises(ValueError):
            swarm_packs.load_pack('retail')
        self.assertEqual(self.get('/api/lead/personas', session_id=self.session, pack='retail').status_code, 422)
        for pack in swarm_packs.PACK_NAMES:
            self.assertEqual(len(self.get('/api/lead/personas', session_id=self.session, pack=pack).json()['personas']), 256)

    def test_the_list_needs_the_page_token_and_survives_a_stopped_service(self):
        self.assertEqual(self.http.get('/api/packs').status_code, 403)
        with patch.object(self.ipc, 'exchange', side_effect=RuntimeError('down')):
            self.assertEqual(self.get('/api/packs').status_code, 503)

    def test_chat_sends_exactly_what_it_did_and_starts_no_pack_operation(self):
        from app import web_ui
        with patch.object(web_ui, 'send_session_command', return_value='ok') as send, \
                patch.object(self.swarm_jobs, 'handle_pack', side_effect=AssertionError('chat started a pack operation')):
            for background, extra in ((False, {}), (True, {'execution_mode': 'background'})):
                reply = self.http.post('/api/chat', headers=self.headers, json={
                    'session_id': self.session, 'command': 'Hello', 'incognito': False, 'background_prediction': background})
                self.assertEqual(reply.status_code, 200)
                send.assert_called_with('Hello', self.session, **extra)
        self.assertEqual(len(self.jobs.jobs), 0)


class AssetTests(unittest.TestCase):
    def setUp(self):
        self.html = (PROJECT_ROOT / 'ui' / 'templates' / 'chat.html').read_text()
        self.script = (PROJECT_ROOT / 'ui' / 'static' / 'pack.js').read_text()

    def test_the_dropdown_defaults_to_chat_and_hardcodes_no_pack(self):
        start = self.html.index('id="pack-select"')
        options = self.html[start:self.html.index('</select>', start)]
        self.assertEqual(options.count('<option'), 1)
        self.assertIn('<option value="">Chat</option>', options)
        for name in ('finance', 'defense', 'supply'):
            self.assertNotIn(name, self.script.casefold())

    def test_the_script_is_bundled_renders_text_only_and_stores_nothing(self):
        self.assertIn('<script src="/assets/pack.js" defer></script>', self.html)
        self.assertIn('"static/pack.js"', (PROJECT_ROOT / 'app' / 'desktop.py').read_text())
        self.assertIn("'static/pack.js'", (PROJECT_ROOT / 'tests' / 'check_e2e_deployed.py').read_text())
        for forbidden in ('innerHTML', 'outerHTML', 'insertAdjacentHTML', 'document.write', 'eval(', 'new Function', 'localStorage',
                          'sessionStorage', 'indexedDB', 'http://', 'https://', '/api/chat'):
            self.assertNotIn(forbidden, self.script, forbidden)


# ====================================================================== the actual page, in headless Chrome


class BrowserTests(Boundary):
    start_web = start_web

    def test_the_actual_page(self):
        node = os.environ.get('MAXIMUS_TEST_NODE') or shutil.which('node')
        if not node:
            node = str(Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node')
        self.assertTrue(Path(node).is_file(), 'The pack dropdown check requires Node and Playwright')
        self.pack_folder(retail=self.fake_pack('retail'))
        env = dict(os.environ, MAXIMUS_PACK_BASE=self.start_web(), MAXIMUS_PACK_SESSION=self.session, TMPDIR=str(self.root))
        env.setdefault('NODE_PATH', str(Path(node).resolve().parents[1] / 'node_modules'))
        result = subprocess.run([node, str(PROJECT_ROOT / 'tests' / 'test_seed_input_browser.js')], capture_output=True,
                                text=True, env=env, cwd=PROJECT_ROOT, timeout=240)
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-4000:])
        self.assertIn('PASS seed input', result.stdout)


if __name__ == '__main__':
    unittest.main()
