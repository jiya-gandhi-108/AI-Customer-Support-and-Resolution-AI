"""Phase 4 end-to-end: knowledge answers, tool-based resolution, approvals and grounding — through the API."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.models.enums import OrderStatus
from tests.helpers import add_member, make_customer, signup
from tests.test_ai_graph import ai_messages, last_customer, say, start


async def order(
    ws: str,
    cust: str,
    number: str,
    status=OrderStatus.DELIVERED,
    delivered_days=3,
    txns=("txn_aaa111bbb",),
    total="80.00",
    eta_days=None,
):
    from app.db.session import get_sessionmaker
    from app.models import Order

    now = datetime.now(UTC)
    async with get_sessionmaker()() as db:
        db.add(
            Order(
                organization_id=uuid.UUID(ws),
                customer_id=uuid.UUID(cust),
                order_number=number,
                status=status,
                total_amount=Decimal(total),
                placed_at=now - timedelta(days=12),
                shipped_at=now - timedelta(days=11),
                carrier="UPS",
                tracking_number="TRK123456",
                delivered_at=now - timedelta(days=delivered_days) if status == OrderStatus.DELIVERED else None,
                estimated_delivery_at=now - timedelta(days=eta_days)
                if eta_days is not None
                else now + timedelta(days=2),
                payment_transaction_ids=list(txns),
                line_items=[{"sku": "LH-LAMP-01", "name": "Arc Floor Lamp", "quantity": 1, "unit_price": total}],
            )
        )
        await db.commit()


async def latest_exec(client, acc, conv):
    ex = (await client.get(f"/api/conversations/{conv['id']}/executions", headers=acc.headers)).json()[0]
    return (await client.get(f"/api/ai/executions/{ex['id']}", headers=acc.headers)).json()


async def faq(client, acc, content, title="Store FAQ"):
    from app.services.ai_dispatch import drain

    r = await client.post("/api/knowledge/faqs", json={"title": title, "content": content}, headers=acc.headers)
    await drain()
    assert r.status_code == 201


async def test_lost_parcel_creates_refund_request_and_tells_customer_it_is_under_review(client):
    acc = await signup(client)
    manager = await add_member(client, acc, "support_manager")
    cust = await make_customer(client, acc, "Lena Park")
    await order(acc.workspace_id, cust["id"], "ORD-81001", status=OrderStatus.LOST)
    conv = await start(client, acc, cust, "ai")
    d = await say(client, acc, conv, "my order ORD-81001 never arrived")
    reply = ai_messages(d)[-1]["original_text"]
    assert "lost" in reply and "review" in reply.lower()
    assert "has been issued" not in reply  # never claims a refund that has not happened
    assert d["status"] == "waiting_for_agent" and d["ticket_number"]
    ex = await latest_exec(client, acc, conv)
    assert ex["status"] == "waiting_approval" and ex["outcome"] == "awaiting_approval"
    approvals = (
        await client.get("/api/approvals", params={"conversation_id": conv["id"]}, headers=manager.headers)
    ).json()
    assert len(approvals) == 1 and approvals[0]["tool_name"] == "create_refund_request"
    assert approvals[0]["evidence"]["eligibility"]["rule"] == "lost_in_transit"
    r = await client.post(f"/api/approvals/{approvals[0]['id']}/approve", json={}, headers=manager.headers)
    assert r.status_code == 200 and r.json()["evidence"]["follow_up"]["customer_notified"] is True
    # Phase 5: the customer hears the outcome, built from the executed refund, and the ticket moves on.
    after = (await client.get(f"/api/conversations/{conv['id']}", headers=acc.headers)).json()
    update = ai_messages(after)[-1]
    assert update["ai_annotations"]["kind"] == "approval_update" and "ORD-81001" in update["original_text"]
    assert after["status"] == "waiting_for_customer"
    ticket = (await client.get(f"/api/tickets/{d['ticket_id']}", headers=acc.headers)).json()
    assert ticket["status"] == "waiting_for_customer"


async def test_delivered_but_not_received_is_handed_off_with_facts(client):
    acc = await signup(client)
    cust = await make_customer(client, acc)
    await order(acc.workspace_id, cust["id"], "ORD-82001", status=OrderStatus.DELIVERED, delivered_days=1)
    conv = await start(client, acc, cust, "ai")
    d = await say(client, acc, conv, "i havnt recived my order ORD-82001")
    assert d["status"] == "escalated"
    reply = ai_messages(d)[-1]["original_text"]
    assert "delivered" in reply and "ORD-82001" in reply
    assert "investigation" in d["escalation_reason"]
    assert any(a["tool"] == "check_delivery_status" for a in d["handoff_summary"]["previous_actions"])


async def test_refund_eligibility_drives_the_answer(client):
    acc = await signup(client)
    cust = await make_customer(client, acc)
    await order(acc.workspace_id, cust["id"], "ORD-83001", delivered_days=60)
    conv = await start(client, acc, cust, "ai")
    d = await say(client, acc, conv, "i want a refund for ORD-83001")
    reply = ai_messages(d)[-1]["original_text"]
    assert "does not qualify" in reply and "return window" in reply
    assert (
        await client.get("/api/approvals", params={"conversation_id": conv["id"]}, headers=acc.headers)
    ).json() == []


async def test_return_is_started_autonomously_when_eligible(client):
    acc = await signup(client)
    cust = await make_customer(client, acc)
    await order(acc.workspace_id, cust["id"], "ORD-84001", delivered_days=2)
    conv = await start(client, acc, cust, "ai")
    d = await say(client, acc, conv, "I want to return order ORD-84001, it doesn't fit")
    reply = ai_messages(d)[-1]
    assert "return has been started" in reply["original_text"].lower() and "mock_rt_" in reply["original_text"]
    ex = await latest_exec(client, acc, conv)
    assert ex["summary"]["quality"]["outcome"] == "pass"  # the claim is allowed because the tool ran


async def test_duplicate_charge_goes_to_approval(client):
    acc = await signup(client)
    cust = await make_customer(client, acc)
    await order(acc.workspace_id, cust["id"], "ORD-85001", txns=("txn_one111aaa", "txn_two222bbb"))
    conv = await start(client, acc, cust, "ai")
    await say(client, acc, conv, "you chrgd me twise for ORD-85001")
    ex = await latest_exec(client, acc, conv)
    assert [t["tool"] for t in ex["summary"]["tool_results"]] == [
        "get_order_details",
        "check_refund_eligibility",
        "create_refund_request",
    ]
    assert ex["summary"]["tool_results"][-1]["status"] == "awaiting_approval"


async def test_copilot_never_executes_state_changing_actions(client):
    acc = await signup(client)
    cust = await make_customer(client, acc)
    await order(acc.workspace_id, cust["id"], "ORD-86001", status=OrderStatus.LOST)
    conv = await start(client, acc, cust, "copilot")
    await say(client, acc, conv, "my order ORD-86001 never arrived")
    ex = await latest_exec(client, acc, conv)
    assert ex["summary"]["plan"]["suggested_actions"][0]["tool"] == "create_refund_request"
    assert all(t["tool"] != "create_refund_request" for t in ex["summary"]["tool_results"])
    assert (
        await client.get("/api/approvals", params={"conversation_id": conv["id"]}, headers=acc.headers)
    ).json() == []
    assert ex["suggested_reply"]


async def test_knowledge_answer_cites_sources_and_unknowns_are_handed_off(client):
    acc = await signup(client)
    cust = await make_customer(client, acc)
    await faq(
        client,
        acc,
        "Q: Are you open on Sunday for pickups?\nA: Yes, our store is open 10am to 4pm on Sundays.\n"
        "Q: Do you offer gift wrapping?\nA: Gift wrapping is available at checkout.",
    )
    conv = await start(client, acc, cust, "ai")
    d = await say(client, acc, conv, "r u open on sunday for pickups?")
    reply = ai_messages(d)[-1]
    assert "10am to 4pm" in reply["original_text"]
    assert reply["ai_annotations"]["sources"][0]["title"] == "Store FAQ"
    ex = await latest_exec(client, acc, conv)
    assert ex["summary"]["plan"]["action"] == "answer" and not ex["summary"]["retrieval"]["no_relevant_results"]

    conv2 = await start(client, acc, cust, "ai")
    d2 = await say(client, acc, conv2, "does the arc floor lamp work with three way bulbs?")
    assert d2["status"] == "escalated"
    ex2 = await latest_exec(client, acc, conv2)
    assert ex2["summary"]["retrieval"]["no_relevant_results"] is True


async def test_ai_cannot_touch_other_customers_orders(client):
    acc = await signup(client)
    me = await make_customer(client, acc, "Me")
    other = await make_customer(client, acc, "Other")
    await order(acc.workspace_id, other["id"], "ORD-87001", status=OrderStatus.LOST)
    conv = await start(client, acc, me, "ai")
    d = await say(client, acc, conv, "refund my lost order ORD-87001")
    ent = next(e for e in last_customer(d)["ai_annotations"]["entities"] if e["type"] == "order_id")
    assert not ent["verified"] and "different customer" in ent["reason"]
    assert (
        await client.get("/api/tool-calls", params={"conversation_id": conv["id"]}, headers=acc.headers)
    ).json() == []


async def test_plain_question_without_a_topic_keyword_is_answered_from_knowledge(client):
    """Offline fallback: a bare question ("do gift cards expire?") must reach retrieval, not a clarification."""
    acc = await signup(client)
    cust = await make_customer(client, acc)
    await faq(
        client,
        acc,
        "Q: Do gift cards expire?\nA: Gift cards never expire and work on any order.\n"
        "Q: Can I refund a gift card?\nA: Gift cards are non-refundable.",
    )
    conv = await start(client, acc, cust, "ai")
    d = await say(client, acc, conv, "do gift cards expire?")
    reply = ai_messages(d)[-1]
    assert "never expire" in reply["original_text"]
    assert reply["ai_annotations"]["sources"]
    ex = await latest_exec(client, acc, conv)
    assert ex["summary"]["plan"]["action"] == "answer"


async def test_sharing_one_word_with_a_faq_is_not_enough_to_answer(client):
    """'gift' alone matches the gift-wrapping FAQ; answering from it would be a confident wrong answer."""
    acc = await signup(client)
    cust = await make_customer(client, acc)
    await faq(client, acc, "Q: Do you offer gift wrapping?\nA: Gift wrapping is available at checkout.")
    conv = await start(client, acc, cust, "ai")
    d = await say(client, acc, conv, "do gift cards expire?")
    assert "wrapping" not in ai_messages(d)[-1]["original_text"]
    ex = await latest_exec(client, acc, conv)
    assert ex["summary"]["retrieval"]["no_relevant_results"] is True
    assert d["status"] == "escalated"


async def test_typo_tolerant_retrieval_and_policy_hypotheticals_with_unseen_wording(client):
    """Held-out phrasings (not in the scenario set) for the two Phase 10 fixes."""
    acc = await signup(client)
    cust = await make_customer(client, acc)
    await faq(
        client,
        acc,
        "Q: Do you offer international shipping?\nA: We ship to 30 countries; international delivery takes 7-14 days.\n"
        "Q: Can I cancel my membership?\nA: Memberships can be cancelled anytime; no partial refunds are given.",
    )
    conv = await start(client, acc, cust, "ai")
    d = await say(client, acc, conv, "do you ship internationaly?")  # misspelled keyword
    reply = ai_messages(d)[-1]
    assert "7-14 days" in reply["original_text"] and reply["ai_annotations"]["sources"]
    conv2 = await start(client, acc, cust, "ai")
    d2 = await say(client, acc, conv2, "if I cancel my membership, do I get a partial refund?")
    assert "no partial refunds" in ai_messages(d2)[-1]["original_text"]
    # Too little word overlap for the offline engine to trust the article: it hands off instead of guessing.
    conv3 = await start(client, acc, cust, "ai")
    d3 = await say(client, acc, conv3, "would I get money back if I cancel my membership halfway?")
    r3 = ai_messages(d3)[-1]["original_text"].lower()
    assert "has been cancelled" not in r3 and "refund" not in r3.replace("no partial refunds", "")


async def test_typo_correction_only_uses_the_workspace_vocabulary(client):
    from app.db.session import get_sessionmaker
    from app.knowledge.retrieval import correct_terms

    acc = await signup(client)
    await faq(client, acc, "Q: Do you sell walnut tables?\nA: Yes, walnut and oak.")
    async with get_sessionmaker()() as db:
        out = await correct_terms(db, uuid.UUID(acc.workspace_id), ["walnutt", "tbl", "zebra", "oak"])
    assert out == ["walnut", "tbl", "zebra", "oak"]  # fixes a near-miss; leaves short and unknown words alone
