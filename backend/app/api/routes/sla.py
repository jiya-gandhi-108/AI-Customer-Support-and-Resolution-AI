"""SLA management: policies, live monitoring, explained breach risk, workload and compliance analytics."""

import re
import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.api.deps import TenantContext, require
from app.core.errors import bad_request, conflict, not_found
from app.db.session import get_db
from app.models import OrganizationMember, SLAEvent, SLAPolicy, Ticket, User
from app.models.enums import MemberStatus, RoleName, SLAEventType
from app.services.audit import record_audit
from app.services.serialize import not_test
from app.sla.engine import (
    CLOSED,
    DEFAULT_CAPACITY,
    assess,
    compute_due_dates,
    org_context,
    policy_for,
    sweep_org,
)

router = APIRouter(tags=["sla"])
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class Target(BaseModel):
    first_response_minutes: int = Field(ge=1, le=60 * 24 * 30)
    resolution_minutes: int = Field(ge=1, le=60 * 24 * 90)


class EscalationRule(BaseModel):
    when: Literal["at_risk", "breached"]
    priority_min: Literal["low", "normal", "high", "critical"] = "low"
    action: Literal["notify_manager", "notify_agent", "reassign_least_loaded", "raise_priority", "mark_escalated"]


class PolicyIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    is_default: bool = False
    is_active: bool = True
    targets: dict[Literal["low", "normal", "high", "critical"], Target]
    timezone: str = "UTC"
    use_business_hours: bool = True
    business_hours: dict[str, list[list[str]]] = Field(default_factory=dict)
    holidays: list[date] = Field(default_factory=list, max_length=200)
    at_risk_threshold: float = Field(default=0.75, ge=0.3, le=0.99)
    escalation_policy: list[EscalationRule] = Field(default_factory=list, max_length=20)
    applies_to_categories: list[str] = Field(default_factory=list, max_length=50)

    @field_validator("timezone")
    @classmethod
    def tz(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Unknown time zone") from None
        return v

    @field_validator("targets")
    @classmethod
    def all_priorities(cls, v: dict) -> dict:
        missing = {"low", "normal", "high", "critical"} - set(v)
        if missing:
            raise ValueError(f"Set targets for every priority (missing: {', '.join(sorted(missing))})")
        for p, t in v.items():
            if t.resolution_minutes < t.first_response_minutes:
                raise ValueError(f"{p}: resolution target can't be shorter than first response")
        return v

    @field_validator("business_hours")
    @classmethod
    def hours(cls, v: dict) -> dict:
        for day, ranges in v.items():
            if day not in DAYS:
                raise ValueError(f"Unknown day '{day}'")
            for r in ranges:
                if len(r) != 2 or not all(HHMM.match(x) for x in r) or r[0] >= r[1]:
                    raise ValueError(f"{day}: each range is [start, end] in HH:MM with start before end")
        return v


class PolicyOut(PolicyIn):
    id: uuid.UUID
    open_tickets: int = 0


def _policy_out(p: SLAPolicy, n: int = 0) -> PolicyOut:
    return PolicyOut(
        id=p.id,
        name=p.name,
        is_default=p.is_default,
        is_active=p.is_active,
        targets=p.targets,
        timezone=p.timezone,
        use_business_hours=p.use_business_hours,
        business_hours=p.business_hours or {},
        holidays=p.holidays or [],
        at_risk_threshold=p.at_risk_threshold,
        escalation_policy=p.escalation_policy or [],
        applies_to_categories=p.applies_to_categories or [],
        open_tickets=n,
    )


@router.get("/sla/policies", response_model=list[PolicyOut])
async def list_policies(ctx: TenantContext = Depends(require("sla:read")), db: AsyncSession = Depends(get_db)):
    counts = dict(
        (
            await db.execute(
                select(Ticket.sla_policy_id, func.count())
                .where(Ticket.organization_id == ctx.organization_id, Ticket.status.notin_(CLOSED))
                .group_by(Ticket.sla_policy_id)
            )
        ).all()
    )
    rows = await db.scalars(
        select(SLAPolicy)
        .where(SLAPolicy.organization_id == ctx.organization_id)
        .order_by(SLAPolicy.is_default.desc(), SLAPolicy.name)
    )
    return [_policy_out(p, counts.get(p.id, 0)) for p in rows]


async def _recalculate(db: AsyncSession, org_id: uuid.UUID) -> int:
    """Re-derive due dates of open tickets after a policy change (pauses already taken are kept)."""
    n = 0
    for t in await db.scalars(
        select(Ticket).where(
            Ticket.organization_id == org_id, Ticket.status.notin_(CLOSED), Ticket.merged_into_id.is_(None)
        )
    ):
        p = await policy_for(db, t)
        if p:
            compute_due_dates(t, p)
            n += 1
    return n


async def _save(db: AsyncSession, ctx: TenantContext, p: SLAPolicy, body: PolicyIn) -> None:
    data = body.model_dump(mode="json")
    for k, v in data.items():
        setattr(p, k, v)
    for k in ("targets", "business_hours", "holidays", "escalation_policy"):
        flag_modified(p, k)
    if body.is_default:
        for other in await db.scalars(
            select(SLAPolicy).where(SLAPolicy.organization_id == ctx.organization_id, SLAPolicy.id != p.id)
        ):
            other.is_default = False
    await db.flush()
    if not await db.scalar(
        select(func.count()).where(SLAPolicy.organization_id == ctx.organization_id, SLAPolicy.is_default.is_(True))
    ):
        raise bad_request("default_required", "One policy must be the default")


@router.post("/sla/policies", response_model=PolicyOut, status_code=status.HTTP_201_CREATED)
async def create_policy(
    body: PolicyIn, ctx: TenantContext = Depends(require("sla:manage")), db: AsyncSession = Depends(get_db)
):
    p = SLAPolicy(organization_id=ctx.organization_id, name=body.name, targets={})
    db.add(p)
    await _save(db, ctx, p, body)
    n = await _recalculate(db, ctx.organization_id)
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="sla.policy_created",
        entity_type="sla_policy",
        entity_id=p.id,
        data={"name": p.name, "recalculated_tickets": n},
    )
    return _policy_out(p)


