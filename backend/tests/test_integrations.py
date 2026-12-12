"""Phase 8: integrations — Shopify, HubSpot, email, REST — with encrypted credentials and honest status."""

import json

import httpx
import pytest

from app.integrations import providers
from tests.helpers import add_member, make_customer, signup


def shopify_handler(request: httpx.Request) -> httpx.Response:
    if request.headers.get("X-Shopify-Access-Token") != "shpat_good_token_1234":
        return httpx.Response(401, json={"errors": "Invalid API key"})
    path = request.url.path
    if path.endswith("/shop.json"):
        return httpx.Response(200, json={"shop": {"name": "Lumen Home"}})
    if path.endswith("/customers.json"):
        if request.url.params.get("page_info") == "2":
            return httpx.Response(200, json={"customers": [{"id": 2, "first_name": "Bo", "email": "bo@example.com"}]})
        nxt = f'<{request.url.copy_with(params={"page_info": "2"})}>; rel="next"'
        return httpx.Response(
            200,
            json={"customers": [{"id": 1, "first_name": "Ana", "last_name": "Ruiz", "email": "ana@example.com"}]},
            headers={"Link": nxt},
        )
    if path.endswith("/orders.json"):
        return httpx.Response(
            200,
            json={
                "orders": [
                    {
                        "id": 5001,
                        "name": "#1001",
                        "customer": {"id": 1},
                        "total_price": "49.90",
                        "currency": "USD",
                        "financial_status": "paid",
                        "fulfillment_status": "fulfilled",
                        "fulfillments": [
                            {"shipment_status": "in_transit", "tracking_company": "UPS", "tracking_number": "1Z999"}
                        ],
                        "line_items": [{"sku": "MUG-1", "title": "Mug", "quantity": 2, "price": "24.95"}],
                        "created_at": "2026-12-01T10:00:00Z",
                    },
                    {"id": 5002, "name": "#1002", "customer": {"id": 2}, "cancelled_at": "2026-12-02T10:00:00Z"},
                ]
            },
        )
    return httpx.Response(404)


def hubspot_handler(request: httpx.Request) -> httpx.Response:
    if request.headers.get("Authorization") != "Bearer pat-good":
        return httpx.Response(401, json={"message": "Authentication credentials not found"})
    after = request.url.params.get("after")
    if after == "p2":
        return httpx.Response(200, json={"results": [{"id": "102", "properties": {"email": "cy@example.com"}}]})
    return httpx.Response(
        200,
        json={
            "results": [{"id": "101", "properties": {"firstname": "Dee", "email": "dee@example.com"}}],
            "paging": {"next": {"after": "p2"}},
        },
    )


@pytest.fixture
def transport():
    def route(request: httpx.Request) -> httpx.Response:
        if request.url.host.endswith("myshopify.com"):
            return shopify_handler(request)
        if request.url.host == "api.hubapi.com":
            return hubspot_handler(request)
        if request.url.host == "orders.example.com":
            ok = request.headers.get("Authorization") == "Bearer rest-key"
            return httpx.Response(200 if ok else 403, json={"status": "ok"})
        return httpx.Response(404)

    providers.set_transport(httpx.MockTransport(route))
    yield
    providers.set_transport(None)


async def test_catalogue_lists_categories_and_honest_availability(client):
    acc = await signup(client)
    cat = (await client.get("/api/integrations", headers=acc.headers)).json()
    keys = {i["provider"]: i for i in cat["items"]}
    assert {"widget", "shopify", "hubspot", "email", "rest_commerce"} <= set(keys)
    assert keys["shopify"]["status"] == "disconnected" and keys["shopify"]["available"] is True
    assert keys["stripe"]["available"] is False  # planned, shown as not yet available rather than faked
    assert set(cat["categories"]) >= {"ecommerce", "crm", "email", "communication", "payments", "knowledge"}


