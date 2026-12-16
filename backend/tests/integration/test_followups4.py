"""Follow-up batch tests: webhook safety (1), notification stream (8), streaming export (10)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

pytestmark = pytest.mark.integration


async def test_webhook_preferences_reject_unsafe_urls(client):
    for bad in [
        "http://hooks.example.com/x",
        "https://localhost/x",
        "https://10.0.0.5/x",
        "https://169.254.169.254/latest",
    ]:
        resp = await client.put(
            "/api/v1/notifications/preferences",
            json={"email": "admin@example.test", "email_enabled": False, "webhook_url": bad},
        )
        assert resp.status_code == 422, (bad, resp.text)
    ok = await client.put(
        "/api/v1/notifications/preferences",
        json={
            "email": "admin@example.test",
            "email_enabled": False,
            "webhook_url": "https://hooks.example.com/notify",
        },
    )
    assert ok.status_code == 200, ok.text
    await client.put(
        "/api/v1/notifications/preferences",
        json={"email": None, "email_enabled": True, "webhook_url": None},
    )


async def test_webhook_attempt_blocks_private_resolution(client, monkeypatch):
    from app.core import webhook_guard
    from app.notifications import delivery

    def fake_getaddrinfo(*args, **kwargs):
        return [(2, 1, 6, "", ("127.0.0.1", 443))]

    monkeypatch.setattr(webhook_guard.socket, "getaddrinfo", fake_getaddrinfo)
    ok, error = await delivery.attempt_webhook(
        url="https://hooks.example.com/notify", payload={"kind": "approval_waiting"}
    )
    assert ok is False
    assert error is not None and "private" in error


async def test_webhook_attempt_pins_ip_and_signs_payload(client, monkeypatch):
    import httpx

    from app.core import webhook_guard
    from app.core.config import get_settings
    from app.notifications import delivery

    captured: dict = {}

    class FakeResponse:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, *args, **kwargs):
            captured["client_kwargs"] = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, **kwargs):
            captured["url"] = url
            captured.update(kwargs)
            return FakeResponse()

    async def fake_resolve(url: str):
        return None, "93.184.216.34"

    monkeypatch.setattr(webhook_guard, "resolve_webhook_target", fake_resolve)
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    monkeypatch.setenv("NETCOMPLY_WEBHOOK_SIGNING_SECRET", "s3cret")
    get_settings.cache_clear()
    try:
        ok, error = await delivery.attempt_webhook(
            url="https://hooks.example.com/notify?x=1",
            payload={"kind": "approval_waiting", "title": "Hello"},
        )
        assert ok is True and error is None
        assert captured["url"] == "https://93.184.216.34/notify?x=1"
        assert captured["headers"]["Host"] == "hooks.example.com"
        assert captured["extensions"] == {"sni_hostname": "hooks.example.com"}
        assert captured["client_kwargs"]["follow_redirects"] is False
        body = captured["content"]
        headers = captured["headers"]
        assert webhook_guard.verify_signature(
            body,
            secret="s3cret",
            timestamp=headers["X-Netcomply-Timestamp"],
            signature=headers["X-Netcomply-Signature"],
        )
    finally:
        monkeypatch.delenv("NETCOMPLY_WEBHOOK_SIGNING_SECRET", raising=False)
        get_settings.cache_clear()


async def test_notification_stream_pushes_new_event(client):
    from app.api.v1.notifications import notification_event_stream
    from app.database.session import get_sessionmaker
    from app.models.notifications import Notification
    from app.models.rbac import User

    async with get_sessionmaker()() as session:
        admin = (await session.execute(select(User).where(User.username == "admin"))).scalar_one()
        session.add(
            Notification(
                id=uuid.uuid4(),
                user_id=admin.id,
                kind="approval_waiting",
                title="Stream test",
                body="live update",
                created_at=datetime.now(UTC) + timedelta(seconds=30),
            )
        )
        await session.commit()

    class FakeRequest:
        calls = 0

        async def is_disconnected(self) -> bool:
            self.calls += 1
            return self.calls > 1

    stream = notification_event_stream(FakeRequest(), admin.id)
    first = await anext(stream)
    assert first.startswith(": connected")
    event = await anext(stream)
    assert event.startswith("event: notification\ndata: ")
    data = json.loads(event.split("data: ", 1)[1].strip())
    assert data["title"] == "Stream test"
    assert data["kind"] == "approval_waiting"
    await stream.aclose()


async def test_ftd_device_create_accepts_firewall_https(client):
    resp = await client.post(
        "/api/v1/devices",
        json={
            "hostname": "HQ-FTD-01",
            "management_ip": "172.31.250.200",
            "vendor": "cisco",
            "platform": "ftd",
            "device_type": "firewall",
            "role": "firewall",
            "transport": {"type": "https", "port": 443},
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["vendor"] == "cisco"
    assert body["platform"] == "ftd"
    assert body["device_type"] == "firewall"


async def test_audit_export_streams_in_keyset_batches(client):
    from app.api.v1.audit import _event_batches
    from app.database.session import get_sessionmaker
    from app.models.audit import AuditEvent

    base = datetime.now(UTC) - timedelta(days=2)
    ids = [uuid.uuid4() for _ in range(5)]
    async with get_sessionmaker()() as session:
        for index, event_id in enumerate(ids):
            session.add(
                AuditEvent(
                    id=event_id,
                    event_type="test.export_batch",
                    metadata_json={},
                    created_at=base + timedelta(seconds=index),
                )
            )
        await session.commit()

    batches = [
        batch
        async for batch in _event_batches(
            [AuditEvent.event_type == "test.export_batch"], 10, batch_size=2
        )
    ]
    assert [len(batch) for batch in batches] == [2, 2, 1]
    flattened = [e.id for batch in batches for e in batch]
    assert flattened == list(reversed(ids))

    resp = await client.get(
        "/api/v1/audit-events/export",
        params={"format": "csv", "event_type": "test.export_batch", "limit": 3},
    )
    assert resp.status_code == 200, resp.text
    assert len(resp.text.strip().splitlines()) == 4
