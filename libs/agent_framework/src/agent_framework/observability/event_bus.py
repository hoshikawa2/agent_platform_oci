"""Event bus interno para telemetria e auditoria.

Permite plugar Langfuse, OpenTelemetry, OCI Streaming, logs, SSE e futuros sinks
sem acoplar guardrails/judges/workflows a um fornecedor específico.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from .context import context_metadata
from agent_framework.analytics.composite_publisher import CompositeAnalyticsPublisher
from agent_framework.analytics.queued_publisher import QueuedAnalyticsPublisher
from agent_framework.analytics.publisher import AnalyticsPublisher

logger = logging.getLogger("agent_framework.observability.event_bus")

@dataclass(slots=True)
class TelemetryEvent:
    name: str
    payload: dict[str, Any] = field(default_factory=dict)
    kind: str = "event"
    ts: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def model_dump(self) -> dict[str, Any]:
        return {"name": self.name, "kind": self.kind, "ts": self.ts, "payload": self.payload}

EventHandler = Callable[[TelemetryEvent], Awaitable[None] | None]


class _EventHandlerPublisher(AnalyticsPublisher):
    """Adapts an event-bus callback to the bounded analytics queue contract."""

    def __init__(self, handler: EventHandler):
        self.handler = handler

    async def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        envelope = payload if isinstance(payload, dict) else {}
        event = TelemetryEvent(
            name=str(envelope.get("name") or event_type),
            payload=dict(envelope.get("payload") or {}),
            kind=str(envelope.get("kind") or "event"),
            ts=str(envelope.get("ts") or datetime.now(timezone.utc).isoformat()),
        )
        result = self.handler(event)
        if inspect.isawaitable(result):
            await result

class TelemetryEventBus:
    def __init__(
        self,
        *,
        queue_handlers: bool = True,
        queue_capacity: int = 2000,
        shutdown_timeout_seconds: float = 3.0,
        sink_timeout_seconds: float = 2.0,
        sink_max_attempts: int = 2,
    ):
        self._handlers: list[EventHandler | QueuedAnalyticsPublisher] = []
        self._queue_handlers = bool(queue_handlers)
        self._queue_capacity = max(1, int(queue_capacity))
        self._shutdown_timeout_seconds = max(0.0, float(shutdown_timeout_seconds))
        self._sink_timeout_seconds = max(0.01, float(sink_timeout_seconds))
        self._sink_max_attempts = max(1, int(sink_max_attempts))

    def subscribe(self, handler: EventHandler) -> None:
        if self._queue_handlers:
            adapter = _EventHandlerPublisher(handler)
            resilient_adapter = CompositeAnalyticsPublisher(
                [adapter],
                sink_timeout_seconds=self._sink_timeout_seconds,
                max_attempts=self._sink_max_attempts,
            )
            self._handlers.append(
                QueuedAnalyticsPublisher(
                    resilient_adapter,
                    capacity=self._queue_capacity,
                    shutdown_timeout_seconds=self._shutdown_timeout_seconds,
                )
            )
        else:
            self._handlers.append(handler)

    async def publish(self, name: str, payload: dict[str, Any] | None = None, *, kind: str = "event") -> TelemetryEvent:
        event = TelemetryEvent(name=name, payload=context_metadata(payload or {}), kind=kind)
        logger.info("telemetry.event name=%s kind=%s", event.name, event.kind)
        for handler in list(self._handlers):
            if isinstance(handler, QueuedAnalyticsPublisher):
                await handler.publish(event.name, event.model_dump())
                continue
            try:
                result = handler(event)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                logger.exception("Falha em handler de telemetria para %s", name)
        return event

    def health(self) -> dict[str, Any]:
        return {
            "queued_handlers": [handler.health() for handler in self._handlers if isinstance(handler, QueuedAnalyticsPublisher)],
            "synchronous_handlers": sum(not isinstance(handler, QueuedAnalyticsPublisher) for handler in self._handlers),
        }

    async def shutdown(self, timeout_seconds: float | None = None) -> bool:
        results = []
        for handler in self._handlers:
            if isinstance(handler, QueuedAnalyticsPublisher):
                results.append(await handler.shutdown(timeout_seconds=timeout_seconds))
        return all(results) if results else True
