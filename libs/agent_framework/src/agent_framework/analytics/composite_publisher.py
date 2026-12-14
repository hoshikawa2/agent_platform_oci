from __future__ import annotations

import asyncio
import copy
import logging
import random
import threading
import time
from typing import Any, Iterable

from .publisher import AnalyticsPublisher

logger = logging.getLogger("agent_framework.analytics.composite")


class CompositeAnalyticsPublisher(AnalyticsPublisher):
    """Publica o mesmo evento em múltiplos destinos.

    Use para rodar OCI Streaming e Pub/Sub em paralelo durante transição,
    homologação ou estratégia multi-cloud.
    """

    def __init__(
        self,
        publishers: Iterable[AnalyticsPublisher],
        *,
        fail_silent: bool = True,
        sink_timeout_seconds: float = 2.0,
        max_attempts: int = 2,
        retry_base_delay_seconds: float = 0.1,
        retry_max_delay_seconds: float = 1.0,
        circuit_breaker_failure_threshold: int = 5,
        circuit_breaker_reset_seconds: float = 30.0,
    ):
        self.publishers = list(publishers)
        self.fail_silent = fail_silent
        self.sink_timeout_seconds = max(0.01, float(sink_timeout_seconds))
        self.max_attempts = max(1, int(max_attempts))
        self.retry_base_delay_seconds = max(0.0, float(retry_base_delay_seconds))
        self.retry_max_delay_seconds = max(self.retry_base_delay_seconds, float(retry_max_delay_seconds))
        self.circuit_breaker_failure_threshold = max(1, int(circuit_breaker_failure_threshold))
        self.circuit_breaker_reset_seconds = max(0.1, float(circuit_breaker_reset_seconds))
        self._state_lock = threading.Lock()
        self._failures: dict[str, int] = {}
        self._open_until: dict[str, float] = {}
        self._half_open: dict[str, bool] = {}
        self._successes: dict[str, int] = {}
        self._suppressed: dict[str, int] = {}

    async def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        if not self.publishers:
            return

        results = await asyncio.gather(
            *(self._publish_one(index, publisher, event_type, payload) for index, publisher in enumerate(self.publishers)),
            return_exceptions=True,
        )
        failures = [result for result in results if isinstance(result, BaseException)]
        if failures and not self.fail_silent:
            raise failures[0]

    def _publisher_name(self, index: int, publisher: AnalyticsPublisher) -> str:
        base = publisher.__class__.__name__
        same_type = [i for i, candidate in enumerate(self.publishers) if candidate.__class__ is publisher.__class__]
        if len(same_type) == 1:
            return base
        return f"{base}[{same_type.index(index) + 1}]"

    async def _publish_one(self, index: int, publisher: AnalyticsPublisher, event_type: str, payload: dict[str, Any]) -> None:
        name = self._publisher_name(index, publisher)
        now = time.monotonic()
        with self._state_lock:
            open_until = self._open_until.get(name, 0.0)
            if open_until > now:
                self._suppressed[name] = self._suppressed.get(name, 0) + 1
                logger.warning(
                    "analytics.circuit.open provider=%s event_type=%s retry_after_seconds=%.2f",
                    name,
                    event_type,
                    open_until - now,
                )
                return
            if open_until:
                # Permit one probe after reset; concurrent calls remain suppressed.
                if self._half_open.get(name, False):
                    self._suppressed[name] = self._suppressed.get(name, 0) + 1
                    return
                self._half_open[name] = True

        last_error: BaseException | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                await asyncio.wait_for(
                    publisher.publish(event_type, copy.deepcopy(payload)),
                    timeout=self.sink_timeout_seconds,
                )
                with self._state_lock:
                    self._failures[name] = 0
                    self._open_until[name] = 0.0
                    self._half_open[name] = False
                    self._successes[name] = self._successes.get(name, 0) + 1
                return
            except Exception as exc:
                last_error = exc
                with self._state_lock:
                    failures = self._failures.get(name, 0) + 1
                    self._failures[name] = failures
                    self._half_open[name] = False
                    if failures >= self.circuit_breaker_failure_threshold:
                        self._open_until[name] = time.monotonic() + self.circuit_breaker_reset_seconds
                        logger.error(
                            "analytics.circuit.opened provider=%s failures=%s reset_seconds=%.2f",
                            name,
                            failures,
                            self.circuit_breaker_reset_seconds,
                        )
                logger.warning(
                    "analytics.publisher_failed provider=%s event_type=%s attempt=%s/%s error=%s",
                    name,
                    event_type,
                    attempt,
                    self.max_attempts,
                    exc,
                )
                if attempt >= self.max_attempts:
                    break
                delay = min(
                    self.retry_max_delay_seconds,
                    self.retry_base_delay_seconds * (2 ** (attempt - 1)),
                )
                await asyncio.sleep(delay + random.uniform(0.0, delay * 0.25))

        if last_error is not None and not self.fail_silent:
            raise last_error

    def health(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._state_lock:
            names = {self._publisher_name(index, publisher) for index, publisher in enumerate(self.publishers)}
            return {
                name: {
                    "state": "open" if self._open_until.get(name, 0.0) > now else "closed",
                    "consecutive_failures": self._failures.get(name, 0),
                    "published_total": self._successes.get(name, 0),
                    "suppressed_total": self._suppressed.get(name, 0),
                }
                for name in sorted(names)
            }
