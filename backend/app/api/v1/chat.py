"""Chat API (API.md §11). Messages create tasks; nothing executes inline."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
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


class SessionOut(BaseModel):
    id: str
    created_at: str | None = None


class MessageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=4000)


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
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    from sqlalchemy import select

    result = await session.execute(
        select(ChatSession).order_by(ChatSession.updated_at.desc()).limit(100)
    )
    return {
        "items": [
            {
                "id": str(s.id),
                "title": s.title,
                "created_at": s.created_at.isoformat() if s.created_at else None,
            }
            for s in result.scalars().all()
        ]
    }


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
