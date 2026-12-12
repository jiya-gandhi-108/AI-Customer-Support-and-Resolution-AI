"""Integration providers: connection tests and data sync against the real third-party APIs.

Credentials are passed in decrypted only for the duration of a call and are never returned. Syncs import data
into this workspace's own records (customers, orders), which the AI's tools then read; nothing is written back to
the third party.
"""

from __future__ import annotations

import asyncio
import re
import smtplib
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Customer, Order
from app.models.enums import OrderStatus

_transport: httpx.AsyncBaseTransport | None = None
SHOPIFY_API = "2024-10"
MAX_PAGES = 10


def set_transport(t: httpx.AsyncBaseTransport | None) -> None:
    """Tests inject a mock HTTP transport here."""
    global _transport
    _transport = t


def client(**kw) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=15.0, transport=_transport, **kw)


class IntegrationError(Exception):
    pass


@dataclass
class FieldSpec:
    key: str
    label: str
    secret: bool = False
    required: bool = True
    placeholder: str = ""
    help: str = ""


@dataclass
class Provider:
    key: str
    name: str
    category: str
    description: str
    fields: list[FieldSpec] = field(default_factory=list)
    can_sync: bool = False
    test: Callable | None = None
    sync: Callable | None = None


def _check(r: httpx.Response, service: str) -> None:
    if r.status_code in (401, 403):
        raise IntegrationError(f"{service} rejected the credentials ({r.status_code})")
    if r.status_code == 404:
        raise IntegrationError(f"{service} returned 404: check the store/account address")
    if r.status_code >= 400:
        raise IntegrationError(f"{service} returned {r.status_code}")


async def _get(c: httpx.AsyncClient, url: str, service: str, **kw) -> httpx.Response:
    try:
        r = await c.get(url, **kw)
    except httpx.HTTPError as exc:
        raise IntegrationError(f"Couldn't reach {service}: {type(exc).__name__}") from exc
    _check(r, service)
    return r


# ------------------------------------------------------------------ Shopify


def _shop_base(config: dict) -> str:
    shop = (config.get("shop_domain") or "").strip().lower().removeprefix("https://").rstrip("/")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.myshopify\.com", shop):
        raise IntegrationError("Shop domain must look like your-store.myshopify.com")
    return f"https://{shop}/admin/api/{SHOPIFY_API}"


async def shopify_test(config: dict, secrets: dict) -> dict:
    async with client(headers={"X-Shopify-Access-Token": secrets.get("access_token", "")}) as c:
        r = await _get(c, f"{_shop_base(config)}/shop.json", "Shopify")
    shop = r.json().get("shop", {})
    return {"ok": True, "detail": f"Connected to {shop.get('name') or 'the store'}"}


def _shopify_status(o: dict) -> OrderStatus:
    if o.get("cancelled_at"):
        return OrderStatus.CANCELLED
    fin = o.get("financial_status")
    if fin == "refunded":
        return OrderStatus.REFUNDED
    ful = o.get("fulfillment_status")
    if ful == "fulfilled":
        shipment = next(
            (f.get("shipment_status") for f in o.get("fulfillments") or [] if f.get("shipment_status")), None
        )
        return {
            "delivered": OrderStatus.DELIVERED,
            "in_transit": OrderStatus.IN_TRANSIT,
            "out_for_delivery": OrderStatus.OUT_FOR_DELIVERY,
            "failure": OrderStatus.DELAYED,
        }.get(shipment, OrderStatus.SHIPPED)
    if ful == "partial":
        return OrderStatus.PROCESSING
    return OrderStatus.PAID if fin in ("paid", "partially_paid") else OrderStatus.PENDING


def _dt(v: str | None) -> datetime | None:
    if not v:
        return None
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None


def _money(v) -> Decimal:
    try:
        return Decimal(str(v or "0")).quantize(Decimal("0.01"))
    except InvalidOperation:
        return Decimal("0")


async def _paginate(c: httpx.AsyncClient, url: str, service: str, key: str, params: dict) -> list[dict]:
    out: list[dict] = []
    next_url, next_params = url, params
    for _ in range(MAX_PAGES):
        r = await _get(c, next_url, service, params=next_params)
        out.extend(r.json().get(key, []))
        link = r.headers.get("link", "")
        m = re.search(r'<([^>]+)>;\s*rel="next"', link)
        if not m:
            break
        next_url, next_params = m.group(1), None
    return out


async def _upsert_customer(
    db: AsyncSession, org_id: uuid.UUID, external_id: str, *, name: str, email: str | None, phone: str | None = None
) -> tuple[Customer, bool]:
    c = await db.scalar(select(Customer).where(Customer.organization_id == org_id, Customer.external_id == external_id))
    created = False
    if c is None and email:
        c = await db.scalar(
            select(Customer).where(
                Customer.organization_id == org_id, Customer.email == email, Customer.external_id.is_(None)
            )
        )
    if c is None:
        c = Customer(
            organization_id=org_id,
            name=name or email or "Customer",
            email=email,
            phone=phone,
            external_id=external_id,
            attributes={"source": external_id.split(":")[0]},
        )
        db.add(c)
        created = True
    else:
        c.external_id = c.external_id or external_id
        c.name = name or c.name
        c.email = email or c.email
        c.phone = phone or c.phone
    await db.flush()
    return c, created


async def shopify_sync(db: AsyncSession, org_id: uuid.UUID, config: dict, secrets: dict) -> dict:
    base = _shop_base(config)
    async with client(headers={"X-Shopify-Access-Token": secrets.get("access_token", "")}) as c:
        customers = await _paginate(c, f"{base}/customers.json", "Shopify", "customers", {"limit": 250})
        orders = await _paginate(c, f"{base}/orders.json", "Shopify", "orders", {"limit": 250, "status": "any"})
    stats = {"customers_created": 0, "customers_updated": 0, "orders_created": 0, "orders_updated": 0}
    by_id: dict[str, Customer] = {}
    for sc in customers:
        name = " ".join(x for x in (sc.get("first_name"), sc.get("last_name")) if x) or sc.get("email") or "Customer"
        cust, created = await _upsert_customer(
            db, org_id, f"shopify:{sc['id']}", name=name, email=sc.get("email"), phone=sc.get("phone")
        )
        by_id[str(sc["id"])] = cust
        stats["customers_created" if created else "customers_updated"] += 1
    for so in orders:
        sc = so.get("customer") or {}
        cust = by_id.get(str(sc.get("id"))) if sc else None
        if cust is None and sc:
            name = " ".join(x for x in (sc.get("first_name"), sc.get("last_name")) if x) or "Customer"
            cust, _ = await _upsert_customer(db, org_id, f"shopify:{sc['id']}", name=name, email=sc.get("email"))
        if cust is None:
            continue
        number = f"SHOP-{str(so.get('name') or so['id']).lstrip('#')}"
        fulfil = next(iter(so.get("fulfillments") or []), {})
        values = dict(
            customer_id=cust.id,
            status=_shopify_status(so),
            total_amount=_money(so.get("total_price")),
            currency=(so.get("currency") or "USD")[:3],
            line_items=[
                {
                    "sku": li.get("sku"),
                    "name": li.get("title"),
                    "quantity": li.get("quantity", 1),
                    "unit_price": str(_money(li.get("price"))),
                }
                for li in so.get("line_items") or []
            ],
            payment_transaction_ids=[str(so["id"])],
            carrier=fulfil.get("tracking_company"),
            tracking_number=fulfil.get("tracking_number"),
            placed_at=_dt(so.get("created_at")) or datetime.now(UTC),
            shipped_at=_dt(fulfil.get("created_at")),
        )
        o = await db.scalar(select(Order).where(Order.organization_id == org_id, Order.order_number == number))
        if o is None:
            db.add(Order(organization_id=org_id, order_number=number, **values))
            stats["orders_created"] += 1
        else:
            for k, v in values.items():
                setattr(o, k, v)
            stats["orders_updated"] += 1
    await db.flush()
    return stats


# ------------------------------------------------------------------ HubSpot


async def hubspot_test(config: dict, secrets: dict) -> dict:
    async with client(headers={"Authorization": f"Bearer {secrets.get('access_token', '')}"}) as c:
        await _get(c, "https://api.hubapi.com/crm/v3/objects/contacts", "HubSpot", params={"limit": 1})
    return {"ok": True, "detail": "Connected to HubSpot (contacts readable)"}


async def hubspot_sync(db: AsyncSession, org_id: uuid.UUID, config: dict, secrets: dict) -> dict:
    stats = {"customers_created": 0, "customers_updated": 0}
    after = None
    async with client(headers={"Authorization": f"Bearer {secrets.get('access_token', '')}"}) as c:
        for _ in range(MAX_PAGES):
            params = {"limit": 100, "properties": "email,firstname,lastname,phone"}
            if after:
                params["after"] = after
            r = await _get(c, "https://api.hubapi.com/crm/v3/objects/contacts", "HubSpot", params=params)
            data = r.json()
            for ct in data.get("results", []):
                p = ct.get("properties") or {}
                name = " ".join(x for x in (p.get("firstname"), p.get("lastname")) if x) or p.get("email") or "Contact"
                _, created = await _upsert_customer(
                    db, org_id, f"hubspot:{ct['id']}", name=name, email=p.get("email"), phone=p.get("phone")
                )
                stats["customers_created" if created else "customers_updated"] += 1
            after = ((data.get("paging") or {}).get("next") or {}).get("after")
            if not after:
                break
    return stats


# ------------------------------------------------------------------ Email (SMTP out, webhook in)


