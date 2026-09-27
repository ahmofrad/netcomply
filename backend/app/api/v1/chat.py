"""Chat API (API.md §11). Messages create tasks; nothing executes inline."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, require
from app.core.enums import TaskStatus
from app.core.errors import NotFoundError
from app.core.ratelimit import rate_limit
from app.database.session import get_db
from app.execution.runner import get_runner
from app.models.chat import ChatMessage, ChatSession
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
        created_at=m.created_at.isoformat() if m.created_at else None,
    )


@router.get("/sessions", response_model=dict)
async def list_sessions(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    from sqlalchemy import func, select

    base = select(ChatSession).where(ChatSession.archived_at.is_(None))
    total = (
        await session.execute(
            select(func.count(ChatSession.id)).where(ChatSession.archived_at.is_(None))
        )
    ).scalar_one()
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

    chat = await session.get(ChatSession, session_id)
    if chat is None:
        raise NotFoundError("Chat session not found.")
    chat.archived_at = datetime.now(UTC)
    await session.commit()
    return None


@router.patch("/sessions/{session_id}", response_model=SessionOut)
async def rename_session(
    session_id: uuid.UUID,
    payload: SessionUpdate,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.create")),
):
    chat = await session.get(ChatSession, session_id)
    if chat is None:
        raise NotFoundError("Chat session not found.")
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


@router.get("/sessions/{session_id}/messages", response_model=list[MessageOut])
async def list_messages(
    session_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    chat = await session.get(ChatSession, session_id)
    if chat is None:
        raise NotFoundError("Chat session not found.")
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
):
    chat = await session.get(ChatSession, session_id)
    if chat is None:
        raise NotFoundError("Chat session not found.")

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
    task = await service.create_from_message(
        payload.content, session_id=session_id, requester_id=current.id, current_user=current
    )

    assistant_text = _assistant_text(task)
    assistant_msg = ChatMessage(
        session_id=session_id,
        role="assistant",
        content=assistant_text,
        task_id=task.id,
        metadata_json={"task_status": task.status},
    )
    session.add(assistant_msg)
    await session.commit()

    return MessageWithTaskOut(
        message=_serialize_message(user_msg),
        assistant_message=_serialize_message(assistant_msg),
        task={"id": str(task.id), "status": task.status},
    )


def _assistant_text(task: Task) -> str:
    if task.status == TaskStatus.FAILED.value:
        return f"Task {task.id} failed: {task.error_message or task.error_code}"
    return f"Task {task.id} created ({task.task_type}). Track progress on the task page."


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
