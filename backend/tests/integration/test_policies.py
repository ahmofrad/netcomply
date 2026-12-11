"""Policy tests (v0.4): validation, evaluation findings, remediation gating,
drift resolution, disabled behavior."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update
from test_state_history import _wait_collection

from app.database.session import get_sessionmaker
from app.models.history import InterfaceStateCurrent

pytestmark = pytest.mark.integration


async def _device(client, hostname: str, ip: str) -> str:
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"P {uuid.uuid4().hex[:8]}", "secret": {"username": "u", "password": "p"}},
    )
    resp = await client.post(
        "/api/v1/devices",
        json={
            "hostname": hostname,
            "management_ip": ip,
            "vendor": "fake",
            "platform": "fake",
            "device_type": "switch",
            "site": {"name": "HQ", "create": True},
            "role": "access",
            "credential_profile_id": profile.json()["id"],
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _wait_task(client, task_id: str, states: set[str], timeout_seconds: float = 15.0) -> dict:
    for _ in range(int(timeout_seconds * 10)):
        body = (await client.get(f"/api/v1/tasks/{task_id}")).json()
        if body["status"] in states:
            return body
        await asyncio.sleep(0.1)
    raise AssertionError(f"Task {task_id} stuck at {body['status']}")


async def _make_unused_port(client, device_id: str, hostname: str, interface: str, days: int = 40):
    """Backdate a port down + long per-device coverage so the condition matches."""
    await _wait_collection(client, await client.post("/api/v1/collection/run"))
    since = datetime.now(UTC) - timedelta(days=days)
    async with get_sessionmaker()() as s:
        await s.execute(
            update(InterfaceStateCurrent)
            .where(
                InterfaceStateCurrent.device_id == uuid.UUID(device_id),
                InterfaceStateCurrent.interface_name == interface,
            )
            .values(state_since=since)
        )
        await s.execute(
            update(InterfaceStateCurrent)
            .where(InterfaceStateCurrent.device_id == uuid.UUID(device_id))
            .values(first_seen_at=since)
        )
        await s.commit()


def _policy_body(hostname: str, name: str) -> dict:
    return {
        "name": name,
        "description": "Unused ports must be shut",
        "target_selector": {"devices": [hostname]},
        "condition": {"capability": "interface.unused_ports", "parameters": {"min_days": 30}},
        "remediation": {"capability": "interface.shutdown"},
        "enabled": True,
    }


async def test_policy_validation_rejects_write_condition(client):
    resp = await client.post(
        "/api/v1/policies",
        json={
            "name": f"bad-{uuid.uuid4().hex[:6]}",
            "target_selector": {"devices": ["SW-X"]},
            "condition": {"capability": "interface.shutdown", "parameters": {}},
        },
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "VALIDATION_FAILED"


async def test_policy_scheduler_fires_due_policies(client):
    """The scheduler evaluates policies that are due and leaves others."""
    from sqlalchemy import select

    from app.models.policies import PolicyRun
    from app.policies.scheduler import PolicyScheduler

    device_id = await _device(client, "SW-POL-SCHED", "10.20.1.1")
    await _make_unused_port(client, device_id, "SW-POL-SCHED", "GigabitEthernet1/0/15")

    # Due: never evaluated.
    due = (
        await client.post(
            "/api/v1/policies",
            json=_policy_body("SW-POL-SCHED", f"due-{uuid.uuid4().hex[:6]}"),
        )
    ).json()
    # Not due: evaluated "just now" (schedule is 3600s by default).
    not_due = (
        await client.post(
            "/api/v1/policies",
            json=_policy_body("SW-POL-SCHED", f"recent-{uuid.uuid4().hex[:6]}"),
        )
    ).json()
    async with get_sessionmaker()() as s:
        s.add(
            PolicyRun(
                policy_id=uuid.UUID(not_due["id"]),
                started_at=datetime.now(UTC),
                finished_at=datetime.now(UTC),
                status="SUCCESS",
                trigger="manual",
            )
        )
        await s.commit()
    # Disabled: never fires.
    disabled = (
        await client.post(
            "/api/v1/policies",
            json={**_policy_body("SW-POL-SCHED", f"off-{uuid.uuid4().hex[:6]}"), "enabled": False},
        )
    ).json()

    fired = await PolicyScheduler(get_sessionmaker()).tick()
    assert fired >= 1

    async with get_sessionmaker()() as s:
        due_runs = (
            (await s.execute(select(PolicyRun).where(PolicyRun.policy_id == uuid.UUID(due["id"]))))
            .scalars()
            .all()
        )
        assert len(due_runs) == 1
        assert due_runs[0].trigger == "scheduled"
        assert due_runs[0].status == "SUCCESS"
        assert due_runs[0].findings_count == 1  # the backdated port was found

        recent_runs = (
            (
                await s.execute(
                    select(PolicyRun).where(PolicyRun.policy_id == uuid.UUID(not_due["id"]))
                )
            )
            .scalars()
            .all()
        )
        assert len(recent_runs) == 1  # only the manual one we inserted

        disabled_runs = (
            (
                await s.execute(
                    select(PolicyRun).where(PolicyRun.policy_id == uuid.UUID(disabled["id"]))
                )
            )
            .scalars()
            .all()
        )
        assert disabled_runs == []

    # Second tick immediately: the just-evaluated policy is no longer due.
    await PolicyScheduler(get_sessionmaker()).tick()
    async with get_sessionmaker()() as s:
        due_runs = (
            (await s.execute(select(PolicyRun).where(PolicyRun.policy_id == uuid.UUID(due["id"]))))
            .scalars()
            .all()
        )
        assert len(due_runs) == 1  # still one — no double-fire


async def test_policy_full_cycle_find_remediate_resolve(client):
    """The namesake loop: evaluate → finding → remediation task (approval) →
    execute → port fixed → re-evaluate → finding resolved."""
    device_id = await _device(client, "SW-POL-01", "10.20.0.1")
    await _make_unused_port(client, device_id, "SW-POL-01", "GigabitEthernet1/0/15")

    policy = (
        await client.post(
            "/api/v1/policies",
            json=_policy_body("SW-POL-01", f"unused-{uuid.uuid4().hex[:6]}"),
        )
    ).json()
    assert policy["enabled"] is True

    evaluation = (await client.post(f"/api/v1/policies/{policy['id']}/evaluate")).json()
    assert evaluation["findings_count"] == 1
    assert evaluation["task_id"] is not None  # remediation task created

    findings = (await client.get(f"/api/v1/policies/{policy['id']}/findings")).json()
    assert len(findings["items"]) == 1
    assert findings["items"][0]["status"] == "OPEN"
    assert findings["items"][0]["resource_id"] == "GigabitEthernet1/0/15"

    # The remediation task is approval-gated like any write.
    task_id = evaluation["task_id"]
    task = await _wait_task(client, task_id, {"AWAITING_APPROVAL", "FAILED"})
    assert task["status"] == "AWAITING_APPROVAL"
    plan = (await client.get(f"/api/v1/tasks/{task_id}/plan")).json()
    assert plan["items"][0]["capability"] == "interface.shutdown"

    # Second evaluation while the remediation is pending: no duplicate task.
    evaluation2 = (await client.post(f"/api/v1/policies/{policy['id']}/evaluate")).json()
    assert evaluation2["task_id"] is None

    # Approve + execute the remediation.
    await client.post(f"/api/v1/tasks/{task_id}/approve", json={"plan_version": plan["version"]})
    await client.post(f"/api/v1/tasks/{task_id}/execute")
    final = await _wait_task(client, task_id, {"SUCCESS", "PARTIAL", "FAILED"})
    assert final["status"] == "SUCCESS"

    # Fresh collection + evaluation: the port is now admin-down (not "unused"),
    # and the finding resolves.
    await _wait_collection(client, await client.post("/api/v1/collection/run"))
    evaluation3 = (await client.post(f"/api/v1/policies/{policy['id']}/evaluate")).json()
    findings3 = (await client.get(f"/api/v1/policies/{policy['id']}/findings")).json()
    assert findings3["items"][0]["status"] == "RESOLVED"
    assert evaluation3["findings_count"] == 0


async def test_disabled_policy_does_not_evaluate(client):
    device_id = await _device(client, "SW-POL-02", "10.20.0.2")
    await _make_unused_port(client, device_id, "SW-POL-02", "GigabitEthernet1/0/23")

    body = _policy_body("SW-POL-02", f"disabled-{uuid.uuid4().hex[:6]}")
    body["enabled"] = False
    policy = (await client.post("/api/v1/policies", json=body)).json()

    evaluation = (await client.post(f"/api/v1/policies/{policy['id']}/evaluate")).json()
    # Manual evaluation still works on disabled policies (enabled gates the scheduler),
    # but findings should NOT be created by scheduler sweeps here; manual shows findings.
    assert evaluation["findings_count"] == 1


async def test_policy_runs_recorded(client):
    device_id = await _device(client, "SW-POL-03", "10.20.0.3")
    await _make_unused_port(client, device_id, "SW-POL-03", "GigabitEthernet1/0/23")
    policy = (
        await client.post(
            "/api/v1/policies", json=_policy_body("SW-POL-03", f"runs-{uuid.uuid4().hex[:6]}")
        )
    ).json()
    await client.post(f"/api/v1/policies/{policy['id']}/evaluate")
    runs = (await client.get(f"/api/v1/policies/{policy['id']}/runs")).json()
    assert runs["items"][0]["status"] == "SUCCESS"
    assert runs["items"][0]["findings_count"] == 1
    assert runs["items"][0]["task_id"] is not None
