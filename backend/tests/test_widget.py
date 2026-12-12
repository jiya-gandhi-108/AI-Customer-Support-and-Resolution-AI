"""Phase 8: the public website widget — origins, sessions, messages, attachments, identity, escalation, streaming."""

import hashlib
import hmac
import uuid

from tests.helpers import signup

SHOP = "https://shop.example.com"
APP = "http://localhost:3000"  # APP_BASE_URL default: the dashboard preview origin


async def configure(client, acc, **overrides):
    cfg = (await client.get("/api/integrations/widget", headers=acc.headers)).json()
    body = {
        **cfg["config"],
        "allowed_origins": [SHOP, "https://*.example.org"],
        "test_mode": False,
        **overrides,
    }
    r = await client.put("/api/integrations/widget/config", json=body, headers=acc.headers)
    assert r.status_code == 200, r.text
    return r.json()


async def init(client, key, origin=SHOP, **kw):
    return await client.post("/api/widget/init", json={"key": key, **kw}, headers={"Origin": origin})


async def visitor(client, origin=SHOP, **cfg):
    acc = await signup(client)
    w = await configure(client, acc, **cfg)
    r = await init(client, w["public_key"], origin)
    assert r.status_code == 200, r.text
    tok = r.json()["session_token"]
    return acc, w, {"X-Widget-Session": tok, "Origin": origin}


async def faq(client, acc, content, title="Store FAQ"):
    from app.services.ai_dispatch import drain

    r = await client.post("/api/knowledge/faqs", json={"title": title, "content": content}, headers=acc.headers)
    await drain()
    assert r.status_code == 201, r.text


async def send(client, h, text, **kw):
    from app.services.ai_dispatch import drain

    r = await client.post("/api/widget/messages", json={"text": text, **kw}, headers=h)
    await drain()
    return r


# ------------------------------------------------------------------ admin config


async def test_widget_config_snippet_and_validation(client):
    acc = await signup(client)
    w = (await client.get("/api/integrations/widget", headers=acc.headers)).json()
    assert w["public_key"] and f'data-workspace="{w["public_key"]}"' in w["snippet"]
    assert w["snippet"].startswith('<script src="') and "/widget.js" in w["snippet"]
    assert w["identity_verification"]["enabled"] is False
    bad = {**w["config"], "logo_url": "http://insecure.example.com/logo.png"}
    assert (await client.put("/api/integrations/widget/config", json=bad, headers=acc.headers)).status_code == 422
    bad = {**w["config"], "allowed_origins": ["javascript:alert(1)"]}
    assert (await client.put("/api/integrations/widget/config", json=bad, headers=acc.headers)).status_code == 422
    bad = {**w["config"], "brand_color": "red"}
    assert (await client.put("/api/integrations/widget/config", json=bad, headers=acc.headers)).status_code == 422
    ok = await configure(client, acc, title="Lumen Help", brand_color="#0F766E")
    assert ok["config"]["title"] == "Lumen Help" and ok["config"]["allowed_origins"][0] == SHOP


async def test_agents_cannot_change_widget_settings(client):
    from tests.helpers import add_member

    acc = await signup(client)
    agent = await add_member(client, acc, "support_agent")
    w = (await client.get("/api/integrations/widget", headers=acc.headers)).json()
    r = await client.put("/api/integrations/widget/config", json=w["config"], headers=agent.headers)
    assert r.status_code == 403
    assert (await client.post("/api/integrations/widget/identity-secret", headers=agent.headers)).status_code == 403


# ------------------------------------------------------------------ origins and sessions


async def test_origin_allowlist_is_enforced_on_the_server(client):
    acc = await signup(client)
    w = await configure(client, acc)
    key = w["public_key"]
    assert (await init(client, key, "https://evil.example.net")).status_code == 403
    assert (await client.post("/api/widget/init", json={"key": key})).status_code == 403  # no Origin header
    assert (await init(client, key, "https://help.example.org")).status_code == 200  # wildcard pattern
    assert (await init(client, "pk_does_not_exist_123")).status_code == 404
    r = await init(client, key, SHOP)
    body = r.json()
    assert body["test"] is False and body["session_token"]
    cfg = body["config"]
    # Public config exposes branding only — no origins, rate limits, handling mode or secrets.
    assert set(cfg) <= {
        "title",
        "welcome_message",
        "brand_color",
        "logo_url",
        "position",
        "languages",
        "features",
        "open_now",
        "escalation_contact",
        "workspace_name",
    }
    # The dashboard's own origin always works and is labelled a test session.
    prev = (await init(client, key, APP)).json()
    assert prev["test"] is True
    await configure(client, acc, is_enabled=False)
    assert (await init(client, key, SHOP)).status_code == 403


