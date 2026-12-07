import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.tools.definitions  # noqa: F401  (registers tools)
from app.api.deps import TenantContext, get_tenant, require
from app.core.errors import AppError, bad_request, conflict, forbidden, not_found
from app.db.session import get_db
from app.models import ApprovalRequest, Conversation, ToolCall
from app.models.enums import ApprovalStatus, ToolCallStatus
from app.services import realtime
from app.services.approvals import after_approved, after_rejected
from app.services.audit import record_audit
from app.tools.registry import REGISTRY, ToolContext, ToolDenied, execute_tool, run_approved

router = APIRouter(tags=["tools"])


class ExecuteIn(BaseModel):
    arguments: dict = Field(default_factory=dict)
    conversation_id: uuid.UUID | None = None
    customer_id: uuid.UUID | None = None


class ToolCallOut(BaseModel):
    id: uuid.UUID
    tool_name: str
    is_state_changing: bool
    arguments: dict
    status: str
    result: dict | None
    error: str | None
    requested_by: str
    created_at: datetime
    duration_ms: int | None
    execution_id: uuid.UUID | None
    conversation_id: uuid.UUID | None


class ApprovalOut(BaseModel):
    id: uuid.UUID
    tool_call_id: uuid.UUID
    tool_name: str
    conversation_id: uuid.UUID | None
    execution_id: uuid.UUID | None
    action_summary: str
    risk_level: str
    required_permission: str
    evidence: dict
    status: str
    decided_by_id: uuid.UUID | None
    decided_at: datetime | None
    decision_note: str | None
    created_at: datetime
    expires_at: datetime | None


