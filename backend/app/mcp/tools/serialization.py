"""Safe persisted-state serialization shared by MCP operations."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.core.security import redact_deep


def _time(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


_MAX_ITEMS = 100
_MAX_TEXT = 512


def _safe(value: Any) -> Any:
    value = redact_deep(value)
    if isinstance(value, str):
        return value[:_MAX_TEXT]
    if isinstance(value, dict):
        return {str(key)[:128]: _safe(item) for key, item in list(value.items())[:64]}
    if isinstance(value, list):
        return [_safe(item) for item in value[:_MAX_ITEMS]]
    return value


def _page(values, *, key: str) -> dict[str, Any]:
    values = list(values or [])
    return {key: values[:_MAX_ITEMS], f"{key}_truncated": max(0, len(values) - _MAX_ITEMS)}


def serialize_device(device) -> dict[str, Any]:
    return _safe(
        {
            "id": str(device.id),
            "hostname": device.hostname,
            "management_ip": str(device.management_ip),
            "vendor": device.vendor,
            "platform": device.platform,
            "model": device.model,
            "device_type": device.device_type,
            "site": device.site.name if device.site is not None else None,
            "role": device.role,
            "enabled": device.enabled,
            "protected": device.protected,
            "connectivity_status": device.connectivity_status,
            "last_seen_at": _time(device.last_seen_at),
            "facts_observed_at": _time(device.facts_updated_at),
        }
    )


def serialize_task(task, actions=(), results=None) -> dict[str, Any]:
    output = {
        "id": str(task.id),
        "type": task.task_type,
        "status": task.status,
        "source": task.source,
        "error_code": task.error_code,
        "error_message": _safe(task.error_message),
        "created_at": _time(task.created_at),
        "completed_at": _time(task.completed_at),
        "targets": [
            {"device_id": str(target.device_id), "status": target.status} for target in task.targets
        ],
        "actions": [
            {
                "capability": action.capability_name,
                "parameters": _safe(action.parameters_json),
            }
            for action in actions
        ],
    }
    output["targets_truncated"] = max(0, len(task.targets) - _MAX_ITEMS)
    output["actions"] = output["actions"][:_MAX_ITEMS]
    output["actions_truncated"] = max(0, len(actions) - _MAX_ITEMS)
    output.update(_page(results, key="results"))
    return _safe(output)


def serialize_plan(plan, approvals=()) -> dict[str, Any]:
    approvals = list(approvals)
    return _safe(
        {
            "id": str(plan.id),
            "task_id": str(plan.task_id),
            "version": plan.version,
            "status": plan.status,
            "risk": plan.risk,
            "expires_at": _time(plan.expires_at),
            "summary": _safe(plan.summary_json),
            "items": [
                {
                    "id": str(item.id),
                    "device_id": str(item.device_id),
                    "resource_type": item.resource_type,
                    "resource_id": item.resource_id,
                    "capability": item.capability_name,
                    "before": _safe(item.before_state_json),
                    "proposed": _safe(item.proposed_state_json),
                    "prechecks": _safe(item.prechecks_json),
                    "risk": item.risk,
                    "status": item.status,
                    "reason": _safe(item.reason),
                    "rollback": _safe(item.rollback_metadata_json),
                }
                for item in plan.items[:_MAX_ITEMS]
            ],
            "items_truncated": max(0, len(plan.items) - _MAX_ITEMS),
            "approvals": [
                {
                    "plan_version": approval.plan_version,
                    "decision": approval.decision,
                    "created_at": _time(approval.created_at),
                }
                for approval in list(approvals)[:_MAX_ITEMS]
            ],
            "approvals_truncated": max(0, len(approvals) - _MAX_ITEMS),
        }
    )


def serialize_execution(execution) -> dict[str, Any]:
    output = {
        "id": str(execution.id),
        "task_id": str(execution.task_id),
        "change_plan_id": str(execution.change_plan_id) if execution.change_plan_id else None,
        "attempt_number": execution.attempt_number,
        "status": execution.status,
        "started_at": _time(execution.started_at),
        "finished_at": _time(execution.finished_at),
        "error_code": execution.error_code,
        "error_message": _safe(execution.error_message),
        "steps": [
            {
                "id": str(step.id),
                "device_id": str(step.device_id) if step.device_id else None,
                "change_item_id": str(step.change_item_id) if step.change_item_id else None,
                "action_id": str(step.action_id) if step.action_id else None,
                "stage": step.stage,
                "status": step.status,
                "sequence": step.sequence,
                "started_at": _time(step.started_at),
                "finished_at": _time(step.finished_at),
                "result": _safe(step.result_json),
                "error_code": step.error_code,
                "error_message": _safe(step.error_message),
            }
            for step in execution.steps[:_MAX_ITEMS]
        ],
        "steps_truncated": max(0, len(execution.steps) - _MAX_ITEMS),
    }
    return _safe(output)


def serialize_collection_run(run) -> dict[str, Any]:
    return {
        "id": str(run.id),
        "status": "QUEUED" if run.finished_at is None else "FINISHED",
        "trigger": run.trigger,
        "started_at": _time(run.started_at),
        "finished_at": _time(run.finished_at),
        "coverage": {
            "devices_total": run.devices_total,
            "devices_succeeded": run.devices_succeeded,
            "devices_partial": run.devices_partial,
            "devices_failed": run.devices_failed,
        },
        "error_summary": _safe(run.error_summary),
    }
