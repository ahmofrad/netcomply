"""Third follow-up batch tests: delivery retries, audit export/retention,
persisted metrics (Items 5, 6, 10)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

pytestmark = pytest.mark.integration


# --- Item 5: delivery retry queue ---------------------------------------------


async def test_delivery_retries_then_succeeds(client, monkeypatch):
    from app.database.session import get_sessionmaker
    from app.models.notifications import NotificationDelivery
    from app.notifications import delivery

    calls: list[str] = []

    async def flaky(**kwargs):
        calls.append(kwargs["to"])
        if len(calls) < 2:
            return False, "temporary smtp failure"
        return True, None

    monkeypatch.setattr(delivery, "attempt_email", flaky)
    async with get_sessionmaker()() as session:
        queued = delivery.enqueue(
            session,
            [
                delivery.Delivery(
                    channel="email",
                    destination="approver@example.test",
                    payload={"subject": "Approval needed", "body": "Check the plan"},
                )
            ],
        )
        assert queued == 1
        await session.commit()

        first = await delivery.process_due(session)
        assert first["processed"] == 1
        assert first["retried"] == 1
        row = (
            await session.execute(
                select(NotificationDelivery).where(
                    NotificationDelivery.destination == "approver@example.test"
                )
            )
        ).scalar_one()
        assert row.status == "PENDING"
        assert row.attempts == 1
        assert row.last_error == "temporary smtp failure"
        assert row.next_attempt_at > datetime.now(UTC)

        # Force the retry time to now and run again: this attempt succeeds.
        row.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        await session.commit()
        second = await delivery.process_due(session)
        assert second["sent"] == 1
        await session.refresh(row)
        assert row.status == "SENT"
        assert row.attempts == 2
        assert row.sent_at is not None


async def test_delivery_marks_failed_after_max_attempts(client, monkeypatch):
    from app.database.session import get_sessionmaker
    from app.models.notifications import NotificationDelivery
    from app.notifications import delivery

    async def always_fail(**kwargs):
        return False, "still down"

    monkeypatch.setattr(delivery, "attempt_webhook", always_fail)
    async with get_sessionmaker()() as session:
        delivery.enqueue(
            session,
            [
                delivery.Delivery(
                    channel="webhook",
                    destination="https://hooks.example.test/fail",
                    payload={"kind": "approval_waiting"},
                )
            ],
        )
        await session.commit()
        row = (
            await session.execute(
                select(NotificationDelivery).where(
                    NotificationDelivery.destination == "https://hooks.example.test/fail"
                )
            )
        ).scalar_one()
        row.max_attempts = 2
        row.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        await session.commit()

        await delivery.process_due(session)
        await session.refresh(row)
        assert row.attempts == 1 and row.status == "PENDING"
        row.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        await session.commit()
        result = await delivery.process_due(session)
        await session.refresh(row)
        assert result["failed"] == 1
        assert row.status == "FAILED"
        assert row.attempts == 2


# --- Item 6: audit export and retention ---------------------------------------


async def test_audit_export_csv_and_pdf(client):
    csv_resp = await client.get("/api/v1/audit-events/export", params={"format": "csv"})
    assert csv_resp.status_code == 200, csv_resp.text
    assert csv_resp.headers["content-type"].startswith("text/csv")
    assert "attachment" in csv_resp.headers["content-disposition"]
    assert csv_resp.text.splitlines()[0].startswith("id,created_at,event_type")

    pdf_resp = await client.get("/api/v1/audit-events/export", params={"format": "pdf"})
    assert pdf_resp.status_code == 200, pdf_resp.text
    assert pdf_resp.headers["content-type"] == "application/pdf"
    assert pdf_resp.content.startswith(b"%PDF-1.4")
    assert pdf_resp.content.rstrip().endswith(b"%%EOF")


async def test_audit_export_rejects_bad_date(client):
    resp = await client.get(
        "/api/v1/audit-events/export",
        params={"format": "csv", "from": "not-a-date"},
    )
    assert resp.status_code == 422


async def test_audit_retention_purges_only_old_events(client, monkeypatch):
    from app.audit.retention import purge_expired_audit_events
    from app.core.config import get_settings
    from app.database.session import get_sessionmaker
    from app.models.audit import AuditEvent

    old_id = uuid.uuid4()
    new_id = uuid.uuid4()
    async with get_sessionmaker()() as session:
        session.add_all(
            [
                AuditEvent(
                    id=old_id,
                    event_type="task.created",
                    metadata_json={},
                    created_at=datetime.now(UTC) - timedelta(days=500),
                ),
                AuditEvent(
                    id=new_id,
                    event_type="task.created",
                    metadata_json={},
                    created_at=datetime.now(UTC) - timedelta(days=1),
                ),
            ]
        )
        await session.commit()

    monkeypatch.setenv("NETCOMPLY_AUDIT_RETENTION_DAYS", "30")
    get_settings.cache_clear()
    try:
        async with get_sessionmaker()() as session:
            removed = await purge_expired_audit_events(session)
            assert removed >= 1
            remaining = (
                (
                    await session.execute(
                        select(AuditEvent.id).where(AuditEvent.id.in_([old_id, new_id]))
                    )
                )
                .scalars()
                .all()
            )
            assert old_id not in remaining
            assert new_id in remaining
    finally:
        monkeypatch.delenv("NETCOMPLY_AUDIT_RETENTION_DAYS", raising=False)
        get_settings.cache_clear()


# --- Item 10: persisted metric counters ---------------------------------------


async def test_metrics_persist_and_restore_across_restart(client):
    from app.core import metrics
    from app.database.session import get_sessionmaker
    from app.execution.runner import get_runner

    metrics.inc("netcomply_login_failures_total", 4)
    await get_runner().persist_metrics()

    # Simulate a fresh process: wipe memory, then restore from the database.
    before = metrics.snapshot()[0]["netcomply_login_failures_total"]
    metrics.reset()
    assert metrics.snapshot()[0].get("netcomply_login_failures_total") is None
    async with get_sessionmaker()() as session:
        restored = await metrics.restore(session)
    assert restored >= 1
    assert metrics.snapshot()[0]["netcomply_login_failures_total"] == before
