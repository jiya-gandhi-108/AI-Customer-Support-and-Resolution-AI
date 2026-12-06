"""Ticket lifecycle rules. All mutations write a TicketEvent and publish a realtime event."""

import re
import uuid
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import TenantContext
from app.core.errors import bad_request, conflict, not_found
from app.models import Customer, OrganizationMember, SLAPolicy, Ticket, TicketEvent
from app.models.enums import MemberStatus, Priority, RoleName, TicketStatus
from app.services import realtime

CLOSED_STATES = {TicketStatus.RESOLVED, TicketStatus.CLOSED}

# Allowed manual status transitions. RESOLVED/CLOSED → OPEN goes through `reopen`.
TRANSITIONS: dict[TicketStatus, set[TicketStatus]] = {
    TicketStatus.NEW: set(TicketStatus) - {TicketStatus.NEW},
    TicketStatus.OPEN: set(TicketStatus) - {TicketStatus.NEW, TicketStatus.OPEN},
    TicketStatus.IN_PROGRESS: set(TicketStatus) - {TicketStatus.NEW, TicketStatus.IN_PROGRESS},
    TicketStatus.WAITING_FOR_CUSTOMER: set(TicketStatus) - {TicketStatus.NEW, TicketStatus.WAITING_FOR_CUSTOMER},
    TicketStatus.WAITING_FOR_INTERNAL: set(TicketStatus) - {TicketStatus.NEW, TicketStatus.WAITING_FOR_INTERNAL},
    TicketStatus.ESCALATED: set(TicketStatus) - {TicketStatus.NEW, TicketStatus.ESCALATED},
    TicketStatus.RESOLVED: {TicketStatus.CLOSED, TicketStatus.OPEN},
    TicketStatus.CLOSED: {TicketStatus.OPEN},
}


async def get_ticket(db: AsyncSession, ctx: TenantContext, ticket_id: uuid.UUID, *, lock: bool = False) -> Ticket:
    q = select(Ticket).where(Ticket.id == ticket_id, Ticket.organization_id == ctx.organization_id)
    if lock:
        q = q.with_for_update()
    t = await db.scalar(q)
    if t is None:
        raise not_found("Ticket")
    return t


async def ensure_assignable(db: AsyncSession, ctx: TenantContext, user_id: uuid.UUID | None) -> None:
    """Assignee must be an active, non-viewer member of THIS workspace."""
    if user_id is None:
        return
    role = await db.scalar(
        select(OrganizationMember.role).where(
            OrganizationMember.organization_id == ctx.organization_id,
            OrganizationMember.user_id == user_id,
            OrganizationMember.status == MemberStatus.ACTIVE,
        )
    )
    if role is None or role == RoleName.VIEWER:
        raise bad_request("invalid_assignee", "Assignee must be an active agent in this workspace")


async def ensure_customer(db: AsyncSession, ctx: TenantContext, customer_id: uuid.UUID) -> Customer:
    c = await db.scalar(
        select(Customer).where(Customer.id == customer_id, Customer.organization_id == ctx.organization_id)
    )
    if c is None:
        raise not_found("Customer")
    return c


def ticket_event(
    ctx: TenantContext | None,
    ticket: Ticket,
    event_type: str,
    from_v=None,
    to_v=None,
    data=None,
    actor_type: str = "user",
) -> TicketEvent:
    return TicketEvent(
        organization_id=ticket.organization_id,
        ticket_id=ticket.id,
        actor_type=actor_type,
        actor_user_id=ctx.user_id if ctx and actor_type == "user" else None,
        event_type=event_type,
        from_value=None if from_v is None else str(from_v),
        to_value=None if to_v is None else str(to_v),
        data=data or {},
    )


async def _next_number(db: AsyncSession, org_id: uuid.UUID) -> int:
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"ticket-number:{org_id}"})
    current = await db.scalar(select(func.max(Ticket.number)).where(Ticket.organization_id == org_id))
    return (current or 1000) + 1


async def apply_sla_targets(db: AsyncSession, ticket: Ticket) -> None:
    """Wall-clock SLA due dates from the default policy. Business-hours maths lands with the SLA engine (Phase 7)."""
    policy = await db.scalar(
        select(SLAPolicy).where(
            SLAPolicy.organization_id == ticket.organization_id,
            SLAPolicy.is_default.is_(True),
            SLAPolicy.is_active.is_(True),
        )
    )
    if policy is None:
        return
    target = policy.targets.get(ticket.priority.value)
    if not target:
        return
    start = ticket.created_at or datetime.now(UTC)
    ticket.sla_policy_id = policy.id
    ticket.first_response_due_at = start + timedelta(minutes=target["first_response_minutes"])
    ticket.resolution_due_at = start + timedelta(minutes=target["resolution_minutes"])
    ticket.sla_status = "on_track"


