"""State collection + unused-ports tests (v0.2, PRD §42).

Honesty-first: the capability never claims more history than exists.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.database.session import get_sessionmaker
from app.models.history import (
    CollectionRun,
    InterfaceStateCurrent,
    InterfaceStateHistory,
)

pytestmark = pytest.mark.integration


async def _wait_run(run_id: str) -> CollectionRun:
    for _ in range(2400):
        async with get_sessionmaker()() as session:
            run = await session.get(CollectionRun, run_id)
            if run.finished_at is not None:
                return run
        await asyncio.sleep(0.1)
    raise AssertionError(
        f"Collection {run_id} did not finish: "
        f"{run.devices_succeeded + run.devices_partial + run.devices_failed}/{run.devices_total}"
    )


async def _wait_collection(client, response) -> CollectionRun:
    # Completion is committed just before worker lease cleanup. A fresh sweep
    # requested during that handoff must still run: waiting for the completed
    # run would miss device state changed after its collection.
    for _ in range(2400):
        if response.status_code == 202:
            break
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "COLLECTION_ALREADY_RUNNING", response.text
        await asyncio.sleep(0.1)
        response = await client.post("/api/v1/collection/run")
    assert response.status_code == 202, response.text
    return await _wait_run(response.json()["id"])


async def _device(client, hostname: str, ip: str) -> str:
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"H {uuid.uuid4().hex[:8]}", "secret": {"username": "u", "password": "p"}},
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


async def test_manual_collection_builds_state(client):
    device_id = await _device(client, "SW-HIST-01", "10.40.0.1")
    run = await _wait_collection(client, await client.post("/api/v1/collection/run"))
    assert run.devices_succeeded >= 1

    async with get_sessionmaker()() as s:
        current = (
            (
                await s.execute(
                    select(InterfaceStateCurrent).where(
                        InterfaceStateCurrent.device_id == uuid.UUID(device_id)
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(current) == 48  # fake switch port count
        history = (
            (
                await s.execute(
                    select(InterfaceStateHistory).where(
                        InterfaceStateHistory.device_id == uuid.UUID(device_id)
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(history) == 48  # initial observation rows

    # Second sweep: no changes → no new history rows.
    await _wait_collection(client, await client.post("/api/v1/collection/run"))
    async with get_sessionmaker()() as s:
        history = (
            (
                await s.execute(
                    select(InterfaceStateHistory).where(
                        InterfaceStateHistory.device_id == uuid.UUID(device_id)
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(history) == 48


async def test_state_transition_recorded_with_state_since(client):
    device_id = await _device(client, "SW-HIST-02", "10.40.0.2")
    await _wait_collection(client, await client.post("/api/v1/collection/run"))

    async with get_sessionmaker()() as s:
        row = (
            await s.execute(
                select(InterfaceStateCurrent).where(
                    InterfaceStateCurrent.device_id == uuid.UUID(device_id),
                    InterfaceStateCurrent.interface_name == "GigabitEthernet1/0/15",
                )
            )
        ).scalar_one()
        first_since = row.state_since
        assert row.oper_status == "down"

    # Flip the fake driver's store: Gi1/0/15 comes up.
    from app.devices.fake.driver import _STATE_STORE

    store = _STATE_STORE["SW-HIST-02"]
    key = "GigabitEthernet1/0/15"
    store[key] = store[key].model_copy(update={"oper_status": "up"})

    await _wait_collection(client, await client.post("/api/v1/collection/run"))

    async with get_sessionmaker()() as s:
        row = (
            await s.execute(
                select(InterfaceStateCurrent).where(
                    InterfaceStateCurrent.device_id == uuid.UUID(device_id),
                    InterfaceStateCurrent.interface_name == "GigabitEthernet1/0/15",
                )
            )
        ).scalar_one()
        assert row.oper_status == "up"
        assert row.state_since > first_since

        transitions = (
            (
                await s.execute(
                    select(InterfaceStateHistory)
                    .where(
                        InterfaceStateHistory.device_id == uuid.UUID(device_id),
                        InterfaceStateHistory.interface_name == "GigabitEthernet1/0/15",
                    )
                    .order_by(InterfaceStateHistory.observed_at)
                )
            )
            .scalars()
            .all()
        )
        assert len(transitions) == 2
        assert transitions[-1].detail_json["to"]["oper_status"] == "up"


async def test_unreachable_device_counted_not_fatal(client):
    await _device(client, "SW-HIST-FAIL", "10.40.1.1")  # fake driver: *-FAIL auth-fails
    await _device(client, "SW-HIST-OK", "10.40.1.2")
    run = await _wait_collection(client, await client.post("/api/v1/collection/run"))
    assert run.devices_failed >= 1
    assert run.devices_succeeded >= 1


async def test_unused_ports_honesty_when_coverage_short(client):
    """Fresh device + min_days=30: results come back but with the coverage
    warning, and nothing can qualify yet (PRD §25)."""
    device_id = await _device(client, "SW-HIST-03", "10.40.2.1")
    await _wait_collection(client, await client.post("/api/v1/collection/run"))

    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "OBSERVE",
                "targets": {"device_ids": [device_id]},
                "actions": [
                    {"capability": "interface.unused_ports", "parameters": {"min_days": 30}}
                ],
            },
        )
    ).json()
    final = await _wait_task(client, task["id"], {"SUCCESS", "FAILED"})
    assert final["status"] == "SUCCESS"
    results = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()
    item = next(i for i in results["items"] if i["result_type"] == "interfaces")
    assert item["data"]["interfaces"] == []
    assert item["data"]["evidence"]["coverage_complete"] is False
    assert item["data"]["warnings"]


async def test_unused_ports_finds_backdated_down_port(client):
    """A port down since 40 days ago (with 40d of coverage) is returned."""
    device_id = await _device(client, "SW-HIST-04", "10.40.3.1")
    await _wait_collection(client, await client.post("/api/v1/collection/run"))

    forty_days_ago = datetime.now(UTC) - timedelta(days=40)
    async with get_sessionmaker()() as s:
        await s.execute(
            update(InterfaceStateCurrent)
            .where(
                InterfaceStateCurrent.device_id == uuid.UUID(device_id),
                InterfaceStateCurrent.interface_name == "GigabitEthernet1/0/15",
            )
            .values(state_since=forty_days_ago)
        )
        # Simulate long coverage of this device (per-device evidence).
        await s.execute(
            update(InterfaceStateCurrent)
            .where(InterfaceStateCurrent.device_id == uuid.UUID(device_id))
            .values(first_seen_at=forty_days_ago)
        )
        await s.commit()

    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "OBSERVE",
                "targets": {"device_ids": [device_id]},
                "actions": [
                    {"capability": "interface.unused_ports", "parameters": {"min_days": 30}}
                ],
            },
        )
    ).json()
    final = await _wait_task(client, task["id"], {"SUCCESS", "FAILED"})
    assert final["status"] == "SUCCESS"
    results = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()
    item = next(i for i in results["items"] if i["result_type"] == "interfaces")
    names = {i["short_name"] for i in item["data"]["interfaces"]}
    assert "Gi1/0/15" in names
    # Trunk/uplink port must never be an unused-port candidate.
    assert "Gi1/0/48" not in names
    assert item["data"]["evidence"]["coverage_complete"] is True


async def test_mock_parses_unused_ports_request():
    from app.ai.providers.mock import MockAIProvider
    from app.ai.service import AIService

    service = AIService(provider=MockAIProvider())
    intent = await service.interpret(
        "Find unused ports down for 45 days on SW-X",
        context=[],
        inventory_digest=[
            {
                "hostname": "SW-X",
                "site": {"name": "HQ", "create": True},
                "role": "access",
                "platform": "fake",
                "tags": [],
            }
        ],
    )
    assert intent.actions[0].capability == "interface.unused_ports"
    assert intent.actions[0].parameters["min_days"] == 45
