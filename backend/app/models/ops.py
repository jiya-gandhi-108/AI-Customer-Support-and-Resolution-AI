import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, INET, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, TenantOwned, Timestamps, UUIDPk
from app.models.enums import HandlingMode, IntegrationStatus, SLAEventType, SLAMetric, db_enum


class AutomationRule(UUIDPk, Timestamps, TenantOwned, Base):
    """Trigger → Conditions → Actions. Conditions/actions are validated, declarative JSON — never code."""

    __tablename__ = "automation_rules"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    trigger: Mapped[str] = mapped_column(String(60), nullable=False)  # ticket.created, sla.at_risk, ...
    # {"all": [{"field": "ticket.category", "op": "eq", "value": "delivery"}, ...]}
    conditions: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    # [{"type": "assign_agent", "params": {...}}, ...]
    actions: Mapped[list[dict]] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    run_order: Mapped[int] = mapped_column(Integer, default=100, server_default="100", nullable=False)
    stop_processing: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    execution_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    last_executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AutomationExecution(UUIDPk, CreatedAt, TenantOwned, Base):
    __tablename__ = "automation_executions"
    __table_args__ = (Index("ix_auto_exec_rule_created", "rule_id", "created_at"),)

    rule_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("automation_rules.id", ondelete="CASCADE"), nullable=False
    )
    trigger_event: Mapped[str] = mapped_column(String(60), nullable=False)
    subject_type: Mapped[str] = mapped_column(String(40), nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    matched: Mapped[bool] = mapped_column(Boolean, nullable=False)
    actions_result: Mapped[list[dict]] = mapped_column(JSONB, default=list, server_default="[]")
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # succeeded | failed | skipped
    error: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)


class Integration(UUIDPk, Timestamps, TenantOwned, Base):
    __tablename__ = "integrations"
    __table_args__ = (UniqueConstraint("organization_id", "provider", "name"),)

    provider: Mapped[str] = mapped_column(String(40), nullable=False)  # shopify | hubspot | email | rest | widget
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[IntegrationStatus] = mapped_column(
        db_enum(IntegrationStatus, "integration_status"), default=IntegrationStatus.DISCONNECTED, nullable=False
    )
    config: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)  # non-secret
    encrypted_credentials: Mapped[str | None] = mapped_column(Text)  # Fernet token; never sent to frontend
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    sync_history: Mapped[list[dict]] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)


