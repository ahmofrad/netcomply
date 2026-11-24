"""Deterministic reference harnesses for the versioned AI workflow skills.

These functions exercise call order and stop conditions against a fake tool
boundary. They are not schedulers, task executors, or device drivers.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol


class WorkflowBlocked(RuntimeError):
    """An actionable condition prevents the workflow from continuing safely."""


class ToolBoundary(Protocol):
    async def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]: ...


@dataclass(frozen=True)
class WorkflowContract:
    name: str
    version: int
    steps: tuple[str, ...]
    stop_conditions: tuple[str, ...]


WORKFLOWS = {
    "device-inspection": WorkflowContract(
        name="device-inspection",
        version=1,
        steps=(
            "inventory_search",
            "device_observations_get",
            "collection_run_request",
            "task_create",
            "task_get",
        ),
        stop_conditions=(
            "ambiguous or unavailable target",
            "required fresh evidence is unavailable",
        ),
    ),
    "interface-troubleshooting": WorkflowContract(
        name="interface-troubleshooting",
        version=1,
        steps=("inventory_search", "device_observations_get", "task_create", "task_get"),
        stop_conditions=(
            "device or interface is ambiguous",
            "fresh interface evidence fails",
            "a configuration change is requested",
        ),
    ),
    "change-planning": WorkflowContract(
        name="change-planning",
        version=1,
        steps=(
            "inventory_search",
            "capability_catalog_list",
            "task_create",
            "task_get",
            "plan_get",
        ),
        stop_conditions=(
            "target or parameters are ambiguous",
            "capability is unavailable or unsafe",
            "plan is awaiting human approval",
        ),
    ),
    "approved-change-execution": WorkflowContract(
        name="approved-change-execution",
        version=1,
        steps=("task_get", "plan_get", "approved_task_execute", "execution_get"),
        stop_conditions=(
            "current plan is not approved or is expired",
            "submission or execution reports a safety conflict",
            "outcome is terminal, including PARTIAL",
        ),
    ),
}


async def _call(tools: ToolBoundary, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return await tools.call(name, arguments)


async def _resolve(tools: ToolBoundary, query: str) -> dict[str, Any]:
    result = await _call(tools, "inventory_search", {"search": query})
    items = result.get("items", [])
    if len(items) != 1 or not items[0].get("enabled", False):
        raise WorkflowBlocked(
            "Ambiguous device target or unavailable device; ask for one enabled device ID."
        )
    return items[0]


def _freshness(
    observations: dict[str, Any], *, required_stages: tuple[str, ...] = ("FACTS", "INTERFACES")
) -> dict[str, Any]:
    stages = observations["collection"]["stages"]
    by_stage = {stage["stage"]: stage for stage in stages}
    return {
        "required_stages": list(required_stages),
        "fresh": all(
            by_stage.get(stage, {}).get("status") == "SUCCESS"
            and by_stage[stage].get("stale") is False
            for stage in required_stages
        ),
        "stages": stages,
    }


async def _observations(tools: ToolBoundary, device_id: str) -> dict[str, Any]:
    return await _call(
        tools,
        "device_observations_get",
        {"device_id": device_id, "include_interfaces": True, "interface_limit": 200},
    )


async def _fresh_read(
    tools: ToolBoundary, device: dict[str, Any], *, include_facts: bool = False
) -> dict[str, Any]:
    """Use the registered, device-scoped read path; never infer collection completion."""
    actions = [{"capability": "interface.list", "parameters": {}}]
    if include_facts:
        actions.insert(0, {"capability": "device.get_facts", "parameters": {}})
    created = await _call(
        tools,
        "task_create",
        {
            "type": "OBSERVE",
            "targets": {"device_ids": [device["id"]]},
            "actions": actions,
        },
    )
    for _ in range(150):
        task = await _call(tools, "task_get", {"task_id": created["id"]})
        if task.get("status") in {"SUCCESS", "PARTIAL"}:
            return await _observations(tools, device["id"])
        if task.get("status") not in {
            "CREATED",
            "INTERPRETING",
            "RESOLVING_TARGETS",
            "PLANNING",
            "READY",
            "PRECHECK",
            "EXECUTING",
            "VERIFYING",
        }:
            raise WorkflowBlocked(
                "Fresh interface evidence fails; inspect the task error before retrying."
            )
        await asyncio.sleep(0.1)
    raise WorkflowBlocked("Fresh interface evidence timed out; current state is unknown.")


async def device_inspection(
    tools: ToolBoundary, *, query: str, require_fresh: bool = False
) -> dict[str, Any]:
    device = await _resolve(tools, query)
    observations = await _observations(tools, device["id"])
    freshness = _freshness(observations)
    if require_fresh and not freshness["fresh"]:
        # The global collection tool has no device/result polling contract.
        # Use the existing scoped OBSERVE task for a single-device fresh read.
        observations = await _fresh_read(tools, device, include_facts=True)
        freshness = _freshness(observations)
        if not freshness["fresh"]:
            raise WorkflowBlocked("Fresh collection did not succeed; current state is unknown.")
    return {
        "status": "OBSERVED",
        "device": observations["device"],
        "observations": observations.get("interfaces", {}).get("items", []),
        "freshness": freshness,
        "inferences": [],
    }


async def interface_troubleshooting(
    tools: ToolBoundary, *, query: str, interface: str, require_fresh: bool = False
) -> dict[str, Any]:
    device = await _resolve(tools, query)
    observations = await _observations(tools, device["id"])
    freshness = _freshness(observations, required_stages=("INTERFACES",))
    if require_fresh and not freshness["fresh"]:
        observations = await _fresh_read(tools, device)
        freshness = _freshness(observations, required_stages=("INTERFACES",))
    matches = [
        row
        for row in observations.get("interfaces", {}).get("items", [])
        if interface in {row.get("name"), row.get("short_name")}
    ]
    if len(matches) != 1:
        raise WorkflowBlocked(
            "Device or interface is ambiguous; request an explicit interface name."
        )
    if require_fresh and not freshness["fresh"]:
        raise WorkflowBlocked(
            "Fresh interface evidence fails; do not diagnose cached state as live."
        )
    return {
        "status": "OBSERVED",
        "device": observations["device"],
        "observations": matches,
        "untrusted_text": [row["description"] for row in matches if row.get("description")],
        "freshness": freshness,
        "inferences": [],
        "next_steps": (
            "Report observations first; use change-planning for any requested remediation."
        ),
    }


async def change_planning(
    tools: ToolBoundary, *, query: str, capability: str, parameters: dict[str, Any]
) -> dict[str, Any]:
    device = await _resolve(tools, query)
    catalog = await _call(tools, "capability_catalog_list", {"platform": device["platform"]})
    if not any(item["name"] == capability for item in catalog.get("items", [])):
        raise WorkflowBlocked("Capability is unavailable or unsafe for this actor/platform.")
    created = await _call(
        tools,
        "task_create",
        {
            "type": "CHANGE",
            "targets": {"device_ids": [device["id"]]},
            "actions": [{"capability": capability, "parameters": parameters}],
        },
    )
    for _ in range(150):
        task = await _call(tools, "task_get", {"task_id": created["id"]})
        if task["status"] in {"AWAITING_APPROVAL", "SUCCESS"}:
            break
        if task["status"] not in {
            "CREATED",
            "INTERPRETING",
            "RESOLVING_TARGETS",
            "PLANNING",
            "READY",
        }:
            raise WorkflowBlocked(f"Planning did not reach approval: {task.get('status')}.")
        await asyncio.sleep(0.1)
    else:
        raise WorkflowBlocked("Planning did not finish within the inspection deadline.")
    plan = await _call(tools, "plan_get", {"task_id": created["id"]})
    items = plan.get("items", [])
    if any(item.get("status") == "BLOCKED" for item in items):
        raise WorkflowBlocked("Capability is unavailable or unsafe; inspect blocked plan items.")
    status = (
        "NO_CHANGE"
        if items and all(item.get("status") == "NO_CHANGE" for item in items)
        else "AWAITING_APPROVAL"
    )
    return {"status": status, "task": task, "plan": plan}


def _expired(plan: dict[str, Any]) -> bool:
    expires_at = plan.get("expires_at")
    if expires_at is None:
        return True
    return datetime.fromisoformat(expires_at.replace("Z", "+00:00")) <= datetime.now(UTC)


async def approved_change_execution(tools: ToolBoundary, *, task_id: uuid.UUID) -> dict[str, Any]:
    task = await _call(tools, "task_get", {"task_id": str(task_id)})
    plan = await _call(tools, "plan_get", {"task_id": str(task_id)})
    approved = task.get("status") == "APPROVED" and plan.get("status") == "APPROVED"
    if not approved or _expired(plan):
        raise WorkflowBlocked("Human approval for a current, unexpired plan is required.")
    if not any(
        approval.get("decision") == "APPROVED"
        and approval.get("plan_version") == plan.get("version")
        for approval in plan.get("approvals", [])
    ):
        raise WorkflowBlocked("Human approval must bind to the current plan version.")
    execution = await _call(tools, "approved_task_execute", {"task_id": str(task_id)})
    for _ in range(150):
        result = await _call(tools, "execution_get", {"execution_id": execution["id"]})
        if result["status"] in {
            "SUCCESS",
            "PARTIAL",
            "FAILED",
            "CANCELLED",
            "ROLLED_BACK",
            "ROLLBACK_FAILED",
        }:
            break
        await asyncio.sleep(0.1)
    else:
        raise WorkflowBlocked("Execution did not finish within the inspection deadline.")
    devices: dict[str, dict[str, Any]] = {}
    for step in result.get("steps", []):
        device_id = step.get("device_id")
        if device_id is not None:
            devices.setdefault(device_id, {"device_id": device_id, "steps": []})["steps"].append(
                step
            )
    return {
        "status": result["status"],
        "execution": result,
        "devices": list(devices.values()),
        # Metadata describes possible inverse operations, not current rollback
        # eligibility. Only verified change items can actually be rolled back.
        "rollback_metadata_available": any(
            item.get("rollback") is not None for item in plan.get("items", [])
        ),
    }
