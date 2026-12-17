"""Chat API (API.md §11). Messages create tasks; nothing executes inline."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
from app.core.auth import CurrentUser, require
from app.core.enums import AuditEventType, TaskStatus
from app.core.errors import NetcomplyError, NotFoundError
from app.core.idempotency import idempotency_lookup, idempotency_store
from app.core.ratelimit import rate_limit
from app.database.session import get_db
from app.execution.runner import get_runner
from app.models.chat import ChatMessage, ChatSession, TaskResult
from app.models.tasks import Task
from app.tasks.service import TaskService

router = APIRouter(prefix="/chat", tags=["chat"])

# Held references so background title tasks are never garbage-collected
# mid-flight (asyncio drops unreferenced tasks).
_TITLE_TASKS: set = set()


class SessionOut(BaseModel):
    id: str
    title: str | None = None
    created_at: str | None = None


class MessageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=4000)


class SessionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=120)


class MessageOut(BaseModel):
    id: str
    role: str
    content: str
    task_id: str | None = None
    metadata: dict | None = None
    created_at: str | None = None


class MessageWithTaskOut(BaseModel):
    message: MessageOut
    assistant_message: MessageOut | None = None
    task: dict | None = None


def _serialize_message(m: ChatMessage) -> MessageOut:
    return MessageOut(
        id=str(m.id),
        role=m.role,
        content=m.content,
        task_id=str(m.task_id) if m.task_id else None,
        metadata=m.metadata_json,
        created_at=m.created_at.isoformat() if m.created_at else None,
    )


async def _owned_session(
    session_id: uuid.UUID,
    session: AsyncSession,
    current: CurrentUser,
    *,
    for_write: bool,
) -> ChatSession:
    """Load a chat session and enforce ownership (SECURITY.md §5.3).

    The session's owner may always access it. Users holding user.manage
    (admins) may access any session. Everyone else gets 404 — the same
    shape as a missing session, so ownership is not enumerable.
    """
    chat = await session.get(ChatSession, session_id)
    if chat is None:
        raise NotFoundError("Chat session not found.")
    if chat.owner_user_id is not None and chat.owner_user_id != current.id:
        try:
            current.require("user.manage")
        except NetcomplyError:
            raise NotFoundError("Chat session not found.") from None
    return chat


@router.get("/sessions", response_model=dict)
async def list_sessions(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    archived: bool = Query(default=False),
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    """List chat sessions owned by the caller (admins see all).

    `archived=true` lists soft-deleted sessions so the UI can offer a restore.
    Ownership is enforced here, not only on delete (SECURITY.md §5.3).
    """
    from sqlalchemy import ColumnElement, func, select

    archived_filter = (
        ChatSession.archived_at.is_not(None) if archived else ChatSession.archived_at.is_(None)
    )
    scope: list[ColumnElement[bool]] = [archived_filter]
    if current.id is not None and "user.manage" not in current.permissions:
        scope.append(ChatSession.owner_user_id == current.id)
    base = select(ChatSession).where(*scope)
    total = (await session.execute(select(func.count(ChatSession.id)).where(*scope))).scalar_one()
    result = await session.execute(
        base.order_by(ChatSession.updated_at.desc()).limit(limit).offset(offset)
    )
    return {
        "items": [
            SessionOut(
                id=str(s.id),
                title=s.title,
                created_at=s.created_at.isoformat() if s.created_at else None,
            ).model_dump()
            for s in result.scalars().all()
        ],
        "page": {"limit": limit, "offset": offset, "total": total},
    }


@router.delete("/sessions/{session_id}", status_code=204)
async def delete_session(
    session_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.create")),
):
    """Archive a chat session (soft delete; audit trail is preserved)."""
    from datetime import UTC, datetime

    chat = await _owned_session(session_id, session, current, for_write=True)
    chat.archived_at = datetime.now(UTC)
    await AuditService(session).record(
        AuditEventType.CHAT_ARCHIVED,
        actor_user_id=current.id,
        metadata={"session_id": str(chat.id), "title": chat.title},
    )
    await session.commit()
    return None


@router.post("/sessions/{session_id}/restore", response_model=SessionOut)
async def restore_session(
    session_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.create")),
):
    """Undo an archive (the reverse of DELETE).

    Deletion is a soft delete, so a restore is a plain flag change and the
    messages and task links are still there. Ownership follows the same rule
    as every other session endpoint.
    """
    chat = await _owned_session(session_id, session, current, for_write=True)
    chat.archived_at = None
    await AuditService(session).record(
        AuditEventType.CHAT_RESTORED,
        actor_user_id=current.id,
        metadata={"session_id": str(chat.id), "title": chat.title},
    )
    await session.commit()
    return SessionOut(
        id=str(chat.id),
        title=chat.title,
        created_at=chat.created_at.isoformat() if chat.created_at else None,
    )


@router.patch("/sessions/{session_id}", response_model=SessionOut)
async def rename_session(
    session_id: uuid.UUID,
    payload: SessionUpdate,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.create")),
):
    chat = await _owned_session(session_id, session, current, for_write=True)
    chat.title = payload.title.strip()
    await session.commit()
    return SessionOut(
        id=str(chat.id),
        title=chat.title,
        created_at=chat.created_at.isoformat() if chat.created_at else None,
    )


@router.post("/sessions", status_code=201, response_model=SessionOut)
async def create_session(
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.create")),
):
    chat = ChatSession(owner_user_id=current.id)
    session.add(chat)
    await session.commit()
    return SessionOut(id=str(chat.id), created_at=chat.created_at.isoformat())


@router.get("/search")
async def search_messages(
    q: str = Query(default="", min_length=1, max_length=200),
    limit: int = Query(default=8, ge=1, le=50),
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    """Full-text search inside chat message bodies (Item 11).

    Scoped by ownership: non-admins only see messages from their own
    sessions; admins (user.manage) see all, matching list_sessions.
    Uses the generated tsvector column when present; falls back to a
    case-insensitive substring match so search works before migration 0018
    has run (for example in fresh unit-test databases).
    """
    from sqlalchemy import select

    scope = []
    if current.id is not None and "user.manage" not in current.permissions:
        scope.append(ChatSession.owner_user_id == current.id)
    base = (
        select(ChatMessage, ChatSession.title)
        .join(ChatSession, ChatSession.id == ChatMessage.session_id)
        .where(ChatSession.archived_at.is_(None))
    )
    if scope:
        base = base.where(*scope)
    # Prefer FTS when the generated column exists.
    try:
        probe = await session.execute(
            text("SELECT 1 FROM chat_messages WHERE search_tsv IS NULL LIMIT 1")
        )
        probe.fetchone()
        has_fts = True
    except Exception:
        has_fts = False
        await session.rollback()
    if has_fts:
        scoped_fts = current.id is not None and "user.manage" not in current.permissions
        if scoped_fts:
            fts_stmt = text(
                "SELECT m.id, m.session_id, m.role, m.content, m.created_at, s.title "
                "FROM chat_messages m JOIN chat_sessions s ON s.id = m.session_id "
                "WHERE m.search_tsv @@ plainto_tsquery('simple', :q) "
                "AND s.owner_user_id = :uid "
                "ORDER BY m.created_at DESC LIMIT :lim"
            )
            fts_params = {"q": q, "lim": limit, "uid": current.id}
        else:
            fts_stmt = text(
                "SELECT m.id, m.session_id, m.role, m.content, m.created_at, s.title "
                "FROM chat_messages m JOIN chat_sessions s ON s.id = m.session_id "
                "WHERE m.search_tsv @@ plainto_tsquery('simple', :q) "
                "ORDER BY m.created_at DESC LIMIT :lim"
            )
            fts_params = {"q": q, "lim": limit}
        rows = (await session.execute(fts_stmt, fts_params)).fetchall()
        items = [
            {
                "id": str(r[0]),
                "session_id": str(r[1]),
                "role": r[2],
                "content": r[3],
                "created_at": r[4].isoformat() if r[4] else None,
                "session_title": r[5],
            }
            for r in rows
        ]
        return {"items": items}
    stmt = (
        base.where(ChatMessage.content.ilike(f"%{q}%"))
        .order_by(ChatMessage.created_at.desc())
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    return {
        "items": [
            {
                "id": str(m.id),
                "session_id": str(m.session_id),
                "role": m.role,
                "content": m.content,
                "created_at": m.created_at.isoformat() if m.created_at else None,
                "session_title": title,
            }
            for m, title in rows
        ]
    }


@router.get("/sessions/{session_id}/messages", response_model=list[MessageOut])
async def list_messages(
    session_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    await _owned_session(session_id, session, current, for_write=False)
    from sqlalchemy import select

    result = await session.execute(
        select(ChatMessage)
        .where(ChatMessage.session_id == session_id)
        .order_by(ChatMessage.created_at)
    )
    return [_serialize_message(m) for m in result.scalars().all()]


@router.post("/sessions/{session_id}/messages", status_code=201, response_model=MessageWithTaskOut)
async def send_message(
    session_id: uuid.UUID,
    payload: MessageCreate,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.create")),
    _limit: None = Depends(rate_limit("chat.message", per_minute=30)),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    chat = await _owned_session(session_id, session, current, for_write=True)

    body = {"session_id": str(session_id), "content": payload.content}
    replay = await idempotency_lookup(session, current, "chat.send_message", idempotency_key, body)
    if replay is not None:
        return replay

    user_msg = ChatMessage(session_id=session_id, role="user", content=payload.content)
    session.add(user_msg)
    await session.flush()

    # First message in a session: generate an AI title in the background with
    # a deterministic fallback (title display never depends on the LLM).
    if chat.title is None:
        import asyncio

        title_task = asyncio.create_task(_title_session(session_id, payload.content))
        _TITLE_TASKS.add(title_task)
        title_task.add_done_callback(_TITLE_TASKS.discard)

    service = TaskService(session, get_runner())
    task, answer = await service.handle_chat_message(
        payload.content, session_id=session_id, requester_id=current.id, current_user=current
    )

    if answer is not None:
        assistant_msg = ChatMessage(
            session_id=session_id,
            role="assistant",
            content=answer.answer,
            task_id=None,
            metadata_json={
                "mode": "answer",
                "referenced_task_ids": answer.referenced_task_ids,
            },
        )
        session.add(assistant_msg)
        out = MessageWithTaskOut(
            message=_serialize_message(user_msg),
            assistant_message=_serialize_message(assistant_msg),
            task=None,
        )
    else:
        assert task is not None
        assistant_text = _assistant_text(task)
        assistant_msg = ChatMessage(
            session_id=session_id,
            role="assistant",
            content=assistant_text,
            task_id=task.id,
            metadata_json={"task_status": task.status},
        )
        session.add(assistant_msg)
        out = MessageWithTaskOut(
            message=_serialize_message(user_msg),
            assistant_message=_serialize_message(assistant_msg),
            task={"id": str(task.id), "status": task.status},
        )
    await idempotency_store(
        session, current, "chat.send_message", idempotency_key, body, out.model_dump(mode="json")
    )
    await session.commit()

    return out


def _assistant_text(task: Task) -> str:
    if task.status == TaskStatus.FAILED.value:
        return f"Task {task.id} failed: {task.error_message or task.error_code}"
    return f"Task {task.id} created ({task.task_type}). Track progress on the task page."


# ---------------------------------------------------------------- streaming

_ACTIVE_TASK_STATES = {
    TaskStatus.CREATED.value,
    TaskStatus.INTERPRETING.value,
    TaskStatus.RESOLVING_TARGETS.value,
    TaskStatus.PLANNING.value,
    TaskStatus.READY.value,
    TaskStatus.AWAITING_APPROVAL.value,
    TaskStatus.APPROVED.value,
    TaskStatus.PRECHECK.value,
    TaskStatus.EXECUTING.value,
    TaskStatus.VERIFYING.value,
}


def _sse_event(event: str, data: dict) -> str:
    import json

    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@router.get("/sessions/{session_id}/stream")
async def stream_session(
    session_id: uuid.UUID,
    request: Request,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    """Server-sent events stream for a chat session (API.md §11a).

    Emits `task` events whenever the session's latest task changes state,
    and a terminal `done` event when it reaches a terminal state. Polling
    remains available as a fallback; this endpoint adds liveness for the
    chat UI. The stream self-terminates after the task completes or after
    a hard 10-minute cap, whichever comes first.
    """
    import asyncio

    await _owned_session(session_id, session, current, for_write=False)

    async def event_stream():
        last_status = None
        seen_followups: dict[str, str] = {}
        deadline = asyncio.get_event_loop().time() + 600.0
        # Track the most recent primary task in the session across the stream.
        # agent_loop follow-ups are streamed via `followup` events keyed to
        # the primary task and included in `done.followups`.
        from sqlalchemy import or_, select

        user_facing = or_(Task.source.is_(None), Task.source != "agent_loop")
        while True:
            if await request.is_disconnected():
                return
            session.expire_all()
            row = (
                await session.execute(
                    select(Task)
                    .where(Task.chat_session_id == session_id, user_facing)
                    .order_by(Task.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if row is not None:
                payload = {
                    "task_id": str(row.id),
                    "status": row.status,
                    "task_type": row.task_type,
                }
                if row.status != last_status:
                    last_status = row.status
                    yield _sse_event("task", payload)

                follow_rows = (
                    (
                        await session.execute(
                            select(Task)
                            .where(Task.parent_task_id == row.id)
                            .order_by(Task.created_at)
                        )
                    )
                    .scalars()
                    .all()
                )
                for idx, ft in enumerate(follow_rows, start=1):
                    fid = str(ft.id)
                    if seen_followups.get(fid) != ft.status:
                        seen_followups[fid] = ft.status
                        intent = ft.intent_json or {}
                        yield _sse_event(
                            "followup",
                            {
                                "parent_task_id": str(row.id),
                                "task_id": fid,
                                "round": idx,
                                "status": ft.status,
                                "reason": intent.get("reason") or "",
                                "capabilities": [
                                    str(a.get("capability", "")) for a in intent.get("actions", [])
                                ],
                            },
                        )

                if row.status not in _ACTIVE_TASK_STATES:
                    result = (
                        (
                            await session.execute(
                                select(TaskResult)
                                .where(TaskResult.task_id == row.id)
                                .order_by(TaskResult.created_at)
                            )
                        )
                        .scalars()
                        .all()
                    )
                    from app.tasks.service import serialize_result

                    followups_payload: list[dict] = []
                    for idx, ft in enumerate(follow_rows, start=1):
                        f_res = (
                            (
                                await session.execute(
                                    select(TaskResult)
                                    .where(TaskResult.task_id == ft.id)
                                    .order_by(TaskResult.created_at)
                                )
                            )
                            .scalars()
                            .all()
                        )
                        f_intent = ft.intent_json or {}
                        followups_payload.append(
                            {
                                "task_id": str(ft.id),
                                "round": idx,
                                "status": ft.status,
                                "reason": f_intent.get("reason") or "",
                                "capabilities": [
                                    str(a.get("capability", ""))
                                    for a in f_intent.get("actions", [])
                                ],
                                "items": [serialize_result(r) for r in f_res],
                            }
                        )

                    yield _sse_event(
                        "done",
                        {
                            **payload,
                            "results": [serialize_result(r) for r in result],
                            "followups": followups_payload,
                        },
                    )
                    return
            if asyncio.get_event_loop().time() > deadline:
                yield _sse_event("timeout", {"reason": "stream deadline exceeded"})
                return
            await asyncio.sleep(1.0)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


async def _title_session(session_id: uuid.UUID, first_message: str) -> None:
    """Generate + persist a session title in the background.

    Uses its own DB session (request session is already committed). On any
    provider failure the deterministic mock title is used instead.
    """
    from app.ai.providers.mock import MockAIProvider
    from app.ai.service import AIService
    from app.database.session import get_sessionmaker

    try:
        title = await AIService().title_for(first_message)
    except Exception:
        title = ""
    if not title or not title.strip():
        # Empty answers (e.g. reasoning models spending the whole token
        # budget) fall back to the deterministic title too.
        title = await MockAIProvider().title_for(first_message)
    async with get_sessionmaker()() as session:
        chat = await session.get(ChatSession, session_id)
        if chat is not None and chat.title is None:
            chat.title = title
            await session.commit()
