"""Integrations dashboard: connect, test, sync, disconnect; website widget configuration; inbound email.

Secrets are encrypted at rest (Fernet) and never returned: the API only says whether each secret is set and shows
its last four characters.
"""

import json
import secrets as pysecrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.api.deps import TenantContext, require
from app.core.config import get_settings
from app.core.crypto import decrypt, encrypt
from app.core.errors import bad_request, not_found
from app.core.ratelimit import client_ip, enforce_rate_limit
from app.core.security import hash_token
from app.db.session import get_db
from app.integrations.providers import CATEGORIES, PLANNED, PROVIDERS, IntegrationError
from app.models import (
    Conversation,
    Customer,
    Integration,
    Message,
    WidgetConfiguration,
    WidgetSession,
)
from app.models.enums import Channel, ConversationStatus, HandlingMode, IntegrationStatus, MessageSender
from app.services import realtime
from app.services.ai_dispatch import schedule_ai
from app.services.audit import record_audit
from app.widget.service import normalize_origin

router = APIRouter(prefix="/integrations", tags=["integrations"])
HISTORY_KEEP = 30


def _secrets(row: Integration | None) -> dict:
    if row is None or not row.encrypted_credentials:
        return {}
    raw = decrypt(row.encrypted_credentials)
    try:
        val = json.loads(raw)
        return val if isinstance(val, dict) else {"api_key": raw}
    except ValueError:
        return {"api_key": raw}


def _hint(v: str | None) -> str | None:
    return f"••••{v[-4:]}" if v and len(v) >= 8 else ("••••" if v else None)


def _history(row: Integration, kind: str, ok: bool, detail: str, stats: dict | None = None, user=None) -> None:
    entry = {
        "at": datetime.now(UTC).isoformat(),
        "kind": kind,
        "ok": ok,
        "detail": detail[:500],
        "stats": stats or {},
        "user_id": str(user) if user else None,
    }
    row.sync_history = [entry, *(row.sync_history or [])][:HISTORY_KEEP]
    flag_modified(row, "sync_history")


async def _row(db: AsyncSession, ctx: TenantContext, provider: str, create: bool = False) -> Integration | None:
    row = await db.scalar(
        select(Integration).where(Integration.organization_id == ctx.organization_id, Integration.provider == provider)
    )
    if row is None and create:
        p = PROVIDERS[provider]
        row = Integration(
            organization_id=ctx.organization_id,
            provider=provider,
            category=p.category,
            name=p.name,
            config={},
            status=IntegrationStatus.DISCONNECTED,
            sync_history=[],
        )
        db.add(row)
        await db.flush()
    return row


def _detail(provider: str, row: Integration | None) -> dict:
    p = PROVIDERS[provider]
    sec = _secrets(row)
    config = {k: v for k, v in ((row.config if row else {}) or {}).items() if not k.endswith("_hash")}
    return {
        "provider": provider,
        "name": p.name,
        "category": p.category,
        "description": p.description,
        "can_sync": p.can_sync,
        "status": row.status.value if row else "disconnected",
        "fields": [
            {
                "key": f.key,
                "label": f.label,
                "secret": f.secret,
                "required": f.required,
                "placeholder": f.placeholder,
                "help": f.help,
            }
            for f in p.fields
        ],
        "config": {f.key: config.get(f.key) for f in p.fields if not f.secret},
        "secrets": {f.key: {"set": bool(sec.get(f.key)), "hint": _hint(sec.get(f.key))} for f in p.fields if f.secret},
        "last_sync_at": row.last_sync_at.isoformat() if row and row.last_sync_at else None,
        "last_error": row.last_error if row else None,
        "history": (row.sync_history if row else [])[:HISTORY_KEEP],
        "inbound": {"configured": bool(config.get("inbound_configured"))} if provider == "email" else None,
    }


