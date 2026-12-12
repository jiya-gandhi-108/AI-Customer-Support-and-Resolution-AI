"""Website chat widget: sessions, origin checks, visitor identity, conversations and attachments.

The public workspace key only identifies the workspace; it grants nothing by itself. Every request is checked
against the workspace's allowed origins, rate limits and the session token (an opaque secret stored hashed).
Visitor-supplied names and emails are never trusted for account access: only a signature made with the
workspace's identity secret (on the business's own server) links a visitor to an existing customer.
"""

from __future__ import annotations

import fnmatch
import hashlib
import hmac
import mimetypes
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

from fastapi import Header
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.crypto import decrypt
from app.core.errors import AppError, forbidden, not_found
from app.core.security import hash_token, new_opaque_token
from app.models import (
    Conversation,
    Customer,
    Integration,
    Message,
    Organization,
    User,
    WidgetConfiguration,
    WidgetSession,
)
from app.models.enums import Channel, ConversationStatus, HandlingMode, MessageSender
from app.sla.calendar import BusinessCalendar

SESSION_DAYS = 30
MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024
ALLOWED_MIME = {"image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf", "text/plain"}
SAFE_NAME = re.compile(r"[^A-Za-z0-9._ -]+")


def normalize_origin(origin: str | None) -> str | None:
    if not origin:
        return None
    p = urlparse(origin.strip())
    if p.scheme not in ("http", "https") or not p.hostname:
        return None
    port = (
        f":{p.port}"
        if p.port and not (p.scheme == "https" and p.port == 443 or p.scheme == "http" and p.port == 80)
        else ""
    )
    return f"{p.scheme}://{p.hostname.lower()}{port}"


def app_origin() -> str:
    return normalize_origin(get_settings().app_base_url) or ""


def origin_allowed(cfg: WidgetConfiguration, origin: str | None) -> tuple[bool, bool]:
    """(allowed, is_preview). The dashboard's own origin may always load the widget, as a test conversation."""
    o = normalize_origin(origin)
    if o is None:
        return False, False
    if o == app_origin():
        return True, True
    for pattern in cfg.allowed_origins or []:
        p = pattern.strip().lower().rstrip("/")
        if o == p or ("*" in p and fnmatch.fnmatchcase(o, p)):
            return True, False
    return False, False


async def workspace_for_key(db: AsyncSession, key: str) -> tuple[Organization, WidgetConfiguration]:
    org = await db.scalar(select(Organization).where(Organization.public_key == key))
    cfg = (
        await db.scalar(select(WidgetConfiguration).where(WidgetConfiguration.organization_id == org.id))
        if org
        else None
    )
    if org is None or cfg is None:
        raise not_found("Workspace")
    if not cfg.is_enabled:
        raise AppError(403, "widget_disabled", "Chat is currently unavailable.")
    return org, cfg


def check_origin(cfg: WidgetConfiguration, origin: str | None) -> bool:
    allowed, preview = origin_allowed(cfg, origin)
    if not allowed:
        raise forbidden("This website isn't allowed to use this chat widget. Add it to the allowed origins.")
    return preview


async def load_session(
    db: AsyncSession, token: str | None, origin: str | None
) -> tuple[WidgetSession, WidgetConfiguration]:
    if not token:
        raise AppError(401, "no_session", "Start a chat session first.")
    s = await db.scalar(select(WidgetSession).where(WidgetSession.session_token_hash == hash_token(token)))
    if s is None or s.expires_at < datetime.now(UTC):
        raise AppError(401, "session_expired", "This chat session has expired. Please reload the page.")
    if s.blocked:
        raise forbidden("This chat session has been blocked.")
    cfg = await db.scalar(select(WidgetConfiguration).where(WidgetConfiguration.organization_id == s.organization_id))
    if cfg is None or not cfg.is_enabled:
        raise AppError(403, "widget_disabled", "Chat is currently unavailable.")
    check_origin(cfg, origin)
    if normalize_origin(origin) != s.origin:
        raise forbidden("This chat session belongs to another website.")
    s.last_seen_at = datetime.now(UTC)
    s.expires_at = max(s.expires_at, datetime.now(UTC) + timedelta(days=SESSION_DAYS))
    return s, cfg


def page_origin(origin: str | None = Header(default=None), referer: str | None = Header(default=None)) -> str | None:
    """The embedding page's origin. Browsers omit Origin on same-origin GETs (the dashboard preview), so fall back
    to the Referer's origin. Cross-site browser requests always carry Origin, which is what the allowlist guards."""
    if origin and origin != "null":
        return origin
    if referer:
        from urllib.parse import urlsplit

        u = urlsplit(referer)
        if u.scheme in ("http", "https") and u.netloc:
            return f"{u.scheme}://{u.netloc}"
    return None


def conversation_state(conv: Conversation) -> dict:
    """What the visitor may know about their conversation's state."""
    return {
        "status": conv.status.value,
        "with_human": conv.handling_mode == HandlingMode.HUMAN,
        "rated": conv.csat_score is not None,
    }


def ip_hash(ip: str) -> str:
    return hashlib.sha256(f"{get_settings().secret_key.get_secret_value()}:{ip}".encode()).hexdigest()[:32]


async def new_session(
    db: AsyncSession, org: Organization, origin: str, *, is_test: bool, language: str | None, ua: str | None, ip: str
) -> tuple[WidgetSession, str]:
    token = new_opaque_token()
    s = WidgetSession(
        organization_id=org.id,
        session_token_hash=hash_token(token),
        origin=normalize_origin(origin) or origin,
        user_agent=(ua or "")[:500],
        ip_hash=ip_hash(ip),
        language=language,
        is_test=is_test,
        last_seen_at=datetime.now(UTC),
        expires_at=datetime.now(UTC) + timedelta(days=SESSION_DAYS),
    )
    db.add(s)
    await db.flush()
    return s, token


