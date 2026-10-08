"""Installed-app matching and native-only routing. All launches/controls are mocked."""

import os
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import Mock, patch

from core import assistant as assistant_module
from models import llm
from utils import mac_automation as automation, tools


def result(code=0, stdout='', stderr=''):
    return subprocess.CompletedProcess([], code, stdout, stderr)


class AppScannerTests(unittest.TestCase):
    def setUp(self):
        online = patch.object(assistant_module, "is_online", return_value=True)
        online.start()
        self.addCleanup(online.stop)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.roots = [Path(directory.name) / name for name in ('apps', 'system', 'utilities', 'user', 'core')]
        for root in self.roots:
            root.mkdir()
        for root, name in zip(self.roots, ('Visual Studio Code', 'Photo Booth', 'Calculator', 'Discord', 'Finder')):
            (root / (name + '.app')).mkdir()
        (self.roots[1] / 'System Settings.app').mkdir()
        directories = patch.object(automation, '_mac_app_directories', return_value=tuple(map(str, self.roots)))
        directories.start()
        self.addCleanup(directories.stop)

    def test_exact_alias_suffix_case_and_typos_match_actual_bundles(self):
        cases = {' visual studio code ': 'Visual Studio Code', 'DISCORD.APP': 'Discord',
                 'camera': 'Photo Booth', 'settings': 'System Settings', 'code': 'Visual Studio Code',
                 'vscode': 'Visual Studio Code', 'visual studio': 'Visual Studio Code',
                 'calcutor': 'Calculator', 'discor': 'Discord', 'finder': 'Finder'}
        for query, expected in cases.items():
            with self.subTest(query=query):
                self.assertEqual(automation.resolve_mac_app(query), expected)

    def test_real_time_add_remove_and_user_application_root(self):
        query = 'Quasar999'
        self.assertEqual(automation.resolve_mac_app(query), query)
        bundle = self.roots[3] / (query + '.app')
        bundle.mkdir()
        self.assertEqual(automation.resolve_mac_app(query.lower()), query)
        bundle.rmdir()
        self.assertEqual(automation.resolve_mac_app(query), query)

    def test_unavailable_directories_and_non_bundle_files_are_ignored(self):
        (self.roots[0] / 'Zzzzzz.app').write_text('not a bundle')
        listdir = os.listdir
        def listing(path):
            if path == str(self.roots[0]):
                raise PermissionError('directory unavailable')
            return listdir(path)
        with patch.object(automation.os, 'listdir', side_effect=listing):
            self.assertEqual(automation.resolve_mac_app('calcutor'), 'Calculator')
        self.assertEqual(automation.resolve_mac_app('Zzzzzz'), 'Zzzzzz')
        self.assertEqual(automation.resolve_mac_app(''), '')

    def test_known_web_brands_urls_and_portals_are_not_fuzzy_app_matches(self):
        (self.roots[0] / 'Nykaa Beauty.app').mkdir()
        (self.roots[0] / 'Steam Manager.app').mkdir()
        for query in ('nykaa', 'steam', 'youtube', 'https://photo.com', 'photo.com',
                      'steam website', 'camera online portal'):
            with self.subTest(query=query):
                self.assertEqual(automation.resolve_mac_app(query), query)

    def test_native_launcher_uses_resolved_name_and_no_shell(self):
        with patch.object(automation.subprocess, 'run', return_value=result()) as launch, \
             patch.object(automation, '_activate_with_open_fallback', return_value=None), \
             patch.object(automation, '_open_web_fallback', side_effect=AssertionError('web fallback')):
            self.assertEqual(automation.open_mac_app('visual studio'), 'Success: Opened Visual Studio Code.')
        self.assertEqual(launch.call_args.args[0], ['/usr/bin/open', '-a', 'Visual Studio Code'])
        self.assertFalse(launch.call_args.kwargs['check'])
        self.assertNotIn('shell', launch.call_args.kwargs)

    def test_launch_failure_keeps_spotlight_fallback_but_never_opens_the_web(self):
        with patch.object(automation, '_open_with_system', return_value='Error: not installed'), \
             patch.object(automation, '_find_local_application', return_value=None) as spotlight, \
             patch.object(automation, 'open_url', side_effect=AssertionError('browser launch')):
            self.assertEqual(automation.open_mac_app('zzzzzz'), 'Error: not installed')
        spotlight.assert_called_once_with('zzzzzz')
        with patch.object(automation, '_open_with_system', return_value='Error: not registered'), \
             patch.object(automation, '_find_local_application', return_value=Path('/tmp/Nested.app')), \
             patch.object(automation, '_open_application_bundle', return_value=None), \
             patch.object(automation, '_activate_and_verify', return_value=None):
            self.assertEqual(automation.open_mac_app('zzzzzz'), 'Success: Opened Nested.')

    def test_missing_launch_binary_timeout_and_focus_failure_are_not_success(self):
        for failure in (FileNotFoundError('missing'), subprocess.TimeoutExpired('open', 15)):
            with self.subTest(failure=failure), patch.object(automation.subprocess, 'run', side_effect=failure), \
                 patch.object(automation, '_find_local_application', return_value=None), \
                 patch.object(automation, '_open_web_fallback', side_effect=AssertionError('web fallback')):
                self.assertTrue(automation.open_mac_app('camera').startswith('Error'))
        with patch.object(automation, '_open_with_system', return_value=None), \
             patch.object(automation, '_activate_with_open_fallback', return_value='Error: could not focus'):
            self.assertEqual(automation.open_mac_app('camera'), 'Error: could not focus')

    def test_explicit_web_arguments_and_injection_cannot_launch_local_apps(self):
        with patch.object(automation.subprocess, 'run', side_effect=AssertionError('native launch')):
            for query in ('https://example.com', 'nykaa.com', 'steam website', 'camera online portal',
                          'App"\nactivate', None, ''):
                with self.subTest(query=query):
                    self.assertTrue(automation.open_mac_app(query).startswith('Error'))

    def test_browser_alias_and_fuzzy_browser_names_cannot_bypass_chrome_or_tier_gate(self):
        (self.roots[0] / 'Safari.app').mkdir()
        with patch.object(automation, '_open_with_system', return_value=None) as launch, \
             patch.object(automation, '_activate_with_open_fallback', return_value=None):
            self.assertEqual(automation.open_mac_app('Safari'), 'Success: Opened Google Chrome.')
            launch.assert_called_once_with('Google Chrome')
        for query in ('Safari.APP', 'sarfari'):
            for tier in (1, 2, 3):
                with self.subTest(query=query, tier=tier):
                    self.assertEqual(assistant_module._browser_tool_allowed('open_mac_app', {'app_name': query}, tier), tier == 2)
        for tier in (1, 2, 3):
            self.assertTrue(assistant_module._browser_tool_allowed('open_mac_app', {'app_name':'Discord'}, tier))

    def test_registry_and_prompt_add_tools_without_removing_existing_intent_policies(self):
        names = {item['function']['name'] for item in tools.AVAILABLE_TOOLS}
        self.assertEqual(names, set(tools.TOOL_FUNCTIONS))
        self.assertTrue({'open_mac_app', 'control_mac_system', 'open_app', 'open_url', 'play_media',
                         'control_media', 'search_web', 'fetch_web_info', 'get_system_status', 'run_shell_command'} <= names)
        self.assertIn(llm.THREE_TIER_PROMPT, llm.SYSTEM_PROMPT)
        self.assertIn(llm.MAC_INTENT_PROMPT, llm.SYSTEM_PROMPT)
        self.assertIn('completely neutral', llm.SYSTEM_PROMPT)
        self.assertIn('master-volume lock', llm.MAC_INTENT_PROMPT)

    def test_incognito_native_tool_stays_silent_and_skips_memory(self):
        speech = Mock()
        response = {'role':'assistant', 'tool_calls':[{'function':{'name':'open_mac_app', 'arguments':{'app_name':'camera'}}}]}
        instance = object.__new__(assistant_module.MaximusAssistant)
        with patch.object(assistant_module, 'query_ollama', side_effect=[response, {'content':'Photo Booth has been opened.'}]), \
             patch.object(assistant_module, 'execute_tool_call', return_value='Success: Opened Photo Booth.') as execute, \
             patch.object(assistant_module, 'recall_facts', side_effect=AssertionError('fact retrieval')), \
             patch.object(assistant_module, 'get_recent_history', side_effect=AssertionError('history retrieval')), \
             patch.object(assistant_module, 'add_message', side_effect=AssertionError('storage')):
            reply = instance.process_input('Open camera', speech, session_id='incognito-' + str(uuid.uuid4()), incognito=True)
        self.assertEqual(reply, 'Photo Booth has been opened.')
        execute.assert_called_once_with('open_mac_app', {'app_name':'camera'})
        speech.assert_not_called()

    def test_misrouted_launch_calls_are_repaired_without_changing_the_three_tiers(self):
        cases = [
            ('Open nykaa', 'open_mac_app', {'app_name':'nykaa'}, 'open_url', {'url':'nykaa'}, 'Nykaa has been opened.'),
            ('Open steam website', 'open_app', {'app_name':'Steam'}, 'open_url', {'url':'steam'}, 'Steam website has been opened.'),
            ('Open camera', 'open_url', {'url':'camera'}, 'open_mac_app', {'app_name':'camera'}, 'Photo Booth has been opened.'),
            ('Open visual studio', 'open_app', {'app_name':'visual studio'}, 'open_mac_app', {'app_name':'visual studio'}, 'Visual Studio Code has been opened.'),
            ('Launch Discord', 'open_app', {'app_name':'Discord'}, 'open_mac_app', {'app_name':'Discord'}, 'Discord has been opened.'),
            ('Open Calculator', 'open_target', {'target':'Calculator'}, 'open_target', {'target':'Calculator'}, 'Calculator has been opened.'),
        ]
        for prompt, old, arguments, expected, target, reply in cases:
            response = {'role':'assistant', 'tool_calls':[{'function':{'name':old, 'arguments':arguments}}]}
            with self.subTest(prompt=prompt), \
                 patch.object(assistant_module, 'query_ollama', side_effect=[response, {'content':reply}]), \
                 patch.object(assistant_module, 'execute_tool_call', return_value='Opened and activated requested target.') as execute:
                instance = object.__new__(assistant_module.MaximusAssistant)
                self.assertEqual(instance._ask_llm(prompt, incognito=True, context=[{'role':'user','content':prompt}]), reply)
                execute.assert_called_once_with(expected, target)
                self.assertEqual(assistant_module.classify_web_intent(prompt), 2)

    def test_disambiguation_preserves_files_installed_dual_brands_and_other_tiers(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / 'report.pdf'
            file.write_text('local document')
            self.assertIsNone(automation.app_launch_hint('Open ' + str(file)))
        self.assertEqual(automation.app_launch_hint('Open Discord'), ('native', 'Discord', False))
        self.assertEqual(automation.app_launch_hint('Open Discord website'), ('website', 'Discord', False))
        self.assertEqual(automation.app_launch_hint('Open "camera"'), ('native', 'camera', False))
        for request in ('Research Steam', 'Explain binary search', 'Play a song on YouTube'):
            self.assertIsNone(automation.app_launch_hint(request))


class MacSystemControlTests(unittest.TestCase):
    def test_current_request_controls_the_action_without_enabling_volume_or_tutorials(self):
        cases = {'Enable dark mode': 'dark_mode', 'Turn off dark mode': 'light_mode',
                 'Switch to light mode': 'light_mode', 'Disable light mode': 'dark_mode',
                 'Toggle dark mode': 'toggle_dark_mode', 'Put my Mac to sleep': 'sleep',
                 'Can you please sleep my computer?': 'sleep'}
        for request, expected in cases.items():
            self.assertEqual(assistant_module._requested_mac_system_action(request), expected)
        for request in ('How to enable dark mode', 'Explain Mac sleep', 'sleep',
                        'Increase volume', 'Do not put my Mac to sleep', 'Open camera'):
            self.assertIsNone(assistant_module._requested_mac_system_action(request))

    def test_unrequested_system_action_is_neither_advertised_nor_executed(self):
        response = {'tool_calls':[{'function':{'name':'control_mac_system', 'arguments':{'action':'sleep'}}}]}
        instance = object.__new__(assistant_module.MaximusAssistant)
        with patch.object(assistant_module, 'query_ollama', side_effect=[response, {'content':'Dark mode changes the display appearance.'}]) as model, \
             patch.object(assistant_module, 'execute_tool_call', side_effect=AssertionError('system action')):
            reply = instance._ask_llm('Explain dark mode', incognito=True)
        self.assertEqual(reply, 'Dark mode changes the display appearance.')
        names = {item['function']['name'] for item in model.call_args_list[0].kwargs['tools']}
        self.assertNotIn('control_mac_system', names)

    def test_current_explicit_action_overrides_invented_system_arguments(self):
        response = {'tool_calls':[{'function':{'name':'control_mac_system', 'arguments':{'action':'sleep'}}}]}
        instance = object.__new__(assistant_module.MaximusAssistant)
        with patch.object(assistant_module, 'query_ollama', side_effect=[response, {'content':'Dark mode is enabled.'}]), \
             patch.object(assistant_module, 'execute_tool_call', return_value='Success: Enabled dark mode.') as execute:
            self.assertEqual(instance._ask_llm('Enable dark mode', incognito=True), 'Dark mode is enabled.')
        execute.assert_called_once_with('control_mac_system', {'action':'dark_mode'})

    def test_existing_volume_lock_and_unknown_actions_never_execute_applescript(self):
        with patch.object(automation, '_osascript', side_effect=AssertionError('system action')):
            for action in ('volume_up', 'volume_down', 'set_volume', 'mute', 'unmute'):
                self.assertIn('disabled', tools.execute_tool_call('control_mac_system', {'action':action}))
            for action in ('sleep"\nactivate', 'delete everything', None):
                self.assertTrue(automation.control_mac_system(action).startswith('Error'))
        schema = next(item['function'] for item in tools.AVAILABLE_TOOLS if item['function']['name'] == 'control_mac_system')
        self.assertEqual(schema['parameters']['properties']['action']['enum'], ['dark_mode', 'light_mode', 'toggle_dark_mode', 'sleep'])

    def test_supported_controls_use_only_fixed_scripts(self):
        for action in ('dark_mode', 'light_mode', 'toggle_dark_mode', 'sleep'):
            with self.subTest(action=action), patch.object(automation, '_osascript', return_value=result()) as script:
                self.assertTrue(automation.control_mac_system(action).startswith('Success'))
                script.assert_called_once()
                self.assertIn('System Events', script.call_args.args[0])
                self.assertNotIn('volume', script.call_args.args[0])

    def test_applescript_permission_and_launch_errors_are_nonfatal(self):
        with patch.object(automation, '_osascript', return_value=result(1, stderr='permission denied')):
            self.assertTrue(automation.control_mac_system('dark_mode').startswith('Error'))
        with patch.object(automation, '_osascript', side_effect=FileNotFoundError('missing')):
            self.assertTrue(automation.control_mac_system('sleep').startswith('Error'))


if __name__ == '__main__':
    unittest.main()
