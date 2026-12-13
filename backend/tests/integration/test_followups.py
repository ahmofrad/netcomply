"""Follow-up batch tests: task/chat dedup, fake-driver expiry + verify,
expired-plan replan, notifications, chat search (Items 1, 2, 4, 5, 11).
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from tests.integration.test_execution import _device, _shutdown_task, _wait_execution, _wait_task

pytestmark = pytest.mark.integration


async def _seed_admin_notifications(client) -> None:
    """Ensure at least one approver exists (admin seeded by conftest)."""
    resp = await client.get("/api/v1/auth/me")
    assert resp.status_code == 200, resp.text


# --- Item 1: task + chat dedup -------------------------------------------------


async def test_task_create_idempotency_replay(client):
    device_id = await _device(client, f"SW-IDT-{uuid.uuid4().hex[:6]}", "10.71.0.1")
    body = {
        "type": "OBSERVE",
        "targets": {"device_ids": [device_id]},
        "actions": [{"capability": "device.get_facts", "parameters": {}}],
    }
    key = uuid.uuid4().hex
    first = await client.post("/api/v1/tasks", json=body, headers={"Idempotency-Key": key})
    assert first.status_code == 201, first.text
    replay = await client.post("/api/v1/tasks", json=body, headers={"Idempotency-Key": key})
    assert replay.status_code == 201
    assert replay.json()["id"] == first.json()["id"]

    conflict_body = dict(body, type="CHANGE")
    conflict = await client.post(
        "/api/v1/tasks", json=conflict_body, headers={"Idempotency-Key": key}
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


async def test_chat_message_idempotency_replay(client):
    hostname = f"SW-IDC-{uuid.uuid4().hex[:6]}"
    await _device(client, hostname, "10.71.0.2")
    session = (await client.post("/api/v1/chat/sessions")).json()
    body = {"content": f"Show facts on {hostname}"}
    key = uuid.uuid4().hex
    first = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        json=body,
        headers={"Idempotency-Key": key},
    )
    assert first.status_code == 201, first.text
    replay = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        json=body,
        headers={"Idempotency-Key": key},
    )
    assert replay.status_code == 201
    assert replay.json()["task"]["id"] == first.json()["task"]["id"]


# --- Item 2: fake-driver expiry fields + full slice ---------------------------


async def test_fake_driver_approve_execute_verify_with_expiry(client):
    hostname = f"SW-EXP-{uuid.uuid4().hex[:6]}"
    iface = "Gi1/0/20"
    await _device(client, hostname, "10.71.0.3")
    task = await _shutdown_task(client, hostname, iface)
    waited = await _wait_task(client, task["id"], {"AWAITING_APPROVAL", "SUCCESS"})
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    if waited["status"] == "SUCCESS":
        # Fake device reported no change needed (interface already down).
        assert plan["items"][0]["status"] in ("NO_CHANGE", "VERIFIED")
        return
    expires_at = datetime.fromisoformat(plan["expires_at"])
    now = datetime.now(UTC)
    # Default TTL is 30 minutes; allow a generous window for slow CI.
    assert timedelta(minutes=20) < (expires_at - now) <= timedelta(minutes=31)

    approve = await client.post(
        f"/api/v1/tasks/{task['id']}/approve", json={"plan_version": plan["version"]}
    )
    assert approve.status_code == 200, approve.text
    exec_resp = await client.post(f"/api/v1/tasks/{task['id']}/execute")
    assert exec_resp.status_code in (200, 201, 202), exec_resp.text
    execution = await _wait_execution(client, exec_resp.json()["id"])
    assert execution["status"] == "SUCCESS"
    final_task = await _wait_task(client, task["id"], {"SUCCESS"})
    assert final_task["status"] == "SUCCESS"
    refreshed_plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert all(i["status"] in ("VERIFIED", "NO_CHANGE") for i in refreshed_plan["items"])


# --- Item 4: expired-plan replan ----------------------------------------------


async def test_expired_plan_replan_creates_fresh_task(client):
    hostname = f"SW-RPL-{uuid.uuid4().hex[:6]}"
    await _device(client, hostname, "10.71.0.4")
    task = await _shutdown_task(client, hostname, "Gi1/0/21")
    await _wait_task(client, task["id"], {"AWAITING_APPROVAL"})

    # Force expiry in the DB. Imported here so collection does not need app settings.
    from app.database.session import get_sessionmaker
    from app.models.planning import ChangePlan

    async with get_sessionmaker()() as session:
        plan = (
            await session.execute(
                select(ChangePlan).where(ChangePlan.task_id == uuid.UUID(task["id"]))
            )
        ).scalar_one()
        plan.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        await session.commit()

    resp = await client.post(f"/api/v1/tasks/{task['id']}/replan")
    assert resp.status_code == 201, resp.text
    new_id = resp.json()["id"]
    assert new_id != task["id"]
    await _wait_task(client, new_id, {"AWAITING_APPROVAL", "SUCCESS", "FAILED"})
    new_plan = (await client.get(f"/api/v1/tasks/{new_id}/plan")).json()
    expires_at = datetime.fromisoformat(new_plan["expires_at"])
    assert expires_at > datetime.now(UTC) + timedelta(minutes=10)


# --- Item 5: notifications ------------------------------------------------------


async def test_notification_created_on_approval_waiting(client):
    await _seed_admin_notifications(client)
    hostname = f"SW-NTF-{uuid.uuid4().hex[:6]}"
    await _device(client, hostname, "10.71.0.5")
    task = await _shutdown_task(client, hostname, "Gi1/0/22")
    waited = await _wait_task(client, task["id"], {"AWAITING_APPROVAL", "SUCCESS"})
    if waited["status"] != "AWAITING_APPROVAL":
        pytest.skip("fake device needed no change; no approval wait occurred")
    # Runner commits the notification with the planning transaction.
    for _ in range(50):
        resp = await client.get("/api/v1/notifications?limit=50")
        assert resp.status_code == 200, resp.text
        items = resp.json()["items"]
        if any(i["task_id"] == task["id"] and i["kind"] == "approval_waiting" for i in items):
            break
        await asyncio.sleep(0.2)
    else:
        raise AssertionError("No approval_waiting notification created")


# --- Item 11: chat message search ----------------------------------------------


async def test_chat_search_finds_message_content(client):
    hostname = f"SW-SCH-{uuid.uuid4().hex[:6]}"
    await _device(client, hostname, "10.71.0.6")
    session = (await client.post("/api/v1/chat/sessions")).json()
    token = f"zebra-{uuid.uuid4().hex[:8]}"
    resp = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        json={"content": f"Check facts on {hostname} ref {token}"},
    )
    assert resp.status_code == 201, resp.text
    search = await client.get(f"/api/v1/chat/search?q={token}")
    assert search.status_code == 200, search.text
    hits = search.json()["items"]
    assert any(session["id"] == h["session_id"] for h in hits)