async def test_sessions_resume_and_are_bound_to_their_origin(client):
    acc, w, h = await visitor(client)
    tok = h["X-Widget-Session"]
    again = (await init(client, w["public_key"], SHOP, session_token=tok)).json()
    assert again["session_token"] is None  # resumed, no new token
    # A stolen token used from another allowed origin is rejected.
    r = await client.get("/api/widget/messages", headers={"X-Widget-Session": tok, "Origin": "https://a.example.org"})
    assert r.status_code == 403
    assert (await client.get("/api/widget/messages", headers={"Origin": SHOP})).status_code == 401
    # Blocked sessions are refused.
    sid = (await client.get("/api/integrations/widget", headers=acc.headers)).json()["recent_sessions"][0]["id"]
    r = await client.patch(f"/api/integrations/widget/sessions/{sid}", json={"blocked": True}, headers=acc.headers)
    assert r.status_code == 200
    assert (await client.get("/api/widget/messages", headers=h)).status_code == 403


# ------------------------------------------------------------------ messages and the AI


async def test_visitor_message_creates_a_widget_conversation_and_the_ai_answers(client):
    acc, w, h = await visitor(client)
    await faq(client, acc, "## Shipping\nStandard shipping takes 3 to 5 business days within the country.")
    r = await send(client, h, "how long does shipping take?", client_message_id="c1")
    assert r.status_code == 201, r.text
    # The same client id is deduplicated.
    assert (await send(client, h, "how long does shipping take?", client_message_id="c1")).status_code in (200, 201)
    msgs = (await client.get("/api/widget/messages", headers=h)).json()["messages"]
    assert [m["from"] for m in msgs] == ["visitor", "ai"]
    assert "3 to 5 business days" in msgs[1]["text"]
    assert set(msgs[1]) == {
        "id",
        "from",
        "text",
        "attachments",
        "sender_name",
        "created_at",
    }  # no annotations, no reasoning
    convs = (await client.get("/api/conversations", headers=acc.headers)).json()["items"]
    assert len(convs) == 1 and convs[0]["channel"] == "widget"
    detail = (await client.get(f"/api/conversations/{convs[0]['id']}", headers=acc.headers)).json()
    assert detail["customer"]["name"].startswith("Website visitor")


async def test_test_mode_conversations_are_labelled(client):
    acc, w, h = await visitor(client, origin=APP)
    await send(client, h, "hello there")
    conv = (await client.get("/api/conversations", headers=acc.headers)).json()["items"][0]
    assert conv["is_test"] is True


async def test_widget_knowledge_scope_limits_retrieval(client):
    acc, w, h = await visitor(client, knowledge_categories=["shipping"])
    from app.services.ai_dispatch import drain

    r = await client.post(
        "/api/knowledge/faqs",
        json={
            "title": "Internal",
            "content": "## Warranty\nWarranty claims are handled within 30 days.",
            "category": "internal",
        },
        headers=acc.headers,
    )
    await drain()
    assert r.status_code == 201, r.text
    await send(client, h, "how do warranty claims work?")
    msgs = (await client.get("/api/widget/messages", headers=h)).json()["messages"]
    assert all("30 days" not in m["text"] for m in msgs if m["from"] == "ai")


async def test_message_validation_and_rate_limit(client):
    acc, w, h = await visitor(client, rate_limit_per_minute=3)
    assert (await send(client, h, "")).status_code == 400  # nothing to send
    assert (await send(client, h, "x" * 2001)).status_code == 422
    codes = [
        (await client.post("/api/widget/messages", json={"text": f"hi {i}"}, headers=h)).status_code for i in range(5)
    ]
    assert codes[:3] == [201, 201, 201] and 429 in codes[3:]


# ------------------------------------------------------------------ attachments


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


async def test_attachments_are_sniffed_owned_and_downloadable_by_agents(client):
    acc, w, h = await visitor(client)
    up = h | {}
    r = await client.post("/api/widget/attachments", files={"file": ("photo.png", PNG, "image/png")}, headers=up)
    assert r.status_code == 201, r.text
    att = r.json()
    assert att["mime"] == "image/png" and att["name"] == "photo.png"
    # An executable renamed to .png is refused: bytes decide, not the name or the declared type.
    r = await client.post(
        "/api/widget/attachments", files={"file": ("evil.png", b"MZ\x90\x00binary", "image/png")}, headers=up
    )
    assert r.status_code == 400
    # Another visitor can't attach someone else's upload.
    other = await init(client, w["public_key"], SHOP)
    h2 = {"X-Widget-Session": other.json()["session_token"], "Origin": SHOP}
    assert (await send(client, h2, "see this", attachment_ids=[att["id"]])).status_code == 400
    assert (await send(client, h, "", attachment_ids=[att["id"]])).status_code == 201
    conv = (await client.get("/api/conversations", headers=acc.headers)).json()["items"][0]
    r = await client.get(f"/api/conversations/{conv['id']}/attachments/{att['id']}", headers=acc.headers)
    assert r.status_code == 200 and r.content == PNG
    assert r.headers["x-content-type-options"] == "nosniff"
    # Other workspaces can't fetch it, and ids are strictly validated.
    stranger = await signup(client, "Other Co")
    r = await client.get(f"/api/conversations/{conv['id']}/attachments/{att['id']}", headers=stranger.headers)
    assert r.status_code == 404
    r = await client.get(f"/api/conversations/{conv['id']}/attachments/..%2f..%2fetc", headers=acc.headers)
    assert r.status_code == 404


async def test_attachments_can_be_turned_off(client):
    acc, w, h = await visitor(client, enabled_features={"attachments": False, "human_escalation": True})
    r = await client.post("/api/widget/attachments", files={"file": ("p.png", PNG, "image/png")}, headers=h)
    assert r.status_code == 400


# ------------------------------------------------------------------ identity


async def test_claimed_email_is_never_merged_but_a_signed_identity_links(client):
    from tests.helpers import make_customer

    acc, w, h = await visitor(client)
    real = await make_customer(client, acc, "Real Customer")
    await send(client, h, "hello")
    r = await client.post("/api/widget/identify", json={"name": "Mallory", "email": real["email"]}, headers=h)
    assert r.status_code == 200 and r.json()["verified"] is False
    conv = (await client.get("/api/conversations", headers=acc.headers)).json()["items"][0]
    detail = (await client.get(f"/api/conversations/{conv['id']}", headers=acc.headers)).json()
    assert detail["customer"]["id"] != real["id"]  # never attached to the real customer's history

    # Signed identity: invalid signatures are rejected, valid ones link the logged-in user.
    r = await client.post("/api/widget/identify", json={"user_id": "u-42", "signature": "0" * 64}, headers=h)
    assert r.status_code == 403
    secret = (await client.post("/api/integrations/widget/identity-secret", headers=acc.headers)).json()[
        "identity_secret"
    ]
    assert (await client.get("/api/integrations/widget", headers=acc.headers)).json()["identity_verification"][
        "enabled"
    ]
    sig = hmac.new(secret.encode(), b"u-42", hashlib.sha256).hexdigest()
    r = await client.post("/api/widget/identify", json={"user_id": "u-42", "signature": sig, "name": "Ana"}, headers=h)
    assert r.status_code == 200 and r.json()["verified"] is True
    detail = (await client.get(f"/api/conversations/{conv['id']}", headers=acc.headers)).json()
    assert detail["customer"]["name"] == "Ana"
    # The secret itself is never returned again.
    assert secret not in (await client.get("/api/integrations/widget", headers=acc.headers)).text


# ------------------------------------------------------------------ escalation


