"""NetBox MCP inventory import acceptance tests; no device connections occur."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sqlalchemy import delete, select

from app.core.auth import CurrentUser
from app.database.session import get_sessionmaker
from app.models.inventory import Device
from app.models.mcp import McpGroup, McpGroupMember, McpServer, McpServerGroupGrant
from app.models.netbox_import import NetboxImportPreview
from app.models.rbac import User


def _tool(name, schema_hash, properties, required):
    return SimpleNamespace(
        name=name,
        schema_hash=schema_hash,
        input_schema={"type": "object", "properties": properties, "required": required},
    )


async def _wait(client, task_id):
    for _ in range(120):
        task = (await client.get(f"/api/v1/tasks/{task_id}")).json()
        if task["status"] in {"SUCCESS", "PARTIAL", "FAILED"}:
            results = (await client.get(f"/api/v1/tasks/{task_id}/results")).json()["items"]
            if results:
                return task
        await asyncio.sleep(0.05)
    raise AssertionError(task)


async def _netbox(client, monkeypatch, rows, *, extra_tools=()):
    response = await client.post(
        "/api/v1/mcp-servers",
        json={
            "name": "netbox",
            "url": "https://netbox.invalid/mcp",
            "enabled": True,
            "verify_tls": True,
            "allowed_tools": ["netbox_device_by_role", "netbox_device_full", *extra_tools],
        },
    )
    assert response.status_code in {201, 422}, response.text
    async with get_sessionmaker()() as session:
        server = (
            await session.execute(select(McpServer).where(McpServer.name == "netbox"))
        ).scalar_one()
        if extra_tools:
            server.allowed_tools_json = [
                "netbox_device_by_role",
                "netbox_device_full",
                *extra_tools,
            ]
        everyone = (
            await session.execute(select(McpGroup).where(McpGroup.name == "everyone"))
        ).scalar_one()
        admin = (await session.execute(select(User).where(User.username == "admin"))).scalar_one()
        await session.merge(McpGroupMember(group_id=everyone.id, user_id=admin.id))
        await session.merge(McpServerGroupGrant(server_id=server.id, group_id=everyone.id))
        await session.commit()
    tools = [
        _tool("netbox_device_by_role", "a" * 64, {"role": {"type": "string"}}, ["role"]),
        _tool("netbox_device_full", "b" * 64, {"identifier": {"type": "string"}}, ["identifier"]),
    ]
    monkeypatch.setattr(
        "app.integrations.mcp_service.discover_tools", AsyncMock(return_value=tools)
    )
    calls = []

    async def invoke(server, tool, arguments):
        calls.append((tool.name, arguments))
        if tool.name == "netbox_device_by_role":
            # Summary rows may deliberately omit details needed for import.
            structured = {
                "devices": [
                    {key: value for key, value in row.items() if key != "primary_ip4"}
                    if row.get("needs_detail")
                    else row
                    for row in rows
                ]
            }
        else:
            row = next(row for row in rows if row["name"] == arguments["identifier"])
            structured = {"device": {**row, "platform": None}}
        return {"success": True, "data": {"structured": structured}}

    monkeypatch.setattr("app.inventory.netbox_import.invoke_tool", invoke)
    return calls


async def test_chat_preview_confirm_imports_without_credentials_or_device_access(
    client, monkeypatch
):
    rows = [
        {
            "id": 42,
            "name": "NB-SW-01",
            "primary_ip4": {"address": "10.250.1.10/24"},
            "device_type": {"model": "C9200", "manufacturer": {"name": "Cisco"}},
            "platform": {"slug": "iosxe"},
            "role": {"slug": "access-switch"},
            "site": {"name": "NetBox Lab"},
        },
        {
            "id": 43,
            "needs_detail": True,
            "primary_ip4": {"address": "10.250.1.11/24"},
            "name": "NB-SW-02",
            "role": {"slug": "access-switch"},
            "device_type": {"model": "C9200", "manufacturer": {"name": "Cisco"}},
            "platform": {"slug": "iosxe"},
        },
    ]
    calls = await _netbox(client, monkeypatch, rows)
    chat = (await client.post("/api/v1/chat/sessions")).json()
    created = await client.post(
        f"/api/v1/chat/sessions/{chat['id']}/messages",
        json={"content": "Import switches from NetBox"},
    )
    assert created.status_code == 201, created.text
    task = await _wait(client, created.json()["task"]["id"])
    assert task["status"] == "SUCCESS", (task.get("error_code"), task.get("error_message"))
    results = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()["items"]
    preview = results[0]["data"]
    assert preview["new_count"] == 2
    assert preview["credential_profile_assigned"] is False
    assert preview["device_connections_attempted"] is False
    assert "owner_user_id" not in preview
    assert all("device" not in item for item in preview["candidates"])
    assert calls[0] == ("netbox_device_by_role", {"role": "switch"})
    assert calls[1][0] == "netbox_device_full"
    assert (await client.get("/api/v1/devices?search=NB-SW")).json()["page"]["total"] == 0

    confirmed = await client.post(
        f"/api/v1/chat/sessions/{chat['id']}/messages",
        json={"content": "Confirm NetBox import"},
    )
    confirm_task = await _wait(client, confirmed.json()["task"]["id"])
    assert confirm_task["status"] == "SUCCESS", confirm_task
    devices = (await client.get("/api/v1/devices?search=NB-SW")).json()
    assert devices["page"]["total"] == 2
    async with get_sessionmaker()() as session:
        imported = list(
            (await session.execute(select(Device).where(Device.hostname.like("NB-SW-%")))).scalars()
        )
        assert len(imported) == 2
        assert all(device.credential_profile_id is None for device in imported)
        assert all(device.connectivity_status == "UNKNOWN" for device in imported)
        assert all(device.last_seen_at is None for device in imported)
        preview_record = await session.get(NetboxImportPreview, uuid.UUID(preview["preview_id"]))
        assert preview_record.consumed_at is not None
    replay = await client.post(
        "/api/v1/devices/netbox-import/confirm", json={"preview_id": preview["preview_id"]}
    )
    replay_task = await _wait(client, replay.json()["id"])
    assert replay_task["error_code"] == "TASK_STATE_CONFLICT"
    assert (await client.get("/api/v1/devices?search=NB-SW")).json()["page"]["total"] == 2


async def test_firewall_only_preview_reads_firewall_role_and_imports_ftd(client, monkeypatch):
    rows = [
        {
            "id": 10686,
            "name": "NB-FTD-01",
            "primary_ip4": {"address": "10.250.3.10/32"},
            "device_type": {
                "model": "Cisco Secure Firewall 3110 Threat Defense",
                "display": "Cisco Secure Firewall 3110 Threat Defense",
                "manufacturer": {"name": "Cisco"},
            },
            "platform": None,
            "role": {"slug": "firewall", "name": "Firewall"},
            "site": {"name": "NetBox Lab"},
        },
        {
            "id": 10687,
            "name": "NB-SRV-01",
            "primary_ip4": {"address": "10.250.3.11/32"},
            "device_type": {"model": "HPE DL380 G10", "manufacturer": {"name": "HPE"}},
            "platform": None,
            "role": {"slug": "server", "name": "Server"},
            "site": {"name": "NetBox Lab"},
        },
    ]
    calls = await _netbox(client, monkeypatch, rows)
    queued = await client.post(
        "/api/v1/devices/netbox-import/preview", json={"device_kind": "firewall"}
    )
    assert queued.status_code == 202, queued.text
    task = await _wait(client, queued.json()["id"])
    assert task["status"] == "SUCCESS", (task.get("error_code"), task.get("error_message"))
    preview = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()["items"][0]["data"]
    assert calls == [("netbox_device_by_role", {"role": "firewall"})]
    assert preview["device_kind"] == "firewall"
    assert preview["new_count"] == 1
    assert [item["hostname"] for item in preview["candidates"]] == ["NB-FTD-01"]
    candidate = preview["candidates"][0]
    assert candidate["platform"] == "ftd"
    assert candidate["device_type"] == "firewall"
    assert (await client.get("/api/v1/devices?search=NB-FTD")).json()["page"]["total"] == 0

    confirmed = await client.post(
        "/api/v1/devices/netbox-import/confirm", json={"preview_id": preview["preview_id"]}
    )
    confirm_task = await _wait(client, confirmed.json()["id"])
    assert confirm_task["status"] == "SUCCESS", confirm_task
    devices = (await client.get("/api/v1/devices?search=NB-FTD-01")).json()
    assert devices["page"]["total"] == 1
    device = devices["items"][0]
    assert device["vendor"] == "cisco"
    assert device["platform"] == "ftd"
    assert device["device_type"] == "firewall"
    assert device["transport"] == {"type": "ssh", "port": 22}
    assert device["credential_profile_id"] is None


async def test_ftd_kind_preview_imports_ftds_ssh_and_fmc_https(client, monkeypatch):
    rows = [
        {
            "id": 10686,
            "name": "Afra-FTD-01",
            "primary_ip4": {"address": "192.168.19.2/32"},
            "device_type": {
                "model": "Cisco Secure Firewall 3110 Threat Defense",
                "display": "Cisco Secure Firewall 3110 Threat Defense",
                "manufacturer": {"name": "Cisco"},
            },
            "platform": None,
            "role": {"slug": "firewall", "name": "Firewall"},
            "site": {"name": "Afranet"},
            "custom_fields": {"ftd_fmc": "192.168.16.143"},
        },
        {
            "id": 10687,
            "name": "Branch-FGT-01",
            "primary_ip4": {"address": "192.168.50.1/32"},
            "device_type": {"model": "FortiGate 60F", "manufacturer": {"name": "Fortinet"}},
            "platform": None,
            "role": {"slug": "firewall", "name": "Firewall"},
            "site": {"name": "Branch"},
        },
    ]
    await _netbox(client, monkeypatch, rows, extra_tools=("netbox_ip_full",))
    tools = [
        _tool("netbox_device_by_role", "a" * 64, {"role": {"type": "string"}}, ["role"]),
        _tool("netbox_device_full", "b" * 64, {"identifier": {"type": "string"}}, ["identifier"]),
        _tool("netbox_ip_full", "c" * 64, {"address": {"type": "string"}}, ["address"]),
    ]
    monkeypatch.setattr(
        "app.integrations.mcp_service.discover_tools", AsyncMock(return_value=tools)
    )

    async def invoke(server, tool, arguments):
        if tool.name == "netbox_device_by_role":
            return {"success": True, "data": {"structured": {"devices": rows}}}
        if tool.name == "netbox_ip_full":
            return {
                "success": True,
                "data": {
                    "structured": {
                        "ip_records": [
                            {
                                "address": "192.168.16.143/32",
                                "assigned_object": {
                                    "virtual_machine": {"id": 354, "name": "Cisco-FMC"}
                                },
                            }
                        ],
                        "prefix": {"scope": {"name": "Afranet"}},
                    }
                },
            }
        return {"success": True, "data": {"structured": {}}}

    monkeypatch.setattr("app.inventory.netbox_import.invoke_tool", invoke)

    queued = await client.post(
        "/api/v1/devices/netbox-import/preview", json={"device_kind": "ftd"}
    )
    assert queued.status_code == 202, queued.text
    task = await _wait(client, queued.json()["id"])
    assert task["status"] == "SUCCESS", (task.get("error_code"), task.get("error_message"))
    preview = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()["items"][0]["data"]
    assert [c["hostname"] for c in preview["candidates"]] == ["Afra-FTD-01", "Cisco-FMC"]

    confirmed = await client.post(
        "/api/v1/devices/netbox-import/confirm", json={"preview_id": preview["preview_id"]}
    )
    confirm_task = await _wait(client, confirmed.json()["id"])
    assert confirm_task["status"] == "SUCCESS", confirm_task

    ftd = (await client.get("/api/v1/devices?search=Afra-FTD-01")).json()["items"][0]
    assert ftd["platform"] == "ftd"
    assert ftd["transport"] == {"type": "ssh", "port": 22}

    fmc = (await client.get("/api/v1/devices?search=Cisco-FMC")).json()["items"][0]
    assert fmc["platform"] == "fmc"
    assert fmc["device_type"] == "management"
    assert fmc["transport"] == {"type": "https", "port": 443}
    assert fmc["site"]["name"] == "Afranet"


async def test_preview_accepts_100_candidates_and_rejects_101(client, monkeypatch):
    allowed = [
        {
            "id": 1000 + index,
            "name": f"NB-LIMIT-100-{index:03d}",
            "primary_ip4": f"10.250.8.{index + 10}/24",
            "manufacturer": "Cisco",
            "platform": "iosxe",
            "role": "access",
        }
        for index in range(100)
    ]
    await _netbox(client, monkeypatch, allowed)
    queued = await client.post("/api/v1/devices/netbox-import/preview")
    task = await _wait(client, queued.json()["id"])
    assert task["status"] == "SUCCESS", (task.get("error_code"), task.get("error_message"))
    preview = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()["items"][0]["data"]
    assert preview["new_count"] == 100

    rejected = [
        {
            "id": 2000 + index,
            "name": f"NB-LIMIT-101-{index:03d}",
            "primary_ip4": f"10.250.9.{index + 10}/24",
            "manufacturer": "Cisco",
            "platform": "iosxe",
            "role": "access",
        }
        for index in range(101)
    ]
    await _netbox(client, monkeypatch, rejected)
    queued = await client.post("/api/v1/devices/netbox-import/preview")
    task = await _wait(client, queued.json()["id"])
    assert task["status"] == "FAILED", task
    assert task["error_message"] is not None
    assert "more than 100 devices" in task["error_message"]
    assert (await client.get("/api/v1/devices?search=NB-LIMIT-101")).json()["page"]["total"] == 0


async def test_preview_rejects_unknown_device_kind(client):
    response = await client.post(
        "/api/v1/devices/netbox-import/preview", json={"device_kind": "printer"}
    )
    assert response.status_code == 422


async def test_router_preview_imports_mikrotik_router_and_reports_others_unsupported(
    client, monkeypatch
):
    rows = [
        {
            "id": 31001,
            "name": "CCR-HQ-01",
            "primary_ip4": {"address": "10.250.9.10/24"},
            "device_type": {
                "model": "CCR1016-12G",
                "manufacturer": {"name": "MikroTik"},
            },
            "platform": {"slug": "routeros"},
            "role": {"slug": "router", "name": "Router"},
            "site": {"name": "NetBox Lab"},
        },
        {
            "id": 31002,
            "name": "RTR-JUNOS-01",
            "primary_ip4": {"address": "10.250.9.11/24"},
            "device_type": {
                "model": "MX204",
                "manufacturer": {"name": "Juniper"},
            },
            "platform": {"slug": "junos"},
            "role": {"slug": "router", "name": "Router"},
            "site": {"name": "NetBox Lab"},
        },
        {
            "id": 31003,
            "name": "CCR-NO-IP",
            "primary_ip4": None,
            "device_type": {
                "model": "CCR1016-12G",
                "manufacturer": {"name": "MikroTik"},
            },
            "platform": {"slug": "routeros"},
            "role": {"slug": "router", "name": "Router"},
            "site": {"name": "NetBox Lab"},
        },
    ]
    calls = await _netbox(client, monkeypatch, rows)
    queued = await client.post(
        "/api/v1/devices/netbox-import/preview", json={"device_kind": "router"}
    )
    assert queued.status_code == 202, queued.text
    task = await _wait(client, queued.json()["id"])
    assert task["status"] == "SUCCESS", (task.get("error_code"), task.get("error_message"))
    preview = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()["items"][0][
        "data"
    ]
    assert calls[0] == ("netbox_device_by_role", {"role": "router"})
    assert preview["device_kind"] == "router"
    assert preview["new_count"] == 1
    assert preview["unsupported_count"] == 2
    candidates = {item["hostname"]: item for item in preview["candidates"]}
    assert candidates["CCR-HQ-01"]["platform"] == "routeros"
    assert candidates["CCR-HQ-01"]["device_type"] == "router"
    assert candidates["CCR-HQ-01"]["role"] == "edge"
    assert candidates["RTR-JUNOS-01"]["status"] == "unsupported"
    assert candidates["CCR-NO-IP"]["status"] == "unsupported"

    confirmed = await client.post(
        "/api/v1/devices/netbox-import/confirm", json={"preview_id": preview["preview_id"]}
    )
    confirm_task = await _wait(client, confirmed.json()["id"])
    assert confirm_task["status"] == "SUCCESS", confirm_task
    device = (await client.get("/api/v1/devices?search=CCR-HQ-01")).json()["items"][0]
    assert device["vendor"] == "mikrotik"
    assert device["platform"] == "routeros"
    assert device["device_type"] == "router"
    assert device["role"] == "edge"
    assert device["transport"] == {"type": "ssh", "port": 22}
    assert device["credential_profile_id"] is None


async def test_preview_conflicts_and_expiry_never_overwrite_inventory(client, monkeypatch):
    existing = await client.post(
        "/api/v1/devices",
        json={
            "hostname": "EXISTING-SW",
            "management_ip": "10.250.2.10",
            "vendor": "cisco",
            "platform": "iosxe",
            "device_type": "switch",
        },
    )
    assert existing.status_code == 201, existing.text
    rows = [
        {
            "id": 50,
            "name": "EXISTING-SW",
            "primary_ip4": "10.250.2.99/24",
            "manufacturer": "Cisco",
            "platform": "iosxe",
            "role": "access",
        },
        {
            "id": 51,
            "name": "EXPIRED-SW",
            "primary_ip4": "10.250.2.11/24",
            "manufacturer": "Cisco",
            "platform": "iosxe",
            "role": "access",
        },
    ]
    await _netbox(client, monkeypatch, rows)
    queued = await client.post("/api/v1/devices/netbox-import/preview")
    assert queued.status_code == 202, queued.text
    task = await _wait(client, queued.json()["id"])
    preview = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()["items"][0]["data"]
    assert preview["conflict_count"] == 1
    assert preview["new_count"] == 1
    async with get_sessionmaker()() as session:
        preview_record = await session.get(NetboxImportPreview, uuid.UUID(preview["preview_id"]))
        preview_record.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await session.commit()
    confirmed = await client.post(
        "/api/v1/devices/netbox-import/confirm", json={"preview_id": preview["preview_id"]}
    )
    expired = await _wait(client, confirmed.json()["id"])
    assert expired["status"] == "FAILED"
    assert expired["error_code"] == "TASK_STATE_CONFLICT"
    assert (await client.get("/api/v1/devices?search=EXPIRED-SW")).json()["page"]["total"] == 0
    original = (await client.get(f"/api/v1/devices/{existing.json()['id']}")).json()
    assert original["management_ip"] == "10.250.2.10"


async def test_chat_import_requires_inventory_create_permission(client, monkeypatch):
    from app.core.auth import hash_password
    from app.models.rbac import User

    username = f"netbox-viewer-{uuid.uuid4().hex[:6]}"
    async with get_sessionmaker()() as session:
        session.add(
            User(
                username=username,
                password_hash=hash_password("viewer-password"),
                display_name="Viewer",
            )
        )
        await session.commit()
        user = (await session.execute(select(User).where(User.username == username))).scalar_one()
        from app.models.rbac import Role, UserRole

        role = (await session.execute(select(Role).where(Role.name == "viewer"))).scalar_one()
        session.add(UserRole(user_id=user.id, role_id=role.id))
        await session.commit()
    token = (
        await client.post(
            "/api/v1/auth/login", json={"username": username, "password": "viewer-password"}
        )
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert (
        await client.post("/api/v1/devices/netbox-import/preview", headers=headers)
    ).status_code == 403
    chat = await client.post("/api/v1/chat/sessions", headers=headers)
    assert chat.status_code == 403


async def test_preview_owner_and_execution_permissions_are_enforced(client, monkeypatch):
    await _netbox(
        client,
        monkeypatch,
        [
            {
                "id": 70,
                "name": "OWNER-SW",
                "primary_ip4": "10.250.4.10/24",
                "manufacturer": "Cisco",
                "platform": "iosxe",
                "role": "access",
            }
        ],
    )
    other = await client.post(
        "/api/v1/users",
        json={
            "username": "other-netbox-admin",
            "password": "other-password",
            "roles": ["admin"],
        },
    )
    assert other.status_code == 201, other.text
    other_token = (
        await client.post(
            "/api/v1/auth/login",
            json={"username": "other-netbox-admin", "password": "other-password"},
        )
    ).json()["access_token"]
    other_headers = {"Authorization": f"Bearer {other_token}"}
    queued = await client.post("/api/v1/devices/netbox-import/preview")
    preview_task = await _wait(client, queued.json()["id"])
    preview = (await client.get(f"/api/v1/tasks/{preview_task['id']}/results")).json()["items"][0][
        "data"
    ]
    denied = await client.post(
        "/api/v1/devices/netbox-import/confirm",
        headers=other_headers,
        json={"preview_id": preview["preview_id"]},
    )
    denied_task = await _wait(client, denied.json()["id"])
    assert denied_task["status"] == "FAILED"
    assert denied_task["error_code"] == "PERMISSION_DENIED"
    assert (await client.get("/api/v1/devices?search=OWNER-SW")).json()["page"]["total"] == 0

    from app.execution.runner import get_runner
    from app.inventory.netbox_import_tasks import create_netbox_import_task
    from app.models.rbac import Permission, RolePermission

    async with get_sessionmaker()() as session:
        admin = (await session.execute(select(User).where(User.username == "admin"))).scalar_one()
        permission = (
            await session.execute(select(Permission).where(Permission.name == "device.create"))
        ).scalar_one()
        task = await create_netbox_import_task(
            session,
            get_runner(),
            CurrentUser(admin, {"device.create", "mcp.invoke", "mcp.use"}),
            preview_id=uuid.UUID(preview["preview_id"]),
        )
        await session.execute(
            delete(RolePermission).where(RolePermission.permission_id == permission.id)
        )
        await session.commit()
    revoked_task = await _wait(client, task.id)
    assert revoked_task["status"] == "FAILED"
    assert revoked_task["error_code"] == "PERMISSION_DENIED"
    assert (await client.get("/api/v1/devices?search=OWNER-SW")).json()["page"]["total"] == 0


async def test_duplicate_netbox_hostnames_and_ips_are_not_imported(client, monkeypatch):
    rows = [
        {
            "id": 80,
            "name": "BATCH-SW",
            "primary_ip4": "10.250.5.10/24",
            "manufacturer": "Cisco",
            "platform": "iosxe",
            "role": "access",
        },
        {
            "id": 81,
            "name": "batch-sw",
            "primary_ip4": "10.250.5.11/24",
            "manufacturer": "Cisco",
            "platform": "iosxe",
            "role": "access",
        },
        {
            "id": 82,
            "name": "BATCH-SW-03",
            "primary_ip4": "10.250.5.10/24",
            "manufacturer": "Cisco",
            "platform": "iosxe",
            "role": "access",
        },
    ]
    await _netbox(client, monkeypatch, rows)
    queued = await client.post("/api/v1/devices/netbox-import/preview")
    task = await _wait(client, queued.json()["id"])
    preview = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()["items"][0]["data"]
    assert preview["new_count"] == 1
    assert preview["conflict_count"] == 2
    assert all("duplicates NetBox record" in row["reason"] for row in preview["candidates"][1:])
    stale = await client.post(
        "/api/v1/devices",
        json={
            "hostname": "BATCH-SW-NEW",
            "management_ip": "10.250.5.10",
            "vendor": "cisco",
            "platform": "iosxe",
            "device_type": "switch",
        },
    )
    assert stale.status_code == 201, stale.text
    confirmed = await client.post(
        "/api/v1/devices/netbox-import/confirm", json={"preview_id": preview["preview_id"]}
    )
    confirmation = await _wait(client, confirmed.json()["id"])
    assert confirmation["status"] == "SUCCESS"
    result = (await client.get(f"/api/v1/tasks/{confirmation['id']}/results")).json()["items"][0]
    assert result["status"] == "SUCCESS"
    assert result["data"]["created_count"] == 0
    assert result["data"]["skipped_count"] == 1
    devices = (await client.get("/api/v1/devices?search=BATCH-SW")).json()
    assert devices["page"]["total"] == 1
    assert devices["items"][0]["hostname"] == "BATCH-SW-NEW"


async def test_scheduled_collection_skips_credential_less_devices(client):
    device = await client.post(
        "/api/v1/devices",
        json={
            "hostname": "NO-CREDENTIALS-SW",
            "management_ip": "10.250.6.10",
            "vendor": "cisco",
            "platform": "iosxe",
            "device_type": "switch",
        },
    )
    assert device.status_code == 201
    from app.inventory.collector import StateCollector

    async with get_sessionmaker()() as session:
        collect = AsyncMock(return_value=False)
        collector = StateCollector(session)
        collector._collect_device = collect
        run = await collector.collect_all(trigger="scheduled")
        hostnames = [call.args[0].hostname for call in collect.await_args_list]
        assert "NO-CREDENTIALS-SW" not in hostnames
        assert run.devices_total == len(hostnames)


async def test_per_row_create_failure_reports_partial_and_preserves_created_rows(
    client, monkeypatch
):
    from app.core.errors import ValidationFailedError
    from app.inventory.netbox_import_tasks import _confirm_preview
    from app.inventory.service import InventoryService

    async with get_sessionmaker()() as session:
        admin = (await session.execute(select(User).where(User.username == "admin"))).scalar_one()
        server = (
            await session.execute(select(McpServer).where(McpServer.name == "netbox"))
        ).scalar_one()
        preview_id = uuid.uuid4()
        rows = [
            {
                "source_id": str(index),
                "hostname": hostname,
                "management_ip": ip,
                "status": "new",
                "reason": "Ready to import without a credential profile.",
                "device": {
                    "hostname": hostname,
                    "management_ip": ip,
                    "vendor": "cisco",
                    "platform": "iosxe",
                    "device_type": "switch",
                    "credential_profile_id": None,
                },
            }
            for index, (hostname, ip) in enumerate(
                [("PARTIAL-OK", "10.250.7.10"), ("PARTIAL-FAIL", "10.250.7.11")]
            )
        ]
        session.add(
            NetboxImportPreview(
                id=preview_id,
                owner_user_id=admin.id,
                source_server_id=server.id,
                source_tool="netbox_device_by_role",
                candidates_json=rows,
                expires_at=datetime.now(UTC) + timedelta(minutes=30),
                created_at=datetime.now(UTC),
            )
        )
        await session.commit()
        original = InventoryService.create_device

        async def create_one(self, data):
            if data["hostname"] == "PARTIAL-FAIL":
                raise ValidationFailedError("Simulated inventory create rejection.")
            return await original(self, data)

        monkeypatch.setattr(InventoryService, "create_device", create_one)
        _, result = await _confirm_preview(
            session, CurrentUser(admin, {"device.create", "mcp.invoke", "mcp.use"}), preview_id
        )
        assert result["status"] == "partial"
        assert result["created_count"] == 1
        assert result["failed_count"] == 1
        assert result["failed"][0]["hostname"] == "PARTIAL-FAIL"
        assert (
            await session.execute(select(Device).where(Device.hostname == "PARTIAL-OK"))
        ).scalar_one()


async def test_server_kind_preview_reads_server_role_and_imports_hpe_ilo(client, monkeypatch):
    rows = [
        {
            "id": 201,
            "name": "NB-SRV-01",
            "primary_ip4": {"address": "10.250.4.10/24"},
            "device_type": {
                "model": "ProLiant DL380 Gen10",
                "manufacturer": {"name": "HPE"},
            },
            "platform": None,
            "role": {"slug": "server", "name": "Server"},
            "site": {"name": "NetBox Lab"},
        },
        {
            "id": 202,
            "name": "NB-SRV-DELL",
            "primary_ip4": {"address": "10.250.4.11/24"},
            "device_type": {
                "model": "PowerEdge R740",
                "manufacturer": {"name": "Dell"},
            },
            "platform": None,
            "role": {"slug": "server", "name": "Server"},
            "site": {"name": "NetBox Lab"},
        },
    ]
    calls = await _netbox(client, monkeypatch, rows)
    queued = await client.post(
        "/api/v1/devices/netbox-import/preview", json={"device_kind": "server"}
    )
    assert queued.status_code == 202, queued.text
    task = await _wait(client, queued.json()["id"])
    assert task["status"] == "SUCCESS", (task.get("error_code"), task.get("error_message"))
    preview = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()["items"][0]["data"]
    assert calls == [("netbox_device_by_role", {"role": "server"})]
    assert preview["device_kind"] == "server"
    assert preview["new_count"] == 1
    assert preview["unsupported_count"] == 1
    candidate = next(item for item in preview["candidates"] if item["hostname"] == "NB-SRV-01")
    assert candidate["vendor"] == "hpe"
    assert candidate["platform"] == "ilo"
    assert candidate["device_type"] == "server"
    assert candidate["role"] == "server"
    assert (await client.get("/api/v1/devices?search=NB-SRV")).json()["page"]["total"] == 0

    confirmed = await client.post(
        "/api/v1/devices/netbox-import/confirm", json={"preview_id": preview["preview_id"]}
    )
    confirm_task = await _wait(client, confirmed.json()["id"])
    assert confirm_task["status"] == "SUCCESS", confirm_task
    devices = (await client.get("/api/v1/devices?search=NB-SRV-01")).json()
    assert devices["page"]["total"] == 1
    device = devices["items"][0]
    assert device["vendor"] == "hpe"
    assert device["platform"] == "ilo"
    assert device["device_type"] == "server"
    assert device["role"] == "server"
    assert device["transport"] == {"type": "https", "port": 443}
    assert device["credential_profile_id"] is None


async def test_storage_kind_preview_reads_storage_role_and_imports_hpe_msa(
    client, monkeypatch
):
    rows = [
        {
            "id": 301,
            "name": "NB-SAN-01",
            "primary_ip4": {"address": "10.250.11.10/24"},
            "device_type": {
                "model": "HPE MSA 2050 SAN",
                "manufacturer": {"name": "HPE"},
            },
            "platform": None,
            "role": {"slug": "storage", "name": "Storage"},
            "site": {"name": "NetBox Lab"},
        },
        {
            "id": 302,
            "name": "NB-SAN-ENC",
            "primary_ip4": {"address": "10.250.11.11/24"},
            "device_type": {
                "model": "HPE MSA D2700",
                "manufacturer": {"name": "HPE"},
            },
            "platform": None,
            "role": {"slug": "storage", "name": "Storage"},
            "site": {"name": "NetBox Lab"},
        },
        {
            "id": 303,
            "name": "NB-SAN-2062",
            "primary_ip4": {"address": "10.250.11.12/24"},
            "device_type": {
                "model": "HPE MSA 2062",
                "manufacturer": {"name": "HPE"},
            },
            "platform": None,
            "role": {"slug": "storage", "name": "Storage"},
            "site": {"name": "NetBox Lab"},
        },
        {
            "id": 304,
            "name": "NB-SAN-DELL",
            "primary_ip4": {"address": "10.250.11.13/24"},
            "device_type": {
                "model": "PowerVault ME5",
                "manufacturer": {"name": "Dell"},
            },
            "platform": None,
            "role": {"slug": "storage", "name": "Storage"},
            "site": {"name": "NetBox Lab"},
        },
    ]
    calls = await _netbox(client, monkeypatch, rows)
    queued = await client.post(
        "/api/v1/devices/netbox-import/preview", json={"device_kind": "storage"}
    )
    assert queued.status_code == 202, queued.text
    task = await _wait(client, queued.json()["id"])
    assert task["status"] == "SUCCESS", (task.get("error_code"), task.get("error_message"))
    preview = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()["items"][0]["data"]
    assert calls == [("netbox_device_by_role", {"role": "storage"})]
    assert preview["device_kind"] == "storage"
    assert preview["new_count"] == 1
    assert preview["unsupported_count"] == 3
    candidate = next(item for item in preview["candidates"] if item["hostname"] == "NB-SAN-01")
    assert candidate["vendor"] == "hpe"
    assert candidate["platform"] == "msa"
    assert candidate["device_type"] == "storage"
    assert candidate["role"] == "storage"
    enclosure = next(
        item for item in preview["candidates"] if item["hostname"] == "NB-SAN-ENC"
    )
    assert enclosure["status"] == "unsupported"
    assert "enclosure" in enclosure["reason"].lower()
    assert (await client.get("/api/v1/devices?search=NB-SAN-01")).json()["page"]["total"] == 0

    confirmed = await client.post(
        "/api/v1/devices/netbox-import/confirm", json={"preview_id": preview["preview_id"]}
    )
    confirm_task = await _wait(client, confirmed.json()["id"])
    assert confirm_task["status"] == "SUCCESS", confirm_task
    devices = (await client.get("/api/v1/devices?search=NB-SAN-01")).json()
    assert devices["page"]["total"] == 1
    device = devices["items"][0]
    assert device["vendor"] == "hpe"
    assert device["platform"] == "msa"
    assert device["device_type"] == "storage"
    assert device["role"] == "storage"
    assert device["transport"] == {"type": "https", "port": 443}
    assert device["credential_profile_id"] is None


async def test_camera_kind_preview_reads_camera_role_and_imports_hikvision_and_dahua(
    client, monkeypatch
):
    rows = [
        {
            "id": 401,
            "name": "NB-CAM-HIK-01",
            "primary_ip4": {"address": "10.250.12.20/24"},
            "device_type": {
                "model": "DS-2CD2143G2-I",
                "manufacturer": {"name": "Hikvision"},
            },
            "platform": None,
            "role": {"slug": "camera", "name": "Camera"},
            "site": {"name": "NetBox Lab"},
        },
        {
            "id": 402,
            "name": "NB-CAM-DH-01",
            "primary_ip4": {"address": "10.250.12.21/24"},
            "device_type": {
                "model": "IPC-HFW2431S-S-S2",
                "manufacturer": {"name": "Dahua"},
            },
            "platform": None,
            "role": {"slug": "camera", "name": "Camera"},
            "site": {"name": "NetBox Lab"},
        },
        {
            "id": 403,
            "name": "NB-NVR-HIK-01",
            "primary_ip4": {"address": "10.250.12.22/24"},
            "device_type": {
                "model": "DS-7608NI-K2",
                "manufacturer": {"name": "Hikvision"},
            },
            "platform": None,
            "role": {"slug": "camera", "name": "Camera"},
            "site": {"name": "NetBox Lab"},
        },
        {
            "id": 404,
            "name": "NB-CAM-AXIS-01",
            "primary_ip4": {"address": "10.250.12.23/24"},
            "device_type": {"model": "P3265-LVE", "manufacturer": {"name": "Axis"}},
            "platform": None,
            "role": {"slug": "camera", "name": "Camera"},
            "site": {"name": "NetBox Lab"},
        },
        {
            "id": 405,
            "name": "NB-CAM-NOIP-01",
            "primary_ip4": None,
            "device_type": {
                "model": "DS-2CD2143G2-I",
                "manufacturer": {"name": "Hikvision"},
            },
            "platform": None,
            "role": {"slug": "camera", "name": "Camera"},
            "site": {"name": "NetBox Lab"},
        },
        {
            "id": 406,
            "name": "NB-NVR-HIK-VALID",
            "primary_ip4": {"address": "10.250.12.24/24"},
            "device_type": {
                "model": "DS-7608NI-K2",
                "manufacturer": {"name": "Hikvision"},
            },
            "platform": None,
            "role": {"slug": "nvr", "name": "NVR"},
            "site": {"name": "NetBox Lab"},
        },
        {
            "id": 407,
            "name": "NB-CAM-LINK-01",
            "primary_ip4": {"address": "10.250.12.25/24"},
            "custom_fields": {"nvr_hostname": "NB-NVR-HIK-VALID"},
            "device_type": {
                "model": "DS-2DE4425IW-DE",
                "manufacturer": {"name": "Hikvision"},
            },
            "platform": None,
            "role": {"slug": "camera", "name": "Camera"},
            "site": {"name": "NetBox Lab"},
        },
    ]
    calls = await _netbox(client, monkeypatch, rows)
    queued = await client.post(
        "/api/v1/devices/netbox-import/preview", json={"device_kind": "camera"}
    )
    assert queued.status_code == 202, queued.text
    task = await _wait(client, queued.json()["id"])
    assert task["status"] == "SUCCESS", (task.get("error_code"), task.get("error_message"))
    preview = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()["items"][0][
        "data"
    ]
    assert calls[0] == ("netbox_device_by_role", {"role": "camera"})
    assert ("netbox_device_full", {"identifier": "NB-CAM-NOIP-01"}) in calls
    assert preview["device_kind"] == "camera"
    assert preview["new_count"] == 3
    assert preview["unsupported_count"] == 3
    candidates = {item["hostname"]: item for item in preview["candidates"]}
    assert candidates["NB-CAM-HIK-01"]["vendor"] == "hikvision"
    assert candidates["NB-CAM-HIK-01"]["platform"] == "isapi"
    assert candidates["NB-CAM-HIK-01"]["device_type"] == "camera"
    assert candidates["NB-CAM-HIK-01"]["role"] == "camera"
    assert candidates["NB-CAM-DH-01"]["vendor"] == "dahua"
    assert candidates["NB-CAM-DH-01"]["platform"] == "dahua"
    assert candidates["NB-NVR-HIK-01"]["status"] == "unsupported"
    assert candidates["NB-CAM-AXIS-01"]["status"] == "unsupported"
    assert candidates["NB-CAM-NOIP-01"]["status"] == "unsupported"
    assert candidates["NB-CAM-LINK-01"]["nvr_hostname"] == "NB-NVR-HIK-VALID"

    nvr_queued = await client.post(
        "/api/v1/devices/netbox-import/preview", json={"device_kind": "nvr"}
    )
    assert nvr_queued.status_code == 202, nvr_queued.text
    nvr_task = await _wait(client, nvr_queued.json()["id"])
    assert nvr_task["status"] == "SUCCESS", nvr_task
    nvr_preview = (await client.get(f"/api/v1/tasks/{nvr_task['id']}/results")).json()[
        "items"
    ][0]["data"]
    assert ("netbox_device_by_role", {"role": "nvr"}) in calls
    assert nvr_preview["device_kind"] == "nvr"
    assert nvr_preview["new_count"] == 1
    nvr_candidates = {item["hostname"]: item for item in nvr_preview["candidates"]}
    assert nvr_candidates["NB-NVR-HIK-VALID"]["vendor"] == "hikvision"
    assert nvr_candidates["NB-NVR-HIK-VALID"]["platform"] == "nvr"
    assert nvr_candidates["NB-NVR-HIK-VALID"]["device_type"] == "nvr"
    assert nvr_candidates["NB-NVR-HIK-VALID"]["role"] == "nvr"
    nvr_confirmed = await client.post(
        "/api/v1/devices/netbox-import/confirm",
        json={"preview_id": nvr_preview["preview_id"]},
    )
    nvr_confirm_task = await _wait(client, nvr_confirmed.json()["id"])
    assert nvr_confirm_task["status"] == "SUCCESS", nvr_confirm_task

    confirmed = await client.post(
        "/api/v1/devices/netbox-import/confirm", json={"preview_id": preview["preview_id"]}
    )
    confirm_task = await _wait(client, confirmed.json()["id"])
    assert confirm_task["status"] == "SUCCESS", confirm_task
    hik = (await client.get("/api/v1/devices?search=NB-CAM-HIK-01")).json()["items"][0]
    assert hik["vendor"] == "hikvision"
    assert hik["platform"] == "isapi"
    assert hik["device_type"] == "camera"
    assert hik["role"] == "camera"
    assert hik["transport"] == {"type": "https", "port": 443}
    assert hik["credential_profile_id"] is None
    dahua = (await client.get("/api/v1/devices?search=NB-CAM-DH-01")).json()["items"][0]
    assert dahua["vendor"] == "dahua"
    assert dahua["platform"] == "dahua"
    assert dahua["device_type"] == "camera"
    assert dahua["role"] == "camera"
    nvr = (await client.get("/api/v1/devices?search=NB-NVR-HIK-VALID")).json()["items"][0]
    assert nvr["vendor"] == "hikvision"
    assert nvr["platform"] == "nvr"
    assert nvr["device_type"] == "nvr"
    assert nvr["role"] == "nvr"
    linked = (await client.get("/api/v1/devices?search=NB-CAM-LINK-01")).json()["items"][0]
    assert linked["device_type"] == "camera"

    nvr_impact = (await client.get(f"/api/v1/devices/{nvr['id']}/impact")).json()
    assert nvr_impact["affected_cameras"] == 1
    assert nvr_impact["cameras"][0]["hostname"] == "NB-CAM-LINK-01"
    camera_impact = (await client.get(f"/api/v1/devices/{linked['id']}/impact")).json()
    assert camera_impact["affected_nvrs"] == 1
    assert camera_impact["nvrs"][0]["hostname"] == "NB-NVR-HIK-VALID"


async def test_netbox_server_with_import_history_requires_disable_not_delete(client):
    async with get_sessionmaker()() as session:
        server_id = (
            await session.execute(select(McpServer.id).where(McpServer.name == "netbox"))
        ).scalar_one()
    response = await client.delete(f"/api/v1/mcp-servers/{server_id}")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "MCP_SERVER_HAS_HISTORY"
