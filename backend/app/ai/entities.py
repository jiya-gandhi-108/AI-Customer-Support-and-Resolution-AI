"""Deterministic entity extraction and verification.

LLM-extracted entities are merged with regex matches, canonicalized, and then VERIFIED against the
workspace's own records. Nothing downstream may act on an entity whose `verified` flag is False.
"""

import re
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.schemas import Entity, VerifiedEntity
from app.models import Order, Subscription

ORDER_RE = re.compile(r"\b(?:ord(?:er)?[\s#:-]*)?(\d{4,8})\b|\b(ORD[-\s]?\d{3,10})\b", re.IGNORECASE)
STRICT_ORDER_RE = re.compile(r"\bORD[-\s#]?(\d{3,10})\b", re.IGNORECASE)
ORDER_HINT_RE = re.compile(
    r"\b(?:order|ordr|oder|odr|pedido|commande|bestellung)\s*(?:no\.?|number|#|num)?\s*[:#-]?\s*(\d{4,8})\b",
    re.IGNORECASE,
)
TXN_RE = re.compile(r"\b(txn_[a-z0-9]{6,32}|TXN[-_]?[A-Z0-9]{6,20})\b", re.IGNORECASE)
SUB_RE = re.compile(r"\b(SUB[-_]?\d{3,10})\b", re.IGNORECASE)
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
AMOUNT_RE = re.compile(
    r"(?:(?:[$€£₹]|rs\.?|inr|usd|eur)\s?(\d+(?:[.,]\d{1,2})?))|(?:(\d+(?:[.,]\d{1,2})?)\s?(?:usd|eur|dollars|euros|rupees|rs))",
    re.IGNORECASE,
)
ISO_DATE_RE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
REL_DATE = {"today": 0, "yesterday": 1, "yday": 1, "kal": 1, "ayer": 1, "hier": 1, "gestern": 1, "ontem": 1}


def canonical_order(value: str) -> str | None:
    m = STRICT_ORDER_RE.search(value) or re.fullmatch(r"\s*#?(\d{4,8})\s*", value)
    if not m:
        return None
    return f"ORD-{m.group(1)}"


def regex_entities(text: str, *, today: date | None = None) -> list[Entity]:
    """High-precision patterns; numbers alone count as order IDs only next to an order keyword."""
    today = today or datetime.now(UTC).date()
    found: list[Entity] = []
    seen: set[tuple[str, str]] = set()

    def add(t: str, value: str, norm: str | None) -> None:
        key = (t, norm or value)
        if key not in seen:
            seen.add(key)
            found.append(Entity(type=t, value=value, normalized=norm))  # type: ignore[arg-type]

    for m in STRICT_ORDER_RE.finditer(text):
        add("order_id", m.group(0), f"ORD-{m.group(1)}")
    for m in ORDER_HINT_RE.finditer(text):
        add("order_id", m.group(1), f"ORD-{m.group(1)}")
    for m in TXN_RE.finditer(text):
        add("transaction_id", m.group(1), m.group(1))
    for m in SUB_RE.finditer(text):
        add("subscription_id", m.group(1), m.group(1).upper().replace("_", "-"))
    for m in EMAIL_RE.finditer(text):
        add("email", m.group(0), m.group(0).lower())
    for m in AMOUNT_RE.finditer(text):
        raw = m.group(1) or m.group(2)
        try:
            add("amount", m.group(0).strip(), str(Decimal(raw.replace(",", "."))))
        except InvalidOperation:
            pass
    for m in ISO_DATE_RE.finditer(text):
        add("date", m.group(0), m.group(0))
    for word, days in REL_DATE.items():
        if re.search(rf"\b{word}\b", text, re.IGNORECASE):
            add("date", word, (today - timedelta(days=days)).isoformat())
    return found


def merge_entities(llm: list[Entity], regex: list[Entity]) -> list[Entity]:
    """Union; regex canonical forms win for identifiers. LLM-only identifiers must still pass format checks."""
    out: dict[tuple[str, str], Entity] = {}
    for e in regex:
        out[(e.type, (e.normalized or e.value).upper())] = e
    for e in llm:
        norm = e.normalized or e.value
        if e.type == "order_id":
            norm = canonical_order(e.value) or canonical_order(norm or "")
            if not norm:
                continue  # malformed order reference from the model: drop rather than guess
            e = Entity(type="order_id", value=e.value, normalized=norm)
        key = (e.type, (norm or e.value).upper())
        out.setdefault(key, e)
    return list(out.values())


async def verify_entities(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    customer_id: uuid.UUID,
    entities: list[Entity],
    source: str = "message",
) -> list[VerifiedEntity]:
    """Check identifiers against THIS workspace's records and THIS customer. Cross-tenant IDs never verify."""
    out: list[VerifiedEntity] = []
    for e in entities:
        norm = e.normalized or e.value
        verified, reason, record_id = False, None, None
        if e.type == "order_id":
            order = await db.scalar(
                select(Order).where(
                    Order.organization_id == organization_id, func.upper(Order.order_number) == norm.upper()
                )
            )
            if order is None:
                reason = "no such order in this workspace"
            elif order.customer_id != customer_id:
                reason = "order belongs to a different customer"
            else:
                verified, reason, record_id = True, f"order status {order.status.value}", str(order.id)
        elif e.type == "subscription_id":
            sub = await db.scalar(
                select(Subscription).where(
                    Subscription.organization_id == organization_id,
                    func.upper(Subscription.subscription_number) == norm.upper(),
                )
            )
            if sub is None:
                reason = "no such subscription in this workspace"
            elif sub.customer_id != customer_id:
                reason = "subscription belongs to a different customer"
            else:
                verified, reason, record_id = True, f"subscription {sub.status.value}", str(sub.id)
        elif e.type == "transaction_id":
            order = await db.scalar(
                select(Order).where(
                    Order.organization_id == organization_id,
                    Order.customer_id == customer_id,
                    Order.payment_transaction_ids.any(norm),
                )
            )
            if order:
                verified, reason, record_id = True, f"payment on {order.order_number}", str(order.id)
            else:
                reason = "transaction not found for this customer"
        else:
            # Free-form values (amounts, dates, emails, product names) are informational, never authoritative.
            reason = "informational; not used to authorize actions"
        out.append(
            VerifiedEntity(
                type=e.type,
                value=e.value,
                normalized=norm,
                verified=verified,
                source=source,  # type: ignore[arg-type]
                reason=reason,
                record_id=record_id,
            )
        )
    return out
