"""AI decision audit trail and the workspace audit log.

- Executions: search by execution or conversation id, filter by status, outcome, node, errors and date.
- Trail: the 17 decision points for one execution, assembled from what was recorded (trigger message, node traces,
  tool calls, approvals, quality score, the reply that was sent, audit entries). The timeline lists those records
  in time order; nothing is synthesised. Concise decision summaries only: no hidden reasoning is stored or shown.
- Debug (audit:debug): raw node inputs/outputs, retries, model metadata, tokens, cost, errors, state keys.
- Audit log: append-only (DB trigger) and hash-chained; `verify` recomputes the chain. Exports are themselves audited.
"""

import csv
import io
import json
import uuid
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import TenantContext, require
from app.core.errors import bad_request, not_found
from app.db.session import get_db
from app.models import (
    AgentExecution,
    AgentTrace,
    ApprovalRequest,
    AuditLog,
    Message,
    ResponseQualityScore,
    ToolCall,
    User,
)
from app.models.enums import MessageSender
from app.services.audit import record_audit, verify_chain

router = APIRouter(prefix="/audit", tags=["audit"])
EXPORT_MAX = 5000


def _bounds(ctx: TenantContext, start: date | None, end: date | None) -> tuple[datetime | None, datetime | None]:
    try:
        tz = ZoneInfo(ctx.organization.timezone or "UTC")
    except Exception:  # noqa: BLE001
        tz = ZoneInfo("UTC")
    s = datetime.combine(start, time.min, tz).astimezone(UTC) if start else None
    e = datetime.combine(end + timedelta(days=1), time.min, tz).astimezone(UTC) if end else None
    return s, e


