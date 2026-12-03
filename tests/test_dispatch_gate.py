import json
import unittest
from unittest.mock import Mock, patch

from utils.dispatch_gate import (ToolDispatcher, RiskLevel, DISPATCH_OWNER,
                                 DispatchValidationError, ConfirmationRequiredError, validate_schema)
from utils import tools

SCHEMA = {'type': 'object', 'properties': {'action': {'type': 'string', 'enum': ['sleep', 'dark_mode']}}, 'required': ['action']}


class DispatchGateTests(unittest.TestCase):
    def setUp(self):
        self.clock = [1.]
        self.gate = ToolDispatcher(clock=lambda: self.clock[0])
        self.handler = Mock(return_value='done')
        self.gate.register('system_sleep', self.handler, SCHEMA, RiskLevel.CONSEQUENTIAL)

    def pending(self):
        with self.assertRaises(ConfirmationRequiredError) as caught:
            self.gate.dispatch('system_sleep', {'action': 'sleep'})
        self.handler.assert_not_called()
        return caught.exception.token

    def test_valid_confirmation_executes_once_and_replay_is_rejected(self):
        token = self.pending()
        self.assertEqual(self.gate.dispatch('system_sleep', {'action': 'sleep', '_confirmation_token': token}), 'done')
        self.handler.assert_called_once_with(action='sleep')
        with self.assertRaises(DispatchValidationError):
            self.gate.dispatch('system_sleep', {'action': 'sleep'}, token)

    def test_tampered_expired_and_cross_session_tokens_do_not_execute(self):
        token = self.pending()
        with self.assertRaises(DispatchValidationError):
            self.gate.dispatch('system_sleep', {'action': 'dark_mode'}, token)
        token = self.pending()
        self.clock[0] += 61
        with self.assertRaises(DispatchValidationError):
            self.gate.dispatch('system_sleep', {'action': 'sleep'}, token)
        token = self.pending()
        owner = DISPATCH_OWNER.set('different-chat')
        try:
            with self.assertRaises(DispatchValidationError):
                self.gate.dispatch('system_sleep', {'action': 'sleep'}, token)
        finally:
            DISPATCH_OWNER.reset(owner)
        self.handler.assert_not_called()

    def test_schema_missing_required_unknown_types_and_constraints(self):
        invalid = [None, {}, {'type': 'object'}, {'type': 'object', 'properties': {'x': {}}}]
        for schema in invalid:
            with self.subTest(schema=schema), self.assertRaises(ValueError):
                self.gate.register('broken', self.handler, schema)
        for args in (None, [], {'action': None}, {}, {'action': 'delete'}, {'action': 'sleep', 'extra': 1}):
            with self.subTest(args=args), self.assertRaises(DispatchValidationError):
                self.gate.dispatch('system_sleep', args)
        schema = {'type': 'object', 'properties': {'x': {'type': 'number', 'minimum': 1, 'maximum': 3}}, 'required': ['x']}
        for x in (True, None, float('nan'), 0, 4, '2'):
            with self.subTest(x=x), self.assertRaises(DispatchValidationError):
                validate_schema({'x': x}, schema)
        validate_schema({'x': 2}, schema)

    def test_nested_arrays_nullable_and_string_bounds(self):
        schema = {'type': 'object', 'properties': {'x': {'type': 'array', 'maxItems': 2, 'items': {'type': 'string', 'minLength': 2, 'maxLength': 4}}, 'y': {'type': 'integer', 'nullable': True}}, 'required': ['x', 'y']}
        validate_schema({'x': ['yes'], 'y': None}, schema)
        for x in (['x'], [True], ['longer'], ['yes'] * 3):
            with self.assertRaises(ValueError): validate_schema({'x': x, 'y': None}, schema)

    def test_real_dispatch_blocks_osascript_and_emits_session_confirmation(self):
        with patch('utils.mac_automation._osascript') as run:
            for action in ('sleep', 'dark_mode'):
                result = json.loads(tools.execute_tool_call('control_mac_system', {'action': action}))
                self.assertEqual(result['status'], 'pending_confirmation')
            run.assert_not_called()
        with patch.dict(tools.TOOL_FUNCTIONS, {'control_mac_system': self.handler}):
            result = json.loads(tools.execute_tool_call('control_mac_system', {'action': 'sleep'}))
            tools.confirm_tool_call(result['confirmation_token'])
            self.handler.assert_called_once_with(action='sleep')
            self.assertEqual(json.loads(tools.execute_tool_call('control_mac_system', {'action': True}))['error']['code'], 'validation_error')

    def test_model_cannot_supply_its_own_confirmation_token(self):
        value = json.loads(tools.execute_tool_call('control_mac_system', {'action': 'sleep', '_confirmation_token': 'fake'}))
        self.assertEqual(value['error']['code'], 'validation_error')

    def test_schema_snapshot_and_registry_update_cannot_change_pending_action(self):
        token = self.pending()
        self.gate.register('system_sleep', Mock(), SCHEMA, RiskLevel.CONSEQUENTIAL)
        with self.assertRaises(ValueError):
            self.gate.dispatch('system_sleep', {'action': 'sleep'}, token)
        self.handler.assert_not_called()
