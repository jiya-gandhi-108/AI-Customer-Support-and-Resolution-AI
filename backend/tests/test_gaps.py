"""Phase 6: knowledge-gap detection, review workflow and impact; multilingual behaviour."""

import pytest

from app.ai.providers.factory import set_provider_override
from app.ai.providers.heuristic import HeuristicProvider
from app.ai.schemas import ProviderMeta, TokenUsage
from app.knowledge.gaps import contradictions, detect_signals, similarity, stem, topic_key, topic_terms
from tests.helpers import add_member, make_customer, signup
from tests.test_ai_graph import ai_messages, say, start
from tests.test_ai_resolution import faq


@pytest.fixture(autouse=True)
def _reset_provider():
    set_provider_override(None)
    yield
    set_provider_override(None)


# ------------------------------------------------------------------ units


def test_topic_terms_group_rephrasings_but_not_different_topics():
    a = set(topic_key(topic_terms("do gift cards expire?")).split())
    b = set(topic_key(topic_terms("gift card expiry date?")).split())
    c = set(topic_key(topic_terms("do you offer gift wrapping?")).split())
    assert stem("expiry") == stem("expire") == "expir"
    assert similarity(a, b) >= 0.6 and similarity(a, c) < 0.6
    assert "ord" not in topic_terms("where is ORD-10482 tracking") and "10482" not in topic_terms("ORD-10482")


def test_contradictions_need_two_documents_on_the_same_topic():
    srcs = [
        {"document_title": "Returns policy", "content": "Returns are accepted within 30 days of delivery for refunds."},
        {"document_title": "Store FAQ", "content": "Returns are accepted within 14 days of delivery for refunds."},
        {"document_title": "Shipping", "content": "Delivery takes 5 days."},
    ]
    out = contradictions(srcs, ["returns", "refunds", "delivery"])
    assert out and out[0]["unit"] == "day" and set(out[0]["values"]) == {"30", "14"}
    assert contradictions(srcs[:1], ["returns", "refunds"]) == []


def test_detect_signals():
    base = {"original_text": "do gift cards expire?", "plan": {"action": "handoff"}}
    u = {"intents": [{"label": "general_inquiry", "score": 0.6}], "normalized_text": "do gift cards expire?"}
    none = detect_signals(
        {**base, "understanding": u, "retrieval": {"relevant": [], "best_score": 0.05, "threshold": 0.25}}
    )
    assert [s for s, _ in none] == ["no_retrieval", "escalated_topic"]
    near = detect_signals(
        {**base, "understanding": u, "retrieval": {"relevant": [], "best_score": 0.22, "threshold": 0.25}}
    )
    assert near[0][0] == "low_confidence"
    safe = detect_signals({**base, "plan": {"action": "safe_reply"}, "understanding": u, "retrieval": {"relevant": []}})
    assert safe == []
    clar = detect_signals(
        {
            "original_text": "x",
            "understanding": {"intents": []},
            "plan": {"action": "clarify"},
            "clarification": {"attempts": 2},
        }
    )
    assert clar[0][0] == "repeated_clarification"
    unresolved = detect_signals(
        {"original_text": "that didn't help at all", "understanding": {"intents": []}, "plan": {"action": "handoff"}},
        previous_ai_kind="answer",
    )
    assert "unresolved" in [s for s, _ in unresolved]


# ------------------------------------------------------------------ API


async def test_unanswered_questions_become_one_gap_across_conversations(client):
    acc = await signup(client)
    other = await signup(client)
    await faq(client, acc, "Q: Do you offer gift wrapping?\nA: Gift wrapping is available at checkout.")
    for text in ("do gift cards expire?", "gift card expiry date?"):
        cust = await make_customer(client, acc)
        conv = await start(client, acc, cust, "ai")
        await say(client, acc, conv, text)
    gaps = (await client.get("/api/knowledge/gaps", headers=acc.headers)).json()
    assert gaps["total"] == 1
    g = gaps["items"][0]
    assert g["affected_conversations"] == 2 and len(g["sample_questions"]) == 2
    assert g["primary_signal"] in ("no_retrieval", "low_confidence") and "gift" in g["topic"].lower()
    assert "no knowledge-base article" in g["recommendation"] or "partly match" in g["recommendation"]
    summary = (await client.get("/api/knowledge/gaps/summary", headers=acc.headers)).json()
    assert summary["open_gaps"] == 1 and summary["affected_conversations"] == 2
    assert summary["coverage"]["total"] == 2 and summary["coverage"]["answered"] == 0
    assert (await client.get(f"/api/knowledge/gaps/{g['id']}", headers=other.headers)).status_code == 404
    assert (await client.get("/api/knowledge/gaps/summary", headers=other.headers)).json()["open_gaps"] == 0


