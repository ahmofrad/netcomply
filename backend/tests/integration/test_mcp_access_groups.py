"""MCP server objects are scoped by group and by each user's preference."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy import delete, select

from app.database import session as db_session
from app.integrations.mcp_client import ExternalTool
from app.models.mcp import McpGroup
from app.models.rbac import Permission, Role, RolePermission, User


async def test_mcp_lifecycle_guard_blocks_concurrent_registry_deletion(migrated_db, monkeypatch):
    monkeypatch.setenv("NETCOMPLY_DATABASE_URL", migrated_db["async"])
    monkeypatch.setenv(
        "NETCOMPLY_SECRET_ENCRYPTION_KEY", "Zm9vYmFyZm9vYmFyZm9vYmFyZm9vYmFyZm8="
    )
    from app.core.config import get_settings

    get_settings.cache_clear()
    await db_session.dispose_engine()
    from app.integrations.mcp_lifecycle import lock_mcp_server_lifecycle

    first = db_session.get_sessionmaker()()
    second = db_session.get_sessionmaker()()
    entered = asyncio.Event()
    server_id = uuid4()  # Lock key only: no registry or device object is needed.

    async def competing_history_or_delete():
        async with lock_mcp_server_lifecycle(second, server_id):
            entered.set()

    try:
        async with lock_mcp_server_lifecycle(first, server_id):
            waiting = asyncio.create_task(competing_history_or_delete())
            await asyncio.sleep(0.1)
            assert not waiting.done()
            assert not entered.is_set()
            await first.commit()
            await asyncio.wait_for(waiting, timeout=3)
        assert entered.is_set()
        await second.commit()
    finally:
        await first.close()
        await second.close()


async def test_authorized_invoker_can_load_descriptors_without_admin_access(client, monkeypatch):
    suffix = uuid4().hex[:8]
    username = f"mcp-invoker-{suffix}"
    role_name = f"mcp-invoker-{suffix}"
    server_id = None
    try:
        async with db_session.get_sessionmaker()() as db:
            permissions = dict((await db.execute(select(Permission.name, Permission.id))).all())
            role = Role(name=role_name, created_at=datetime.now(UTC), permissions=[], users=[])
            db.add(role)
            await db.flush()
            db.add_all(
                [
                    RolePermission(role_id=role.id, permission_id=permissions[name])
                    for name in ["mcp.use", "mcp.read", "mcp.invoke"]
                ]
            )
            await db.commit()
        account = await client.post(
            "/api/v1/users",
            json={
                "username": username,
                "password": "temporary-mcp-test-password",
                "display_name": "MCP-only test invoker",
                "roles": [role_name],
            },
        )
        assert account.status_code == 201, account.text
        groups = await client.get("/api/v1/mcp-groups")
        everyone_id = groups.json()["items"][0]["id"]
        created = await client.post(
            "/api/v1/mcp-servers",
            json={
                "name": f"mcp-allowed-{suffix}",
                "url": "https://mcp.invalid/mcp",
                "allowed_tools": ["lookup"],
                "group_ids": [everyone_id],
            },
        )
        assert created.status_code == 201, created.text
        server_id = created.json()["id"]
        monkeypatch.setattr(
            "app.integrations.mcp_service.discover_tools",
            AsyncMock(
                return_value=[
                    ExternalTool(
                        name="lookup",
                        description="Read-only descriptor",
                        input_schema={"type": "object"},
                        schema_hash="a" * 64,
                    ),
                    ExternalTool(
                        name="unapproved",
                        description="Not exposed",
                        input_schema={"type": "object"},
                        schema_hash="b" * 64,
                    ),
                ]
            ),
        )
        async with AsyncClient(transport=client._transport, base_url=client.base_url) as member:
            login = await member.post(
                "/api/v1/auth/login",
                json={
                    "username": username,
                    "password": "temporary-mcp-test-password",
                },
            )
            assert login.status_code == 200, login.text
            member.headers["Authorization"] = "Bearer " + login.json()["access_token"]
            response = await member.post(f"/api/v1/mcp-servers/{server_id}/tools")
            assert response.status_code == 200, response.text
            assert [item["name"] for item in response.json()["items"]] == ["lookup"]
            assert response.json()["items"][0]["allowlisted"] is True
            assert (
                await member.post(f"/api/v1/mcp-servers/{server_id}/discover", json={})
            ).status_code == 403
    finally:
        if server_id:
            await client.delete(f"/api/v1/mcp-servers/{server_id}")
        async with db_session.get_sessionmaker()() as db:
            await db.execute(delete(User).where(User.username == username))
            await db.execute(delete(Role).where(Role.name == role_name))
            await db.commit()


async def test_mcp_group_scope_and_independent_preference(client: AsyncClient):
    suffix = uuid4().hex[:8]
    username = f"mcp-member-{suffix}"
    group_name = f"mcp-scope-{suffix}"
    server_name = f"mcp-server-{suffix}"
    server_id = None
    try:
        account = await client.post(
            "/api/v1/users",
            json={
                "username": username,
                "password": "temporary-mcp-test-password",
                "display_name": "Temporary MCP test member",
                "roles": ["viewer"],
            },
        )
        assert account.status_code == 201, account.text
        group = await client.post(
            "/api/v1/mcp-groups",
            json={
                "name": group_name,
                "description": "Temporary access group",
                "user_ids": [account.json()["id"]],
            },
        )
        assert group.status_code == 201, group.text
        created = await client.post(
            "/api/v1/mcp-servers",
            json={
                "name": server_name,
                "url": "https://mcp.invalid/mcp",
                "enabled": True,
                "verify_tls": True,
                "allowed_tools": [],
                "group_ids": [group.json()["id"]],
            },
        )
        assert created.status_code == 201, created.text
        server_id = created.json()["id"]
        assert created.json()["group_ids"] == [group.json()["id"]]

        member = AsyncClient(transport=client._transport, base_url=client.base_url)
        login = await member.post(
            "/api/v1/auth/login",
            json={"username": username, "password": "temporary-mcp-test-password"},
        )
        assert login.status_code == 200, login.text
        member.headers["Authorization"] = "Bearer " + login.json()["access_token"]
        permissions = (await member.get("/api/v1/auth/me")).json()["permissions"]
        assert "mcp.use" in permissions
        assert "mcp.read" in permissions
        assert "mcp.invoke" not in permissions
        assert "mcp.manage" not in permissions

        visible = (await member.get("/api/v1/mcp-servers")).json()["items"]
        assert [item["name"] for item in visible] == [server_name]
        assert visible[0]["group_ids"] == []
        assert visible[0]["accessible"] is True
        preference = await member.patch(
            f"/api/v1/mcp-servers/{server_id}/preference", json={"enabled": False}
        )
        assert preference.status_code == 200, preference.text
        assert preference.json()["user_enabled"] is False
        assert (
            next(
                item
                for item in (await client.get("/api/v1/mcp-servers")).json()["items"]
                if item["id"] == server_id
            )["user_enabled"]
            is True
        )
        assert (
            await member.post(
                "/api/v1/mcp-servers",
                json={"name": "unauthorized", "url": "https://example.com/mcp"},
            )
        ).status_code == 403
        assert (
            await member.post(f"/api/v1/mcp-servers/{server_id}/discover", json={})
        ).status_code == 403
        assert (
            await member.post(
                f"/api/v1/mcp-servers/{server_id}/invoke",
                json={"tool": "lookup", "arguments": {}},
            )
        ).status_code == 403

        revoked = await client.patch(f"/api/v1/mcp-servers/{server_id}", json={"group_ids": []})
        assert revoked.status_code == 200, revoked.text
        assert (await member.get("/api/v1/mcp-servers")).json()["items"] == []
        assert (
            await member.patch(
                f"/api/v1/mcp-servers/{server_id}/preference", json={"enabled": False}
            )
        ).status_code == 403
        await member.aclose()
    finally:
        if server_id:
            await client.delete(f"/api/v1/mcp-servers/{server_id}")
        async with db_session.get_sessionmaker()() as session:
            await session.execute(delete(McpGroup).where(McpGroup.name == group_name))
            await session.execute(delete(User).where(User.username == username))
            await session.commit()
