"""Ingestion: parse → clean → chunk → embed → index. Runs after commit (in-process or Celery)."""

import asyncio
import uuid
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import delete, select, update

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.session import get_sessionmaker
from app.knowledge.chunking import chunk_sections
from app.knowledge.embeddings import get_embedder
from app.knowledge.parsing import UploadRejected, faq_sections, parse_document
from app.models import DocumentChunk, Embedding, KnowledgeDocument
from app.models.enums import DocumentStatus, DocumentType
from app.services import realtime

log = get_logger("knowledge.ingest")


def storage_path(org_id: uuid.UUID, doc_id: uuid.UUID, filename: str) -> Path:
    safe = "".join(c for c in Path(filename).name if c.isalnum() or c in "._- ")[:120] or "document"
    return Path(get_settings().storage_dir) / str(org_id) / str(doc_id) / safe


async def ingest_document(document_id: uuid.UUID) -> None:
    s = get_settings()
    async with get_sessionmaker()() as db:
        doc = await db.get(KnowledgeDocument, document_id)
        if doc is None:
            return
        doc.status, doc.error = DocumentStatus.PROCESSING, None
        await db.commit()
        org_id, title, dtype, path, text = (
            doc.organization_id,
            doc.title,
            doc.doc_type,
            doc.storage_path,
            doc.content_text,
        )

    try:
        if dtype == DocumentType.FAQ:
            sections = faq_sections(text or "", title)
        elif path is None and text:  # authored in the app (e.g. published from a knowledge gap)
            data = text.encode()
            sections = parse_document(dtype, data, title)
        else:
            data = await asyncio.to_thread(Path(path).read_bytes)
            sections = parse_document(dtype, data, title)
        chunks = chunk_sections(sections, s.chunk_target_tokens, s.chunk_overlap_tokens)
        if not chunks:
            raise UploadRejected("No text content found")
        embedder = get_embedder()
        vectors = await embedder.embed([f"{c.heading_path}\n{c.content}" for c in chunks], task="document")
    except Exception as exc:  # parsing/embedding failures are shown on the document, never swallowed
        log.warning("ingest_failed", document_id=str(document_id), error=str(exc))
        async with get_sessionmaker()() as db:
            await db.execute(
                update(KnowledgeDocument)
                .where(KnowledgeDocument.id == document_id)
                .values(status=DocumentStatus.FAILED, error=str(exc)[:1000])
            )
            await db.commit()
        await realtime.publish(org_id, "knowledge.updated", {"id": str(document_id), "status": "failed"})
        return

    async with get_sessionmaker()() as db:
        await db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))
        for c, v in zip(chunks, vectors, strict=True):
            row = DocumentChunk(
                organization_id=org_id,
                document_id=document_id,
                chunk_index=c.index,
                heading_path=c.heading_path[:500],
                content=c.content,
                token_count=c.token_count,
                chunk_metadata={"doc_type": dtype.value},
            )
            db.add(row)
            await db.flush()
            db.add(Embedding(organization_id=org_id, chunk_id=row.id, model=embedder.model, embedding=v))
        doc = await db.get(KnowledgeDocument, document_id)
        doc.status = DocumentStatus.INDEXED if doc.is_active else DocumentStatus.INACTIVE
        doc.chunk_count = len(chunks)
        doc.content_text = doc.content_text or "\n\n".join(f"{x.heading_path}\n{x.text}" for x in sections)[:200_000]
        doc.published_at = doc.published_at or datetime.now(UTC)
        await db.commit()
    await realtime.publish(org_id, "knowledge.updated", {"id": str(document_id), "status": "indexed"})


async def reembed_workspace(org_id: uuid.UUID) -> int:
    """Re-embed every chunk with the current embedder (after switching providers)."""
    embedder = get_embedder()
    async with get_sessionmaker()() as db:
        chunks = (
            await db.execute(
                select(DocumentChunk.id, DocumentChunk.heading_path, DocumentChunk.content).where(
                    DocumentChunk.organization_id == org_id
                )
            )
        ).all()
        vectors = await embedder.embed([f"{h}\n{c}" for _, h, c in chunks], task="document")
        await db.execute(
            delete(Embedding).where(Embedding.organization_id == org_id, Embedding.model == embedder.model)
        )
        for (cid, _, _), v in zip(chunks, vectors, strict=True):
            db.add(Embedding(organization_id=org_id, chunk_id=cid, model=embedder.model, embedding=v))
        await db.commit()
    return len(chunks)
