from __future__ import annotations

from agent_framework.localization import lookup
import re
from typing import Any

def _patterns():
    for key, definition in lookup("memory").items():
        for pattern in definition["patterns"]:
            yield definition["category"], key, re.compile(pattern, re.I)

def extract_long_term_memory(text: str, min_confidence: float = 0.70) -> list[dict[str, Any]]:
    normalized = ' '.join((text or '').split())
    output: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for category, key, pattern in _patterns():
        match = pattern.search(normalized)
        if not match or (category, key) in seen:
            continue
        seen.add((category, key))
        confidence = 0.98
        if confidence >= min_confidence:
            output.append({'category': category, 'key': key, 'value': match.group(1).strip(' .,;:'), 'confidence': confidence, 'metadata': {'extractor': 'regex-v1'}})
    return output
