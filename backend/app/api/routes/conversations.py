import uuid
from datetime import UTC, date, datetime, time, timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import TenantContext, require
from app.core.errors import bad_request, forbidden, not_found
from app.db.session import get_db
from app.integrations.email_delivery import maybe_deliver
from app.models import Conversation, Customer, InternalNote, Message, Ticket, User
from app.models.enums import (
    AIHandlingStatus,
    Channel,
    ConversationStatus,
    HandlingMode,
    MessageSender,
    Priority,
    Sentiment,
    TicketStatus,
)
from app.schemas.common import Page
from app.schemas.support import (
    ConversationDetail,
    ConversationOut,
    ConversationUpdateIn,
    CustomerMessageIn,
    EditMessageIn,
    EscalateIn,
    InboxFolder,
    MessageOut,
    NoteIn,
    NoteOut,
    SendMessageIn,
    TypingIn,
)
from app.services import realtime
from app.services import tickets as ticket_svc
from app.services.ai_dispatch import schedule_ai
from app.services.audit import record_audit
from app.services.serialize import agent_map, customer_map

router = APIRouter(prefix="/conversations", tags=["conversations"])

OPEN_STATES = [
    ConversationStatus.OPEN,
    ConversationStatus.WAITING_FOR_AGENT,
    ConversationStatus.WAITING_FOR_CUSTOMER,
    ConversationStatus.ESCALATED,
]
EDIT_WINDOW = timedelta(minutes=15)


def _folder_filter(folder: InboxFolder, ctx: TenantContext):
    return {
        "all": Conversation.status != ConversationStatus.ARCHIVED,
        "unassigned": and_(Conversation.assigned_agent_id.is_(None), Conversation.status.in_(OPEN_STATES)),
        "mine": and_(Conversation.assigned_agent_id == ctx.user_id, Conversation.status.in_(OPEN_STATES)),
        "ai": and_(Conversation.handling_mode == HandlingMode.AI, Conversation.status != ConversationStatus.ARCHIVED),
        "waiting_customer": Conversation.status == ConversationStatus.WAITING_FOR_CUSTOMER,
        "waiting_agent": Conversation.status == ConversationStatus.WAITING_FOR_AGENT,
        "escalated": Conversation.status == ConversationStatus.ESCALATED,
        "resolved": Conversation.status == ConversationStatus.RESOLVED,
        "archived": Conversation.status == ConversationStatus.ARCHIVED,
    }[folder]


async def _serialize(db: AsyncSession, ctx: TenantContext, convs: list[Conversation]) -> list[ConversationOut]:
    if not convs:
        return []
    ids = [c.id for c in convs]
    customers = await customer_map(db, ctx.organization_id, (c.customer_id for c in convs))
    agents = await agent_map(db, (c.assigned_agent_id for c in convs))
    latest = (
        select(
            Message.conversation_id,
            Message.original_text,
            Message.sender_type,
            func.row_number()
            .over(partition_by=Message.conversation_id, order_by=Message.created_at.desc())
            .label("rn"),
        )
        .where(Message.organization_id == ctx.organization_id, Message.conversation_id.in_(ids))
        .subquery()
    )
    previews = {
        r[0]: (r[1], r[2])
        for r in (
            await db.execute(
                select(latest.c.conversation_id, latest.c.original_text, latest.c.sender_type).where(latest.c.rn == 1)
            )
        ).all()
    }
    tickets = {
        r[0]: (r[1], r[2])
        for r in (
            await db.execute(
                select(Ticket.conversation_id, Ticket.id, Ticket.number).where(
                    Ticket.organization_id == ctx.organization_id,
                    Ticket.conversation_id.in_(ids),
                    Ticket.merged_into_id.is_(None),
                )
            )
        ).all()
    }
    out = []
    for c in convs:
        prev = previews.get(c.id)
        tk = tickets.get(c.id)
        base = {f: getattr(c, f) for f in ConversationOut.model_fields if hasattr(c, f)}
        out.append(
            ConversationOut.model_validate(
                {
                    **base,
                    "customer": customers[c.customer_id],
                    "assigned_agent": agents.get(c.assigned_agent_id),
                    "last_message_preview": prev[0][:160] if prev else None,
                    "last_message_sender": prev[1] if prev else None,
                    "ticket_id": tk[0] if tk else None,
                    "ticket_number": tk[1] if tk else None,
                }
            )
        )
    return out