async def test_reanalysing_the_same_message_does_not_double_count(client):
    acc = await signup(client)
    cust = await make_customer(client, acc)
    conv = await start(client, acc, cust, "copilot")
    await say(client, acc, conv, "is assembly included with the coffee table?")
    from app.services.ai_dispatch import drain

    await client.post(f"/api/conversations/{conv['id']}/ai/run", headers=acc.headers)
    await drain()
    gid = (await client.get("/api/knowledge/gaps", headers=acc.headers)).json()["items"][0]["id"]
    detail = (await client.get(f"/api/knowledge/gaps/{gid}", headers=acc.headers)).json()
    assert sum(1 for e in detail["recent_events"] if e["signal"] == "no_retrieval") == 1


async def test_draft_review_publish_workflow_never_publishes_placeholders(client):
    acc = await signup(client)
    agent = await add_member(client, acc, "support_agent")
    manager = await add_member(client, acc, "support_manager")
    cust = await make_customer(client, acc)
    conv = await start(client, acc, cust, "ai")
    await say(client, acc, conv, "do you price match if I find it cheaper elsewhere?")
    gid = (await client.get("/api/knowledge/gaps", headers=acc.headers)).json()["items"][0]["id"]

    assert (await client.post(f"/api/knowledge/gaps/{gid}/draft", json={}, headers=agent.headers)).status_code == 403
    d = (await client.post(f"/api/knowledge/gaps/{gid}/draft", json={}, headers=manager.headers)).json()
    assert d["draft_origin"] == "template" and d["status"] == "in_review"  # offline: no LLM draft
    assert d["draft_placeholders"] and "price match" in d["draft_content"].lower()
    bad = await client.post(
        f"/api/knowledge/gaps/{gid}/publish", json={"confirm_accurate": True}, headers=manager.headers
    )
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "placeholders_left"

    content = (
        "Q: Do you price match?\n"
        "A: Yes. We match the price of identical items sold by major retailers within 14 days of purchase."
    )
    r = await client.put(
        f"/api/knowledge/gaps/{gid}/draft",
        json={"title": "Price matching", "content": content, "category": "store"},
        headers=manager.headers,
    )
    assert r.status_code == 200 and r.json()["draft_placeholders"] == []
    no_confirm = await client.post(
        f"/api/knowledge/gaps/{gid}/publish", json={"confirm_accurate": False}, headers=manager.headers
    )
    assert no_confirm.status_code == 400
    from app.services.ai_dispatch import drain

    pub = await client.post(
        f"/api/knowledge/gaps/{gid}/publish", json={"confirm_accurate": True}, headers=manager.headers
    )
    await drain()
    assert pub.status_code == 200
    p = pub.json()
    assert p["status"] == "resolved" and p["published_document_id"] and p["impact"]["before"] >= 1
    doc = (await client.get(f"/api/knowledge/documents/{p['published_document_id']}", headers=acc.headers)).json()
    assert doc["status"] == "indexed" and doc["is_active"] and "from-knowledge-gap" in doc["tags"]
    recheck = (await client.post(f"/api/knowledge/gaps/{gid}/recheck", headers=acc.headers)).json()
    assert recheck["covered"] == recheck["total"] == 1

    # Asked again after publishing: the AI answers from the new article, and no new gap signal is recorded.
    conv2 = await start(client, acc, await make_customer(client, acc), "ai")
    d2 = await say(client, acc, conv2, "do you price match?")
    assert "14 days" in ai_messages(d2)[-1]["original_text"]
    after = (await client.get(f"/api/knowledge/gaps/{gid}", headers=acc.headers)).json()
    assert after["impact"]["after"] == 0


async def test_dismiss_and_contradictory_documents(client):
    acc = await signup(client)
    await faq(
        client,
        acc,
        "Q: How long do I have to return an item?\nA: You can return an item within 30 days of delivery.",
        title="Returns FAQ",
    )
    await faq(
        client,
        acc,
        "Q: What is the return window?\nA: You can return an item within 14 days of delivery.",
        title="Store FAQ",
    )
    conv = await start(client, acc, await make_customer(client, acc), "ai")
    await say(client, acc, conv, "how many days do I have to return an item after delivery?")
    gaps = (
        await client.get("/api/knowledge/gaps", params={"signal": "contradictory_docs"}, headers=acc.headers)
    ).json()
    assert gaps["total"] == 1
    g = gaps["items"][0]
    assert g["primary_signal"] == "contradictory_docs" and set(g["evidence"]["conflicts"][0]["values"]) == {"30", "14"}
    assert "disagree" in g["recommendation"]
    r = await client.patch(f"/api/knowledge/gaps/{g['id']}", json={"status": "dismissed"}, headers=acc.headers)
    assert r.status_code == 200 and r.json()["status"] == "dismissed"
    assert (await client.get("/api/knowledge/gaps", headers=acc.headers)).json()["total"] == 0


