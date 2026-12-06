import uuid
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import Select, any_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import TenantContext, require
from app.core.errors import conflict, not_found
from app.db.session import get_db
from app.models import Conversation, Customer, InternalNote, Order, Subscription, Ticket, User
from app.models.enums import CustomerStatus, TicketStatus
from app.schemas.common import Page
from app.schemas.support import (
    ActivityItem,
    CustomerCreateIn,
    CustomerOut,
    CustomerUpdateIn,
    NoteIn,
    NoteOut,
    OrderOut,
    SubscriptionOut,
)
from app.services.audit import record_audit

router = APIRouter(prefix="/customers", tags=["customers"])

SORTS = {
    "name": Customer.name.asc(),
    "-created_at": Customer.created_at.desc(),
    "created_at": Customer.created_at.asc(),
    "-last_interaction_at": Customer.last_interaction_at.desc().nullslast(),
}


def _stats_query(org_id: uuid.UUID) -> Select:
    open_t = (
        select(func.count())
        .where(Ticket.customer_id == Customer.id, Ticket.status.notin_([TicketStatus.RESOLVED, TicketStatus.CLOSED]))
        .correlate(Customer)
        .scalar_subquery()
    )
    total_t = select(func.count()).where(Ticket.customer_id == Customer.id).correlate(Customer).scalar_subquery()
    orders = select(func.count()).where(Order.customer_id == Customer.id).correlate(Customer).scalar_subquery()
    ltv = (
        select(func.coalesce(func.sum(Order.total_amount - Order.refunded_amount), 0))
        .where(Order.customer_id == Customer.id)
        .correlate(Customer)
        .scalar_subquery()
    )
    return select(Customer, open_t, total_t, orders, ltv).where(Customer.organization_id == org_id)


def _out(row) -> CustomerOut:
    c, open_t, total_t, orders, ltv = row
    out = CustomerOut.model_validate(c)
    out.open_tickets, out.total_tickets, out.total_orders = open_t, total_t, orders
    out.lifetime_value = Decimal(ltv)
    return out


@router.get("", response_model=Page[CustomerOut])
async def list_customers(
    ctx: TenantContext = Depends(require("customers:read")),
    db: AsyncSession = Depends(get_db),
    q: str | None = Query(default=None, max_length=200),
    status_: CustomerStatus | None = Query(default=None, alias="status"),
    tag: str | None = None,
    sort: Literal["name", "-created_at", "created_at", "-last_interaction_at"] = "-last_interaction_at",
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
):
    base = _stats_query(ctx.organization_id)
    filters = []
    if q:
        like = f"%{q.strip()}%"
        filters.append(
            or_(
                Customer.name.ilike(like),
                Customer.email.ilike(like),
                Customer.phone.ilike(like),
                Customer.external_id.ilike(like),
            )
        )
    if status_:
        filters.append(Customer.status == status_)
    if tag:
        filters.append(any_(Customer.tags) == tag)
    base = base.where(*filters)
    total = await db.scalar(
        select(func.count()).select_from(Customer).where(Customer.organization_id == ctx.organization_id, *filters)
    )
    rows = await db.execute(base.order_by(SORTS[sort], Customer.id).offset((page - 1) * page_size).limit(page_size))
    return Page(items=[_out(r) for r in rows.all()], total=total or 0, page=page, page_size=page_size)


@router.post("", response_model=CustomerOut, status_code=status.HTTP_201_CREATED)
async def create_customer(
    body: CustomerCreateIn, ctx: TenantContext = Depends(require("customers:write")), db: AsyncSession = Depends(get_db)
):
    if body.email and await db.scalar(
        select(Customer.id).where(
            Customer.organization_id == ctx.organization_id, func.lower(Customer.email) == body.email.lower()
        )
    ):
        raise conflict("customer_exists", "A customer with this email already exists")
    c = Customer(organization_id=ctx.organization_id, **body.model_dump())
    if c.email:
        c.email = c.email.lower()
    db.add(c)
    await db.flush()
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="customer.created",
        entity_type="customer",
        entity_id=c.id,
    )
    return _out((await db.execute(_stats_query(ctx.organization_id).where(Customer.id == c.id))).one())


async def _customer(db: AsyncSession, ctx: TenantContext, customer_id: uuid.UUID) -> Customer:
    c = await db.scalar(
        select(Customer).where(Customer.id == customer_id, Customer.organization_id == ctx.organization_id)
    )
    if c is None:
        raise not_found("Customer")
    return c


@router.get("/{customer_id}", response_model=CustomerOut)
async def get_customer(
    customer_id: uuid.UUID, ctx: TenantContext = Depends(require("customers:read")), db: AsyncSession = Depends(get_db)
):
    row = (await db.execute(_stats_query(ctx.organization_id).where(Customer.id == customer_id))).first()
    if row is None:
        raise not_found("Customer")
    return _out(row)


