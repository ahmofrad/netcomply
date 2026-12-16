"""Second follow-up batch tests (Items 3, 4, 7, 11)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from tests.integration.test_execution import (
    _device,
    _shutdown_task,
    _wait_execution,
    _wait_task,
)

pytestmark = pytest.mark.integration


# --- Item 7: metrics endpoint --------------------------------------------------


async def test_metrics_endpoint_returns_prometheus_text(client):
    resp = await client.get("/api/metrics")
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/plain")
    assert "netcomply_login_failures_total" in resp.text
    assert "netcomply_worker_heartbeat_timestamp" in resp.text


async def test_health_includes_worker_snapshot(client):
    resp = await client.get("/api/health")
    assert resp.status_code == 200
    worker = resp.json()["worker"]
    assert worker["started"] is True
    assert worker["worker_count"] >= 1


# --- Item 3: notification preferences ------------------------------------------


async def test_notification_preferences_round_trip(client):
    initial = await client.get("/api/v1/notifications/preferences")
    assert initial.status_code == 200, initial.text
    resp = await client.put(
        "/api/v1/notifications/preferences",
        json={
            "email": "approver@example.test",
            "email_enabled": True,
            "webhook_url": "https://hooks.example.test/notify",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["email"] == "approver@example.test"
    assert body["webhook_url"] == "https://hooks.example.test/notify"
    again = await client.get("/api/v1/notifications/preferences")
    assert again.json()["email_enabled"] is True

    bad_email = await client.put(
        "/api/v1/notifications/preferences",
        json={"email": "not-an-email", "email_enabled": True, "webhook_url": None},
    )
    assert bad_email.status_code == 422
    bad_url = await client.put(
        "/api/v1/notifications/preferences",
        json={"email": None, "email_enabled": False, "webhook_url": "ftp://nope"},
    )
    assert bad_url.status_code == 422


# --- Item 11: approval delegation ----------------------------------------------


async def _login(client, username: str, password: str) -> str:
    resp = await client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


async def test_delegate_can_approve_during_window_and_is_recorded(client):
    admin_token = client.headers["Authorization"]
    username = f"delegate-{uuid.uuid4().hex[:6]}"
    created = await client.post(
        "/api/v1/users",
        json={"username": username, "password": "passw0rd!23", "roles": ["viewer"]},
    )
    assert created.status_code == 201, created.text

    now = datetime.now(UTC)
    deleg = await client.post(
        "/api/v1/approvals/delegations",
        json={
            "delegate_username": username,
            "starts_at": (now - timedelta(minutes=1)).isoformat(),
            "ends_at": (now + timedelta(hours=1)).isoformat(),
        },
    )
    assert deleg.status_code == 201, deleg.text
    delegation_id = deleg.json()["id"]
    listed = await client.get("/api/v1/approvals/delegations")
    assert any(d["id"] == delegation_id for d in listed.json())

    hostname = f"SW-DEL-{uuid.uuid4().hex[:6]}"
    await _device(client, hostname, "10.72.0.1")
    task = await _shutdown_task(client, hostname, "Gi1/0/15")
    waited = await _wait_task(client, task["id"], {"AWAITING_APPROVAL", "SUCCESS"})
    if waited["status"] != "AWAITING_APPROVAL":
        pytest.skip("fake device needed no change; no approval wait occurred")
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()

    try:
        delegate_token = await _login(client, username, "passw0rd!23")
        client.headers["Authorization"] = f"Bearer {delegate_token}"
        approve = await client.post(
            f"/api/v1/tasks/{task['id']}/approve",
            json={"plan_version": plan["version"], "comment": "covering"},
        )
        assert approve.status_code == 200, approve.text
        approver_me = (await client.get("/api/v1/auth/me")).json()
        assert approve.json()["delegated_from_user_id"] not in (None, approver_me["id"])

        # After the delegation is revoked, the same viewer cannot approve.
        client.headers["Authorization"] = admin_token
        revoked = await client.delete(f"/api/v1/approvals/delegations/{delegation_id}")
        assert revoked.status_code == 204, revoked.text

        other = await _shutdown_task(client, hostname, "Gi1/0/16")
        waited_other = await _wait_task(client, other["id"], {"AWAITING_APPROVAL", "SUCCESS"})
        if waited_other["status"] == "AWAITING_APPROVAL":
            other_plan = (await client.get(f"/api/v1/tasks/{other['id']}/plan")).json()
            client.headers["Authorization"] = f"Bearer {delegate_token}"
            denied = await client.post(
                f"/api/v1/tasks/{other['id']}/approve",
                json={"plan_version": other_plan["version"]},
            )
            assert denied.status_code == 403
    finally:
        client.headers["Authorization"] = admin_token


async def test_delegation_validation(client):
    me = (await client.get("/api/v1/auth/me")).json()
    self_deleg = await client.post(
        "/api/v1/approvals/delegations",
        json={
            "delegate_username": me["username"],
            "ends_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        },
    )
    assert self_deleg.status_code == 422
    missing = await client.post(
        "/api/v1/approvals/delegations",
        json={
            "delegate_username": f"ghost-{uuid.uuid4().hex[:6]}",
            "ends_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        },
    )
    assert missing.status_code == 404
    backwards = await client.post(
        "/api/v1/approvals/delegations",
        json={
            "delegate_username": me["username"],
            "starts_at": (datetime.now(UTC) + timedelta(hours=2)).isoformat(),
            "ends_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        },
    )
    assert backwards.status_code == 422


# --- Item 4: rollback flow -----------------------------------------------------


async def test_rollback_creates_inverse_task_with_id(client):
    hostname = f"SW-RB-{uuid.uuid4().hex[:6]}"
    await _device(client, hostname, "10.72.0.2")
    task = await _shutdown_task(client, hostname, "Gi1/0/15")
    waited = await _wait_task(client, task["id"], {"AWAITING_APPROVAL", "SUCCESS"})
    if waited["status"] != "AWAITING_APPROVAL":
        pytest.skip("fake device needed no change; nothing to roll back")
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert (
        await client.post(
            f"/api/v1/tasks/{task['id']}/approve", json={"plan_version": plan["version"]}
        )
    ).status_code == 200
    exec_resp = await client.post(f"/api/v1/tasks/{task['id']}/execute")
    assert exec_resp.status_code == 202, exec_resp.text
    execution = await _wait_execution(client, exec_resp.json()["id"])
    assert execution["status"] == "SUCCESS"

    rollback = await client.post(f"/api/v1/tasks/{task['id']}/rollback")
    assert rollback.status_code == 201, rollback.text
    body = rollback.json()
    assert body["id"] == body["task_id"]
    assert body["rollback_of"] == task["id"]
    # The rollback task goes through the normal plan → approve → execute path.
    rb_task = await _wait_task(client, body["id"], {"AWAITING_APPROVAL", "SUCCESS", "FAILED"})
    rb_plan = (await client.get(f"/api/v1/tasks/{body['id']}/plan")).json()
    assert rb_plan["items"][0]["capability"] == "interface.no_shutdown"
    if rb_task["status"] == "AWAITING_APPROVAL":
        approve = await client.post(
            f"/api/v1/tasks/{body['id']}/approve", json={"plan_version": rb_plan["version"]}
        )
        assert approve.status_code == 200
        rb_exec = await client.post(f"/api/v1/tasks/{body['id']}/execute")
        assert rb_exec.status_code == 202
        final = await _wait_execution(client, rb_exec.json()["id"])
        assert final["status"] == "SUCCESS"
        await asyncio.sleep(0.1)
        final_task = await _wait_task(client, body["id"], {"SUCCESS"})
        assert final_task["status"] == "SUCCESS"