@router.get("")
async def catalogue(ctx: TenantContext = Depends(require("integrations:read")), db: AsyncSession = Depends(get_db)):
    rows = {
        r.provider: r
        for r in await db.scalars(select(Integration).where(Integration.organization_id == ctx.organization_id))
    }
    cfg = await db.scalar(select(WidgetConfiguration).where(WidgetConfiguration.organization_id == ctx.organization_id))
    live = await db.scalar(
        select(func.count()).where(
            WidgetSession.organization_id == ctx.organization_id,
            WidgetSession.is_test.is_(False),
            WidgetSession.last_seen_at >= datetime.now(UTC) - timedelta(days=7),
        )
    )
    items = [
        {
            "provider": "widget",
            "name": "Website chat widget",
            "category": "communication",
            "description": "Chat on your website, answered by the AI and your team.",
            "status": "connected" if cfg and cfg.is_enabled and (cfg.allowed_origins or []) else "disconnected",
            "detail": f"{live or 0} visitor session(s) in the last 7 days"
            if cfg and cfg.allowed_origins
            else "Add your website's address to install it",
            "available": True,
        }
    ]
    for key, p in PROVIDERS.items():
        r = rows.get(key)
        items.append(
            {
                "provider": key,
                "name": p.name,
                "category": p.category,
                "description": p.description,
                "status": r.status.value if r else "disconnected",
                "detail": r.last_error
                if r and r.status == IntegrationStatus.ERROR
                else (f"Last sync {r.last_sync_at:%b %d, %H:%M}" if r and r.last_sync_at else None),
                "available": True,
            }
        )
    items += [
        {
            "provider": p["key"],
            "name": p["name"],
            "category": p["category"],
            "description": p["description"],
            "status": "unavailable",
            "detail": "Not available yet",
            "available": False,
        }
        for p in PLANNED
    ]
    return {"categories": CATEGORIES, "items": items}


def _provider(provider: str) -> str:
    if provider not in PROVIDERS:
        raise not_found("Integration")
    return provider


@router.get("/{provider}")
async def get_integration(
    provider: str, ctx: TenantContext = Depends(require("integrations:read")), db: AsyncSession = Depends(get_db)
):
    if provider == "widget":
        return await widget_config(ctx, db)
    _provider(provider)
    return _detail(provider, await _row(db, ctx, provider))


class ConnectIn(BaseModel):
    config: dict[str, str | None] = Field(default_factory=dict)
    secrets: dict[str, str | None] = Field(default_factory=dict)


async def _run_test(row: Integration, provider: str, ctx: TenantContext) -> tuple[bool, str]:
    p = PROVIDERS[provider]
    try:
        result = await p.test(row.config or {}, _secrets(row))
        row.status, row.last_error = IntegrationStatus.CONNECTED, None
        _history(row, "test", True, result["detail"], user=ctx.user_id)
        return True, result["detail"]
    except IntegrationError as exc:
        row.status, row.last_error = IntegrationStatus.ERROR, str(exc)
        _history(row, "test", False, str(exc), user=ctx.user_id)
        return False, str(exc)


@router.put("/{provider}")
async def connect(
    provider: str,
    body: ConnectIn,
    ctx: TenantContext = Depends(require("integrations:manage")),
    db: AsyncSession = Depends(get_db),
):
    """Save settings and credentials, then test the connection straight away."""
    p = PROVIDERS[_provider(provider)]
    row = await _row(db, ctx, provider, create=True)
    allowed = {f.key for f in p.fields}
    unknown = (set(body.config) | set(body.secrets)) - allowed
    if unknown:
        raise bad_request("unknown_field", f"Unknown field(s): {', '.join(sorted(unknown))}")
    config = dict(row.config or {})
    for f in p.fields:
        if not f.secret and f.key in body.config:
            v = (body.config[f.key] or "").strip()
            if len(v) > 300:
                raise bad_request("too_long", f"{f.label} is too long")
            config[f.key] = v or None
    sec = _secrets(row)
    for f in p.fields:
        if f.secret and body.secrets.get(f.key):  # omitted or empty keeps the stored secret
            sec[f.key] = body.secrets[f.key].strip()
    missing = [f.label for f in p.fields if f.required and not (sec.get(f.key) if f.secret else config.get(f.key))]
    if missing:
        raise bad_request("missing_fields", f"Fill in: {', '.join(missing)}")
    row.config = config
    flag_modified(row, "config")
    row.encrypted_credentials = encrypt(json.dumps(sec)) if sec else None
    ok, detail = await _run_test(row, provider, ctx)
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="integration.connected" if ok else "integration.connect_failed",
        entity_type="integration",
        entity_id=row.id,
        data={"provider": provider, "fields": sorted(config), "secrets_set": sorted(sec)},
    )
    return {**_detail(provider, row), "test": {"ok": ok, "detail": detail}}


