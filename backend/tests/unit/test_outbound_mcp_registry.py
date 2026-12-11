"""Focused mock-only tests for the governed outbound MCP registry/task path."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.core.auth import CurrentUser
from app.core.enums import TaskStatus
from app.core.errors import ErrorCode, NetcomplyError, NotFoundError
from app.integrations.mcp_client import ExternalTool
from app.integrations.mcp_service import McpIntegrationService
from app.models.chat import TaskResult
from app.models.mcp import McpServer
from app.models.rbac import User
from app.tasks.external_mcp import (
    bounded_remote_value,
    create_external_task,
    execute_external_task,
)


def _actor(*permissions: str, authenticated: bool = True) -> CurrentUser:
    user = User(id=uuid4(), username="operator") if authenticated else None
    return CurrentUser(user, frozenset(permissions))


def _tool(*, name: str = "lookup", schema_hash: str = "a" * 64) -> ExternalTool:
    return ExternalTool(
        name=name,
        description="Read one external record",
        input_schema={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
        schema_hash=schema_hash,
    )


def _server(server_id, **overrides) -> McpServer:
    values = {
        "id": server_id,
        "name": "netbox",
        "url": "https://netbox.example/mcp",
        "enabled": True,
        "verify_tls": True,
        "encrypted_token": "ciphertext",
        "allowed_tools_json": ["lookup"],
    }
    values.update(overrides)
    return McpServer(**values)


def _patch_task_creator(monkeypatch) -> AsyncMock:
    from app.tasks.service import TaskService

    create = AsyncMock(return_value=SimpleNamespace(id=uuid4(), status="READY"))
    monkeypatch.setattr(TaskService, "create_explicit", create)
    return create


async def test_create_encrypts_token_and_serializes_without_secret(monkeypatch):
    monkeypatch.setattr(
        "app.core.config.get_settings", lambda: SimpleNamespace(is_development=False)
    )
    monkeypatch.setattr("app.integrations.mcp_service.encrypt", lambda value: f"encrypted:{value}")
    service = McpIntegrationService(SimpleNamespace(add=Mock(), flush=AsyncMock()))
    service.by_name = AsyncMock(side_effect=NotFoundError("missing"))
    service.audit.record = AsyncMock()
    service.set_groups = AsyncMock()
    actor = _actor("mcp.manage")

    server = await service.create(
        name="netbox",
        url="https://netbox.example/mcp",
        enabled=True,
        verify_tls=True,
        token="write-only-secret",
        allowed_tools=["lookup"],
        group_ids=[],
        actor=actor,
    )
    serialized = service.serialize(server)

    assert server.encrypted_token == "encrypted:write-only-secret"
    assert serialized["has_token"] is True
    encoded = json.dumps(serialized)
    assert "write-only-secret" not in encoded
    assert "encrypted:write-only-secret" not in encoded
    assert "bearer_token" not in serialized
    assert "encrypted_token" not in serialized


async def test_update_preserves_replaces_and_clears_write_only_token(monkeypatch):
    monkeypatch.setattr("app.integrations.mcp_service.encrypt", lambda value: f"encrypted:{value}")
    server_id = uuid4()
    server = _server(server_id)
    service = McpIntegrationService(SimpleNamespace())
    service.get = AsyncMock(return_value=server)
    service.audit.record = AsyncMock()
    actor = _actor("mcp.manage")

    await service.update(
        server_id,
        url=None,
        enabled=None,
        verify_tls=None,
        token=None,
        clear_token=False,
        allowed_tools=None,
        group_ids=None,
        actor=actor,
    )
    assert server.encrypted_token == "ciphertext"

    await service.update(
        server_id,
        url=None,
        enabled=None,
        verify_tls=None,
        token="replacement",
        clear_token=False,
        allowed_tools=None,
        group_ids=None,
        actor=actor,
    )
    assert server.encrypted_token == "encrypted:replacement"
    assert "encrypted:replacement" not in json.dumps(service.serialize(server))

    await service.update(
        server_id,
        url=None,
        enabled=None,
        verify_tls=None,
        token=None,
        clear_token=True,
        allowed_tools=None,
        group_ids=None,
        actor=actor,
    )
    assert server.encrypted_token is None
    assert service.serialize(server)["has_token"] is False


async def test_delete_preserves_registry_when_task_history_exists():
    server_id = uuid4()
    server = _server(server_id)
    session = AsyncMock()
    session.execute.return_value.scalar_one_or_none.return_value = object()
    service = McpIntegrationService(session)
    service.get = AsyncMock(return_value=server)
    service.audit.record = AsyncMock()

    with pytest.raises(NetcomplyError) as caught:
        await service.delete(server_id, _actor("mcp.manage"))

    assert caught.value.code == ErrorCode.MCP_SERVER_HAS_HISTORY
    session.delete.assert_not_called()
    service.audit.record.assert_not_awaited()


async def test_resolve_enforces_enabled_allowlist_and_pinned_schema(monkeypatch):
    discover = AsyncMock(return_value=[_tool(), _tool(name="other", schema_hash="b" * 64)])
    monkeypatch.setattr("app.integrations.mcp_service.discover_tools", discover)
    server_id = uuid4()
    server = _server(server_id)
    service = McpIntegrationService(SimpleNamespace())
    service.get = AsyncMock(return_value=server)
    service.has_access = AsyncMock(return_value=True)
    service.preference_enabled = AsyncMock(return_value=True)
    user_id = uuid4()

    async def resolve(name="lookup", schema_hash="a" * 64):
        return await service.resolve(
            server_id=server_id, name=name, schema_hash=schema_hash, user_id=user_id
        )

    resolved_server, resolved_tool = await resolve()
    assert resolved_server is server
    assert resolved_tool.name == "lookup"

    with pytest.raises(NetcomplyError) as changed:
        await resolve(schema_hash="c" * 64)
    assert changed.value.code == ErrorCode.MCP_TOOL_CHANGED

    with pytest.raises(NetcomplyError) as denied:
        await resolve(name="other", schema_hash="b" * 64)
    assert denied.value.code == ErrorCode.MCP_TOOL_NOT_ALLOWED

    server.enabled = False
    with pytest.raises(NetcomplyError) as disabled:
        await resolve()
    assert disabled.value.code == ErrorCode.MCP_SERVER_DISABLED


async def test_all_allowed_filters_disabled_and_unapproved_tools(monkeypatch):
    enabled = _server(uuid4())
    scalars = Mock()
    scalars.__iter__ = Mock(return_value=iter([enabled]))
    result = SimpleNamespace(scalars=lambda: scalars)
    session = AsyncMock()
    session.execute.return_value = result
    monkeypatch.setattr(
        "app.integrations.mcp_service.discover_tools",
        AsyncMock(return_value=[_tool(), _tool(name="not-approved", schema_hash="b" * 64)]),
    )

    service = McpIntegrationService(session)
    service.list = AsyncMock(return_value=[enabled])
    service.has_access = AsyncMock(return_value=True)
    service.any_group_access = AsyncMock(return_value={enabled.id})
    service.preference_map = AsyncMock(return_value={})

    catalog = await service.all_allowed(uuid4())
    assert [entry["capability"] for entry in catalog] == ["mcp:netbox/lookup"]
    assert all("encrypted_token" not in entry and "token" not in entry for entry in catalog)


@pytest.mark.parametrize("missing_hash", [True, False])
async def test_direct_creation_uses_one_nullable_target_and_rechecks_pin(
    monkeypatch, missing_hash: bool
):
    server_id = uuid4()
    server = _server(server_id)
    tool = _tool()
    service = McpIntegrationService(SimpleNamespace())
    service.get = AsyncMock(return_value=server)
    service.require_access = AsyncMock(return_value=server)
    service.preference_enabled = AsyncMock(return_value=True)
    service.resolve = AsyncMock(return_value=(server, tool))
    monkeypatch.setattr("app.tasks.external_mcp.McpIntegrationService", lambda session: service)
    monkeypatch.setattr(
        "app.integrations.mcp_client.discover_tools", AsyncMock(return_value=[tool])
    )
    create = _patch_task_creator(monkeypatch)
    actor = _actor("mcp.invoke")

    await create_external_task(
        SimpleNamespace(),
        object(),
        server_id=server_id,
        tool_name="lookup",
        arguments={"name": "dc-router"},
        schema_hash=None if missing_hash else "a" * 64,
        actor=actor,
    )

    kwargs = create.await_args.kwargs
    assert kwargs["task_type"] == "OBSERVE"
    assert kwargs["targets"] == {"devices": []}
    assert kwargs["requester_id"] == actor.id
    assert len(kwargs["actions"]) == 1
    action = kwargs["actions"][0]
    assert action["capability"] == "external.mcp.invoke"
    assert action["parameters"] == {
        "server_id": str(server_id),
        "server_name": "",
        "tool": "lookup",
        "schema_hash": "a" * 64,
        "arguments": {"name": "dc-router"},
    }
    assert kwargs["source_metadata"] == {"target_type": "mcp_server", "server_id": str(server_id)}
    if not missing_hash:
        service.resolve.assert_awaited_once_with(
            server_id=server_id, name="lookup", schema_hash="a" * 64, user_id=actor.id
        )
    service.preference_enabled.assert_awaited_once_with(
        actor.id, server_id
    ) if missing_hash else None
    assert service.require_access.await_count == int(missing_hash)


async def test_direct_creation_requires_actual_authenticated_invoke_user(monkeypatch):
    service = McpIntegrationService(AsyncMock())
    service.get = AsyncMock()
    service.resolve = AsyncMock(
        side_effect=AssertionError("registry access attempted without an authenticated user")
    )
    monkeypatch.setattr("app.tasks.external_mcp.McpIntegrationService", lambda session: service)
    create = _patch_task_creator(monkeypatch)

    with pytest.raises(NetcomplyError) as denied:
        await create_external_task(
            SimpleNamespace(),
            object(),
            server_id=uuid4(),
            tool_name="lookup",
            arguments={},
            schema_hash="a" * 64,
            actor=_actor("mcp.invoke", authenticated=False),
        )

    assert denied.value.code == ErrorCode.PERMISSION_DENIED
    service.get.assert_not_awaited()
    service.resolve.assert_not_awaited()
    create.assert_not_awaited()


async def test_direct_creation_rejects_device_or_argument_scope_expansion(monkeypatch):
    server_id = uuid4()
    server = _server(server_id)
    service = McpIntegrationService(SimpleNamespace())
    service.resolve = AsyncMock(return_value=(server, _tool()))
    monkeypatch.setattr("app.tasks.external_mcp.McpIntegrationService", lambda session: service)
    create = _patch_task_creator(monkeypatch)

    with pytest.raises(NetcomplyError) as invalid:
        await create_external_task(
            SimpleNamespace(),
            object(),
            server_id=server_id,
            tool_name="lookup",
            arguments={"name": "switch", "command": "reload"},
            schema_hash="a" * 64,
            actor=_actor("mcp.invoke"),
        )

    assert invalid.value.code == ErrorCode.VALIDATION_FAILED
    create.assert_not_awaited()


async def test_group_and_personal_preferences_are_enforced_before_remote_access():
    service = McpIntegrationService(SimpleNamespace())
    server_id = uuid4()
    service.get = AsyncMock(return_value=_server(server_id))
    service.has_access = AsyncMock(return_value=False)
    service.preference_enabled = AsyncMock(return_value=False)
    service.session = SimpleNamespace(merge=AsyncMock())
    actor = _actor("mcp.use", "mcp.invoke")

    with pytest.raises(NetcomplyError) as denied:
        await service.require_access(actor, server_id)
    assert denied.value.code == ErrorCode.PERMISSION_DENIED

    actor = _actor("mcp.use", "mcp.invoke", "mcp.manage")
    with pytest.raises(NetcomplyError):
        await service.require_access(actor, server_id)

    service.has_access = AsyncMock(return_value=True)
    granted = await service.require_access(actor, server_id)
    assert granted.id == server_id


async def test_personal_disable_blocks_direct_invocation_before_discovery(monkeypatch):
    service = McpIntegrationService(SimpleNamespace())
    service.require_access = AsyncMock(return_value=_server(uuid4()))
    service.preference_enabled = AsyncMock(return_value=False)
    monkeypatch.setattr("app.tasks.external_mcp.McpIntegrationService", lambda session: service)
    create = _patch_task_creator(monkeypatch)

    with pytest.raises(NetcomplyError) as disabled:
        await create_external_task(
            SimpleNamespace(),
            object(),
            server_id=uuid4(),
            tool_name="lookup",
            arguments={"name": "router"},
            schema_hash=None,
            actor=_actor("mcp.use", "mcp.invoke"),
        )

    assert disabled.value.code == ErrorCode.MCP_SERVER_DISABLED
    create.assert_not_awaited()


async def test_execution_rechecks_caller_permissions_before_external_call(monkeypatch):
    """Removing a role while a task is queued cannot authorize its later call."""
    session = AsyncMock()
    session.execute.return_value = SimpleNamespace(scalar_one=lambda: SimpleNamespace())
    task = SimpleNamespace(
        id=uuid4(),
        requester_id=uuid4(),
        intent_json={
            "actions": [
                {
                    "capability": "external.mcp.invoke",
                    "parameters": {
                        "server_id": str(uuid4()),
                        "tool": "lookup",
                        "schema_hash": "a" * 64,
                        "arguments": {},
                    },
                }
            ]
        },
    )
    runner = AsyncMock()
    invoke = AsyncMock()
    monkeypatch.setattr("app.tasks.external_mcp.invoke_tool", invoke)
    monkeypatch.setattr(
        "app.core.auth.load_permissions", AsyncMock(return_value=frozenset({"mcp.invoke"}))
    )

    await execute_external_task(session, task, runner)

    invoke.assert_not_awaited()
    result = next(
        call.args[0] for call in session.add.call_args_list if isinstance(call.args[0], TaskResult)
    )
    assert result.status == "FAILED"
    assert result.result_json["error_code"] == ErrorCode.PERMISSION_DENIED.value
    runner._transition.assert_any_await(session, task, TaskStatus.FAILED)


def test_remote_values_are_deeply_redacted_and_count_bounded():
    result = bounded_remote_value(
        {"records": [{"token": "secret", "value": index} for index in range(150)]}
    )

    assert len(result["records"]) == 100
    assert result["records"][0]["token"] == "[REDACTED]"
    assert "secret" not in json.dumps(result)


def test_remote_values_enforce_byte_and_depth_limits():
    too_deep = "too-deep"
    for _ in range(12):
        too_deep = {"nested": too_deep}
    assert "too-deep" not in json.dumps(bounded_remote_value(too_deep))

    strings_limited = bounded_remote_value(["x" * 65000, "second-value-should-not-fit"])
    assert len(json.dumps(strings_limited).encode("utf-8")) <= 65536
    assert len(strings_limited[0].encode("utf-8")) <= 16384
    assert len(strings_limited[0]) < 65000
    assert "x" * 65000 not in json.dumps(strings_limited)


def test_remote_values_enforce_multibyte_and_numeric_limits():
    multibyte_limited = bounded_remote_value(["é" * 16384] * 5)
    assert len(json.dumps(multibyte_limited, ensure_ascii=False).encode("utf-8")) <= 65536

    number_limited = bounded_remote_value([10**4000] * 17)
    encoded = json.dumps(number_limited).encode("utf-8")
    assert len(encoded) <= 65536
    assert b"TRUNCATED" in encoded
