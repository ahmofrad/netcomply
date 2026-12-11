"""Per-site write concurrency (TESTING.md §31).

A site shares uplinks and failure domains — concurrent write executions
against different devices in the same site serialize through a process-wide
semaphore registry. This bounds in-process execution (ADR-0007); a future
distributed runner would need a shared store, noted as a follow-up.
"""

from __future__ import annotations

import asyncio


class SiteLockRegistry:
    def __init__(self, max_per_site: int) -> None:
        self._max = max(1, max_per_site)
        self._semaphores: dict[str, asyncio.Semaphore] = {}

    def for_site(self, site: str | None) -> asyncio.Semaphore:
        # Callers pass a stable site identifier (site UUID string, or the
        # device's site_id). Legacy device.site string callers are handled
        # by execution/service.py passing site_id.
        key = (site or "").lower() or "__none__"
        sem = self._semaphores.get(key)
        if sem is None:
            sem = asyncio.Semaphore(self._max)
            self._semaphores[key] = sem
        return sem
