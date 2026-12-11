"""Load-safety and performance smoke tests (TESTING.md §30/§31).

Proof points:
- Concurrent read tasks across devices all complete (bounded by the runner's
  global semaphore) without errors.
- Concurrent write tasks against the SAME device serialize through the device
  write lock — outcomes are clean per-item results, never crashes or
  duplicate mutations.
- Basic latency bounds for task creation and inventory queries.

Bounds are generous: these are safety/smoke proofs, not benchmarks.
"""

from __future__ import annotations

import asyncio
import itertools
import time
import uuid
from datetime import UTC, datetime

import pytest

pytestmark = pytest.mark.integration

# Deterministic per-file IP allocation (session DB persists across tests).
_ips = itertools.count(1)


async def _device(client, hostname: str, ip: str) -> str:
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"LS {uuid.uuid4().hex[:8]}", "secret": {"username": "u", "password": "p"}},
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


async def _wait_task(client, task_id: str, states: set[str], timeout_seconds: float = 60.0) -> dict:
    for _ in range(int(timeout_seconds * 10)):
        body = (await client.get(f"/api/v1/tasks/{task_id}")).json()
        if body["status"] in states:
            return body
        await asyncio.sleep(0.1)
    raise AssertionError(f"Task {task_id} stuck at {body['status']}")


@pytest.mark.asyncio
async def test_concurrent_reads_across_devices_all_succeed(client):
    """10 concurrent OBSERVE tasks across 5 devices: bounded, all succeed."""
    suffix = uuid.uuid4().hex[:4]
    device_ids = [
        await _device(client, f"SW-LS-{suffix}-{i}", f"10.89.{next(_ips)}.{i}") for i in range(5)
    ]

    async def run_read(device_id: str) -> dict:
        task = (
            await client.post(
                "/api/v1/tasks",
                json={
                    "type": "OBSERVE",
                    "targets": {"device_ids": [device_id]},
                    "actions": [{"capability": "interface.list", "parameters": {}}],
                },
            )
        ).json()
        return await _wait_task(client, task["id"], {"SUCCESS", "FAILED"})

    started = time.monotonic()
    results = await asyncio.gather(*(run_read(d) for d in device_ids * 2))
    elapsed = time.monotonic() - started

    assert all(r["status"] == "SUCCESS" for r in results), [r.get("error_message") for r in results]
    # 10 tasks across 4 runner workers on an instant fake driver — a generous
    # bound that still catches serialization regressions.
    assert elapsed < 60.0, f"concurrent reads took {elapsed:.1f}s"


@pytest.mark.asyncio
async def test_read_result_survives_locked_shared_evidence(client):
    """A concurrent evidence lock is partial coverage, not an internal error."""
    from sqlalchemy import select

    from app.database.session import get_sessionmaker
    from app.execution.locks import DeviceLockService
    from app.models.chat import TaskResult
    from app.models.history import CollectionRun
    from app.models.tasks import Task

    device_id = await _device(client, "SW-LS-LOCKED-EVIDENCE", "10.89.250.250")
    async with get_sessionmaker()() as session:
        run = CollectionRun(started_at=datetime.now(UTC), trigger="observe_task")
        session.add(run)
        await session.flush()
        await DeviceLockService(session).acquire_collection(uuid.UUID(device_id), run.id)
        await session.commit()
        held_run_id = run.id
    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "OBSERVE",
                "targets": {"device_ids": [device_id]},
                "actions": [{"capability": "interface.list", "parameters": {}}],
            },
        )
    ).json()
    final = await _wait_task(client, task["id"], {"SUCCESS", "FAILED"})
    assert final["status"] == "SUCCESS", final
    # The session-scoped integration DB includes prior tests' observation runs.
    async with get_sessionmaker()() as session:
        task_row = await session.get(Task, uuid.UUID(task["id"]))
        started_at = task_row.created_at
        result = (
            await session.execute(select(TaskResult).where(TaskResult.task_id == task["id"]))
        ).scalar_one()
        assert result.status == "SUCCESS"
        assert len(result.result_json["interfaces"]) == 48
        scoped = (
            await session.execute(
                select(CollectionRun).where(
                    CollectionRun.trigger == "observe_task",
                    CollectionRun.id != held_run_id,
                    CollectionRun.started_at >= started_at,
                )
            )
        ).scalar_one()
        assert scoped.id != held_run_id
        assert scoped.devices_partial == 1
        assert scoped.finished_at is not None
        await DeviceLockService(session).release_collection(uuid.UUID(device_id), held_run_id)
        await session.commit()


