import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest

from app.models.enums import OrderStatus
from app.tools.commerce.base import OrderInfo
from app.tools.commerce.rest import RestCommerceAdapter
from app.tools.policy import auto_refund_allowed, refund_eligibility, return_eligibility, return_window_for
from tests.helpers import add_member, make_customer, signup

NOW = datetime(2026, 12, 6, tzinfo=UTC)


def order(status="delivered", delivered_days=5, total="100.00", refunded="0", txns=1, eta_days_ago=None):
    return OrderInfo(
        order_number="ORD-1",
        customer_ref="c",
        status=status,
        total_amount=Decimal(total),
        refunded_amount=Decimal(refunded),
        currency="USD",
        placed_at=NOW - timedelta(days=delivered_days + 5),
        delivered_at=NOW - timedelta(days=delivered_days) if status == "delivered" else None,
        estimated_delivery_at=NOW - timedelta(days=eta_days_ago) if eta_days_ago is not None else None,
        payment_transaction_ids=[f"t{i}" for i in range(txns)],
        line_items=[{"sku": "HUB", "name": "Hub"}],
    )


@pytest.mark.parametrize(
    "o,reason,eligible,rule",
    [
        (order(delivered_days=5), "refund", True, "within_return_window"),
        (order(delivered_days=40), "refund", False, "outside_return_window"),
        (order(delivered_days=20), "damaged_product", True, "damage_or_wrong_item"),
        (order(status="lost"), "missing_delivery", True, "lost_in_transit"),
        (order(status="in_transit", eta_days_ago=2), "delayed_delivery", False, "not_yet_delivered"),
        (order(status="in_transit", eta_days_ago=10), "delayed_delivery", True, "severely_late"),
        (order(txns=2), "duplicate_payment", True, "duplicate_charge"),
        (order(txns=1), "duplicate_payment", False, "single_charge"),
        (order(refunded="100.00"), "refund", False, "already_refunded"),
        (order(status="cancelled"), "refund", False, "cancelled"),
    ],
)
def test_refund_eligibility_rules(o, reason, eligible, rule):
    e = refund_eligibility(o, reason, now=NOW)
    assert (e.eligible, e.rule) == (eligible, rule)
    assert e.requires_approval is True


def test_partial_refund_cap_and_return_windows():
    assert refund_eligibility(order(refunded="30.00"), "refund", now=NOW).max_amount == Decimal("70.00")
    o = order(delivered_days=20)
    assert return_window_for(o, {"HUB": 14}) == 14
    assert not return_eligibility(o, now=NOW, return_window_days=14).eligible
    assert return_eligibility(order(delivered_days=3), now=NOW).eligible


def test_auto_refund_is_opt_in_and_narrow():
    assert not auto_refund_allowed({}, Decimal("10"), "lost_in_transit")
    s = {"auto_refund_max_amount": 50}
    assert auto_refund_allowed(s, Decimal("49"), "lost_in_transit")
    assert not auto_refund_allowed(s, Decimal("51"), "lost_in_transit")
    assert not auto_refund_allowed(s, Decimal("10"), "within_return_window")


async def test_rest_adapter_maps_sandbox_contract():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.path, req.headers.get("Idempotency-Key"), req.headers.get("Authorization")))
        if req.url.path == "/api/orders/ORD-9":
            return httpx.Response(
                200,
                json={
                    "order_number": "ORD-9",
                    "customer_id": "C-77",
                    "status": "delivered",
                    "total_amount": "59.00",
                    "placed_at": "2026-11-01T10:00:00Z",
                    "delivered_at": "2026-11-04T10:00:00Z",
                    "payment_transaction_ids": ["p1"],
                },
            )
        if req.url.path == "/api/refunds":
            assert json.loads(req.content)["amount"] == "59.00"
            return httpx.Response(201, json={"id": "rf_123", "status": "submitted"})
        return httpx.Response(404)

    a = RestCommerceAdapter("https://sandbox.example.com/api", "sk_test", transport=httpx.MockTransport(handler))
    o = await a.get_order("ORD-9")
    assert o.customer_ref == "C-77" and o.total_amount == Decimal("59.00") and o.delivered_at.day == 4
    assert await a.get_order("ORD-404") is None
    r = await a.create_refund("ORD-9", Decimal("59.00"), "damaged", "key-1")
    assert r.external_ref == "rf_123"
    assert seen[-1] == ("POST", "/api/refunds", "key-1", "Bearer sk_test")
    await a.aclose()


# ------------------------------------------------------------------------------------------- API


