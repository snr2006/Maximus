"""One desktop per user, with a separate local show-window notification socket."""

import errno
import os
from pathlib import Path
import socket
import stat
import threading
import time

from utils.instance_lock import InstanceLock


APP_LOCK_PATH = Path(f"/tmp/maximus_app_{os.getuid()}.lock")


def request_desktop_show(path=APP_LOCK_PATH, timeout=0.4):
    """Queue a show request without starting a GUI, service, or chat request."""
    socket_path = Path(path).with_suffix(".sock")
    deadline = time.monotonic() + timeout
    while True:
        try:
            info = socket_path.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
                return False
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as client:
                client.settimeout(max(0.001, deadline - time.monotonic()))
                client.sendto(b"show", str(socket_path))
            return True
        except OSError as error:
            if error.errno not in (errno.ENOENT, errno.ECONNREFUSED):
                return False
        if time.monotonic() >= deadline:
            return False
        # A competing launch can own the lock before binding its control socket.
        time.sleep(min(0.01, max(0, deadline - time.monotonic())))


class DesktopInstance:
    def __init__(self, path=APP_LOCK_PATH):
        self.lock = InstanceLock(path)
        self.path = self.lock.path.with_suffix(".sock")
        self.show_requested = threading.Event()
        self.stopped = threading.Event()
        self.listener = None
        self.identity = None
        self.thread = None

    def acquire(self):
        if self.listener is not None:
            return True
        if not self.lock.acquire():
            return False
        try:
            self.stopped.clear()
            self._remove_stale_socket()
            self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            self.listener.bind(str(self.path))
            info = self.path.lstat()
            self.identity = (info.st_dev, info.st_ino)
            os.chmod(self.path, 0o600)
            self.listener.settimeout(0.1)
            self.thread = threading.Thread(target=self._listen, args=(self.listener,),
                                           name="maximus-desktop-summon", daemon=True)
            self.thread.start()
            return True
        except BaseException:
            self.close()
            raise

    def summon(self):
        return request_desktop_show(self.lock.path)

    def _remove_stale_socket(self):
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
            raise RuntimeError(f"Refusing unsafe desktop socket: {self.path}")
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as probe:
            probe.settimeout(0.1)
            try:
                probe.connect(str(self.path))
            except OSError as error:
                if error.errno not in (errno.ECONNREFUSED, errno.ENOENT):
                    raise
            else:
                raise RuntimeError(f"Desktop control socket is already active: {self.path}")
        try:
            current = self.path.lstat()
            if (info.st_dev, info.st_ino) == (current.st_dev, current.st_ino):
                self.path.unlink()
        except FileNotFoundError:
            pass

    def _listen(self, listener):
        while not self.stopped.is_set():
            try:
                if listener.recv(32) == b"show" and not self.stopped.is_set():
                    self.show_requested.set()
            except TimeoutError:
                continue
            except OSError:
                break

    def stop(self):
        self.stopped.set()
        if self.listener is not None:
            self.listener.close()
            self.listener = None
        try:
            info = self.path.lstat()
            if (info.st_dev, info.st_ino) == self.identity:
                self.path.unlink()
        except FileNotFoundError:
            pass

    def close(self):
        self.stop()
        self.lock.release()
