"""Automation rules: catalogue, CRUD, dry-run testing and execution history."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import TenantContext, require
from app.automation.engine import ACTIONS, evaluate, load_subject
from app.automation.schema import ACTION_LABELS, FIELDS, NO_VALUE, OPS, TEMPLATES, TRIGGERS, RuleIn
from app.core.errors import bad_request, not_found
from app.db.session import get_db
from app.models import AutomationExecution, AutomationRule, OrganizationMember, Ticket
from app.models.enums import MemberStatus
from app.schemas.common import Page
from app.services.audit import record_audit

router = APIRouter(prefix="/automation", tags=["automation"])


class RuleOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    trigger: str
    conditions: dict
    actions: list[dict]
    is_enabled: bool
    run_order: int
    stop_processing: bool
    execution_count: int
    last_executed_at: datetime | None
    created_at: datetime
    failures_7d: int = 0


def _out(r: AutomationRule, failures: int = 0) -> RuleOut:
    return RuleOut(
        id=r.id,
        name=r.name,
        description=r.description,
        trigger=r.trigger,
        conditions=r.conditions or {},
        actions=r.actions or [],
        is_enabled=r.is_enabled,
        run_order=r.run_order,
        stop_processing=r.stop_processing,
        execution_count=r.execution_count,
        last_executed_at=r.last_executed_at,
        created_at=r.created_at,
        failures_7d=failures,
    )


@router.get("/catalogue")
async def catalogue(ctx: TenantContext = Depends(require("automation:read"))):
    """Everything the rule builder may offer. Nothing outside this list is accepted."""
    return {
        "triggers": [{"key": k, "label": v} for k, v in TRIGGERS.items()],
        "fields": [
            {"key": k, "type": t, "label": label, "values": vals, "ops": OPS[t]}
            for k, (t, label, vals) in FIELDS.items()
        ],
        "no_value_ops": sorted(NO_VALUE),
        "actions": [{"type": k, "label": v} for k, v in ACTION_LABELS.items()],
        "placeholders": [
            "ticket.number",
            "ticket.subject",
            "ticket.priority",
            "ticket.status",
            "customer.name",
            "customer.first_name",
        ],
        "templates": TEMPLATES,
    }


async def _validate_refs(db: AsyncSession, ctx: TenantContext, body: RuleIn) -> None:
    for a in body.actions:
        uid = getattr(a, "user_id", None)
        if uid:
            try:
                u = uuid.UUID(uid)
            except ValueError:
                raise bad_request("invalid_user", "Unknown teammate") from None
            ok = await db.scalar(
                select(OrganizationMember.id).where(
                    OrganizationMember.organization_id == ctx.organization_id,
                    OrganizationMember.user_id == u,
                    OrganizationMember.status == MemberStatus.ACTIVE,
                )
            )
            if not ok:
                raise bad_request("invalid_user", "That teammate isn't an active member of this workspace")


@router.get("/rules", response_model=list[RuleOut])
async def list_rules(ctx: TenantContext = Depends(require("automation:read")), db: AsyncSession = Depends(get_db)):
    from datetime import UTC, timedelta

    since = datetime.now(UTC) - timedelta(days=7)
    fails = dict(
        (
            await db.execute(
                select(AutomationExecution.rule_id, func.count())
                .where(
                    AutomationExecution.organization_id == ctx.organization_id,
                    AutomationExecution.status == "failed",
                    AutomationExecution.created_at >= since,
                )
                .group_by(AutomationExecution.rule_id)
            )
        ).all()
    )
    rows = await db.scalars(
        select(AutomationRule)
        .where(AutomationRule.organization_id == ctx.organization_id)
        .order_by(AutomationRule.run_order, AutomationRule.created_at)
    )
    return [_out(r, fails.get(r.id, 0)) for r in rows]


@router.post("/rules", response_model=RuleOut, status_code=status.HTTP_201_CREATED)
async def create_rule(
    body: RuleIn, ctx: TenantContext = Depends(require("automation:manage")), db: AsyncSession = Depends(get_db)
):
    await _validate_refs(db, ctx, body)
    data = body.model_dump(mode="json")
    r = AutomationRule(organization_id=ctx.organization_id, created_by_id=ctx.user_id, **data)
    db.add(r)
    await db.flush()
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="automation.rule_created",
        entity_type="automation_rule",
        entity_id=r.id,
        data=data,
    )
    return _out(r)


async def _rule(db: AsyncSession, ctx: TenantContext, rule_id: uuid.UUID) -> AutomationRule:
    r = await db.scalar(
        select(AutomationRule).where(
            AutomationRule.id == rule_id, AutomationRule.organization_id == ctx.organization_id
        )
    )
    if r is None:
        raise not_found("Automation rule")
    return r


@router.put("/rules/{rule_id}", response_model=RuleOut)
async def update_rule(
    rule_id: uuid.UUID,
    body: RuleIn,
    ctx: TenantContext = Depends(require("automation:manage")),
    db: AsyncSession = Depends(get_db),
):
    r = await _rule(db, ctx, rule_id)
    await _validate_refs(db, ctx, body)
    data = body.model_dump(mode="json")
    before = {"conditions": r.conditions, "actions": r.actions, "is_enabled": r.is_enabled}
    for k, v in data.items():
        setattr(r, k, v)
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="automation.rule_updated",
        entity_type="automation_rule",
        entity_id=r.id,
        data={"before": before, "after": data},
    )
    return _out(r)


class ToggleIn(BaseModel):
    is_enabled: bool


@router.patch("/rules/{rule_id}", response_model=RuleOut)
async def toggle_rule(
    rule_id: uuid.UUID,
    body: ToggleIn,
    ctx: TenantContext = Depends(require("automation:manage")),
    db: AsyncSession = Depends(get_db),
):
    r = await _rule(db, ctx, rule_id)
    r.is_enabled = body.is_enabled
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="automation.rule_toggled",
        entity_type="automation_rule",
        entity_id=r.id,
        data={"is_enabled": body.is_enabled},
    )
    return _out(r)


@router.delete("/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_rule(
    rule_id: uuid.UUID, ctx: TenantContext = Depends(require("automation:manage")), db: AsyncSession = Depends(get_db)
):
    r = await _rule(db, ctx, rule_id)
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="automation.rule_deleted",
        entity_type="automation_rule",
        entity_id=r.id,
        data={"name": r.name},
    )
    await db.delete(r)


class TestIn(BaseModel):
    rule: RuleIn
    ticket_id: uuid.UUID


@router.post("/test")
async def test_rule(
    body: TestIn, ctx: TenantContext = Depends(require("automation:read")), db: AsyncSession = Depends(get_db)
):
    """Dry run: would this rule match this ticket, and why? Nothing is changed."""
    t = await db.scalar(
        select(Ticket).where(Ticket.id == body.ticket_id, Ticket.organization_id == ctx.organization_id)
    )
    if t is None:
        raise not_found("Ticket")
    subject = await load_subject(db, ctx.organization_id, t.id, None)
    matched, explanation = evaluate(body.rule.conditions.model_dump(), subject)
    actions = ACTIONS.validate_python(body.rule.model_dump(mode="json")["actions"])
    return {
        "matched": matched,
        "conditions": explanation,
        "would_run": [ACTION_LABELS[a.type] for a in actions] if matched else [],
        "ticket": {"id": str(t.id), "number": t.number, "subject": t.subject},
    }


class ExecutionOut(BaseModel):
    id: uuid.UUID
    rule_id: uuid.UUID
    rule_name: str | None
    trigger_event: str
    subject_type: str
    subject_id: uuid.UUID
    status: str
    error: str | None
    actions_result: list[dict]
    duration_ms: int | None
    created_at: datetime


@router.get("/executions", response_model=Page[ExecutionOut])
async def executions(
    ctx: TenantContext = Depends(require("automation:read")),
    db: AsyncSession = Depends(get_db),
    rule_id: uuid.UUID | None = None,
    status_: str | None = Query(default=None, alias="status"),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
):
    f = [AutomationExecution.organization_id == ctx.organization_id]
    if rule_id:
        f.append(AutomationExecution.rule_id == rule_id)
    if status_:
        f.append(AutomationExecution.status == status_)
    total = await db.scalar(select(func.count()).select_from(AutomationExecution).where(*f))
    rows = (
        await db.execute(
            select(AutomationExecution, AutomationRule.name)
            .join(AutomationRule, AutomationRule.id == AutomationExecution.rule_id)
            .where(*f)
            .order_by(AutomationExecution.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    return Page(
        items=[
            ExecutionOut(
                id=e.id,
                rule_id=e.rule_id,
                rule_name=n,
                trigger_event=e.trigger_event,
                subject_type=e.subject_type,
                subject_id=e.subject_id,
                status=e.status,
                error=e.error,
                actions_result=e.actions_result or [],
                duration_ms=e.duration_ms,
                created_at=e.created_at,
            )
            for e, n in rows
        ],
        total=total or 0,
        page=page,
        page_size=page_size,
    )
