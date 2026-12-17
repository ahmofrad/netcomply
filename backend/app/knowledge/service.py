"""Knowledge base document chunking, CRUD, and hybrid RAG retrieval."""

from __future__ import annotations

import math
import re
import uuid
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.audit.service import AuditService
from app.core.enums import AuditEventType
from app.core.errors import ErrorCode, NetcomplyError, NotFoundError, ValidationFailedError
from app.core.logging import get_logger
from app.core.security import redact_text
from app.models.knowledge import KNOWLEDGE_SOURCE_TYPES, KnowledgeChunk, KnowledgeDocument

log = get_logger(__name__)

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9._:/-]*", re.IGNORECASE)
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "for",
        "from",
        "how",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "our",
        "the",
        "this",
        "to",
        "we",
        "what",
        "when",
        "where",
        "which",
        "with",
    }
)


def chunk_text(content: str, *, max_chars: int = 900, overlap_chars: int = 120) -> list[str]:
    """Split markdown/text content into bounded chunks respecting paragraph breaks."""
    cleaned = content.replace("\r\n", "\n").strip()
    if not cleaned:
        return []

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", cleaned) if p.strip()]
    chunks: list[str] = []
    current = ""

    def flush() -> None:
        nonlocal current
        if current.strip():
            chunks.append(current.strip())
        current = ""

    for para in paragraphs:
        if len(para) <= max_chars:
            candidate = f"{current}\n\n{para}".strip() if current else para
            if len(candidate) <= max_chars:
                current = candidate
            else:
                flush()
                current = para
            continue

        # Oversized paragraph: split cleanly on lines first, then slices with overlap.
        flush()
        sub = ""
        for line in para.splitlines():
            line = line.strip()
            if not line:
                continue
            if len(line) > max_chars:
                if sub:
                    chunks.append(sub.strip())
                    sub = ""
                step = max(1, max_chars - overlap_chars)
                for start in range(0, len(line), step):
                    piece = line[start : start + max_chars].strip()
                    if piece:
                        chunks.append(piece)
                continue
            cand = f"{sub}\n{line}".strip() if sub else line
            if len(cand) <= max_chars:
                sub = cand
            else:
                chunks.append(sub.strip())
                tail = sub[-overlap_chars:] if overlap_chars and len(sub) > overlap_chars else ""
                sub = f"{tail}\n{line}".strip() if tail else line
        if sub.strip():
            chunks.append(sub.strip())

    flush()
    return chunks


def _extract_query_terms(query: str) -> list[str]:
    seen: list[str] = []
    for raw in _TOKEN_RE.findall(query.lower()):
        tok = raw.strip(".,:;()[]{}\"'")
        if len(tok) < 2 or tok in _STOPWORDS:
            continue
        if tok not in seen:
            seen.append(tok)
    return seen


def _normalize_tags(tags: list[str] | None) -> list[str]:
    out: list[str] = []
    for raw in tags or []:
        t = raw.strip().lower()
        if t and t not in out:
            out.append(t[:48])
    return out[:25]


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return max(0.0, dot / (na * nb))


async def _maybe_embed_texts(texts: list[str]) -> list[list[float]] | None:
    """Optional OpenAI-compatible embeddings hook when explicitly enabled."""
    from app.core.config import get_settings

    settings = get_settings()
    if not settings.knowledge_embeddings_enabled or not settings.ai_api_key:
        return None
    base = (settings.ai_base_url or "https://api.openai.com/v1").rstrip("/")
    url = f"{base}/embeddings"
    try:
        import httpx

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {settings.ai_api_key}"},
                json={"model": settings.knowledge_embedding_model, "input": texts},
            )
            resp.raise_for_status()
            data = resp.json().get("data") or []
            vectors = [item["embedding"] for item in sorted(data, key=lambda x: x["index"])]
            return vectors if len(vectors) == len(texts) else None
    except Exception as exc:
        log.warning("knowledge_embedding_failed", error=str(exc))
        return None


