"""Admin-managed capability metadata; executable policy remains code-owned."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select

from app.ai.prompts import system_prompt
from app.capabilities import registry
from app.capabilities.administration import apply_metadata, apply_override
from app.core.enums import RiskLevel
from app.database.session import get_sessionmaker
from app.models.capabilities import CapabilityMetadataOverride
from app.models.planning import ChangeItem
from app.models.rbac import User
from app.models.tasks import Task, TaskAction, TaskTarget
from app.planning.service import PlanningService

pytestmark = pytest.mark.integration


async def test_metadata_edit_restore_and_approval_invariant(client):
    response = await client.patch(
        "/api/v1/capabilities/interface.list",
        json={"description": "Inventory interfaces for the current site.", "risk": "HIGH"},
    )
    assert response.status_code == 200, response.text
    item = response.json()
    assert item["customized"] is True
    assert item["risk"] == "HIGH"
    assert item["permission"] == registry.get("interface.list").permission
    assert item["default"]["risk"] == "LOW"

    listed = await client.get("/api/v1/capabilities")
    assert listed.status_code == 200
    assert (
        next(c for c in listed.json()["items"] if c["name"] == "interface.list")["description"]
        == item["description"]
    )

    # Administrator text never becomes an AI instruction-channel input.
    assert item["description"] not in system_prompt()

    # No catalog metadata can weaken mandatory write approval.
    denied = await client.patch(
        "/api/v1/capabilities/interface.shutdown", json={"approval_required": False}
    )
    assert denied.status_code == 422

    # Saving an exact default removes the override rather than leaving a marker.
    restored = await client.patch(
        "/api/v1/capabilities/interface.list",
        json={
            "description": item["default"]["description"],
            "risk": item["default"]["risk"],
            "updated_at": item["updated_at"],
        },
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["customized"] is False
    assert restored.json()["updated_at"] is None
    events = await client.get("/api/v1/audit-events", params={"event_type": "capability.updated"})
    assert events.status_code == 200
    assert any(
        event["metadata"]["capability"] == "interface.list" for event in events.json()["items"]
    )


async def test_capability_admin_requires_manage_permission(client):
    username = f"catalog-viewer-{uuid.uuid4().hex[:8]}"
    created = await client.post(
        "/api/v1/users",
        json={"username": username, "password": "passw0rd!23", "roles": ["viewer"]},
    )
    assert created.status_code == 201
    login = await client.post(
        "/api/v1/auth/login", json={"username": username, "password": "passw0rd!23"}
    )
    assert login.status_code == 200
    async with AsyncClient(transport=client._transport, base_url=client.base_url) as viewer:
        viewer.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
        identity = await viewer.get("/api/v1/auth/me")
        assert "task.read" in identity.json()["permissions"]
        assert "capability.manage" not in identity.json()["permissions"]
        assert "user.manage" not in identity.json()["permissions"]
        assert (await viewer.get("/api/v1/capabilities")).status_code == 200
        assert (
            await viewer.patch("/api/v1/capabilities/interface.list", json={"risk": "HIGH"})
        ).status_code == 403
        assert (await viewer.post("/api/v1/capabilities/restore-defaults")).status_code == 403
    async with get_sessionmaker()() as session:
        await session.execute(delete(User).where(User.username == username))
        await session.commit()


async def test_stale_edit_and_unknown_capability_rejected(client):
    unknown = await client.patch("/api/v1/capabilities/network.destroy", json={"risk": "LOW"})
    assert unknown.status_code == 422
    assert unknown.json()["error"]["code"] == "UNKNOWN_CAPABILITY"
    updated = await client.patch("/api/v1/capabilities/device.get_facts", json={"risk": "MEDIUM"})
    assert updated.status_code == 200
    stale = await client.patch(
        "/api/v1/capabilities/device.get_facts",
        json={"risk": "HIGH", "updated_at": "2000-01-01T00:00:00Z"},
    )
    assert stale.status_code == 409
    missing_token = await client.patch(
        "/api/v1/capabilities/device.get_facts", json={"risk": "LOW"}
    )
    assert missing_token.status_code == 409
    assert (await client.post("/api/v1/capabilities/restore-defaults")).status_code == 200
    restored = await client.get("/api/v1/capabilities")
    assert all(item["customized"] is False for item in restored.json()["items"])
    events = await client.get(
        "/api/v1/audit-events", params={"event_type": "capability.defaults_restored"}
    )
    assert any(
        event["metadata"]["capabilities"] == ["device.get_facts"]
        for event in events.json()["items"]
    )
    assert (await client.post("/api/v1/capabilities/restore-defaults")).status_code == 200
    after = await client.get(
        "/api/v1/audit-events", params={"event_type": "capability.defaults_restored"}
    )
    assert after.json()["items"] == events.json()["items"]


async def test_planning_reads_overrides_without_mutating_registry(migrated_db, monkeypatch):
    monkeypatch.setenv("NETCOMPLY_DATABASE_URL", migrated_db["async"])
    monkeypatch.setenv(
        "NETCOMPLY_SECRET_ENCRYPTION_KEY", "Zm9vYmFyZm9vYmFyZm9vYmFyZm9vYmFyZm9vYmFyZm8="
    )
    from app.core.config import get_settings

    get_settings.cache_clear()
    async with get_sessionmaker()() as session:
        async with session.begin():
            session.add(
                CapabilityMetadataOverride(
                    capability_name="interface.list",
                    description="UI-only description",
                    risk="HIGH",
                    updated_at=datetime.now(UTC),
                )
            )
        effective = (await apply_metadata(session, [registry.get("interface.list")]))[0]
        assert effective.risk == RiskLevel.HIGH
        assert effective.description == "UI-only description"
        # The code registry is immutable and still holds the prompt/default text.
        assert registry.get("interface.list").risk == RiskLevel.LOW
        assert "UI-only description" not in system_prompt()


async def test_lowered_metadata_cannot_make_a_write_auto_approvable(client):
    from app.approvals.auto_policy import AutoApprovalPolicy

    class LoweredPlan:
        id = uuid.uuid4()
        risk = "LOW"

    class LoweredItem:
        status = "PLANNED"
        capability_name = "interface.shutdown"
        device_id = uuid.uuid4()

    async with get_sessionmaker()() as session:
        service = AutoApprovalPolicy(session, frozenset({"interface.shutdown"}))
        service._plan_items = AsyncMock(return_value=[LoweredItem()])
        assert await service.evaluate(None, LoweredPlan()) is False


async def test_new_plan_uses_effective_risk_and_restore_preserves_history(client):
    await client.patch("/api/v1/capabilities/vlan.create", json={"risk": "HIGH"})
    await client.patch("/api/v1/capabilities/interface.shutdown", json={"risk": "LOW"})
    suffix = uuid.uuid4().hex[:8]
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"Planning test {suffix}", "secret": {"username": "u", "password": "p"}},
    )
    device = await client.post(
        "/api/v1/devices",
        json={
            "hostname": f"FAKE-PLAN-{suffix}",
            "management_ip": "10.254.254.254",
            "vendor": "fake",
            "platform": "fake",
            "device_type": "switch",
            "site": {"name": f"Planning test {suffix}", "create": True},
            "role": "access",
            "credential_profile_id": profile.json()["id"],
        },
    )
    assert device.status_code == 201, device.text
    items = []
    try:
        async with get_sessionmaker()() as session:
            async with session.begin():
                task = Task(task_type="CHANGE", status="PLANNING", original_prompt="Plan only")
                session.add(task)
                await session.flush()
                session.add(TaskTarget(task_id=task.id, device_id=uuid.UUID(device.json()["id"])))
                session.add_all(
                    [
                        TaskAction(
                            task_id=task.id,
                            sequence=1,
                            capability_name="vlan.create",
                            parameters_json={"vlan_id": 999, "name": "PLAN-ONLY"},
                        ),
                        TaskAction(
                            task_id=task.id,
                            sequence=2,
                            capability_name="interface.shutdown",
                            parameters_json={"interface": "Gi1/0/48"},
                        ),
                    ]
                )
                await session.flush()
                plan = await PlanningService(session).build_plan(task)
            items = list(
                (
                    await session.execute(
                        select(ChangeItem).where(ChangeItem.change_plan_id == plan.id)
                    )
                ).scalars()
            )
            assert {item.capability_name: item.risk for item in items} == {
                "vlan.create": "HIGH",
                "interface.shutdown": "HIGH",
            }
            assert (
                next(item for item in items if item.capability_name == "interface.shutdown").status
                == "BLOCKED"
            )
            assert plan.status == "AWAITING_APPROVAL"
            assert registry.get("interface.shutdown").risk == RiskLevel.MEDIUM
    finally:
        await client.post("/api/v1/capabilities/restore-defaults")
        async with get_sessionmaker()() as session:
            effective = (await apply_metadata(session, [registry.get("vlan.create")]))[0]
            assert effective.risk == registry.get("vlan.create").risk
            historical = await session.get(ChangeItem, items[0].id)
            assert historical.risk == "HIGH"
        # Only a plan was built: no approve or execute call exists in this test.


def test_code_only_execution_metadata_cannot_be_overridden():
    override = CapabilityMetadataOverride(
        capability_name="interface.list",
        description="Catalog label",
        risk="HIGH",
        updated_at=datetime.now(UTC),
    )
    capability = registry.get("interface.list")
    effective = apply_override(capability, override)
    assert effective.access == capability.access
    assert effective.permission == capability.permission
    assert effective.parameters_model is capability.parameters_model
    assert effective.approval_required == capability.approval_required
    assert effective.supported_platforms == capability.supported_platforms
