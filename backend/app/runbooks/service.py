"""Runbook service (v0.3). Runbooks instantiate Tasks through the existing
pipeline (ADR-0006): identical validation, resolution, planning, approval,
execution, and audit — never a second engine."""
from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.auth import CurrentUser
from app.core.errors import ErrorCode, NetcomplyError, NotFoundError
from app.models.runbooks import Runbook, RunbookAction
from app.models.tasks import Task
from app.tasks.service import TaskService

_VAR_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")


class RunbookService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        *,
        name: str,
        description: str,
        target_selector: dict[str, Any],
        actions: list[dict[str, Any]],
        created_by: uuid.UUID | None,
    ) -> Runbook:
        existing = (
            await self.session.execute(select(Runbook).where(Runbook.name == name))
        ).scalar_one_or_none()
        if existing is not None:
            raise NetcomplyError(
                "A runbook with this name already exists.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=409,
            )
        if not actions:
            raise NetcomplyError(
                "A runbook must contain at least one action.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=422,
            )
        runbook = Runbook(
            name=name,
            description=description,
            target_selector=target_selector,
            created_by=created_by,
        )
        for sequence, action in enumerate(actions):
            runbook.actions.append(
                RunbookAction(
                    sequence=sequence,
                    capability_name=action["capability"],
                    parameters_json=action.get("parameters", {}),
                )
            )
        self.session.add(runbook)
        await self.session.commit()
        await self.session.refresh(runbook, attribute_names=["created_at", "updated_at"])
        return runbook

    async def list(self) -> list[Runbook]:
        result = await self.session.execute(
            select(Runbook)
            .options(selectinload(Runbook.actions))
            .where(Runbook.archived_at.is_(None))
            .order_by(Runbook.name)
        )
        return list(result.scalars().all())

    async def get(self, runbook_id: uuid.UUID) -> Runbook:
        result = await self.session.execute(
            select(Runbook)
            .options(selectinload(Runbook.actions))
            .where(Runbook.id == runbook_id, Runbook.archived_at.is_(None))
        )
        runbook = result.scalar_one_or_none()
        if runbook is None:
            raise NotFoundError("Runbook not found.")
        return runbook

    async def archive(self, runbook_id: uuid.UUID) -> Runbook:
        from datetime import UTC, datetime

        runbook = await self.get(runbook_id)
        runbook.archived_at = datetime.now(UTC)
        await self.session.commit()
        return runbook

    @staticmethod
    def required_variables(runbook: Runbook) -> set[str]:
        variables: set[str] = set()
        for action in runbook.actions:
            variables |= _extract_vars(action.parameters_json)
        variables |= _extract_vars(runbook.target_selector)
        return variables

    async def launch(
        self,
        runbook_id: uuid.UUID,
        *,
        variables: dict[str, Any],
        current_user: CurrentUser,
        task_service: TaskService,
    ) -> Task:
        runbook = await self.get(runbook_id)
        required = self.required_variables(runbook)
        missing = required - set(variables)
        if missing:
            raise NetcomplyError(
                f"Missing required runbook variables: {', '.join(sorted(missing))}.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=422,
                details={"missing": sorted(missing)},
            )

        targets = _substitute(runbook.target_selector, variables)
        actions = [
            {
                "capability": action.capability_name,
                "parameters": _substitute(action.parameters_json, variables),
            }
            for action in runbook.actions
        ]

        from app.capabilities import registry as capability_registry

        has_write = any(
            capability_registry.get(a["capability"]).access == "write" for a in actions
        )
        return await task_service.create_explicit(
            task_type="CHANGE" if has_write else "OBSERVE",
            targets=targets,
            actions=actions,
            requester_id=current_user.id,
            current_user=current_user,
            source="runbook",
            source_metadata={"runbook_id": str(runbook.id), "runbook_name": runbook.name},
        )

    async def save_from_task(
        self, task_id: uuid.UUID, *, name: str, description: str = ""
    ) -> Runbook:
        """Save a completed task as a reusable runbook (PRD §42 v0.3)."""
        result = await self.session.execute(
            select(Task).where(Task.id == task_id)
        )
        task = result.scalar_one_or_none()
        if task is None:
            raise NotFoundError("Task not found.")
        intent = task.intent_json or {}
        targets = intent.get("targets") or {}
        actions = intent.get("actions") or []
        if not actions:
            raise NetcomplyError(
                "This task has no recorded actions to save.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=422,
            )
        return await self.create(
            name=name,
            description=description or f"Saved from task {task.id}",
            target_selector=targets,
            actions=actions,
            created_by=task.requester_id,
        )


def _extract_vars(value: Any) -> set[str]:
    if isinstance(value, str):
        return set(_VAR_RE.findall(value))
    if isinstance(value, dict):
        out: set[str] = set()
        for v in value.values():
            out |= _extract_vars(v)
        return out
    if isinstance(value, list):
        out: set[str] = set()
        for v in value:
            out |= _extract_vars(v)
        return out
    return set()


def _substitute(value: Any, variables: dict[str, Any]) -> Any:
    if isinstance(value, str):
        whole = _VAR_RE.fullmatch(value.strip())
        if whole:
            return variables.get(whole.group(1), value)
        return _VAR_RE.sub(lambda m: str(variables.get(m.group(1), m.group(0))), value)
    if isinstance(value, dict):
        return {k: _substitute(v, variables) for k, v in value.items()}
    if isinstance(value, list):
        return [_substitute(v, variables) for v in value]
    return value
