"""Schema-checked dispatch and bounded, session-bound single-use confirmations."""

from contextvars import ContextVar
from dataclasses import dataclass
from enum import Enum
import copy
import hashlib
import json
import math
import secrets
import threading
import time

DISPATCH_OWNER = ContextVar('maximus_dispatch_owner', default='local')


class RiskLevel(str, Enum):
    SAFE = 'safe'
    MUTATING = 'mutating'
    CONSEQUENTIAL = 'consequential'


class DispatchValidationError(ValueError):
    """The submitted payload or registration violates its argument contract."""


class ConfirmationRequiredError(RuntimeError):
    def __init__(self, tool_name, token, summary):
        super().__init__(summary)
        self.tool_name, self.token, self.summary = tool_name, token, summary


def check_schema(schema, depth=0):
    if depth > 12 or not isinstance(schema, dict):
        raise DispatchValidationError('Invalid or excessively nested schema')
    types = schema.get('type')
    kinds = types if isinstance(types, list) else [types]
    if not kinds or any(k not in ('string', 'integer', 'number', 'boolean', 'array', 'object', 'null') for k in kinds):
        raise DispatchValidationError('Every field needs a supported type')
    if 'object' in kinds:
        props = schema.get('properties')
        required = schema.get('required', [])
        if (not isinstance(props, dict) or not isinstance(required, list)
                or any(not isinstance(k, str) or k not in props for k in required)
                or type(schema.get('additionalProperties', False)) is not bool):
            raise DispatchValidationError('Invalid object properties or required fields')
        for child in props.values():
            check_schema(child, depth + 1)
    if 'array' in kinds and 'items' in schema:
        check_schema(schema['items'], depth + 1)
    for key in ('minLength', 'maxLength', 'minItems', 'maxItems'):
        if key in schema and (type(schema[key]) is not int or schema[key] < 0):
            raise DispatchValidationError('Invalid length constraint')
    for key in ('minimum', 'maximum'):
        if key in schema and (type(schema[key]) not in (int, float) or not math.isfinite(schema[key])):
            raise DispatchValidationError('Invalid numeric constraint')
    if 'enum' in schema and (not isinstance(schema['enum'], list) or not schema['enum']):
        raise DispatchValidationError('Invalid enum')
    json.dumps(schema, allow_nan=False)


def _validate(value, schema, path, depth=0):
    if depth > 12:
        raise DispatchValidationError('Arguments exceed nesting limit')
    kinds = schema['type'] if isinstance(schema['type'], list) else [schema['type']]
    if value is None and (schema.get('nullable') is True or 'null' in kinds):
        return
    actual = {str: 'string', int: 'integer', float: 'number', bool: 'boolean', list: 'array', dict: 'object'}.get(type(value))
    if actual not in kinds and not (actual == 'integer' and 'number' in kinds):
        raise DispatchValidationError(f'{path} has an invalid type')
    if actual in ('integer', 'number') and not math.isfinite(value):
        raise DispatchValidationError(f'{path} must be finite')
    if 'enum' in schema and not any(type(value) is type(v) and value == v for v in schema['enum']):
        raise DispatchValidationError(f'{path} is outside the allowed enum')
    if actual == 'object':
        props = schema['properties']
        if not schema.get('additionalProperties', False) and value.keys() - props.keys():
            raise DispatchValidationError(f'{path} has unknown properties')
        for name in schema.get('required', []):
            if name not in value or (value[name] is None and not props[name].get('nullable') and 'null' not in (props[name].get('type') if isinstance(props[name].get('type'), list) else [])):
                raise DispatchValidationError(f'{path}.{name} is required')
        for name, child in value.items():
            if name in props:
                _validate(child, props[name], f'{path}.{name}', depth + 1)
    if actual == 'array':
        if not schema.get('minItems', 0) <= len(value) <= schema.get('maxItems', 1024):
            raise DispatchValidationError(f'{path} has an invalid item count')
        if 'items' in schema:
            for child in value:
                _validate(child, schema['items'], path + '[]', depth + 1)
    if actual == 'string' and not schema.get('minLength', 0) <= len(value) <= schema.get('maxLength', 16000):
        raise DispatchValidationError(f'{path} has an invalid length')
    if actual in ('integer', 'number') and not schema.get('minimum', -math.inf) <= value <= schema.get('maximum', math.inf):
        raise DispatchValidationError(f'{path} is outside numeric bounds')


