"""Skill contracts against real MCP tools, application services, and fake driver."""

from __future__ import annotations

import uuid

from test_mcp_tools import _mcp_client
from test_state_history import _device as create_device

from app.workflows.contracts import (
    WorkflowBlocked,
    approved_change_execution,
    change_planning,
    device_inspection,
    interface_troubleshooting,
)


class MCPBoundary:
    def __init__(self, mcp):
        self.mcp = mcp

    async def call(self, name, arguments):
        result = await self.mcp.call_tool(name, {"input": arguments})
        if result.is_error:
            raise WorkflowBlocked(result.content[0].text)
        return result.structured_content


async def test_skill_happy_paths_and_human_approval_with_fake_driver(client, monkeypatch):
    await create_device(client, "SW-SKILL-E2E", "10.48.0.1")
    connect = await _mcp_client(monkeypatch)
    async with connect() as mcp:
        tools = MCPBoundary(mcp)
        inspection = await device_inspection(tools, query="SW-SKILL-E2E")
        assert inspection["freshness"]["fresh"] is False

        inspection = await device_inspection(tools, query="SW-SKILL-E2E", require_fresh=True)
        assert inspection["freshness"]["fresh"] is True
        assert len(inspection["observations"]) == 48

        troubleshooting = await interface_troubleshooting(
            tools, query="SW-SKILL-E2E", interface="Gi1/0/15"
        )
        assert troubleshooting["observations"][0]["admin_status"] == "up"

        planning = await change_planning(
            tools,
            query="SW-SKILL-E2E",
            capability="interface.shutdown",
            parameters={"interface": "Gi1/0/15"},
        )
        task_id = planning["task"]["id"]
        assert planning["status"] == "AWAITING_APPROVAL"

        approved = await client.post(
            f"/api/v1/tasks/{task_id}/approve",
            json={"plan_version": planning["plan"]["version"]},
        )
        assert approved.status_code == 200, approved.text
        execution = await approved_change_execution(tools, task_id=uuid.UUID(task_id))
        assert execution["status"] == "SUCCESS"
        assert execution["devices"]
        verify_steps = [
            step
            for device in execution["devices"]
            for step in device["steps"]
            if step["stage"] == "VERIFY"
        ]
        assert verify_steps
        assert all(step["status"] == "SUCCESS" for step in verify_steps)
        events = (await client.get("/api/v1/audit-events", params={"task_id": task_id})).json()
        created = next(event for event in events["items"] if event["event_type"] == "task.created")
        assert created["metadata"]["interface"] == "mcp"


async def test_skill_unknown_device_and_unapproved_execution_stop(client, monkeypatch):
    connect = await _mcp_client(monkeypatch)
    async with connect() as mcp:
        tools = MCPBoundary(mcp)
        try:
            await device_inspection(tools, query=f"missing-{uuid.uuid4().hex}")
        except WorkflowBlocked as exc:
            assert "Ambiguous" in str(exc)
        else:
            raise AssertionError("Unknown target must not inspect another device")
