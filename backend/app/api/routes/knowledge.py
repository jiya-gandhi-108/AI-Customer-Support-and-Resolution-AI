import asyncio
import hashlib
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import TenantContext, require
from app.core.config import get_settings
from app.core.errors import bad_request, conflict, not_found
from app.db.session import get_db
from app.knowledge.embeddings import get_embedder
from app.knowledge.ingest import ingest_document, reembed_workspace, storage_path
from app.knowledge.parsing import MIME, UploadRejected, detect_type
from app.knowledge.retrieval import hybrid_search, is_relevant
from app.models import DocumentChunk, Embedding, KnowledgeDocument
from app.models.enums import DocumentStatus, DocumentType
from app.schemas.common import Page
from app.services.ai_dispatch import run_after_commit
from app.services.audit import record_audit

router = APIRouter(prefix="/knowledge", tags=["knowledge"])
LANGS = {"en", "hi", "es", "fr", "de", "pt", "ar"}


class DocumentOut(BaseModel):
    id: uuid.UUID
    document_key: uuid.UUID
    version: int
    title: str
    doc_type: DocumentType
    status: DocumentStatus
    category: str | None
    language: str
    tags: list[str]
    is_active: bool
    file_name: str | None
    size_bytes: int | None
    chunk_count: int
    retrieval_count: int
    error: str | None
    is_demo: bool
    created_at: datetime
    updated_at: datetime
    published_at: datetime | None

    model_config = {"from_attributes": True}


class ChunkOut(BaseModel):
    id: uuid.UUID
    chunk_index: int
    heading_path: str | None
    content: str
    token_count: int

    model_config = {"from_attributes": True}


class DocumentDetail(DocumentOut):
    chunks: list[ChunkOut]
    versions: list[DocumentOut]
    content_preview: str | None


class DocumentUpdateIn(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    category: str | None = Field(default=None, max_length=120)
    language: str | None = None
    tags: list[str] | None = Field(default=None, max_length=20)
    is_active: bool | None = None


class FAQIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    content: str = Field(min_length=5, max_length=100_000, description="Q: ... / A: ... pairs, or free text")
    category: str | None = Field(default=None, max_length=120)
    language: str = "en"
    tags: list[str] = Field(default_factory=list, max_length=20)


class SearchIn(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    k: int = Field(default=5, ge=1, le=20)
    category: str | None = None
    language: str | None = None


def _validate_lang(lang: str | None) -> None:
    if lang is not None and lang not in LANGS:
        raise bad_request("unknown_language", f"Unsupported language '{lang}'")


async def _doc(db: AsyncSession, ctx: TenantContext, doc_id: uuid.UUID) -> KnowledgeDocument:
    d = await db.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.id == doc_id, KnowledgeDocument.organization_id == ctx.organization_id
        )
    )
    if d is None:
        raise not_found("Document")
    return d