def validate_schema(args, schema):
    check_schema(schema)
    if not isinstance(args, dict) or schema.get('type') != 'object':
        raise DispatchValidationError('Tool arguments must be an object')
    try:
        encoded = json.dumps(args, sort_keys=True, allow_nan=False)
    except (ValueError, TypeError, RecursionError) as error:
        raise DispatchValidationError('Arguments must be finite JSON') from error
    if len(encoded.encode()) > 65536:
        raise DispatchValidationError('Arguments exceed 64 KiB')
    _validate(args, schema, 'arguments')


@dataclass(frozen=True)
class Registration:
    func: object
    schema: dict
    risk: RiskLevel
    description: str
    current: object = None


class ToolDispatcher:
    def __init__(self, ttl=60., clock=time.monotonic):
        if not 0 < ttl <= 3600:
            raise ValueError('Invalid confirmation TTL')
        self.ttl, self.clock = ttl, clock
        self._tools, self._tokens = {}, {}
        self._lock = threading.RLock()

    def register(self, name, func, schema, risk_level=RiskLevel.SAFE, description=''):
        check_schema(schema)
        if schema.get('type') != 'object' or not callable(func) or not isinstance(name, str) or not name:
            raise DispatchValidationError('A tool needs a name, handler and object schema')
        registration = Registration(func, copy.deepcopy(schema), RiskLevel(risk_level), description or name)
        with self._lock:
            self._tools[name] = registration

    def dispatch(self, tool_name, raw_args, confirmation_token=None):
        with self._lock:
            registration = self._tools.get(tool_name)
        if registration is None:
            raise DispatchValidationError('Unknown tool')
        return self.invoke(tool_name, registration, raw_args, confirmation_token)

    def invoke(self, name, registration, raw_args, confirmation_token=None):
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else copy.deepcopy(raw_args)
        except (ValueError, TypeError, RecursionError) as error:
            raise DispatchValidationError('Invalid JSON arguments') from error
        if not isinstance(args, dict):
            raise DispatchValidationError('Tool arguments must be an object')
        token = args.pop('_confirmation_token', confirmation_token)
        validate_schema(args, registration.schema)
        if token is not None or registration.risk == RiskLevel.CONSEQUENTIAL:
            owner = DISPATCH_OWNER.get()
            digest = hashlib.sha256(json.dumps([name, args], sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
            now = self.clock()
            with self._lock:
                self._tokens = {k: v for k, v in self._tokens.items() if v[0] > now}
                if token is not None:
                    record = self._tokens.pop(token, None) if isinstance(token, str) else None
                    if record is None or record[1] != owner or not secrets.compare_digest(record[2], digest):
                        raise DispatchValidationError('Confirmation is invalid, expired or consumed')
                    if record[4] != registration or registration.current and not registration.current():
                        raise DispatchValidationError('Tool changed after confirmation was requested')
                else:
                    if len(self._tokens) >= 256:
                        raise DispatchValidationError('Too many pending confirmations')
                    token = secrets.token_urlsafe(16)
                    self._tokens[token] = (now + self.ttl, owner, digest, (name, args), registration)
                    summary = registration.description + ' ' + json.dumps(args, ensure_ascii=False)[:480]
                    raise ConfirmationRequiredError(name, token, summary.strip())
        return registration.func(**args)

    def only_pending(self):
        with self._lock:
            tokens = [t for t,r in self._tokens.items() if r[1] == DISPATCH_OWNER.get() and r[0] > self.clock()]
        return tokens[0] if len(tokens) == 1 else None

    def confirm(self, token):
        with self._lock:
            record = self._tokens.get(token) if isinstance(token, str) else None
            if record is None or record[1] != DISPATCH_OWNER.get():
                raise DispatchValidationError('Unknown confirmation')
            name, args = record[3]
            registration = self._tools.get(name, record[4])
        return self.invoke(name, registration, args, token)
