"""SLA engine: due dates on business time, pause/resume, transparent breach-risk scoring, sweeps and escalation.

Risk is rule-based and explained factor by factor. Historical baselines come from this workspace's own resolved
tickets and are only used when there are enough of them. There is no ML model and no accuracy claim.
"""

from __future__ import annotations

import statistics
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.models import (
    Conversation,
    Notification,
    OrganizationMember,
    SLAEvent,
    SLAPolicy,
    Ticket,
    TicketEvent,
)
from app.models.enums import (
    MemberStatus,
    Priority,
    RoleName,
    SLAEventType,
    SLAMetric,
    TicketStatus,
)
from app.services import realtime
from app.services.audit import record_audit
from app.sla.calendar import BusinessCalendar

log = get_logger("sla")

CLOSED = (TicketStatus.RESOLVED, TicketStatus.CLOSED)
PAUSED = (TicketStatus.WAITING_FOR_CUSTOMER,)
PRIORITY_RANK = {Priority.LOW: 0, Priority.NORMAL: 1, Priority.HIGH: 2, Priority.CRITICAL: 3}
DEFAULT_CAPACITY = 15  # open tickets per agent before they count as overloaded (workspace setting)
MIN_BASELINE_SAMPLES = 5
MANAGER_ROLES = (RoleName.OWNER, RoleName.ADMIN, RoleName.SUPPORT_MANAGER)
ESCALATION_ACTIONS = ("notify_manager", "notify_agent", "reassign_least_loaded", "raise_priority", "mark_escalated")


# ------------------------------------------------------------------ policies and due dates


async def policy_for(db: AsyncSession, ticket: Ticket) -> SLAPolicy | None:
    rows = (
        await db.scalars(
            select(SLAPolicy).where(SLAPolicy.organization_id == ticket.organization_id, SLAPolicy.is_active.is_(True))
        )
    ).all()
    if ticket.category:
        for p in rows:
            if ticket.category in (p.applies_to_categories or []):
                return p
    return next((p for p in rows if p.is_default), None)


def compute_due_dates(ticket: Ticket, policy: SLAPolicy) -> None:
    target = (policy.targets or {}).get(ticket.priority.value)
    if not target:
        ticket.first_response_due_at = ticket.resolution_due_at = None
        return
    cal = BusinessCalendar.from_policy(policy)
    start = ticket.created_at or datetime.now(UTC)
    ticket.sla_policy_id = policy.id
    ticket.first_response_due_at = cal.add_minutes(start, target["first_response_minutes"])
    ticket.resolution_due_at = cal.add_minutes(start, target["resolution_minutes"] + (ticket.sla_paused_minutes or 0))


async def apply_targets(db: AsyncSession, ticket: Ticket) -> None:
    policy = await policy_for(db, ticket)
    if policy is None:
        return
    compute_due_dates(ticket, policy)
    if ticket.status not in CLOSED and ticket.sla_status is None:
        ticket.sla_status = "on_track"


async def on_status_change(
    db: AsyncSession, ticket: Ticket, old: TicketStatus | None, new: TicketStatus, now: datetime | None = None
) -> None:
    """Pause while waiting on the customer; resume (and push the deadline) when they reply; record the outcome."""
    now = now or datetime.now(UTC)
    policy = await db.get(SLAPolicy, ticket.sla_policy_id) if ticket.sla_policy_id else await policy_for(db, ticket)
    if policy is None:
        return
    cal = BusinessCalendar.from_policy(policy)
    if new in PAUSED and old not in PAUSED and ticket.sla_paused_at is None and new not in CLOSED:
        ticket.sla_paused_at = now
        ticket.sla_status = "paused"
        _event(db, ticket, policy, SLAMetric.RESOLUTION, SLAEventType.PAUSED, ticket.resolution_due_at)
    elif old in PAUSED and new not in PAUSED and ticket.sla_paused_at is not None:
        ticket.sla_paused_minutes = (ticket.sla_paused_minutes or 0) + int(
            round(max(cal.minutes_between(ticket.sla_paused_at, now), 0))
        )
        ticket.sla_paused_at = None
        compute_due_dates(ticket, policy)
        ticket.sla_status = "on_track"
        _event(db, ticket, policy, SLAMetric.RESOLUTION, SLAEventType.RESUMED, ticket.resolution_due_at)
    if new in CLOSED and old not in CLOSED and ticket.resolution_due_at:
        met = (ticket.resolved_at or now) <= ticket.resolution_due_at
        ticket.sla_status = "met" if met else "breached"
        ticket.sla_paused_at = None
        if not met and await _last_event(db, ticket.id, SLAMetric.RESOLUTION) == SLAEventType.BREACHED:
            return  # already recorded when the deadline passed
        _event(
            db,
            ticket,
            policy,
            SLAMetric.RESOLUTION,
            SLAEventType.MET if met else SLAEventType.BREACHED,
            ticket.resolution_due_at,
        )
    elif old in CLOSED and new not in CLOSED:
        ticket.sla_status = "on_track"


def _event(db, ticket, policy, metric, etype, due, risk=None, factors=None):
    db.add(
        SLAEvent(
            organization_id=ticket.organization_id,
            ticket_id=ticket.id,
            policy_id=policy.id if policy else None,
            metric=metric,
            event_type=etype,
            due_at=due,
            risk_score=risk,
            risk_factors={"factors": factors or []},
        )
    )


async def _last_event(db: AsyncSession, ticket_id: uuid.UUID, metric: SLAMetric) -> SLAEventType | None:
    return await db.scalar(
        select(SLAEvent.event_type)
        .where(SLAEvent.ticket_id == ticket_id, SLAEvent.metric == metric)
        .order_by(SLAEvent.created_at.desc())
        .limit(1)
    )


# ------------------------------------------------------------------ risk


@dataclass
class OrgContext:
    """Workspace-wide inputs to risk scoring, computed once per sweep."""

    agent_load: dict[uuid.UUID, int] = field(default_factory=dict)
    capacity: int = DEFAULT_CAPACITY
    unassigned: int = 0
    baselines: dict[tuple[str | None, str], tuple[float, int]] = field(default_factory=dict)  # minutes, samples
    sentiments: dict[uuid.UUID, str] = field(default_factory=dict)  # conversation id -> sentiment


@dataclass
class SLAState:
    metric: str | None
    target_minutes: int | None
    due_at: datetime | None
    elapsed_minutes: float | None
    remaining_minutes: float | None
    status: str  # on_track | at_risk | breached | paused | met | none
    risk: float | None
    risk_level: str | None
    factors: list[dict]
    first_response: dict
    resolution: dict


def _metric_view(cal, start, due, target, done_at, now, paused_minutes=0, paused_at=None) -> dict:
    if due is None or target is None:
        return {"due_at": None, "target_minutes": None, "status": "none"}
    if done_at:
        return {
            "due_at": due.isoformat(),
            "target_minutes": target,
            "completed_at": done_at.isoformat(),
            "status": "met" if done_at <= due else "breached",
            "elapsed_minutes": round(cal.minutes_between(start, done_at) - paused_minutes, 1),
        }
    end = paused_at or now
    elapsed = max(cal.minutes_between(start, end) - paused_minutes, 0)
    remaining = cal.minutes_between(now, due) if not paused_at else target - elapsed
    return {
        "due_at": due.isoformat(),
        "target_minutes": target,
        "elapsed_minutes": round(elapsed, 1),
        "remaining_minutes": round(remaining, 1),
        "status": "paused" if paused_at else ("breached" if now > due else "running"),
    }


