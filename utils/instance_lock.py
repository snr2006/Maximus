"""Process-lifetime advisory locks; PID contents are informational, never signals."""

import errno
import fcntl
import os
from pathlib import Path
import stat


class InstanceLock:
    def __init__(self, path):
        self.path = Path(path)
        self.fd = None

    def acquire(self):
        if self.fd is not None:
            return True
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            info = os.fstat(fd)
            current = self.path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_nlink != 1
                    or (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino)):
                raise RuntimeError(f"Refusing unsafe instance lock: {self.path}")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                if error.errno in (errno.EAGAIN, errno.EACCES):
                    return False
                raise
            os.fchmod(fd, 0o600)
            os.ftruncate(fd, 0)
            os.write(fd, f"{os.getpid()}\n".encode("ascii"))
            self.fd, fd = fd, None
            return True
        finally:
            if fd is not None:
                os.close(fd)

    def release(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        # Keep the inode: unlinking a lock file races another launch holding an
        # already-open descriptor. A stale PID is harmless; flock is authoritative.