async def seed_order(workspace_id: str, customer_id: str, number: str, **kw) -> None:
    from app.db.session import get_sessionmaker
    from app.models import Order

    async with get_sessionmaker()() as db:
        db.add(
            Order(
                organization_id=uuid.UUID(workspace_id),
                customer_id=uuid.UUID(customer_id),
                order_number=number,
                status=kw.get("status", OrderStatus.DELIVERED),
                total_amount=Decimal(kw.get("total", "80.00")),
                placed_at=datetime.now(UTC) - timedelta(days=10),
                shipped_at=datetime.now(UTC) - timedelta(days=9),
                delivered_at=datetime.now(UTC) - timedelta(days=kw.get("delivered_days", 3)),
                carrier="UPS",
                tracking_number="TRK1",
                payment_transaction_ids=kw.get("txns", ["txn_a1b2c3d4"]),
                line_items=[{"sku": "LH-LAMP-01", "name": "Arc Floor Lamp", "quantity": 1, "unit_price": "80.00"}],
            )
        )
        await db.commit()


async def run(client, acc, name, args, conversation_id=None, customer_id=None, key=None):
    body = {"arguments": args, "conversation_id": conversation_id, "customer_id": customer_id}
    headers = {**acc.headers, **({"Idempotency-Key": key} if key else {})}
    return await client.post(f"/api/tools/{name}/execute", json=body, headers=headers)


async def test_read_tools_are_scoped_to_customer_and_tenant(client):
    a = await signup(client, "Alpha Co")
    b = await signup(client, "Beta Co")
    c1, c2 = await make_customer(client, a, "One"), await make_customer(client, a, "Two")
    await seed_order(a.workspace_id, c1["id"], "ORD-71001")
    r = (await run(client, a, "get_tracking_information", {"order_number": "ORD-71001"}, customer_id=c1["id"])).json()
    assert r["status"] == "succeeded" and r["result"]["carrier"] == "UPS"
    assert [e["status"] for e in r["result"]["events"]][-1] == "delivered"
    r = (await run(client, a, "get_order_status", {"order_number": "ORD-71001"}, customer_id=c2["id"])).json()
    assert r["status"] == "failed" and "different customer" in r["error"]
    cb = await make_customer(client, b)
    r = (await run(client, b, "get_order_status", {"order_number": "ORD-71001"}, customer_id=cb["id"])).json()
    assert r["status"] == "failed" and "not found" in r["error"]
    r = (await run(client, a, "get_order_status", {"order_number": "bad id!"}, customer_id=c1["id"])).json()
    assert r["status"] == "blocked" and "invalid arguments" in r["error"]
    tools = (await client.get("/api/tools", headers=a.headers)).json()
    assert len(tools) == 21 and {t["name"] for t in tools if not t["read_only"] and t["approval"] == "policy"} == {
        "create_refund_request"
    }


async def test_refund_requires_approval_by_a_different_authorized_person(client):
    owner = await signup(client)
    agent = await add_member(client, owner, "support_agent", "Arun")
    manager = await add_member(client, owner, "support_manager", "Mia")
    cust = await make_customer(client, owner)
    await seed_order(owner.workspace_id, cust["id"], "ORD-72001", total="80.00")
    conv = (
        await client.post(
            "/api/conversations", json={"customer_id": cust["id"], "first_message": "Hi"}, headers=owner.headers
        )
    ).json()

    r = (
        await run(
            client,
            agent,
            "create_refund_request",
            {"order_number": "ORD-72001", "reason": "damaged_product"},
            conversation_id=conv["id"],
        )
    ).json()
    assert r["status"] == "awaiting_approval" and r["approval_request_id"]
    again = (
        await run(
            client,
            agent,
            "create_refund_request",
            {"order_number": "ORD-72001", "reason": "damaged_product"},
            conversation_id=conv["id"],
        )
    ).json()
    assert again["reused"] and again["approval_request_id"] == r["approval_request_id"]  # idempotent

    pending = (await client.get("/api/approvals", headers=manager.headers)).json()
    assert len(pending) == 1 and pending[0]["risk_level"] == "medium"
    assert pending[0]["evidence"]["eligibility"]["rule"] == "damage_or_wrong_item"
    aid = r["approval_request_id"]
    assert (await client.post(f"/api/approvals/{aid}/approve", json={}, headers=agent.headers)).status_code == 403
    ok = await client.post(
        f"/api/approvals/{aid}/approve", json={"note": "Photos confirm damage"}, headers=manager.headers
    )
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    assert (await client.post(f"/api/approvals/{aid}/approve", json={}, headers=owner.headers)).status_code == 409

    calls = (await client.get("/api/tool-calls", params={"conversation_id": conv["id"]}, headers=owner.headers)).json()
    refund = next(c for c in calls if c["tool_name"] == "create_refund_request")
    assert refund["status"] == "succeeded" and refund["result"]["amount"] == "80.00"
    r = (
        await run(client, agent, "check_refund_eligibility", {"order_number": "ORD-72001"}, customer_id=cust["id"])
    ).json()
    assert r["result"]["eligible"] is False and r["result"]["rule"] == "already_refunded"