class DecisionIn(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


def _call_out(c: ToolCall) -> ToolCallOut:
    return ToolCallOut(
        id=c.id,
        tool_name=c.tool_name,
        is_state_changing=c.is_state_changing,
        arguments=c.arguments,
        status=c.status.value,
        result=c.result,
        error=c.error,
        requested_by=c.requested_by,
        created_at=c.created_at,
        duration_ms=c.duration_ms,
        execution_id=c.execution_id,
        conversation_id=c.conversation_id,
    )


@router.get("/tools")
async def list_tools(ctx: TenantContext = Depends(get_tenant)):
    return [s.describe() | {"allowed_for_you": s.permission in ctx.permissions} for s in REGISTRY.values()]


@router.post("/tools/{name}/execute")
async def execute(
    name: str,
    body: ExecuteIn,
    ctx: TenantContext = Depends(require("tools:execute_read")),
    db: AsyncSession = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    """Agent-initiated tool run. Same registry, validation, approval gates and audit as the AI."""
    if name not in REGISTRY:
        raise not_found("Tool")
    customer_id = body.customer_id
    if body.conversation_id:
        conv = await db.scalar(
            select(Conversation).where(
                Conversation.id == body.conversation_id, Conversation.organization_id == ctx.organization_id
            )
        )
        if conv is None:
            raise not_found("Conversation")
        customer_id = customer_id or conv.customer_id
    tctx = ToolContext(
        db=db,
        organization_id=ctx.organization_id,
        actor="user",
        user_id=ctx.user_id,
        permissions=ctx.permissions,
        customer_id=customer_id,
        conversation_id=body.conversation_id,
        org_settings=ctx.organization.settings or {},
    )
    try:
        out = await execute_tool(tctx, name, body.arguments, idempotency_key=idempotency_key)
    except ToolDenied as exc:
        raise forbidden(str(exc)) from None
    return {
        "status": out.status.value,
        "result": out.result,
        "error": out.error,
        "tool_call_id": str(out.tool_call_id) if out.tool_call_id else None,
        "approval_request_id": str(out.approval_request_id) if out.approval_request_id else None,
        "reused": out.reused,
    }


@router.get("/tool-calls", response_model=list[ToolCallOut])
async def list_tool_calls(
    ctx: TenantContext = Depends(require("conversations:read")),
    db: AsyncSession = Depends(get_db),
    conversation_id: uuid.UUID | None = None,
    execution_id: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
):
    q = select(ToolCall).where(ToolCall.organization_id == ctx.organization_id)
    if conversation_id:
        q = q.where(ToolCall.conversation_id == conversation_id)
    if execution_id:
        q = q.where(ToolCall.execution_id == execution_id)
    return [_call_out(c) for c in await db.scalars(q.order_by(ToolCall.created_at.desc()).limit(limit))]


async def _approval_out(db: AsyncSession, a: ApprovalRequest) -> ApprovalOut:
    tool = await db.scalar(select(ToolCall.tool_name).where(ToolCall.id == a.tool_call_id))
    return ApprovalOut(
        id=a.id,
        tool_call_id=a.tool_call_id,
        tool_name=tool or "",
        conversation_id=a.conversation_id,
        execution_id=a.execution_id,
        action_summary=a.action_summary,
        risk_level=a.risk_level,
        required_permission=a.required_permission,
        evidence=a.evidence,
        status=a.status.value,
        decided_by_id=a.decided_by_id,
        decided_at=a.decided_at,
        decision_note=a.decision_note,
        created_at=a.created_at,
        expires_at=a.expires_at,
    )


@router.get("/approvals", response_model=list[ApprovalOut])
async def list_approvals(
    ctx: TenantContext = Depends(require("approvals:read")),
    db: AsyncSession = Depends(get_db),
    status: ApprovalStatus | None = ApprovalStatus.PENDING,
    conversation_id: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
):
    q = select(ApprovalRequest).where(ApprovalRequest.organization_id == ctx.organization_id)
    if status:
        q = q.where(ApprovalRequest.status == status)
    if conversation_id:
        q = q.where(ApprovalRequest.conversation_id == conversation_id)
    rows = await db.scalars(q.order_by(ApprovalRequest.created_at.desc()).limit(limit))
    return [await _approval_out(db, a) for a in rows]


async def _pending(db: AsyncSession, ctx: TenantContext, approval_id: uuid.UUID) -> tuple[ApprovalRequest, ToolCall]:
    a = await db.scalar(
        select(ApprovalRequest)
        .where(ApprovalRequest.id == approval_id, ApprovalRequest.organization_id == ctx.organization_id)
        .with_for_update()
    )
    if a is None:
        raise not_found("Approval request")
    if a.status != ApprovalStatus.PENDING:
        raise conflict("already_decided", f"This request was already {a.status.value}")
    if a.expires_at and a.expires_at < datetime.now(UTC):
        a.status = ApprovalStatus.EXPIRED
        raise conflict("expired", "This approval request has expired")
    if a.required_permission not in ctx.permissions:
        raise forbidden(f"Approving this action requires {a.required_permission}")
    call = await db.get(ToolCall, a.tool_call_id)
    if call.requested_by_user_id and call.requested_by_user_id == ctx.user_id:
        raise forbidden("You cannot approve an action you requested yourself")
    return a, call


@router.post("/approvals/{approval_id}/approve", response_model=ApprovalOut)
async def approve(
    approval_id: uuid.UUID,
    body: DecisionIn,
    ctx: TenantContext = Depends(require("approvals:decide")),
    db: AsyncSession = Depends(get_db),
):
    a, call = await _pending(db, ctx, approval_id)
    a.status, a.decided_by_id, a.decided_at, a.decision_note = (
        ApprovalStatus.APPROVED,
        ctx.user_id,
        datetime.now(UTC),
        body.note,
    )
    conv = await db.get(Conversation, call.conversation_id) if call.conversation_id else None
    tctx = ToolContext(
        db=db,
        organization_id=ctx.organization_id,
        actor="user",
        user_id=ctx.user_id,
        permissions=ctx.permissions,
        customer_id=conv.customer_id if conv else None,
        conversation_id=call.conversation_id,
        execution_id=call.execution_id,
        org_settings=ctx.organization.settings or {},
    )
    out = await run_approved(tctx, call)
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="approval.approved",
        entity_type="approval_request",
        entity_id=a.id,
        conversation_id=call.conversation_id,
        data={"tool": call.tool_name, "outcome": out.status.value},
    )
    if out.status != ToolCallStatus.SUCCEEDED:
        raise AppError(502, "execution_failed", f"Approved, but the action failed: {out.error}")
    follow = await after_approved(db, ctx.organization, a, call, out.result)
    a.evidence = {**(a.evidence or {}), "follow_up": follow}
    await realtime.publish(
        ctx.organization_id,
        "approval.decided",
        {"id": str(a.id), "status": "approved", "conversation_id": str(call.conversation_id)},
    )
    return await _approval_out(db, a)


@router.post("/approvals/{approval_id}/reject", response_model=ApprovalOut)
async def reject(
    approval_id: uuid.UUID,
    body: DecisionIn,
    ctx: TenantContext = Depends(require("approvals:decide")),
    db: AsyncSession = Depends(get_db),
):
    if not body.note:
        raise bad_request("note_required", "Add a short reason when rejecting")
    a, call = await _pending(db, ctx, approval_id)
    a.status, a.decided_by_id, a.decided_at, a.decision_note = (
        ApprovalStatus.REJECTED,
        ctx.user_id,
        datetime.now(UTC),
        body.note,
    )
    call.status, call.error = ToolCallStatus.BLOCKED, f"rejected: {body.note}"
    await after_rejected(db, ctx.organization, a, call, ctx.user.full_name or ctx.user.email)
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="approval.rejected",
        entity_type="approval_request",
        entity_id=a.id,
        conversation_id=call.conversation_id,
        data={"tool": call.tool_name, "note": body.note},
    )
    await realtime.publish(
        ctx.organization_id,
        "approval.decided",
        {"id": str(a.id), "status": "rejected", "conversation_id": str(call.conversation_id)},
    )
    return await _approval_out(db, a)
