"""Unit tests for alerts, audit export formatting, and metric restore (Items 6, 9, 10)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

from app.audit.export import CSV_COLUMNS, export_csv, export_pdf
from app.core import alerts


def _event(event_type: str = "task.approved", metadata: dict | None = None):
    return SimpleNamespace(
        id=uuid.uuid4(),
        event_type=event_type,
        actor_user_id=None,
        task_id=uuid.uuid4(),
        execution_id=None,
        device_id=None,
        request_id="req-1",
        source_ip=None,
        metadata_json=metadata or {"comment": "ok"},
        created_at=datetime(2026, 12, 16, 10, 0, tzinfo=UTC),
    )


def test_burst_alert_logs_at_threshold_multiples():
    alerts.reset()
    logged = [
        alerts.record_burst(
            "login_failures", threshold=3, window_seconds=60, event="alert_login_failure_burst"
        )
        for _ in range(6)
    ]
    assert logged == [False, False, True, False, False, True]
    alerts.reset()


def test_burst_alert_window_expires_old_events():
    alerts.reset()
    assert not alerts.record_burst("x", threshold=2, window_seconds=0, event="alert_x")
    assert alerts.record_burst("x", threshold=2, window_seconds=0, event="alert_x")
    alerts.reset()


def test_streak_alert_counts_consecutive_failures():
    alerts.reset()
    logged = [
        alerts.record_streak("stuck_sweep", threshold=2, event="alert_sweep_errors")
        for _ in range(5)
    ]
    assert logged == [False, True, False, True, False]
    alerts.clear_streak("stuck_sweep")
    assert not alerts.record_streak("stuck_sweep", threshold=2, event="alert_sweep_errors")
    alerts.reset()


def test_csv_export_has_header_and_redacts_metadata():
    body = export_csv([_event(metadata={"password": "secret-value", "ok": True})]).decode("utf-8")
    lines = body.splitlines()
    assert lines[0].split(",") == CSV_COLUMNS
    assert len(lines) == 2
    assert "task.approved" in body
    assert "secret-value" not in body
    assert "[REDACTED]" in body


def test_pdf_export_is_a_valid_pdf_document():
    body = export_pdf([_event(), _event("task.rejected")])
    assert body.startswith(b"%PDF-1.4")
    assert body.rstrip().endswith(b"%%EOF")
    assert b"/Type /Catalog" in body
    assert b"/Type /Font" in body
    assert b"task.approved" in body
    assert b"startxref" in body
