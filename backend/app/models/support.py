import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, CreatedAt, DemoFlag, TenantOwned, Timestamps, UUIDPk
from app.models.enums import (
    AIHandlingStatus,
    Channel,
    ConversationStatus,
    HandlingMode,
    MessageSender,
    Priority,
    Sentiment,
    TicketStatus,
    db_enum,
)


class Conversation(UUIDPk, Timestamps, TenantOwned, DemoFlag, Base):
    __tablename__ = "conversations"
    __table_args__ = (
        Index("ix_conversations_org_status_last", "organization_id", "status", "last_message_at"),
        Index("ix_conversations_org_assignee", "organization_id", "assigned_agent_id"),
        Index("ix_conversations_org_customer", "organization_id", "customer_id"),
        Index("ix_conversations_org_csat", "organization_id", "csat_submitted_at"),
        CheckConstraint("csat_score IS NULL OR csat_score BETWEEN 1 AND 5", name="csat_range"),
    )

    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customers.id", ondelete="CASCADE"), nullable=False
    )
    channel: Mapped[Channel] = mapped_column(db_enum(Channel, "channel"), nullable=False)
    # Started from the widget's test mode or the dashboard preview; excluded from analytics.
    is_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    status: Mapped[ConversationStatus] = mapped_column(
        db_enum(ConversationStatus, "conversation_status"), default=ConversationStatus.OPEN, nullable=False
    )
    handling_mode: Mapped[HandlingMode] = mapped_column(
        db_enum(HandlingMode, "handling_mode"), default=HandlingMode.COPILOT, nullable=False
    )
    priority: Mapped[Priority] = mapped_column(db_enum(Priority, "priority"), default=Priority.NORMAL, nullable=False)
    sentiment: Mapped[Sentiment | None] = mapped_column(db_enum(Sentiment, "sentiment"))
    category: Mapped[str | None] = mapped_column(String(60))
    assigned_agent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    subject: Mapped[str | None] = mapped_column(String(300))
    language: Mapped[str | None] = mapped_column(String(10))  # current preferred language
    # Rolling conversational memory used by the AI runtime.
    summary: Mapped[str | None] = mapped_column(Text)
    entity_memory: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    pending_question: Mapped[dict | None] = mapped_column(JSONB)
    unread_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_response_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    escalation_reason: Mapped[str | None] = mapped_column(Text)
    handoff_summary: Mapped[dict | None] = mapped_column(JSONB)
    csat_score: Mapped[int | None] = mapped_column(Integer)  # 1-5, only ever set by the customer
    csat_comment: Mapped[str | None] = mapped_column(Text)
    csat_submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    widget_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("widget_sessions.id", ondelete="SET NULL")
    )

    messages: Mapped[list["Message"]] = relationship(back_populates="conversation", order_by="Message.created_at")


class Message(UUIDPk, CreatedAt, TenantOwned, Base):
    __tablename__ = "messages"
    __table_args__ = (Index("ix_messages_conversation_created", "conversation_id", "created_at"),)

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    sender_type: Mapped[MessageSender] = mapped_column(db_enum(MessageSender, "message_sender"), nullable=False)
    sender_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    # The exact text the sender wrote. Never modified after insert.
    original_text: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_text: Mapped[str | None] = mapped_column(Text)
    translated_text: Mapped[str | None] = mapped_column(Text)  # internal-language rendering for agents
    language: Mapped[str | None] = mapped_column(String(10))
    language_confidence: Mapped[float | None] = mapped_column(Float)
    is_mixed_language: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    # {intents:[{label,score}], entities:{...}, sentiment, urgency} produced by an execution.
    ai_annotations: Mapped[dict | None] = mapped_column(JSONB)
    execution_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_executions.id", ondelete="SET NULL")
    )
    attachments: Mapped[list[dict]] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    edited_text: Mapped[str | None] = mapped_column(Text)
    client_message_id: Mapped[str | None] = mapped_column(String(80))  # dedupe retried sends

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class Ticket(UUIDPk, Timestamps, TenantOwned, DemoFlag, Base):
    __tablename__ = "tickets"
    __table_args__ = (
        UniqueConstraint("organization_id", "number"),
        Index("ix_tickets_org_status_priority", "organization_id", "status", "priority"),
        Index("ix_tickets_org_assignee", "organization_id", "assigned_agent_id"),
        Index("ix_tickets_org_customer", "organization_id", "customer_id"),
        Index("ix_tickets_org_created", "organization_id", "created_at"),
    )

    number: Mapped[int] = mapped_column(Integer, nullable=False)  # per-org sequence, shown as #1042
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customers.id", ondelete="CASCADE"), nullable=False
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="SET NULL")
    )
    subject: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String(60))
    priority: Mapped[Priority] = mapped_column(db_enum(Priority, "priority"), default=Priority.NORMAL, nullable=False)
    status: Mapped[TicketStatus] = mapped_column(
        db_enum(TicketStatus, "ticket_status"), default=TicketStatus.NEW, nullable=False
    )
    assigned_agent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    ai_handling_status: Mapped[AIHandlingStatus] = mapped_column(
        db_enum(AIHandlingStatus, "ai_handling_status"), default=AIHandlingStatus.NOT_HANDLED, nullable=False
    )
    tags: Mapped[list[str]] = mapped_column(ARRAY(String(60)), default=list, server_default="{}", nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_response_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="SET NULL")
    )
    sla_policy_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sla_policies.id", ondelete="SET NULL")
    )
    first_response_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sla_status: Mapped[str | None] = mapped_column(String(20))  # on_track | at_risk | breached | paused
    sla_risk_score: Mapped[float | None] = mapped_column(Float)
    # Phase 7: explained risk, pause bookkeeping (waiting on the customer stops the resolution clock), escalation.
    sla_risk_factors: Mapped[list[dict]] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    sla_paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sla_paused_minutes: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    sla_escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sla_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reopened_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)


class TicketEvent(UUIDPk, CreatedAt, TenantOwned, Base):
    """Activity history of a ticket (status changes, assignment, merges, SLA, ...)."""

    __tablename__ = "ticket_events"
    __table_args__ = (Index("ix_ticket_events_ticket_created", "ticket_id", "created_at"),)

    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False
    )
    actor_type: Mapped[str] = mapped_column(String(20), nullable=False)  # user | ai | system | automation
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    event_type: Mapped[str] = mapped_column(String(60), nullable=False)
    from_value: Mapped[str | None] = mapped_column(String(200))
    to_value: Mapped[str | None] = mapped_column(String(200))
    data: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)


class InternalNote(UUIDPk, Timestamps, TenantOwned, Base):
    __tablename__ = "internal_notes"

    author_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="CASCADE"), index=True
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    customer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customers.id", ondelete="CASCADE"), index=True
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    is_ai_drafted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
