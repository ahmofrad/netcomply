"""MCP catalog schemas are bounded, strict, and contain no approval bypass."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.mcp.schemas import (
    CollectionRunRequest,
    DeviceObservationsGet,
    ExecutionGet,
    InventorySearch,
    TaskCreate,
    TaskIdInput,
)
from app.mcp.server import create_mcp_server

EXPECTED_TOOLS = {
    "inventory_search",
    "device_observations_get",
    "capability_catalog_list",
    "task_create",
    "task_get",
    "plan_get",
    "approved_task_execute",
    "execution_get",
    "collection_run_request",
}


async def test_catalog_is_exactly_nine_typed_tools_and_never_approves():
    tools = await create_mcp_server().list_tools()

    assert {tool.name for tool in tools} == EXPECTED_TOOLS
    assert "approve" not in {tool.name for tool in tools}
    for tool in tools:
        assert tool.input_schema["additionalProperties"] is False
        assert tool.output_schema["type"] == "object"


def test_input_limits_and_unknown_fields_are_rejected():
    assert InventorySearch().limit == 50
    with pytest.raises(ValidationError):
        InventorySearch(limit=101)
    with pytest.raises(ValidationError):
        InventorySearch(command="show running-config")
    with pytest.raises(ValidationError):
        DeviceObservationsGet(device_id=uuid4(), interface_limit=201)
    with pytest.raises(ValidationError):
        TaskIdInput(task_id=uuid4(), approver_id=uuid4())
    with pytest.raises(ValidationError):
        CollectionRunRequest(skip_precheck=True)
    with pytest.raises(ValidationError):
        ExecutionGet(execution_id=uuid4(), credentials={"password": "secret"})


def test_task_create_accepts_only_explicit_targets_and_registered_action_shape():
    task = TaskCreate(
        type="CHANGE",
        targets={"device_ids": [uuid4()]},
        actions=[{"capability": "interface.shutdown", "parameters": {"interface": "Gi1/0/1"}}],
    )
    assert task.targets.device_ids
    with pytest.raises(ValidationError):
        TaskCreate(
            type="CHANGE",
            targets={"device_ids": [uuid4()], "requires_approval": False},
            actions=[{"capability": "interface.shutdown", "parameters": {}}],
        )