async def test_shopify_connect_test_sync_and_disconnect(client, transport):
    acc = await signup(client)
    # Wrong token: saved, but marked as an error with the provider's reason.
    r = await client.put(
        "/api/integrations/shopify",
        json={"config": {"shop_domain": "lumen.myshopify.com"}, "secrets": {"access_token": "shpat_wrong"}},
        headers=acc.headers,
    )
    assert r.status_code == 200 and r.json()["status"] == "error" and r.json()["test"]["ok"] is False
    assert "401" in r.json()["last_error"] or "rejected" in r.json()["last_error"].lower()
    # Domain validation stops requests to arbitrary hosts.
    r = await client.put(
        "/api/integrations/shopify",
        json={"config": {"shop_domain": "evil.example.com"}, "secrets": {"access_token": "x"}},
        headers=acc.headers,
    )
    assert r.json()["status"] == "error" and "myshopify.com" in r.json()["last_error"]
    r = await client.put(
        "/api/integrations/shopify",
        json={"config": {"shop_domain": "lumen.myshopify.com"}, "secrets": {"access_token": "shpat_good_token_1234"}},
        headers=acc.headers,
    )
    body = r.json()
    assert body["status"] == "connected" and "Lumen Home" in body["test"]["detail"]
    assert body["secrets"]["access_token"] == {"set": True, "hint": "••••1234"}
    assert "shpat_good_token_1234" not in r.text

    r = await client.post("/api/integrations/shopify/sync", headers=acc.headers)
    sync = r.json()["sync"]
    assert sync["ok"] and sync["stats"]["customers_created"] == 2 and sync["stats"]["orders_created"] == 2
    detail = (await client.get("/api/integrations/shopify", headers=acc.headers)).json()
    assert detail["last_sync_at"] and [h["kind"] for h in detail["history"]][:2] == ["sync", "test"]
    custs = (await client.get("/api/customers", params={"q": "ana@example.com"}, headers=acc.headers)).json()["items"]
    assert custs and custs[0]["name"] == "Ana Ruiz"
    orders = (await client.get(f"/api/customers/{custs[0]['id']}/orders", headers=acc.headers)).json()
    assert orders[0]["order_number"] == "SHOP-1001" and orders[0]["status"] == "in_transit"
    # Re-sync updates instead of duplicating.
    again = (await client.post("/api/integrations/shopify/sync", headers=acc.headers)).json()["sync"]["stats"]
    assert again["orders_updated"] == 2 and again["orders_created"] == 0

    # Saving config without re-entering the secret keeps the stored one.
    r = await client.put(
        "/api/integrations/shopify", json={"config": {"shop_domain": "lumen.myshopify.com"}}, headers=acc.headers
    )
    assert r.json()["status"] == "connected"

    r = await client.delete("/api/integrations/shopify", headers=acc.headers)
    assert r.json()["status"] == "disconnected" and r.json()["secrets"]["access_token"]["set"] is False
    assert (await client.post("/api/integrations/shopify/sync", headers=acc.headers)).status_code == 400


async def test_hubspot_sync_follows_paging(client, transport):
    acc = await signup(client)
    r = await client.put(
        "/api/integrations/hubspot", json={"secrets": {"access_token": "pat-good"}}, headers=acc.headers
    )
    assert r.json()["status"] == "connected", r.text
    stats = (await client.post("/api/integrations/hubspot/sync", headers=acc.headers)).json()["sync"]["stats"]
    assert stats["customers_created"] == 2


async def test_rest_commerce_credentials_are_encrypted_and_used(client, transport):
    from sqlalchemy import select

    from app.db.session import get_sessionmaker
    from app.models import Integration

    acc = await signup(client)
    r = await client.put(
        "/api/integrations/rest_commerce",
        json={"config": {"base_url": "https://orders.example.com"}, "secrets": {"api_key": "rest-key"}},
        headers=acc.headers,
    )
    assert r.json()["status"] == "connected", r.text
    async with get_sessionmaker()() as db:
        row = await db.scalar(select(Integration).where(Integration.provider == "rest_commerce"))
        assert "rest-key" not in (row.encrypted_credentials or "") and "rest-key" not in json.dumps(row.config)


async def test_validation_and_permissions(client):
    acc = await signup(client)
    r = await client.put("/api/integrations/shopify", json={"config": {"evil": "1"}}, headers=acc.headers)
    assert r.status_code == 400 and r.json()["error"]["code"] == "unknown_field"
    r = await client.put(
        "/api/integrations/shopify", json={"config": {"shop_domain": "a.myshopify.com"}}, headers=acc.headers
    )
    assert r.status_code == 400 and r.json()["error"]["code"] == "missing_fields"
    assert (await client.get("/api/integrations/stripe", headers=acc.headers)).status_code == 404
    agent = await add_member(client, acc, "support_agent")
    r = await client.put("/api/integrations/hubspot", json={"secrets": {"access_token": "x"}}, headers=agent.headers)
    assert r.status_code == 403


# ------------------------------------------------------------------ email


async def inbound_setup(client):
    acc = await signup(client)
    tok = (await client.post("/api/integrations/email/inbound-token", headers=acc.headers)).json()
    assert tok["shown_once"] and "/api/integrations/email/inbound/" in tok["url"]
    token = tok["url"].rsplit("/", 1)[1]
    assert token not in (await client.get("/api/integrations/email", headers=acc.headers)).text
    return acc, token


