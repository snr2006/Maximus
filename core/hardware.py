"""On-demand macOS resource sampling and hysteretic inference admission.

No daemon, privileged probe, model restart, or persistent sample history. Ollama's
server-side OLLAMA_NUM_PARALLEL is a startup setting, not a per-request option.
"""
import asyncio
import ctypes
from dataclasses import dataclass
from functools import lru_cache
import math
import os
import re
import sys
import time
import threading
import resource
import subprocess
from contextlib import contextmanager

from utils import processes

SAMPLE_INTERVAL = 1.0
COMMAND_TIMEOUT = .35


@dataclass(frozen=True)
class ResourceSample:
    memory_pressure: float | None = None
    cpu_load: float | None = None
    thermal_limit: float | None = None
    available_bytes: int = 0
    swapouts: int = 0


def parse_sample(vm, system, thermal, pressure=''):
    """Pressure is a conservative resident occupancy estimate, not a temperature.

    Free, inactive and speculative pages are reclaimable. Compressor *physical*
    pages remain occupied; stored/compressed logical pages are never double counted.
    CPU load is the one-minute runnable load divided by logical CPU count.
    """
    values = system.strip().splitlines()
    total, cpus = int(values[0]), int(values[1])
    load = float(re.search(r'\{\s*([\d.]+)', values[2])[1]) / cpus
    page_size = int(re.search(r'page size of (\d+) bytes', vm)[1])
    pages = {key.strip(' "'): int(value) for key, value in re.findall(r'^([^\n:]+):\s*(\d+)\.', vm, re.M)}
    available = sum(pages[key] for key in ('Pages free', 'Pages inactive', 'Pages speculative')) * page_size
    if total <= 0 or cpus <= 0 or not 4096 <= page_size <= 65536 or not 0 <= available <= total or not math.isfinite(load):
        raise ValueError('Invalid native resource counters')
    limits = [int(value) for value in re.findall(r'CPU_(?:Speed|Scheduler)_Limit\s*=\s*(\d+)', thermal)]
    if limits and all(0 <= value <= 100 for value in limits):
        limit = min(limits) / 100
    elif 'No thermal warning level has been recorded' in thermal and 'No performance warning level has been recorded' in thermal:
        limit = 1.
    else:
        limit = None
    native = re.search(r'System-wide memory free percentage:\s*(\d+)%', pressure)
    occupied = 1 - available / total
    if native and 0 <= int(native[1]) <= 100:
        occupied = max(occupied, 1 - int(native[1]) / 100)
    return ResourceSample(occupied, load, limit, available, pages.get('Swapouts', 0))


@lru_cache(maxsize=1)
def _thermal_runtime():
    foundation = ctypes.CDLL('/System/Library/Frameworks/Foundation.framework/Foundation')
    objc = ctypes.CDLL('/usr/lib/libobjc.A.dylib')
    objc.objc_getClass.argtypes, objc.objc_getClass.restype = [ctypes.c_char_p], ctypes.c_void_p
    objc.sel_registerName.argtypes, objc.sel_registerName.restype = [ctypes.c_char_p], ctypes.c_void_p
    send_object = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(('objc_msgSend', objc))
    send_integer = ctypes.CFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)(('objc_msgSend', objc))
    info = send_object(objc.objc_getClass(b'NSProcessInfo'), objc.sel_registerName(b'processInfo'))
    return send_integer, info, objc.sel_registerName(b'thermalState'), objc, foundation


def _thermal_limit():
    """Public NSProcessInfo thermal state on Apple Silicon when pmset lacks counters.

    Borrowed singleton/selectors only; no allocated Objective-C objects or pools.
    Values are operating-system severity, never invented CPU degrees Celsius.
    """
    try:
        send_integer, info, selector, _, _ = _thermal_runtime()
        state = send_integer(info, selector)
        return (1., .9, .6, .3)[state] if 0 <= state <= 3 else None
    except (OSError, AttributeError, ValueError):
        return None


def _read(command):
    result = processes.run(command, capture_output=True, text=True, timeout=COMMAND_TIMEOUT,
                           env={**os.environ, 'LC_ALL': 'C'})
    if result.returncode or len(result.stdout) > 16384:
        raise ValueError('Native resource probe unavailable')
    return result.stdout