@router.post("/{provider}/test")
async def test_connection(
    provider: str, ctx: TenantContext = Depends(require("integrations:manage")), db: AsyncSession = Depends(get_db)
):
    _provider(provider)
    row = await _row(db, ctx, provider)
    if row is None or not row.config:
        raise bad_request("not_configured", "Save the connection settings first")
    ok, detail = await _run_test(row, provider, ctx)
    return {**_detail(provider, row), "test": {"ok": ok, "detail": detail}}


@router.post("/{provider}/sync")
async def sync_now(
    provider: str, ctx: TenantContext = Depends(require("integrations:manage")), db: AsyncSession = Depends(get_db)
):
    p = PROVIDERS[_provider(provider)]
    if not p.can_sync:
        raise bad_request("no_sync", f"{p.name} doesn't import data")
    row = await _row(db, ctx, provider)
    if row is None or row.status != IntegrationStatus.CONNECTED:
        raise bad_request("not_connected", "Connect and test the integration first")
    started = datetime.now(UTC)
    try:
        async with db.begin_nested():
            stats = await p.sync(db, ctx.organization_id, row.config or {}, _secrets(row))
        row.last_sync_at, row.last_error = datetime.now(UTC), None
        secs = (datetime.now(UTC) - started).total_seconds()
        _history(row, "sync", True, f"Imported in {secs:.1f}s", stats, ctx.user_id)
        ok = True
    except IntegrationError as exc:
        row.status, row.last_error = IntegrationStatus.ERROR, str(exc)
        _history(row, "sync", False, str(exc), user=ctx.user_id)
        stats, ok = {}, False
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="integration.synced" if ok else "integration.sync_failed",
        entity_type="integration",
        entity_id=row.id,
        data={"provider": provider, "stats": stats},
    )
    return {**_detail(provider, row), "sync": {"ok": ok, "stats": stats}}


@router.delete("/{provider}")
async def disconnect(
    provider: str, ctx: TenantContext = Depends(require("integrations:manage")), db: AsyncSession = Depends(get_db)
):
    _provider(provider)
    row = await _row(db, ctx, provider)
    if row is None:
        raise not_found("Integration")
    row.encrypted_credentials = None
    row.status, row.last_error = IntegrationStatus.DISCONNECTED, None
    row.config = {k: v for k, v in (row.config or {}).items() if k != "inbound_token_hash"} | {
        "inbound_configured": False
    }
    _history(row, "disconnect", True, "Disconnected; credentials deleted", user=ctx.user_id)
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="integration.disconnected",
        entity_type="integration",
        entity_id=row.id,
        data={"provider": provider},
    )
    return _detail(provider, row)


# ------------------------------------------------------------------ inbound email


@router.post("/email/inbound-token")
async def rotate_inbound_token(
    ctx: TenantContext = Depends(require("integrations:manage")), db: AsyncSession = Depends(get_db)
):
    """A secret webhook URL your mail provider posts incoming emails to. Shown once; rotating replaces it."""
    row = await _row(db, ctx, "email", create=True)
    token = pysecrets.token_urlsafe(32)
    row.config = {**(row.config or {}), "inbound_token_hash": hash_token(token), "inbound_configured": True}
    _history(row, "inbound", True, "Inbound address created", user=ctx.user_id)
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="integration.email_inbound_rotated",
        entity_type="integration",
        entity_id=row.id,
    )
    base = get_settings().app_base_url.rstrip("/")
    return {"url": f"{base}/api/integrations/email/inbound/{token}", "shown_once": True}