class KnowledgeService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.audit = AuditService(session)

    async def list_documents(
        self,
        *,
        source_type: str | None = None,
        tag: str | None = None,
        search: str | None = None,
    ) -> list[KnowledgeDocument]:
        stmt = (
            select(KnowledgeDocument)
            .options(selectinload(KnowledgeDocument.chunks))
            .order_by(KnowledgeDocument.updated_at.desc(), KnowledgeDocument.title.asc())
        )
        if source_type:
            if source_type not in KNOWLEDGE_SOURCE_TYPES:
                raise ValidationFailedError(
                    f"source_type must be one of: {', '.join(KNOWLEDGE_SOURCE_TYPES)}."
                )
            stmt = stmt.where(KnowledgeDocument.source_type == source_type)
        if search and search.strip():
            like = f"%{search.strip()}%"
            stmt = stmt.where(
                or_(
                    KnowledgeDocument.title.ilike(like),
                    KnowledgeDocument.content.ilike(like),
                )
            )
        docs = list((await self.session.execute(stmt)).scalars())
        if tag and tag.strip():
            want = tag.strip().lower()
            docs = [d for d in docs if want in [t.lower() for t in (d.tags_json or [])]]
        return docs

    async def get_document(self, doc_id: uuid.UUID) -> KnowledgeDocument:
        doc = (
            await self.session.execute(
                select(KnowledgeDocument)
                .options(selectinload(KnowledgeDocument.chunks))
                .where(KnowledgeDocument.id == doc_id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if doc is None:
            raise NotFoundError(f"Knowledge document {doc_id} not found.")
        return doc

    async def create_document(
        self,
        *,
        title: str,
        source_type: str,
        tags: list[str] | None = None,
        content: str,
        actor_user_id: uuid.UUID | None = None,
    ) -> KnowledgeDocument:
        clean_title = title.strip()
        if not clean_title:
            raise ValidationFailedError("Document title is required.")
        if source_type not in KNOWLEDGE_SOURCE_TYPES:
            raise ValidationFailedError(
                f"source_type must be one of: {', '.join(KNOWLEDGE_SOURCE_TYPES)}."
            )
        clean_content = content.strip()
        if not clean_content:
            raise ValidationFailedError("Document content cannot be empty.")

        existing = (
            await self.session.execute(
                select(KnowledgeDocument).where(
                    func.lower(KnowledgeDocument.title) == clean_title.lower()
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise NetcomplyError(
                f"A knowledge document named '{clean_title}' already exists.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=409,
            )

        doc = KnowledgeDocument(
            title=clean_title,
            source_type=source_type,
            tags_json=_normalize_tags(tags),
            content=clean_content,
            created_by_user_id=actor_user_id,
        )
        self.session.add(doc)
        await self.session.flush()
        chunk_count = await self._rebuild_chunks(doc)
        await self.audit.record(
            AuditEventType.KNOWLEDGE_CREATED,
            actor_user_id=actor_user_id,
            metadata={
                "document_id": str(doc.id),
                "title": doc.title,
                "source_type": doc.source_type,
                "chunks": chunk_count,
            },
        )
        await self.session.commit()
        return await self.get_document(doc.id)

    async def update_document(
        self,
        doc_id: uuid.UUID,
        *,
        title: str | None = None,
        source_type: str | None = None,
        tags: list[str] | None = None,
        content: str | None = None,
        actor_user_id: uuid.UUID | None = None,
    ) -> KnowledgeDocument:
        doc = await self.get_document(doc_id)
        if title is not None:
            clean_title = title.strip()
            if not clean_title:
                raise ValidationFailedError("Document title cannot be empty.")
            dup = (
                await self.session.execute(
                    select(KnowledgeDocument).where(
                        func.lower(KnowledgeDocument.title) == clean_title.lower(),
                        KnowledgeDocument.id != doc.id,
                    )
                )
            ).scalar_one_or_none()
            if dup is not None:
                raise NetcomplyError(
                    f"A knowledge document named '{clean_title}' already exists.",
                    code=ErrorCode.VALIDATION_FAILED,
                    http_status=409,
                )
            doc.title = clean_title
        if source_type is not None:
            if source_type not in KNOWLEDGE_SOURCE_TYPES:
                raise ValidationFailedError(
                    f"source_type must be one of: {', '.join(KNOWLEDGE_SOURCE_TYPES)}."
                )
            doc.source_type = source_type
        if tags is not None:
            doc.tags_json = _normalize_tags(tags)
        if content is not None:
            clean_content = content.strip()
            if not clean_content:
                raise ValidationFailedError("Document content cannot be empty.")
            if clean_content != doc.content:
                doc.content = clean_content
                await self._rebuild_chunks(doc)

        await self.audit.record(
            AuditEventType.KNOWLEDGE_UPDATED,
            actor_user_id=actor_user_id,
            metadata={
                "document_id": str(doc.id),
                "title": doc.title,
                "source_type": doc.source_type,
            },
        )
        await self.session.commit()
        return await self.get_document(doc.id)

    async def delete_document(
        self, doc_id: uuid.UUID, *, actor_user_id: uuid.UUID | None = None
    ) -> None:
        doc = await self.get_document(doc_id)
        title = doc.title
        await self.session.delete(doc)
        await self.audit.record(
            AuditEventType.KNOWLEDGE_DELETED,
            actor_user_id=actor_user_id,
            metadata={"document_id": str(doc_id), "title": title},
        )
        await self.session.commit()

    async def _rebuild_chunks(self, doc: KnowledgeDocument) -> int:
        pieces = chunk_text(doc.content)
        await self.session.execute(
            delete(KnowledgeChunk).where(KnowledgeChunk.document_id == doc.id)
        )
        embeddings = await _maybe_embed_texts(pieces) if pieces else None
        for idx, text in enumerate(pieces):
            self.session.add(
                KnowledgeChunk(
                    document_id=doc.id,
                    chunk_index=idx,
                    content=text,
                    token_estimate=max(1, len(text) // 4),
                    embedding_json=embeddings[idx] if embeddings else None,
                )
            )
        await self.session.flush()
        return len(pieces)

    async def search_chunks(
        self,
        query: str,
        *,
        limit: int = 5,
        source_type: str | None = None,
    ) -> list[dict[str, Any]]:
        """Rank chunks using Postgres full-text search (when available) + term/tag scoring."""
        clean_query = query.strip()
        if not clean_query:
            return []
        if source_type and source_type not in KNOWLEDGE_SOURCE_TYPES:
            raise ValidationFailedError(
                f"source_type must be one of: {', '.join(KNOWLEDGE_SOURCE_TYPES)}."
            )

        terms = _extract_query_terms(clean_query)
        fts_scores: dict[uuid.UUID, float] = {}

        bind = self.session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            ts_query = func.plainto_tsquery("english", clean_query)
            ts_vec = func.to_tsvector("english", KnowledgeChunk.content)
            rank_expr = func.ts_rank_cd(ts_vec, ts_query)
            fts_stmt = (
                select(KnowledgeChunk.id, rank_expr.label("rank"))
                .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id)
                .where(ts_vec.op("@@")(ts_query))
            )
            if source_type:
                fts_stmt = fts_stmt.where(KnowledgeDocument.source_type == source_type)
            for chunk_id, rank in (await self.session.execute(fts_stmt)).all():
                fts_scores[chunk_id] = float(rank or 0.0)

        stmt = select(KnowledgeChunk, KnowledgeDocument).join(
            KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id
        )
        if source_type:
            stmt = stmt.where(KnowledgeDocument.source_type == source_type)
        rows = (await self.session.execute(stmt)).all()
        if not rows:
            return []

        query_vecs = await _maybe_embed_texts([clean_query])
        q_vec = query_vecs[0] if query_vecs else None

        scored: list[tuple[float, KnowledgeChunk, KnowledgeDocument]] = []
        lower_q = clean_query.lower()
        for chunk, doc in rows:
            text_low = chunk.content.lower()
            title_low = doc.title.lower()
            tags_low = [t.lower() for t in (doc.tags_json or [])]

            fts = fts_scores.get(chunk.id, 0.0)
            term_hits = sum(1 for t in terms if t in text_low)
            title_hits = sum(1 for t in terms if t in title_low)
            tag_hits = sum(1 for t in terms if any(t in tg for tg in tags_low))
            phrase_bonus = 0.6 if len(lower_q) >= 4 and lower_q in text_low else 0.0
            vec_score = (
                _cosine(q_vec, chunk.embedding_json) if q_vec and chunk.embedding_json else 0.0
            )

            denom = max(1, len(terms))
            lexical = (term_hits * 0.45 + title_hits * 0.35 + tag_hits * 0.35) / denom
            total = fts + lexical + phrase_bonus + vec_score * 0.75
            if total > 0.0:
                scored.append((total, chunk, doc))

        scored.sort(key=lambda item: (-item[0], item[2].title, item[1].chunk_index))
        results: list[dict[str, Any]] = []
        for score, chunk, doc in scored[: max(1, min(limit, 20))]:
            results.append(
                {
                    "document_id": str(doc.id),
                    "chunk_id": str(chunk.id),
                    "title": doc.title,
                    "source_type": doc.source_type,
                    "tags": list(doc.tags_json or []),
                    "chunk_index": chunk.chunk_index,
                    "score": round(score, 4),
                    "snippet": redact_text(chunk.content[:900]),
                }
            )
        return results

    async def retrieve_for_prompt(
        self, query: str, *, limit: int = 4, min_score: float = 0.1
    ) -> list[dict[str, Any]]:
        """Return compact, redacted RAG excerpts suitable for untrusted AI prompt blocks."""
        hits = await self.search_chunks(query, limit=limit)
        return [
            {
                "document_id": h["document_id"],
                "title": h["title"],
                "source_type": h["source_type"],
                "tags": h["tags"],
                "chunk_index": h["chunk_index"],
                "snippet": h["snippet"],
            }
            for h in hits
            if float(h["score"]) >= min_score
        ]
