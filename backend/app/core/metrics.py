"""Small in-process metrics registry (Item 7).

The app uses no external monitoring infrastructure (AGENTS.md §6). This
module keeps process-local counters and gauges and renders them in the
Prometheus text format at ``GET /api/metrics``. Counters reset on restart.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterable

_lock = threading.Lock()
_counters: dict[str, float] = {}
_gauges: dict[str, float] = {}

_COUNTER_HELP = {
    "netcomply_stuck_tasks_failed_total": "Non-terminal tasks failed by the stuck-task sweep.",
    "netcomply_sweep_errors_total": "Errors raised during the stuck-task sweep loop.",
    "netcomply_login_failures_total": "Failed login attempts.",
    "netcomply_notification_delivery_failures_total": "Failed external notification deliveries.",
    "netcomply_email_deliveries_total": "Notification emails sent to the SMTP server.",
    "netcomply_webhook_deliveries_total": "Notification webhooks posted.",
    "netcomply_notification_deliveries_retried_total": "Notification deliveries queued for retry.",
    "netcomply_notification_deliveries_failed_total": "Deliveries that ran out of retries.",
    "netcomply_audit_events_purged_total": "Audit events removed by the retention job.",
}
_GAUGE_HELP = {
    "netcomply_worker_heartbeat_timestamp": "Unix time of the last completed stuck-task sweep.",
    "netcomply_sweep_last_success_timestamp": "Unix time of the last successful sweep.",
    "netcomply_worker_queue_depth": "Task runner queue items waiting to run.",
    "netcomply_tasks_stuck_total": "Tasks failed by the last stuck-task sweep.",
    "netcomply_notification_deliveries_pending": "Notification deliveries waiting in the queue.",
}


def inc(name: str, amount: float = 1.0) -> None:
    with _lock:
        _counters[name] = _counters.get(name, 0.0) + amount


def set_gauge(name: str, value: float) -> None:
    with _lock:
        _gauges[name] = value


def load_counters(values: dict[str, float]) -> None:
    """Replace counter values with values restored from storage."""
    with _lock:
        _counters.clear()
        _counters.update(values)


async def persist(session) -> int:
    """Upsert current counters into metric_snapshots (Item 10)."""
    from sqlalchemy import func
    from sqlalchemy.dialects.postgresql import insert

    from app.models.metrics import MetricSnapshot

    counters, _ = snapshot()
    if not counters:
        return 0
    rows = [{"name": name, "value": value} for name, value in counters.items()]
    stmt = insert(MetricSnapshot).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=[MetricSnapshot.name],
        set_={"value": stmt.excluded.value, "updated_at": func.now()},
    )
    await session.execute(stmt)
    await session.commit()
    return len(rows)


async def restore(session) -> int:
    """Load saved counters from metric_snapshots at startup (Item 10)."""
    from sqlalchemy import select

    from app.models.metrics import MetricSnapshot

    rows = (await session.execute(select(MetricSnapshot))).scalars().all()
    values = {row.name: float(row.value) for row in rows}
    load_counters(values)
    return len(values)


def snapshot() -> tuple[dict[str, float], dict[str, float]]:
    with _lock:
        return dict(_counters), dict(_gauges)


def reset() -> None:
    """Test helper: clear all values."""
    with _lock:
        _counters.clear()
        _gauges.clear()


def _lines(metric: str, help_text: str, kind: str, value: float) -> Iterable[str]:
    yield f"# HELP {metric} {help_text}"
    yield f"# TYPE {metric} {kind}"
    yield f"{metric} {value:g}"


def render_prometheus() -> str:
    counters, gauges = snapshot()
    out: list[str] = []
    for name, help_text in _COUNTER_HELP.items():
        out.extend(_lines(name, help_text, "counter", counters.get(name, 0.0)))
    for name, help_text in _GAUGE_HELP.items():
        out.extend(_lines(name, help_text, "gauge", gauges.get(name, 0.0)))
    # Unknown metric names still render so future counters are not dropped.
    for name, value in counters.items():
        if name not in _COUNTER_HELP:
            out.extend(_lines(name, name, "counter", value))
    for name, value in gauges.items():
        if name not in _GAUGE_HELP:
            out.extend(_lines(name, name, "gauge", value))
    return "\n".join(out) + "\n"


def now() -> float:
    return time.time()