def open_now(cfg: WidgetConfiguration, org: Organization) -> bool:
    hours = cfg.business_hours or {}
    if not hours:
        return True
    cal = BusinessCalendar(timezone=org.timezone or "UTC", use_business_hours=True, hours=hours)
    return cal.is_working_time(datetime.now(UTC))


def public_config(cfg: WidgetConfiguration, org: Organization, languages: list[dict]) -> dict:
    """Only what a website visitor may see. No keys, no internal settings."""
    enabled = set(cfg.supported_languages or [])
    return {
        "title": cfg.title,
        "welcome_message": cfg.welcome_message,
        "brand_color": cfg.brand_color,
        "logo_url": cfg.logo_url,
        "position": cfg.position,
        "languages": [lang for lang in languages if not enabled or lang["code"] in enabled],
        "features": {
            "attachments": bool((cfg.enabled_features or {}).get("attachments", True)),
            "human_escalation": bool((cfg.enabled_features or {}).get("human_escalation", True)),
            "csat": bool((cfg.enabled_features or {}).get("csat", True)),
        },
        "open_now": open_now(cfg, org),
        "escalation_contact": cfg.escalation_contact,
        "workspace_name": org.name,
    }


def public_message(m: Message, agent_name: str | None = None) -> dict:
    return {
        "id": str(m.id),
        "from": "visitor"
        if m.sender_type == MessageSender.CUSTOMER
        else ("ai" if m.sender_type == MessageSender.AI else "agent"),
        "text": m.edited_text or m.original_text,
        "attachments": [{k: a.get(k) for k in ("id", "name", "mime", "size")} for a in (m.attachments or [])],
        # Agents appear by first name only (no surname, email or role).
        "sender_name": ((agent_name or "").split(" ")[0] or None) if m.sender_type == MessageSender.AGENT else None,
        "created_at": m.created_at.isoformat(),
    }


async def history(db: AsyncSession, s: WidgetSession, limit: int = 100) -> list[dict]:
    if not s.conversation_id:
        return []
    rows = (
        await db.execute(
            select(Message, User.full_name)
            .outerjoin(User, User.id == Message.sender_user_id)
            .where(Message.conversation_id == s.conversation_id, Message.sender_type != MessageSender.SYSTEM)
            .order_by(Message.created_at.desc())
            .limit(limit)
        )
    ).all()
    return [public_message(m, name) for m, name in reversed(rows)]


async def agent_name(db: AsyncSession, m: Message) -> str | None:
    if m.sender_type != MessageSender.AGENT or not m.sender_user_id:
        return None
    u = await db.get(User, m.sender_user_id)
    return u.full_name if u else None


async def ensure_customer(db: AsyncSession, s: WidgetSession) -> Customer:
    if s.customer_id:
        c = await db.get(Customer, s.customer_id)
        if c:
            return c
    c = Customer(
        organization_id=s.organization_id,
        name="Website visitor",
        preferred_language=s.language,
        tags=["widget"] + (["test"] if s.is_test else []),
        attributes={"source": "widget", "verified": False, "anonymous": True},
        last_interaction_at=datetime.now(UTC),
    )
    db.add(c)
    await db.flush()
    s.customer_id = c.id
    return c


async def ensure_conversation(
    db: AsyncSession, s: WidgetSession, cfg: WidgetConfiguration, first_text: str
) -> tuple[Conversation, bool]:
    if s.conversation_id:
        conv = await db.scalar(select(Conversation).where(Conversation.id == s.conversation_id).with_for_update())
        if conv is not None:
            return conv, False
    customer = await ensure_customer(db, s)
    now = datetime.now(UTC)
    conv = Conversation(
        organization_id=s.organization_id,
        customer_id=customer.id,
        channel=Channel.WIDGET,
        status=ConversationStatus.OPEN,
        handling_mode=cfg.handling_mode,
        subject=first_text[:120],
        language=s.language,
        is_test=s.is_test,
        created_at=now,
        last_message_at=now,
    )
    db.add(conv)
    await db.flush()
    s.conversation_id = conv.id
    return conv, True


async def identity_secret(db: AsyncSession, org_id: uuid.UUID) -> str | None:
    row = await db.scalar(
        select(Integration).where(Integration.organization_id == org_id, Integration.provider == "widget")
    )
    if row is None or not row.encrypted_credentials:
        return None
    import json

    return json.loads(decrypt(row.encrypted_credentials)).get("identity_secret")


def sign_identity(secret: str, user_id: str) -> str:
    """What the business's server computes: HMAC-SHA256(identity_secret, user_id) as hex."""
    return hmac.new(secret.encode(), user_id.encode(), hashlib.sha256).hexdigest()


def safe_filename(name: str) -> str:
    base = SAFE_NAME.sub("_", Path(name or "file").name)[:120].strip() or "file"
    return base


def attachment_path(org_id: uuid.UUID, att_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", att_id):
        raise not_found("Attachment")
    return Path(get_settings().storage_dir) / "attachments" / str(org_id) / att_id


def sniff_mime(data: bytes, name: str, declared: str | None) -> str | None:
    """Trust the bytes, not the browser: only a few well-known file signatures are accepted."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    guessed = declared or mimetypes.guess_type(name)[0]
    if guessed == "text/plain":
        try:
            data.decode("utf-8")
            return "text/plain"
        except UnicodeDecodeError:
            return None
    return None
