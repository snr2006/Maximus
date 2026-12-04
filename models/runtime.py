"""Bounded loopback-only model inventory and Hermes streaming tool extraction."""
import json
import os
import re
import threading
import time
import urllib.request

# Loopback origin of the Ollama API. A benchmark-owned server may redirect it on its own port.
OLLAMA_ORIGIN = 'http://127.0.0.1:11434'
PROFILES = {'hermes4:14b': {'context': 4096, 'weights_mb': 9216},
            'qwen2.5:14b': {'context': 4096, 'weights_mb': 9216}}
_lock = threading.Lock()
_cache = (0., None)


def inspect_ollama_runtime(opener=None):
    opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({})).open
    result = {'available': False, 'tags': [], 'loaded': [], 'digests': {}, 'weights_mb': 9216.}
    try:
        responses = []
        for endpoint in ('tags', 'ps'):
            with opener(f'{OLLAMA_ORIGIN}/api/{endpoint}', timeout=.5) as response:
                raw = response.read(262145)
                if len(raw) > 262144:
                    raise ValueError('Model inventory exceeds budget')
                value = json.loads(raw)
                if not isinstance(value, dict) or not isinstance(value.get('models'), list):
                    raise ValueError('Invalid model inventory')
                responses.append(value['models'])
        tags, loaded = responses
        names = [m['name'] for m in tags if isinstance(m, dict) and isinstance(m.get('name'), str)]
        memory = sum(max(m.get('size', 0), m.get('size_vram', 0)) for m in loaded)
        if type(memory) not in (int, float) or memory < 0:
            raise ValueError('Invalid runtime allocation')
        result.update(available=True, tags=names, loaded=loaded,
                      digests={m["name"]: m.get("digest", "") for m in tags if isinstance(m, dict) and m.get("name") in names}, weights_mb=memory / 1024**2 if memory else 9216.)
    except (OSError, ValueError, TypeError, KeyError):
        result['available'] = False
    return result


def runtime_snapshot():
    global _cache
    with _lock:
        if time.monotonic() - _cache[0] < 2 and _cache[1] is not None:
            return _cache[1]
        value = inspect_ollama_runtime()
        _cache = (time.monotonic(), value)
        return value


def select_model(primary, inventory):
    if primary.casefold().endswith((':cloud', '-cloud')):
        raise ValueError('Maximus requires a local model')
    if not inventory['available'] or primary in inventory['tags']:
        return primary
    alternatives = [name for name in inventory['tags'] if not name.casefold().endswith((':cloud', '-cloud'))
                    and re.search(r'(?:^|[:_-])14b(?:$|[-_])', name, re.I)]
    preferred = [os.environ.get('MAXIMUS_HERMES_MODEL', 'hermes4:14b'), 'qwen2.5:14b']
    return next((name for name in preferred if name in alternatives), sorted(alternatives)[0] if alternatives else primary)


def uses_hermes_template(model):
    return ('hermes' in model.casefold() or
            model.casefold() == os.environ.get('MAXIMUS_HERMES_MODEL', 'hermes4:14b').casefold())


class ToolCallStream:
    def __init__(self):
        self.buffer, self.inside, self.calls = '', False, []

    def feed(self, text, final=False):
        self.buffer += text
        if len(self.buffer.encode()) > 65536:
            raise ValueError('Tool block exceeds context budget')
        output = []
        while self.buffer:
            marker = '</tool_call>' if self.inside else '<tool_call>'
            position = self.buffer.find(marker)
            if position >= 0:
                before, self.buffer = self.buffer[:position], self.buffer[position+len(marker):]
                if self.inside:
                    value = json.loads(before)
                    if (not isinstance(value, dict) or set(value) - {'name', 'arguments'}
                            or not isinstance(value.get('name'), str)
                            or not re.fullmatch(r'[a-z][a-z0-9_]{0,63}', value['name'])
                            or not isinstance(value.get('arguments'), (dict, str)) or len(self.calls) >= 8):
                        raise ValueError('Invalid Hermes tool call')
                    self.calls.append({'function': value})
                else:
                    output.append(before)
                self.inside = not self.inside
                continue
            if self.inside:
                break
            keep = max((n for n in range(1, len(marker)) if self.buffer.endswith(marker[:n])), default=0)
            end = len(self.buffer)-keep
            output.append(self.buffer[:end])
            self.buffer = self.buffer[end:]
            break
        if final:
            if self.inside:
                raise ValueError('Incomplete Hermes tool block')
            output.append(self.buffer)
            self.buffer = ''
        return ''.join(output)
