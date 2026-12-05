"""Run the older script-style check modules (a ``main()`` that returns an exit code) under ``unittest discover``.

Discovery only collects ``TestCase`` classes, so these modules were skipped silently by the regression suite even
though their checks still pass when run directly. Each module exposes ``load_tests`` through ``suite`` instead.
"""
import contextlib
import io
import unittest


def suite(main, name):
    def run_checks():
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = main()
        if code not in (0, None):
            raise AssertionError(f'{name} exited with {code}:\n{output.getvalue()[-4000:]}')
    return unittest.TestSuite([unittest.FunctionTestCase(run_checks, description=f'{name}: script checks')])