@router.put("/sla/policies/{policy_id}", response_model=PolicyOut)
async def update_policy(
    policy_id: uuid.UUID,
    body: PolicyIn,
    ctx: TenantContext = Depends(require("sla:manage")),
    db: AsyncSession = Depends(get_db),
):
    p = await db.scalar(
        select(SLAPolicy).where(SLAPolicy.id == policy_id, SLAPolicy.organization_id == ctx.organization_id)
    )
    if p is None:
        raise not_found("SLA policy")
    if p.is_default and not body.is_default:
        raise bad_request("default_required", "Make another policy the default first")
    await _save(db, ctx, p, body)
    n = await _recalculate(db, ctx.organization_id)
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="sla.policy_updated",
        entity_type="sla_policy",
        entity_id=p.id,
        data={"name": p.name, "recalculated_tickets": n},
    )
    return _policy_out(p)


@router.delete("/sla/policies/{policy_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_policy(
    policy_id: uuid.UUID, ctx: TenantContext = Depends(require("sla:manage")), db: AsyncSession = Depends(get_db)
):
    p = await db.scalar(
        select(SLAPolicy).where(SLAPolicy.id == policy_id, SLAPolicy.organization_id == ctx.organization_id)
    )
    if p is None:
        raise not_found("SLA policy")
    if p.is_default:
        raise conflict("default_policy", "The default policy can't be deleted")
    for t in await db.scalars(select(Ticket).where(Ticket.sla_policy_id == p.id)):
        t.sla_policy_id = None
    await db.delete(p)
    await db.flush()
    await _recalculate(db, ctx.organization_id)
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="sla.policy_deleted",
        entity_type="sla_policy",
        entity_id=policy_id,
        data={"name": p.name},
    )


# ------------------------------------------------------------------ monitoring