def assess(ticket: Ticket, policy: SLAPolicy, ctx: OrgContext, now: datetime) -> SLAState:
    """Status and explained breach risk for one ticket."""
    cal = BusinessCalendar.from_policy(policy)
    target = (policy.targets or {}).get(ticket.priority.value) or {}
    start = ticket.created_at
    fr = _metric_view(
        cal, start, ticket.first_response_due_at, target.get("first_response_minutes"), ticket.first_response_at, now
    )
    res_target = target.get("resolution_minutes")
    res = _metric_view(
        cal,
        start,
        ticket.resolution_due_at,
        res_target,
        ticket.resolved_at if ticket.status in CLOSED else None,
        now,
        ticket.sla_paused_minutes or 0,
        ticket.sla_paused_at,
    )
    if ticket.status in CLOSED:
        status = res.get("status") if res.get("status") in ("met", "breached") else "none"
        return SLAState(
            "resolution",
            res_target,
            ticket.resolution_due_at,
            res.get("elapsed_minutes"),
            None,
            status,
            None,
            None,
            [],
            fr,
            res,
        )
    active_key, view = ("first_response", fr) if fr.get("status") == "running" else ("resolution", res)
    if fr.get("status") == "breached" and not ticket.first_response_at:
        active_key, view = "first_response", fr
    if view.get("status") == "none":
        return SLAState(None, None, None, None, None, "none", None, None, [], fr, res)
    paused_after_breach = bool(
        ticket.sla_paused_at and ticket.resolution_due_at and ticket.sla_paused_at > ticket.resolution_due_at
    )
    if ticket.sla_paused_at is not None and not paused_after_breach:
        # Waiting on the customer: the clock is stopped, so there is no breach risk to report.
        return SLAState(
            "resolution",
            res_target,
            ticket.resolution_due_at,
            res.get("elapsed_minutes"),
            res.get("remaining_minutes"),
            "paused",
            None,
            None,
            [],
            fr,
            res,
        )

    factors: list[dict] = []

    def factor(key: str, label: str, weight: float, detail: str) -> None:
        factors.append({"key": key, "label": label, "weight": round(weight, 3), "detail": detail})

    t = view["target_minutes"]
    elapsed = view["elapsed_minutes"]
    used = elapsed / t if t else 0
    factor("time_used", "Time used", min(used, 1.0), f"{used:.0%} of the {_fmt(t)} target used")
    if ticket.priority == Priority.CRITICAL:
        factor("priority", "Critical priority", 0.1, "Critical tickets have the least slack")
    elif ticket.priority == Priority.HIGH:
        factor("priority", "High priority", 0.05, "High-priority target")
    if ticket.assigned_agent_id is None:
        factor("unassigned", "Unassigned", 0.1, f"No owner yet; {ctx.unassigned} unassigned open ticket(s) in queue")
    else:
        load = ctx.agent_load.get(ticket.assigned_agent_id, 0)
        ratio = load / ctx.capacity if ctx.capacity else 0
        if ratio > 1:
            factor("workload", "Agent overloaded", 0.15, f"Assignee has {load} open tickets (capacity {ctx.capacity})")
        elif ratio > 0.8:
            factor("workload", "Agent busy", 0.08, f"Assignee has {load} open tickets (capacity {ctx.capacity})")
    if ctx.unassigned > 10:
        factor("queue", "Long queue", 0.05, f"{ctx.unassigned} unassigned open tickets")
    base, n = (
        ctx.baselines.get((ticket.category, ticket.priority.value))
        or ctx.baselines.get((ticket.category, "*"))
        or (None, 0)
    )
    res_elapsed = res.get("elapsed_minutes") or 0
    if base is not None and n >= MIN_BASELINE_SAMPLES and res_target and max(base, res_elapsed) > res_target:
        factor(
            "history",
            "Similar tickets run long",
            0.15,
            f"Similar tickets took a median of {_fmt(base)} (n={n}); resolution target is {_fmt(res_target)}",
        )
    if ticket.reopened_count:
        factor("reopened", "Reopened", min(0.05 * ticket.reopened_count, 0.1), f"Reopened {ticket.reopened_count}×")
    sentiment = ctx.sentiments.get(ticket.conversation_id) if ticket.conversation_id else None
    if sentiment in ("negative", "highly_frustrated"):
        factor("sentiment", "Upset customer", 0.05, f"Conversation sentiment: {sentiment.replace('_', ' ')}")
    if ticket.status == TicketStatus.ESCALATED:
        factor("escalated", "Escalated", 0.05, "Ticket is escalated")

    factors.sort(key=lambda f: -f["weight"])
    breached = view.get("status") == "breached"
    risk = 1.0 if breached else round(min(sum(f["weight"] for f in factors), 1.0), 3)
    threshold = policy.at_risk_threshold or 0.75
    if view.get("status") == "paused":
        status = "paused"
    elif breached:
        status = "breached"
    elif risk >= threshold:
        status = "at_risk"
    else:
        status = "on_track"
    level = "high" if risk >= threshold else "medium" if risk >= threshold * 0.66 else "low"
    return SLAState(
        active_key,
        t,
        datetime.fromisoformat(view["due_at"]),
        elapsed,
        view.get("remaining_minutes"),
        status,
        risk,
        level,
        factors,
        fr,
        res,
    )