class InboundEmail(BaseModel):
    from_email: EmailStr
    from_name: str | None = Field(default=None, max_length=200)
    subject: str = Field(default="", max_length=300)
    text: str = Field(min_length=1, max_length=50_000)
    message_id: str | None = Field(default=None, max_length=300)
    in_reply_to: str | None = Field(default=None, max_length=300)
    sender_authenticated: bool | None = Field(
        default=None, description="Your mail provider's SPF/DKIM verdict. False never links to an existing customer."
    )


@router.post("/email/inbound/{token}", status_code=202)
async def inbound_email(
    token: str, body: InboundEmail, request: Request, background: BackgroundTasks, db: AsyncSession = Depends(get_db)
):
    """Webhook for incoming support email (JSON). Threads replies into the same conversation."""
    await enforce_rate_limit(f"email:inbound:{client_ip(request)}", 120, 60)
    row = await db.scalar(
        select(Integration).where(
            Integration.provider == "email", Integration.config["inbound_token_hash"].astext == hash_token(token)
        )
    )
    if row is None:
        raise not_found("Inbound address")
    org_id = row.organization_id
    email = str(body.from_email).lower()
    spoofable = body.sender_authenticated is False
    cust = (
        None
        if spoofable
        else await db.scalar(
            select(Customer).where(Customer.organization_id == org_id, func.lower(Customer.email) == email)
        )
    )
    if cust is None:
        # A sender that failed SPF/DKIM gets a separate, unverified record: never another customer's history.
        cust = Customer(
            organization_id=org_id,
            name=body.from_name or email,
            email=None if spoofable else email,
            attributes={"source": "email"} | ({"claimed_email": email, "verified": False} if spoofable else {}),
        )
        db.add(cust)
        await db.flush()
    conv = None
    if body.in_reply_to:
        prev = await db.scalar(
            select(Message).where(
                Message.organization_id == org_id, Message.ai_annotations["email_message_id"].astext == body.in_reply_to
            )
        )
        conv = await db.get(Conversation, prev.conversation_id) if prev else None
    if body.message_id:
        dup = await db.scalar(
            select(Message.id).where(
                Message.organization_id == org_id, Message.ai_annotations["email_message_id"].astext == body.message_id
            )
        )
        if dup:
            return {"status": "duplicate"}
    now = datetime.now(UTC)
    created = conv is None
    if conv is None:
        cfg = await db.scalar(select(WidgetConfiguration).where(WidgetConfiguration.organization_id == org_id))
        from app.models import Organization

        org = await db.get(Organization, org_id)
        conv = Conversation(
            organization_id=org_id,
            customer_id=cust.id,
            channel=Channel.EMAIL,
            status=ConversationStatus.OPEN,
            handling_mode=HandlingMode(org.default_handling_mode or (cfg.handling_mode if cfg else "copilot")),
            subject=(body.subject or body.text[:80])[:300],
            created_at=now,
            last_message_at=now,
        )
        db.add(conv)
        await db.flush()
    m = Message(
        organization_id=org_id,
        conversation_id=conv.id,
        sender_type=MessageSender.CUSTOMER,
        original_text=body.text.strip()[:20_000],
        ai_annotations={"channel": "email", "email_message_id": body.message_id, "email_subject": body.subject},
    )
    db.add(m)
    conv.last_message_at = now
    conv.unread_count += 1
    if conv.status in (ConversationStatus.WAITING_FOR_CUSTOMER, ConversationStatus.RESOLVED):
        conv.status = ConversationStatus.WAITING_FOR_AGENT
    cust.last_interaction_at = now
    await db.flush()
    from app.automation.engine import dispatch
    from app.sla.engine import customer_replied

    await realtime.publish(org_id, "message.created", {"conversation_id": str(conv.id), "message_id": str(m.id)})
    if created:
        await realtime.publish(org_id, "conversation.created", {"id": str(conv.id)})
    await customer_replied(db, org_id, conv.id)
    await dispatch(db, org_id, "message.received", conversation_id=conv.id, message_id=m.id)
    schedule_ai(background, org_id, conv.id, m.id)
    return {"status": "accepted", "conversation_id": str(conv.id)}


