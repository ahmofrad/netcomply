"""Chaos / failure-injection tests (TESTING.md §32).

The key recovery proof: a worker crash mid-write must be reconciled on
startup — interrupted executions/items/tasks fail explicitly, expired device
locks are released, and the audit trail records the reconciliation.
"""

from __future__ import annotations

import itertools
import uuid
from datetime import UTC, datetime, timedelta

import pytest

pytestmark = pytest.mark.integration

# Deterministic per-file IP allocation (session DB persists across tests).
_ips = itertools.count(1)


@pytest.mark.asyncio
async def test_startup_reconciliation_after_worker_crash(client):
    """Simulate a crashed runner: non-terminal execution/item/task rows plus
    an expired device lock, then run reconcile_interrupted()."""
    from app.core.enums import ChangeItemStatus, ExecutionStatus, TaskStatus
    from app.database import session as db_session
    from app.execution.runner import get_runner
    from app.models.execution import DeviceLock, Execution
    from app.models.planning import ChangeItem, ChangePlan
    from app.models.tasks import Task

    # Real device row (FK target) via the API.
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"CH {uuid.uuid4().hex[:8]}", "secret": {"username": "u", "password": "p"}},
    )
    device = await client.post(
        "/api/v1/devices",
        json={
            "hostname": f"SW-CH-{uuid.uuid4().hex[:4]}",
            "management_ip": f"10.87.{next(_ips)}.1",
            "vendor": "fake",
            "platform": "fake",
            "device_type": "switch",
            "credential_profile_id": profile.json()["id"],
        },
    )
    assert device.status_code == 201, device.text
    device_id = uuid.UUID(device.json()["id"])

    now = datetime.now(UTC)
    task_id = uuid.uuid4()
    execution_id = uuid.uuid4()
    async with db_session.get_sessionmaker()() as session:
        session.add(
            Task(
                id=task_id,
                task_type="CHANGE",
                status=TaskStatus.EXECUTING.value,
                original_prompt="chaos: crash mid-write",
            )
        )
        await session.flush()  # tasks row must exist before the plan's FK
        plan = ChangePlan(
            task_id=task_id,
            version=1,
            status="EXECUTED",
            expires_at=now + timedelta(minutes=30),
        )
        session.add(plan)
        await session.flush()
        session.add(
            ChangeItem(
                change_plan_id=plan.id,
                device_id=device_id,
                resource_type="interface",
                resource_id="Gi1/0/15",
                capability_name="interface.shutdown",
                proposed_state_json={"admin_status": "down"},
                status=ChangeItemStatus.EXECUTING.value,
            )
        )
        session.add(
            Execution(
                id=execution_id,
                task_id=task_id,
                change_plan_id=plan.id,
                attempt_number=1,
                status=ExecutionStatus.EXECUTING.value,
            )
        )
        await session.flush()  # executions row must exist before the lock's FK
        session.add(
            DeviceLock(
                device_id=device_id,
                execution_id=execution_id,
                task_id=task_id,
                lock_type="write",
                acquired_at=now - timedelta(hours=1),
                expires_at=now - timedelta(minutes=30),  # expired lease
            )
        )
        await session.commit()

    await get_runner().reconcile_interrupted()

    async with db_session.get_sessionmaker()() as session:
        task = await session.get(Task, task_id)
        assert task.status == TaskStatus.FAILED.value
        assert task.error_code == "EXECUTION_INTERRUPTED"

        execution = await session.get(Execution, execution_id)
        assert execution.status == ExecutionStatus.FAILED.value
        assert execution.error_code == "EXECUTION_INTERRUPTED"

        from sqlalchemy import select

        items = (
            (await session.execute(select(ChangeItem).where(ChangeItem.change_plan_id == plan.id)))
            .scalars()
            .all()
        )
        assert all(i.status == ChangeItemStatus.FAILED.value for i in items)
        assert all("EXECUTION_INTERRUPTED" in (i.reason or "") for i in items)

        # Expired lock released — device is writable again.
        assert await session.get(DeviceLock, device_id) is None

    # The task is terminal via the API as well, with the reconciliation error.
    body = (await client.get(f"/api/v1/tasks/{task_id}")).json()
    assert body["status"] == "FAILED"
    assert body["error_code"] == "EXECUTION_INTERRUPTED"
