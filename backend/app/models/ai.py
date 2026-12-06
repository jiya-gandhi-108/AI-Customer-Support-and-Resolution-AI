import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, TenantOwned, Timestamps, UUIDPk
from app.models.enums import (
    ApprovalStatus,
    ExecutionStatus,
    QualityOutcome,
    ToolCallStatus,
    TraceStatus,
    db_enum,
)


class AgentExecution(UUIDPk, Timestamps, TenantOwned, Base):
    """One run of the resolution graph for one inbound message (or copilot request)."""

    __tablename__ = "agent_executions"
    __table_args__ = (
        Index("ix_exec_org_started", "organization_id", "started_at"),
        Index("ix_exec_conversation", "conversation_id"),
    )

    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="SET NULL")
    )
    trigger_message_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    trigger: Mapped[str] = mapped_column(String(30), nullable=False)  # inbound_message | copilot | eval | resume
    graph_version: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[ExecutionStatus] = mapped_column(
        db_enum(ExecutionStatus, "execution_status"), default=ExecutionStatus.RUNNING, nullable=False
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    outcome: Mapped[str | None] = mapped_column(String(40))  # answered | clarified | acted | escalated | blocked
    outcome_reason: Mapped[str | None] = mapped_column(Text)
    # Concise decision summary for the audit view (never hidden chain-of-thought).
    summary: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    final_state: Mapped[dict | None] = mapped_column(JSONB)
    total_input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    total_output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    estimated_cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=0, server_default="0")
    error: Mapped[str | None] = mapped_column(Text)


class AgentTrace(UUIDPk, CreatedAt, TenantOwned, Base):
    """One node execution inside an AgentExecution."""

    __tablename__ = "agent_traces"
    __table_args__ = (Index("ix_traces_execution_seq", "execution_id", "sequence"),)

    execution_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_executions.id", ondelete="CASCADE"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    node: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    status: Mapped[TraceStatus] = mapped_column(db_enum(TraceStatus, "trace_status"), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    input_summary: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    output: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    decision_summary: Mapped[str | None] = mapped_column(Text)
    model_provider: Mapped[str | None] = mapped_column(String(40))
    model_name: Mapped[str | None] = mapped_column(String(80))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    estimated_cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=0, server_default="0")
    error: Mapped[str | None] = mapped_column(Text)


class ToolCall(UUIDPk, Timestamps, TenantOwned, Base):
    __tablename__ = "tool_calls"
    __table_args__ = (
        UniqueConstraint("organization_id", "idempotency_key"),
        Index("ix_tool_calls_execution", "execution_id"),
    )

    execution_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_executions.id", ondelete="SET NULL")
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="SET NULL")
    )
    tool_name: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    is_state_changing: Mapped[bool] = mapped_column(nullable=False)
    arguments: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    status: Mapped[ToolCallStatus] = mapped_column(db_enum(ToolCallStatus, "tool_call_status"), nullable=False)
    result: Mapped[dict | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    requested_by: Mapped[str] = mapped_column(String(20), nullable=False)  # ai | user | automation
    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    policy_decision: Mapped[dict | None] = mapped_column(JSONB)
    attempt: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer)


class ApprovalRequest(UUIDPk, Timestamps, TenantOwned, Base):
    __tablename__ = "approval_requests"
    __table_args__ = (Index("ix_approvals_org_status", "organization_id", "status"),)

    tool_call_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tool_calls.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    execution_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_executions.id", ondelete="SET NULL")
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="SET NULL")
    )
    action_summary: Mapped[str] = mapped_column(Text, nullable=False)
    risk_level: Mapped[str] = mapped_column(String(20), nullable=False)  # low | medium | high
    required_permission: Mapped[str] = mapped_column(String(80), nullable=False)
    evidence: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    status: Mapped[ApprovalStatus] = mapped_column(
        db_enum(ApprovalStatus, "approval_status"), default=ApprovalStatus.PENDING, nullable=False
    )
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EvaluationRun(UUIDPk, Timestamps, TenantOwned, Base):
    """Offline runs over the labelled evaluation dataset, and evaluator calibration runs."""

    __tablename__ = "evaluation_runs"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    run_type: Mapped[str] = mapped_column(String(40), nullable=False)  # pipeline | quality_calibration
    dataset_version: Mapped[str] = mapped_column(String(40), nullable=False)
    graph_version: Mapped[str | None] = mapped_column(String(40))
    model_config_: Mapped[dict] = mapped_column("model_config", JSONB, default=dict, server_default="{}")
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # running | completed | failed
    case_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    per_language_metrics: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    failures: Mapped[list[dict]] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ResponseQualityScore(UUIDPk, CreatedAt, TenantOwned, Base):
    __tablename__ = "response_quality_scores"
    __table_args__ = (Index("ix_quality_org_created", "organization_id", "created_at"),)

    execution_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_executions.id", ondelete="SET NULL")
    )
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("messages.id", ondelete="SET NULL")
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="SET NULL")
    )
    evaluation_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("evaluation_runs.id", ondelete="SET NULL")
    )
    draft_text: Mapped[str] = mapped_column(Text, nullable=False)
    overall_score: Mapped[float] = mapped_column(Float, nullable=False)
    # {relevance: {score, passed, evidence}, accuracy: ..., ... 9 dimensions}
    dimensions: Mapped[dict] = mapped_column(JSONB, nullable=False)
    deterministic_checks: Mapped[list[dict]] = mapped_column(JSONB, default=list, server_default="[]")
    failed_checks: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    suggestions: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    outcome: Mapped[QualityOutcome] = mapped_column(db_enum(QualityOutcome, "quality_outcome"), nullable=False)
    thresholds: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    evaluator_model: Mapped[str | None] = mapped_column(String(80))
    human_label: Mapped[str | None] = mapped_column(String(20))  # for calibration: pass | review | block
    human_reviewer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
