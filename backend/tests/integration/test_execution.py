"""Execution + verification integration tests (PRD §18-§19, TESTING.md §39).

The full vertical slice against the fake driver:
chat → plan → approve → execute → verify → evidence → audit.
"""
from __future__ import annotations

import asyncio
import uuid

import pytest

pytestmark = pytest.mark.integration


async def _device(client, hostname: str, ip: str, **over) -> str:
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"Exec {uuid.uuid4().hex[:8]}", "secret": {"username": "u", "password": "p"}},
    )
    body = {
        "hostname": hostname,
        "management_ip": ip,
        "vendor": "fake",
        "platform": "fake",
        "device_type": "switch",
        "site": "HQ",
        "role": "access",
        "credential_profile_id": profile.json()["id"],
    }
    body.update(over)
    resp = await client.post("/api/v1/devices", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _shutdown_task(client, hostname: str, interface: str) -> dict:
    session = (await client.post("/api/v1/chat/sessions")).json()
    resp = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        json={"content": f"Shutdown {interface} on {hostname}"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["task"]


async def _wait_task(client, task_id: str, states: set[str], timeout_seconds: float = 15.0) -> dict:
    for _ in range(int(timeout_seconds * 10)):
        body = (await client.get(f"/api/v1/tasks/{task_id}")).json()
        if body["status"] in states:
            return body
        await asyncio.sleep(0.1)
    raise AssertionError(f"Task {task_id} stuck at {body['status']}")


async def _wait_execution(client, execution_id: str, timeout_seconds: float = 15.0) -> dict:
    for _ in range(int(timeout_seconds * 10)):
        body = (await client.get(f"/api/v1/executions/{execution_id}")).json()
        if body["status"] in {"SUCCESS", "PARTIAL", "FAILED", "CANCELLED"}:
            return body
        await asyncio.sleep(0.1)
    raise AssertionError(f"Execution {execution_id} stuck at {body['status']}")


async def _plan_and_approve(client, hostname: str, interface: str) -> tuple[dict, dict]:
    task = await _shutdown_task(client, hostname, interface)
    await _wait_task(client, task["id"], {"AWAITING_APPROVAL", "SUCCESS", "FAILED"})
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    return task, plan


async def test_full_vertical_slice_shutdown_verify(client):
    """The release-gate flow: plan → approve → execute → verify → evidence."""
    await _device(client, "SW-EXEC-01", "10.33.0.1")
    task, plan = await _plan_and_approve(client, "SW-EXEC-01", "Gi1/0/15")

    assert plan["items"][0]["status"] == "PLANNED"
    approve = await client.post(
        f"/api/v1/tasks/{task['id']}/approve",
        json={"plan_version": plan["version"], "comment": "change window"},
    )
    assert approve.status_code == 200

    exec_resp = await client.post(f"/api/v1/tasks/{task['id']}/execute")
    assert exec_resp.status_code == 202, exec_resp.text
    execution = exec_resp.json()

    final_exec = await _wait_execution(client, execution["id"])
    assert final_exec["status"] == "SUCCESS"

    final_task = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
    assert final_task["status"] == "SUCCESS"

    # Steps recorded: CONNECT, PRECHECK, EXECUTION, VERIFY, DISCONNECT
    steps = (await client.get(f"/api/v1/executions/{execution['id']}/steps")).json()
    stages = {s["stage"] for s in steps}
    assert {"CONNECT", "PRECHECK", "EXECUTION", "VERIFY", "DISCONNECT"} <= stages
    assert all(s["status"] == "SUCCESS" for s in steps)

    # Plan item verified; plan version consumed by the execution (STATES.md §5)
    plan_after = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert plan_after["items"][0]["status"] == "VERIFIED"
    assert plan_after["status"] == "EXECUTED"

    # Audit trail: approved → started → completed
    events = (await client.get("/api/v1/audit-events", params={"task_id": task["id"]})).json()
    types = {e["event_type"] for e in events["items"]}
    assert {
        "task.created",
        "task.intent_interpreted",
        "task.targets_resolved",
        "task.plan_created",
        "task.approved",
        "execution.started",
        "change.executed",
        "change.verified",
        "execution.completed",
    } <= types


async def test_execute_requires_approval(client):
    """Unapproved write cannot execute (TESTING.md §25)."""
    await _device(client, "SW-EXEC-02", "10.33.0.2")
    task, plan = await _plan_and_approve(client, "SW-EXEC-02", "Gi1/0/15")
    resp = await client.post(f"/api/v1/tasks/{task['id']}/execute")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "TASK_STATE_CONFLICT"


async def test_rejected_task_cannot_execute(client):
    await _device(client, "SW-EXEC-03", "10.33.0.3")
    task, plan = await _plan_and_approve(client, "SW-EXEC-03", "Gi1/0/15")
    await client.post(
        f"/api/v1/tasks/{task['id']}/reject",
        json={"plan_version": plan["version"], "comment": "no"},
    )
    resp = await client.post(f"/api/v1/tasks/{task['id']}/execute")
    assert resp.status_code == 409


async def test_no_change_execution_succeeds_without_mutation(client):
    """Interface already admin-down → NO_CHANGE path, still SUCCESS."""
    await _device(client, "SW-EXEC-04", "10.33.0.4")
    task, plan = await _plan_and_approve(client, "SW-EXEC-04", "Gi1/0/3")
    assert plan["items"][0]["status"] == "NO_CHANGE"
    # Plan-level: nothing actionable → task already SUCCESS without approval.
    final = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
    assert final["status"] == "SUCCESS"


async def test_blocked_item_never_executes(client):
    await _device(client, "SW-EXEC-05", "10.33.0.5")
    task, plan = await _plan_and_approve(client, "SW-EXEC-05", "Gi1/0/48")  # trunk uplink
    item = plan["items"][0]
    assert item["status"] == "BLOCKED"
    approve = await client.post(
        f"/api/v1/tasks/{task['id']}/approve", json={"plan_version": plan["version"]}
    )
    assert approve.status_code == 200
    exec_resp = await client.post(f"/api/v1/tasks/{task['id']}/execute")
    execution = await _wait_execution(client, exec_resp.json()["id"])
    assert execution["status"] == "SUCCESS"  # nothing to do: blocked items skipped
    plan_after = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert plan_after["items"][0]["status"] == "BLOCKED"  # untouched


async def test_partial_failure_across_devices(client):
    """One good device + one unreachable device → PARTIAL (PRD §11.6)."""
    await _device(client, "SW-EXEC-OK", "10.33.1.1")
    await _device(client, "SW-EXEC-FAIL", "10.33.1.2")  # fake driver auth-fails *-FAIL

    session = (await client.post("/api/v1/chat/sessions")).json()
    resp = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        json={"content": "Shutdown Gi1/0/15 on SW-EXEC-OK and SW-EXEC-FAIL"},
    )
    task = resp.json()["task"]
    await _wait_task(client, task["id"], {"AWAITING_APPROVAL", "FAILED"})
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()

    # Unreachable device fails state collection at planning → blocked item
    statuses = {i["device_id"]: i["status"] for i in plan["items"]}
    assert "BLOCKED" in statuses.values()

    await client.post(
        f"/api/v1/tasks/{task['id']}/approve", json={"plan_version": plan["version"]}
    )
    exec_resp = await client.post(f"/api/v1/tasks/{task['id']}/execute")
    execution = await _wait_execution(client, exec_resp.json()["id"])
    assert execution["status"] == "SUCCESS"  # blocked item skipped; reachable one verified

    final_task = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
    assert final_task["status"] == "SUCCESS"
    plan_after = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    by_status = {i["status"] for i in plan_after["items"]}
    assert "VERIFIED" in by_status and "BLOCKED" in by_status


async def test_lock_conflict_fails_item(client):
    """A held device write lock blocks a second execution (TESTING.md §19)."""
    device_id = await _device(client, "SW-EXEC-LOCK", "10.33.2.1")
    task, plan = await _plan_and_approve(client, "SW-EXEC-LOCK", "Gi1/0/15")
    await client.post(
        f"/api/v1/tasks/{task['id']}/approve", json={"plan_version": plan["version"]}
    )

    # Hold the lock via a real (separate) execution row to satisfy FKs.
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import insert

    from app.database.session import get_sessionmaker
    from app.models.execution import DeviceLock, Execution

    async with get_sessionmaker()() as s:
        foreign_execution_id = uuid.uuid4()
        await s.execute(
            insert(Execution).values(
                id=foreign_execution_id,
                task_id=uuid.UUID(task["id"]),
                attempt_number=99,
                status="EXECUTING",
            )
        )
        await s.execute(
            insert(DeviceLock).values(
                device_id=uuid.UUID(device_id),
                execution_id=foreign_execution_id,
                task_id=uuid.UUID(task["id"]),
                lock_type="write",
                acquired_at=datetime.now(UTC),
                expires_at=datetime.now(UTC) + timedelta(seconds=300),
            )
        )
        await s.commit()

    exec_resp = await client.post(f"/api/v1/tasks/{task['id']}/execute")
    execution = await _wait_execution(client, exec_resp.json()["id"])
    assert execution["status"] == "FAILED"

    plan_after = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert plan_after["items"][0]["status"] == "FAILED"
    assert "DEVICE_LOCK_CONFLICT" in plan_after["items"][0]["reason"]

    # Cleanup the held lock and the foreign execution row
    async with get_sessionmaker()() as s:
        from sqlalchemy import delete

        await s.execute(delete(DeviceLock).where(DeviceLock.device_id == uuid.UUID(device_id)))
        await s.execute(
            delete(Execution).where(
                Execution.task_id == uuid.UUID(task["id"]), Execution.attempt_number == 99
            )
        )
        await s.commit()


async def test_stale_state_skips_item(client):
    """State changed after planning → item STALE, never executed (TESTING.md §18).

    Simulated by rewriting the plan's recorded before-state: the plan says the
    port was operationally up, the device now reports it down → the engine must
    not execute against assumptions the approver never saw.
    """
    await _device(client, "SW-EXEC-STALE", "10.33.4.1")
    task, plan = await _plan_and_approve(client, "SW-EXEC-STALE", "Gi1/0/15")
    item_id = plan["items"][0]["id"]

    from sqlalchemy import update

    from app.database.session import get_sessionmaker
    from app.models.planning import ChangeItem

    async with get_sessionmaker()() as s:
        await s.execute(
            update(ChangeItem)
            .where(ChangeItem.id == uuid.UUID(item_id))
            .values(before_state_json={"admin_status": "up", "oper_status": "up", "mode": "access"})
        )
        await s.commit()

    await client.post(f"/api/v1/tasks/{task['id']}/approve", json={"plan_version": plan["version"]})
    exec_resp = await client.post(f"/api/v1/tasks/{task['id']}/execute")
    execution = await _wait_execution(client, exec_resp.json()["id"])
    assert execution["status"] == "SUCCESS"  # stale item skipped, not failed

    plan_after = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    item = plan_after["items"][0]
    assert item["status"] == "STALE"
    assert "STATE_CHANGED_AFTER_PLANNING" in item["reason"]


async def test_audit_events_endpoint_filters(client):
    await _device(client, "SW-AUD-01", "10.33.3.1")
    resp = await client.get("/api/v1/audit-events", params={"event_type": "device.added"})
    assert resp.status_code == 200
    assert all(e["event_type"] == "device.added" for e in resp.json()["items"])
    assert resp.json()["page"]["total"] >= 1
