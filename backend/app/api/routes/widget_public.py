"""Public endpoints used by widget.js on customers' websites. No dashboard auth: origin + session token instead."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, Header, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, EmailStr, Field
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError, bad_request, conflict, forbidden
from app.core.ratelimit import client_ip, enforce_rate_limit
from app.db.session import get_db, get_sessionmaker
from app.models import (
    Conversation,
    Customer,
    InternalNote,
    Message,
    Organization,
    SupportedLanguage,
    Ticket,
    TicketEvent,
    WidgetSession,
)
from app.models.enums import (
    AIHandlingStatus,
    ConversationStatus,
    HandlingMode,
    MessageSender,
    Priority,
    TicketStatus,
)
from app.services import realtime
from app.services.ai_dispatch import schedule_ai
from app.services.audit import record_audit
from app.services.realtime import channel_for
from app.widget import service as w

router = APIRouter(prefix="/widget", tags=["widget"])
HEARTBEAT = 15


class InitIn(BaseModel):
    key: str = Field(min_length=8, max_length=64)
    session_token: str | None = Field(default=None, max_length=200)
    language: str | None = Field(default=None, max_length=10)
    # "hosted": the public support page (/support/<key>) on ResolveAI's own domain. Real chats, unlike the preview.
    surface: Literal["widget", "hosted"] = "widget"


@router.post("/init")
async def init(
    body: InitIn,
    request: Request,
    origin: str | None = Depends(w.page_origin),
    user_agent: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    """Public configuration plus a chat session (resumed when the stored token is still valid)."""
    ip = client_ip(request)
    await enforce_rate_limit(f"widget:init:{w.ip_hash(ip)}", 30, 60)
    org, cfg = await w.workspace_for_key(db, body.key)
    preview = w.check_origin(cfg, origin)
    if body.surface == "hosted":
        if w.normalize_origin(origin) != w.app_origin():
            raise forbidden("The support page only runs on its own address.")
        if not (cfg.enabled_features or {}).get("hosted_page", True):
            raise AppError(403, "hosted_page_disabled", "This support page is turned off.")
        preview = False  # a real customer conversation (still labelled test while test mode is on)
    langs = [
        {"code": lang.code, "name": lang.name, "native_name": lang.native_name, "rtl": lang.is_rtl}
        for lang in await db.scalars(
            select(SupportedLanguage).where(
                SupportedLanguage.organization_id == org.id, SupportedLanguage.is_enabled.is_(True)
            )
        )
    ]
    codes = {lang["code"] for lang in langs}
    language = (body.language or "").split("-")[0].lower() or None
    language = language if language in codes else org.default_language
    session, token = None, None
    if body.session_token:
        try:
            session, _ = await w.load_session(db, body.session_token, origin)
            if session.organization_id != org.id:
                session = None
        except AppError:
            session = None
    if session is None:
        session, token = await w.new_session(
            db, org, origin or "", is_test=preview or cfg.test_mode, language=language, ua=user_agent, ip=ip
        )
    conv = await db.get(Conversation, session.conversation_id) if session.conversation_id else None
    return {
        "session_token": token,  # only returned when a new session was created
        "config": w.public_config(cfg, org, langs),
        "language": session.language or language,
        "test": session.is_test,
        "messages": await w.history(db, session),
        "conversation": w.conversation_state(conv) if conv else None,
    }


class MessageIn(BaseModel):
    text: str = Field(default="", max_length=2000)
    attachment_ids: list[str] = Field(default_factory=list, max_length=5)
    client_message_id: str | None = Field(default=None, max_length=64)


async def _session(request: Request, token: str | None, origin: str | None, db: AsyncSession):
    s, cfg = await w.load_session(db, token, origin)
    return s, cfg


@router.post("/messages", status_code=201)
async def send_message(
    body: MessageIn,
    request: Request,
    background: BackgroundTasks,
    x_widget_session: str | None = Header(default=None, alias="X-Widget-Session"),
    origin: str | None = Depends(w.page_origin),
    db: AsyncSession = Depends(get_db),
):
    s, cfg = await _session(request, x_widget_session, origin, db)
    text = body.text.strip()
    if not text and not body.attachment_ids:
        raise bad_request("empty_message", "Write a message or attach a file")
    await enforce_rate_limit(f"widget:msg:{s.id}", cfg.rate_limit_per_minute, 60)
    await enforce_rate_limit(f"widget:msgip:{s.ip_hash}", cfg.rate_limit_per_minute * 3, 60)
    await enforce_rate_limit(f"widget:org:{s.organization_id}", 600, 60)
    if s.message_count >= 300:
        raise AppError(429, "session_limit", "This chat has reached its message limit. Please start a new one later.")
    attachments = []
    if body.attachment_ids:
        if not (cfg.enabled_features or {}).get("attachments", True):
            raise bad_request("attachments_disabled", "File uploads are turned off for this chat")
        for aid in body.attachment_ids:
            meta_path = w.attachment_path(s.organization_id, aid).with_suffix(".json")
            if not meta_path.exists():
                raise bad_request("unknown_attachment", "An attachment wasn't found; upload it again")
            meta = json.loads(meta_path.read_text())
            if meta.get("session_id") != str(s.id):
                raise bad_request("unknown_attachment", "An attachment wasn't found; upload it again")
            attachments.append({k: meta[k] for k in ("id", "name", "mime", "size")})
    if body.client_message_id:
        dup = await db.scalar(
            select(Message).where(
                Message.organization_id == s.organization_id,
                Message.client_message_id == body.client_message_id,
            )
        )
        if dup:
            return {"message": w.public_message(dup), "duplicate": True}
    conv, created = await w.ensure_conversation(db, s, cfg, text or "Attachment")
    now = datetime.now(UTC)
    m = Message(
        organization_id=s.organization_id,
        conversation_id=conv.id,
        sender_type=MessageSender.CUSTOMER,
        original_text=text or "(attachment)",
        attachments=attachments,
        client_message_id=body.client_message_id,
        ai_annotations={"channel": "widget", **({"test_channel": True} if s.is_test else {})},
        created_at=now,
    )
    db.add(m)
    s.message_count += 1
    conv.last_message_at = now
    conv.unread_count += 1
    if conv.status in (ConversationStatus.WAITING_FOR_CUSTOMER, ConversationStatus.RESOLVED, ConversationStatus.OPEN):
        conv.status = (
            ConversationStatus.WAITING_FOR_AGENT if conv.handling_mode != HandlingMode.AI else ConversationStatus.OPEN
        )
    cust = await db.get(Customer, conv.customer_id)
    if cust:
        cust.last_interaction_at = now
    await db.flush()
    await db.refresh(m)
    from app.automation.engine import dispatch
    from app.schemas.support import MessageOut
    from app.sla.engine import customer_replied

    await realtime.publish(
        s.organization_id,
        "message.created",
        {"conversation_id": str(conv.id), "message": MessageOut.model_validate(m).model_dump(mode="json")},
    )
    if created:
        await realtime.publish(s.organization_id, "conversation.created", {"id": str(conv.id)})
    await customer_replied(db, s.organization_id, conv.id)
    await dispatch(db, s.organization_id, "message.received", conversation_id=conv.id, message_id=m.id)
    schedule_ai(background, s.organization_id, conv.id, m.id)
    return {"message": w.public_message(m), "duplicate": False}


@router.get("/messages")
async def get_messages(
    request: Request,
    x_widget_session: str | None = Header(default=None, alias="X-Widget-Session"),
    origin: str | None = Depends(w.page_origin),
    db: AsyncSession = Depends(get_db),
):
    s, _ = await _session(request, x_widget_session, origin, db)
    return {"messages": await w.history(db, s)}


class TypingIn(BaseModel):
    is_typing: bool


@router.post("/typing", status_code=204)
async def visitor_typing(
    body: TypingIn,
    request: Request,
    x_widget_session: str | None = Header(default=None, alias="X-Widget-Session"),
    origin: str | None = Depends(w.page_origin),
    db: AsyncSession = Depends(get_db),
):
    s, _ = await _session(request, x_widget_session, origin, db)
    await enforce_rate_limit(f"widget:typing:{s.id}", 30, 60)
    if s.conversation_id:
        await realtime.publish(
            s.organization_id,
            "typing",
            {
                "conversation_id": str(s.conversation_id),
                "sender_type": "customer",
                "name": "Customer",
                "is_typing": body.is_typing,
            },
        )


class IdentifyIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    email: EmailStr | None = None
    user_id: str | None = Field(default=None, max_length=120, description="Your system's user id (with signature)")
    signature: str | None = Field(default=None, max_length=128)


@router.post("/identify")
async def identify(
    body: IdentifyIn,
    request: Request,
    x_widget_session: str | None = Header(default=None, alias="X-Widget-Session"),
    origin: str | None = Depends(w.page_origin),
    db: AsyncSession = Depends(get_db),
):
    """Name/email from the visitor are shown to agents but unverified. A valid signature links a real customer."""
    import hmac as _hmac

    s, _ = await _session(request, x_widget_session, origin, db)
    await enforce_rate_limit(f"widget:identify:{s.id}", 10, 60)
    verified = False
    if body.user_id and body.signature:
        secret = await w.identity_secret(db, s.organization_id)
        if not secret or not _hmac.compare_digest(w.sign_identity(secret, body.user_id), body.signature.lower()):
            raise AppError(403, "invalid_signature", "Identity signature is invalid")
        verified = True
        existing = await db.scalar(
            select(Customer).where(Customer.organization_id == s.organization_id, Customer.external_id == body.user_id)
        )
        if existing is None:
            existing = Customer(
                organization_id=s.organization_id,
                external_id=body.user_id,
                name=body.name or "Customer",
                email=str(body.email) if body.email else None,
                attributes={"source": "widget", "verified": True},
            )
            db.add(existing)
            await db.flush()
        s.customer_id = existing.id
        if s.conversation_id:
            conv = await db.get(Conversation, s.conversation_id)
            conv.customer_id = existing.id
    else:
        cust = await w.ensure_customer(db, s)
        if body.name:
            cust.name = body.name.strip()[:200]
            cust.attributes = {**(cust.attributes or {}), "anonymous": False}
        if body.email:
            # Stored as a claim only: never used to look up or merge with an existing customer's records.
            cust.attributes = {**(cust.attributes or {}), "claimed_email": str(body.email), "verified": False}
    await record_audit(
        db,
        organization_id=s.organization_id,
        actor_type="widget",
        action="widget.identified",
        entity_type="widget_session",
        entity_id=s.id,
        data={"verified": verified, "has_email": bool(body.email)},
    )
    return {"verified": verified}


class CsatIn(BaseModel):
    score: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=1000)


@router.post("/csat")
async def rate(
    body: CsatIn,
    request: Request,
    x_widget_session: str | None = Header(default=None, alias="X-Widget-Session"),
    origin: str | None = Depends(w.page_origin),
    db: AsyncSession = Depends(get_db),
):
    """The visitor rates a resolved conversation (1–5). Once per conversation; this is the only way CSAT is set."""
    s, cfg = await _session(request, x_widget_session, origin, db)
    if not (cfg.enabled_features or {}).get("csat", True):
        raise bad_request("csat_disabled", "Ratings aren't enabled for this chat")
    conv = await db.get(Conversation, s.conversation_id) if s.conversation_id else None
    if conv is None or conv.status != ConversationStatus.RESOLVED:
        raise bad_request("not_resolved", "You can rate the conversation once it's resolved")
    if conv.csat_score is not None:
        raise conflict("already_rated", "Thanks — you've already rated this conversation")
    conv.csat_score = body.score
    conv.csat_comment = (body.comment or "").strip() or None
    conv.csat_submitted_at = datetime.now(UTC)
    await record_audit(
        db,
        organization_id=conv.organization_id,
        actor_type="widget",
        action="csat.submitted",
        entity_type="conversation",
        entity_id=conv.id,
        conversation_id=conv.id,
        data={"score": body.score, "test": conv.is_test},
    )
    await realtime.publish(conv.organization_id, "conversation.updated", {"id": str(conv.id)})
    return {"rated": True}


@router.post("/escalate")
async def escalate(
    request: Request,
    x_widget_session: str | None = Header(default=None, alias="X-Widget-Session"),
    origin: str | None = Depends(w.page_origin),
    db: AsyncSession = Depends(get_db),
):
    """The visitor asks for a person. The conversation moves to the human queue with a ticket."""
    s, cfg = await _session(request, x_widget_session, origin, db)
    if not (cfg.enabled_features or {}).get("human_escalation", True):
        raise bad_request("escalation_disabled", "Talking to a person isn't available in this chat")
    await enforce_rate_limit(f"widget:escalate:{s.id}", 5, 60)
    if not s.conversation_id:
        raise bad_request("no_conversation", "Send a message first so we know how to help")
    from app.automation.engine import dispatch
    from app.services.tickets import _next_number, apply_sla_targets

    conv = await db.scalar(select(Conversation).where(Conversation.id == s.conversation_id).with_for_update())
    org = await db.get(Organization, s.organization_id)
    already = conv.status == ConversationStatus.ESCALATED
    conv.status = ConversationStatus.ESCALATED
    conv.handling_mode = HandlingMode.HUMAN
    conv.escalation_reason = "Customer asked for a person in the website chat"
    if conv.priority in (Priority.LOW, Priority.NORMAL):
        conv.priority = Priority.HIGH
    ticket = await db.scalar(select(Ticket).where(Ticket.conversation_id == conv.id, Ticket.merged_into_id.is_(None)))
    if ticket is None:
        ticket = Ticket(
            organization_id=conv.organization_id,
            number=await _next_number(db, conv.organization_id),
            customer_id=conv.customer_id,
            conversation_id=conv.id,
            subject=(conv.subject or "Website chat")[:300],
            description="Customer asked for a person in the website chat",
            category=conv.category,
            priority=conv.priority,
            status=TicketStatus.ESCALATED,
            ai_handling_status=AIHandlingStatus.ESCALATED,
            created_at=datetime.now(UTC),
        )
        db.add(ticket)
        await db.flush()
        await apply_sla_targets(db, ticket)
        db.add(
            TicketEvent(
                organization_id=conv.organization_id,
                ticket_id=ticket.id,
                actor_type="system",
                event_type="created",
                to_value=ticket.status.value,
                data={"source": "widget_escalation"},
            )
        )
    if not already:
        db.add(
            InternalNote(
                organization_id=conv.organization_id,
                conversation_id=conv.id,
                body="The customer asked to talk to a person from the website chat.",
            )
        )
        await dispatch(db, conv.organization_id, "conversation.escalated", conversation_id=conv.id, ticket_id=ticket.id)
    await realtime.publish(conv.organization_id, "conversation.updated", {"id": str(conv.id)})
    is_open = w.open_now(cfg, org)
    return {"escalated": True, "open_now": is_open, "escalation_contact": cfg.escalation_contact}


@router.post("/attachments", status_code=201)
async def upload_attachment(
    request: Request,
    file: UploadFile = File(...),
    x_widget_session: str | None = Header(default=None, alias="X-Widget-Session"),
    origin: str | None = Depends(w.page_origin),
    db: AsyncSession = Depends(get_db),
):
    s, cfg = await _session(request, x_widget_session, origin, db)
    if not (cfg.enabled_features or {}).get("attachments", True):
        raise bad_request("attachments_disabled", "File uploads are turned off for this chat")
    await enforce_rate_limit(f"widget:upload:{s.id}", 10, 300)
    data = await file.read(w.MAX_ATTACHMENT_BYTES + 1)
    if len(data) > w.MAX_ATTACHMENT_BYTES:
        raise bad_request("file_too_large", "Files must be 5 MB or smaller")
    mime = w.sniff_mime(data, file.filename or "", file.content_type)
    if mime not in w.ALLOWED_MIME:
        raise bad_request("file_type", "Only images (PNG, JPEG, GIF, WebP), PDFs and plain text files are accepted")
    aid = uuid.uuid4().hex
    path = w.attachment_path(s.organization_id, aid)
    meta = {
        "id": aid,
        "name": w.safe_filename(file.filename or "file"),
        "mime": mime,
        "size": len(data),
        "session_id": str(s.id),
        "uploaded_at": datetime.now(UTC).isoformat(),
    }

    def _write():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.with_suffix(".json").write_text(json.dumps(meta))

    await asyncio.to_thread(_write)
    return {k: meta[k] for k in ("id", "name", "mime", "size")}


@router.get("/stream")
async def stream(
    request: Request,
    x_widget_session: str | None = Header(default=None, alias="X-Widget-Session"),
    origin: str | None = Depends(w.page_origin),
):
    """Live replies and typing for this visitor's conversation only (server-sent events)."""
    async with get_sessionmaker()() as db:
        s, _ = await w.load_session(db, x_widget_session, origin)
        await db.commit()
        org_id, session_id = s.organization_id, s.id

    async def events() -> AsyncIterator[bytes]:
        redis = Redis.from_url(get_settings().redis_url, decode_responses=True)
        pubsub = redis.pubsub()
        await pubsub.subscribe(channel_for(org_id))
        try:
            yield b": connected\n\n"
            while not await request.is_disconnected():
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=HEARTBEAT)
                if msg is None:
                    yield b": ping\n\n"
                    continue
                payload = json.loads(msg["data"])
                out = await _widget_event(session_id, payload)
                if out:
                    yield f"event: {out[0]}\ndata: {json.dumps(out[1])}\n\n".encode()
        except asyncio.CancelledError:
            pass
        finally:
            await pubsub.unsubscribe()
            await pubsub.aclose()
            await redis.aclose()

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