@router.get("/tickets/{ticket_id}/sla")
async def ticket_sla(
    ticket_id: uuid.UUID, ctx: TenantContext = Depends(require("tickets:read")), db: AsyncSession = Depends(get_db)
):
    t = await db.scalar(select(Ticket).where(Ticket.id == ticket_id, Ticket.organization_id == ctx.organization_id))
    if t is None:
        raise not_found("Ticket")
    policy = await db.get(SLAPolicy, t.sla_policy_id) if t.sla_policy_id else await policy_for(db, t)
    events = (
        await db.scalars(
            select(SLAEvent).where(SLAEvent.ticket_id == t.id).order_by(SLAEvent.created_at.desc()).limit(20)
        )
    ).all()
    if policy is None:
        return {"policy": None, "status": "none", "events": []}
    state = assess(t, policy, await org_context(db, ctx.organization_id, ctx.organization.settings), datetime.now(UTC))
    return {
        "policy": {
            "id": str(policy.id),
            "name": policy.name,
            "business_hours": policy.use_business_hours,
            "timezone": policy.timezone,
            "at_risk_threshold": policy.at_risk_threshold,
        },
        "status": state.status,
        "active_metric": state.metric,
        "target_minutes": state.target_minutes,
        "due_at": state.due_at.isoformat() if state.due_at else None,
        "elapsed_minutes": state.elapsed_minutes,
        "remaining_minutes": state.remaining_minutes,
        "risk": state.risk,
        "risk_level": state.risk_level,
        "factors": state.factors,
        "first_response": state.first_response,
        "resolution": state.resolution,
        "paused_minutes": t.sla_paused_minutes,
        "paused_since": t.sla_paused_at.isoformat() if t.sla_paused_at else None,
        "escalated_at": t.sla_escalated_at.isoformat() if t.sla_escalated_at else None,
        "model": "rules-v1",
        "events": [
            {
                "metric": e.metric.value,
                "type": e.event_type.value,
                "at": e.created_at.isoformat(),
                "due_at": e.due_at.isoformat() if e.due_at else None,
                "risk": e.risk_score,
                "detail": ((e.risk_factors or {}).get("factors") or [{}])[0].get("detail") if e.risk_factors else None,
            }
            for e in events
        ],
    }


@router.post("/sla/sweep")
async def run_sweep(ctx: TenantContext = Depends(require("sla:manage")), db: AsyncSession = Depends(get_db)):
    """Re-check every open ticket now (the scheduler does this every minute)."""
    return await sweep_org(db, ctx.organization)


@router.get("/sla/overview")
async def overview(ctx: TenantContext = Depends(require("sla:read")), db: AsyncSession = Depends(get_db)):
    open_f = [
        Ticket.organization_id == ctx.organization_id,
        Ticket.status.notin_(CLOSED),
        Ticket.merged_into_id.is_(None),
    ]
    counts = dict(
        (await db.execute(select(Ticket.sla_status, func.count()).where(*open_f).group_by(Ticket.sla_status))).all()
    )
    risky = (
        await db.execute(
            select(Ticket, User.full_name)
            .outerjoin(User, User.id == Ticket.assigned_agent_id)
            .where(*open_f, Ticket.sla_status.in_(["at_risk", "breached"]))
            .order_by(Ticket.sla_status.desc(), Ticket.sla_risk_score.desc().nullslast(), Ticket.resolution_due_at)
            .limit(25)
        )
    ).all()
    last_check = await db.scalar(select(func.max(Ticket.sla_checked_at)).where(*open_f))
    return {
        "counts": {k: counts.get(k, 0) for k in ("on_track", "at_risk", "breached", "paused")},
        "unmonitored": counts.get(None, 0),
        "last_checked_at": last_check.isoformat() if last_check else None,
        "queue": [
            {
                "id": str(t.id),
                "number": t.number,
                "subject": t.subject,
                "priority": t.priority.value,
                "status": t.status.value,
                "sla_status": t.sla_status,
                "risk": t.sla_risk_score,
                "factors": (t.sla_risk_factors or [])[:3],
                "assignee": name,
                "first_response_due_at": t.first_response_due_at.isoformat()
                if t.first_response_due_at and not t.first_response_at
                else None,
                "resolution_due_at": t.resolution_due_at.isoformat() if t.resolution_due_at else None,
            }
            for t, name in risky
        ],
    }


