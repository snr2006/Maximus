"""Versioned, in-process feature imports. Existing requests keep their snapshots."""

import copy
import fcntl
import hashlib
import importlib.util
import inspect
import json
import logging
import os
import re
import sys
import tempfile
import threading
import uuid
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from types import MappingProxyType


ROOT = Path(__file__).resolve().parent.parent
LOG = logging.getLogger("maximus.features")
START = "<!-- MAXIMUS_DYNAMIC_FEATURES_START -->"
END = "<!-- MAXIMUS_DYNAMIC_FEATURES_END -->"
SCOPES = {"local", "web_launch", "web_research", "personal_memory"}
CURRENT = ContextVar("maximus_feature_snapshot", default=None)


@dataclass(frozen=True)
class Capability:
    path: str
    digest: str
    schema: dict
    handler: Callable
    scope: str
    incognito_safe: bool
    risk_level: str = 'mutating'

    @property
    def name(self):
        return self.schema["function"]["name"]


class FeatureSnapshot:
    def __init__(self, capabilities=()):
        self.capabilities = MappingProxyType({item.name: item for item in capabilities})

    def schemas(self, tier, incognito):
        return [copy.deepcopy(item.schema) for item in self.capabilities.values()
                if self.allowed(item, tier, incognito)]

    @staticmethod
    def allowed(item, tier, incognito):
        if incognito and (not item.incognito_safe or item.scope == "personal_memory"):
            return False
        return item.scope not in {"web_launch", "web_research"} or (
            tier == 2 if item.scope == "web_launch" else tier == 3)

    def policy_error(self, name, tier, incognito):
        item = self.capabilities.get(name)
        if item is not None and not self.allowed(item, tier, incognito):
            return f"Error: feature '{name}' is unavailable for this request's privacy/intent policy."
        return None