async def create_ticket(
    db: AsyncSession,
    ctx: TenantContext,
    *,
    customer_id: uuid.UUID,
    subject: str,
    description: str | None = None,
    category: str | None = None,
    priority: Priority = Priority.NORMAL,
    tags: list[str] | None = None,
    assigned_agent_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
    actor_type: str = "user",
) -> Ticket:
    await ensure_customer(db, ctx, customer_id)
    await ensure_assignable(db, ctx, assigned_agent_id)
    ticket = Ticket(
        organization_id=ctx.organization_id,
        number=await _next_number(db, ctx.organization_id),
        customer_id=customer_id,
        conversation_id=conversation_id,
        subject=subject.strip(),
        description=description,
        category=category,
        priority=priority,
        tags=tags or [],
        assigned_agent_id=assigned_agent_id,
        status=TicketStatus.OPEN if assigned_agent_id else TicketStatus.NEW,
        created_at=datetime.now(UTC),
    )
    db.add(ticket)
    await db.flush()
    await apply_sla_targets(db, ticket)
    db.add(
        ticket_event(
            ctx,
            ticket,
            "created",
            to_v=ticket.status.value,
            actor_type=actor_type,
            data={"priority": priority.value, "category": category},
        )
    )
    if assigned_agent_id:
        db.add(ticket_event(ctx, ticket, "assigned", to_v=assigned_agent_id, actor_type=actor_type))
    await db.flush()
    await realtime.publish(ctx.organization_id, "ticket.created", {"id": str(ticket.id), "number": ticket.number})
    return ticket


async def change_status(db: AsyncSession, ctx: TenantContext, ticket: Ticket, new: TicketStatus) -> None:
    old = ticket.status
    if new == old:
        return
    if ticket.merged_into_id:
        raise conflict("ticket_merged", "This ticket was merged into another ticket")
    if new not in TRANSITIONS[old]:
        raise bad_request("invalid_transition", f"Cannot move a ticket from {old.value} to {new.value}")
    now = datetime.now(UTC)
    if old in CLOSED_STATES and new == TicketStatus.OPEN:
        ticket.reopened_count += 1
        ticket.resolved_at = None
        ticket.closed_at = None
        db.add(ticket_event(ctx, ticket, "reopened", old.value, new.value))
    else:
        db.add(ticket_event(ctx, ticket, "status_changed", old.value, new.value))
    if new == TicketStatus.RESOLVED:
        ticket.resolved_at = now
    if new == TicketStatus.CLOSED:
        ticket.closed_at = now
        ticket.resolved_at = ticket.resolved_at or now
    ticket.status = new


async def assign(db: AsyncSession, ctx: TenantContext, ticket: Ticket, agent_id: uuid.UUID | None) -> None:
    if agent_id == ticket.assigned_agent_id:
        return
    await ensure_assignable(db, ctx, agent_id)
    db.add(ticket_event(ctx, ticket, "assigned" if agent_id else "unassigned", ticket.assigned_agent_id, agent_id))
    ticket.assigned_agent_id = agent_id
    if agent_id and ticket.status == TicketStatus.NEW:
        await change_status(db, ctx, ticket, TicketStatus.OPEN)


async def set_priority(db: AsyncSession, ctx: TenantContext, ticket: Ticket, priority: Priority) -> None:
    if priority == ticket.priority:
        return
    db.add(ticket_event(ctx, ticket, "priority_changed", ticket.priority.value, priority.value))
    ticket.priority = priority
    await apply_sla_targets(db, ticket)


_WORD = re.compile(r"[a-z0-9]+")


def _norm(s: str) -> str:
    return " ".join(_WORD.findall(s.lower()))


def similarity(a: str, b: str) -> float:
    a_n, b_n = _norm(a), _norm(b)
    if not a_n or not b_n:
        return 0.0
    seq = SequenceMatcher(None, a_n, b_n).ratio()
    ta, tb = set(a_n.split()), set(b_n.split())
    jacc = len(ta & tb) / len(ta | tb)
    return round(max(seq, jacc), 3)


async def find_duplicates(
    db: AsyncSession,
    ctx: TenantContext,
    ticket: Ticket,
    threshold: float = 0.55,
) -> list[tuple[Ticket, float]]:
    """Open tickets of the same customer with a similar subject/description (transparent string similarity)."""
    candidates = await db.scalars(
        select(Ticket).where(
            Ticket.organization_id == ctx.organization_id,
            Ticket.customer_id == ticket.customer_id,
            Ticket.id != ticket.id,
            Ticket.merged_into_id.is_(None),
            Ticket.status.notin_(CLOSED_STATES),
        )
    )
    base = f"{ticket.subject} {ticket.description or ''}"
    scored = [(c, similarity(base, f"{c.subject} {c.description or ''}")) for c in candidates]
    return sorted([s for s in scored if s[1] >= threshold], key=lambda s: -s[1])


async def merge(db: AsyncSession, ctx: TenantContext, target: Ticket, source_ids: list[uuid.UUID]) -> list[Ticket]:
    if target.id in source_ids:
        raise bad_request("invalid_merge", "A ticket cannot be merged into itself")
    if target.merged_into_id:
        raise conflict("ticket_merged", "The target ticket was itself merged")
    sources = []
    for sid in source_ids:
        s = await get_ticket(db, ctx, sid, lock=True)
        if s.customer_id != target.customer_id:
            raise bad_request("invalid_merge", "Only tickets from the same customer can be merged")
        if s.merged_into_id:
            raise conflict("ticket_merged", f"Ticket #{s.number} is already merged")
        sources.append(s)
    for s in sources:
        s.merged_into_id = target.id
        old = s.status
        s.status = TicketStatus.CLOSED
        s.closed_at = datetime.now(UTC)
        s.tags = sorted(set(s.tags) | {"merged"})
        target.tags = sorted(set(target.tags) | set(s.tags) - {"merged"})
        db.add(ticket_event(ctx, s, "merged_into", old.value, f"#{target.number}", {"target_id": str(target.id)}))
        db.add(ticket_event(ctx, target, "merged_from", None, f"#{s.number}", {"source_id": str(s.id)}))
    await db.flush()
    await realtime.publish(ctx.organization_id, "ticket.updated", {"id": str(target.id)})
    return sources
