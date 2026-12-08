"""Knowledge base: store uploaded documents, embed their chunks, and retrieve relevant ones."""

import hashlib
import uuid
from dataclasses import dataclass

import structlog
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.modules.automation.audit import audit
from app.modules.knowledge_base.embeddings import EmbeddingError, EmbeddingProvider
from app.modules.knowledge_base.extraction import (
    MAX_UPLOAD_BYTES,
    SUPPORTED_TYPES,
    ExtractionError,
    chunk_text,
    extract_text,
    file_extension,
)
from app.modules.knowledge_base.models import DocumentStatus, KnowledgeChunk, KnowledgeDocument

log = structlog.get_logger(__name__)

# Cosine distance above which a chunk is considered unrelated to the email.
MAX_DISTANCE = 0.75


class InvalidDocumentError(AppError):
    status_code = 422
    code = "invalid_document"


async def create_document(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    filename: str,
    data: bytes,
) -> KnowledgeDocument:
    filename = filename.strip()[:300] or "document.txt"
    ext = file_extension(filename)
    if ext not in SUPPORTED_TYPES:
        raise InvalidDocumentError("Upload a PDF, DOCX, TXT or MD file.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise InvalidDocumentError("Files must be 10 MB or smaller.")
    digest = hashlib.sha256(data).hexdigest()
    duplicate = await session.scalar(
        select(KnowledgeDocument.id).where(
            KnowledgeDocument.organization_id == organization_id,
            KnowledgeDocument.sha256 == digest,
        )
    )
    if duplicate is not None:
        raise ConflictError("This file has already been uploaded.")
    try:
        text = extract_text(filename, data)
    except ExtractionError as exc:
        raise InvalidDocumentError(str(exc)) from exc
    doc = KnowledgeDocument(
        organization_id=organization_id,
        filename=filename,
        mime_type=SUPPORTED_TYPES[ext],
        size_bytes=len(data),
        sha256=digest,
        status=DocumentStatus.PENDING,
        text_content=text,
        uploaded_by_user_id=user_id,
    )
    session.add(doc)
    await session.flush()
    audit(
        session,
        organization_id,
        "knowledge.uploaded",
        user_id=user_id,
        entity_type="knowledge_document",
        entity_id=doc.id,
        details={"filename": filename},
    )
    await session.commit()
    return doc


async def index_document(
    session: AsyncSession, embedder: EmbeddingProvider, document_id: uuid.UUID
) -> None:
    """(Re)build a document's chunks. Safe to retry: old chunks are replaced atomically."""
    doc = await session.get(KnowledgeDocument, document_id)
    if doc is None or not doc.text_content:
        return
    doc.status = DocumentStatus.PROCESSING
    await session.commit()

    chunks = chunk_text(doc.text_content)
    try:
        vectors = await embedder.embed(chunks, "passage")
    except EmbeddingError as exc:
        doc.status = DocumentStatus.FAILED
        doc.error = str(exc)[:500]
        await session.commit()
        raise
    await session.execute(delete(KnowledgeChunk).where(KnowledgeChunk.document_id == doc.id))
    session.add_all(
        KnowledgeChunk(
            organization_id=doc.organization_id,
            document_id=doc.id,
            position=i,
            content=content,
            embedding_model=embedder.model,
            embedding=vector,
        )
        for i, (content, vector) in enumerate(zip(chunks, vectors, strict=True))
    )
    doc.status = DocumentStatus.READY
    doc.error = None
    doc.chunk_count = len(chunks)
    doc.embedding_model = embedder.model
    await session.commit()
    log.info("knowledge.indexed", document_id=str(doc.id), chunks=len(chunks))


async def mark_failed(session: AsyncSession, document_id: uuid.UUID, error: str) -> None:
    doc = await session.get(KnowledgeDocument, document_id)
    if doc is not None:
        doc.status = DocumentStatus.FAILED
        doc.error = error[:500]
        await session.commit()


async def has_chunks(session: AsyncSession, organization_id: uuid.UUID) -> bool:
    count = await session.scalar(
        select(func.count())
        .select_from(KnowledgeChunk)
        .where(KnowledgeChunk.organization_id == organization_id)
    )
    return bool(count)


@dataclass(frozen=True)
class RetrievedChunk:
    document_id: uuid.UUID
    filename: str
    content: str
    distance: float


async def search(
    session: AsyncSession,
    embedder: EmbeddingProvider,
    organization_id: uuid.UUID,
    query: str,
    *,
    limit: int = 5,
) -> list[RetrievedChunk]:
    """Top chunks for `query`, always scoped to one organization."""
    if not query.strip() or not await has_chunks(session, organization_id):
        return []
    [vector] = await embedder.embed([query[:4000]], "query")
    distance = KnowledgeChunk.embedding.cosine_distance(vector).label("distance")
    rows = (
        await session.execute(
            select(KnowledgeChunk, KnowledgeDocument.filename, distance)
            .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id)
            .where(
                KnowledgeChunk.organization_id == organization_id,
                KnowledgeChunk.embedding_model == embedder.model,
                KnowledgeDocument.status == DocumentStatus.READY,
            )
            .order_by(distance)
            .limit(limit)
        )
    ).all()
    return [
        RetrievedChunk(chunk.document_id, filename, chunk.content, float(dist))
        for chunk, filename, dist in rows
        if dist <= MAX_DISTANCE
    ]


async def get_document(
    session: AsyncSession, organization_id: uuid.UUID, document_id: uuid.UUID
) -> KnowledgeDocument:
    doc = await session.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.id == document_id,
            KnowledgeDocument.organization_id == organization_id,
        )
    )
    if doc is None:
        raise NotFoundError("Document not found.")
    return doc


async def delete_document(
    session: AsyncSession,
    organization_id: uuid.UUID,
    document_id: uuid.UUID,
    user_id: uuid.UUID,
) -> None:
    doc = await get_document(session, organization_id, document_id)
    await session.delete(doc)
    audit(
        session,
        organization_id,
        "knowledge.deleted",
        user_id=user_id,
        entity_type="knowledge_document",
        entity_id=document_id,
        details={"filename": doc.filename},
    )
    await session.commit()