@router.get("/sla/workload")
async def workload(ctx: TenantContext = Depends(require("sla:read")), db: AsyncSession = Depends(get_db)):
    """Open tickets per agent against capacity, with concrete redistribution suggestions."""
    octx = await org_context(db, ctx.organization_id, ctx.organization.settings)
    members = (
        await db.execute(
            select(OrganizationMember.user_id, User.full_name, OrganizationMember.role)
            .join(User, User.id == OrganizationMember.user_id)
            .where(
                OrganizationMember.organization_id == ctx.organization_id,
                OrganizationMember.status == MemberStatus.ACTIVE,
                OrganizationMember.role.in_(
                    (RoleName.SUPPORT_AGENT, RoleName.SUPPORT_MANAGER, RoleName.OWNER, RoleName.ADMIN)
                ),
            )
        )
    ).all()
    risk_by_agent: dict[uuid.UUID, dict[str, int]] = defaultdict(lambda: {"at_risk": 0, "breached": 0})
    for agent, s, n in (
        await db.execute(
            select(Ticket.assigned_agent_id, Ticket.sla_status, func.count())
            .where(
                Ticket.organization_id == ctx.organization_id,
                Ticket.status.notin_(CLOSED),
                Ticket.merged_into_id.is_(None),
                Ticket.sla_status.in_(["at_risk", "breached"]),
            )
            .group_by(Ticket.assigned_agent_id, Ticket.sla_status)
        )
    ).all():
        if agent:
            risk_by_agent[agent][s] += n
    loads = [octx.agent_load.get(uid, 0) for uid, _, _ in members]
    avg = sum(loads) / len(loads) if loads else 0
    agents = []
    for uid, name, role in members:
        load = octx.agent_load.get(uid, 0)
        overloaded = load > octx.capacity or (avg >= 3 and load > 1.5 * avg)
        agents.append(
            {
                "user_id": str(uid),
                "name": name,
                "role": role.value,
                "open_tickets": load,
                "capacity": octx.capacity,
                "utilisation": round(load / octx.capacity, 2) if octx.capacity else None,
                **risk_by_agent[uid],
                "overloaded": overloaded,
            }
        )
    agents.sort(key=lambda a: -a["open_tickets"])
    recs = []
    receivers = sorted(
        [a for a in agents if not a["overloaded"] and a["role"] in ("support_agent", "support_manager")],
        key=lambda a: a["open_tickets"],
    )
    for a in [a for a in agents if a["overloaded"]]:
        excess = (
            max(a["open_tickets"] - max(int(avg), 1), 1)
            if a["open_tickets"] <= octx.capacity
            else a["open_tickets"] - octx.capacity
        )
        tickets = (
            await db.scalars(
                select(Ticket)
                .where(
                    Ticket.organization_id == ctx.organization_id,
                    Ticket.assigned_agent_id == uuid.UUID(a["user_id"]),
                    Ticket.status.notin_(CLOSED),
                    Ticket.merged_into_id.is_(None),
                )
                .order_by(Ticket.sla_risk_score.desc().nullslast(), Ticket.resolution_due_at)
                .limit(min(excess, 5))
            )
        ).all()
        for t in tickets:
            if not receivers:
                break
            to = receivers[0]
            recs.append(
                {
                    "ticket_id": str(t.id),
                    "number": t.number,
                    "subject": t.subject,
                    "risk": t.sla_risk_score,
                    "from": {"user_id": a["user_id"], "name": a["name"]},
                    "to": {"user_id": to["user_id"], "name": to["name"]},
                    "reason": f"{a['name']} has {a['open_tickets']} open tickets; "
                    f"{to['name']} has {to['open_tickets']}",
                }
            )
            to["open_tickets"] += 1
            receivers.sort(key=lambda r: r["open_tickets"])
    return {
        "capacity": octx.capacity,
        "team_average": round(avg, 1),
        "unassigned": octx.unassigned,
        "agents": agents,
        "recommendations": recs,
    }


class SLASettingsIn(BaseModel):
    agent_capacity: int = Field(ge=1, le=500)