class Notification(UUIDPk, CreatedAt, TenantOwned, Base):
    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_user_unread", "user_id", "read_at"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    type: Mapped[str] = mapped_column(String(60), nullable=False)  # sla.at_risk, approval.requested, ...
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str | None] = mapped_column(Text)
    link: Mapped[str | None] = mapped_column(String(500))
    data: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditLog(Base):
    """Append-only, hash-chained audit trail. UPDATE/DELETE are rejected by a DB trigger."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_org_created", "organization_id", "created_at"),
        Index("ix_audit_org_entity", "organization_id", "entity_type", "entity_id"),
        Index("ix_audit_execution", "execution_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    actor_type: Mapped[str] = mapped_column(String(20), nullable=False)  # user | ai | system | widget
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(60))
    entity_id: Mapped[str | None] = mapped_column(String(80))
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    execution_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    data: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    ip_address: Mapped[str | None] = mapped_column(INET)
    request_id: Mapped[str | None] = mapped_column(String(64))
    prev_hash: Mapped[str | None] = mapped_column(String(64))
    row_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class SupportedLanguage(UUIDPk, Timestamps, TenantOwned, Base):
    __tablename__ = "supported_languages"
    __table_args__ = (UniqueConstraint("organization_id", "code"),)

    code: Mapped[str] = mapped_column(String(10), nullable=False)  # BCP-47, e.g. en, hi, pt-BR
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    native_name: Mapped[str] = mapped_column(String(60), nullable=False)
    is_rtl: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)


class SLAPolicy(UUIDPk, Timestamps, TenantOwned, Base):
    __tablename__ = "sla_policies"

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    # {"critical": {"first_response_minutes": 15, "resolution_minutes": 240}, "high": {...}, ...}
    targets: Mapped[dict] = mapped_column(JSONB, nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC", server_default="UTC", nullable=False)
    use_business_hours: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    # {"mon": [["09:00","18:00"]], ...}
    business_hours: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    holidays: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    at_risk_threshold: Mapped[float] = mapped_column(default=0.75, server_default="0.75", nullable=False)
    # [{"when": "at_risk"|"breached", "priority_min": "high", "action": "notify_manager"|"reassign"|...}]
    escalation_policy: Mapped[list[dict]] = mapped_column(JSONB, default=list, server_default="[]")
    applies_to_categories: Mapped[list[str]] = mapped_column(ARRAY(String(60)), default=list, server_default="{}")


class SLAEvent(UUIDPk, CreatedAt, TenantOwned, Base):
    __tablename__ = "sla_events"
    __table_args__ = (Index("ix_sla_events_ticket_created", "ticket_id", "created_at"),)

    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False
    )
    policy_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sla_policies.id", ondelete="SET NULL")
    )
    metric: Mapped[SLAMetric] = mapped_column(db_enum(SLAMetric, "sla_metric"), nullable=False)
    event_type: Mapped[SLAEventType] = mapped_column(db_enum(SLAEventType, "sla_event_type"), nullable=False)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    risk_score: Mapped[float | None] = mapped_column()
    risk_factors: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")


class WidgetConfiguration(UUIDPk, Timestamps, TenantOwned, Base):
    __tablename__ = "widget_configurations"
    __table_args__ = (UniqueConstraint("organization_id"),)

    title: Mapped[str] = mapped_column(String(120), default="Support", server_default="Support", nullable=False)
    welcome_message: Mapped[str] = mapped_column(
        Text, default="Hi! How can we help?", server_default="Hi! How can we help?", nullable=False
    )
    brand_color: Mapped[str] = mapped_column(String(9), default="#4F46E5", server_default="#4F46E5", nullable=False)
    logo_url: Mapped[str | None] = mapped_column(String(500))
    position: Mapped[str] = mapped_column(String(20), default="bottom-right", server_default="bottom-right")
    supported_languages: Mapped[list[str]] = mapped_column(ARRAY(String(10)), default=list, server_default="{}")
    handling_mode: Mapped[HandlingMode] = mapped_column(
        db_enum(HandlingMode, "handling_mode"), default=HandlingMode.AI, nullable=False
    )
    knowledge_categories: Mapped[list[str]] = mapped_column(ARRAY(String(120)), default=list, server_default="{}")
    business_hours: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    escalation_contact: Mapped[str | None] = mapped_column(String(320))
    enabled_features: Mapped[dict] = mapped_column(
        JSONB,
        default=lambda: {"attachments": True, "human_escalation": True, "csat": True},
        server_default='{"attachments": true, "human_escalation": true, "csat": true}',
    )
    allowed_origins: Mapped[list[str]] = mapped_column(ARRAY(String(300)), default=list, server_default="{}")
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    test_mode: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    rate_limit_per_minute: Mapped[int] = mapped_column(Integer, default=20, server_default="20", nullable=False)


class WidgetSession(UUIDPk, Timestamps, TenantOwned, Base):
    __tablename__ = "widget_sessions"
    __table_args__ = (Index("ix_widget_sessions_token", "session_token_hash", unique=True),)

    session_token_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customers.id", ondelete="SET NULL")
    )
    origin: Mapped[str] = mapped_column(String(300), nullable=False)
    user_agent: Mapped[str | None] = mapped_column(String(500))
    ip_hash: Mapped[str | None] = mapped_column(String(64))
    language: Mapped[str | None] = mapped_column(String(10))
    is_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    blocked: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="SET NULL")
    )
    message_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