@router.get("/documents", response_model=Page[DocumentOut])
async def list_documents(
    ctx: TenantContext = Depends(require("knowledge:read")),
    db: AsyncSession = Depends(get_db),
    q: str | None = Query(default=None, max_length=200),
    status_: DocumentStatus | None = Query(default=None, alias="status"),
    doc_type: DocumentType | None = None,
    category: str | None = None,
    active: bool | None = None,
    all_versions: bool = False,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
):
    f = [KnowledgeDocument.organization_id == ctx.organization_id]
    if not all_versions:
        latest = (
            select(KnowledgeDocument.document_key, func.max(KnowledgeDocument.version).label("v"))
            .where(KnowledgeDocument.organization_id == ctx.organization_id)
            .group_by(KnowledgeDocument.document_key)
            .subquery()
        )
        f.append(
            select(latest.c.v)
            .where(latest.c.document_key == KnowledgeDocument.document_key, latest.c.v == KnowledgeDocument.version)
            .exists()
        )
    if q:
        f.append(or_(KnowledgeDocument.title.ilike(f"%{q}%"), KnowledgeDocument.file_name.ilike(f"%{q}%")))
    if status_:
        f.append(KnowledgeDocument.status == status_)
    if doc_type:
        f.append(KnowledgeDocument.doc_type == doc_type)
    if category:
        f.append(KnowledgeDocument.category == category)
    if active is not None:
        f.append(KnowledgeDocument.is_active.is_(active))
    total = await db.scalar(select(func.count()).select_from(KnowledgeDocument).where(*f))
    rows = await db.scalars(
        select(KnowledgeDocument)
        .where(*f)
        .order_by(KnowledgeDocument.updated_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return Page(items=list(rows), total=total or 0, page=page, page_size=page_size)


@router.get("/stats")
async def knowledge_stats(ctx: TenantContext = Depends(require("knowledge:read")), db: AsyncSession = Depends(get_db)):
    org = ctx.organization_id
    by_status = dict(
        (
            await db.execute(
                select(KnowledgeDocument.status, func.count())
                .where(KnowledgeDocument.organization_id == org)
                .group_by(KnowledgeDocument.status)
            )
        ).all()
    )
    by_type = dict(
        (
            await db.execute(
                select(KnowledgeDocument.doc_type, func.count())
                .where(KnowledgeDocument.organization_id == org, KnowledgeDocument.is_active.is_(True))
                .group_by(KnowledgeDocument.doc_type)
            )
        ).all()
    )
    categories = {
        (c or "uncategorized"): n
        for c, n in (
            await db.execute(
                select(KnowledgeDocument.category, func.count())
                .where(KnowledgeDocument.organization_id == org, KnowledgeDocument.is_active.is_(True))
                .group_by(KnowledgeDocument.category)
            )
        ).all()
    }
    chunks = await db.scalar(
        select(func.count()).select_from(DocumentChunk).where(DocumentChunk.organization_id == org)
    )
    top = (
        await db.execute(
            select(KnowledgeDocument.id, KnowledgeDocument.title, KnowledgeDocument.retrieval_count)
            .where(KnowledgeDocument.organization_id == org, KnowledgeDocument.retrieval_count > 0)
            .order_by(KnowledgeDocument.retrieval_count.desc())
            .limit(5)
        )
    ).all()
    embedder = get_embedder()
    stale = await db.scalar(
        select(func.count())
        .select_from(DocumentChunk)
        .where(
            DocumentChunk.organization_id == org,
            ~select(Embedding.id)
            .where(Embedding.chunk_id == DocumentChunk.id, Embedding.model == embedder.model)
            .exists(),
        )
    )
    return {
        "documents_by_status": {k.value: v for k, v in by_status.items()},
        "active_by_type": {k.value: v for k, v in by_type.items()},
        "active_by_category": categories,
        "chunks": chunks or 0,
        "chunks_missing_current_embeddings": stale or 0,
        "embedding_model": embedder.model,
        "semantic": not embedder.model.startswith("hashing"),
        "most_retrieved": [{"id": str(i), "title": t, "retrievals": n} for i, t, n in top],
    }


async def _create(
    db: AsyncSession,
    ctx: TenantContext,
    *,
    title: str,
    dtype: DocumentType,
    category: str | None,
    language: str,
    tags: list[str],
    data: bytes | None = None,
    filename: str | None = None,
    content_text: str | None = None,
    key: uuid.UUID | None = None,
    version: int = 1,
) -> KnowledgeDocument:
    doc = KnowledgeDocument(
        organization_id=ctx.organization_id,
        document_key=key or uuid.uuid4(),
        version=version,
        title=title.strip(),
        doc_type=dtype,
        status=DocumentStatus.UPLOADED,
        category=category or None,
        language=language,
        tags=[t.strip().lower() for t in tags if t.strip()][:20],
        file_name=filename,
        mime_type=MIME.get(dtype),
        uploaded_by_id=ctx.user_id,
        content_text=content_text,
    )
    db.add(doc)
    await db.flush()
    if data is not None:
        path = storage_path(ctx.organization_id, doc.id, filename or "document")
        await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(path.write_bytes, data)
        doc.storage_path, doc.size_bytes = str(path), len(data)
        doc.checksum_sha256 = hashlib.sha256(data).hexdigest()
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="knowledge.document_added",
        entity_type="knowledge_document",
        entity_id=doc.id,
        data={"title": doc.title, "type": dtype.value, "version": version},
    )
    run_after_commit(ingest_document, doc.id, celery_task="knowledge.ingest_document")
    return doc


async def _read_upload(file: UploadFile) -> bytes:
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise bad_request("file_too_large", f"Files must be {get_settings().max_upload_mb} MB or smaller")
    return data


@router.post("/documents", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def upload_document(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    category: str | None = Form(default=None),
    language: str = Form(default="en"),
    tags: str = Form(default=""),
    ctx: TenantContext = Depends(require("knowledge:write")),
    db: AsyncSession = Depends(get_db),
):
    _validate_lang(language)
    data = await _read_upload(file)
    try:
        dtype = detect_type(file.filename or "", data, get_settings().max_upload_mb * 1024 * 1024)
    except UploadRejected as exc:
        raise bad_request("invalid_file", str(exc)) from None
    checksum = hashlib.sha256(data).hexdigest()
    dup = await db.scalar(
        select(KnowledgeDocument.title).where(
            KnowledgeDocument.organization_id == ctx.organization_id,
            KnowledgeDocument.checksum_sha256 == checksum,
            KnowledgeDocument.is_active.is_(True),
        )
    )
    if dup:
        raise conflict("duplicate_document", f"This exact file is already in the knowledge base as '{dup}'")
    name = (file.filename or "document").rsplit("/", 1)[-1]
    return await _create(
        db,
        ctx,
        title=title or name.rsplit(".", 1)[0],
        dtype=dtype,
        category=category,
        language=language,
        tags=tags.split(","),
        data=data,
        filename=name,
    )


@router.post("/faqs", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def create_faq(
    body: FAQIn, ctx: TenantContext = Depends(require("knowledge:write")), db: AsyncSession = Depends(get_db)
):
    _validate_lang(body.language)
    return await _create(
        db,
        ctx,
        title=body.title,
        dtype=DocumentType.FAQ,
        category=body.category,
        language=body.language,
        tags=body.tags,
        content_text=body.content,
    )


@router.post("/documents/{doc_id}/versions", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def new_version(
    doc_id: uuid.UUID,
    file: UploadFile | None = File(default=None),
    content: str | None = Form(default=None),
    ctx: TenantContext = Depends(require("knowledge:write")),
    db: AsyncSession = Depends(get_db),
):
    """Upload a new version. The previous version is deactivated (kept for history), the new one is indexed."""
    prev = await _doc(db, ctx, doc_id)
    latest = await db.scalar(
        select(func.max(KnowledgeDocument.version)).where(
            KnowledgeDocument.organization_id == ctx.organization_id,
            KnowledgeDocument.document_key == prev.document_key,
        )
    )
    if prev.doc_type == DocumentType.FAQ:
        if not content:
            raise bad_request("content_required", "Provide the updated FAQ content")
        new = await _create(
            db,
            ctx,
            title=prev.title,
            dtype=DocumentType.FAQ,
            category=prev.category,
            language=prev.language,
            tags=prev.tags,
            content_text=content,
            key=prev.document_key,
            version=latest + 1,
        )
    else:
        if file is None:
            raise bad_request("file_required", "Upload the new file")
        data = await _read_upload(file)
        try:
            dtype = detect_type(file.filename or "", data, get_settings().max_upload_mb * 1024 * 1024)
        except UploadRejected as exc:
            raise bad_request("invalid_file", str(exc)) from None
        new = await _create(
            db,
            ctx,
            title=prev.title,
            dtype=dtype,
            category=prev.category,
            language=prev.language,
            tags=prev.tags,
            data=data,
            filename=(file.filename or "document").rsplit("/", 1)[-1],
            key=prev.document_key,
            version=latest + 1,
        )
    siblings = await db.scalars(
        select(KnowledgeDocument).where(
            KnowledgeDocument.organization_id == ctx.organization_id,
            KnowledgeDocument.document_key == prev.document_key,
            KnowledgeDocument.id != new.id,
        )
    )
    for s in siblings:
        s.is_active = False
        if s.status == DocumentStatus.INDEXED:
            s.status = DocumentStatus.INACTIVE
    return new


@router.get("/documents/{doc_id}", response_model=DocumentDetail)
async def get_document(
    doc_id: uuid.UUID, ctx: TenantContext = Depends(require("knowledge:read")), db: AsyncSession = Depends(get_db)
):
    d = await _doc(db, ctx, doc_id)
    chunks = await db.scalars(
        select(DocumentChunk).where(DocumentChunk.document_id == d.id).order_by(DocumentChunk.chunk_index)
    )
    versions = await db.scalars(
        select(KnowledgeDocument)
        .where(
            KnowledgeDocument.organization_id == ctx.organization_id, KnowledgeDocument.document_key == d.document_key
        )
        .order_by(KnowledgeDocument.version.desc())
    )
    return DocumentDetail(
        **DocumentOut.model_validate(d).model_dump(),
        chunks=[ChunkOut.model_validate(c) for c in chunks],
        versions=[DocumentOut.model_validate(v) for v in versions],
        content_preview=(d.content_text or "")[:4000] or None,
    )


@router.patch("/documents/{doc_id}", response_model=DocumentOut)
async def update_document(
    doc_id: uuid.UUID,
    body: DocumentUpdateIn,
    ctx: TenantContext = Depends(require("knowledge:write")),
    db: AsyncSession = Depends(get_db),
):
    d = await _doc(db, ctx, doc_id)
    changes = body.model_dump(exclude_unset=True)
    _validate_lang(changes.get("language"))
    if changes.get("is_active") is True and d.status == DocumentStatus.FAILED:
        raise bad_request("document_failed", "Fix or re-upload this document before activating it")
    if "is_active" in changes and changes["is_active"] != d.is_active:
        ctx.ensure("knowledge:publish")
        if changes["is_active"]:  # one active version per document
            others = await db.scalars(
                select(KnowledgeDocument).where(
                    KnowledgeDocument.organization_id == ctx.organization_id,
                    KnowledgeDocument.document_key == d.document_key,
                    KnowledgeDocument.id != d.id,
                )
            )
            for o in others:
                o.is_active = False
                if o.status == DocumentStatus.INDEXED:
                    o.status = DocumentStatus.INACTIVE
            d.status = DocumentStatus.INDEXED if d.chunk_count else d.status
        else:
            d.status = DocumentStatus.INACTIVE if d.status == DocumentStatus.INDEXED else d.status
    for k, v in changes.items():
        setattr(d, k, [t.lower() for t in v] if k == "tags" else v)
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="knowledge.document_updated",
        entity_type="knowledge_document",
        entity_id=d.id,
        data={"fields": sorted(changes)},
    )
    await db.flush()
    await db.refresh(d)
    return d


@router.post("/documents/{doc_id}/reprocess", response_model=DocumentOut, status_code=status.HTTP_202_ACCEPTED)
async def reprocess(
    doc_id: uuid.UUID, ctx: TenantContext = Depends(require("knowledge:write")), db: AsyncSession = Depends(get_db)
):
    d = await _doc(db, ctx, doc_id)
    d.status = DocumentStatus.UPLOADED
    run_after_commit(ingest_document, d.id, celery_task="knowledge.ingest_document")
    return d


@router.delete("/documents/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    doc_id: uuid.UUID, ctx: TenantContext = Depends(require("knowledge:publish")), db: AsyncSession = Depends(get_db)
):
    """Deletes this version, its chunks and embeddings (cascade) and the stored file."""
    from pathlib import Path

    d = await _doc(db, ctx, doc_id)
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="knowledge.document_deleted",
        entity_type="knowledge_document",
        entity_id=d.id,
        data={"title": d.title, "version": d.version},
    )
    if d.storage_path:
        await asyncio.to_thread(Path(d.storage_path).unlink, missing_ok=True)
    await db.delete(d)


@router.post("/search")
async def search(
    body: SearchIn, ctx: TenantContext = Depends(require("knowledge:read")), db: AsyncSession = Depends(get_db)
):
    """Retrieval playground: the same hybrid search the AI uses, with every score exposed."""
    hits = await hybrid_search(
        db, ctx.organization_id, body.query, k=body.k, category=body.category, language=body.language
    )
    st = get_settings()
    return {
        "query": body.query,
        "threshold": st.retrieval_min_score,
        "min_coverage": st.retrieval_min_coverage,
        "embedding_model": get_embedder().model,
        "results": [{**h.as_source(), "relevant": is_relevant(h)} for h in hits],
    }


@router.post("/reindex", status_code=status.HTTP_202_ACCEPTED)
async def reindex(ctx: TenantContext = Depends(require("knowledge:publish"))):
    run_after_commit(reembed_workspace, ctx.organization_id)
    return {"status": "scheduled", "embedding_model": get_embedder().model}