@router.patch("/{customer_id}", response_model=CustomerOut)
async def update_customer(
    customer_id: uuid.UUID,
    body: CustomerUpdateIn,
    ctx: TenantContext = Depends(require("customers:write")),
    db: AsyncSession = Depends(get_db),
):
    c = await _customer(db, ctx, customer_id)
    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(c, k, v.lower() if k == "email" and v else v)
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="customer.updated",
        entity_type="customer",
        entity_id=c.id,
        data={"fields": sorted(changes)},
    )
    await db.flush()
    return _out((await db.execute(_stats_query(ctx.organization_id).where(Customer.id == c.id))).one())


@router.get("/{customer_id}/orders", response_model=list[OrderOut])
async def customer_orders(
    customer_id: uuid.UUID, ctx: TenantContext = Depends(require("customers:read")), db: AsyncSession = Depends(get_db)
):
    await _customer(db, ctx, customer_id)
    rows = await db.scalars(
        select(Order)
        .where(Order.organization_id == ctx.organization_id, Order.customer_id == customer_id)
        .order_by(Order.placed_at.desc())
    )
    return list(rows)


@router.get("/{customer_id}/subscriptions", response_model=list[SubscriptionOut])
async def customer_subscriptions(
    customer_id: uuid.UUID, ctx: TenantContext = Depends(require("customers:read")), db: AsyncSession = Depends(get_db)
):
    await _customer(db, ctx, customer_id)
    rows = await db.scalars(
        select(Subscription)
        .where(Subscription.organization_id == ctx.organization_id, Subscription.customer_id == customer_id)
        .order_by(Subscription.started_at.desc())
    )
    return list(rows)


@router.get("/{customer_id}/notes", response_model=list[NoteOut])
async def customer_notes(
    customer_id: uuid.UUID, ctx: TenantContext = Depends(require("customers:read")), db: AsyncSession = Depends(get_db)
):
    await _customer(db, ctx, customer_id)
    rows = await db.execute(
        select(InternalNote, User.full_name)
        .outerjoin(User, User.id == InternalNote.author_user_id)
        .where(InternalNote.organization_id == ctx.organization_id, InternalNote.customer_id == customer_id)
        .order_by(InternalNote.created_at.desc())
    )
    return [NoteOut.model_validate(n).model_copy(update={"author_name": name}) for n, name in rows.all()]


@router.post("/{customer_id}/notes", response_model=NoteOut, status_code=status.HTTP_201_CREATED)
async def add_customer_note(
    customer_id: uuid.UUID,
    body: NoteIn,
    ctx: TenantContext = Depends(require("customers:write")),
    db: AsyncSession = Depends(get_db),
):
    await _customer(db, ctx, customer_id)
    n = InternalNote(
        organization_id=ctx.organization_id, customer_id=customer_id, author_user_id=ctx.user_id, body=body.body
    )
    db.add(n)
    await db.flush()
    await db.refresh(n)
    return NoteOut.model_validate(n).model_copy(update={"author_name": ctx.user.full_name})


@router.get("/{customer_id}/activity", response_model=list[ActivityItem])
async def customer_activity(
    customer_id: uuid.UUID,
    ctx: TenantContext = Depends(require("customers:read")),
    db: AsyncSession = Depends(get_db),
    limit: int = Query(50, ge=1, le=200),
):
    """Unified timeline built from real records: orders, tickets, conversations, subscriptions."""
    c = await _customer(db, ctx, customer_id)
    org = ctx.organization_id
    items: list[ActivityItem] = []
    for o in await db.scalars(select(Order).where(Order.organization_id == org, Order.customer_id == c.id)):
        items.append(ActivityItem(at=o.placed_at, kind="order", title=f"Placed order {o.order_number}", ref_id=o.id))
        if o.delivered_at:
            items.append(
                ActivityItem(at=o.delivered_at, kind="order", title=f"Order {o.order_number} delivered", ref_id=o.id)
            )
    for t in await db.scalars(select(Ticket).where(Ticket.organization_id == org, Ticket.customer_id == c.id)):
        items.append(
            ActivityItem(at=t.created_at, kind="ticket", title=f"Ticket #{t.number} opened: {t.subject}", ref_id=t.id)
        )
        if t.resolved_at:
            items.append(
                ActivityItem(at=t.resolved_at, kind="ticket", title=f"Ticket #{t.number} resolved", ref_id=t.id)
            )
    for cv in await db.scalars(
        select(Conversation).where(Conversation.organization_id == org, Conversation.customer_id == c.id)
    ):
        items.append(
            ActivityItem(
                at=cv.created_at, kind="conversation", title=f"Started a {cv.channel.value} conversation", ref_id=cv.id
            )
        )
    for s in await db.scalars(
        select(Subscription).where(Subscription.organization_id == org, Subscription.customer_id == c.id)
    ):
        items.append(
            ActivityItem(at=s.started_at, kind="subscription", title=f"Subscribed to {s.plan_name}", ref_id=s.id)
        )
        if s.cancelled_at:
            items.append(
                ActivityItem(at=s.cancelled_at, kind="subscription", title=f"Cancelled {s.plan_name}", ref_id=s.id)
            )
    return sorted(items, key=lambda i: i.at, reverse=True)[:limit]