def _uuid(value: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(value.strip()) if value else None
    except ValueError:
        return None


def _cell(v) -> str:
    s = "" if v is None else (json.dumps(v, default=str) if isinstance(v, dict | list) else str(v))
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


# ------------------------------------------------------------------ executions


def _execution_filters(ctx, q, status_, outcome, node, errors_only, start, end):
    f = [AgentExecution.organization_id == ctx.organization_id]
    if q:
        uid = _uuid(q)
        if uid is None:
            raise bad_request("invalid_id", "Search by a full execution ID or conversation ID")
        f.append(or_(AgentExecution.id == uid, AgentExecution.conversation_id == uid))
    if status_:
        f.append(AgentExecution.status == status_)
    if outcome:
        f.append(AgentExecution.outcome == outcome)
    if node:
        f.append(
            AgentExecution.id.in_(
                select(AgentTrace.execution_id).where(
                    AgentTrace.organization_id == ctx.organization_id, AgentTrace.node == node
                )
            )
        )
    if errors_only:
        f.append(
            or_(
                AgentExecution.error.is_not(None),
                AgentExecution.id.in_(
                    select(AgentTrace.execution_id).where(
                        AgentTrace.organization_id == ctx.organization_id, AgentTrace.error.is_not(None)
                    )
                ),
            )
        )
    s, e = _bounds(ctx, start, end)
    if s:
        f.append(AgentExecution.started_at >= s)
    if e:
        f.append(AgentExecution.started_at < e)
    return f


def _row(ex: AgentExecution) -> dict:
    s = ex.summary or {}
    intents = s.get("intents") or []
    return {
        "id": str(ex.id),
        "conversation_id": str(ex.conversation_id) if ex.conversation_id else None,
        "trigger": ex.trigger,
        "status": ex.status.value,
        "outcome": ex.outcome,
        "outcome_reason": ex.outcome_reason,
        "started_at": ex.started_at.isoformat(),
        "duration_ms": ex.duration_ms,
        "intent": intents[0]["label"] if intents else None,
        "language": s.get("language"),
        "provider": s.get("provider"),
        "model": s.get("model"),
        "tokens": ex.total_input_tokens + ex.total_output_tokens,
        "estimated_cost_usd": float(ex.estimated_cost_usd) if s.get("cost_known") and ex.estimated_cost_usd else None,
        "has_error": bool(ex.error),
    }


@router.get("/executions")
async def list_executions(
    ctx: TenantContext = Depends(require("audit:read")),
    db: AsyncSession = Depends(get_db),
    q: str | None = Query(default=None, max_length=64, description="Execution ID or conversation ID"),
    status_: str | None = Query(default=None, alias="status"),
    outcome: str | None = None,
    node: str | None = Query(default=None, max_length=60),
    errors_only: bool = False,
    start: date | None = None,
    end: date | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
):
    f = _execution_filters(ctx, q, status_, outcome, node, errors_only, start, end)
    total = await db.scalar(select(func.count()).select_from(AgentExecution).where(*f))
    rows = await db.scalars(
        select(AgentExecution)
        .where(*f)
        .order_by(AgentExecution.started_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    nodes = (
        await db.scalars(
            select(AgentTrace.node).where(AgentTrace.organization_id == ctx.organization_id).distinct().limit(50)
        )
    ).all()
    return {
        "items": [_row(r) for r in rows],
        "total": total or 0,
        "page": page,
        "page_size": page_size,
        "nodes": sorted(nodes),
    }


@router.get("/executions/export")
async def export_executions(
    ctx: TenantContext = Depends(require("audit:export")),
    db: AsyncSession = Depends(get_db),
    q: str | None = Query(default=None, max_length=64),
    status_: str | None = Query(default=None, alias="status"),
    outcome: str | None = None,
    node: str | None = None,
    errors_only: bool = False,
    start: date | None = None,
    end: date | None = None,
    format: str = Query("csv", pattern="^(csv|json)$"),
):
    f = _execution_filters(ctx, q, status_, outcome, node, errors_only, start, end)
    rows = [
        _row(r)
        for r in await db.scalars(
            select(AgentExecution).where(*f).order_by(AgentExecution.started_at.desc()).limit(EXPORT_MAX)
        )
    ]
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="audit.executions_exported",
        data={"rows": len(rows), "format": format},
    )
    await db.commit()
    return _download(rows, f"resolveai-executions-{date.today()}", format)


def _download(rows: list[dict], name: str, fmt: str) -> StreamingResponse:
    if fmt == "json":
        body = json.dumps(rows, default=str, indent=2)
        media = "application/json"
    else:
        buf = io.StringIO()
        w = csv.writer(buf)
        if rows:
            cols = list(rows[0].keys())
            w.writerow(cols)
            for r in rows:
                w.writerow([_cell(r.get(c)) for c in cols])
        body = buf.getvalue()
        media = "text/csv; charset=utf-8"
    return StreamingResponse(
        iter([body]),
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{name}.{fmt}"', "Cache-Control": "no-store"},
    )


def _trace_output(traces: list[AgentTrace], node: str) -> tuple[AgentTrace | None, dict]:
    t = next((x for x in traces if x.node == node), None)
    return t, (t.output or {}) if t else {}


@router.get("/executions/{execution_id}")
async def execution_trail(
    execution_id: uuid.UUID,
    ctx: TenantContext = Depends(require("audit:read")),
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
    s = ex.summary or {}
    traces = list(
        await db.scalars(select(AgentTrace).where(AgentTrace.execution_id == ex.id).order_by(AgentTrace.sequence))
    )
    msg = (
        await db.scalar(
            select(Message).where(Message.id == ex.trigger_message_id, Message.organization_id == ctx.organization_id)
        )
        if ex.trigger_message_id
        else None
    )
    sent_id = _uuid((s.get("persisted") or {}).get("sent_message_id"))
    reply_msg = (
        await db.scalar(select(Message).where(Message.id == sent_id, Message.organization_id == ctx.organization_id))
        if sent_id
        else None
    )
    tools = list(await db.scalars(select(ToolCall).where(ToolCall.execution_id == ex.id).order_by(ToolCall.created_at)))
    approvals = list(
        await db.scalars(
            select(ApprovalRequest).where(ApprovalRequest.execution_id == ex.id).order_by(ApprovalRequest.created_at)
        )
    )
    deciders = {}
    ids = {a.decided_by_id for a in approvals if a.decided_by_id}
    if ids:
        deciders = dict((await db.execute(select(User.id, User.full_name).where(User.id.in_(ids)))).all())
    quality = await db.scalar(
        select(ResponseQualityScore)
        .where(ResponseQualityScore.execution_id == ex.id)
        .order_by(ResponseQualityScore.created_at.desc())
        .limit(1)
    )
    audits = list(
        await db.scalars(
            select(AuditLog)
            .where(AuditLog.organization_id == ctx.organization_id, AuditLog.execution_id == ex.id)
            .order_by(AuditLog.id)
        )
    )
    _, ctx_out = _trace_output(traces, "context_retriever")
    policy_t, policy_out = _trace_output(traces, "policy_validator")
    retrieval = s.get("retrieval") or {}
    ann = (msg.ai_annotations or {}) if msg else {}

    trail = {
        "original_message": {
            "text": msg.original_text if msg else None,
            "received_at": msg.created_at.isoformat() if msg else None,
            "sender": msg.sender_type.value if msg else None,
        },
        "language": {"code": s.get("language"), "detected": ann.get("language_detection") or ann.get("language")},
        "normalized": msg.normalized_text if msg else None,
        "intents": s.get("intents") or [],
        "entities": [
            {k: e.get(k) for k in ("type", "value", "normalized", "verified", "source", "reason")}
            for e in s.get("entities") or []
        ],
        "sentiment": {"sentiment": s.get("sentiment"), "urgency": ann.get("urgency") or s.get("urgency")},
        "context": {
            "summary": next((t.decision_summary for t in traces if t.node == "context_retriever"), None),
            "details": {k: v for k, v in ctx_out.items() if k in ("history_messages", "memory", "customer", "orders")}
            if debug
            else None,
        },
        "knowledge": [
            {
                "document_id": x.get("document_id"),
                "title": x.get("document_title"),
                "section": x.get("heading_path"),
                "score": x.get("score"),
                "keyword": x.get("keyword"),
                "semantic": x.get("semantic"),
            }
            for x in retrieval.get("sources") or []
        ],
        "retrieval": {
            "relevant": None if retrieval.get("no_relevant_results") is None else not retrieval["no_relevant_results"],
            "best_score": retrieval.get("best_score"),
            "threshold": retrieval.get("threshold"),
        },
        "plan": s.get("plan"),
        "policy": {
            "summary": policy_t.decision_summary if policy_t else None,
            "decisions": policy_out.get("decisions") or policy_out.get("policy") or None,
        },
        "tool_calls": [
            {
                "id": str(t.id),
                "tool": t.tool_name,
                "state_changing": t.is_state_changing,
                "arguments": t.arguments,
                "status": t.status.value,
                "policy_decision": t.policy_decision,
                "result": t.result if debug else _result_summary(t.result),
                "error": t.error if debug else (t.error and "Tool error"),
                "attempt": t.attempt,
                "duration_ms": t.duration_ms,
                "requested_by": t.requested_by,
                "created_at": t.created_at.isoformat(),
            }
            for t in tools
        ],
        "approvals": [
            {
                "id": str(a.id),
                "action": a.action_summary,
                "risk": a.risk_level,
                "status": a.status.value,
                "decided_by": deciders.get(a.decided_by_id),
                "decided_at": a.decided_at.isoformat() if a.decided_at else None,
                "note": a.decision_note,
                "requested_at": a.created_at.isoformat(),
            }
            for a in approvals
        ],
        "response": {
            "text": (reply_msg.edited_text or reply_msg.original_text) if reply_msg else None,
            "sent": reply_msg is not None and reply_msg.sender_type == MessageSender.AI,
            "sent_at": reply_msg.created_at.isoformat() if reply_msg else None,
            "suggested": None if reply_msg else s.get("suggested_reply"),
            "message_id": str(reply_msg.id) if reply_msg else None,
        },
        "quality": {
            "outcome": quality.outcome.value if quality else (s.get("quality") or {}).get("outcome"),
            "score": quality.overall_score if quality else (s.get("quality") or {}).get("score"),
            "failed_checks": (s.get("quality") or {}).get("failed_checks") or [],
            "dimensions": (quality.dimensions if quality else (s.get("quality") or {}).get("dimensions")) or {},
        },
        "outcome": {
            "outcome": ex.outcome,
            "reason": ex.outcome_reason,
            "handoff": s.get("handoff"),
            "clarification": s.get("clarification"),
        },
    }

    # Timeline: recorded events only, sorted by their own timestamps.
    events = []
    if msg:
        events.append({"at": msg.created_at, "kind": "message", "label": "Customer message received"})
    events.append({"at": ex.started_at, "kind": "execution", "label": f"AI execution started ({ex.trigger})"})
    for t in traces:
        events.append(
            {
                "at": t.started_at,
                "kind": "node",
                "node": t.node,
                "label": t.decision_summary or t.node.replace("_", " "),
                "status": t.status.value,
                "duration_ms": t.duration_ms,
                "attempt": t.attempt,
            }
        )
    for t in tools:
        events.append(
            {
                "at": t.created_at,
                "kind": "tool",
                "label": f"Tool {t.tool_name}: {t.status.value.replace('_', ' ')}",
                "status": t.status.value,
                "duration_ms": t.duration_ms,
            }
        )
    for a in approvals:
        events.append(
            {"at": a.created_at, "kind": "approval", "label": f"Human approval requested: {a.action_summary}"}
        )
        if a.decided_at:
            who = deciders.get(a.decided_by_id) or "a teammate"
            events.append(
                {
                    "at": a.decided_at,
                    "kind": "approval",
                    "label": f"Approval {a.status.value} by {who}",
                    "status": a.status.value,
                }
            )
    if quality:
        events.append(
            {
                "at": quality.created_at,
                "kind": "quality",
                "label": f"Quality check: {quality.outcome.value} ({quality.overall_score:.2f})",
                "status": quality.outcome.value,
            }
        )
    if reply_msg:
        events.append({"at": reply_msg.created_at, "kind": "reply", "label": "Response sent to the customer"})
    for a in audits:
        events.append({"at": a.created_at, "kind": "audit", "label": a.action, "audit_id": a.id})
    if ex.finished_at:
        events.append(
            {
                "at": ex.finished_at,
                "kind": "execution",
                "label": f"Execution finished: {ex.status.value}",
                "status": ex.status.value,
            }
        )
    events.sort(key=lambda e: (e["at"], 0 if e["kind"] == "message" else 1))
    timeline = [{**e, "at": e["at"].isoformat()} for e in events]

    out = {
        "execution": _row(ex),
        "graph_version": ex.graph_version,
        "trail": trail,
        "timeline": timeline,
        "debug": None,
    }
    if debug:
        out["debug"] = {
            "nodes": [
                {
                    "sequence": t.sequence,
                    "node": t.node,
                    "status": t.status.value,
                    "started_at": t.started_at.isoformat(),
                    "duration_ms": t.duration_ms,
                    "attempt": t.attempt,
                    "model_provider": t.model_provider,
                    "model_name": t.model_name,
                    "input_tokens": t.input_tokens,
                    "output_tokens": t.output_tokens,
                    "estimated_cost_usd": float(t.estimated_cost_usd or 0) if s.get("cost_known") else None,
                    "error": t.error,
                    "input_summary": t.input_summary,
                    "output": t.output,
                }
                for t in traces
            ],
            "error": ex.error,
            "tokens": {"input": ex.total_input_tokens, "output": ex.total_output_tokens},
            "estimated_cost_usd": float(ex.estimated_cost_usd or 0) if s.get("cost_known") else None,
            "cost_known": bool(s.get("cost_known")),
            "fallback_reason": s.get("fallback_reason"),
            "state_keys": sorted((ex.final_state or {}).keys()),
            "retries": sum(1 for t in traces if t.attempt > 1) + sum(1 for t in tools if t.attempt > 1),
        }
    return out


def _result_summary(result: dict | None) -> dict | None:
    """Without audit:debug, tool results show only their shape and status, not customer data."""
    if not result:
        return result
    return {"ok": result.get("ok"), "keys": sorted(result.keys())[:12]}


# ------------------------------------------------------------------ audit log


def _log_filters(ctx, action, actor_type, entity_type, entity_id, ref, start, end):
    f = [AuditLog.organization_id == ctx.organization_id]
    if action:
        f.append(AuditLog.action.startswith(action))
    if actor_type:
        f.append(AuditLog.actor_type == actor_type)
    if entity_type:
        f.append(AuditLog.entity_type == entity_type)
    if entity_id:
        f.append(AuditLog.entity_id == entity_id.strip())
    if ref:
        uid = _uuid(ref)
        if uid is None:
            raise bad_request("invalid_id", "Use a full conversation, execution or record ID")
        f.append(or_(AuditLog.conversation_id == uid, AuditLog.execution_id == uid, AuditLog.entity_id == str(uid)))
    s, e = _bounds(ctx, start, end)
    if s:
        f.append(AuditLog.created_at >= s)
    if e:
        f.append(AuditLog.created_at < e)
    return f


def _log_row(a: AuditLog, names: dict) -> dict:
    return {
        "id": a.id,
        "created_at": a.created_at.isoformat(),
        "actor_type": a.actor_type,
        "actor": names.get(a.actor_user_id) if a.actor_user_id else None,
        "action": a.action,
        "entity_type": a.entity_type,
        "entity_id": a.entity_id,
        "conversation_id": str(a.conversation_id) if a.conversation_id else None,
        "execution_id": str(a.execution_id) if a.execution_id else None,
        "data": a.data or {},
        "request_id": a.request_id,
        "row_hash": a.row_hash,
    }


async def _names(db: AsyncSession, rows: list[AuditLog]) -> dict:
    ids = {r.actor_user_id for r in rows if r.actor_user_id}
    return dict((await db.execute(select(User.id, User.full_name).where(User.id.in_(ids)))).all()) if ids else {}


@router.get("/logs")
async def list_logs(
    ctx: TenantContext = Depends(require("audit:read")),
    db: AsyncSession = Depends(get_db),
    action: str | None = Query(default=None, max_length=80),
    actor_type: str | None = Query(default=None, max_length=20),
    entity_type: str | None = Query(default=None, max_length=60),
    entity_id: str | None = Query(default=None, max_length=80),
    ref: str | None = Query(default=None, max_length=64, description="Conversation, execution or record ID"),
    start: date | None = None,
    end: date | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    f = _log_filters(ctx, action, actor_type, entity_type, entity_id, ref, start, end)
    total = await db.scalar(select(func.count()).select_from(AuditLog).where(*f))
    rows = list(
        await db.scalars(
            select(AuditLog).where(*f).order_by(AuditLog.id.desc()).offset((page - 1) * page_size).limit(page_size)
        )
    )
    names = await _names(db, rows)
    facets = await db.execute(
        select(AuditLog.actor_type, AuditLog.entity_type)
        .where(AuditLog.organization_id == ctx.organization_id)
        .distinct()
        .limit(200)
    )
    actors, entities = set(), set()
    for a, e in facets.all():
        actors.add(a)
        if e:
            entities.add(e)
    return {
        "items": [_log_row(r, names) for r in rows],
        "total": total or 0,
        "page": page,
        "page_size": page_size,
        "facets": {"actor_types": sorted(actors), "entity_types": sorted(entities)},
    }


@router.get("/logs/verify")
async def verify(ctx: TenantContext = Depends(require("audit:read")), db: AsyncSession = Depends(get_db)):
    """Recompute every entry's hash from its content and the previous entry's hash."""
    ok, broken = await verify_chain(db, ctx.organization_id)
    count = await db.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.organization_id == ctx.organization_id)
    )
    return {"ok": ok, "checked": count or 0, "first_broken_id": broken, "verified_at": datetime.now(UTC).isoformat()}


@router.get("/logs/export")
async def export_logs(
    ctx: TenantContext = Depends(require("audit:export")),
    db: AsyncSession = Depends(get_db),
    action: str | None = None,
    actor_type: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    ref: str | None = None,
    start: date | None = None,
    end: date | None = None,
    format: str = Query("csv", pattern="^(csv|json)$"),
):
    f = _log_filters(ctx, action, actor_type, entity_type, entity_id, ref, start, end)
    rows = list(await db.scalars(select(AuditLog).where(*f).order_by(AuditLog.id).limit(EXPORT_MAX)))
    names = await _names(db, rows)
    out = [_log_row(r, names) for r in rows]
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="audit.logs_exported",
        data={"rows": len(out), "format": format},
    )
    await db.commit()
    return _download(out, f"resolveai-audit-log-{date.today()}", format)
