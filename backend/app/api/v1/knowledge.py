"""Knowledge base API endpoints for network diagrams, SOPs, IP plans, and notes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, require
from app.core.errors import ValidationFailedError
from app.database.session import get_db
from app.knowledge.service import KnowledgeService
from app.models.knowledge import KnowledgeDocument

router = APIRouter(prefix="/knowledge", tags=["knowledge"])

MAX_UPLOAD_BYTES = 512 * 1024


class KnowledgeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=255)
    source_type: str = Field(pattern="^(diagram|sop|ip_plan|vendor_note)$")
    tags: list[str] = Field(default_factory=list, max_length=25)
    content: str = Field(min_length=1, max_length=200000)


class KnowledgeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=255)
    source_type: str | None = Field(default=None, pattern="^(diagram|sop|ip_plan|vendor_note)$")
    tags: list[str] | None = Field(default=None, max_length=25)
    content: str | None = Field(default=None, min_length=1, max_length=200000)


class KnowledgeChunkOut(BaseModel):
    id: str
    chunk_index: int
    token_estimate: int
    content: str


class KnowledgeDocumentSummaryOut(BaseModel):
    id: str
    title: str
    source_type: str
    tags: list[str]
    chunk_count: int
    preview: str
    created_at: str | None = None
    updated_at: str | None = None


class KnowledgeDocumentDetailOut(KnowledgeDocumentSummaryOut):
    content: str
    chunks: list[KnowledgeChunkOut]


def _serialize_summary(doc: KnowledgeDocument) -> KnowledgeDocumentSummaryOut:
    return KnowledgeDocumentSummaryOut(
        id=str(doc.id),
        title=doc.title,
        source_type=doc.source_type,
        tags=list(doc.tags_json or []),
        chunk_count=len(doc.chunks),
        preview=doc.content[:240],
        created_at=doc.created_at.isoformat() if doc.created_at else None,
        updated_at=doc.updated_at.isoformat() if doc.updated_at else None,
    )


def _serialize_detail(doc: KnowledgeDocument) -> KnowledgeDocumentDetailOut:
    return KnowledgeDocumentDetailOut(
        id=str(doc.id),
        title=doc.title,
        source_type=doc.source_type,
        tags=list(doc.tags_json or []),
        chunk_count=len(doc.chunks),
        preview=doc.content[:240],
        content=doc.content,
        chunks=[
            KnowledgeChunkOut(
                id=str(c.id),
                chunk_index=c.chunk_index,
                token_estimate=c.token_estimate,
                content=c.content,
            )
            for c in doc.chunks
        ],
        created_at=doc.created_at.isoformat() if doc.created_at else None,
        updated_at=doc.updated_at.isoformat() if doc.updated_at else None,
    )


@router.get("")
async def list_knowledge(
    source_type: str | None = Query(default=None),
    tag: str | None = Query(default=None),
    search: str | None = Query(default=None),
    user: CurrentUser = Depends(require("knowledge.read")),
    session: AsyncSession = Depends(get_db),
):
    docs = await KnowledgeService(session).list_documents(
        source_type=source_type, tag=tag, search=search
    )
    return {"items": [_serialize_summary(d) for d in docs]}


@router.get("/search")
async def search_knowledge(
    q: str = Query(..., min_length=1, max_length=500),
    limit: int = Query(default=5, ge=1, le=20),
    source_type: str | None = Query(default=None),
    user: CurrentUser = Depends(require("knowledge.read")),
    session: AsyncSession = Depends(get_db),
):
    hits = await KnowledgeService(session).search_chunks(q, limit=limit, source_type=source_type)
    return {"items": hits, "query": q}


@router.get("/{doc_id}", response_model=KnowledgeDocumentDetailOut)
async def get_knowledge(
    doc_id: uuid.UUID,
    user: CurrentUser = Depends(require("knowledge.read")),
    session: AsyncSession = Depends(get_db),
):
    doc = await KnowledgeService(session).get_document(doc_id)
    return _serialize_detail(doc)


@router.post("", status_code=201, response_model=KnowledgeDocumentDetailOut)
async def create_knowledge(
    payload: KnowledgeCreate,
    user: CurrentUser = Depends(require("knowledge.manage")),
    session: AsyncSession = Depends(get_db),
):
    doc = await KnowledgeService(session).create_document(
        title=payload.title,
        source_type=payload.source_type,
        tags=payload.tags,
        content=payload.content,
        actor_user_id=user.id,
    )
    return _serialize_detail(doc)


@router.post("/upload", status_code=201, response_model=KnowledgeDocumentDetailOut)
async def upload_knowledge(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    source_type: str = Form(default="sop"),
    tags: str = Form(default=""),
    user: CurrentUser = Depends(require("knowledge.manage")),
    session: AsyncSession = Depends(get_db),
):
    raw = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(raw) > MAX_UPLOAD_BYTES:
        raise ValidationFailedError("Uploaded knowledge file exceeds 512 KB limit.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValidationFailedError(
            "Uploaded knowledge file must be UTF-8 plain text or markdown."
        ) from exc
    resolved_title = (title or file.filename or "Uploaded Note").strip()
    tag_list = [t.strip() for t in tags.split(",") if t.strip()]
    doc = await KnowledgeService(session).create_document(
        title=resolved_title,
        source_type=source_type,
        tags=tag_list,
        content=text,
        actor_user_id=user.id,
    )
    return _serialize_detail(doc)


@router.patch("/{doc_id}", response_model=KnowledgeDocumentDetailOut)
async def update_knowledge(
    doc_id: uuid.UUID,
    payload: KnowledgeUpdate,
    user: CurrentUser = Depends(require("knowledge.manage")),
    session: AsyncSession = Depends(get_db),
):
    doc = await KnowledgeService(session).update_document(
        doc_id,
        title=payload.title,
        source_type=payload.source_type,
        tags=payload.tags,
        content=payload.content,
        actor_user_id=user.id,
    )
    return _serialize_detail(doc)


@router.delete("/{doc_id}", status_code=204)
async def delete_knowledge(
    doc_id: uuid.UUID,
    user: CurrentUser = Depends(require("knowledge.manage")),
    session: AsyncSession = Depends(get_db),
):
    await KnowledgeService(session).delete_document(doc_id, actor_user_id=user.id)
    return Response(status_code=204)