class FeatureManager:
    def __init__(self, directory=ROOT / "features", state_path=ROOT / "docs/PROJECT_STATE.md", *, reserved=()):
        self.directory = Path(directory)
        self.state_path = Path(state_path)
        self.reserved = frozenset(reserved)
        self._active = {}
        self._snapshot = FeatureSnapshot()
        self._lock = threading.RLock()
        self._reload_lock = threading.Lock()
        self._namespace = uuid.uuid4().hex

    def snapshot(self):
        with self._lock:
            return self._snapshot

    def _load(self, path, source, digest):
        name = f"_maximus_feature_{self._namespace}_{path.stem}_{digest}"
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        # Fresh globals, not importlib.reload's shared module dictionary. Compile
        # the observed bytes directly so same-second saves never use stale .pyc.
        sys.modules[name] = module
        try:
            exec(compile(source, str(path), "exec"), module.__dict__)
            feature = module.FEATURE
            if not isinstance(feature, dict):
                raise ValueError("FEATURE must be a dictionary")
            function_name = feature.get("name")
            if (not isinstance(function_name, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", function_name)
                    or function_name in self.reserved):
                raise ValueError("Invalid or reserved feature tool name")
            description, parameters = feature.get("description"), feature.get("parameters")
            handler = feature.get("handler")
            scope = feature.get("scope", "local")
            private = feature.get("incognito_safe", False)
            if not isinstance(description, str) or not description.strip() or len(description) > 2000:
                raise ValueError("A concise tool description is required")
            if (not isinstance(parameters, dict) or parameters.get("type") != "object"
                    or not isinstance(parameters.get("properties", {}), dict)):
                raise ValueError("Tool parameters must use an object JSON schema")
            if not callable(handler) or any(check(handler) for check in (
                    inspect.iscoroutinefunction, inspect.isasyncgenfunction, inspect.isgeneratorfunction)):
                raise ValueError("Feature handler must be a synchronous callable")
            if scope not in SCOPES or not isinstance(private, bool):
                raise ValueError("Invalid feature scope/privacy declaration")
            if scope == "personal_memory" and private:
                raise ValueError("Personal memory features cannot run in Incognito")
            # Reject unsupported or mismatched argument contracts before publishing.
            signature = inspect.signature(handler)
            properties = parameters.get("properties", {})
            required = parameters.get("required", [])
            if any(not isinstance(key, str) or not key.isidentifier() or not isinstance(value, dict)
                   for key, value in properties.items()):
                raise ValueError("Each argument needs a named property schema")
            if not isinstance(required, list) or any(not isinstance(key, str) or key not in properties for key in required):
                raise ValueError("Required arguments must exist in the schema")
            signature.bind(**{key: None for key in properties})
            signature.bind(**{key: None for key in required})
            json.dumps(parameters, allow_nan=False)
            from utils.dispatch_gate import check_schema, RiskLevel
            check_schema(parameters)
            risk = RiskLevel(feature.get('risk_level', 'mutating')).value
            schema = {"type": "function", "function": {"name": function_name,
                "description": description.strip(), "parameters": copy.deepcopy(parameters)}}
            return Capability(path.name, digest, schema, handler, scope, private, risk)
        finally:
            sys.modules.pop(name, None)

    def _document(self, capabilities):
        """Persist architecture before publishing; docs failure keeps last good code."""
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.state_path.parent / ".feature-state.lock"
        with open(lock_path, "a") as lock:
            os.chmod(lock_path, 0o600)
            fcntl.flock(lock, fcntl.LOCK_EX)
            text = self.state_path.read_text(encoding="utf-8")
            records = []
            for item in sorted(capabilities.values(), key=lambda item: item.path):
                records.append(f"- `features/{item.path}` → `{item.name}`; scope `{item.scope}`; "
                               f"Incognito {'allowed' if item.incognito_safe else 'disabled'}; source SHA-256 `{item.digest}`.")
            body = (f"{START}\n### Live feature architecture (automatically maintained)\n\n"
                    "Capabilities are imported into isolated module versions in the daemon. "
                    "Each request pins its tool snapshot; saved/RAM conversation context is preserved. "
                    "Core persona is neutral: no honorifics, roleplay, or stylistic persona overrides.\n\n"
                    + ("\n".join(records) if records else "No dynamic capabilities are active.")
                    + f"\n\nLast successful integration: {datetime.now(timezone.utc).isoformat(timespec='seconds')}\n{END}")
            if START in text and END in text:
                start, end = text.index(START), text.index(END) + len(END)
                text = text[:start] + body + text[end:]
            else:
                marker = "## Architecture Changes\n"
                if marker not in text:
                    raise ValueError("Project state must contain Architecture Changes")
                text = text.replace(marker, marker + "\n" + body + "\n", 1)
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.state_path.parent,
                                                 prefix=".feature-state-", delete=False) as output:
                    temporary = Path(output.name)
                    os.fchmod(output.fileno(), self.state_path.stat().st_mode & 0o777)
                    output.write(text)
                    output.flush()
                    os.fsync(output.fileno())
                temporary.replace(self.state_path)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)

    def reload_changed(self):
        """Add/update/remove independently; invalid saves retain that last good tool."""
        integrated = []
        with self._reload_lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            paths = {path.name: path for path in self.directory.glob("*.py")
                     if not path.name.startswith("_") and path.stem.isidentifier() and not path.is_symlink()}
            for filename in sorted(set(self._active) | set(paths)):
                try:
                    candidate = dict(self._active)
                    if filename not in paths:
                        candidate.pop(filename, None)
                    else:
                        path = paths[filename]
                        source = path.read_bytes()
                        if len(source) > 256 * 1024:
                            raise ValueError("Feature source exceeds 256 KiB")
                        digest = hashlib.sha256(source).hexdigest()
                        if filename in candidate and candidate[filename].digest == digest:
                            continue
                        item = self._load(path, source, digest)
                        if any(other.name == item.name for key, other in candidate.items() if key != filename):
                            raise ValueError("Feature tool names must be unique")
                        # Do not publish a partially saved file.
                        if path.read_bytes() != source:
                            continue
                        candidate[filename] = item
                    self._document(candidate)
                    with self._lock:
                        self._active = candidate
                        self._snapshot = FeatureSnapshot(candidate.values())
                    integrated.append(filename)
                    LOG.info("Integrated feature module %s without restarting", filename)
                except BaseException as error:
                    LOG.warning("Feature %s kept its last good version (%s)", filename, type(error).__name__)
        return integrated


_manager = FeatureManager()
_watcher = None


def get_feature_snapshot():
    pinned = CURRENT.get()
    return pinned if pinned is not None else _manager.snapshot()


def pin_features(function):
    @wraps(function)
    def pinned(*args, **kwargs):
        token = CURRENT.set(get_feature_snapshot())
        try:
            return function(*args, **kwargs)
        finally:
            CURRENT.reset(token)
    return pinned


def start_feature_runtime():
    global _watcher
    if _watcher is None:
        from scripts.dev_watch import FeatureWatcher
        from utils.tools import TOOL_FUNCTIONS
        _manager.reserved = frozenset(TOOL_FUNCTIONS)
        _watcher = FeatureWatcher(_manager)
        _watcher.start()
    return _watcher


def stop_feature_runtime(timeout=2):
    global _watcher
    if _watcher is not None:
        _watcher.stop(timeout=timeout)
        _watcher = None