# ------------------------------------------------------------------ multilingual


async def test_reply_language_switches_only_on_confident_messages(client):
    acc = await signup(client)
    cust = await make_customer(client, acc)
    await faq(client, acc, "Q: Do you offer gift wrapping?\nA: Gift wrapping is available at checkout.")
    conv = await start(client, acc, cust, "ai")
    d = await say(client, acc, conv, "hola, necesito ayuda con mi pedido por favor")
    assert ai_messages(d)[-1]["language"] == "es" and d["language"] == "es"
    d = await say(client, acc, conv, "ok")  # too short to tell: stay in Spanish
    assert ai_messages(d)[-1]["language"] == "es"
    d = await say(client, acc, conv, "actually can you tell me whether you offer gift wrapping?")
    assert ai_messages(d)[-1]["language"] == "en" and d["language"] == "en"  # clear switch to English


class Translator(HeuristicProvider):
    name = "fake-llm"

    async def translate(self, text, target):
        return f"[{target}] {text.upper()}", ProviderMeta(provider="fake-llm", model="t-1", usage=TokenUsage())


async def test_translation_preserves_original_and_is_honest_offline(client):
    acc = await signup(client)
    conv = await start(client, acc, await make_customer(client, acc), "human")
    d = await say(client, acc, conv, "¿dónde está mi pedido ORD-10482?")
    mid = d["messages"][-1]["id"]
    off = await client.post(f"/api/conversations/{conv['id']}/messages/{mid}/translate", json={}, headers=acc.headers)
    assert off.status_code == 503 and off.json()["error"]["code"] == "translation_unavailable"
    set_provider_override(Translator())
    r = (
        await client.post(f"/api/conversations/{conv['id']}/messages/{mid}/translate", json={}, headers=acc.headers)
    ).json()
    assert r["target"] == "en" and "ORD-10482" in r["text"] and r["cached"] is False
    again = (
        await client.post(f"/api/conversations/{conv['id']}/messages/{mid}/translate", json={}, headers=acc.headers)
    ).json()
    assert again["cached"] is True
    msg = (await client.get(f"/api/conversations/{conv['id']}", headers=acc.headers)).json()["messages"][-1]
    assert msg["original_text"] == "¿dónde está mi pedido ORD-10482?" and msg["ai_annotations"]["translations"]["en"]


async def test_admins_can_add_languages_beyond_the_initial_seven(client):
    acc = await signup(client)
    agent = await add_member(client, acc, "support_agent")
    body = {"code": "it", "name": "Italian", "native_name": "Italiano"}
    assert (await client.post("/api/workspace/languages", json=body, headers=agent.headers)).status_code == 403
    r = await client.post("/api/workspace/languages", json=body, headers=acc.headers)
    assert r.status_code == 201 and r.json()["is_enabled"] is False and r.json()["offline_detection"] is False
    assert (await client.post("/api/workspace/languages", json=body, headers=acc.headers)).status_code == 409
    assert (
        await client.post("/api/workspace/languages", json={**body, "code": "Italian!"}, headers=acc.headers)
    ).status_code == 422
    langs = (await client.get("/api/workspace/languages", headers=acc.headers)).json()
    assert {lang["code"] for lang in langs} >= {"en", "hi", "es", "fr", "de", "pt", "ar", "it"}
    enabled = [lang["code"] for lang in langs if lang["is_enabled"]] + ["it"]
    assert (
        await client.put("/api/workspace/languages", json={"enabled": enabled, "default": "en"}, headers=acc.headers)
    ).status_code == 200


async def test_quality_summary_is_broken_down_by_language(client):
    acc = await signup(client)
    await faq(client, acc, "Q: Do you offer gift wrapping?\nA: Gift wrapping is available at checkout.")
    conv = await start(client, acc, await make_customer(client, acc), "ai")
    await say(client, acc, conv, "do you offer gift wrapping?")
    s = (await client.get("/api/quality/summary", headers=acc.headers)).json()
    assert s["by_language"][0]["language"] == "en" and s["by_language"][0]["evaluated"] == 1


def test_policy_questions_dont_need_an_order_number():
    from app.ai.policy import is_policy_question

    assert is_policy_question("how many days do I have to return an item?")
    assert is_policy_question("¿cuántos días tengo para devolver un producto?")
    assert not is_policy_question("where is my order?")
    assert not is_policy_question("can I return my order?")
    assert not is_policy_question("i want to return the lamp")
