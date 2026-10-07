"""Pure local text analysis; no I/O, memory access, or import-time actions."""

import json


def text_stats(text: str) -> str:
    return json.dumps({"characters": len(text), "words": len(text.split()),
                       "lines": len(text.splitlines())})


FEATURE = {
    "name": "text_stats",
    "description": "Count the characters, whitespace-separated words and lines in supplied text locally.",
    "parameters": {"type": "object", "properties": {"text": {"type": "string"}},
                   "required": ["text"], "additionalProperties": False},
    "handler": text_stats,
    "scope": "local",
    "incognito_safe": True,
}
