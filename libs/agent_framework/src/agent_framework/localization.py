"""Locale catalogs shared by routing, runtime and guardrails.

Catalogs are JSON (editable without extra dependencies). A backend selects its
default with AGENT_LOCALE; use_locale provides task-local overrides for callers
serving several languages in the same process. Never mutate os.environ per turn.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
import json
import os
from pathlib import Path
import re
from string import Formatter
from typing import Any, Iterator

_CURRENT: ContextVar[str | None] = ContextVar("agent_framework_locale", default=None)
_BUILTIN = Path(__file__).with_name("locales")


def resolve_locale(locale: str | None = None) -> str:
    value = str(locale or _CURRENT.get() or os.getenv("AGENT_LOCALE", "pt-BR")).strip()
    aliases = {"pt": "pt-BR", "pt-br": "pt-BR", "en": "en", "en-us": "en", "en-gb": "en"}
    value = aliases.get(value.replace("_", "-").lower(), value)
    if not re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", value):
        raise ValueError(f"Invalid AGENT_LOCALE: {value!r}")
    return value


@contextmanager
def use_locale(locale: str) -> Iterator[None]:
    selected = resolve_locale(locale)
    catalog(selected)  # Validate before entering the request scope.
    token = _CURRENT.set(selected)
    try:
        yield
    finally:
        _CURRENT.reset(token)


def _read(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as source:
        value = json.load(source)
    if not isinstance(value, dict):
        raise ValueError(f"Locale catalog must be an object: {path}")
    return value


def _fields(value: str) -> set[str]:
    return {field for _, field, _, _ in Formatter().parse(value) if field is not None}


def _validate(value: Any, reference: Any, path: str = "") -> None:
    if type(value) is not type(reference):
        raise ValueError(f"Invalid catalog type at {path}")
    if isinstance(reference, dict):
        if value.keys() != reference.keys():
            raise ValueError(f"Catalog keys differ at {path}: {value.keys() ^ reference.keys()}")
        for key, item in reference.items():
            _validate(value[key], item, f"{path}.{key}")
    elif isinstance(reference, list):
        if not value or any(not isinstance(item, str) or not item.strip() for item in value):
            raise ValueError(f"Expected non-empty strings at {path}")
        if path.endswith("patterns"):
            for pattern in value:
                re.compile(pattern, re.I)
    elif isinstance(reference, str) and path.startswith(".messages."):
        if not value.strip() or _fields(value) != _fields(reference):
            raise ValueError(f"Missing text or incompatible placeholders at {path}")


@lru_cache(maxsize=32)
def _load(locale: str, directory: str) -> dict[str, Any]:
    reference = _read(_BUILTIN / "pt-BR.json")
    path = (Path(directory).expanduser() if directory else _BUILTIN) / f"{locale}.json"
    value = _read(path)
    _validate(value, reference)
    confirm = {normalize(x) for x in value["terms"]["confirmation"]["confirm"]}
    reject = {normalize(x) for x in value["terms"]["confirmation"]["reject"]}
    if confirm & reject:
        raise ValueError("Confirmation and rejection terms must not overlap")
    return value


def catalog(locale: str | None = None) -> dict[str, Any]:
    # Selection is deliberately resolved at call time, never at module import.
    return _load(resolve_locale(locale), os.getenv("AGENT_LOCALES_DIR", ""))


def lookup(key: str, locale: str | None = None) -> Any:
    value: Any = catalog(locale)
    for part in key.split("."):
        value = value[part]
    return value


def terms(key: str, locale: str | None = None) -> tuple[str, ...]:
    value = lookup(f"terms.{key}", locale)
    if not isinstance(value, list):
        raise TypeError(f"Not a term list: {key}")
    return tuple(value)


def message(key: str, *, locale: str | None = None, **values: Any) -> str:
    return str(lookup(f"messages.{key}", locale)).format(**values)


def normalize(text: str) -> str:
    value = " ".join(str(text or "").strip().casefold().split())
    return re.sub(r"[.!?]+$", "", value).strip()


def confirmation_decision(text: str, locale: str | None = None) -> str | None:
    value = normalize(text)
    for decision in ("confirm", "reject"):
        if value in {normalize(item) for item in terms(f"confirmation.{decision}", locale)}:
            return decision
    return None


class CatalogMapping(Mapping):
    """Compatibility view for legacy dict imports; locale is resolved per access."""
    def __init__(self, key: str):
        self.key = key

    def __getitem__(self, key: str) -> Any:
        return lookup(self.key)[key]

    def __iter__(self):
        return iter(lookup(self.key))

    def __len__(self) -> int:
        return len(lookup(self.key))


class CatalogPatterns(Sequence):
    """Lazy regex collection for compatibility with existing rail imports."""
    def __init__(self, key: str):
        self.key = key

    def __getitem__(self, index):
        values = lookup(self.key)
        if isinstance(index, slice):
            return [re.compile(value, re.I) for value in values[index]]
        return re.compile(values[index], re.I)

    def __len__(self) -> int:
        return len(lookup(self.key))


class CatalogPattern:
    """One catalog pattern with the subset of re.Pattern used by legacy rails."""
    def __init__(self, key: str):
        self.key = key

    @property
    def pattern(self) -> str:
        return lookup(self.key)[0]

    def search(self, text: str):
        return re.search(self.pattern, text, re.I)


def protocol_pattern():
    digits = "|".join(re.escape(value) for value in lookup("protocol.digits").values())
    labels = "|".join(re.escape(value) for value in lookup("protocol.labels"))
    token = r"(?:" + digits + r"|[a-z])"
    spoken = r"(?:" + token + r"\s+){5,}" + token + r"\b"
    return re.compile(r"\b(?:" + labels + r")\b[\s\S]{0,40}?(?:\d{6,}|PRT-[A-Z0-9]{6,}|" + spoken + ")", re.I)


def vocalize_protocol(value: str) -> str:
    alphabet = {**lookup("protocol.digits"), **lookup("protocol.letters")}
    return " ".join(alphabet[ch] for ch in str(value).lower() if ch in alphabet)
