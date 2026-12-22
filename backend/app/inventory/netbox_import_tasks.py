"""Queue and execute the explicit NetBox preview/confirmation workflow."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
from app.core.auth import CurrentUser, load_permissions
from app.core.enums import AuditEventType, TaskStatus
from app.core.errors import ErrorCode, NetcomplyError, ValidationFailedError
from app.inventory.netbox_import import (
    IMPORT_PREVIEW_TTL_MINUTES,
    NETBOX_IMPORT_CAPABILITY,
    NETBOX_IMPORT_CONFIRM_CAPABILITY,
    preview_inventory,
    public_preview,
)
from app.inventory.service import InventoryService
from app.models.cameras import CameraLink
from app.models.chat import TaskResult
from app.models.inventory import Device
from app.models.netbox_import import NetboxImportPreview
from app.models.rbac import User
from app.models.tasks import Task, TaskAction, TaskTarget

DeviceKind = Literal["switch", "firewall", "ftd", "server", "storage", "router", "camera", "nvr"]


def netbox_import_request(message: str) -> str | None | bool:
    """Recognize explicit operator workflow commands without trusting AI to write inventory.

    Returns the selected device kind for a preview, False to confirm the latest
    preview, and None when the message is not a NetBox import command.
    """
    import re

    normalized = " ".join(message.lower().strip().split())
    if not re.search(r"\bnetbox\b", normalized):
        return None
    if re.search(r"\b(import|add|synchroni[sz]e|sync)\b", normalized) and re.search(
        r"\b(confirm|confirmed|yes|proceed|apply)\b", normalized
    ):
        return False
    if re.search(r"\b(import|add|synchroni[sz]e|sync)\b", normalized):
        if re.search(r"\b(ftd|ftds|fmc|fmcs)\b", normalized) and not re.search(
            r"\b(firewall|firewalls)\b", normalized
        ):
            return "ftd"
        if re.search(r"\b(firewall|firewalls|ftd|ftds|fmc|fmcs)\b", normalized):
            return "firewall"
        if re.search(r"\b(server|servers|proliant|ilo)\b", normalized):
            return "server"
        if re.search(r"\b(storage|storages|msa|san)\b", normalized):
            return "storage"
        if re.search(r"\b(router|routers|mikrotik|routeros|ccr)\b", normalized):
            return "router"
        if re.search(r"\b(nvr|nvrs|recorder|recorders)\b", normalized):
            return "nvr"
        if re.search(r"\b(camera|cameras|cctv|hikvision|dahua)\b", normalized):
            return "camera"
        if re.search(r"\b(switch|switches|device|devices)\b", normalized):
            return "switch"
    return None


async def latest_preview_id(session: AsyncSession, user_id: uuid.UUID) -> uuid.UUID | None:
    return (
        await session.execute(
            select(NetboxImportPreview.id)
            .where(
                NetboxImportPreview.owner_user_id == user_id,
                NetboxImportPreview.consumed_at.is_(None),
                NetboxImportPreview.expires_at > datetime.now(UTC),
            )
            .order_by(NetboxImportPreview.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


def _intent(capability: str, parameters: dict[str, Any]) -> dict[str, Any]:
    return {
        "intent_version": "1.0",
        "operation": "observe",
        "targets": {"devices": []},
        "actions": [{"capability": capability, "parameters": parameters}],
        "reason": "Explicit NetBox inventory import workflow",
    }


async def create_netbox_import_task(
    session: AsyncSession,
    runner,
    actor: CurrentUser,
    *,
    preview_id: uuid.UUID | bool | None = None,
    device_kind: DeviceKind = "switch",
    chat_session_id: uuid.UUID | None = None,
    original_prompt: str | None = None,
) -> Task:
    """The API/chat boundary supplies no device fields, credentials, or tool aliases."""
    actor.require("device.create")
    actor.require("mcp.invoke")
    if device_kind not in (
        "switch", "firewall", "ftd", "server", "storage", "router", "camera", "nvr"
    ):
        raise ValidationFailedError("Unsupported NetBox device kind.")
    confirmed_preview_id = preview_id if isinstance(preview_id, uuid.UUID) else None
    capability = (
        NETBOX_IMPORT_CONFIRM_CAPABILITY if confirmed_preview_id else NETBOX_IMPORT_CAPABILITY
    )
    parameters = (
        {"preview_id": str(confirmed_preview_id)}
        if confirmed_preview_id
        else {"device_kind": device_kind}
    )
    task = Task(
        task_type="OBSERVE",
        status=TaskStatus.INTERPRETING.value,
        requester_id=actor.id,
        chat_session_id=chat_session_id,
        original_prompt=original_prompt,
        intent_version="1.0",
        intent_json=_intent(capability, parameters),
        source="chat" if chat_session_id else "api",
    )
    session.add(task)
    await session.flush()
    session.add(
        TaskTarget(
            task_id=task.id,
            device_id=None,
            selector_metadata={
                "target_type": "netbox_inventory_import",
                "preview": confirmed_preview_id is None,
            },
        )
    )
    session.add(
        TaskAction(
            task_id=task.id,
            sequence=0,
            capability_name=capability,
            capability_version="1.0",
            parameters_json=parameters,
            access_type="read",
            risk="LOW",
        )
    )
    await AuditService(session).record(
        AuditEventType.TASK_CREATED,
        task_id=task.id,
        actor_user_id=actor.id,
        metadata={
            "workflow": capability,
            "preview_id": str(confirmed_preview_id) if confirmed_preview_id else None,
            "device_kind": device_kind if not confirmed_preview_id else None,
        },
    )
    for status in (TaskStatus.RESOLVING_TARGETS, TaskStatus.PLANNING, TaskStatus.READY):
        from app.tasks.state import validate_transition

        validate_transition(TaskStatus(task.status), status)
        task.status = status.value
    await session.commit()
    try:
        runner.submit(task.id)
    except RuntimeError as exc:
        task.status = TaskStatus.FAILED.value
        task.error_code = ErrorCode.COLLECTION_QUEUE_UNAVAILABLE.value
        task.error_message = "Task runner is unavailable; retry after startup completes."
        task.completed_at = datetime.now(UTC)
        await session.commit()
        raise NetcomplyError(
            task.error_message,
            code=ErrorCode.COLLECTION_QUEUE_UNAVAILABLE,
            http_status=503,
        ) from exc
    return task


async def execute_netbox_import_task(session: AsyncSession, task: Task, runner) -> None:
    """Re-check current permissions immediately before NetBox I/O or inventory writes."""
    from app.tasks.state import validate_transition

    validate_transition(TaskStatus(task.status), TaskStatus.EXECUTING)
    task.status = TaskStatus.EXECUTING.value
    await AuditService(session).record(AuditEventType.EXECUTION_STARTED, task_id=task.id)
    await session.commit()
    target = (
        await session.execute(select(TaskTarget).where(TaskTarget.task_id == task.id))
    ).scalar_one()
    status = TaskStatus.SUCCESS
    try:
        if task.requester_id is None:
            raise NetcomplyError(
                "An authenticated inventory administrator is required.",
                code=ErrorCode.PERMISSION_DENIED,
                http_status=403,
            )
        permissions = await load_permissions(session, task.requester_id)
        if not {"device.create", "mcp.invoke", "mcp.use"}.issubset(permissions):
            raise NetcomplyError(
                "Inventory-create and MCP permissions are still required for NetBox import.",
                code=ErrorCode.PERMISSION_DENIED,
                http_status=403,
            )
        user = await session.get(User, task.requester_id)
        if user is None or not user.enabled:
            raise NetcomplyError(
                "The preview owner's account is unavailable.",
                code=ErrorCode.PERMISSION_DENIED,
                http_status=403,
            )
        actor = CurrentUser(user, permissions)
        actions = (task.intent_json or {}).get("actions", [])
        capability = actions[0].get("capability") if len(actions) == 1 else None
        if capability == NETBOX_IMPORT_CAPABILITY:
            device_kind = actions[0].get("parameters", {}).get("device_kind", "switch")
            if device_kind not in (
                "switch", "firewall", "ftd", "server", "storage", "router", "camera", "nvr"
            ):
                raise ValidationFailedError("Unsupported NetBox device kind.")
            preview = await preview_inventory(session, actor, device_kind=device_kind)
            preview.update({"preview_id": str(uuid.uuid4())})
            record = NetboxImportPreview(
                id=uuid.UUID(preview["preview_id"]),
                owner_user_id=task.requester_id,
                source_server_id=uuid.UUID(preview["source"]["server_id"]),
                source_tool=preview["source"]["tool"],
                candidates_json=preview["candidates"],
                expires_at=datetime.now(UTC) + timedelta(minutes=IMPORT_PREVIEW_TTL_MINUTES),
                created_at=datetime.now(UTC),
            )
            session.add(record)
            await session.flush()
            preview["expires_at"] = record.expires_at.isoformat()
            data = public_preview(preview)
            target.selector_metadata = {
                **(target.selector_metadata or {}),
                "preview_id": preview["preview_id"],
            }
        elif capability == NETBOX_IMPORT_CONFIRM_CAPABILITY:
            preview_id = uuid.UUID(actions[0]["parameters"]["preview_id"])
            preview, result = await _confirm_preview(session, actor, preview_id)
            data = result
            target.selector_metadata = {
                **(target.selector_metadata or {}),
                "preview_id": str(preview_id),
                "created_device_ids": [row["device_id"] for row in result["created"]],
            }
            if result["failed"] or (result["created"] and result["skipped"]):
                status = TaskStatus.PARTIAL
        else:
            raise ValidationFailedError("Unsupported NetBox inventory import action.")
        target.status = "PARTIAL" if status == TaskStatus.PARTIAL else "SUCCESS"
        session.add(
            TaskResult(
                task_id=task.id,
                device_id=None,
                result_type="netbox_import",
                status=status.value,
                result_json=data,
            )
        )
        await AuditService(session).record(
            AuditEventType.NETBOX_INVENTORY_IMPORTED
            if capability == NETBOX_IMPORT_CONFIRM_CAPABILITY
            else AuditEventType.NETBOX_INVENTORY_PREVIEWED,
            task_id=task.id,
            actor_user_id=task.requester_id,
            metadata={
                "preview_id": data.get("preview_id"),
                "created_count": data.get("created_count", 0),
                "new_count": data.get("new_count"),
            },
        )
    except NetcomplyError as exc:
        failed_task = await _fail_import(session, task, target, exc.code.value, exc.message)
        if failed_task is not None:
            await runner._update_chat_summary(session, failed_task)
        return
    except Exception:
        failed_task = await _fail_import(
            session,
            task,
            target,
            ErrorCode.INTERNAL_ERROR.value,
            "The NetBox inventory import could not be completed. No further devices were added.",
        )
        if failed_task is not None:
            await runner._update_chat_summary(session, failed_task)
        return
    validate_transition(TaskStatus(task.status), status)
    task.status = status.value
    task.completed_at = datetime.now(UTC)
    await AuditService(session).record(
        AuditEventType.EXECUTION_COMPLETED,
        task_id=task.id,
        metadata={"status": status.value},
    )
    await session.commit()
    await runner._update_chat_summary(session, task)


async def _fail_import(
    session: AsyncSession, task: Task, target: TaskTarget, code: str, message: str
) -> Task | None:
    task_id, target_id = task.id, target.id
    await session.rollback()
    fresh_task = await session.get(Task, task_id)
    fresh_target = await session.get(TaskTarget, target_id)
    if fresh_task is None or fresh_target is None:
        return None
    task, target = fresh_task, fresh_target
    task.status = TaskStatus.FAILED.value
    task.error_code = code
    task.error_message = message
    task.completed_at = datetime.now(UTC)
    target.status = "FAILED"
    session.add(
        TaskResult(
            task_id=task.id,
            device_id=None,
            result_type="netbox_import",
            status="FAILED",
            result_json={"error_code": code, "message": message},
        )
    )
    await AuditService(session).record(
        AuditEventType.EXECUTION_COMPLETED,
        task_id=task.id,
        metadata={"status": TaskStatus.FAILED.value},
    )
    await session.commit()
    return task


async def _confirm_preview(
    session: AsyncSession, actor, preview_id: uuid.UUID
) -> tuple[dict, dict]:
    record = await session.get(NetboxImportPreview, preview_id, with_for_update=True)
    if record is None:
        raise NetcomplyError(
            "NetBox import preview was not found.",
            code=ErrorCode.NOT_FOUND,
            http_status=404,
        )
    if record.owner_user_id != actor.id:
        raise NetcomplyError(
            "Only the preview owner may confirm this import.",
            code=ErrorCode.PERMISSION_DENIED,
            http_status=403,
        )
    now = datetime.now(UTC)
    if record.consumed_at is not None:
        raise NetcomplyError(
            "This NetBox import preview was already used.",
            code=ErrorCode.TASK_STATE_CONFLICT,
            http_status=409,
        )
    if record.expires_at <= now:
        raise NetcomplyError(
            "This NetBox import preview expired. Request a new preview.",
            code=ErrorCode.TASK_STATE_CONFLICT,
            http_status=409,
        )
    claimed = await session.execute(
        update(NetboxImportPreview)
        .where(NetboxImportPreview.id == preview_id, NetboxImportPreview.consumed_at.is_(None))
        .values(consumed_at=now)
        .returning(NetboxImportPreview.id)
    )
    if claimed.scalar_one_or_none() is None:
        await session.rollback()
        raise NetcomplyError(
            "This NetBox import preview was already used.",
            code=ErrorCode.TASK_STATE_CONFLICT,
            http_status=409,
        )
    await session.commit()
    candidates = record.candidates_json
    existing = list((await session.execute(select(Device))).scalars().all())
    by_name = {device.hostname.casefold(): device for device in existing}
    by_ip = {str(device.management_ip): device for device in existing}
    created: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    created_camera_links: list[dict[str, str]] = []
    existing_links = {
        (link.camera_id, link.nvr_id)
        for link in (await session.execute(select(CameraLink))).scalars().all()
    }
    inventory = InventoryService(session)
    pending_links: list[tuple[Device, str]] = []
    for item in candidates:
        if item["status"] != "new":
            continue
        name = item["hostname"]
        ip = item["management_ip"]
        if name.casefold() in by_name or ip in by_ip:
            skipped.append(
                {**item, "reason": "A matching hostname or IP now exists; no changes made."}
            )
            continue
        payload = dict(item["device"])
        # The preview owns this field. No caller can inject a credential reference.
        payload["credential_profile_id"] = None
        try:
            device = await inventory.create_device(payload)
        except NetcomplyError as exc:
            await session.rollback()
            failed.append({**item, "reason": exc.message})
            continue
        except Exception:
            await session.rollback()
            failed.append({**item, "reason": "Could not create this local inventory record."})
            continue
        created.append(
            {
                "device_id": str(device.id),
                "hostname": device.hostname,
                "management_ip": str(device.management_ip),
            }
        )
        by_name[device.hostname.casefold()] = device
        by_ip[str(device.management_ip)] = device
        nvr_name = item.get("nvr_hostname")
        if isinstance(nvr_name, str) and nvr_name.strip():
            pending_links.append((device, nvr_name.strip()))
    # Resolve links after every candidate exists, so preview order does not matter.
    for device, nvr_name in pending_links:
        nvr = by_name.get(nvr_name.casefold())
        if (
            nvr is not None
            and nvr.device_type == "nvr"
            and nvr.id != device.id
            and (device.id, nvr.id) not in existing_links
        ):
            session.add(
                CameraLink(camera_id=device.id, nvr_id=nvr.id, source="netbox")
            )
            existing_links.add((device.id, nvr.id))
            created_camera_links.append(
                {"camera": device.hostname, "nvr": nvr.hostname}
            )
    result = {
        "preview_id": str(preview_id),
        "status": "partial" if failed else "completed",
        "created_count": len(created),
        "created": created,
        "created_camera_links": created_camera_links,
        "skipped": skipped,
        "skipped_count": len(skipped),
        "failed": failed,
        "failed_count": len(failed),
        "credential_profile_assigned": False,
        "device_connections_attempted": False,
        "candidates": [],
        "new_count": 0,
        "existing_count": 0,
        "conflict_count": 0,
        "unsupported_count": 0,
    }
    return {"created_count": len(created)}, result