def _fmt(minutes: float | None) -> str:
    if minutes is None:
        return "—"
    m = int(round(minutes))
    if m < 60:
        return f"{m}m"
    h, mm = divmod(m, 60)
    if h < 24 or mm:
        return f"{h}h {mm}m" if mm else f"{h}h"
    return f"{h // 24}d {h % 24}h" if h % 24 else f"{h // 24}d"


async def org_context(db: AsyncSession, org_id: uuid.UUID, settings: dict | None = None) -> OrgContext:
    ctx = OrgContext(capacity=int((settings or {}).get("sla", {}).get("agent_capacity", DEFAULT_CAPACITY)))
    open_f = [
        Ticket.organization_id == org_id,
        Ticket.status.notin_(CLOSED),
        Ticket.merged_into_id.is_(None),
    ]
    for agent, n in (
        await db.execute(
            select(Ticket.assigned_agent_id, func.count()).where(*open_f).group_by(Ticket.assigned_agent_id)
        )
    ).all():
        if agent is None:
            ctx.unassigned = n
        else:
            ctx.agent_load[agent] = n
    # Historical baselines: resolution time of resolved tickets in the last 90 days, by category (and priority).
    default = await db.scalar(
        select(SLAPolicy).where(SLAPolicy.organization_id == org_id, SLAPolicy.is_default.is_(True))
    )
    cal = BusinessCalendar.from_policy(default) if default else BusinessCalendar(use_business_hours=False)
    since = datetime.now(UTC) - timedelta(days=90)
    rows = (
        await db.execute(
            select(
                Ticket.category, Ticket.priority, Ticket.created_at, Ticket.resolved_at, Ticket.sla_paused_minutes
            ).where(Ticket.organization_id == org_id, Ticket.resolved_at.is_not(None), Ticket.resolved_at >= since)
        )
    ).all()
    by: dict[tuple, list[float]] = defaultdict(list)
    for cat, prio, created, resolved, paused in rows:
        mins = max(cal.minutes_between(created, resolved) - (paused or 0), 0)
        by[(cat, prio.value)].append(mins)
        by[(cat, "*")].append(mins)
    ctx.baselines = {k: (statistics.median(v), len(v)) for k, v in by.items() if v}
    conv_ids = [
        c for c in await db.scalars(select(Ticket.conversation_id).where(*open_f, Ticket.conversation_id.is_not(None)))
    ]
    if conv_ids:
        for cid, sent in (
            await db.execute(select(Conversation.id, Conversation.sentiment).where(Conversation.id.in_(conv_ids)))
        ).all():
            if sent:
                ctx.sentiments[cid] = sent.value
    return ctx


# ------------------------------------------------------------------ sweep, alerts, escalation


async def managers(db: AsyncSession, org_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        await db.scalars(
            select(OrganizationMember.user_id).where(
                OrganizationMember.organization_id == org_id,
                OrganizationMember.role.in_(MANAGER_ROLES),
                OrganizationMember.status == MemberStatus.ACTIVE,
            )
        )
    )


async def notify(
    db: AsyncSession,
    org_id: uuid.UUID,
    user_ids: list[uuid.UUID],
    ntype: str,
    title: str,
    body: str,
    link: str,
    data: dict | None = None,
) -> None:
    for uid in dict.fromkeys(u for u in user_ids if u):
        db.add(
            Notification(
                organization_id=org_id, user_id=uid, type=ntype, title=title, body=body, link=link, data=data or {}
            )
        )
        await realtime.publish(org_id, "notification.created", {"user_id": str(uid), "type": ntype, "title": title})


async def least_loaded_agent(db: AsyncSession, org_id: uuid.UUID, ctx: OrgContext, exclude=None) -> uuid.UUID | None:
    agents = list(
        await db.scalars(
            select(OrganizationMember.user_id).where(
                OrganizationMember.organization_id == org_id,
                OrganizationMember.status == MemberStatus.ACTIVE,
                OrganizationMember.role.in_((RoleName.SUPPORT_AGENT, RoleName.SUPPORT_MANAGER)),
                OrganizationMember.user_id.is_not(None),
            )
        )
    )
    agents = [a for a in agents if a != exclude]
    if not agents:
        return None
    return min(agents, key=lambda a: (ctx.agent_load.get(a, 0), str(a)))


