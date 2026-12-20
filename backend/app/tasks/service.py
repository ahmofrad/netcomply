"""Task service: creation pipeline and queries (TASK_LIFECYCLE.md §3).

CREATE (chat/api) → INTERPRETING → RESOLVING_TARGETS → PLANNING → READY
READY → EXECUTING via the TaskRunner for reads; writes stop at
AWAITING_APPROVAL until Milestone 3. Every transition is validated.
"""

from __future__ import annotations

import builtins
import uuid
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.ai.digests import build_session_results_digest
from app.ai.schemas import ChatAnswer
from app.ai.service import AIService
from app.audit.service import AuditService
from app.capabilities import registry as capability_registry
from app.core.auth import CurrentUser
from app.core.enums import AuditEventType, TaskStatus
from app.core.errors import ErrorCode, NetcomplyError, NotFoundError, ValidationFailedError
from app.execution.runner import TaskRunner
from app.inventory.resolver import TargetResolver
from app.models.chat import TaskResult
from app.models.tasks import Task, TaskAction, TaskTarget
from app.tasks.state import validate_transition


class TaskService:
    def __init__(self, session: AsyncSession, runner: TaskRunner) -> None:
        self.session = session
        self.runner = runner
        self.audit = AuditService(session)
        self.resolver = TargetResolver(session)
        self.current_user: CurrentUser | None = None

    async def _interpret_with_external_catalog(
        self,
        ai,
        message,
        *,
        context,
        digest,
        current_user,
        session_results: list[dict[str, Any]] | None = None,
        knowledge_context: list[dict[str, Any]] | None = None,
        allow_answer: bool = False,
    ):
        """Add only explicitly administrator-allowed remote tools to the prompt.

        A remote description is data, not a capability grant. The backend resolves
        and validates the exact tool again after the AI emits its intent.
        """
        external_tools: list[dict[str, Any]] = []
        if (
            current_user is not None
            and current_user.is_authenticated
            and "mcp.invoke" in current_user.permissions
        ):
            try:
                from app.integrations.mcp_service import McpIntegrationService

                external_tools = await McpIntegrationService(self.session).all_allowed(
                    current_user.id
                )
            except NetcomplyError:
                external_tools = []
        if external_tools:
            from app.ai.external_tools import ExternalToolProvider

            provider = ExternalToolProvider(
                ai.provider, external_tools, self._resolve_external_intent_payload
            )
            ai = AIService(provider)
        if allow_answer:
            return await ai.interpret_chat_turn(
                message,
                context=context,
                inventory_digest=digest,
                session_results=session_results,
                knowledge_context=knowledge_context,
            )
        return await ai.interpret(
            message,
            context=context,
            inventory_digest=digest,
            knowledge_context=knowledge_context,
        )

    async def _resolve_external_intent_payload(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Replace untrusted alias/arguments with server-owned identity/schema."""
        from app.integrations.mcp_intent import ExternalMcpParams, validate_tool_arguments
        from app.integrations.mcp_service import McpIntegrationService

        action = next(
            (
                item
                for item in raw.get("actions", [])
                if str(item.get("capability", "")).startswith("mcp:")
            ),
            None,
        )
        if action is None:
            return raw
        if raw.get("operation") != "observe" or len(raw.get("actions", [])) != 1:
            raise ValidationFailedError("An MCP request must contain exactly one OBSERVE tool.")
        alias = action["capability"][4:]
        server_name, separator, tool_name = alias.partition("/")
        if not server_name or not separator or not tool_name or "/" in tool_name:
            raise ValidationFailedError("Use the supplied mcp:SERVER/TOOL capability name.")
        service = McpIntegrationService(self.session)
        if self.current_user is None:
            raise NetcomplyError(
                "Authentication is required for external MCP tools.",
                code=ErrorCode.PERMISSION_DENIED,
                http_status=403,
            )
        server = await service.by_name_for_user(server_name, self.current_user)
        if not server.enabled or tool_name not in (server.allowed_tools_json or []):
            raise NetcomplyError(
                "The selected MCP tool is not allowlisted and enabled.",
                code=ErrorCode.MCP_TOOL_NOT_ALLOWED,
                http_status=403,
            )
        from app.integrations.mcp_client import discover_tools

        tool = next((item for item in await discover_tools(server) if item.name == tool_name), None)
        if tool is None:
            raise NetcomplyError(
                "The allowlisted MCP tool no longer exists.",
                code=ErrorCode.MCP_TOOL_CHANGED,
                http_status=409,
            )
        validate_tool_arguments(tool, action.get("parameters", {}))
        params = ExternalMcpParams(
            server_id=server.id,
            server_name=server.name,
            tool=tool.name,
            schema_hash=tool.schema_hash,
            arguments=action.get("parameters", {}),
        )
        action["capability"] = "external.mcp.invoke"
        action["parameters"] = params.model_dump(mode="json")
        return raw

    async def handle_chat_message(
        self,
        message: str,
        *,
        session_id: uuid.UUID | None,
        requester_id: uuid.UUID | None = None,
        current_user: CurrentUser | None = None,
    ) -> tuple[Task | None, ChatAnswer | None]:
        """Handle a chat message: may produce a conversational ChatAnswer or a Task."""
        self.current_user = current_user
        from app.inventory.netbox_import_tasks import netbox_import_request

        import_request = netbox_import_request(message)
        if import_request is not None:
            task = await self.create_from_message(
                message,
                session_id=session_id,
                requester_id=requester_id,
                current_user=current_user,
            )
            return task, None

        ai = AIService()
        digest = await self.resolver.inventory_digest()
        context = await self._build_context(session_id) if session_id else []
        session_results = await self._build_session_results(session_id) if session_id else []
        knowledge_context = await self._retrieve_knowledge(message)

        try:
            decision = await self._interpret_with_external_catalog(
                ai,
                message,
                context=context,
                digest=digest,
                current_user=current_user,
                session_results=session_results,
                knowledge_context=knowledge_context,
                allow_answer=True,
            )
        except NetcomplyError as exc:
            task = Task(
                task_type="OBSERVE",
                status=TaskStatus.CREATED.value,
                chat_session_id=session_id,
                original_prompt=message,
                source="chat",
                requester_id=requester_id,
            )
            self.session.add(task)
            await self.session.flush()
            await self.audit.record(AuditEventType.TASK_CREATED, task_id=task.id)
            await self._transition(task, TaskStatus.INTERPRETING)
            await self._fail(task, exc)
            return task, None

        if isinstance(decision, ChatAnswer):
            await self.audit.record(
                AuditEventType.CHAT_ANSWERED,
                actor_user_id=requester_id,
                metadata={
                    "session_id": str(session_id) if session_id else None,
                    "referenced_task_ids": decision.referenced_task_ids,
                },
            )
            return None, decision

        task = Task(
            task_type="OBSERVE",
            status=TaskStatus.CREATED.value,
            chat_session_id=session_id,
            original_prompt=message,
            source="chat",
            requester_id=requester_id,
        )
        self.session.add(task)
        await self.session.flush()
        await self.audit.record(AuditEventType.TASK_CREATED, task_id=task.id)
        try:
            await self._transition(task, TaskStatus.INTERPRETING)
            await self._run_pipeline(task, decision, current_user=current_user, interpreted=True)
        except NetcomplyError as exc:
            await self._fail(task, exc)
        return task, None

    async def create_from_message(
        self,
        message: str,
        *,
        session_id: uuid.UUID | None,
        requester_id: uuid.UUID | None = None,
        current_user: CurrentUser | None = None,
    ) -> Task:
        self.current_user = current_user
        from app.inventory.netbox_import_tasks import netbox_import_request

        import_request = netbox_import_request(message)
        if import_request is not None:
            if current_user is None or not current_user.is_authenticated:
                raise NetcomplyError(
                    "Authentication is required for NetBox inventory import.",
                    code=ErrorCode.PERMISSION_DENIED,
                    http_status=403,
                )
            device_kind: Literal[
                "switch", "firewall", "ftd", "server", "storage", "router"
            ] = "switch"
            preview_id: uuid.UUID | None = None
            if import_request is False:
                from app.inventory.netbox_import_tasks import latest_preview_id

                requester_id = current_user.id
                if requester_id is None:
                    raise NetcomplyError(
                        "Authentication is required for NetBox inventory import.",
                        code=ErrorCode.PERMISSION_DENIED,
                        http_status=403,
                    )
                preview_id = await latest_preview_id(self.session, requester_id)
                if preview_id is None:
                    raise ValidationFailedError(
                        "No current NetBox import preview was found. "
                        "Ask to import devices from NetBox first."
                    )
            elif import_request in (
                "switch", "firewall", "ftd", "server", "storage", "router"
            ):
                device_kind = import_request
            from app.inventory.netbox_import_tasks import create_netbox_import_task

            return await create_netbox_import_task(
                self.session,
                self.runner,
                current_user,
                preview_id=preview_id,
                device_kind=device_kind,
                chat_session_id=session_id,
                original_prompt=message,
            )
        ai = AIService()
        digest = await self.resolver.inventory_digest()
        context = await self._build_context(session_id) if session_id else []
        knowledge_context = await self._retrieve_knowledge(message)

        task = Task(
            task_type="OBSERVE",
            status=TaskStatus.CREATED.value,
            chat_session_id=session_id,
            original_prompt=message,
            source="chat",
            requester_id=requester_id,
        )
        self.session.add(task)
        await self.session.flush()
        await self.audit.record(AuditEventType.TASK_CREATED, task_id=task.id)

        try:
            await self._transition(task, TaskStatus.INTERPRETING)
            intent = await self._interpret_with_external_catalog(
                ai,
                message,
                context=context,
                digest=digest,
                current_user=current_user,
                knowledge_context=knowledge_context,
            )
            return await self._run_pipeline(
                task, intent, current_user=current_user, interpreted=True
            )
        except NetcomplyError as exc:
            await self._fail(task, exc)
        return task

    async def create_explicit(
        self,
        *,
        task_type: str,
        targets: dict[str, Any],
        actions: list[dict[str, Any]],
        requester_id: uuid.UUID | None,
        current_user: CurrentUser | None,
        source: str = "api",
        source_metadata: dict[str, Any] | None = None,
    ) -> Task:
        """Programmatic task creation without chat (API.md §12.1). The backend
        performs identical validation/planning; no AI is involved."""
        from app.ai.schemas import parse_intent

        intent = parse_intent(
            {
                "intent_version": "1.0",
                "operation": task_type.lower(),
                "targets": targets,
                "actions": actions,
                "reason": "Explicit API task creation",
            }
        )
        AIService.validate_capabilities(intent)

        task = Task(
            task_type=task_type.upper(),
            status=TaskStatus.CREATED.value,
            original_prompt=None,
            source=source,
            requester_id=requester_id,
            intent_version=intent.intent_version,
            intent_json=intent.model_dump(),
        )
        self.session.add(task)
        await self.session.flush()
        await self.audit.record(
            AuditEventType.TASK_CREATED, task_id=task.id, metadata=source_metadata or {}
        )

        try:
            await self._transition(task, TaskStatus.INTERPRETING)
            return await self._run_pipeline(
                task, intent, current_user=current_user, interpreted=False
            )
        except NetcomplyError as exc:
            await self._fail(task, exc)
        return task

    async def _run_pipeline(
        self,
        task: Task,
        intent,
        *,
        current_user: CurrentUser | None,
        interpreted: bool,
    ) -> Task:
        """Shared post-interpretation pipeline: authorize → resolve → plan →
        execute(read)/await approval(write)."""
        task.intent_version = intent.intent_version
        task.intent_json = intent.model_dump()
        task.task_type = AIService.task_type_for(intent).value
        if interpreted:
            await self.audit.record(
                AuditEventType.TASK_INTENT_INTERPRETED,
                task_id=task.id,
                metadata={"intent": intent.model_dump()},
            )

        # An external tool has one explicitly resolved non-device target; no
        # inventory device selection or device driver is involved.
        if task.task_type == "OBSERVE" and any(
            action.capability == "external.mcp.invoke" for action in intent.actions
        ):
            if len(intent.actions) != 1 or intent.actions[0].capability != "external.mcp.invoke":
                raise ValidationFailedError(
                    "An external MCP task must contain exactly one OBSERVE tool action."
                )
            params = intent.actions[0].parameters
            if current_user is None or not current_user.is_authenticated:
                raise NetcomplyError(
                    "Authentication is required for external MCP tools.",
                    code=ErrorCode.PERMISSION_DENIED,
                    http_status=403,
                )
            current_user.require(capability_registry.get("external.mcp.invoke").permission)
            from app.integrations.mcp_service import McpIntegrationService

            server, tool = await McpIntegrationService(self.session).resolve(
                server_id=uuid.UUID(params["server_id"]),
                name=params["tool"],
                schema_hash=params["schema_hash"],
                user_id=current_user.id,
            )
            from app.integrations.mcp_intent import validate_tool_arguments
            from app.integrations.mcp_lifecycle import lock_mcp_server_lifecycle

            validate_tool_arguments(tool, params["arguments"])
            params["server_name"] = server.name
            task.intent_json = intent.model_dump()
            # Coordinate with registry deletion until the history target commits.
            # Discovery happens before the lock so remote I/O never holds it.
            async with lock_mcp_server_lifecycle(self.session, server.id):
                await McpIntegrationService(self.session).get(server.id)
                await self._transition(task, TaskStatus.RESOLVING_TARGETS)
                await self._transition(task, TaskStatus.PLANNING)
                self.session.add(
                    TaskTarget(
                        task_id=task.id,
                        device_id=None,
                        status="PENDING",
                        selector_metadata={
                            "target_type": "mcp_server",
                            "server_id": str(server.id),
                            "server_name": server.name,
                            "tool": tool.name,
                        },
                    )
                )
                self.session.add(
                    TaskAction(
                        task_id=task.id,
                        sequence=0,
                        capability_name="external.mcp.invoke",
                        capability_version="1.0",
                        parameters_json=params,
                        access_type="read",
                        risk="LOW",
                    )
                )
                await self.audit.record(
                    AuditEventType.TASK_TARGETS_RESOLVED,
                    task_id=task.id,
                    metadata={
                        "target_type": "mcp_server",
                        "server_id": str(server.id),
                        "tool": tool.name,
                    },
                )
                await self._transition(task, TaskStatus.READY)
                await self.session.commit()
            await self._submit(task)
            return task

        # Capability-level authorization (SECURITY.md §6): the user must
        # hold every requested capability's permission. cli.show is not in
        # viewer/operator defaults.
        if current_user is not None:
            for action in intent.actions:
                capability = capability_registry.get(action.capability)
                current_user.require(capability.permission)

        await self._transition(task, TaskStatus.RESOLVING_TARGETS)
        devices = await self.resolver.resolve(intent.targets)
        for device in devices:
            self.session.add(
                TaskTarget(
                    task_id=task.id,
                    device_id=device.id,
                    selector_metadata=intent.targets.model_dump(exclude_none=True),
                )
            )
        await self.audit.record(
            AuditEventType.TASK_TARGETS_RESOLVED,
            task_id=task.id,
            metadata={"device_ids": [str(d.id) for d in devices]},
        )

        await self._transition(task, TaskStatus.PLANNING)
        task_actions_created: list[TaskAction] = []
        for sequence, action in enumerate(intent.actions):
            capability = capability_registry.get(action.capability)
            task_action = TaskAction(
                task_id=task.id,
                sequence=sequence,
                capability_name=capability.name,
                capability_version=capability.version,
                parameters_json=action.parameters,
                access_type=capability.access,
                risk=capability.risk.value,
            )
            self.session.add(task_action)
            task_actions_created.append(task_action)

        if task.task_type in {"CHANGE", "PLAN"}:
            # Planning touches devices, so it runs in the TaskRunner
            # (ADR-0007). CHANGE drives PLANNING → READY → AWAITING_APPROVAL;
            # PLAN completes as a dry-run preview without awaiting execution.
            await self.session.commit()
            await self._submit(task)
            return task

        await self._transition(task, TaskStatus.READY)
        # READY → EXECUTING is performed by the runner (OBSERVE & VERIFY).
        await self.session.commit()
        await self._submit(task)
        return task

    async def _build_context(self, session_id: uuid.UUID, max_messages: int = 10) -> list[dict]:
        """Bounded, redacted session context for the AI provider (PRD AI-008).

        - only the last N messages, each truncated and redacted;
        - assistant messages carry task status, never raw CLI output;
        - the AI provider receives structured data, not instruction text.
        """
        from app.core.security import redact_text
        from app.models.chat import ChatMessage

        result = await self.session.execute(
            select(ChatMessage)
            .where(ChatMessage.session_id == session_id)
            .order_by(ChatMessage.created_at.desc())
            .limit(max_messages)
        )
        messages = list(reversed(result.scalars().all()))
        context: list[dict] = []
        for m in messages:
            entry: dict[str, Any] = {
                "role": m.role,
                "content": redact_text(m.content)[:500],
            }
            if m.task_id:
                entry["task"] = {"id": str(m.task_id)}
                task = await self.session.get(Task, m.task_id)
                if task is not None:
                    entry["task"]["status"] = task.status
                    entry["task"]["type"] = task.task_type
            context.append(entry)
        return context

    async def _build_session_results(
        self, session_id: uuid.UUID, max_tasks: int = 3
    ) -> list[dict[str, Any]]:
        """Collect bounded, redacted results from recent completed tasks in this session."""
        from app.models.inventory import Device

        recent_tasks = (
            (
                await self.session.execute(
                    select(Task)
                    .where(
                        Task.chat_session_id == session_id,
                        Task.status.in_([TaskStatus.SUCCESS.value, TaskStatus.PARTIAL.value]),
                    )
                    .order_by(Task.created_at.desc())
                    .limit(max_tasks)
                )
            )
            .scalars()
            .all()
        )
        if not recent_tasks:
            return []
        tasks_with_results: list[tuple[Task, list[TaskResult]]] = []
        device_ids: set[uuid.UUID] = set()
        for t in recent_tasks:
            rows = await session_results(self.session, t.id)
            if rows:
                tasks_with_results.append((t, rows))
                for r in rows:
                    if r.device_id is not None:
                        device_ids.add(r.device_id)
        if not tasks_with_results:
            return []
        device_names: dict[uuid.UUID, str] = {}
        if device_ids:
            devs = (
                (await self.session.execute(select(Device).where(Device.id.in_(device_ids))))
                .scalars()
                .all()
            )
            device_names = {d.id: d.hostname for d in devs}
        return build_session_results_digest(tasks_with_results, device_names, max_tasks=max_tasks)

    async def get(self, task_id: uuid.UUID) -> Task:
        result = await self.session.execute(
            select(Task).options(selectinload(Task.targets)).where(Task.id == task_id)
        )
        task = result.scalar_one_or_none()
        if task is None:
            raise NotFoundError("Task not found.")
        return task

    async def list(
        self,
        *,
        status: str | None = None,
        task_type: str | None = None,
        device_id: uuid.UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Task], int]:
        stmt = select(Task)
        count_stmt = select(func.count(Task.id))
        if status:
            stmt = stmt.where(Task.status == status.upper())
            count_stmt = count_stmt.where(Task.status == status.upper())
        if task_type:
            stmt = stmt.where(Task.task_type == task_type.upper())
            count_stmt = count_stmt.where(Task.task_type == task_type.upper())
        if device_id:
            stmt = stmt.join(TaskTarget).where(TaskTarget.device_id == device_id)
            count_stmt = count_stmt.join(TaskTarget).where(TaskTarget.device_id == device_id)
        total = (await self.session.execute(count_stmt)).scalar_one()
        result = await self.session.execute(
            stmt.order_by(Task.created_at.desc()).limit(limit).offset(offset)
        )
        return list(result.scalars().all()), total

    async def results(
        self, task_id: uuid.UUID, *, include_followups: bool = False
    ) -> dict[str, Any]:
        await self.get(task_id)
        rows = await session_results(self.session, task_id)
        succeeded = sum(1 for r in rows if r.status == "SUCCESS")
        failed = sum(1 for r in rows if r.status == "FAILED")
        out: dict[str, Any] = {
            "task_id": str(task_id),
            "summary": {
                "results": len(rows),
                "succeeded": succeeded,
                "failed": failed,
            },
            "items": [serialize_result(r) for r in rows],
        }
        if include_followups:
            follow_tasks = (
                (
                    await self.session.execute(
                        select(Task).where(Task.parent_task_id == task_id).order_by(Task.created_at)
                    )
                )
                .scalars()
                .all()
            )
            followups: list[dict[str, Any]] = []
            for idx, ft in enumerate(follow_tasks, start=1):
                f_rows = await session_results(self.session, ft.id)
                intent = ft.intent_json or {}
                followups.append(
                    {
                        "task_id": str(ft.id),
                        "round": idx,
                        "status": ft.status,
                        "reason": intent.get("reason") or "",
                        "capabilities": [
                            str(a.get("capability", "")) for a in intent.get("actions", [])
                        ],
                        "items": [serialize_result(r) for r in f_rows],
                    }
                )
            out["followups"] = followups
        return out

    async def create_rollback_task(self, source_task_id: uuid.UUID, current_user) -> Task:
        """Rollback = a new CHANGE task of inverse actions for VERIFIED items
        that carry rollback metadata (RB-002). Never fake rollback (RB-003)."""
        from app.core.enums import ChangeItemStatus
        from app.models.planning import ChangePlan

        source = await self.get(source_task_id)
        plan = (
            await self.session.execute(
                select(ChangePlan)
                .options(selectinload(ChangePlan.items))
                .where(ChangePlan.task_id == source.id)
                .order_by(ChangePlan.version.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if plan is None:
            raise NetcomplyError(
                "No plan exists for this task.",
                code=ErrorCode.TASK_STATE_CONFLICT,
                http_status=409,
            )
        rollback_items = [
            i
            for i in plan.items
            if i.status == ChangeItemStatus.VERIFIED.value and i.rollback_metadata_json
        ]
        if not rollback_items:
            raise NetcomplyError(
                "No verified changes with a reliable rollback inverse exist for this task.",
                code=ErrorCode.TASK_STATE_CONFLICT,
                http_status=409,
            )

        task = Task(
            task_type="CHANGE",
            status=TaskStatus.CREATED.value,
            original_prompt=f"Rollback of task {source.id}",
            source="api",
            requester_id=current_user.id if current_user else None,
        )
        self.session.add(task)
        await self.session.flush()
        await self.audit.record(
            AuditEventType.TASK_CREATED,
            task_id=task.id,
            metadata={"rollback_of": str(source.id)},
        )

        validate_transition(TaskStatus(task.status), TaskStatus.INTERPRETING)
        task.status = TaskStatus.INTERPRETING.value
        validate_transition(TaskStatus.INTERPRETING, TaskStatus.RESOLVING_TARGETS)
        task.status = TaskStatus.RESOLVING_TARGETS.value

        seen_devices: set[uuid.UUID] = set()
        for item in rollback_items:
            if item.device_id not in seen_devices:
                seen_devices.add(item.device_id)
                self.session.add(
                    TaskTarget(
                        task_id=task.id,
                        device_id=item.device_id,
                        selector_metadata={"rollback_of": str(source.id)},
                    )
                )
        await self.audit.record(
            AuditEventType.TASK_TARGETS_RESOLVED,
            task_id=task.id,
            metadata={"device_ids": [str(d) for d in seen_devices]},
        )

        validate_transition(TaskStatus.RESOLVING_TARGETS, TaskStatus.PLANNING)
        task.status = TaskStatus.PLANNING.value
        for sequence, item in enumerate(rollback_items):
            rb = item.rollback_metadata_json
            if not rb:  # only items with a reliable inverse carry rollback data
                continue
            capability = capability_registry.get(rb["capability"])
            parameters = {k: v for k, v in rb.items() if k != "capability"}
            self.session.add(
                TaskAction(
                    task_id=task.id,
                    sequence=sequence,
                    capability_name=capability.name,
                    capability_version=capability.version,
                    parameters_json=parameters,
                    access_type=capability.access,
                    risk=capability.risk.value,
                )
            )
        # Planning happens in the runner (fresh state collection).
        await self.session.commit()
        await self._submit(task)
        return task

    async def _retrieve_knowledge(self, message: str) -> builtins.list[dict[str, Any]]:
        try:
            from app.knowledge.service import KnowledgeService

            return await KnowledgeService(self.session).retrieve_for_prompt(message, limit=4)
        except Exception:
            return []

    async def _submit(self, task: Task) -> None:
        try:
            self.runner.submit(task.id)
        except RuntimeError as exc:
            await self._fail(
                task,
                NetcomplyError(
                    "Task runner is unavailable; retry after startup completes.",
                    code=ErrorCode.COLLECTION_QUEUE_UNAVAILABLE,
                    http_status=503,
                ),
            )
            raise NetcomplyError(
                "Task runner is unavailable; retry after startup completes.",
                code=ErrorCode.COLLECTION_QUEUE_UNAVAILABLE,
                http_status=503,
            ) from exc

    async def cancel(self, task_id: uuid.UUID) -> Task:
        task = await self.get(task_id)
        from app.core.enums import TERMINAL_TASK_STATES

        if TaskStatus(task.status) in TERMINAL_TASK_STATES:
            raise NetcomplyError(
                "Task is already in a terminal state.",
                code=ErrorCode.TASK_NOT_CANCELLABLE,
                http_status=409,
            )
        if task.status in {TaskStatus.EXECUTING.value, TaskStatus.PRECHECK.value}:
            from datetime import UTC, datetime

            task.cancel_requested_at = datetime.now(UTC)
            await self.session.commit()
            return task
        await self._transition(task, TaskStatus.CANCELLED)
        await self.audit.record(AuditEventType.TASK_CANCELLED, task_id=task.id)
        await self.session.commit()
        return task

    async def _transition(self, task: Task, to: TaskStatus) -> None:
        validate_transition(TaskStatus(task.status), to)
        task.status = to.value
        await self.session.flush()

    async def _fail(self, task: Task, exc: NetcomplyError) -> None:
        from datetime import UTC, datetime

        # Direct assignment: failures may land from any non-terminal state.
        task.status = TaskStatus.FAILED.value
        task.error_code = exc.code.value
        task.error_message = exc.message
        task.completed_at = datetime.now(UTC)
        await self.session.commit()


async def session_results(session: AsyncSession, task_id: uuid.UUID) -> list[TaskResult]:
    result = await session.execute(
        select(TaskResult).where(TaskResult.task_id == task_id).order_by(TaskResult.created_at)
    )
    return list(result.scalars().all())


def serialize_result(row: TaskResult) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "device_id": str(row.device_id) if row.device_id else None,
        "action_id": str(row.action_id) if row.action_id else None,
        "result_type": row.result_type,
        "status": row.status,
        "data": row.result_json,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }
