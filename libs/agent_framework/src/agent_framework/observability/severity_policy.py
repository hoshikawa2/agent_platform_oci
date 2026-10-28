"""Conservative operational severity policy for Langfuse observations.

Only failures explicitly evidenced by event names/payloads are elevated.
Normal cache misses, empty memory reads and normal retrievals are not warnings.
"""
from dataclasses import dataclass
from typing import Any

@dataclass(frozen=True)
class Severity:
    level: str
    message: str | None = None

def classify_event(name: str, payload: dict[str, Any], *, explicit_level: str | None = None, explicit_message: str | None = None) -> Severity:
    name = str(name or "").lower()
    payload = payload or {}
    message = explicit_message or str(payload.get("error") or payload.get("reason") or "") or None
    if explicit_level is not None:
        return Severity(explicit_level, message)
    if name.startswith("guardrail.") and name.endswith(".blocked"):
        return Severity("WARNING", message or "Guardrail blocked the request or response")
    if name.startswith("judge.") and (payload.get("approved") is False or payload.get("passed") is False or payload.get("accepted") is False):
        return Severity("WARNING", message or "Judge rejected the response")
    if name.startswith("mcp.") and payload.get("ok") is False:
        return Severity("ERROR", message or "MCP tool failed")
    if name.startswith("rag.") and (name.endswith(".failed") or payload.get("error")):
        return Severity("WARNING" if name.endswith(("rewrite.failed", "compress.failed")) else "ERROR", message or name)
    if name.startswith(("memory.", "cache.", "checkpoint.")) and (name.endswith(".failed") or payload.get("error")):
        return Severity("WARNING" if payload.get("fallback") else "ERROR", message or name)
    return Severity("DEFAULT")
