"""Read just the local model setting without evaluating a shell or loading secrets."""
import os
from pathlib import Path
import re

DEFAULT_MODEL = 'qwen2.5:14b'
ENV_PATH = Path(__file__).resolve().parents[1] / '.env'


def configured_model(path=ENV_PATH):
    value = os.environ.get('LLM_MODEL')
    if value is None and path.is_file():
        with path.open(encoding='utf-8') as stream:
            for line in stream:
                name, separator, raw = line.partition('=')
                if separator and name.strip() == 'LLM_MODEL':
                    value = raw.strip()
                    if len(value) >= 2 and value[0] in ('"', "'") and value[0] == value[-1]:
                        value = value[1:-1]
                    break
    value = DEFAULT_MODEL if value is None else value
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}', value):
        raise ValueError('Invalid LLM_MODEL in environment or .env')
    return value