def _smtp_login(config: dict, secrets: dict) -> None:
    host, port = config.get("smtp_host", ""), int(config.get("smtp_port") or 587)
    if not host:
        raise IntegrationError("SMTP host is required")
    try:
        cls = smtplib.SMTP_SSL if port == 465 else smtplib.SMTP
        with cls(host, port, timeout=10) as s:
            if port != 465:
                s.starttls()
            if config.get("smtp_username"):
                s.login(config["smtp_username"], secrets.get("smtp_password", ""))
    except smtplib.SMTPAuthenticationError as exc:
        raise IntegrationError("The mail server rejected the username or password") from exc
    except (OSError, smtplib.SMTPException) as exc:
        raise IntegrationError(f"Couldn't connect to {host}:{port}: {type(exc).__name__}") from exc


async def email_test(config: dict, secrets: dict) -> dict:
    await _public(config.get("smtp_host") or "")
    await asyncio.to_thread(_smtp_login, config, secrets)
    return {"ok": True, "detail": f"Signed in to {config.get('smtp_host')}"}


def send_email(config: dict, secrets: dict, *, to: str, subject: str, body: str, in_reply_to: str | None = None) -> str:
    from email.message import EmailMessage
    from email.utils import make_msgid

    msg = EmailMessage()
    msg["From"] = config.get("from_address") or config.get("smtp_username")
    msg["To"] = to
    msg["Subject"] = subject
    mid = make_msgid(domain=(config.get("from_address") or "resolveai.local").split("@")[-1])
    msg["Message-ID"] = mid
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    msg.set_content(body)
    port = int(config.get("smtp_port") or 587)
    cls = smtplib.SMTP_SSL if port == 465 else smtplib.SMTP
    with cls(config["smtp_host"], port, timeout=15) as s:
        if port != 465:
            s.starttls()
        if config.get("smtp_username"):
            s.login(config["smtp_username"], secrets.get("smtp_password", ""))
        s.send_message(msg)
    return mid


# ------------------------------------------------------------------ Generic REST commerce


async def _public(host: str) -> None:
    from app.integrations.netguard import BlockedHost, assert_public_host

    try:
        await assert_public_host(host)
    except BlockedHost as exc:
        raise IntegrationError(str(exc)) from None


async def rest_test(config: dict, secrets: dict) -> dict:
    base = (config.get("base_url") or "").rstrip("/")
    if not base.startswith(("https://", "http://")):
        raise IntegrationError("Base URL must start with https://")
    await _public(base)
    async with client(headers={"Authorization": f"Bearer {secrets.get('api_key', '')}"}) as c:
        await _get(c, f"{base}{config.get('health_path') or '/health'}", "The REST API")
    return {"ok": True, "detail": "The API answered the health check"}


PROVIDERS: dict[str, Provider] = {
    "shopify": Provider(
        "shopify",
        "Shopify",
        "ecommerce",
        "Import customers and orders so the AI can answer order questions.",
        [
            FieldSpec("shop_domain", "Shop domain", placeholder="your-store.myshopify.com"),
            FieldSpec(
                "access_token",
                "Admin API access token",
                secret=True,
                help="From a custom app with read_customers and read_orders scopes.",
            ),
        ],
        can_sync=True,
        test=shopify_test,
        sync=shopify_sync,
    ),
    "hubspot": Provider(
        "hubspot",
        "HubSpot",
        "crm",
        "Import contacts as customers.",
        [
            FieldSpec(
                "access_token",
                "Private app access token",
                secret=True,
                help="Private app with the crm.objects.contacts.read scope.",
            )
        ],
        can_sync=True,
        test=hubspot_test,
        sync=hubspot_sync,
    ),
    "email": Provider(
        "email",
        "Email",
        "email",
        "Receive support emails as conversations and send replies by SMTP.",
        [
            FieldSpec("smtp_host", "SMTP host", placeholder="smtp.example.com"),
            FieldSpec("smtp_port", "SMTP port", placeholder="587"),
            FieldSpec("smtp_username", "SMTP username", required=False),
            FieldSpec("from_address", "From address", placeholder="support@example.com"),
            FieldSpec("smtp_password", "SMTP password", secret=True, required=False),
        ],
        test=email_test,
    ),
    "rest_commerce": Provider(
        "rest_commerce",
        "REST API",
        "ecommerce",
        "Your own order system behind the documented REST contract; the AI's order tools call it live.",
        [
            FieldSpec("base_url", "Base URL", placeholder="https://api.example.com"),
            FieldSpec("health_path", "Health check path", required=False, placeholder="/health"),
            FieldSpec("api_key", "API key", secret=True),
        ],
        test=rest_test,
    ),
}
PLANNED = [
    {"key": "stripe", "name": "Stripe", "category": "payments", "description": "Payment and refund status."},
    {"key": "slack", "name": "Slack", "category": "communication", "description": "Escalation alerts in a channel."},
    {
        "key": "website_crawler",
        "name": "Website pages",
        "category": "knowledge",
        "description": "Import help-center pages.",
    },
]
CATEGORIES = {
    "ecommerce": "E-commerce",
    "crm": "CRM",
    "email": "Email",
    "communication": "Communication",
    "payments": "Payments",
    "knowledge": "Knowledge sources",
}
