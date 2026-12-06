import csv
import io
import uuid
from datetime import UTC, date, datetime, time
from typing import Literal

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import any_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import TenantContext, require
from app.db.session import get_db
from app.models import Customer, InternalNote, Ticket, TicketEvent, User
from app.models.enums import AIHandlingStatus, Priority, TicketStatus
from app.schemas.common import Page
from app.schemas.support import (
    BulkTicketIn,
    DuplicateCandidate,
    MergeIn,
    NoteIn,
    NoteOut,
    TicketCreateIn,
    TicketEventOut,
    TicketOut,
    TicketUpdateIn,
)
from app.services import realtime
from app.services import tickets as svc
from app.services.audit import record_audit
from app.services.serialize import tickets_out

router = APIRouter(prefix="/tickets", tags=["tickets"])

_PRIORITY_ORDER = {Priority.CRITICAL: 0, Priority.HIGH: 1, Priority.NORMAL: 2, Priority.LOW: 3}
SortKey = Literal[
    "-created_at", "created_at", "-updated_at", "priority", "-priority", "number", "-number", "resolution_due_at"
]


def _sort(sort: SortKey):
    from sqlalchemy import case

    prio = case({p: i for p, i in _PRIORITY_ORDER.items()}, value=Ticket.priority)
    return {
        "-created_at": Ticket.created_at.desc(),
        "created_at": Ticket.created_at.asc(),
        "-updated_at": Ticket.updated_at.desc(),
        "priority": prio.asc(),
        "-priority": prio.desc(),
        "number": Ticket.number.asc(),
        "-number": Ticket.number.desc(),
        "resolution_due_at": Ticket.resolution_due_at.asc().nullslast(),
    }[sort]


def _filters(
    ctx: TenantContext,
    *,
    q,
    status_,
    priority,
    category,
    assigned,
    ai_status,
    customer_id,
    tag,
    date_from,
    date_to,
    include_merged,
):
    f = [Ticket.organization_id == ctx.organization_id]
    if not include_merged:
        f.append(Ticket.merged_into_id.is_(None))
    if q:
        like = f"%{q.strip().lstrip('#')}%"
        conds = [
            Ticket.subject.ilike(like),
            Ticket.description.ilike(like),
            Ticket.customer_id.in_(
                select(Customer.id).where(
                    Customer.organization_id == ctx.organization_id,
                    or_(Customer.name.ilike(like), Customer.email.ilike(like)),
                )
            ),
        ]
        if q.strip().lstrip("#").isdigit():
            conds.append(Ticket.number == int(q.strip().lstrip("#")))
        f.append(or_(*conds))
    if status_:
        f.append(Ticket.status.in_(status_))
    if priority:
        f.append(Ticket.priority.in_(priority))
    if category:
        f.append(Ticket.category.in_(category))
    if assigned == "me":
        f.append(Ticket.assigned_agent_id == ctx.user_id)
    elif assigned == "unassigned":
        f.append(Ticket.assigned_agent_id.is_(None))
    elif assigned:
        f.append(Ticket.assigned_agent_id == uuid.UUID(assigned))
    if ai_status:
        f.append(Ticket.ai_handling_status.in_(ai_status))
    if customer_id:
        f.append(Ticket.customer_id == customer_id)
    if tag:
        f.append(any_(Ticket.tags) == tag)
    if date_from:
        f.append(Ticket.created_at >= datetime.combine(date_from, time.min, tzinfo=UTC))
    if date_to:
        f.append(Ticket.created_at <= datetime.combine(date_to, time.max, tzinfo=UTC))
    return f


def _filter_params(
    q: str | None = Query(default=None, max_length=200),
    status_: list[TicketStatus] | None = Query(default=None, alias="status"),
    priority: list[Priority] | None = Query(default=None),
    category: list[str] | None = Query(default=None),
    assigned: str | None = Query(default=None, pattern=r"^(me|unassigned|[0-9a-fA-F-]{36})$"),
    ai_status: list[AIHandlingStatus] | None = Query(default=None),
    customer_id: uuid.UUID | None = None,
    tag: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    include_merged: bool = False,
) -> dict:
    return dict(
        q=q,
        status_=status_,
        priority=priority,
        category=category,
        assigned=assigned,
        ai_status=ai_status,
        customer_id=customer_id,
        tag=tag,
        date_from=date_from,
        date_to=date_to,
        include_merged=include_merged,
    )