# ------------------------------------------------------------------ website widget (admin)


class WidgetConfigIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    welcome_message: str = Field(min_length=1, max_length=500)
    brand_color: str = Field(pattern=r"^#[0-9A-Fa-f]{6}$")
    logo_url: str | None = Field(default=None, max_length=500)
    position: Literal["bottom-right", "bottom-left"] = "bottom-right"
    supported_languages: list[str] = Field(default_factory=list, max_length=30)
    handling_mode: Literal["ai", "copilot", "human"] = "ai"
    knowledge_categories: list[str] = Field(default_factory=list, max_length=50)
    business_hours: dict[str, list[list[str]]] = Field(default_factory=dict)
    escalation_contact: EmailStr | None = None
    enabled_features: dict[str, bool] = Field(default_factory=dict)
    allowed_origins: list[str] = Field(default_factory=list, max_length=50)
    is_enabled: bool = True
    test_mode: bool = False
    rate_limit_per_minute: int = Field(default=20, ge=3, le=120)

    @field_validator("logo_url")
    @classmethod
    def https_logo(cls, v: str | None) -> str | None:
        if v and not v.startswith("https://"):
            raise ValueError("Logo URL must start with https://")
        return v or None

    @field_validator("allowed_origins")
    @classmethod
    def origins(cls, v: list[str]) -> list[str]:
        out = []
        for o in v:
            o = o.strip().rstrip("/")
            if not o:
                continue
            if "*" in o:
                import re as _re

                if not _re.fullmatch(r"https?://(\*\.)?[a-z0-9.-]+(:(\d+|\*))?", o.lower()):
                    raise ValueError(
                        f"'{o}': wildcards are only allowed as https://*.example.com or http://localhost:*"
                    )
                out.append(o.lower())
                continue
            n = normalize_origin(o)
            if not n:
                raise ValueError(f"'{o}' isn't a website origin like https://www.example.com")
            out.append(n)
        return list(dict.fromkeys(out))

    @field_validator("business_hours")
    @classmethod
    def hours(cls, v: dict) -> dict:
        import re as _re

        for day, ranges in v.items():
            if day not in ("mon", "tue", "wed", "thu", "fri", "sat", "sun"):
                raise ValueError(f"Unknown day '{day}'")
            for r in ranges:
                if len(r) != 2 or not all(_re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", x) for x in r) or r[0] >= r[1]:
                    raise ValueError(f"{day}: use [HH:MM, HH:MM] with start before end")
        return v

    @field_validator("enabled_features")
    @classmethod
    def features(cls, v: dict) -> dict:
        allowed = {"attachments", "human_escalation", "csat", "hosted_page"}
        if set(v) - allowed:
            raise ValueError(f"Unknown feature(s): {', '.join(sorted(set(v) - allowed))}")
        return v


async def widget_config(ctx: TenantContext, db: AsyncSession) -> dict:
    cfg = await db.scalar(select(WidgetConfiguration).where(WidgetConfiguration.organization_id == ctx.organization_id))
    row = await db.scalar(
        select(Integration).where(Integration.organization_id == ctx.organization_id, Integration.provider == "widget")
    )
    base = get_settings().app_base_url.rstrip("/")
    key = ctx.organization.public_key
    sessions = (
        await db.scalars(
            select(WidgetSession)
            .where(WidgetSession.organization_id == ctx.organization_id)
            .order_by(WidgetSession.last_seen_at.desc().nullslast())
            .limit(10)
        )
    ).all()
    return {
        "provider": "widget",
        "public_key": key,
        "snippet": f'<script src="{base}/widget.js" data-workspace="{key}" async></script>',
        "hosted_url": f"{base}/support/{key}",
        "identity_verification": {"enabled": bool(row and row.encrypted_credentials)},
        "config": {
            "title": cfg.title,
            "welcome_message": cfg.welcome_message,
            "brand_color": cfg.brand_color,
            "logo_url": cfg.logo_url,
            "position": cfg.position,
            "supported_languages": cfg.supported_languages or [],
            "handling_mode": cfg.handling_mode.value,
            "knowledge_categories": cfg.knowledge_categories or [],
            "business_hours": cfg.business_hours or {},
            "escalation_contact": cfg.escalation_contact,
            "enabled_features": {
                "attachments": True,
                "human_escalation": True,
                "csat": False,
                **(cfg.enabled_features or {}),
            },
            "allowed_origins": cfg.allowed_origins or [],
            "is_enabled": cfg.is_enabled,
            "test_mode": cfg.test_mode,
            "rate_limit_per_minute": cfg.rate_limit_per_minute,
        },
        "recent_sessions": [
            {
                "id": str(s.id),
                "origin": s.origin,
                "test": s.is_test,
                "messages": s.message_count,
                "language": s.language,
                "last_seen_at": s.last_seen_at.isoformat() if s.last_seen_at else None,
                "conversation_id": str(s.conversation_id) if s.conversation_id else None,
                "blocked": s.blocked,
            }
            for s in sessions
        ],
    }


@router.put("/widget/config")
async def update_widget(
    body: WidgetConfigIn,
    ctx: TenantContext = Depends(require("integrations:manage")),
    db: AsyncSession = Depends(get_db),
):
    cfg = await db.scalar(select(WidgetConfiguration).where(WidgetConfiguration.organization_id == ctx.organization_id))
    data = body.model_dump(mode="json")
    data["handling_mode"] = HandlingMode(data["handling_mode"])
    for k, v in data.items():
        setattr(cfg, k, v)
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="widget.config_updated",
        entity_type="widget",
        entity_id=cfg.id,
        data={k: v for k, v in body.model_dump(mode="json").items() if k != "welcome_message"},
    )
    await db.flush()
    return await widget_config(ctx, db)


