"""Child-process half of tests/isolation.py: after core.backtest / core.graph_memory / utils.export load, point their
production default roots at MAXIMUS_TEST_ISOLATION. Inert unless that variable is set (it never is in production)."""
import importlib.abc
import importlib.machinery
import importlib.util
import os
import sys
from pathlib import Path

_root = os.environ.get('MAXIMUS_TEST_ISOLATION')
if _root:
    _root = Path(_root)

    def _patch(name, module):
        if name == 'core.backtest':
            module.REPORT_ROOT = _root / 'reports'
            module.GRAPH_PATH = _root / 'graph_memory.db'
            module.ReplayEngine.run.__kwdefaults__['report_dir'] = module.REPORT_ROOT
            module.write_report.__defaults__ = (module.REPORT_ROOT,)
        elif name == 'core.graph_memory':
            module.GRAPH_PATH = _root / 'graph_memory.db'
            module.GraphMemory.__init__.__defaults__ = (module.GRAPH_PATH,)
        elif name == 'utils.export':
            module.EXPORT_ROOT = _root / 'exports'
            module.ExportEngine.export.__kwdefaults__['output_dir'] = module.EXPORT_ROOT

    class _Hook(importlib.abc.MetaPathFinder):
        targets = {'core.backtest', 'core.graph_memory', 'utils.export'}

        def find_spec(self, name, path, target=None):
            if name not in self.targets:
                return None
            spec = importlib.machinery.PathFinder.find_spec(name, path)
            if spec is None or spec.loader is None:
                return None
            loader = spec.loader
            original = loader.exec_module

            def exec_module(module, original=original, name=name):
                original(module)
                _patch(name, module)
            loader.exec_module = exec_module
            return spec

    sys.meta_path.insert(0, _Hook())


# Chain to any other sitecustomize on the path (the one this directory shadows), as a normal startup would.
_here = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.machinery.PathFinder.find_spec('sitecustomize', [p for p in sys.path if os.path.abspath(p or '.') != _here])
if _spec is not None and _spec.loader is not None:
    _spec.loader.exec_module(importlib.util.module_from_spec(_spec))
