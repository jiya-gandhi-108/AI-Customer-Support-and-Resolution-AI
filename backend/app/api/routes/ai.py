import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.ai.copilot import check_draft, copilot_view
from app.ai.evaluation import DEFAULT_QUALITY
from app.ai.graph import GRAPH_VERSION
from app.ai.policy import DEFAULT_THRESHOLDS
from app.ai.providers import factory
from app.ai.providers.factory import provider_status
from app.ai.runtime import ai_settings
from app.api.deps import TenantContext, require
from app.core.config import get_settings
from app.core.errors import AppError, bad_request, not_found
from app.db.session import get_db
from app.models import AgentExecution, AgentTrace, Conversation, Message
from app.models.enums import MessageSender
from app.schemas.common import Page
from app.services.ai_dispatch import schedule_ai
from app.services.audit import record_audit

router = APIRouter(tags=["ai"])

PIPELINE = [
    ("message_normalizer", "Clean text, flag prompt-injection patterns", 3),
    ("language_detector", "Script + stopword language identification", 3),
    ("context_retriever", "History, entity memory, pending question, follow-up resolution", 3),
    ("intent_classifier", "Structured LLM understanding (multi-intent, entities, sentiment)", 3),
    ("entity_extractor", "Merge regex + LLM entities; verify against workspace records", 3),
    ("sentiment_analyzer", "Sentiment, urgency, escalation signals", 3),
    ("ambiguity_detector", "Missing/unverified information → one clarification question", 3),
    ("knowledge_retriever", "Hybrid retrieval over the knowledge base", 4),
    ("action_planner", "Deterministic plan: clarify / answer / act / await approval / hand off", 3),
    ("policy_validator", "Deterministic permission and policy checks", 3),
    ("tool_executor", "Run authorized tools; Copilot/Human modes only suggest write actions", 4),
    ("human_approval", "Open approval requests for sensitive actions; decided in the approvals queue", 4),
    ("response_generator", "Draft the reply in the customer's language", 3),
    (
        "response_quality_evaluator",
        "Nine-dimension scoring; deterministic vetoes, optional LLM judge → pass/review/block",
        5,
    ),
    ("conversation_persister", "Save annotations, memory, reply, hand-off", 3),
    ("audit_logger", "Record execution, traces and audit entry", 3),
]


