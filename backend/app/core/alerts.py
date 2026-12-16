"""Simple burst and streak alerts for security and worker events (Item 9).

Alerts are log records at error level with a clear event name and counts.
They use in-process state only; the metrics registry keeps the totals.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from typing import Any

from app.core.logging import get_logger

log = get_logger(__name__)

_lock = threading.Lock()
_windows: dict[str, deque[float]] = defaultdict(deque)
_streaks: dict[str, int] = defaultdict(int)


def reset() -> None:
    """Test helper: clear all alert state."""
    with _lock:
        _windows.clear()
        _streaks.clear()


def record_burst(
    name: str,
    *,
    threshold: int,
    window_seconds: int,
    event: str,
    extra: dict[str, Any] | None = None,
) -> bool:
    """Record one event in a sliding window. Log when count hits a multiple of
    the threshold. Returns True when an alert was logged."""
    if threshold <= 0:
        return False
    now = time.time()
    with _lock:
        window = _windows[name]
        window.append(now)
        cutoff = now - max(1, window_seconds)
        while window and window[0] < cutoff:
            window.popleft()
        count = len(window)
    if count >= threshold and count % threshold == 0:
        log.error(
            event,
            count=count,
            threshold=threshold,
            window_seconds=window_seconds,
            hint="Repeated events reached the alert threshold. Check the audit log and metrics.",
            **(extra or {}),
        )
        return True
    return False


def record_streak(
    name: str,
    *,
    threshold: int,
    event: str,
    extra: dict[str, Any] | None = None,
) -> bool:
    """Record a consecutive failure. Log when the streak hits a multiple of
    the threshold. Returns True when an alert was logged."""
    if threshold <= 0:
        return False
    with _lock:
        _streaks[name] += 1
        streak = _streaks[name]
    if streak >= threshold and streak % threshold == 0:
        log.error(
            event,
            consecutive=streak,
            threshold=threshold,
            hint="A background worker keeps failing. Check the worker logs.",
            **(extra or {}),
        )
        return True
    return False


def clear_streak(name: str) -> None:
    with _lock:
        _streaks[name] = 0