@pytest.mark.asyncio
async def test_concurrent_writes_same_device_serialize_cleanly(client):
    """Two write tasks targeting the same device execute serially (device
    lock); both reach a terminal state with per-item results — the lock
    never produces a crash or a half-recorded run."""
    suffix = uuid.uuid4().hex[:4]
    device_id = await _device(client, f"SW-LS-{suffix}-W", f"10.89.{next(_ips)}.9")

    async def run_write(interface: str) -> dict:
        task = (
            await client.post(
                "/api/v1/tasks",
                json={
                    "type": "CHANGE",
                    "targets": {"device_ids": [device_id]},
                    "actions": [
                        {
                            "capability": "interface.clear_counters",
                            "parameters": {"interface": interface},
                        }
                    ],
                },
            )
        ).json()
        planned = await _wait_task(client, task["id"], {"AWAITING_APPROVAL", "FAILED"})
        assert planned["status"] == "AWAITING_APPROVAL"
        plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
        await client.post(
            f"/api/v1/tasks/{task['id']}/approve", json={"plan_version": plan["version"]}
        )
        await client.post(f"/api/v1/tasks/{task['id']}/execute")
        return await _wait_task(client, task["id"], {"SUCCESS", "PARTIAL", "FAILED"})

    results = await asyncio.gather(run_write("Gi1/0/15"), run_write("Gi1/0/16"))
    # The device lock admits exactly one writer; the other fails CLEANLY with
    # DEVICE_LOCK_CONFLICT (409 semantics — no waiting, no poisoned session,
    # no INTERNAL_ERROR). Serialized timing may let both succeed.
    for r in results:
        if r["status"] != "SUCCESS":
            assert r["status"] in {"PARTIAL", "FAILED"}
            assert r.get("error_code") != "INTERNAL_ERROR", r.get("error_message")
    assert any(r["status"] == "SUCCESS" for r in results)
    conflict = [r for r in results if r["status"] != "SUCCESS"]
    if conflict:
        plan = (await client.get(f"/api/v1/tasks/{conflict[0]['id']}/plan")).json()
        assert any(
            item["status"] == "FAILED" and "locked" in (item.get("reason") or "").lower()
            for item in plan["items"]
        ), plan["items"]


@pytest.mark.asyncio
async def test_latency_smoke_bounds(client):
    """API latency smoke: task creation and inventory queries stay fast."""
    started = time.monotonic()
    resp = await client.get("/api/v1/devices?limit=50")
    assert resp.status_code == 200
    assert time.monotonic() - started < 5.0

    suffix = uuid.uuid4().hex[:4]
    device_id = await _device(client, f"SW-LS-{suffix}-P", f"10.89.{next(_ips)}.20")
    started = time.monotonic()
    task = await client.post(
        "/api/v1/tasks",
        json={
            "type": "OBSERVE",
            "targets": {"device_ids": [device_id]},
            "actions": [{"capability": "device.get_facts", "parameters": {}}],
        },
    )
    assert task.status_code == 201
    assert time.monotonic() - started < 5.0


@pytest.mark.asyncio
async def test_hundred_switch_read_batch(client):
    """TESTING.md §30 batch shape: 100 switches, read-only interface
    collection across all of them stays bounded and fully successful."""
    # One profile for all 100 devices.
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={
            "name": f"LS100 {uuid.uuid4().hex[:8]}",
            "secret": {"username": "u", "password": "p"},
        },
    )
    profile_id = profile.json()["id"]
    suffix = uuid.uuid4().hex[:4]
    device_ids = []
    for i in range(100):
        resp = await client.post(
            "/api/v1/devices",
            json={
                "hostname": f"SW-B100-{suffix}-{i:03d}",
                "management_ip": f"10.89.{next(_ips)}.{i % 250 + 1}",
                "vendor": "fake",
                "platform": "fake",
                "device_type": "switch",
                "site": {"name": "HQ", "create": True},
                "role": "access",
                "credential_profile_id": profile_id,
            },
        )
        assert resp.status_code == 201, resp.text
        device_ids.append(resp.json()["id"])

    started = time.monotonic()
    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "OBSERVE",
                "targets": {"device_ids": device_ids},
                "actions": [{"capability": "interface.list", "parameters": {}}],
            },
        )
    ).json()
    final = await _wait_task(
        client, task["id"], {"SUCCESS", "PARTIAL", "FAILED"}, timeout_seconds=240
    )
    elapsed = time.monotonic() - started

    assert final["status"] == "SUCCESS", final.get("error_message")
    results = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()
    assert results["summary"]["succeeded"] == 100
    # Each fake device returns 48 interfaces → 4800 normalized rows through
    # the pipeline. The bound is generous; it exists to catch pathological
    # serialization, not to benchmark.
    assert elapsed < 240.0, f"100-device read took {elapsed:.1f}s"