@router.get("", response_model=Page[TicketOut])
async def list_tickets(
    ctx: TenantContext = Depends(require("tickets:read")),
    db: AsyncSession = Depends(get_db),
    params: dict = Depends(_filter_params),
    sort: SortKey = "-created_at",
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
):
    f = _filters(ctx, **params)
    total = await db.scalar(select(func.count()).select_from(Ticket).where(*f))
    rows = list(
        await db.scalars(
            select(Ticket).where(*f).order_by(_sort(sort), Ticket.id).offset((page - 1) * page_size).limit(page_size)
        )
    )
    return Page(
        items=await tickets_out(db, ctx.organization_id, rows), total=total or 0, page=page, page_size=page_size
    )


@router.get("/export.csv")
async def export_tickets(
    ctx: TenantContext = Depends(require("tickets:read", "analytics:export")),
    db: AsyncSession = Depends(get_db),
    params: dict = Depends(_filter_params),
):
    rows = list(await db.scalars(select(Ticket).where(*_filters(ctx, **params)).order_by(Ticket.number).limit(10000)))
    out = await tickets_out(db, ctx.organization_id, rows)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(
        [
            "number",
            "subject",
            "status",
            "priority",
            "category",
            "customer",
            "customer_email",
            "assignee",
            "ai_handling",
            "created_at",
            "resolved_at",
            "tags",
        ]
    )
    for t in out:
        w.writerow(
            [
                t.number,
                t.subject,
                t.status.value,
                t.priority.value,
                t.category or "",
                t.customer.name if t.customer else "",
                (t.customer.email if t.customer else "") or "",
                t.assigned_agent.full_name if t.assigned_agent else "",
                t.ai_handling_status.value,
                t.created_at.isoformat(),
                t.resolved_at.isoformat() if t.resolved_at else "",
                ";".join(t.tags),
            ]
        )
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="tickets.csv"'},
    )


@router.get("/categories", response_model=list[str])
async def ticket_categories(ctx: TenantContext = Depends(require("tickets:read")), db: AsyncSession = Depends(get_db)):
    rows = await db.scalars(
        select(Ticket.category)
        .where(Ticket.organization_id == ctx.organization_id, Ticket.category.isnot(None))
        .distinct()
        .order_by(Ticket.category)
    )
    return list(rows)


@router.post("", response_model=TicketOut, status_code=status.HTTP_201_CREATED)
async def create_ticket(
    body: TicketCreateIn, ctx: TenantContext = Depends(require("tickets:write")), db: AsyncSession = Depends(get_db)
):
    t = await svc.create_ticket(db, ctx, **body.model_dump())
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="ticket.created",
        entity_type="ticket",
        entity_id=t.id,
    )
    return (await tickets_out(db, ctx.organization_id, [t]))[0]


@router.get("/{ticket_id}", response_model=TicketOut)
async def get_ticket(
    ticket_id: uuid.UUID, ctx: TenantContext = Depends(require("tickets:read")), db: AsyncSession = Depends(get_db)
):
    t = await svc.get_ticket(db, ctx, ticket_id)
    return (await tickets_out(db, ctx.organization_id, [t]))[0]


async def _apply_update(db: AsyncSession, ctx: TenantContext, t: Ticket, body: TicketUpdateIn) -> None:
    if body.assigned_agent_id != "unchanged":
        ctx.ensure("tickets:assign")
        await svc.assign(db, ctx, t, body.assigned_agent_id)
    if body.priority:
        await svc.set_priority(db, ctx, t, body.priority)
    if body.status:
        await svc.change_status(db, ctx, t, body.status)
    for field in ("subject", "description", "category", "tags"):
        val = getattr(body, field)
        if val is not None and val != getattr(t, field):
            db.add(
                svc.ticket_event(
                    ctx,
                    t,
                    f"{field}_changed",
                    None,
                    None,
                    {"from": getattr(t, field), "to": val} if field != "description" else {},
                )
            )
            setattr(t, field, val)


@router.patch("/{ticket_id}", response_model=TicketOut)
async def update_ticket(
    ticket_id: uuid.UUID,
    body: TicketUpdateIn,
    ctx: TenantContext = Depends(require("tickets:write")),
    db: AsyncSession = Depends(get_db),
):
    t = await svc.get_ticket(db, ctx, ticket_id, lock=True)
    await _apply_update(db, ctx, t, body)
    await db.flush()
    await db.refresh(t)
    await realtime.publish(ctx.organization_id, "ticket.updated", {"id": str(t.id)})
    return (await tickets_out(db, ctx.organization_id, [t]))[0]


