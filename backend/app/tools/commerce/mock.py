"""Mock commerce adapter backed by ResolveAI's own order tables (demo and development).

Tracking events are derived deterministically from the order's timestamps and status, so they are consistent
with the order record and reproducible.
"""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CommerceRequest, Order
from app.models.enums import OrderStatus
from app.tools.commerce.base import OrderInfo, RequestReceipt, TrackingInfo


class MockCommerceAdapter:
    name = "mock"

    def __init__(self, db: AsyncSession, organization_id: uuid.UUID):
        self.db, self.org = db, organization_id

    async def _order(self, order_number: str) -> Order | None:
        return await self.db.scalar(
            select(Order).where(
                Order.organization_id == self.org, func.upper(Order.order_number) == order_number.upper()
            )
        )

    async def get_order(self, order_number: str) -> OrderInfo | None:
        o = await self._order(order_number)
        if o is None:
            return None
        return OrderInfo(
            order_number=o.order_number,
            customer_ref=str(o.customer_id),
            status=o.status.value,
            total_amount=o.total_amount,
            refunded_amount=o.refunded_amount,
            currency=o.currency,
            placed_at=o.placed_at,
            line_items=o.line_items,
            shipped_at=o.shipped_at,
            estimated_delivery_at=o.estimated_delivery_at,
            delivered_at=o.delivered_at,
            carrier=o.carrier,
            tracking_number=o.tracking_number,
            payment_transaction_ids=o.payment_transaction_ids,
        )

    async def get_tracking(self, order_number: str) -> TrackingInfo | None:
        o = await self._order(order_number)
        if o is None:
            return None
        events = list(o.tracking_events or [])
        if not events:
            events.append({"at": o.placed_at.isoformat(), "status": "order_placed", "location": None})
            if o.shipped_at:
                events.append(
                    {"at": o.shipped_at.isoformat(), "status": "picked_up_by_carrier", "location": "Warehouse"}
                )
                if o.status in (
                    OrderStatus.IN_TRANSIT,
                    OrderStatus.OUT_FOR_DELIVERY,
                    OrderStatus.DELIVERED,
                    OrderStatus.DELAYED,
                    OrderStatus.LOST,
                ):
                    events.append(
                        {
                            "at": (o.shipped_at + timedelta(days=1)).isoformat(),
                            "status": "in_transit",
                            "location": "Regional hub",
                        }
                    )
                if o.status == OrderStatus.DELAYED:
                    events.append(
                        {
                            "at": (o.shipped_at + timedelta(days=3)).isoformat(),
                            "status": "delayed",
                            "location": "Regional hub",
                            "detail": "Carrier reported a delay",
                        }
                    )
                if o.status == OrderStatus.LOST:
                    events.append(
                        {
                            "at": (o.shipped_at + timedelta(days=5)).isoformat(),
                            "status": "exception",
                            "location": None,
                            "detail": "Carrier cannot locate the parcel",
                        }
                    )
                if o.delivered_at:
                    events.append(
                        {"at": o.delivered_at.isoformat(), "status": "delivered", "location": "Customer address"}
                    )
        return TrackingInfo(
            order_number=o.order_number,
            carrier=o.carrier,
            tracking_number=o.tracking_number,
            status=o.status.value,
            estimated_delivery_at=o.estimated_delivery_at,
            delivered_at=o.delivered_at,
            events=events,
        )

    async def create_refund(
        self, order_number: str, amount: Decimal, reason: str, idempotency_key: str
    ) -> RequestReceipt:
        o = await self._order(order_number)
        o.refunded_amount = (o.refunded_amount or Decimal("0")) + amount
        if o.refunded_amount >= o.total_amount:
            o.status = OrderStatus.REFUNDED
        return RequestReceipt(
            external_ref=f"mock_rf_{uuid.uuid5(uuid.NAMESPACE_URL, idempotency_key).hex[:12]}", status="completed"
        )

    async def create_return(
        self, order_number: str, items: list[dict], reason: str, idempotency_key: str
    ) -> RequestReceipt:
        return RequestReceipt(
            external_ref=f"mock_rt_{uuid.uuid5(uuid.NAMESPACE_URL, idempotency_key).hex[:12]}", status="submitted"
        )

    async def get_return(self, external_ref: str) -> dict | None:
        req = await self.db.scalar(
            select(CommerceRequest).where(
                CommerceRequest.organization_id == self.org, CommerceRequest.external_ref == external_ref
            )
        )
        if req is None:
            return None
        age = datetime.now(UTC) - req.created_at
        # Simulated label → transit → received lifecycle for demos.
        stage = "label_sent" if age < timedelta(days=2) else "in_transit" if age < timedelta(days=5) else "received"
        return {"external_ref": external_ref, "status": stage, "created_at": req.created_at.isoformat()}
