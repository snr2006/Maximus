"""Test isolation: production default state roots become temporary equivalents, and real stores fail loudly.

Phase 30 verification found tests that read the live graph, opened the live chat database, and created scratch
directories under ``data/reports`` and ``data/exports`` (in-process and in child processes). ``redirect`` points every
production default at a throw-away root under ``build/``, ``guard`` makes any SQLite open of a real ``data/`` store
raise before SQLite can open it, and ``child_environment`` carries the same redirection into subprocesses.

Usage in a test module::

    def setUpModule():
        isolation.module_setup()          # redirect + guard for every test in the module
    def tearDownModule():
        isolation.module_teardown()
"""
from contextlib import ExitStack
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
from unittest.mock import patch

from core.ingestion import PROJECT_ROOT

REAL_DATA = (PROJECT_ROOT / 'data').resolve()
SANDBOX = PROJECT_ROOT / 'build' / 'isolated-state'
SITE = PROJECT_ROOT / 'tests' / 'isolation_site'
_modules = {}


class RealStoreOpened(AssertionError):
    """A test tried to open a real store under data/."""


def is_real(path):
    """True for anything inside the real data/ directory (symlinks resolved)."""
    text = os.fspath(path)
    if text.startswith('file:'):
        text = text[5:].split('?')[0]
    return Path(os.path.realpath(text)).is_relative_to(REAL_DATA)


def guard(stack):
    """Make ``sqlite3.connect`` refuse any real store, before SQLite can open or create it."""
    original = sqlite3.connect

    def connect(database, *args, **kwargs):
        if isinstance(database, (str, bytes, os.PathLike)) and str(database) != ':memory:' and is_real(database):
            raise RealStoreOpened('A test opened a real store: ' + str(Path(os.path.realpath(os.fspath(database))).name))
        return original(database, *args, **kwargs)
    stack.enter_context(patch.object(sqlite3, 'connect', connect))


def redirect(stack, root):
    """Point reports, exports and the graph (module attributes and bound defaults) at ``root``."""
    from core import backtest, graph_memory
    from utils import export
    reports, exports, graph = root / 'reports', root / 'exports', root / 'graph_memory.db'
    reports.mkdir(parents=True, exist_ok=True)
    exports.mkdir(parents=True, exist_ok=True)
    # The graph file is deliberately never created: ReplayEngine then uses an in-memory graph.
    stack.enter_context(patch.object(backtest, 'REPORT_ROOT', reports))
    stack.enter_context(patch.object(backtest, 'GRAPH_PATH', graph))
    stack.enter_context(patch.object(graph_memory, 'GRAPH_PATH', graph))
    stack.enter_context(patch.object(export, 'EXPORT_ROOT', exports))
    stack.enter_context(patch.dict(backtest.ReplayEngine.run.__kwdefaults__, report_dir=reports))
    stack.enter_context(patch.object(backtest.write_report, '__defaults__', (reports,)))
    stack.enter_context(patch.object(graph_memory.GraphMemory.__init__, '__defaults__', (graph,)))
    stack.enter_context(patch.dict(export.ExportEngine.export.__kwdefaults__, output_dir=exports))
    return root


def chat_database(stack, root):
    """A throw-away saved-chat database (the web app's lifespan and MaximusAssistant would otherwise open the real one)."""
    from memory import db
    from utils import memory
    stack.enter_context(patch.object(db, 'DB_PATH', root / 'chat.db'))
    memory.init_db()
    return root / 'chat.db'


def new_root(prefix='state'):
    SANDBOX.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix + '-', dir=SANDBOX))


def module_setup(name='module', *, chat=False):
    """Redirect, guard and (optionally) provide a chat DB for a whole test module. Idempotent per name."""
    stack, root = ExitStack(), new_root(name)
    guard(stack)
    redirect(stack, root)
    if chat:
        chat_database(stack, root)
    _modules[name] = (stack, root)
    return root


def module_teardown(name='module'):
    stack, root = _modules.pop(name)
    stack.close()
    shutil.rmtree(root, ignore_errors=True)


def child_environment(root, environment=None):
    """Environment for a child process whose production defaults must also point at ``root`` (see isolation_site)."""
    env = dict(os.environ if environment is None else environment)
    env['MAXIMUS_TEST_ISOLATION'] = str(root)
    env['PYTHONPATH'] = os.pathsep.join(filter(None, [str(SITE), str(PROJECT_ROOT), env.get('PYTHONPATH')]))
    return env


def module_root(name='module'):
    return _modules[name][1]
