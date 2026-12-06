"""Generic REST commerce adapter for an external sandbox (contract in docs/commerce-sandbox.md)."""

from datetime import datetime
from decimal import Decimal

import httpx

from app.tools.commerce.base import CommerceError, OrderInfo, RequestReceipt, TrackingInfo


def _dt(v: str | None) -> datetime | None:
    return datetime.fromisoformat(v.replace("Z", "+00:00")) if v else None


class RestCommerceAdapter:
    name = "rest"

    def __init__(
        self, base_url: str, api_key: str, *, transport: httpx.AsyncBaseTransport | None = None, timeout: float = 10.0
    ):
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            transport=transport,
            headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _get(self, path: str) -> dict | None:
        try:
            r = await self._client.get(path)
        except httpx.HTTPError as exc:
            raise CommerceError(f"sandbox unreachable: {type(exc).__name__}") from exc
        if r.status_code == 404:
            return None
        if r.status_code >= 400:
            raise CommerceError(f"sandbox returned {r.status_code}")
        return r.json()

    async def _post(self, path: str, body: dict, idempotency_key: str) -> dict:
        try:
            r = await self._client.post(path, json=body, headers={"Idempotency-Key": idempotency_key})
        except httpx.HTTPError as exc:
            raise CommerceError(f"sandbox unreachable: {type(exc).__name__}") from exc
        if r.status_code >= 400:
            raise CommerceError(f"sandbox returned {r.status_code}: {r.text[:200]}")
        return r.json()

    async def get_order(self, order_number: str) -> OrderInfo | None:
        d = await self._get(f"/orders/{order_number}")
        if d is None:
            return None
        return OrderInfo(
            order_number=d["order_number"],
            customer_ref=str(d["customer_id"]),
            status=d["status"],
            total_amount=Decimal(str(d["total_amount"])),
            refunded_amount=Decimal(str(d.get("refunded_amount", 0))),
            currency=d.get("currency", "USD"),
            placed_at=_dt(d["placed_at"]),
            line_items=d.get("line_items", []),
            shipped_at=_dt(d.get("shipped_at")),
            estimated_delivery_at=_dt(d.get("estimated_delivery_at")),
            delivered_at=_dt(d.get("delivered_at")),
            carrier=d.get("carrier"),
            tracking_number=d.get("tracking_number"),
            payment_transaction_ids=d.get("payment_transaction_ids", []),
        )

    async def get_tracking(self, order_number: str) -> TrackingInfo | None:
        d = await self._get(f"/orders/{order_number}/tracking")
        if d is None:
            return None
        return TrackingInfo(
            order_number=order_number,
            carrier=d.get("carrier"),
            tracking_number=d.get("tracking_number"),
            status=d["status"],
            estimated_delivery_at=_dt(d.get("estimated_delivery_at")),
            delivered_at=_dt(d.get("delivered_at")),
            events=d.get("events", []),
        )

    async def create_refund(
        self, order_number: str, amount: Decimal, reason: str, idempotency_key: str
    ) -> RequestReceipt:
        d = await self._post(
            "/refunds", {"order_number": order_number, "amount": str(amount), "reason": reason}, idempotency_key
        )
        return RequestReceipt(external_ref=d["id"], status=d.get("status", "submitted"))

    async def create_return(
        self, order_number: str, items: list[dict], reason: str, idempotency_key: str
    ) -> RequestReceipt:
        d = await self._post(
            "/returns", {"order_number": order_number, "items": items, "reason": reason}, idempotency_key
        )
        return RequestReceipt(external_ref=d["id"], status=d.get("status", "submitted"))

    async def get_return(self, external_ref: str) -> dict | None:
        return await self._get(f"/returns/{external_ref}")
