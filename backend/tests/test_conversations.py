from tests.helpers import add_member, make_customer, signup


async def _conversation(client, acc, cust, first="Hello, how can we help?"):
    r = await client.post(
        "/api/conversations", json={"customer_id": cust["id"], "first_message": first}, headers=acc.headers
    )
    assert r.status_code == 201, r.text
    return r.json()


async def test_messaging_preserves_original_text_and_updates_state(client):
    acc = await signup(client)
    cust = await make_customer(client, acc)
    conv = await _conversation(client, acc, cust)
    assert conv["status"] == "waiting_for_customer"

    typo = "i havnt recived my order  ORD-1042!!"
    r = await client.post(
        f"/api/conversations/{conv['id']}/customer-messages", json={"text": typo}, headers=acc.headers
    )
    assert r.status_code == 201 and r.json()["original_text"] == typo  # exact, untouched
    detail = (await client.get(f"/api/conversations/{conv['id']}", headers=acc.headers)).json()
    assert detail["status"] == "waiting_for_agent" and detail["unread_count"] == 1
    assert [m["sender_type"] for m in detail["messages"]] == ["agent", "customer"]

    r = await client.post(
        f"/api/conversations/{conv['id']}/messages",
        json={"text": "Sorry about that, checking now", "client_message_id": "c-1"},
        headers=acc.headers,
    )
    assert r.status_code == 201
    # Retried send with the same client id is deduplicated.
    r2 = await client.post(
        f"/api/conversations/{conv['id']}/messages",
        json={"text": "Sorry about that, checking now", "client_message_id": "c-1"},
        headers=acc.headers,
    )
    assert r2.json()["id"] == r.json()["id"]
    await client.post(f"/api/conversations/{conv['id']}/read", headers=acc.headers)
    detail = (await client.get(f"/api/conversations/{conv['id']}", headers=acc.headers)).json()
    assert len(detail["messages"]) == 3 and detail["unread_count"] == 0
    assert detail["status"] == "waiting_for_customer"


async def test_message_edit_keeps_original(client):
    acc = await signup(client)
    other = await add_member(client, acc, "support_agent")
    cust = await make_customer(client, acc)
    conv = await _conversation(client, acc, cust)
    msg = (
        await client.post(
            f"/api/conversations/{conv['id']}/messages", json={"text": "Teh refund is done"}, headers=acc.headers
        )
    ).json()
    r = await client.patch(
        f"/api/conversations/{conv['id']}/messages/{msg['id']}",
        json={"text": "The refund is done"},
        headers=acc.headers,
    )
    assert r.status_code == 200
    assert r.json()["original_text"] == "Teh refund is done" and r.json()["edited_text"] == "The refund is done"
    r = await client.patch(
        f"/api/conversations/{conv['id']}/messages/{msg['id']}", json={"text": "hijack"}, headers=other.headers
    )
    assert r.status_code == 403


async def test_inbox_folders_and_filters(client):
    acc = await signup(client)
    agent = await add_member(client, acc, "support_agent")
    cust = await make_customer(client, acc, "Folder Fan")
    c1 = await _conversation(client, acc, cust)
    c2 = await _conversation(client, acc, cust)
    await client.patch(
        f"/api/conversations/{c2['id']}", json={"assigned_agent_id": None, "handling_mode": "ai"}, headers=acc.headers
    )
    await client.patch(f"/api/conversations/{c1['id']}", json={"status": "resolved"}, headers=acc.headers)

    counts = (await client.get("/api/conversations/counts", headers=acc.headers)).json()
    assert counts["resolved"] == 1 and counts["ai"] == 1 and counts["unassigned"] == 1 and counts["all"] == 2
    unassigned = (await client.get("/api/conversations", params={"folder": "unassigned"}, headers=acc.headers)).json()
    assert [c["id"] for c in unassigned["items"]] == [c2["id"]]
    agent_mine = (await client.get("/api/conversations", params={"folder": "mine"}, headers=agent.headers)).json()
    assert agent_mine["total"] == 0
    by_mode = (await client.get("/api/conversations", params={"mode": "ai"}, headers=acc.headers)).json()
    assert by_mode["total"] == 1
    search = (await client.get("/api/conversations", params={"q": "folder fan"}, headers=acc.headers)).json()
    assert search["total"] == 2


async def test_agent_reply_in_ai_mode_is_human_takeover(client):
    acc = await signup(client)
    cust = await make_customer(client, acc)
    conv = await _conversation(client, acc, cust)
    await client.patch(f"/api/conversations/{conv['id']}", json={"handling_mode": "ai"}, headers=acc.headers)
    await client.post(f"/api/conversations/{conv['id']}/messages", json={"text": "Taking over"}, headers=acc.headers)
    detail = (await client.get(f"/api/conversations/{conv['id']}", headers=acc.headers)).json()
    assert detail["handling_mode"] == "human"


async def test_escalation_creates_escalated_ticket_with_context(client):
    acc = await signup(client)
    manager = await add_member(client, acc, "support_manager", "Mia")
    cust = await make_customer(client, acc)
    conv = await _conversation(client, acc, cust)
    r = await client.post(
        f"/api/conversations/{conv['id']}/escalate",
        json={"reason": "Customer charged twice, needs finance", "assign_to": manager.user_id},
        headers=acc.headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "escalated" and body["priority"] == "high" and body["ticket_number"]
    assert body["assigned_agent"]["full_name"] == "Mia"
    ticket = (await client.get(f"/api/tickets/{body['ticket_id']}", headers=acc.headers)).json()
    assert ticket["status"] == "escalated" and ticket["ai_handling_status"] == "escalated"
    assert ticket["conversation_id"] == conv["id"]
    detail = (await client.get(f"/api/conversations/{conv['id']}", headers=acc.headers)).json()
    assert detail["notes"][0]["body"].startswith("Escalated:")


async def test_customer_profile_context(client):
    acc = await signup(client)
    cust = await make_customer(client, acc, "Context Carla")
    await _conversation(client, acc, cust)
    await client.post("/api/tickets", json={"customer_id": cust["id"], "subject": "Damaged item"}, headers=acc.headers)
    profile = (await client.get(f"/api/customers/{cust['id']}", headers=acc.headers)).json()
    assert profile["open_tickets"] == 1 and profile["total_tickets"] == 1
    activity = (await client.get(f"/api/customers/{cust['id']}/activity", headers=acc.headers)).json()
    kinds = {a["kind"] for a in activity}
    assert {"ticket", "conversation"} <= kinds
    r = await client.post(f"/api/customers/{cust['id']}/notes", json={"body": "Prefers email"}, headers=acc.headers)
    assert r.status_code == 201
    r = await client.patch(f"/api/customers/{cust['id']}", json={"tags": ["vip"], "status": "vip"}, headers=acc.headers)
    assert r.json()["tags"] == ["vip"]
    assert (await client.get("/api/customers", params={"tag": "vip"}, headers=acc.headers)).json()["total"] == 1


async def test_audit_chain_is_valid(client):
    from app.db.session import get_sessionmaker
    from app.services.audit import verify_chain

    acc = await signup(client)
    cust = await make_customer(client, acc)
    conv = await _conversation(client, acc, cust)
    await client.post(
        f"/api/conversations/{conv['id']}/escalate", json={"reason": "Needs a human"}, headers=acc.headers
    )
    import uuid

    async with get_sessionmaker()() as db:
        ok, broken = await verify_chain(db, uuid.UUID(acc.workspace_id))
    assert ok, f"chain broken at {broken}"


async def test_realtime_event_is_sent_after_commit(client):
    """A subscriber that refetches on `message.created` must see the committed message."""
    import asyncio
    import json
    import uuid

    from redis.asyncio import Redis
    from sqlalchemy import select

    from app.core.config import get_settings
    from app.db.session import get_sessionmaker
    from app.models import Message
    from app.services.realtime import channel_for

    acc = await signup(client)
    cust = await make_customer(client, acc)
    conv = await _conversation(client, acc, cust)
    redis = Redis.from_url(get_settings().redis_url, decode_responses=True)
    pubsub = redis.pubsub()
    await pubsub.subscribe(channel_for(uuid.UUID(acc.workspace_id)))
    await pubsub.get_message(timeout=1)  # subscribe ack

    seen_in_db = asyncio.Event()

    async def listen():
        while True:
            msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=5)
            if msg and json.loads(msg["data"])["event"] == "message.created":
                mid = json.loads(msg["data"])["data"]["message"]["id"]
                async with get_sessionmaker()() as db:
                    if await db.scalar(select(Message.id).where(Message.id == uuid.UUID(mid))):
                        seen_in_db.set()
                return

    task = asyncio.create_task(listen())
    r = await client.post(f"/api/conversations/{conv['id']}/messages", json={"text": "hello"}, headers=acc.headers)
    assert r.status_code == 201
    await asyncio.wait_for(task, 5)
    await pubsub.aclose()
    await redis.aclose()
    assert seen_in_db.is_set()


def test_stream_headers_prevent_proxy_buffering():
    """Proxies (incl. the Next.js rewrite) must not gzip/buffer SSE, or live updates stall."""
    from pathlib import Path

    from app.api.routes import stream

    src = Path(stream.__file__).read_text()
    assert "no-transform" in src and "X-Accel-Buffering" in src