class ResourceMonitor:
    """Sample only during live inference; at most one bounded sample is in flight."""
    def sample(self):
        if sys.platform != 'darwin':
            return ResourceSample()
        try:
            system = _read(['/usr/sbin/sysctl', '-n', 'hw.memsize', 'hw.logicalcpu', 'vm.loadavg'])
            vm = _read(['/usr/bin/vm_stat'])
            try:
                pressure = _read(['/usr/bin/memory_pressure', '-Q'])  # Query only; never a stress invocation.
            except (OSError, ValueError, processes.SubprocessError):
                pressure = ''
            try:
                thermal = _read(['/usr/bin/pmset', '-g', 'therm'])
            except (OSError, ValueError, processes.SubprocessError):
                thermal = ''
            sample = parse_sample(vm, system, thermal, pressure)
            return ResourceSample(sample.memory_pressure, sample.cpu_load,
                sample.thermal_limit if sample.thermal_limit is not None else _thermal_limit(),
                sample.available_bytes, sample.swapouts)
        except (OSError, ValueError, IndexError, KeyError, TypeError, ZeroDivisionError, processes.SubprocessError):
            return ResourceSample()

    async def read(self):
        task = asyncio.create_task(asyncio.to_thread(self.sample))
        try:
            return await asyncio.shield(task)
        finally:
            # Cancellation never abandons the subprocess/thread. Each native call
            # times out and the tracked process wrapper kills/reaps its own group.
            if not task.done():
                await task


def configured_ceiling():
    """Honor an explicitly configured server ceiling; never mutate daemon env."""
    try:
        value = int(os.environ.get('OLLAMA_NUM_PARALLEL', '4'))
        return max(1, min(4, value)) if value > 0 else 4
    except ValueError:
        return 2


class LanePolicy:
    def __init__(self, ceiling=None):
        self.ceiling = configured_ceiling() if ceiling is None else max(1, min(4, ceiling))
        self.lanes = min(2, self.ceiling)
        self._healthy = 0
        self._swapouts = None

    def update(self, sample):
        valid = all(type(value) in (int, float) and math.isfinite(value)
                    for value in (sample.memory_pressure, sample.cpu_load, sample.thermal_limit))
        swapped = self._swapouts is not None and sample.swapouts > self._swapouts
        self._swapouts = sample.swapouts
        if (not valid or not 0 <= sample.memory_pressure <= 1 or not 0 <= sample.thermal_limit <= 1
                or sample.cpu_load < 0 or type(sample.available_bytes) is not int or sample.available_bytes < 0):
            target = 1
        elif sample.memory_pressure > .85 or sample.thermal_limit < .8 or sample.cpu_load > .95 or swapped:
            target = 1
        elif sample.memory_pressure > .78 or sample.thermal_limit < 1 or sample.cpu_load > .8:
            target = min(2, self.ceiling)
        else:
            # Keep ~2 GiB of reclaimable headroom per admitted 4K-context lane.
            target = min(self.ceiling, max(1, sample.available_bytes // (2 * 1024**3)))
        if target <= self.lanes:
            self.lanes, self._healthy = target, 0
        else:
            self._healthy += 1
            if self._healthy >= 3:
                self.lanes += 1
                self._healthy = 0
        return self.lanes


class AdaptiveGate:
    """Shared across concurrent event loops/runs; excess active work drains safely."""
    def __init__(self):
        import threading
        self._lock = threading.Lock()
        self.policy = LanePolicy()
        self.active = 0
        self._sampling = False
        self._next_sample = 0.

    async def refresh(self, monitor):
        with self._lock:
            if self._sampling or time.monotonic() < self._next_sample:
                return
            self._sampling = True
        try:
            try:
                sample = await monitor.read()
            except Exception:
                sample = ResourceSample()
            with self._lock:
                self.policy.update(sample)
        finally:
            with self._lock:
                self._sampling = False
                self._next_sample = time.monotonic() + SAMPLE_INTERVAL

    async def acquire(self):
        while True:
            with self._lock:
                if self.active < self.policy.lanes:
                    self.active += 1
                    return
            await asyncio.sleep(.01)

    def release(self):
        with self._lock:
            self.active -= 1


INFERENCE_GATE = AdaptiveGate()


def get_non_llm_rss_mb():
    """Current RSS of this process and descendants, excluding Ollama's model server."""
    try:
        output = subprocess.run(['/bin/ps', '-axo', 'pid=,ppid=,rss=,comm='],
                               capture_output=True, text=True, timeout=.5, check=True).stdout
        rows = {}
        for line in output.splitlines():
            pid, parent, rss, command = line.split(None, 3)
            rows[int(pid)] = (int(parent), int(rss), command)
        owned = {os.getpid()}
        while True:
            expanded = owned | {pid for pid, (parent, _, command) in rows.items()
                                if parent in owned and 'ollama' not in command.casefold()}
            if expanded == owned:
                break
            owned = expanded
        return sum(rows[pid][1] for pid in owned if pid in rows) / 1024
    except (OSError, ValueError, processes.SubprocessError):
        current = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        children = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        return (current + children) / (1024**2 if sys.platform == 'darwin' else 1024)


def estimated_kv_cache_mb(tokens=4096, active_slots=1):
    # Conservative 1 GiB per 4096-token slot across supported quantized 14B profiles.
    return tokens / 4096 * active_slots * 1024


class AdmissionLease:
    """A single admission that cancellation and normal cleanup may both release."""

    def __init__(self, budget):
        self.budget = budget
        self.released = False

    def release(self):
        with self.budget.lock:
            if self.released:
                return False
            self.released = True
            self.budget.active -= 1
            self.budget._background.pop(self, None)
            self.budget._interactive.discard(self)
            return True


class MemoryBudget:
    def __init__(self):
        self.lock = threading.RLock()
        self.active = 0
        self.callbacks = {}
        self.rss_mb, self.weights_mb = 0., 9216.
        self.slots, self.critical = 4, False
        self.enabled, self._next_sample = True, 0.
        self._probe_lock = threading.Lock()
        self._foreground_waiters = 0
        self._background = {}
        self._interactive = set()

    def register_trim(self, name, callback):
        with self.lock:
            self.callbacks[name] = callback

    def update(self, rss_mb, weights_mb):
        if any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in (rss_mb, weights_mb)):
            raise ValueError('Invalid RSS or model memory')
        with self.lock:
            self.rss_mb, self.weights_mb = rss_mb, weights_mb
            self.critical = rss_mb >= 3584 * .95
            headroom = 16384 - weights_mb - rss_mb - 2048
            self.slots = max(0, min(4, int(headroom // estimated_kv_cache_mb())))
            if rss_mb >= 3584:
                self.slots = 0
            elif rss_mb >= 3584 * .85:
                self.slots = min(self.slots, 1)
            callbacks = list(self.callbacks.values()) if rss_mb >= 3584 * .85 else []
        for callback in callbacks:
            try:
                callback(self.critical)
            except Exception:
                # A failed trim cannot grant an inference admission.
                continue
        return self.slots

    def refresh(self):
        with self.lock:
            if not self.enabled or time.monotonic() < self._next_sample:
                return
        with self._probe_lock:
            if time.monotonic() < self._next_sample:
                return
            from models.runtime import runtime_snapshot, select_model
            from models.local_config import configured_model
            inventory = runtime_snapshot()
            model = select_model(configured_model(), inventory)
            loaded = inventory['loaded']
            projected = inventory['weights_mb']
            if loaded and all(item.get('name') != model for item in loaded):
                projected += 9216
            self.update(get_non_llm_rss_mb(), projected)
            self._next_sample = time.monotonic() + 1

    def acquire(self, *, essential=True, timeout=2., cancel_event=None, on_preempt=None):
        deadline = time.monotonic() + timeout
        with self.lock:
            self._foreground_waiters += int(essential)
            # Server concurrency can be lower than the estimated RAM capacity.
            callbacks = [fn for fn in self._background.values() if fn] if essential else []
            if essential:
                for lease in self._background:
                    self._background[lease] = None
        try:
            for callback in callbacks:
                callback()
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError('Inference admission cancelled')
                self.refresh()
                with self.lock:
                    if cancel_event is not None and cancel_event.is_set():
                        raise InterruptedError('Inference admission cancelled')
                    if self._can_admit(essential, on_preempt):
                        self.active += 1
                        lease = AdmissionLease(self)
                        if essential:
                            self._interactive.add(lease)
                        if not essential and on_preempt is not None:
                            self._background[lease] = on_preempt
                        return lease
                if time.monotonic() >= deadline:
                    raise MemoryError('Inference admission exceeds the local memory budget')
                if cancel_event is None:
                    time.sleep(.005)
                else:
                    cancel_event.wait(.005)
        finally:
            with self.lock:
                self._foreground_waiters -= int(essential)

    def foreground_busy(self):
        """True while an essential (foreground) inference is admitted or waiting."""
        with self.lock:
            return bool(self._foreground_waiters or self._interactive)

    def _can_admit(self, essential, on_preempt):
        if self.active >= self.slots:
            return False
        if essential:
            return not self._background
        return not (self.critical or self._foreground_waiters or on_preempt and self._interactive)

    async def acquire_async(self, *, essential=False, on_preempt=None):
        while True:
            # Bounded probes execute off the event loop and are reaped by their owner.
            await asyncio.to_thread(self.refresh)
            with self.lock:
                if self._can_admit(essential, on_preempt):
                    self.active += 1
                    lease = AdmissionLease(self)
                    if essential:
                        self._interactive.add(lease)
                    if on_preempt is not None:
                        self._background[lease] = on_preempt
                    return lease
            await asyncio.sleep(.01)

    def release(self):
        with self.lock:
            self.active -= 1
            if self.active < 0:
                raise RuntimeError('Unbalanced inference admission')

    @contextmanager
    def reservation(self, **options):
        lease = self.acquire(**options)
        try:
            yield lease
        finally:
            lease.release()


MEMORY_BUDGET = MemoryBudget()
