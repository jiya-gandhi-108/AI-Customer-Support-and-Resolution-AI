"""Commerce platform abstraction. Tools talk to an adapter, never to a platform directly."""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Protocol


@dataclass
class OrderInfo:
    order_number: str
    customer_ref: str  # adapter-specific customer id (our customer UUID for the mock)
    status: str
    total_amount: Decimal
    refunded_amount: Decimal
    currency: str
    placed_at: datetime
    line_items: list[dict] = field(default_factory=list)
    shipped_at: datetime | None = None
    estimated_delivery_at: datetime | None = None
    delivered_at: datetime | None = None
    carrier: str | None = None
    tracking_number: str | None = None
    payment_transaction_ids: list[str] = field(default_factory=list)


@dataclass
class TrackingInfo:
    order_number: str
    carrier: str | None
    tracking_number: str | None
    status: str
    estimated_delivery_at: datetime | None
    delivered_at: datetime | None
    events: list[dict] = field(default_factory=list)  # [{"at": iso, "status": ..., "location": ...}]


@dataclass
class RequestReceipt:
    external_ref: str
    status: str  # submitted | completed


class CommerceAdapter(Protocol):
    name: str

    async def get_order(self, order_number: str) -> OrderInfo | None: ...

    async def get_tracking(self, order_number: str) -> TrackingInfo | None: ...

    async def create_refund(
        self, order_number: str, amount: Decimal, reason: str, idempotency_key: str
    ) -> RequestReceipt: ...

    async def create_return(
        self, order_number: str, items: list[dict], reason: str, idempotency_key: str
    ) -> RequestReceipt: ...

    async def get_return(self, external_ref: str) -> dict | None: ...


class CommerceError(Exception):
    pass