async def sweep_org(db: AsyncSession, org, now: datetime | None = None) -> dict:
    """Re-assess every open ticket; persist status and risk; alert and escalate on transitions."""
    from app.automation.engine import dispatch

    now = now or datetime.now(UTC)
    ctx = await org_context(db, org.id, org.settings)
    policies = {p.id: p for p in await db.scalars(select(SLAPolicy).where(SLAPolicy.organization_id == org.id))}
    tickets = (
        await db.scalars(
            select(Ticket).where(
                Ticket.organization_id == org.id, Ticket.status.notin_(CLOSED), Ticket.merged_into_id.is_(None)
            )
        )
    ).all()
    mgrs = await managers(db, org.id)
    counts: dict[str, int] = defaultdict(int)
    transitions = 0
    for t in tickets:
        policy = policies.get(t.sla_policy_id) or await policy_for(db, t)
        if policy is None:
            continue
        if t.sla_policy_id is None or t.resolution_due_at is None:
            compute_due_dates(t, policy)
        if t.status in PAUSED and t.sla_paused_at is None:
            t.sla_paused_at = now  # waiting on the customer (set outside the status workflow): stop the clock now
        state = assess(t, policy, ctx, now)
        prev = t.sla_status
        t.sla_status = state.status if state.status != "none" else None
        t.sla_risk_score = state.risk
        t.sla_risk_factors = state.factors
        t.sla_checked_at = now
        counts[state.status] += 1
        if state.status == prev or state.status not in ("at_risk", "breached"):
            continue
        transitions += 1
        metric = SLAMetric.FIRST_RESPONSE if state.metric == "first_response" else SLAMetric.RESOLUTION
        etype = SLAEventType.AT_RISK if state.status == "at_risk" else SLAEventType.BREACHED
        if await _last_event(db, t.id, metric) == etype:
            continue
        _event(db, t, policy, metric, etype, state.due_at, state.risk, state.factors)
        db.add(
            TicketEvent(
                organization_id=org.id,
                ticket_id=t.id,
                actor_type="system",
                event_type=f"sla_{etype.value}",
                from_value=prev,
                to_value=state.status,
                data={"metric": metric.value, "risk": state.risk},
            )
        )
        label = "first response" if metric == SLAMetric.FIRST_RESPONSE else "resolution"
        link = f"/tickets/{t.id}"
        if etype == SLAEventType.AT_RISK:
            top = state.factors[0]["detail"] if state.factors else "—"
            when = f"in {_fmt(state.remaining_minutes)}" if state.remaining_minutes is not None else "soon"
            await notify(
                db,
                org.id,
                [t.assigned_agent_id],
                "sla.at_risk",
                f"Ticket #{t.number} at risk",
                f"The {label} deadline is due {when}. Top factor: {top}.",
                link,
                {"ticket_id": str(t.id)},
            )
        else:
            await notify(
                db,
                org.id,
                [t.assigned_agent_id],
                "sla.breached",
                f"Ticket #{t.number} breached its SLA",
                f"The {label} deadline passed.",
                link,
                {"ticket_id": str(t.id)},
            )
        if t.priority == Priority.CRITICAL:
            await notify(
                db,
                org.id,
                mgrs,
                f"sla.critical_{state.status}",
                f"Critical ticket #{t.number} {state.status.replace('_', ' ')}",
                f"{t.subject[:120]}",
                link,
                {"ticket_id": str(t.id)},
            )
        await _escalate(db, org, t, policy, state, ctx, mgrs, now)
        await dispatch(db, org.id, f"sla.{state.status}", ticket_id=t.id)
    return {"checked": len(tickets), "transitions": transitions, **counts}


