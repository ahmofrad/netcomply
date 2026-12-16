"""Unit tests for delivery helpers and the metrics registry (Items 3 and 7)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from app.core import metrics
from app.models.rbac import User
from app.notifications import delivery


class _FakeSMTP:
    sent: list[object] = []
    fail = False

    def __init__(self, host, port, timeout=None):
        self.host = host
        self.port = port

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self):
        return None

    def login(self, user, password):
        return None

    def send_message(self, message):
        if _FakeSMTP.fail:
            raise OSError("smtp down")
        _FakeSMTP.sent.append(message)


def _fake_settings(**over):
    base = dict(
        smtp_host="",
        smtp_port=587,
        smtp_username="",
        smtp_password="",
        smtp_from="netcomply@test",
        smtp_starttls=False,
        smtp_timeout_seconds=5,
        approval_webhook_url="",
    )
    base.update(over)
    return SimpleNamespace(**base)


def test_metrics_registry_renders_prometheus_text():
    metrics.reset()
    metrics.inc("netcomply_login_failures_total")
    metrics.inc("netcomply_login_failures_total")
    metrics.set_gauge("netcomply_worker_queue_depth", 3)
    text = metrics.render_prometheus()
    assert "# TYPE netcomply_login_failures_total counter" in text
    assert "netcomply_login_failures_total 2" in text
    assert "netcomply_worker_queue_depth 3" in text
    metrics.reset()


async def test_send_email_is_off_without_smtp_host(monkeypatch):
    monkeypatch.setattr(delivery, "get_settings", lambda: _fake_settings())
    assert await delivery.send_email(to="a@b.test", subject="s", body="b") is False


async def test_send_email_uses_smtp_and_counts_success(monkeypatch):
    metrics.reset()
    _FakeSMTP.sent = []
    _FakeSMTP.fail = False
    monkeypatch.setattr(delivery, "get_settings", lambda: _fake_settings(smtp_host="smtp.test"))
    monkeypatch.setattr(delivery.smtplib, "SMTP", _FakeSMTP)
    ok = await delivery.send_email(to="approver@test", subject="Approval needed", body="hi")
    assert ok is True
    assert len(_FakeSMTP.sent) == 1
    assert _FakeSMTP.sent[0]["To"] == "approver@test"
    assert metrics.snapshot()[0]["netcomply_email_deliveries_total"] == 1


async def test_send_email_failure_counts_metric(monkeypatch):
    metrics.reset()
    _FakeSMTP.fail = True
    monkeypatch.setattr(delivery, "get_settings", lambda: _fake_settings(smtp_host="smtp.test"))
    monkeypatch.setattr(delivery.smtplib, "SMTP", _FakeSMTP)
    ok = await delivery.send_email(to="approver@test", subject="x", body="y")
    assert ok is False
    assert metrics.snapshot()[0]["netcomply_notification_delivery_failures_total"] == 1
    _FakeSMTP.fail = False


def test_deliveries_for_builds_email_and_webhook_payloads(monkeypatch):
    monkeypatch.setattr(delivery, "get_settings", lambda: _fake_settings(smtp_host="smtp.test"))
    allowed = User(
        id=uuid.uuid4(),
        username="approver",
        display_name="",
        email="approver@test",
        notify_email=True,
        notify_webhook_url="https://hooks.test/approver",
    )
    muted = User(
        id=uuid.uuid4(),
        username="muted",
        display_name="",
        email="muted@test",
        notify_email=False,
        notify_webhook_url=None,
    )
    task_id = uuid.uuid4()
    payloads = delivery.deliveries_for(
        kind="approval_waiting",
        title="Approval needed",
        body="Shutdown Gi1/0/1",
        task_id=task_id,
        targets=[(allowed, allowed.notify_webhook_url or ""), (muted, "")],
    )
    channels = sorted(p.channel for p in payloads)
    assert channels == ["email", "webhook"]
    webhook = next(p for p in payloads if p.channel == "webhook")
    assert webhook.destination == "https://hooks.test/approver"
    assert webhook.payload["task_id"] == str(task_id)


def test_email_enabled_flag(monkeypatch):
    monkeypatch.setattr(delivery, "get_settings", lambda: _fake_settings())
    assert delivery.email_enabled() is False
    monkeypatch.setattr(delivery, "get_settings", lambda: _fake_settings(smtp_host="smtp.test"))
    assert delivery.email_enabled() is True


async def test_webhook_failure_counts_metric(monkeypatch):
    metrics.reset()

    class _BoomClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            raise OSError("no route")

        async def __aexit__(self, *exc):
            return False

    import httpx

    from app.core import webhook_guard

    async def _fake_resolve(url: str):
        return None, "93.184.216.34"

    monkeypatch.setattr(webhook_guard, "resolve_webhook_target", _fake_resolve)
    monkeypatch.setattr(httpx, "AsyncClient", _BoomClient)
    ok = await delivery.send_webhook(url="https://hooks.test/x", payload={"a": 1})
    assert ok is False
    assert metrics.snapshot()[0]["netcomply_notification_delivery_failures_total"] == 1
