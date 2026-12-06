"""The initial tool set (spec section 9). Importing this module registers every tool."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.models import (
    CommerceRequest,
    Conversation,
    Customer,
    InternalNote,
    Message,
    Product,
    Subscription,
    Ticket,
)
from app.models.enums import (
    CommerceRequestKind,
    CommerceRequestStatus,
    ConversationStatus,
    HandlingMode,
    MessageSender,
    Priority,
    TicketStatus,
)
from app.services import realtime
from app.services import tickets as ticket_svc
from app.tools.commerce import get_adapter
from app.tools.commerce.base import OrderInfo
from app.tools.policy import auto_refund_allowed, refund_eligibility, return_eligibility, return_window_for
from app.tools.registry import PolicyDecision, ToolContext, ToolSpec, register

READ, WRITE = "tools:execute_read", "tools:execute_write"


@dataclass
class _Ctx:  # minimal stand-in for TenantContext when tools reuse ticket services
    organization_id: uuid.UUID
    user_id: uuid.UUID | None


def _actor(ctx: ToolContext) -> str:
    return "user" if ctx.actor == "user" else ctx.actor


async def _customer(ctx: ToolContext, customer_id: uuid.UUID | None = None) -> Customer:
    cid = customer_id or ctx.customer_id
    if cid is None:
        raise ValueError("customer_id is required")
    if ctx.customer_id and cid != ctx.customer_id:
        raise ValueError("tool is scoped to a different customer")
    c = await ctx.db.scalar(select(Customer).where(Customer.id == cid, Customer.organization_id == ctx.organization_id))
    if c is None:
        raise ValueError("customer not found")
    return c


async def _order(ctx: ToolContext, order_number: str) -> OrderInfo:
    adapter = await get_adapter(ctx.db, ctx.organization_id)
    order = await adapter.get_order(order_number)
    if order is None:
        raise ValueError(f"order {order_number} not found")
    if ctx.customer_id:
        c = await _customer(ctx)
        if order.customer_ref not in (str(c.id), c.external_id):
            raise ValueError("order belongs to a different customer")
    return order


def _order_dict(o: OrderInfo) -> dict:
    return {
        "order_number": o.order_number,
        "status": o.status,
        "total_amount": str(o.total_amount),
        "refunded_amount": str(o.refunded_amount),
        "currency": o.currency,
        "placed_at": o.placed_at.isoformat(),
        "shipped_at": o.shipped_at.isoformat() if o.shipped_at else None,
        "estimated_delivery_at": o.estimated_delivery_at.isoformat() if o.estimated_delivery_at else None,
        "delivered_at": o.delivered_at.isoformat() if o.delivered_at else None,
        "carrier": o.carrier,
        "tracking_number": o.tracking_number,
        "items": [
            {"name": li.get("name"), "sku": li.get("sku"), "quantity": li.get("quantity")} for li in o.line_items
        ],
    }


async def _window(ctx: ToolContext, order: OrderInfo) -> int:
    skus = [li.get("sku") for li in order.line_items if li.get("sku")]
    rows = (
        (
            await ctx.db.execute(
                select(Product.sku, Product.return_window_days).where(
                    Product.organization_id == ctx.organization_id, Product.sku.in_(skus)
                )
            )
        ).all()
        if skus
        else []
    )
    return return_window_for(order, dict(rows))


# ------------------------------------------------------------------------------------------- args
class CustomerArgs(BaseModel):
    customer_id: uuid.UUID | None = None


class OrderArgs(BaseModel):
    order_number: str = Field(pattern=r"^[A-Za-z0-9-]{3,40}$")


RefundReason = Literal[
    "refund",
    "damaged_product",
    "incorrect_product",
    "missing_delivery",
    "delayed_delivery",
    "duplicate_payment",
    "return",
    "other",
]


class EligibilityArgs(OrderArgs):
    reason: RefundReason = "refund"


class RefundArgs(OrderArgs):
    reason: RefundReason
    amount: Decimal | None = Field(default=None, gt=0, description="Defaults to the eligible maximum")
    note: str | None = Field(default=None, max_length=1000)


class ReturnArgs(OrderArgs):
    reason: str = Field(min_length=2, max_length=500)
    items: list[str] = Field(default_factory=list, description="SKUs; empty = all items")


class ReturnStatusArgs(BaseModel):
    order_number: str | None = Field(default=None, pattern=r"^[A-Za-z0-9-]{3,40}$")
    external_ref: str | None = Field(default=None, max_length=120)


class TicketCreateArgs(BaseModel):
    subject: str = Field(min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=5000)
    category: str | None = Field(default=None, max_length=60)
    priority: Priority = Priority.NORMAL
    customer_id: uuid.UUID | None = None


class TicketRefArgs(BaseModel):
    ticket_id: uuid.UUID


class TicketUpdateArgs(TicketRefArgs):
    status: TicketStatus | None = None
    priority: Priority | None = None
    category: str | None = Field(default=None, max_length=60)


class AssignArgs(TicketRefArgs):
    agent_user_id: uuid.UUID | None


class NoteArgs(BaseModel):
    body: str = Field(min_length=1, max_length=5000)
    ticket_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None


class MessageArgs(BaseModel):
    conversation_id: uuid.UUID
    text: str = Field(min_length=1, max_length=5000)


class EscalateArgs(BaseModel):
    conversation_id: uuid.UUID
    reason: str = Field(min_length=3, max_length=2000)


class InfoRequestArgs(MessageArgs):
    field: Literal["order_id", "subscription_id", "transaction_id", "email", "photo", "other"]


# ------------------------------------------------------------------------------------------- customer
async def get_customer_profile(ctx: ToolContext, a: CustomerArgs) -> dict:
    c = await _customer(ctx, a.customer_id)
    return {
        "customer_id": str(c.id),
        "name": c.name,
        "email": c.email,
        "phone": c.phone,
        "status": c.status.value,
        "tags": c.tags,
        "preferred_language": c.preferred_language,
        "registered_at": c.registered_at.isoformat() if c.registered_at else None,
    }


async def get_customer_orders(ctx: ToolContext, a: CustomerArgs) -> dict:
    from app.models import Order

    c = await _customer(ctx, a.customer_id)
    rows = await ctx.db.scalars(
        select(Order)
        .where(Order.organization_id == ctx.organization_id, Order.customer_id == c.id)
        .order_by(Order.placed_at.desc())
        .limit(20)
    )
    return {
        "orders": [
            {
                "order_number": o.order_number,
                "status": o.status.value,
                "total_amount": str(o.total_amount),
                "placed_at": o.placed_at.isoformat(),
            }
            for o in rows
        ]
    }


async def get_customer_subscription(ctx: ToolContext, a: CustomerArgs) -> dict:
    c = await _customer(ctx, a.customer_id)
    rows = await ctx.db.scalars(
        select(Subscription).where(
            Subscription.organization_id == ctx.organization_id, Subscription.customer_id == c.id
        )
    )
    return {
        "subscriptions": [
            {
                "subscription_number": s.subscription_number,
                "plan": s.plan_name,
                "status": s.status.value,
                "amount": str(s.amount),
                "interval": s.billing_interval,
                "current_period_end": s.current_period_end.isoformat() if s.current_period_end else None,
            }
            for s in rows
        ]
    }


async def get_customer_ticket_history(ctx: ToolContext, a: CustomerArgs) -> dict:
    c = await _customer(ctx, a.customer_id)
    rows = await ctx.db.scalars(
        select(Ticket)
        .where(Ticket.organization_id == ctx.organization_id, Ticket.customer_id == c.id)
        .order_by(Ticket.created_at.desc())
        .limit(20)
    )
    return {
        "tickets": [
            {
                "number": t.number,
                "subject": t.subject,
                "status": t.status.value,
                "category": t.category,
                "created_at": t.created_at.isoformat(),
            }
            for t in rows
        ]
    }


# ------------------------------------------------------------------------------------------- orders
async def get_order_status(ctx: ToolContext, a: OrderArgs) -> dict:
    o = await _order(ctx, a.order_number)
    return {
        "order_number": o.order_number,
        "status": o.status,
        "estimated_delivery_at": o.estimated_delivery_at.isoformat() if o.estimated_delivery_at else None,
        "delivered_at": o.delivered_at.isoformat() if o.delivered_at else None,
    }


async def get_order_details(ctx: ToolContext, a: OrderArgs) -> dict:
    o = await _order(ctx, a.order_number)
    d = _order_dict(o)
    d["payment_count"] = len(o.payment_transaction_ids)
    return d


async def get_tracking_information(ctx: ToolContext, a: OrderArgs) -> dict:
    await _order(ctx, a.order_number)  # scope check
    t = await (await get_adapter(ctx.db, ctx.organization_id)).get_tracking(a.order_number)
    return {
        "order_number": t.order_number,
        "carrier": t.carrier,
        "tracking_number": t.tracking_number,
        "status": t.status,
        "estimated_delivery_at": t.estimated_delivery_at.isoformat() if t.estimated_delivery_at else None,
        "delivered_at": t.delivered_at.isoformat() if t.delivered_at else None,
        "events": t.events[-6:],
    }


async def check_delivery_status(ctx: ToolContext, a: OrderArgs) -> dict:
    o = await _order(ctx, a.order_number)
    now = datetime.now(UTC)
    late_days = (now - o.estimated_delivery_at).days if o.estimated_delivery_at and not o.delivered_at else 0
    return {
        "order_number": o.order_number,
        "status": o.status,
        "delivered": o.delivered_at is not None,
        "late": late_days > 0,
        "days_late": max(0, late_days),
        "lost": o.status == "lost",
    }


# ------------------------------------------------------------------------------------------- refunds & returns
async def check_refund_eligibility(ctx: ToolContext, a: EligibilityArgs) -> dict:
    o = await _order(ctx, a.order_number)
    e = refund_eligibility(o, a.reason, return_window_days=await _window(ctx, o))
    return {"order_number": o.order_number, **e.as_dict()}


async def _refund_policy(ctx: ToolContext, a: RefundArgs) -> PolicyDecision:
    o = await _order(ctx, a.order_number)
    e = refund_eligibility(o, a.reason, return_window_days=await _window(ctx, o))
    if not e.eligible:
        return PolicyDecision(False, block=f"Not eligible: {e.explanation}")
    amount = a.amount or e.max_amount
    if amount > e.max_amount:
        return PolicyDecision(False, block=f"Requested {amount} exceeds the refundable {e.max_amount} {e.currency}")
    auto = auto_refund_allowed(ctx.org_settings.get("ai", {}), amount, e.rule) and ctx.actor in ("ai", "automation")
    risk = "high" if amount >= 200 else "medium"
    return PolicyDecision(
        needs_approval=not auto,
        risk=risk,
        summary=f"Refund {amount} {e.currency} on {o.order_number} ({e.rule.replace('_', ' ')})",
        evidence={
            "eligibility": e.as_dict(),
            "order": _order_dict(o),
            "amount": str(amount),
            "reason": a.reason,
            "note": a.note,
        },
        permission="approvals:decide_financial",
    )


async def create_refund_request(ctx: ToolContext, a: RefundArgs) -> dict:
    """Executes only after approval (or the opt-in auto-refund policy)."""
    from app.models import Order

    o = await _order(ctx, a.order_number)
    e = refund_eligibility(o, a.reason, return_window_days=await _window(ctx, o))  # re-check at execution time
    if not e.eligible:
        raise ValueError(f"no longer eligible: {e.explanation}")
    amount = a.amount or e.max_amount
    order_row = await ctx.db.scalar(
        select(Order).where(
            Order.organization_id == ctx.organization_id, func.upper(Order.order_number) == a.order_number.upper()
        )
    )
    adapter = await get_adapter(ctx.db, ctx.organization_id)
    receipt = await adapter.create_refund(o.order_number, amount, a.reason, f"refund:{order_row.id}:{amount}")
    req = CommerceRequest(
        organization_id=ctx.organization_id,
        customer_id=order_row.customer_id,
        order_id=order_row.id,
        conversation_id=ctx.conversation_id,
        kind=CommerceRequestKind.REFUND,
        status=CommerceRequestStatus.COMPLETED if receipt.status == "completed" else CommerceRequestStatus.SUBMITTED,
        amount=amount,
        currency=e.currency,
        reason=a.reason,
        eligibility=e.as_dict(),
        external_ref=receipt.external_ref,
        requested_by=ctx.actor,
    )
    ctx.db.add(req)
    await ctx.db.flush()
    return {
        "refund_request_id": str(req.id),
        "order_number": o.order_number,
        "amount": str(amount),
        "currency": e.currency,
        "status": req.status.value,
        "external_ref": receipt.external_ref,
    }


async def _return_policy(ctx: ToolContext, a: ReturnArgs) -> PolicyDecision:
    o = await _order(ctx, a.order_number)
    e = return_eligibility(o, return_window_days=await _window(ctx, o))
    if not e.eligible:
        return PolicyDecision(False, block=f"Not eligible: {e.explanation}")
    return PolicyDecision(False, risk="low", summary=f"Start a return for {o.order_number}")


async def initiate_return_request(ctx: ToolContext, a: ReturnArgs) -> dict:
    from app.models import Order

    o = await _order(ctx, a.order_number)
    order_row = await ctx.db.scalar(
        select(Order).where(
            Order.organization_id == ctx.organization_id, func.upper(Order.order_number) == a.order_number.upper()
        )
    )
    items = [li for li in o.line_items if not a.items or li.get("sku") in a.items]
    adapter = await get_adapter(ctx.db, ctx.organization_id)
    receipt = await adapter.create_return(o.order_number, items, a.reason, f"return:{order_row.id}")
    req = CommerceRequest(
        organization_id=ctx.organization_id,
        customer_id=order_row.customer_id,
        order_id=order_row.id,
        conversation_id=ctx.conversation_id,
        kind=CommerceRequestKind.RETURN,
        status=CommerceRequestStatus.SUBMITTED,
        reason=a.reason,
        items=items,
        external_ref=receipt.external_ref,
        requested_by=ctx.actor,
    )
    ctx.db.add(req)
    await ctx.db.flush()
    return {
        "return_request_id": str(req.id),
        "order_number": o.order_number,
        "external_ref": receipt.external_ref,
        "status": "submitted",
        "items": [i.get("name") for i in items],
    }


async def check_return_status(ctx: ToolContext, a: ReturnStatusArgs) -> dict:
    from app.models import Order

    q = select(CommerceRequest).where(
        CommerceRequest.organization_id == ctx.organization_id, CommerceRequest.kind == CommerceRequestKind.RETURN
    )
    if a.external_ref:
        q = q.where(CommerceRequest.external_ref == a.external_ref)
    elif a.order_number:
        await _order(ctx, a.order_number)
        q = q.join(Order, Order.id == CommerceRequest.order_id).where(
            func.upper(Order.order_number) == a.order_number.upper()
        )
    else:
        raise ValueError("order_number or external_ref is required")
    if ctx.customer_id:
        q = q.where(CommerceRequest.customer_id == ctx.customer_id)
    req = await ctx.db.scalar(q.order_by(CommerceRequest.created_at.desc()).limit(1))
    if req is None:
        return {"found": False}
    remote = (
        await (await get_adapter(ctx.db, ctx.organization_id)).get_return(req.external_ref)
        if req.external_ref
        else None
    )
    return {
        "found": True,
        "external_ref": req.external_ref,
        "status": (remote or {}).get("status", req.status.value),
        "created_at": req.created_at.isoformat(),
    }


# ------------------------------------------------------------------------------------------- support
async def _ticket(ctx: ToolContext, ticket_id: uuid.UUID) -> Ticket:
    t = await ctx.db.scalar(select(Ticket).where(Ticket.id == ticket_id, Ticket.organization_id == ctx.organization_id))
    if t is None or (ctx.customer_id and t.customer_id != ctx.customer_id):
        raise ValueError("ticket not found")
    return t


async def create_ticket(ctx: ToolContext, a: TicketCreateArgs) -> dict:
    c = await _customer(ctx, a.customer_id)
    t = await ticket_svc.create_ticket(
        ctx.db,
        _Ctx(ctx.organization_id, ctx.user_id),
        customer_id=c.id,
        subject=a.subject,
        description=a.description,
        category=a.category,
        priority=a.priority,
        conversation_id=ctx.conversation_id,
        actor_type=_actor(ctx),
    )
    return {"ticket_id": str(t.id), "number": t.number, "status": t.status.value}


async def update_ticket(ctx: ToolContext, a: TicketUpdateArgs) -> dict:
    t = await _ticket(ctx, a.ticket_id)
    c = _Ctx(ctx.organization_id, ctx.user_id)
    if a.priority:
        await ticket_svc.set_priority(ctx.db, c, t, a.priority)
    if a.status:
        await ticket_svc.change_status(ctx.db, c, t, a.status)
    if a.category:
        t.category = a.category
    return {"ticket_id": str(t.id), "status": t.status.value, "priority": t.priority.value}


async def assign_ticket(ctx: ToolContext, a: AssignArgs) -> dict:
    t = await _ticket(ctx, a.ticket_id)
    await ticket_svc.assign(ctx.db, _Ctx(ctx.organization_id, ctx.user_id), t, a.agent_user_id)
    return {"ticket_id": str(t.id), "assigned_agent_id": str(a.agent_user_id) if a.agent_user_id else None}


async def resolve_ticket(ctx: ToolContext, a: TicketRefArgs) -> dict:
    t = await _ticket(ctx, a.ticket_id)
    await ticket_svc.change_status(ctx.db, _Ctx(ctx.organization_id, ctx.user_id), t, TicketStatus.RESOLVED)
    return {"ticket_id": str(t.id), "status": t.status.value}


async def reopen_ticket(ctx: ToolContext, a: TicketRefArgs) -> dict:
    t = await _ticket(ctx, a.ticket_id)
    await ticket_svc.change_status(ctx.db, _Ctx(ctx.organization_id, ctx.user_id), t, TicketStatus.OPEN)
    return {"ticket_id": str(t.id), "status": t.status.value}


async def add_internal_note(ctx: ToolContext, a: NoteArgs) -> dict:
    if not a.ticket_id and not a.conversation_id:
        raise ValueError("ticket_id or conversation_id is required")
    if a.ticket_id:
        await _ticket(ctx, a.ticket_id)
    if a.conversation_id:
        await _conversation(ctx, a.conversation_id)
    n = InternalNote(
        organization_id=ctx.organization_id,
        ticket_id=a.ticket_id,
        conversation_id=a.conversation_id,
        author_user_id=ctx.user_id,
        body=a.body,
        is_ai_drafted=ctx.actor == "ai",
    )
    ctx.db.add(n)
    await ctx.db.flush()
    return {"note_id": str(n.id)}


# ------------------------------------------------------------------------------------------- communication
async def _conversation(ctx: ToolContext, conversation_id: uuid.UUID) -> Conversation:
    c = await ctx.db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id, Conversation.organization_id == ctx.organization_id
        )
    )
    if c is None or (ctx.customer_id and c.customer_id != ctx.customer_id):
        raise ValueError("conversation not found")
    return c


async def send_customer_message(ctx: ToolContext, a: MessageArgs) -> dict:
    c = await _conversation(ctx, a.conversation_id)
    sender = MessageSender.AI if ctx.actor in ("ai", "automation") else MessageSender.AGENT
    m = Message(
        organization_id=ctx.organization_id,
        conversation_id=c.id,
        sender_type=sender,
        sender_user_id=ctx.user_id,
        original_text=a.text,
        language=c.language,
    )
    ctx.db.add(m)
    c.last_message_at = datetime.now(UTC)
    c.first_response_at = c.first_response_at or c.last_message_at
    await ctx.db.flush()
    await realtime.publish(
        ctx.organization_id, "message.created", {"conversation_id": str(c.id), "message_id": str(m.id)}
    )
    return {"message_id": str(m.id)}


async def escalate_to_human(ctx: ToolContext, a: EscalateArgs) -> dict:
    c = await _conversation(ctx, a.conversation_id)
    c.status, c.escalation_reason, c.handling_mode = ConversationStatus.ESCALATED, a.reason, HandlingMode.HUMAN
    await realtime.publish(ctx.organization_id, "conversation.updated", {"id": str(c.id)})
    return {"conversation_id": str(c.id), "status": c.status.value}


async def request_customer_information(ctx: ToolContext, a: InfoRequestArgs) -> dict:
    c = await _conversation(ctx, a.conversation_id)
    out = await send_customer_message(ctx, MessageArgs(conversation_id=a.conversation_id, text=a.text))
    c.pending_question = {
        "kind": "missing_entity",
        "intent": (c.entity_memory or {}).get("last_intents", [None])[0],
        "entity": a.field if a.field in ("order_id", "subscription_id", "transaction_id") else None,
        "candidates": [],
        "asked_at": datetime.now(UTC).isoformat(),
        "attempts": 1,
    }
    c.status = ConversationStatus.WAITING_FOR_CUSTOMER
    return {**out, "awaiting": a.field}


# ------------------------------------------------------------------------------------------- registration
def _r(
    name,
    category,
    description,
    args,
    handler,
    *,
    read_only,
    ai_allowed=True,
    approval="never",
    policy=None,
    scoped=(),
    permission=None,
):
    register(
        ToolSpec(
            name=name,
            category=category,
            description=description,
            args=args,
            handler=handler,
            read_only=read_only,
            permission=permission or (READ if read_only else WRITE),
            ai_allowed=ai_allowed,
            approval=approval,
            policy=policy,
            scoped_fields=scoped,
        )
    )


_r(
    "get_customer_profile",
    "customer",
    "Customer contact details and status",
    CustomerArgs,
    get_customer_profile,
    read_only=True,
)
_r("get_customer_orders", "customer", "The customer's recent orders", CustomerArgs, get_customer_orders, read_only=True)
_r(
    "get_customer_subscription",
    "customer",
    "The customer's subscriptions",
    CustomerArgs,
    get_customer_subscription,
    read_only=True,
)
_r(
    "get_customer_ticket_history",
    "customer",
    "Previous tickets for the customer",
    CustomerArgs,
    get_customer_ticket_history,
    read_only=True,
)
_r(
    "get_order_status",
    "orders",
    "Current status and delivery dates",
    OrderArgs,
    get_order_status,
    read_only=True,
    scoped=("order_number",),
)
_r(
    "get_tracking_information",
    "orders",
    "Carrier, tracking number and recent tracking events",
    OrderArgs,
    get_tracking_information,
    read_only=True,
    scoped=("order_number",),
)
_r(
    "check_delivery_status",
    "orders",
    "Delivered / late / lost assessment",
    OrderArgs,
    check_delivery_status,
    read_only=True,
    scoped=("order_number",),
)
_r(
    "get_order_details",
    "orders",
    "Items, amounts, payments and shipping details",
    OrderArgs,
    get_order_details,
    read_only=True,
    scoped=("order_number",),
)
_r("create_ticket", "support", "Open a ticket for the customer", TicketCreateArgs, create_ticket, read_only=False)
_r(
    "update_ticket",
    "support",
    "Change status, priority or category",
    TicketUpdateArgs,
    update_ticket,
    read_only=False,
    ai_allowed=False,
)
_r(
    "assign_ticket",
    "support",
    "Assign or unassign a ticket",
    AssignArgs,
    assign_ticket,
    read_only=False,
    ai_allowed=False,
)
_r(
    "add_internal_note",
    "support",
    "Add an internal note (never visible to the customer)",
    NoteArgs,
    add_internal_note,
    read_only=False,
)
_r(
    "resolve_ticket",
    "support",
    "Mark a ticket resolved",
    TicketRefArgs,
    resolve_ticket,
    read_only=False,
    ai_allowed=False,
)
_r(
    "reopen_ticket",
    "support",
    "Reopen a resolved or closed ticket",
    TicketRefArgs,
    reopen_ticket,
    read_only=False,
    ai_allowed=False,
)
_r(
    "check_refund_eligibility",
    "refunds",
    "Deterministic refund eligibility for an order",
    EligibilityArgs,
    check_refund_eligibility,
    read_only=True,
    scoped=("order_number",),
)
_r(
    "create_refund_request",
    "refunds",
    "Refund an order (requires approval unless the auto-refund policy applies)",
    RefundArgs,
    create_refund_request,
    read_only=False,
    approval="policy",
    policy=_refund_policy,
    scoped=("order_number",),
)
_r(
    "initiate_return_request",
    "refunds",
    "Start a return for an eligible delivered order",
    ReturnArgs,
    initiate_return_request,
    read_only=False,
    policy=_return_policy,
    scoped=("order_number",),
)
_r(
    "check_return_status",
    "refunds",
    "Status of a return request",
    ReturnStatusArgs,
    check_return_status,
    read_only=True,
    scoped=("order_number",),
)
_r(
    "send_customer_message",
    "communication",
    "Send a message to the customer",
    MessageArgs,
    send_customer_message,
    read_only=False,
    ai_allowed=False,
)
_r(
    "escalate_to_human",
    "communication",
    "Hand the conversation to a human agent",
    EscalateArgs,
    escalate_to_human,
    read_only=False,
)
_r(
    "request_customer_information",
    "communication",
    "Ask the customer for a specific detail",
    InfoRequestArgs,
    request_customer_information,
    read_only=False,
    ai_allowed=False,
)
