"""Phase 18: temporary databases only; no live daemon, model, media or user data."""

import sqlite3
import tempfile
import threading
import unittest
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from core import assistant as assistant_module, daemon
from memory import db, memory_manager
from models.llm import SYSTEM_PROMPT
from utils import memory, tools


class RetentionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        database = patch.object(db, 'DB_PATH', self.root / 'sessions.db')
        database.start()
        self.addCleanup(database.stop)
        self.bank = memory_manager.MemoryBank(self.root / 'facts.db')
        bank = patch.object(memory_manager, '_default_bank', self.bank)
        bank.start()
        self.addCleanup(bank.stop)
        memory.init_db()
        self.now = datetime(2026, 11, 1, 12, tzinfo=timezone.utc)

    def session_at(self, timestamp):
        sid = memory.create_session()
        memory.add_message(sid, 'user', 'Synthetic message')
        with closing(db._connect()) as conn, conn:
            conn.execute('UPDATE sessions SET updated_at=? WHERE session_id=?', (timestamp, sid))
        return sid

    def prune_at_now(self, days=30):
        with patch.object(memory, 'datetime') as clock, patch.object(memory, 'SESSION_RETENTION_DAYS', days):
            clock.now.return_value = self.now
            return db.prune_old_sessions()

    def test_cutoff_cascade_and_legacy_timestamp_normalization(self):
        cutoff = self.now - timedelta(days=30)
        old = self.session_at((cutoff - timedelta(seconds=1)).isoformat())
        legacy = self.session_at((cutoff - timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S'))
        boundary = self.session_at(cutoff.isoformat())
        # Same UTC cutoff, represented with a different timezone, must survive.
        offset = self.session_at(cutoff.astimezone(timezone(timedelta(hours=5, minutes=30))).isoformat())
        recent = self.session_at((cutoff + timedelta(seconds=1)).isoformat())
        self.bank.remember_fact('preference', 'editor', 'Cursor')
        before_facts = memory.list_all_facts()
        self.assertEqual(self.prune_at_now(), 2)
        self.assertEqual(self.prune_at_now(), 0)
        self.assertEqual({s['session_id'] for s in memory.get_all_sessions()}, {boundary, offset, recent})
        for sid in (old, legacy):
            self.assertEqual(memory.get_session_messages(sid), [])
        with closing(db._connect()) as conn:
            self.assertEqual(conn.execute('PRAGMA foreign_key_check').fetchall(), [])
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM messages').fetchone()[0], 3)
        self.assertEqual(memory.list_all_facts(), before_facts)

    def test_configurable_window_disabled_and_invalid_settings(self):
        sid = self.session_at((self.now - timedelta(days=10)).isoformat())
        self.assertEqual(self.prune_at_now(0), 0)
        for value in (-1, True, '30', 1.5):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.prune_at_now(value)
        self.assertIsNotNone(memory.get_session(sid))
        self.assertEqual(self.prune_at_now(7), 1)

    def test_recent_activity_preserves_old_session_and_six_message_context(self):
        sid = self.session_at((self.now - timedelta(days=90)).isoformat())
        with patch.object(memory, '_now', return_value=self.now.isoformat()):
            for n in range(10):
                memory.add_message(sid, 'user' if n % 2 == 0 else 'assistant', f'Message {n}')
        self.assertEqual(self.prune_at_now(), 0)
        assistant = assistant_module.MaximusAssistant()
        with patch.object(assistant_module, 'query_ollama', return_value={'content': 'Reply'}) as query:
            assistant.process_input('A new question', session_id=sid)
        context = [m for m in query.call_args.args[0] if m['role'] != 'system']
        self.assertEqual(assistant_module.HISTORY_LIMIT, 6)
        self.assertEqual(len(context), 6)
        self.assertEqual(context[0]['content'], 'Message 5')
        self.assertEqual(context[-1]['content'], 'A new question')
        self.assertEqual(len(memory.get_session_messages(sid)), 13)

    def test_default_session_can_be_pruned_and_recreated(self):
        sid = memory.ensure_default_session()
        with closing(db._connect()) as conn, conn:
            conn.execute("UPDATE sessions SET updated_at='2000-01-01 00:00:00'")
        self.assertEqual(self.prune_at_now(), 1)
        self.assertEqual(memory.ensure_default_session(), sid)
        memory.add_message(sid, 'user', 'New turn')
        self.assertEqual(len(memory.get_session_messages(sid)), 1)

    def test_background_worker_waits_for_turn_without_blocking_startup(self):
        lock = threading.Lock()
        with patch.object(daemon, 'prune_old_sessions') as prune:
            with lock:
                worker = daemon.start_session_retention(lock)
                self.assertTrue(worker.daemon)
                self.assertTrue(worker.is_alive())
                prune.assert_not_called()
            worker.join(2)
            self.assertFalse(worker.is_alive())
            prune.assert_called_once_with()

    def test_background_failure_is_contained_without_sensitive_error_text(self):
        with patch.object(daemon, 'prune_old_sessions', side_effect=sqlite3.OperationalError('PRIVATE SQL')), \
                self.assertLogs(daemon.__name__, level='WARNING') as logs:
            worker = daemon.start_session_retention(threading.Lock())
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertNotIn('PRIVATE SQL', str(logs.output))

    def test_each_entrypoint_schedules_once_after_initialization(self):
        from app import main
        for entry, stop in ((main.start_text, 'set_state'), (main.start_voice, 'set_state'),
                            (main.start_silent_daemon, '_banner')):
            events = []
            with self.subTest(entry=entry.__name__), \
                    patch.object(main, 'MaximusAssistant', side_effect=lambda: events.append('init')), \
                    patch.object(main, 'start_session_retention', side_effect=lambda lock: events.append('prune')) as start, \
                    patch.object(main, stop, side_effect=RuntimeError('test stop')):
                with self.assertRaisesRegex(RuntimeError, 'test stop'):
                    entry()
                self.assertEqual(events, ['init', 'prune'])
                start.assert_called_once_with(main._response_lock)

    def test_list_is_complete_and_ids_survive_upsert_and_reopen(self):
        for n in range(8):
            self.bank.remember_fact('preference', f'key{n}', f'Value {n}')
        self.bank.remember_fact('preference', 'key0', 'Updated')
        result = tools.execute_tool_call('list_all_facts', {})
        self.assertEqual(len(result.splitlines()), 8)
        self.assertIn('- [id=1] [preference] key0: Updated', result)
        self.assertIn('key7: Value 7', result)
        reopened = memory_manager.MemoryBank(self.bank.path)
        self.assertEqual(reopened.list_all_facts(), result)
        self.assertEqual(len(self.bank.recall_facts('preference').splitlines()), 5)

    def test_delete_by_id_never_falls_back_to_matching_numeric_value(self):
        self.bank.remember_fact('preference', 'number', '999')
        self.assertEqual(memory.forget_fact('999'), 'No matching saved facts found.')
        self.assertEqual(tools.execute_tool_call('forget_fact', {'fact_id_or_keyword': 1}), 'Deleted 1 saved fact.')
        self.assertEqual(memory.list_all_facts(), 'No saved facts found.')
        self.assertEqual(memory.forget_fact('1'), 'No matching saved facts found.')

    def test_keyword_deletes_matches_in_all_fields_and_leaves_unrelated_facts(self):
        for category, key, value in [('old', 'a', 'x'), ('preference', 'old_editor', 'x'),
                                      ('preference', 'b', 'OLD value'), ('preference', 'keep', 'untouched')]:
            self.bank.remember_fact(category, key, value)
        sid = self.session_at(self.now.isoformat())
        self.assertEqual(memory.forget_fact('oLd'), 'Deleted 3 saved facts.')
        self.assertEqual(memory.list_all_facts(), '- [id=4] [preference] keep: untouched')
        self.assertEqual(len(memory.get_session_messages(sid)), 1)
        self.assertEqual(self.bank.recall_facts('old'), 'No saved facts found.')

    def test_selector_validation_and_literal_sql_characters(self):
        self.bank.remember_fact('preference', 'editor', 'Cursor')
        for bad in ('', '  ', None, True, [], {}, 1.5, 0, '-1', str(2**63), 'x' * 2001):
            with self.subTest(bad=repr(bad)), self.assertRaises(ValueError):
                memory.forget_fact(bad)
        for keyword in ('%', '_', "' OR 1=1 --"):
            self.assertEqual(memory.forget_fact(keyword), 'No matching saved facts found.')
        self.bank.remember_fact('preference', 'literal', '100%')
        self.assertEqual(memory.forget_fact('%'), 'Deleted 1 saved fact.')
        self.assertIn('Cursor', memory.list_all_facts())

    def test_all_fact_tools_are_hidden_and_blocked_in_incognito(self):
        self.bank.remember_fact('preference', 'editor', 'SAVED SECRET')
        assistant = assistant_module.MaximusAssistant()
        for name, arguments in [('list_all_facts', {}), ('forget_fact', {'fact_id_or_keyword': 1})]:
            with self.subTest(name=name), \
                    patch.object(db, '_connect', side_effect=AssertionError('Session DB accessed')), \
                    patch.object(self.bank, '_connect', side_effect=AssertionError('Fact bank accessed')), \
                    patch.object(assistant_module, 'execute_tool_call') as execute, \
                    patch.object(assistant_module, 'query_ollama', side_effect=[
                        {'tool_calls': [{'function': {'name': name, 'arguments': arguments}}]},
                        {'content': 'Personal memory is disabled.'}]) as query:
                assistant.process_input('What do you know about me?', incognito=True,
                                        session_id='incognito-' + str(uuid.uuid4()))
                execute.assert_not_called()
                self.assertIn('disabled', query.call_args.args[0][-1]['content'])
                self.assertNotIn('SAVED SECRET', str(query.call_args.args[0]))
                names = {t['function']['name'] for t in query.call_args.kwargs['tools']}
                self.assertFalse(names & tools.PERSONAL_MEMORY_TOOLS)
        self.assertIn('SAVED SECRET', memory.list_all_facts())

    def test_saved_fact_tools_execute_offline_and_correction_removes_old_data(self):
        self.bank.remember_fact('preference', 'editor', 'Old editor')
        assistant = assistant_module.MaximusAssistant()
        replies = [
            {'tool_calls': [{'function': {'name': 'forget_fact', 'arguments': {'fact_id_or_keyword': 1}}}]},
            {'tool_calls': [{'function': {'name': 'remember_fact', 'arguments': {
                'category': 'preference', 'key': 'editor', 'value': 'New editor'}}}]},
            {'tool_calls': [{'function': {'name': 'list_all_facts', 'arguments': {}}}]},
            {'content': 'Your preferred editor is New editor.'},
        ]
        with patch.object(assistant_module, 'query_ollama', side_effect=replies) as query, \
                patch.object(assistant_module, 'is_online', side_effect=AssertionError('Network probe')):
            assistant.process_input('My permanent editor preference has changed to New editor.')
        results = [m['content'] for m in query.call_args.args[0] if m.get('role') == 'tool']
        self.assertEqual(results[0], 'Deleted 1 saved fact.')
        self.assertEqual(results[1], 'Saved memory: preference / editor.')
        self.assertIn('New editor', results[2])
        self.assertNotIn('Old editor', memory.list_all_facts())
        self.assertEqual(self.bank.recall_facts('Old editor'), '- [preference] editor: New editor')
        self.assertIn('DURABLE FACT POLICY:', SYSTEM_PROMPT)
        self.assertIn('Only save facts that are explicitly stated as permanent preferences or traits.', SYSTEM_PROMPT)
        self.assertNotIn('Proactively call remember_fact', SYSTEM_PROMPT)


if __name__ == '__main__':
    unittest.main()