class ExecutionBrief(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID | None
    trigger: str
    status: str
    outcome: str | None
    outcome_reason: str | None
    started_at: datetime
    duration_ms: int | None
    total_input_tokens: int
    total_output_tokens: int
    estimated_cost_usd: Decimal | None
    provider: str | None
    top_intent: str | None
    language: str | None
    suggested_reply: str | None


class TraceOut(BaseModel):
    sequence: int
    node: str
    status: str
    started_at: datetime
    duration_ms: int
    decision_summary: str | None
    model_provider: str | None = None
    model_name: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    output: dict | None = None
    input_summary: dict | None = None
    error: str | None = None


class ExecutionDetail(ExecutionBrief):
    graph_version: str
    summary: dict
    error: str | None
    traces: list[TraceOut]
    debug: bool


def _brief(ex: AgentExecution) -> ExecutionBrief:
    s = ex.summary or {}
    intents = s.get("intents") or []
    return ExecutionBrief(
        id=ex.id,
        conversation_id=ex.conversation_id,
        trigger=ex.trigger,
        status=ex.status.value,
        outcome=ex.outcome,
        outcome_reason=ex.outcome_reason,
        started_at=ex.started_at,
        duration_ms=ex.duration_ms,
        total_input_tokens=ex.total_input_tokens,
        total_output_tokens=ex.total_output_tokens,
        estimated_cost_usd=ex.estimated_cost_usd if s.get("cost_known") else None,
        provider=s.get("provider"),
        top_intent=intents[0]["label"] if intents else None,
        language=s.get("language"),
        suggested_reply=s.get("suggested_reply"),
    )


@router.post("/conversations/{conv_id}/ai/run", status_code=status.HTTP_202_ACCEPTED)
async def run_ai(
    conv_id: uuid.UUID,
    background: BackgroundTasks,
    ctx: TenantContext = Depends(require("conversations:reply")),
    db: AsyncSession = Depends(get_db),
):
    """Analyse the latest customer message on demand (Copilot)."""
    conv = await db.scalar(
        select(Conversation).where(Conversation.id == conv_id, Conversation.organization_id == ctx.organization_id)
    )
    if conv is None:
        raise not_found("Conversation")
    msg = await db.scalar(
        select(Message)
        .where(Message.conversation_id == conv.id, Message.sender_type == MessageSender.CUSTOMER)
        .order_by(Message.created_at.desc())
        .limit(1)
    )
    if msg is None:
        raise bad_request("no_customer_message", "There is no customer message to analyse yet")
    state = schedule_ai(background, ctx.organization_id, conv.id, msg.id, trigger="copilot")
    return {"status": state, "message_id": str(msg.id)}


@router.get("/conversations/{conv_id}/executions", response_model=list[ExecutionBrief])
async def conversation_executions(
    conv_id: uuid.UUID,
    ctx: TenantContext = Depends(require("conversations:read")),
    db: AsyncSession = Depends(get_db),
    limit: int = Query(20, ge=1, le=100),
):
    from app.models import Conversation

    if not await db.scalar(
        select(Conversation.id).where(Conversation.id == conv_id, Conversation.organization_id == ctx.organization_id)
    ):
        raise not_found("Conversation")
    rows = await db.scalars(
        select(AgentExecution)
        .where(AgentExecution.organization_id == ctx.organization_id, AgentExecution.conversation_id == conv_id)
        .order_by(AgentExecution.started_at.desc())
        .limit(limit)
    )
    return [_brief(r) for r in rows]


@router.get("/ai/executions", response_model=Page[ExecutionBrief])
async def list_executions(
    ctx: TenantContext = Depends(require("conversations:read")),
    db: AsyncSession = Depends(get_db),
    status_: str | None = Query(default=None, alias="status"),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
):
    f = [AgentExecution.organization_id == ctx.organization_id]
    if status_:
        f.append(AgentExecution.status == status_)
    total = await db.scalar(select(func.count()).select_from(AgentExecution).where(*f))
    rows = await db.scalars(
        select(AgentExecution)
        .where(*f)
        .order_by(AgentExecution.started_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return Page(items=[_brief(r) for r in rows], total=total or 0, page=page, page_size=page_size)


@router.get("/ai/executions/{execution_id}", response_model=ExecutionDetail)
async def get_execution(
    execution_id: uuid.UUID,
    ctx: TenantContext = Depends(require("conversations:read")),
    db: AsyncSession = Depends(get_db),
):
    ex = await db.scalar(
        select(AgentExecution).where(
            AgentExecution.id == execution_id, AgentExecution.organization_id == ctx.organization_id
        )
    )
    if ex is None:
        raise not_found("Execution")
    debug = ctx.can("audit:debug")
    traces = await db.scalars(select(AgentTrace).where(AgentTrace.execution_id == ex.id).order_by(AgentTrace.sequence))
    out = []
    for t in traces:
        item = TraceOut(
            sequence=t.sequence,
            node=t.node,
            status=t.status.value,
            started_at=t.started_at,
            duration_ms=t.duration_ms,
            decision_summary=t.decision_summary,
            error=t.error if debug else None,
        )
        if debug:  # model metadata, token usage and raw node outputs are restricted to developers/admins
            item.model_provider, item.model_name = t.model_provider, t.model_name
            item.input_tokens, item.output_tokens = t.input_tokens, t.output_tokens
            item.output, item.input_summary = t.output, t.input_summary
        out.append(item)
    return ExecutionDetail(
        **_brief(ex).model_dump(),
        graph_version=ex.graph_version,
        summary=ex.summary or {},
        error=ex.error if debug else (ex.error and "Processing error"),
        traces=out,
        debug=debug,
    )


class AISettingsOut(BaseModel):
    thresholds: dict
    quality: dict
    analyze_in_human_mode: bool
    provider: dict
    execution_mode: str
    graph_version: str
    pipeline: list[dict]


class AISettingsIn(BaseModel):
    intent_min: float | None = Field(default=None, ge=0, le=1)
    language_min: float | None = Field(default=None, ge=0, le=1)
    max_clarifications: int | None = Field(default=None, ge=1, le=5)
    analyze_in_human_mode: bool | None = None
    quality_pass_min: float | None = Field(default=None, ge=0, le=1)
    quality_review_min: float | None = Field(default=None, ge=0, le=1)
    quality_review_action: Literal["hold", "send"] | None = None
    quality_llm_judge: bool | None = None


@router.get("/ai/settings", response_model=AISettingsOut)
async def get_ai_settings(ctx: TenantContext = Depends(require("conversations:read"))):
    s = ai_settings(ctx.organization)
    return AISettingsOut(
        thresholds=s["thresholds"],
        quality=s["quality"],
        analyze_in_human_mode=s["analyze_in_human_mode"],
        provider=provider_status(),
        execution_mode=get_settings().ai_execution_mode,
        graph_version=GRAPH_VERSION,
        pipeline=[{"node": n, "description": d, "phase": p} for n, d, p in PIPELINE],
    )


@router.put("/ai/settings", response_model=AISettingsOut)
async def update_ai_settings(
    body: AISettingsIn, ctx: TenantContext = Depends(require("workspace:manage")), db: AsyncSession = Depends(get_db)
):
    org = ctx.organization
    settings = dict(org.settings or {})
    ai = dict(settings.get("ai", {}))
    thresholds = {**DEFAULT_THRESHOLDS, **ai.get("thresholds", {})}
    for k in ("intent_min", "language_min", "max_clarifications"):
        v = getattr(body, k)
        if v is not None:
            thresholds[k] = v
    ai["thresholds"] = thresholds
    quality = {**DEFAULT_QUALITY, **ai.get("quality", {})}
    for k in ("pass_min", "review_min", "review_action", "llm_judge"):
        v = getattr(body, f"quality_{k}")
        if v is not None:
            quality[k] = v
    if quality["review_min"] > quality["pass_min"]:
        raise bad_request("invalid_thresholds", "The review threshold can't be higher than the pass threshold")
    ai["quality"] = quality
    if body.analyze_in_human_mode is not None:
        ai["analyze_in_human_mode"] = body.analyze_in_human_mode
    settings["ai"] = ai
    org.settings = settings
    flag_modified(org, "settings")
    await record_audit(
        db,
        organization_id=org.id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="ai.settings.updated",
        data=body.model_dump(exclude_none=True),
    )
    return await get_ai_settings(ctx)


@router.get("/conversations/{conv_id}/copilot")
async def get_copilot(
    conv_id: uuid.UUID,
    ctx: TenantContext = Depends(require("conversations:read")),
    db: AsyncSession = Depends(get_db),
):
    """Summary, suggested reply, articles, missing info, resolution and a note draft. All suggestions."""
    conv = await _tenant_conv(db, ctx, conv_id)
    return await copilot_view(db, conv)


class DraftCheckIn(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


@router.post("/conversations/{conv_id}/copilot/check")
async def check_agent_draft(
    conv_id: uuid.UUID,
    body: DraftCheckIn,
    ctx: TenantContext = Depends(require("conversations:reply")),
    db: AsyncSession = Depends(get_db),
):
    """Policy compliance check for an agent's draft. Advice only; agents decide what to send."""
    conv = await _tenant_conv(db, ctx, conv_id)
    return await check_draft(db, ctx.organization, conv, body.text)


async def _tenant_conv(db: AsyncSession, ctx: TenantContext, conv_id: uuid.UUID) -> Conversation:
    conv = await db.scalar(
        select(Conversation).where(Conversation.id == conv_id, Conversation.organization_id == ctx.organization_id)
    )
    if conv is None:
        raise not_found("Conversation")
    return conv


class TranslateIn(BaseModel):
    target: str | None = Field(default=None, max_length=10, description="Defaults to the workspace language")


@router.post("/conversations/{conv_id}/messages/{message_id}/translate")
async def translate_message(
    conv_id: uuid.UUID,
    message_id: uuid.UUID,
    body: TranslateIn,
    ctx: TenantContext = Depends(require("conversations:read")),
    db: AsyncSession = Depends(get_db),
):
    """Translate a message for agents. The original is never changed; translations are stored beside it."""
    conv = await _tenant_conv(db, ctx, conv_id)
    msg = await db.scalar(select(Message).where(Message.id == message_id, Message.conversation_id == conv.id))
    if msg is None:
        raise not_found("Message")
    target = body.target or ctx.organization.default_language or "en"
    ann = dict(msg.ai_annotations or {})
    cached = (ann.get("translations") or {}).get(target)
    if cached:
        return {"target": target, **cached, "cached": True}
    text, meta = await factory.translate(msg.edited_text or msg.original_text, target)
    if text is None:
        raise AppError(
            503,
            "translation_unavailable",
            "Translation needs an AI model. Add a Gemini API key to enable it; the original message is unchanged.",
        )
    entry = {"text": text, "provider": meta.provider, "model": meta.model, "at": datetime.now(UTC).isoformat()}
    ann["translations"] = {**(ann.get("translations") or {}), target: entry}
    msg.ai_annotations = ann
    return {"target": target, **entry, "cached": False}