async def _widget_event(session_id: uuid.UUID, payload: dict) -> tuple[str, dict] | None:
    """Translate a workspace event into what this visitor may see. Internal notes and other chats never pass."""
    event, data = payload.get("event"), payload.get("data") or {}
    cid = data.get("conversation_id") or (data.get("id") if event == "conversation.updated" else None)
    if not cid:
        return None
    async with get_sessionmaker()() as db:
        s = await db.get(WidgetSession, session_id)
        if s is None or not s.conversation_id or str(s.conversation_id) != str(cid):
            return None
        if event == "message.created":
            mid = (data.get("message") or {}).get("id") or data.get("message_id")
            m = await db.get(Message, uuid.UUID(mid)) if mid else None
            if m is None or m.sender_type in (MessageSender.CUSTOMER, MessageSender.SYSTEM):
                return None
            return "message", w.public_message(m, await w.agent_name(db, m))
        if event == "message.updated":
            m = await db.get(Message, uuid.UUID(data["message"]["id"])) if data.get("message") else None
            if m is None or m.sender_type in (MessageSender.CUSTOMER, MessageSender.SYSTEM):
                return None
            return "message", w.public_message(m, await w.agent_name(db, m))
        if event == "typing" and data.get("sender_type") in ("agent", "ai"):
            return "typing", {"from": data["sender_type"], "is_typing": bool(data.get("is_typing"))}
        if event == "conversation.updated":
            conv = await db.get(Conversation, s.conversation_id)
            return "status", w.conversation_state(conv)
    return None