async def test_inbound_email_creates_threads_and_dedupes(client):
    from app.services.ai_dispatch import drain

    acc, tok = await inbound_setup(client)
    assert (
        await client.post("/api/integrations/email/inbound/wrong", json={"from_email": "a@b.co", "text": "hi"})
    ).status_code == 404
    first = {
        "from_email": "Kim@Example.com",
        "from_name": "Kim",
        "subject": "Gift cards",
        "text": "Do gift cards expire?",
        "message_id": "<m1@mail>",
    }
    r = await client.post(f"/api/integrations/email/inbound/{tok}", json=first)
    await drain()
    assert r.status_code == 202 and r.json()["status"] == "accepted"
    cid = r.json()["conversation_id"]
    assert (await client.post(f"/api/integrations/email/inbound/{tok}", json=first)).json()["status"] == "duplicate"
    reply = {
        "from_email": "kim@example.com",
        "text": "Thanks! And returns?",
        "message_id": "<m2@mail>",
        "in_reply_to": "<m1@mail>",
    }
    r = await client.post(f"/api/integrations/email/inbound/{tok}", json=reply)
    await drain()
    assert r.json()["conversation_id"] == cid
    d = (await client.get(f"/api/conversations/{cid}", headers=acc.headers)).json()
    assert d["channel"] == "email" and d["customer"]["email"] == "kim@example.com"
    assert len([m for m in d["messages"] if m["sender_type"] == "customer"]) == 2


async def test_spoofed_sender_is_not_linked_to_the_real_customer(client):
    acc, tok = await inbound_setup(client)
    real = await make_customer(client, acc, "Real Person")
    r = await client.post(
        f"/api/integrations/email/inbound/{tok}",
        json={"from_email": real["email"], "text": "send me my order details", "sender_authenticated": False},
    )
    d = (await client.get(f"/api/conversations/{r.json()['conversation_id']}", headers=acc.headers)).json()
    assert d["customer"]["id"] != real["id"]


async def test_agent_reply_on_email_records_delivery_status(client, monkeypatch):
    from app.services.ai_dispatch import drain

    acc, tok = await inbound_setup(client)
    r = await client.post(
        f"/api/integrations/email/inbound/{tok}",
        json={"from_email": "lee@example.com", "subject": "Help", "text": "hello", "message_id": "<in1@mail>"},
    )
    await drain()
    cid = r.json()["conversation_id"]
    # Without SMTP configured, the reply is kept and marked as not sent — never silently "delivered".
    m = (await client.post(f"/api/conversations/{cid}/messages", json={"text": "Hi Lee"}, headers=acc.headers)).json()
    await drain()
    d = (await client.get(f"/api/conversations/{cid}", headers=acc.headers)).json()
    msg = next(x for x in d["messages"] if x["id"] == m["id"])
    assert msg["ai_annotations"]["email_delivery"]["status"] == "not_configured"

    sent = {}

    def fake_send(config, secrets, *, to, subject, body, in_reply_to=None):
        sent.update(to=to, subject=subject, body=body, in_reply_to=in_reply_to, password=secrets.get("smtp_password"))
        return "<out1@example.com>"

    monkeypatch.setattr(providers, "send_email", fake_send)
    monkeypatch.setattr(providers.PROVIDERS["email"], "test", _ok_test)
    r = await client.put(
        "/api/integrations/email",
        json={
            "config": {"smtp_host": "smtp.example.com", "smtp_port": "587", "from_address": "help@example.com"},
            "secrets": {"smtp_password": "pw-secret"},
        },
        headers=acc.headers,
    )
    assert r.json()["status"] == "connected", r.text
    m = (await client.post(f"/api/conversations/{cid}/messages", json={"text": "Sorted!"}, headers=acc.headers)).json()
    await drain()
    assert sent == {
        "to": "lee@example.com",
        "subject": "Re: Help",
        "body": "Sorted!",
        "in_reply_to": "<in1@mail>",
        "password": "pw-secret",
    }
    d = (await client.get(f"/api/conversations/{cid}", headers=acc.headers)).json()
    msg = next(x for x in d["messages"] if x["id"] == m["id"])
    assert msg["ai_annotations"]["email_delivery"]["status"] == "sent"
    # The customer's reply to our email threads back into the same conversation.
    r = await client.post(
        f"/api/integrations/email/inbound/{tok}",
        json={"from_email": "lee@example.com", "text": "thank you", "in_reply_to": "<out1@example.com>"},
    )
    assert r.json()["conversation_id"] == cid


async def _ok_test(config, secrets):
    return {"ok": True, "detail": "Signed in (test double)"}
