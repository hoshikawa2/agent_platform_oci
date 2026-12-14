from __future__ import annotations

import asyncio
import copy
import logging
import queue
import threading
import time
from dataclasses import dataclass
from typing import Any

from .publisher import AnalyticsPublisher

logger = logging.getLogger("agent_framework.analytics.queue")
_STOP = object()


@dataclass(frozen=True, slots=True)
class _QueuedEvent:
    event_type: str
    payload: dict[str, Any]
    enqueued_at: float


class QueuedAnalyticsPublisher(AnalyticsPublisher):
    """Bounded, non-blocking queue in front of analytics sinks.

    This queue is intentionally in memory. It protects the agent's event loop
    from slow telemetry providers, but it is not a durable audit log. Events are
    dropped when the queue is full or when all configured sink retries fail.
    Transactional evidence must use a durable outbox or event store instead.
    """

    def __init__(
        self,
        publisher: AnalyticsPublisher,
        *,
        capacity: int = 2000,
        shutdown_timeout_seconds: float = 3.0,
    ):
        if capacity < 1:
            raise ValueError("analytics queue capacity must be >= 1")
        if shutdown_timeout_seconds < 0:
            raise ValueError("analytics queue shutdown timeout must be >= 0")
        self.publisher = publisher
        self.shutdown_timeout_seconds = float(shutdown_timeout_seconds)
        self._queue: queue.Queue[_QueuedEvent | object] = queue.Queue(maxsize=int(capacity))
        self._capacity = int(capacity)
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._closed = False
        self._accepted = 0
        self._dropped = 0
        self._dispatch_completed = 0
        self._dispatch_failed = 0
        self._last_failure_at: float | None = None
        self._last_drop_at: float | None = None

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._closed:
                return
            if self._worker is not None and self._worker.is_alive():
                return
            self._worker = threading.Thread(
                target=self._worker_main,
                name="agent-framework-analytics-publisher",
                daemon=True,
            )
            self._worker.start()

    def _worker_main(self) -> None:
        try:
            asyncio.run(self._consume())
        except Exception:
            logger.exception("analytics.queue.worker_crashed")

    async def _consume(self) -> None:
        while True:
            item = await asyncio.to_thread(self._queue.get)
            try:
                if item is _STOP:
                    return
                assert isinstance(item, _QueuedEvent)
                try:
                    await self.publisher.publish(item.event_type, item.payload)
                    with self._lock:
                        self._dispatch_completed += 1
                except Exception:
                    with self._lock:
                        self._dispatch_failed += 1
                        self._last_failure_at = time.time()
                    logger.exception(
                        "analytics.queue.dispatch_failed event_type=%s age_ms=%s",
                        item.event_type,
                        int((time.monotonic() - item.enqueued_at) * 1000),
                    )
            finally:
                self._queue.task_done()

    async def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        """Accept an event quickly; actual sink I/O happens on the worker."""
        self._ensure_worker()
        item = _QueuedEvent(
            event_type=str(event_type),
            payload=copy.deepcopy(payload or {}),
            enqueued_at=time.monotonic(),
        )
        with self._lock:
            if self._closed:
                self._dropped += 1
                self._last_drop_at = time.time()
                logger.warning("analytics.queue.drop_closed event_type=%s", event_type)
                return
            try:
                self._queue.put_nowait(item)
            except queue.Full:
                self._dropped += 1
                self._last_drop_at = time.time()
                logger.warning(
                    "analytics.queue.drop_full event_type=%s depth=%s capacity=%s",
                    event_type,
                    self._queue.qsize(),
                    self._capacity,
                )
                return
            self._accepted += 1
        logger.debug("analytics.queue.accepted event_type=%s depth=%s", event_type, self._queue.qsize())

    def health(self) -> dict[str, Any]:
        with self._lock:
            worker_alive = bool(self._worker and self._worker.is_alive())
            counters = {
                "accepted_total": self._accepted,
                "dropped_total": self._dropped,
                "dispatch_completed_total": self._dispatch_completed,
                "dispatch_failed_total": self._dispatch_failed,
                "last_drop_at": self._last_drop_at,
                "last_failure_at": self._last_failure_at,
                "worker_alive": worker_alive,
            }
        return {
            "enabled": True,
            "queue_depth": self._queue.qsize(),
            "queue_capacity": self._capacity,
            **counters,
            "sinks": self.publisher.health() if hasattr(self.publisher, "health") else None,
        }

    async def shutdown(self, timeout_seconds: float | None = None) -> bool:
        """Drain for a bounded period, then stop the background worker."""
        timeout = self.shutdown_timeout_seconds if timeout_seconds is None else max(0.0, float(timeout_seconds))
        with self._lock:
            self._closed = True
            worker = self._worker
        if worker is None or not worker.is_alive():
            return True

        started = time.monotonic()
        try:
            await asyncio.wait_for(asyncio.to_thread(self._queue.join), timeout=timeout)
        except asyncio.TimeoutError:
            logger.warning(
                "analytics.queue.shutdown_drain_timeout remaining=%s capacity=%s",
                self._queue.qsize(),
                self._capacity,
            )
            return False

        remaining = max(0.0, timeout - (time.monotonic() - started))
        try:
            self._queue.put(_STOP, timeout=remaining)
        except queue.Full:
            logger.warning("analytics.queue.shutdown_stop_timeout")
            return False

        await asyncio.to_thread(worker.join, remaining)
        stopped = not worker.is_alive()
        if not stopped:
            logger.warning("analytics.queue.shutdown_worker_timeout")
        return stopped