@router.post("/widget/identity-secret")
async def rotate_identity_secret(
    ctx: TenantContext = Depends(require("integrations:manage")), db: AsyncSession = Depends(get_db)
):
    """Secret for signing logged-in users on your server (HMAC-SHA256 of your user id). Shown once."""
    row = await db.scalar(
        select(Integration).where(Integration.organization_id == ctx.organization_id, Integration.provider == "widget")
    )
    if row is None:
        row = Integration(
            organization_id=ctx.organization_id,
            provider="widget",
            category="communication",
            name="Website chat widget",
            config={},
            status=IntegrationStatus.CONNECTED,
            sync_history=[],
        )
        db.add(row)
    secret = pysecrets.token_hex(32)
    row.encrypted_credentials = encrypt(json.dumps({"identity_secret": secret}))
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="widget.identity_secret_rotated",
        entity_type="widget",
    )
    return {"identity_secret": secret, "shown_once": True}


class BlockIn(BaseModel):
    blocked: bool


@router.patch("/widget/sessions/{session_id}")
async def block_session(
    session_id: uuid.UUID,
    body: BlockIn,
    ctx: TenantContext = Depends(require("integrations:manage")),
    db: AsyncSession = Depends(get_db),
):
    s = await db.scalar(
        select(WidgetSession).where(
            WidgetSession.id == session_id, WidgetSession.organization_id == ctx.organization_id
        )
    )
    if s is None:
        raise not_found("Session")
    s.blocked = body.blocked
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="widget.session_blocked" if body.blocked else "widget.session_unblocked",
        entity_type="widget_session",
        entity_id=s.id,
    )
    return {"blocked": s.blocked}
