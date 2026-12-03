"""Trusted child bootstrap, copied into each disposable execution workspace.

Only this file runs before Seatbelt is installed. No user code is evaluated until
all guards succeed. The policy intentionally permits no filesystem writes, child
processes, network (including Unix sockets), host signals or Mach service access.
"""

import ctypes
import errno
import json
import math
import os
from pathlib import Path
import resource
import socket
import _socket
import sys
import sysconfig
import traceback


def _limit(kind, value):
    _, hard = resource.getrlimit(kind)
    value = min(value, hard) if hard != resource.RLIM_INFINITY else value
    resource.setrlimit(kind, (value, value))


def _isolate(workspace, memory_mb, timeout):
    memory = memory_mb * 1024 * 1024
    for kind, value in ((resource.RLIMIT_CORE, 0), (resource.RLIMIT_FSIZE, 0),
                        (resource.RLIMIT_NOFILE, 32), (resource.RLIMIT_MEMLOCK, 0),
                        (resource.RLIMIT_CPU, max(1, math.ceil(timeout)))):
        _limit(kind, value)
    for kind in {resource.RLIMIT_AS, resource.RLIMIT_DATA, resource.RLIMIT_RSS}:
        try:
            _limit(kind, memory)
        except (OSError, ValueError) as error:
            # Darwin rejects some memory rlimits with EINVAL (CPython translates
            # it to ValueError); RSS/DATA are advisory for mmap allocations even
            # when accepted. The external memory watchdog is mandatory.
            if sys.platform != 'darwin' or (isinstance(error, OSError) and error.errno != errno.EINVAL):
                raise

    stdlib = str(Path(sysconfig.get_path('stdlib')).resolve())
    quote = lambda path: json.dumps(str(path), ensure_ascii=True)
    readable = [workspace, stdlib, '/usr/lib', '/System/Library/Frameworks',
                '/System/Library/dyld']
    profile = '\n'.join([
        '(version 1)', '(deny default (with no-log))',
        # Some Seatbelt operation families do not inherit `deny default` (Apple's
        # own system profiles explicitly deny process-info* for this reason).
        '(deny process-info* sysctl* nvram* iokit* (with no-log))',
        '(allow file-read* ' + ' '.join('(subpath ' + quote(p) + ')' for p in readable) +
        ' (literal "/dev/null") (literal "/dev/random") (literal "/dev/urandom"))',
        '(deny file-read* (subpath ' + quote(Path(stdlib) / 'site-packages') + '))',
        '(allow process-info* (target self))',
        '(allow signal (target self))',
    ])
    sandbox = ctypes.CDLL('/usr/lib/libsandbox.1.dylib', use_errno=True)
    initialize = sandbox.sandbox_init
    initialize.argtypes = [ctypes.c_char_p, ctypes.c_uint64,
                           ctypes.POINTER(ctypes.c_char_p)]
    initialize.restype = ctypes.c_int
    free_error = sandbox.sandbox_free_error
    free_error.argtypes = [ctypes.c_char_p]
    free_error.restype = None
    detail = ctypes.c_char_p()
    if initialize(profile.encode('utf-8'), 0, ctypes.byref(detail)) != 0:
        if detail:
            free_error(detail)
        raise RuntimeError('Cannot install macOS sandbox')

    def denied(*args, **kwargs):
        raise PermissionError('Network access is disabled in the sandbox')

    socket.socket = _socket.socket = denied
    socket.create_connection = socket.getaddrinfo = denied
    # macOS's Python launcher/CoreFoundation can add a user-encoding variable
    # after exec even when the parent supplied a clean environment.
    for key in tuple(os.environ):
        if key not in {'PATH', 'LANG', 'LC_ALL', 'TZ', 'TMPDIR', 'MAXIMUS_SILENT'}:
            del os.environ[key]

    def audit(event, args):
        if event.startswith('socket.'):
            denied()
        if event in {'os.system', 'os.fork', 'os.forkpty', 'os.posix_spawn',
                     'os.exec', 'subprocess.Popen'}:
            raise PermissionError('Child processes are disabled in the sandbox')

    sys.addaudithook(audit)  # Friendly errors; Seatbelt also blocks native bypasses.


def main():
    try:
        workspace = Path.cwd().resolve()
        request = json.loads(sys.stdin.buffer.read(512 * 1024 + 1))
        _isolate(str(workspace), request['memory_mb'], request['timeout'])
    except BaseException:
        print('Sandbox isolation could not be established; code was not executed.', file=sys.stderr)
        return 78
    try:
        exec(compile(request['code'], '<sandbox>', 'exec'), {'__name__': '__main__'})
    except MemoryError:
        print('Sandbox memory limit exceeded.', file=sys.stderr)
        return 79
    except SystemExit as error:
        return error.code if isinstance(error.code, int) else int(error.code is not None)
    except BaseException:
        traceback.print_exc(limit=8)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