async def test_talk_to_a_person_creates_a_ticket(client):
    acc, w, h = await visitor(client, escalation_contact="help@example.com")
    assert (await client.post("/api/widget/escalate", headers=h)).status_code == 400  # nothing to escalate yet
    await send(client, h, "I need help with my account")
    r = await client.post("/api/widget/escalate", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["escalation_contact"] == "help@example.com"
    conv = (await client.get("/api/conversations", headers=acc.headers)).json()["items"][0]
    assert conv["status"] == "escalated" and conv["handling_mode"] == "human" and conv["ticket_number"]
    resumed = (await init(client, w["public_key"], SHOP, session_token=h["X-Widget-Session"])).json()
    assert resumed["conversation"] == {"status": "escalated", "with_human": True, "rated": False}


async def test_agent_replies_reach_the_widget_but_internal_notes_do_not(client):
    from app.api.routes.widget_public import _widget_event
    from app.db.session import get_sessionmaker
    from app.models import WidgetSession

    acc, w, h = await visitor(client)
    await send(client, h, "hello?")
    await client.post("/api/widget/escalate", headers=h)
    conv = (await client.get("/api/conversations", headers=acc.headers)).json()["items"][0]
    r = await client.post(
        f"/api/conversations/{conv['id']}/messages", json={"text": "Hi, Sam here."}, headers=acc.headers
    )
    agent_msg = r.json()
    await client.post(f"/api/conversations/{conv['id']}/notes", json={"text": "VIP?"}, headers=acc.headers)
    msgs = (await client.get("/api/widget/messages", headers=h)).json()["messages"]
    assert msgs[-1]["from"] == "agent" and msgs[-1]["text"] == "Hi, Sam here."
    assert msgs[-1]["sender_name"] and " " not in msgs[-1]["sender_name"]  # agents shown by first name only
    assert all("VIP" not in m["text"] for m in msgs)

    async with get_sessionmaker()() as db:
        from sqlalchemy import select

        sid = (
            await db.scalars(select(WidgetSession.id).where(WidgetSession.conversation_id == uuid.UUID(conv["id"])))
        ).first()
    cid = conv["id"]
    ev = await _widget_event(sid, {"event": "message.created", "data": {"conversation_id": cid, "message": agent_msg}})
    assert ev and ev[0] == "message" and ev[1]["from"] == "agent"
    assert (
        await _widget_event(
            sid, {"event": "message.created", "data": {"conversation_id": str(uuid.uuid4()), "message": agent_msg}}
        )
        is None
    )
    assert await _widget_event(sid, {"event": "note.created", "data": {"conversation_id": cid}}) is None
    ty = await _widget_event(
        sid, {"event": "typing", "data": {"conversation_id": cid, "sender_type": "agent", "is_typing": True}}
    )
    assert ty == ("typing", {"from": "agent", "is_typing": True})
    assert (
        await _widget_event(sid, {"event": "typing", "data": {"conversation_id": cid, "sender_type": "customer"}})
        is None
    )


async def test_cors_preflight_for_widget_routes_only(client):
    r = await client.options(
        "/api/widget/messages",
        headers={
            "Origin": SHOP,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "X-Widget-Session",
        },
    )
    assert r.status_code == 204
    assert r.headers["access-control-allow-origin"] == SHOP
    assert "access-control-allow-credentials" not in r.headers
    r = await client.get("/api/health", headers={"Origin": SHOP})
    assert r.headers.get("access-control-allow-origin") != SHOP


async def test_same_origin_gets_fall_back_to_the_referer(client):
    """Browsers omit Origin on same-origin GETs (the dashboard preview); the Referer's origin is used instead."""
    acc, w, h = await visitor(client, origin=APP)
    tok = {"X-Widget-Session": h["X-Widget-Session"]}
    r = await client.get("/api/widget/messages", headers=tok | {"Referer": f"{APP}/widget-preview.html?key=x"})
    assert r.status_code == 200
    r = await client.get("/api/widget/messages", headers=tok | {"Referer": "https://evil.example.net/page"})
    assert r.status_code == 403
    assert (await client.get("/api/widget/messages", headers=tok)).status_code == 403


async def test_public_support_page_creates_real_conversations(client):
    acc, w, _ = await visitor(client)
    assert w["hosted_url"].endswith(f"/support/{w['public_key']}")
    r = await client.post(
        "/api/widget/init", json={"key": w["public_key"], "surface": "hosted"}, headers={"Origin": APP}
    )
    assert r.status_code == 200 and r.json()["test"] is False  # unlike the preview on the same origin
    h = {"X-Widget-Session": r.json()["session_token"], "Origin": APP}
    await send(client, h, "hello from the support page")
    conv = next(
        c for c in (await client.get("/api/conversations", headers=acc.headers)).json()["items"] if not c["is_test"]
    )
    assert conv["channel"] == "widget"
    # Only on ResolveAI's own domain, and it can be switched off.
    r = await client.post(
        "/api/widget/init", json={"key": w["public_key"], "surface": "hosted"}, headers={"Origin": SHOP}
    )
    assert r.status_code == 403
    await configure(client, acc, enabled_features={"attachments": True, "human_escalation": True, "hosted_page": False})
    r = await client.post(
        "/api/widget/init", json={"key": w["public_key"], "surface": "hosted"}, headers={"Origin": APP}
    )
    assert r.status_code == 403 and r.json()["error"]["code"] == "hosted_page_disabled"
