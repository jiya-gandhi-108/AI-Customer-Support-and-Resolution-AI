import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    Computed,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, DemoFlag, TenantOwned, Timestamps, UUIDPk
from app.models.enums import DocumentStatus, DocumentType, GapSignal, GapStatus, db_enum

EMBEDDING_DIM = 768


class KnowledgeDocument(UUIDPk, Timestamps, TenantOwned, DemoFlag, Base):
    __tablename__ = "knowledge_documents"
    __table_args__ = (
        UniqueConstraint("organization_id", "document_key", "version"),
        Index("ix_kdocs_org_active", "organization_id", "is_active"),
    )

    # Stable identity across versions; a new upload of the same doc bumps `version`.
    document_key: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, default=uuid.uuid4)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    doc_type: Mapped[DocumentType] = mapped_column(db_enum(DocumentType, "document_type"), nullable=False)
    status: Mapped[DocumentStatus] = mapped_column(
        db_enum(DocumentStatus, "document_status"), default=DocumentStatus.UPLOADED, nullable=False
    )
    category: Mapped[str | None] = mapped_column(String(120))
    language: Mapped[str] = mapped_column(String(10), default="en", server_default="en", nullable=False)
    tags: Mapped[list[str]] = mapped_column(ARRAY(String(60)), default=list, server_default="{}", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    storage_path: Mapped[str | None] = mapped_column(String(500))
    file_name: Mapped[str | None] = mapped_column(String(300))
    mime_type: Mapped[str | None] = mapped_column(String(120))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    checksum_sha256: Mapped[str | None] = mapped_column(String(64))
    content_text: Mapped[str | None] = mapped_column(Text)  # cleaned full text (FAQs are authored here)
    error: Mapped[str | None] = mapped_column(Text)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    retrieval_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    uploaded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    source_gap_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))  # created from a knowledge gap
    approved_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DocumentChunk(UUIDPk, CreatedAt, TenantOwned, Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index"),
        Index("ix_chunks_tsv", "search_vector", postgresql_using="gin"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("knowledge_documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    heading_path: Mapped[str | None] = mapped_column(String(500))
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_metadata: Mapped[dict] = mapped_column("metadata", JSONB, default=dict, server_default="{}")
    # 'simple' config keeps multilingual text searchable without language-specific stemming.
    search_vector: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('simple', coalesce(content, ''))", persisted=True)
    )


class Embedding(UUIDPk, CreatedAt, TenantOwned, Base):
    __tablename__ = "embeddings"
    __table_args__ = (
        UniqueConstraint("chunk_id", "model"),
        Index(
            "ix_embeddings_vector_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    chunk_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_chunks.id", ondelete="CASCADE"), nullable=False
    )
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM), nullable=False)


class KnowledgeGapRecord(UUIDPk, Timestamps, TenantOwned, Base):
    __tablename__ = "knowledge_gap_records"
    __table_args__ = (Index("ix_gaps_org_status", "organization_id", "status"),)

    topic: Mapped[str] = mapped_column(String(300), nullable=False)
    topic_key: Mapped[str] = mapped_column(String(200), nullable=False, index=True)  # normalized cluster key
    description: Mapped[str | None] = mapped_column(Text)
    signals: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list, server_default="{}", nullable=False)
    primary_signal: Mapped[GapSignal] = mapped_column(db_enum(GapSignal, "gap_signal"), nullable=False)
    status: Mapped[GapStatus] = mapped_column(db_enum(GapStatus, "gap_status"), default=GapStatus.OPEN, nullable=False)
    affected_conversations: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    sample_questions: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    conversation_ids: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    suggested_category: Mapped[str | None] = mapped_column(String(120))
    recommendation: Mapped[str | None] = mapped_column(Text)
    draft_document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("knowledge_documents.id", ondelete="SET NULL")
    )
    avg_retrieval_score: Mapped[float | None] = mapped_column(Float)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Before/after counts used to measure whether a published article reduced unresolved questions.
    unresolved_before: Mapped[int | None] = mapped_column(Integer)
    unresolved_after: Mapped[int | None] = mapped_column(Integer)
    # e.g. contradictory documents: [{"unit": "days", "values": {"14": [doc ids], "30": [doc ids]}}]
    evidence: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    # Draft article under review. Nothing reaches the knowledge base until a person approves and publishes it.
    draft_title: Mapped[str | None] = mapped_column(String(300))
    draft_content: Mapped[str | None] = mapped_column(Text)
    draft_origin: Mapped[str | None] = mapped_column(String(20))  # llm | template | human
    draft_updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class KnowledgeGapEvent(UUIDPk, CreatedAt, TenantOwned, Base):
    """One observation of a gap signal. Gaps are aggregates of these; trends and before/after impact use them."""

    __tablename__ = "knowledge_gap_events"
    __table_args__ = (
        Index("ix_gap_events_org_created", "organization_id", "created_at"),
        Index("ix_gap_events_gap_created", "gap_id", "created_at"),
    )

    gap_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("knowledge_gap_records.id", ondelete="CASCADE"), nullable=False
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="SET NULL")
    )
    message_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    execution_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    signal: Mapped[GapSignal] = mapped_column(db_enum(GapSignal, "gap_signal"), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str | None] = mapped_column(String(10))
    intent: Mapped[str | None] = mapped_column(String(60))
    retrieval_score: Mapped[float | None] = mapped_column(Float)