class ConversationCreateIn(BaseModel):
    customer_id: uuid.UUID
    subject: str | None = Field(default=None, max_length=300)
    first_message: str = Field(min_length=1, max_length=10000)


@router.get("", response_model=Page[ConversationOut])
async def list_conversations(
    ctx: TenantContext = Depends(require("conversations:read")),
    db: AsyncSession = Depends(get_db),
    folder: InboxFolder = "all",
    q: str | None = Query(default=None, max_length=200),
    status_: list[ConversationStatus] | None = Query(default=None, alias="status"),
    priority: list[Priority] | None = Query(default=None),
    category: list[str] | None = Query(default=None),
    sentiment: list[Sentiment] | None = Query(default=None),
    assigned: str | None = Query(default=None, pattern=r"^(me|unassigned|[0-9a-fA-F-]{36})$"),
    mode: list[HandlingMode] | None = Query(default=None),
    customer_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=1, le=100),
):
    f = [Conversation.organization_id == ctx.organization_id, _folder_filter(folder, ctx)]
    if q:
        like = f"%{q.strip()}%"
        f.append(
            or_(
                Conversation.subject.ilike(like),
                Conversation.customer_id.in_(
                    select(Customer.id).where(
                        Customer.organization_id == ctx.organization_id,
                        or_(Customer.name.ilike(like), Customer.email.ilike(like)),
                    )
                ),
                Conversation.id.in_(
                    select(Message.conversation_id).where(
                        Message.organization_id == ctx.organization_id, Message.original_text.ilike(like)
                    )
                ),
            )
        )
    if status_:
        f.append(Conversation.status.in_(status_))
    if priority:
        f.append(Conversation.priority.in_(priority))
    if category:
        f.append(Conversation.category.in_(category))
    if sentiment:
        f.append(Conversation.sentiment.in_(sentiment))
    if assigned == "me":
        f.append(Conversation.assigned_agent_id == ctx.user_id)
    elif assigned == "unassigned":
        f.append(Conversation.assigned_agent_id.is_(None))
    elif assigned:
        f.append(Conversation.assigned_agent_id == uuid.UUID(assigned))
    if mode:
        f.append(Conversation.handling_mode.in_(mode))
    if customer_id:
        f.append(Conversation.customer_id == customer_id)
    if date_from:
        f.append(Conversation.last_message_at >= datetime.combine(date_from, time.min, tzinfo=UTC))
    if date_to:
        f.append(Conversation.last_message_at <= datetime.combine(date_to, time.max, tzinfo=UTC))
    total = await db.scalar(select(func.count()).select_from(Conversation).where(*f))
    convs = list(
        await db.scalars(
            select(Conversation)
            .where(*f)
            .order_by(Conversation.last_message_at.desc().nullslast(), Conversation.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    return Page(items=await _serialize(db, ctx, convs), total=total or 0, page=page, page_size=page_size)


@router.get("/counts", response_model=dict[str, int])
async def folder_counts(
    ctx: TenantContext = Depends(require("conversations:read")), db: AsyncSession = Depends(get_db)
):
    folders = [
        "all",
        "unassigned",
        "mine",
        "ai",
        "waiting_customer",
        "waiting_agent",
        "escalated",
        "resolved",
        "archived",
    ]
    out = {}
    for fo in folders:
        out[fo] = (
            await db.scalar(
                select(func.count())
                .select_from(Conversation)
                .where(Conversation.organization_id == ctx.organization_id, _folder_filter(fo, ctx))
            )
            or 0
        )
    return out


@router.post("", response_model=ConversationOut, status_code=status.HTTP_201_CREATED)
async def start_conversation(
    body: ConversationCreateIn,
    ctx: TenantContext = Depends(require("conversations:reply")),
    db: AsyncSession = Depends(get_db),
):
    """Agent-initiated (outbound) conversation from the dashboard."""
    await ticket_svc.ensure_customer(db, ctx, body.customer_id)
    now = datetime.now(UTC)
    c = Conversation(
        organization_id=ctx.organization_id,
        customer_id=body.customer_id,
        channel=Channel.DASHBOARD,
        status=ConversationStatus.WAITING_FOR_CUSTOMER,
        handling_mode=HandlingMode.HUMAN,
        assigned_agent_id=ctx.user_id,
        subject=body.subject,
        last_message_at=now,
        first_response_at=now,
    )
    db.add(c)
    await db.flush()
    db.add(
        Message(
            organization_id=ctx.organization_id,
            conversation_id=c.id,
            sender_type=MessageSender.AGENT,
            sender_user_id=ctx.user_id,
            original_text=body.first_message,
        )
    )
    await db.flush()
    await realtime.publish(ctx.organization_id, "conversation.created", {"id": str(c.id)})
    return (await _serialize(db, ctx, [c]))[0]


async def _conv(db: AsyncSession, ctx: TenantContext, conv_id: uuid.UUID, lock: bool = False) -> Conversation:
    q = select(Conversation).where(Conversation.id == conv_id, Conversation.organization_id == ctx.organization_id)
    c = await db.scalar(q.with_for_update() if lock else q)
    if c is None:
        raise not_found("Conversation")
    return c


async def _messages(db: AsyncSession, ctx: TenantContext, conv_id: uuid.UUID) -> list[MessageOut]:
    rows = (
        await db.execute(
            select(Message, User.full_name)
            .outerjoin(User, User.id == Message.sender_user_id)
            .where(Message.organization_id == ctx.organization_id, Message.conversation_id == conv_id)
            .order_by(Message.created_at, Message.id)
        )
    ).all()
    return [MessageOut.model_validate(m).model_copy(update={"sender_name": n}) for m, n in rows]


@router.get("/{conv_id}", response_model=ConversationDetail)
async def get_conversation(
    conv_id: uuid.UUID, ctx: TenantContext = Depends(require("conversations:read")), db: AsyncSession = Depends(get_db)
):
    c = await _conv(db, ctx, conv_id)
    base = (await _serialize(db, ctx, [c]))[0]
    notes = (
        await db.execute(
            select(InternalNote, User.full_name)
            .outerjoin(User, User.id == InternalNote.author_user_id)
            .where(InternalNote.organization_id == ctx.organization_id, InternalNote.conversation_id == conv_id)
            .order_by(InternalNote.created_at)
        )
    ).all()
    return ConversationDetail(
        **base.model_dump(),
        messages=await _messages(db, ctx, conv_id),
        notes=[NoteOut.model_validate(n).model_copy(update={"author_name": a}) for n, a in notes],
    )


@router.post("/{conv_id}/messages", response_model=MessageOut, status_code=status.HTTP_201_CREATED)
async def send_agent_message(
    conv_id: uuid.UUID,
    body: SendMessageIn,
    ctx: TenantContext = Depends(require("conversations:reply")),
    db: AsyncSession = Depends(get_db),
):
    c = await _conv(db, ctx, conv_id, lock=True)
    if c.status == ConversationStatus.ARCHIVED:
        raise bad_request("conversation_archived", "Unarchive the conversation before replying")
    if body.client_message_id:
        dup = await db.scalar(
            select(Message).where(
                Message.organization_id == ctx.organization_id,
                Message.conversation_id == c.id,
                Message.client_message_id == body.client_message_id,
            )
        )
        if dup:
            return MessageOut.model_validate(dup).model_copy(update={"sender_name": ctx.user.full_name})
    now = datetime.now(UTC)
    if c.handling_mode == HandlingMode.AI:
        # A human replying in AI mode is a takeover.
        c.handling_mode = HandlingMode.HUMAN
        await record_audit(
            db,
            organization_id=ctx.organization_id,
            actor_type="user",
            actor_user_id=ctx.user_id,
            action="conversation.human_takeover",
            entity_type="conversation",
            entity_id=c.id,
            conversation_id=c.id,
        )
        await db.execute(
            Ticket.__table__.update()
            .where(Ticket.conversation_id == c.id, Ticket.organization_id == ctx.organization_id)
            .values(ai_handling_status=AIHandlingStatus.HUMAN_TAKEOVER)
        )
    m = Message(
        organization_id=ctx.organization_id,
        conversation_id=c.id,
        sender_type=MessageSender.AGENT,
        sender_user_id=ctx.user_id,
        original_text=body.text,
        client_message_id=body.client_message_id,
        language=c.language,
    )
    db.add(m)
    if c.assigned_agent_id is None:
        c.assigned_agent_id = ctx.user_id
    c.first_response_at = c.first_response_at or now
    c.last_message_at = now
    if c.status in (ConversationStatus.OPEN, ConversationStatus.WAITING_FOR_AGENT, ConversationStatus.RESOLVED):
        c.status = ConversationStatus.WAITING_FOR_CUSTOMER
    await db.execute(
        Ticket.__table__.update()
        .where(
            Ticket.conversation_id == c.id,
            Ticket.organization_id == ctx.organization_id,
            Ticket.first_response_at.is_(None),
        )
        .values(first_response_at=now)
    )
    await db.flush()
    await db.refresh(m)
    out = MessageOut.model_validate(m).model_copy(update={"sender_name": ctx.user.full_name})
    await realtime.publish(
        ctx.organization_id, "message.created", {"conversation_id": str(c.id), "message": out.model_dump(mode="json")}
    )
    maybe_deliver(c.channel, ctx.organization_id, m.id)
    return out


@router.patch("/{conv_id}/messages/{message_id}", response_model=MessageOut)
async def edit_message(
    conv_id: uuid.UUID,
    message_id: uuid.UUID,
    body: EditMessageIn,
    ctx: TenantContext = Depends(require("conversations:reply")),
    db: AsyncSession = Depends(get_db),
):
    """Agents may correct their own message within 15 minutes. The original text is preserved."""
    m = await db.scalar(
        select(Message).where(
            Message.id == message_id, Message.conversation_id == conv_id, Message.organization_id == ctx.organization_id
        )
    )
    if m is None:
        raise not_found("Message")
    if m.sender_type != MessageSender.AGENT or m.sender_user_id != ctx.user_id:
        raise forbidden("You can only edit your own messages")
    if datetime.now(UTC) - m.created_at > EDIT_WINDOW:
        raise bad_request("edit_window_passed", "Messages can only be edited within 15 minutes")
    m.edited_text = body.text
    m.edited_at = datetime.now(UTC)
    await db.flush()
    out = MessageOut.model_validate(m).model_copy(update={"sender_name": ctx.user.full_name})
    await realtime.publish(
        ctx.organization_id,
        "message.updated",
        {"conversation_id": str(conv_id), "message": out.model_dump(mode="json")},
    )
    return out


@router.post("/{conv_id}/customer-messages", response_model=MessageOut, status_code=status.HTTP_201_CREATED)
async def simulate_customer_message(
    conv_id: uuid.UUID,
    body: CustomerMessageIn,
    background: BackgroundTasks,
    ctx: TenantContext = Depends(require("conversations:reply")),
    db: AsyncSession = Depends(get_db),
):
    """Test channel: post a message as the customer (for demos and QA). Clearly marked in metadata."""
    c = await _conv(db, ctx, conv_id, lock=True)
    now = datetime.now(UTC)
    m = Message(
        organization_id=ctx.organization_id,
        conversation_id=c.id,
        sender_type=MessageSender.CUSTOMER,
        original_text=body.text,
        attachments=[],
        ai_annotations={"test_channel": True, "simulated_by": str(ctx.user_id)},
    )
    db.add(m)
    c.last_message_at = now
    c.unread_count += 1
    if c.status in (ConversationStatus.WAITING_FOR_CUSTOMER, ConversationStatus.OPEN, ConversationStatus.RESOLVED):
        c.status = ConversationStatus.WAITING_FOR_AGENT
    await db.flush()
    await db.refresh(m)
    out = MessageOut.model_validate(m)
    await realtime.publish(
        ctx.organization_id, "message.created", {"conversation_id": str(c.id), "message": out.model_dump(mode="json")}
    )
    from app.automation.engine import dispatch
    from app.sla.engine import customer_replied

    await customer_replied(db, ctx.organization_id, c.id)
    await dispatch(db, ctx.organization_id, "message.received", conversation_id=c.id, message_id=m.id)
    # Inbound customer messages go through the resolution graph (runs after this transaction commits).
    schedule_ai(background, ctx.organization_id, c.id, m.id)
    return out


@router.patch("/{conv_id}", response_model=ConversationOut)
async def update_conversation(
    conv_id: uuid.UUID,
    body: ConversationUpdateIn,
    ctx: TenantContext = Depends(require("conversations:read")),
    db: AsyncSession = Depends(get_db),
):
    c = await _conv(db, ctx, conv_id, lock=True)
    changes: dict = {}
    if body.assigned_agent_id != "unchanged" and body.assigned_agent_id != c.assigned_agent_id:
        ctx.ensure("conversations:assign")
        await ticket_svc.ensure_assignable(db, ctx, body.assigned_agent_id)
        changes["assigned_agent_id"] = [
            str(c.assigned_agent_id) if c.assigned_agent_id else None,
            str(body.assigned_agent_id) if body.assigned_agent_id else None,
        ]
        c.assigned_agent_id = body.assigned_agent_id
    if body.handling_mode and body.handling_mode != c.handling_mode:
        ctx.ensure("conversations:mode")
        changes["handling_mode"] = [c.handling_mode.value, body.handling_mode.value]
        c.handling_mode = body.handling_mode
    if body.status and body.status != c.status:
        ctx.ensure("conversations:reply")
        changes["status"] = [c.status.value, body.status.value]
        if body.status == ConversationStatus.RESOLVED:
            c.resolved_at = datetime.now(UTC)
        elif c.status == ConversationStatus.RESOLVED:
            c.resolved_at = None
        c.status = body.status
    for field in ("priority", "category"):
        val = getattr(body, field)
        if val is not None and val != getattr(c, field):
            ctx.ensure("conversations:reply")
            changes[field] = [str(getattr(c, field)), str(val)]
            setattr(c, field, val)
    if changes:
        await record_audit(
            db,
            organization_id=ctx.organization_id,
            actor_type="user",
            actor_user_id=ctx.user_id,
            action="conversation.updated",
            entity_type="conversation",
            entity_id=c.id,
            conversation_id=c.id,
            data=changes,
        )
        await db.flush()
        await realtime.publish(ctx.organization_id, "conversation.updated", {"id": str(c.id), "changes": changes})
    return (await _serialize(db, ctx, [c]))[0]


@router.post("/{conv_id}/escalate", response_model=ConversationOut)
async def escalate(
    conv_id: uuid.UUID,
    body: EscalateIn,
    ctx: TenantContext = Depends(require("conversations:reply")),
    db: AsyncSession = Depends(get_db),
):
    c = await _conv(db, ctx, conv_id, lock=True)
    if body.assign_to:
        ctx.ensure("conversations:assign")
        await ticket_svc.ensure_assignable(db, ctx, body.assign_to)
        c.assigned_agent_id = body.assign_to
    c.status = ConversationStatus.ESCALATED
    c.escalation_reason = body.reason
    if c.handling_mode == HandlingMode.AI:
        c.handling_mode = HandlingMode.HUMAN
    if c.priority in (Priority.LOW, Priority.NORMAL):
        c.priority = Priority.HIGH
    ticket = await db.scalar(
        select(Ticket).where(
            Ticket.organization_id == ctx.organization_id,
            Ticket.conversation_id == c.id,
            Ticket.merged_into_id.is_(None),
        )
    )
    if ticket is None:
        ticket = await ticket_svc.create_ticket(
            db,
            ctx,
            customer_id=c.customer_id,
            subject=c.subject or "Escalated conversation",
            description=body.reason,
            category=c.category,
            priority=c.priority,
            assigned_agent_id=c.assigned_agent_id,
            conversation_id=c.id,
        )
    if ticket.status != TicketStatus.ESCALATED:
        await ticket_svc.change_status(db, ctx, ticket, TicketStatus.ESCALATED)
    ticket.ai_handling_status = AIHandlingStatus.ESCALATED
    db.add(
        InternalNote(
            organization_id=ctx.organization_id,
            conversation_id=c.id,
            author_user_id=ctx.user_id,
            body=f"Escalated: {body.reason}",
        )
    )
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="conversation.escalated",
        entity_type="conversation",
        entity_id=c.id,
        conversation_id=c.id,
        data={"reason": body.reason, "ticket_id": str(ticket.id)},
    )
    await db.flush()
    from app.automation.engine import dispatch

    await dispatch(db, ctx.organization_id, "conversation.escalated", conversation_id=c.id, ticket_id=ticket.id)
    await realtime.publish(ctx.organization_id, "conversation.updated", {"id": str(c.id)})
    return (await _serialize(db, ctx, [c]))[0]


@router.post("/{conv_id}/notes", response_model=NoteOut, status_code=status.HTTP_201_CREATED)
async def add_conversation_note(
    conv_id: uuid.UUID,
    body: NoteIn,
    ctx: TenantContext = Depends(require("conversations:reply")),
    db: AsyncSession = Depends(get_db),
):
    c = await _conv(db, ctx, conv_id)
    n = InternalNote(
        organization_id=ctx.organization_id, conversation_id=c.id, author_user_id=ctx.user_id, body=body.body
    )
    db.add(n)
    await db.flush()
    await db.refresh(n)
    out = NoteOut.model_validate(n).model_copy(update={"author_name": ctx.user.full_name})
    await realtime.publish(
        ctx.organization_id, "note.created", {"conversation_id": str(c.id), "note": out.model_dump(mode="json")}
    )
    return out


@router.post("/{conv_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def mark_read(
    conv_id: uuid.UUID, ctx: TenantContext = Depends(require("conversations:read")), db: AsyncSession = Depends(get_db)
):
    c = await _conv(db, ctx, conv_id)
    c.unread_count = 0


@router.post("/{conv_id}/typing", status_code=status.HTTP_204_NO_CONTENT)
async def typing(
    conv_id: uuid.UUID,
    body: TypingIn,
    ctx: TenantContext = Depends(require("conversations:reply")),
    db: AsyncSession = Depends(get_db),
):
    await _conv(db, ctx, conv_id)
    await realtime.publish(
        ctx.organization_id,
        "typing",
        {
            "conversation_id": str(conv_id),
            "sender_type": "agent",
            "user_id": str(ctx.user_id),
            "name": ctx.user.full_name,
            "is_typing": body.is_typing,
        },
    )


@router.get("/{conv_id}/attachments/{att_id}")
async def download_attachment(
    conv_id: uuid.UUID,
    att_id: str,
    ctx: TenantContext = Depends(require("conversations:read")),
    db: AsyncSession = Depends(get_db),
):
    """Serve a visitor upload to an agent. Only files referenced by a message in this workspace's conversation."""
    from fastapi.responses import FileResponse

    from app.widget.service import attachment_path

    c = await _conv(db, ctx, conv_id)
    rows = await db.scalars(
        select(Message.attachments).where(
            Message.conversation_id == c.id, Message.organization_id == ctx.organization_id
        )
    )
    meta = next((a for atts in rows for a in (atts or []) if a.get("id") == att_id), None)
    path = attachment_path(ctx.organization_id, att_id)
    if meta is None or not path.is_file():
        raise not_found("Attachment")
    inline = str(meta.get("mime", "")).startswith("image/")
    return FileResponse(
        path,
        media_type=meta.get("mime") or "application/octet-stream",
        filename=meta.get("name") or att_id,
        content_disposition_type="inline" if inline else "attachment",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )
