"""Bounded, ephemeral replay metrics over the existing silent Unix transport."""

import asyncio
import json
import math
import os
from pathlib import Path
import re
import stat
import threading
import time
import uuid

from core.ingestion import timestamp

_lock = threading.Lock()
_latest = None


def validate(state):
    fields = {'run_id', 'sequence', 'timeline', 'state', 'timestamp', 'decision_timestamp',
              'agent_count', 'predicted', 'actual', 'divergence_delta', 'drift'}
    if not isinstance(state, dict) or set(state) != fields:
        raise ValueError('Invalid replay telemetry fields')
    if (not isinstance(state['run_id'], str) or not re.fullmatch('[a-f0-9]{32}', state['run_id'])
            or type(state['sequence']) is not int or not 0 <= state['sequence'] <= 100000
            or not isinstance(state['timeline'], str)
            or not re.fullmatch(r'baseline|nexus-[a-f0-9]{16}', state['timeline'])
            or state['state'] not in ('predicted', 'scored', 'complete', 'cancelled', 'failed')
            or type(state['agent_count']) is not int or not 1 <= state['agent_count'] <= 256):
        raise ValueError('Invalid replay telemetry metadata')
    _, now = timestamp(state['timestamp'])
    _, decision = timestamp(state['decision_timestamp'])
    if decision > now:
        raise ValueError('Future decision in replay telemetry')
    for key in ('predicted', 'actual', 'divergence_delta', 'drift'):
        value = state[key]
        if value is None:
            continue
        if key in ('predicted', 'actual') and isinstance(value, str) and 0 < len(value) <= 64:
            continue
        if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 2e100:
            raise ValueError('Invalid replay metric')
    if state['drift'] is not None and not 0 <= state['drift'] <= 1:
        raise ValueError('Invalid normalized drift')
    return dict(state)


def publish(state):
    global _latest
    state = validate(state)
    with _lock:
        if _latest and _latest[1]['run_id'] == state['run_id'] and _latest[1]['sequence'] >= state['sequence']:
            return
        _latest = (time.monotonic(), state)


def snapshot():
    global _latest
    with _lock:
        if _latest and time.monotonic() - _latest[0] <= 60:
            return dict(_latest[1])
        _latest = None
        return {'state': 'idle'}


class ReplayTelemetry:
    def __init__(self, path=Path('/tmp/maximus.sock')):
        self.path = Path(path) if path is not None else None
        self.run_id, self.sequence = uuid.uuid4().hex, 0
        self.delivered, self.failed = 0, 0
        self.available = path is not None

    async def emit(self, **state):
        if not self.available:
            return
        state = validate(dict(state, run_id=self.run_id, sequence=self.sequence))
        self.sequence += 1
        writer = None
        try:
            info = self.path.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError('Replay telemetry requires an owned private socket')
            async with asyncio.timeout(.25):
                reader, writer = await asyncio.open_unix_connection(str(self.path), limit=4096)
                writer.write(json.dumps({'operation': 'replay_publish', 'metrics': state}, allow_nan=False).encode() + b'\n')
                await writer.drain()
                response = bytearray()
                while True:
                    chunk = await reader.read(1024)
                    if not chunk:
                        break
                    response.extend(chunk)
                    if len(response) > 4096:
                        raise ValueError('Oversized telemetry acknowledgement')
                if json.loads(response) != {'ok': True}:
                    raise ValueError('Replay telemetry unavailable')
                self.delivered += 1
        except (OSError, ValueError, asyncio.TimeoutError):
            self.failed += 1
            self.available = False  # No retry storms or influence on deterministic forecasts.
        finally:
            if writer is not None:
                writer.close()
                try:
                    await asyncio.wait_for(writer.wait_closed(), .1)
                except (OSError, asyncio.TimeoutError):
                    pass