async def _escalate(db, org, t: Ticket, policy: SLAPolicy, state: SLAState, ctx: OrgContext, mgrs, now) -> None:
    for rule in policy.escalation_policy or []:
        if rule.get("when") != state.status:
            continue
        if PRIORITY_RANK[t.priority] < PRIORITY_RANK[Priority(rule.get("priority_min", "low"))]:
            continue
        action = rule.get("action")
        detail = None
        if action == "notify_manager":
            await notify(
                db,
                org.id,
                mgrs,
                "sla.escalation",
                f"Escalation: ticket #{t.number}",
                f"SLA {state.status.replace('_', ' ')} ({t.priority.value}).",
                f"/tickets/{t.id}",
            )
            detail = "managers notified"
        elif action == "notify_agent":
            await notify(
                db,
                org.id,
                [t.assigned_agent_id],
                "sla.escalation",
                f"Escalation: ticket #{t.number}",
                f"SLA {state.status.replace('_', ' ')}.",
                f"/tickets/{t.id}",
            )
            detail = "assignee notified"
        elif action == "reassign_least_loaded":
            to = await least_loaded_agent(db, org.id, ctx, exclude=t.assigned_agent_id)
            if to and to != t.assigned_agent_id:
                db.add(
                    TicketEvent(
                        organization_id=org.id,
                        ticket_id=t.id,
                        actor_type="system",
                        event_type="assigned",
                        from_value=str(t.assigned_agent_id) if t.assigned_agent_id else None,
                        to_value=str(to),
                        data={"reason": "sla_escalation"},
                    )
                )
                if t.assigned_agent_id:
                    ctx.agent_load[t.assigned_agent_id] = max(ctx.agent_load.get(t.assigned_agent_id, 1) - 1, 0)
                ctx.agent_load[to] = ctx.agent_load.get(to, 0) + 1
                t.assigned_agent_id = to
                detail = "reassigned to the least-loaded agent"
        elif action == "raise_priority" and t.priority != Priority.CRITICAL:
            order = [Priority.LOW, Priority.NORMAL, Priority.HIGH, Priority.CRITICAL]
            new = order[order.index(t.priority) + 1]
            db.add(
                TicketEvent(
                    organization_id=org.id,
                    ticket_id=t.id,
                    actor_type="system",
                    event_type="priority_changed",
                    from_value=t.priority.value,
                    to_value=new.value,
                    data={"reason": "sla_escalation"},
                )
            )
            t.priority = new
            detail = f"priority raised to {new.value}"
        elif action == "mark_escalated" and t.status != TicketStatus.ESCALATED:
            db.add(
                TicketEvent(
                    organization_id=org.id,
                    ticket_id=t.id,
                    actor_type="system",
                    event_type="status_changed",
                    from_value=t.status.value,
                    to_value="escalated",
                    data={"reason": "sla_escalation"},
                )
            )
            t.status = TicketStatus.ESCALATED
            detail = "marked escalated"
        if detail:
            t.sla_escalated_at = t.sla_escalated_at or now
            _event(
                db,
                t,
                policy,
                SLAMetric.RESOLUTION,
                SLAEventType.ESCALATED,
                t.resolution_due_at,
                state.risk,
                [{"key": "rule", "label": action, "weight": 0, "detail": detail}],
            )
            await record_audit(
                db,
                organization_id=org.id,
                actor_type="system",
                action="sla.escalated",
                entity_type="ticket",
                entity_id=t.id,
                data={"rule": rule, "result": detail},
            )


async def customer_replied(db: AsyncSession, org_id: uuid.UUID, conversation_id: uuid.UUID) -> None:
    """A reply from the customer resumes a ticket that was waiting on them (and its SLA clock)."""
    t = await db.scalar(
        select(Ticket).where(
            Ticket.organization_id == org_id,
            Ticket.conversation_id == conversation_id,
            Ticket.merged_into_id.is_(None),
            Ticket.status == TicketStatus.WAITING_FOR_CUSTOMER,
        )
    )
    if t is None:
        return
    db.add(
        TicketEvent(
            organization_id=org_id,
            ticket_id=t.id,
            actor_type="system",
            event_type="status_changed",
            from_value=t.status.value,
            to_value=TicketStatus.OPEN.value,
            data={"reason": "customer_replied"},
        )
    )
    old = t.status
    t.status = TicketStatus.OPEN
    await on_status_change(db, t, old, TicketStatus.OPEN)