@router.put("/sla/settings")
async def update_settings(
    body: SLASettingsIn, ctx: TenantContext = Depends(require("sla:manage")), db: AsyncSession = Depends(get_db)
):
    org = ctx.organization
    settings = dict(org.settings or {})
    settings["sla"] = {**settings.get("sla", {}), "agent_capacity": body.agent_capacity}
    org.settings = settings
    flag_modified(org, "settings")
    await record_audit(
        db,
        organization_id=org.id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="sla.settings_updated",
        data=body.model_dump(),
    )
    return {"agent_capacity": body.agent_capacity}


@router.get("/sla/settings")
async def get_settings_(ctx: TenantContext = Depends(require("sla:read"))):
    return {
        "agent_capacity": int((ctx.organization.settings or {}).get("sla", {}).get("agent_capacity", DEFAULT_CAPACITY))
    }


@router.get("/sla/analytics")
async def analytics(
    ctx: TenantContext = Depends(require("sla:read")),
    db: AsyncSession = Depends(get_db),
    days: int = Query(30, ge=7, le=365),
):
    """Compliance and breach trends from recorded SLA outcomes. Only tickets whose deadline is decided count."""
    since = datetime.now(UTC) - timedelta(days=days)
    org = ctx.organization_id
    resolved = (
        await db.execute(
            select(Ticket.resolved_at, Ticket.resolution_due_at, Ticket.priority, Ticket.category).where(
                Ticket.organization_id == org,
                Ticket.resolved_at >= since,
                Ticket.resolution_due_at.is_not(None),
                Ticket.merged_into_id.is_(None),
                not_test(Ticket.conversation_id),
            )
        )
    ).all()
    first = (
        await db.execute(
            select(Ticket.first_response_at, Ticket.first_response_due_at, Ticket.created_at).where(
                Ticket.organization_id == org,
                Ticket.created_at >= since,
                Ticket.first_response_due_at.is_not(None),
                not_test(Ticket.conversation_id),
            )
        )
    ).all()
    now = datetime.now(UTC)
    daily: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    by_priority: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    by_category: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for resolved_at, due, prio, cat in resolved:
        ok = resolved_at <= due
        for bucket in (
            daily[resolved_at.date().isoformat()],
            by_priority[prio.value],
            by_category[cat or "uncategorised"],
        ):
            bucket[0 if ok else 1] += 1
    fr_met = sum(1 for a, d, _ in first if a and a <= d)
    fr_breached = sum(1 for a, d, _ in first if (a and a > d) or (not a and d < now))
    open_breaches = await db.scalar(
        select(func.count()).where(
            Ticket.organization_id == org, Ticket.status.notin_(CLOSED), Ticket.sla_status == "breached"
        )
    )
    escalations = await db.scalar(
        select(func.count()).where(
            SLAEvent.organization_id == org, SLAEvent.event_type == SLAEventType.ESCALATED, SLAEvent.created_at >= since
        )
    )
    at_risk_events = await db.scalar(
        select(func.count()).where(
            SLAEvent.organization_id == org, SLAEvent.event_type == SLAEventType.AT_RISK, SLAEvent.created_at >= since
        )
    )
    met = sum(v[0] for v in by_priority.values())
    breached = sum(v[1] for v in by_priority.values())

    def rate(m: int, b: int):
        return round(m / (m + b), 3) if m + b else None

    return {
        "days": days,
        "resolution": {"met": met, "breached": breached, "compliance": rate(met, breached)},
        "first_response": {"met": fr_met, "breached": fr_breached, "compliance": rate(fr_met, fr_breached)},
        "open_breaches": open_breaches or 0,
        "escalations": escalations or 0,
        "at_risk_alerts": at_risk_events or 0,
        "daily": [
            {"date": d, "met": m, "breached": b, "compliance": rate(m, b)} for d, (m, b) in sorted(daily.items())
        ],
        "by_priority": [
            {"priority": p, "met": m, "breached": b, "compliance": rate(m, b)}
            for p in ("critical", "high", "normal", "low")
            if (m := by_priority[p][0]) + (b := by_priority[p][1])
        ],
        "by_category": sorted(
            [{"category": c, "met": m, "breached": b, "compliance": rate(m, b)} for c, (m, b) in by_category.items()],
            key=lambda x: -(x["met"] + x["breached"]),
        )[:8],
        "metric_note": "Resolution compliance counts tickets resolved in the period; "
        "first response counts tickets created in it.",
    }