@router.post("/bulk", response_model=dict)
async def bulk_update(
    body: BulkTicketIn,
    ctx: TenantContext = Depends(require("tickets:write", "tickets:bulk")),
    db: AsyncSession = Depends(get_db),
):
    """All-or-nothing: if any ticket rejects the change, nothing is applied."""
    update = TicketUpdateIn(status=body.status, priority=body.priority, assigned_agent_id=body.assigned_agent_id)
    for tid in dict.fromkeys(body.ticket_ids):
        t = await svc.get_ticket(db, ctx, tid, lock=True)
        await _apply_update(db, ctx, t, update)
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="ticket.bulk_updated",
        entity_type="ticket",
        data={"count": len(body.ticket_ids), "changes": body.model_dump(mode="json", exclude={"ticket_ids"})},
    )
    await realtime.publish(ctx.organization_id, "ticket.bulk_updated", {"ids": [str(i) for i in body.ticket_ids]})
    return {"updated": len(set(body.ticket_ids))}


@router.post("/{ticket_id}/reopen", response_model=TicketOut)
async def reopen(
    ticket_id: uuid.UUID, ctx: TenantContext = Depends(require("tickets:write")), db: AsyncSession = Depends(get_db)
):
    t = await svc.get_ticket(db, ctx, ticket_id, lock=True)
    await svc.change_status(db, ctx, t, TicketStatus.OPEN)
    await db.flush()
    await realtime.publish(ctx.organization_id, "ticket.updated", {"id": str(t.id)})
    return (await tickets_out(db, ctx.organization_id, [t]))[0]


@router.get("/{ticket_id}/duplicates", response_model=list[DuplicateCandidate])
async def duplicates(
    ticket_id: uuid.UUID, ctx: TenantContext = Depends(require("tickets:read")), db: AsyncSession = Depends(get_db)
):
    t = await svc.get_ticket(db, ctx, ticket_id)
    found = await svc.find_duplicates(db, ctx, t)
    outs = await tickets_out(db, ctx.organization_id, [f[0] for f in found])
    return [DuplicateCandidate(ticket=o, similarity=s) for o, (_, s) in zip(outs, found, strict=True)]


@router.post("/{ticket_id}/merge", response_model=TicketOut)
async def merge(
    ticket_id: uuid.UUID,
    body: MergeIn,
    ctx: TenantContext = Depends(require("tickets:write", "tickets:merge")),
    db: AsyncSession = Depends(get_db),
):
    target = await svc.get_ticket(db, ctx, ticket_id, lock=True)
    sources = await svc.merge(db, ctx, target, body.source_ticket_ids)
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="ticket.merged",
        entity_type="ticket",
        entity_id=target.id,
        data={"sources": [str(s.id) for s in sources]},
    )
    return (await tickets_out(db, ctx.organization_id, [target]))[0]


@router.get("/{ticket_id}/events", response_model=list[TicketEventOut])
async def events(
    ticket_id: uuid.UUID, ctx: TenantContext = Depends(require("tickets:read")), db: AsyncSession = Depends(get_db)
):
    await svc.get_ticket(db, ctx, ticket_id)
    rows = await db.scalars(
        select(TicketEvent)
        .where(TicketEvent.organization_id == ctx.organization_id, TicketEvent.ticket_id == ticket_id)
        .order_by(TicketEvent.created_at, TicketEvent.id)
    )
    return list(rows)


@router.get("/{ticket_id}/notes", response_model=list[NoteOut])
async def notes(
    ticket_id: uuid.UUID, ctx: TenantContext = Depends(require("tickets:read")), db: AsyncSession = Depends(get_db)
):
    await svc.get_ticket(db, ctx, ticket_id)
    rows = await db.execute(
        select(InternalNote, User.full_name)
        .outerjoin(User, User.id == InternalNote.author_user_id)
        .where(InternalNote.organization_id == ctx.organization_id, InternalNote.ticket_id == ticket_id)
        .order_by(InternalNote.created_at)
    )
    return [NoteOut.model_validate(n).model_copy(update={"author_name": name}) for n, name in rows.all()]


@router.post("/{ticket_id}/notes", response_model=NoteOut, status_code=status.HTTP_201_CREATED)
async def add_note(
    ticket_id: uuid.UUID,
    body: NoteIn,
    ctx: TenantContext = Depends(require("tickets:write")),
    db: AsyncSession = Depends(get_db),
):
    t = await svc.get_ticket(db, ctx, ticket_id)
    n = InternalNote(organization_id=ctx.organization_id, ticket_id=t.id, author_user_id=ctx.user_id, body=body.body)
    db.add(n)
    db.add(svc.ticket_event(ctx, t, "note_added"))
    await db.flush()
    await db.refresh(n)
    return NoteOut.model_validate(n).model_copy(update={"author_name": ctx.user.full_name})
