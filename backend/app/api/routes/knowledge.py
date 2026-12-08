"""Knowledge base documents: upload, list, re-index, delete, and a search playground."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.dependencies import (
    AppSettings,
    Context,
    CurrentContext,
    DbSession,
    Embedder,
    Tasks,
    require_roles,
)
from app.core.exceptions import AIUnavailableError
from app.modules.knowledge_base import service
from app.modules.knowledge_base.embeddings import EmbeddingError
from app.modules.knowledge_base.extraction import MAX_UPLOAD_BYTES
from app.modules.knowledge_base.models import DocumentStatus, KnowledgeDocument
from app.modules.organizations.models import OrganizationRole

router = APIRouter(prefix="/knowledge", tags=["knowledge"])
Admin = Annotated[
    CurrentContext, Depends(require_roles(OrganizationRole.OWNER, OrganizationRole.ADMIN))
]


class DocumentOut(BaseModel):
    id: uuid.UUID
    filename: str
    mime_type: str
    size_bytes: int
    status: str
    error: str | None
    chunk_count: int
    created_at: datetime


class KnowledgeOut(BaseModel):
    embeddings_configured: bool
    documents: list[DocumentOut]


class SearchIn(BaseModel):
    query: str = Field(min_length=2, max_length=2000)


class SearchHit(BaseModel):
    filename: str
    content: str
    score: float


@router.get("", response_model=KnowledgeOut)
async def list_documents(ctx: Context, session: DbSession, settings: AppSettings) -> KnowledgeOut:
    docs = (
        await session.scalars(
            select(KnowledgeDocument)
            .where(KnowledgeDocument.organization_id == ctx.organization_id)
            .order_by(KnowledgeDocument.created_at.desc())
        )
    ).all()
    return KnowledgeOut(
        embeddings_configured=settings.jina_api_key is not None,
        documents=[DocumentOut.model_validate(d, from_attributes=True) for d in docs],
    )


@router.post("/documents", response_model=DocumentOut, status_code=201)
async def upload_document(
    file: UploadFile, ctx: Admin, session: DbSession, tasks: Tasks
) -> DocumentOut:
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    doc = await service.create_document(
        session,
        organization_id=ctx.organization_id,
        user_id=ctx.user.id,
        filename=file.filename or "document.txt",
        data=data,
    )
    tasks.index_document(doc.id)
    return DocumentOut.model_validate(doc, from_attributes=True)


@router.post("/documents/{document_id}/reindex", response_model=DocumentOut)
async def reindex_document(
    document_id: uuid.UUID, ctx: Admin, session: DbSession, tasks: Tasks
) -> DocumentOut:
    doc = await service.get_document(session, ctx.organization_id, document_id)
    doc.status = DocumentStatus.PENDING
    doc.error = None
    await session.commit()
    tasks.index_document(doc.id)
    return DocumentOut.model_validate(doc, from_attributes=True)


@router.delete("/documents/{document_id}", status_code=204)
async def delete_document(document_id: uuid.UUID, ctx: Admin, session: DbSession) -> None:
    await service.delete_document(session, ctx.organization_id, document_id, ctx.user.id)


@router.post("/search", response_model=list[SearchHit])
async def search(
    data: SearchIn, ctx: Context, session: DbSession, embedder: Embedder
) -> list[SearchHit]:
    """See which excerpts the AI would use for a given question."""
    if embedder is None:
        raise AIUnavailableError("Add JINA_API_KEY to backend/.env to enable the knowledge base.")
    try:
        hits = await service.search(session, embedder, ctx.organization_id, data.query)
    except EmbeddingError as exc:
        raise AIUnavailableError("The embedding service is unavailable right now.") from exc
    return [SearchHit(filename=h.filename, content=h.content, score=1 - h.distance) for h in hits]
