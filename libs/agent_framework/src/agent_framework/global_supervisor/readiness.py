from __future__ import annotations

import asyncio
import time
from typing import Any

from .client import BackendClient
from .config import BackendRegistry


class BackendReadinessMonitor:
    """Maintain a bounded, periodically refreshed readiness view of backends."""

    def __init__(
        self,
        registry: BackendRegistry,
        client: BackendClient,
        *,
        interval_seconds: float = 5.0,
        max_staleness_seconds: float = 15.0,
        max_concurrent_probes: int = 20,
    ) -> None:
        self.registry = registry
        self.client = client
        self.interval_seconds = max(1.0, interval_seconds)
        self.max_staleness_seconds = max(self.interval_seconds, max_staleness_seconds)
        self.max_concurrent_probes = max(1, max_concurrent_probes)
        self._results: dict[str, dict[str, Any]] = {}
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        await self.refresh()
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="backend-readiness-monitor")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    async def refresh(self) -> dict[str, dict[str, Any]]:
        backends = self.registry.list()
        semaphore = asyncio.Semaphore(self.max_concurrent_probes)

        async def probe(backend):
            async with semaphore:
                return await self.client.readiness(backend)

        results = await asyncio.gather(
            *(probe(backend) for backend in backends),
            return_exceptions=True,
        )
        now = time.time()
        updated: dict[str, dict[str, Any]] = {}
        for backend, result in zip(backends, results):
            if isinstance(result, Exception):
                updated[backend.backend_id] = {
                    "backend_id": backend.backend_id,
                    "ready": False,
                    "checked_at": now,
                    "error": type(result).__name__,
                }
            else:
                updated[backend.backend_id] = dict(result)
        async with self._lock:
            self._results = updated
        return await self.snapshot()

    async def mark_unready(self, backend_id: str, error: str) -> None:
        async with self._lock:
            self._results[backend_id] = {
                "backend_id": backend_id,
                "ready": False,
                "checked_at": time.time(),
                "error": error,
                "source": "request_failure",
            }

    async def mark_ready(self, backend_id: str) -> None:
        async with self._lock:
            current = self._results.get(backend_id, {})
            current.pop("error", None)
            current.pop("status_code", None)
            self._results[backend_id] = {
                **current,
                "backend_id": backend_id,
                "ready": True,
                "checked_at": time.time(),
                "source": "successful_request",
            }

    async def snapshot(self) -> dict[str, dict[str, Any]]:
        now = time.time()
        async with self._lock:
            result = {}
            for backend in self.registry.list():
                item = dict(self._results.get(backend.backend_id) or {
                    "backend_id": backend.backend_id,
                    "ready": False,
                    "checked_at": None,
                    "error": "Readiness probe has not completed",
                })
                checked_at = item.get("checked_at")
                if item.get("ready") and (checked_at is None or now - checked_at > self.max_staleness_seconds):
                    item["ready"] = False
                    item["error"] = "Readiness probe is stale"
                result[backend.backend_id] = item
            return result

    async def ready_backend_ids(self) -> set[str]:
        statuses = await self.snapshot()
        return {backend_id for backend_id, item in statuses.items() if item.get("ready")}

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self.interval_seconds)
            try:
                await self.refresh()
            except asyncio.CancelledError:
                raise
            except Exception:
                # A failed refresh is represented by the last snapshot aging out.
                continue