async def test_ineligible_refund_is_blocked_and_rejection_needs_reason(client):
    owner = await signup(client)
    manager = await add_member(client, owner, "support_manager")
    cust = await make_customer(client, owner)
    await seed_order(owner.workspace_id, cust["id"], "ORD-73001", delivered_days=60)
    await seed_order(owner.workspace_id, cust["id"], "ORD-73002", delivered_days=2)
    r = (
        await run(
            client,
            owner,
            "create_refund_request",
            {"order_number": "ORD-73001", "reason": "refund"},
            customer_id=cust["id"],
        )
    ).json()
    assert r["status"] == "blocked" and "return window" in r["error"]
    r = (
        await run(
            client,
            owner,
            "create_refund_request",
            {"order_number": "ORD-73002", "reason": "refund", "amount": "500"},
            customer_id=cust["id"],
        )
    ).json()
    assert r["status"] == "blocked" and "exceeds" in r["error"]
    r = (
        await run(
            client,
            owner,
            "create_refund_request",
            {"order_number": "ORD-73002", "reason": "refund"},
            customer_id=cust["id"],
        )
    ).json()
    aid = r["approval_request_id"]
    assert (await client.post(f"/api/approvals/{aid}/reject", json={}, headers=manager.headers)).status_code == 400
    rj = await client.post(f"/api/approvals/{aid}/reject", json={"note": "Customer withdrew"}, headers=manager.headers)
    assert rj.json()["status"] == "rejected"
    # The owner requested it, so the owner can never self-approve.
    r2 = (
        await run(
            client,
            owner,
            "create_refund_request",
            {"order_number": "ORD-73002", "reason": "damaged_product"},
            customer_id=cust["id"],
        )
    ).json()
    assert (
        await client.post(f"/api/approvals/{r2['approval_request_id']}/approve", json={}, headers=owner.headers)
    ).status_code == 403


async def test_return_and_status_and_viewer_denied(client):
    owner = await signup(client)
    viewer = await add_member(client, owner, "viewer")
    cust = await make_customer(client, owner)
    await seed_order(owner.workspace_id, cust["id"], "ORD-74001", delivered_days=4)
    r = (
        await run(
            client,
            owner,
            "initiate_return_request",
            {"order_number": "ORD-74001", "reason": "Does not fit"},
            customer_id=cust["id"],
        )
    ).json()
    assert r["status"] == "succeeded" and r["result"]["external_ref"].startswith("mock_rt_")
    s = (await run(client, owner, "check_return_status", {"order_number": "ORD-74001"}, customer_id=cust["id"])).json()
    assert s["result"]["found"] and s["result"]["status"] == "label_sent"
    assert (
        await run(client, viewer, "get_order_status", {"order_number": "ORD-74001"}, customer_id=cust["id"])
    ).status_code == 403


async def test_ai_actor_rules(client):
    """The AI may only use allowed tools, only on verified identifiers; auto-refund is opt-in."""
    from app.db.session import get_sessionmaker
    from app.models.enums import ToolCallStatus
    from app.tools.registry import ToolContext, execute_tool

    owner = await signup(client)
    cust = await make_customer(client, owner)
    await seed_order(owner.workspace_id, cust["id"], "ORD-75001", total="40.00")
    org, cid = uuid.UUID(owner.workspace_id), uuid.UUID(cust["id"])
    async with get_sessionmaker()() as db:
        ctx = ToolContext(db=db, organization_id=org, actor="ai", customer_id=cid, verified={})
        out = await execute_tool(ctx, "get_order_status", {"order_number": "ORD-75001"})
        assert out.status == ToolCallStatus.BLOCKED and "not been verified" in out.error
        ctx.verified = {"order_id": {"ORD-75001"}}
        assert (
            await execute_tool(ctx, "get_order_status", {"order_number": "ORD-75001"})
        ).status == ToolCallStatus.SUCCEEDED
        out = await execute_tool(ctx, "resolve_ticket", {"ticket_id": str(uuid.uuid4())})
        assert out.status == ToolCallStatus.BLOCKED and "not allowed" in out.error
        out = await execute_tool(
            ctx, "create_refund_request", {"order_number": "ORD-75001", "reason": "damaged_product"}
        )
        assert out.status == ToolCallStatus.AWAITING_APPROVAL
        ctx.org_settings = {"ai": {"auto_refund_max_amount": 50}}
        out = await execute_tool(
            ctx,
            "create_refund_request",
            {"order_number": "ORD-75001", "reason": "damaged_product"},
            idempotency_key="auto-refund-test",
        )
        assert out.status == ToolCallStatus.SUCCEEDED and out.result["status"] == "completed"
        await db.rollback()
