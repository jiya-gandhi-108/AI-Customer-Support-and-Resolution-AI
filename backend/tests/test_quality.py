"""Phase 5: response quality scoring, outcomes, thresholds, calibration labels and approval follow-through."""

from app.models.enums import OrderStatus
from tests.helpers import add_member, make_customer, signup
from tests.test_ai_graph import ai_messages, say, start
from tests.test_ai_resolution import faq, latest_exec, order


async def test_every_ai_reply_is_scored_on_nine_dimensions_and_stored(client):
    acc = await signup(client)
    cust = await make_customer(client, acc)
    await faq(client, acc, "Q: Do you offer gift wrapping?\nA: Gift wrapping is available at checkout for any order.")
    conv = await start(client, acc, cust, "ai")
    d = await say(client, acc, conv, "do you offer gift wrapping?")
    sent = ai_messages(d)[-1]
    assert sent["ai_annotations"]["quality"]["outcome"] == "pass"
    page = (await client.get("/api/quality/scores", params={"conversation_id": conv["id"]}, headers=acc.headers)).json()
    assert page["total"] == 1
    s = page["items"][0]
    assert s["sent"] and s["message_id"] == sent["id"] and s["outcome"] == "pass"
    assert set(s["dimensions"]) == {
        "relevance", "accuracy", "groundedness", "completeness", "clarity", "tone",
        "policy_compliance", "action_correctness", "language_consistency",
    }  # fmt: skip
    assert all("evidence" in v and 0 <= v["score"] <= 1 for v in s["dimensions"].values())
    assert s["evaluator_model"].startswith("quality-v1")  # offline: deterministic only, no LLM judge
    ex = await latest_exec(client, acc, conv)
    assert ex["summary"]["quality"]["outcome"] == "pass"


async def test_held_drafts_are_scored_and_stored_unsent(client):
    acc = await signup(client)
    cust = await make_customer(client, acc)
    # pass_min above 1 means nothing can pass: every draft is held for a person.
    r = await client.put(
        "/api/ai/settings", json={"quality_pass_min": 1.0, "quality_review_min": 0.3}, headers=acc.headers
    )
    assert r.status_code == 200 and r.json()["quality"]["pass_min"] == 1.0
    await faq(client, acc, "Q: Do you offer gift wrapping?\nA: Gift wrapping is available at checkout.")
    conv = await start(client, acc, cust, "ai")
    d = await say(client, acc, conv, "do you offer gift wrapping?")
    held = (await client.get("/api/quality/scores", params={"conversation_id": conv["id"]}, headers=acc.headers)).json()
    item = held["items"][0]
    assert item["outcome"] == "review" and not item["sent"] and item["overall_score"] < 1.0
    assert ai_messages(d) == [] and d["status"] == "waiting_for_agent"
    assert d["handoff_summary"]["held_draft"] == item["draft_text"]


async def test_review_action_send_sends_and_flags(client):
    acc = await signup(client)
    cust = await make_customer(client, acc)
    await client.put(
        "/api/ai/settings",
        json={"quality_pass_min": 1.0, "quality_review_min": 0.3, "quality_review_action": "send"},
        headers=acc.headers,
    )
    await faq(client, acc, "Q: Do you offer gift wrapping?\nA: Gift wrapping is available at checkout.")
    conv = await start(client, acc, cust, "ai")
    d = await say(client, acc, conv, "do you offer gift wrapping?")
    msg = ai_messages(d)[-1]
    assert msg["ai_annotations"]["quality"]["outcome"] == "review"  # sent, but flagged for review
    assert d["status"] != "waiting_for_agent"


async def test_quality_settings_validate_and_need_manage_permission(client):
    acc = await signup(client)
    agent = await add_member(client, acc, "support_agent")
    bad = await client.put(
        "/api/ai/settings", json={"quality_pass_min": 0.5, "quality_review_min": 0.7}, headers=acc.headers
    )
    assert bad.status_code == 400
    assert (
        await client.put("/api/ai/settings", json={"quality_pass_min": 0.9}, headers=agent.headers)
    ).status_code == 403


async def test_human_labels_drive_calibration_and_are_tenant_scoped(client):
    acc = await signup(client)
    other = await signup(client)
    manager = await add_member(client, acc, "support_manager")
    agent = await add_member(client, acc, "support_agent")
    cust = await make_customer(client, acc)
    await faq(client, acc, "Q: Do you offer gift wrapping?\nA: Gift wrapping is available at checkout.")
    conv = await start(client, acc, cust, "ai")
    await say(client, acc, conv, "do you offer gift wrapping?")
    sid = (await client.get("/api/quality/scores", headers=acc.headers)).json()["items"][0]["id"]
    assert (
        await client.post(f"/api/quality/scores/{sid}/label", json={"label": "block"}, headers=agent.headers)
    ).status_code == 403
    assert (await client.get(f"/api/quality/scores/{sid}", headers=other.headers)).status_code == 404
    r = await client.post(
        f"/api/quality/scores/{sid}/label", json={"label": "block", "note": "too vague"}, headers=manager.headers
    )
    assert r.status_code == 200 and r.json()["human_label"] == "block"
    cal = (await client.get("/api/quality/calibration", headers=acc.headers)).json()
    assert cal["labelled"] == 1 and cal["enough_data"] is False and cal["recommended"] is None
    assert cal["evaluator_pass_human_block"] == 1  # the dangerous kind of disagreement is surfaced
    summary = (await client.get("/api/quality/summary", headers=acc.headers)).json()
    assert summary["evaluated"] == 1 and summary["labelled"] == 1 and summary["outcomes"]["pass"] == 1
    assert len(summary["dimensions"]) == 9 and summary["daily"][0]["count"] == 1
    empty = (await client.get("/api/quality/summary", headers=other.headers)).json()
    assert empty["evaluated"] == 0 and empty["average_score"] is None  # no invented numbers


async def test_rejected_refund_goes_back_to_an_agent_with_the_reason_and_nothing_is_sent(client):
    acc = await signup(client)
    manager = await add_member(client, acc, "support_manager")
    cust = await make_customer(client, acc, "Omar Haddad")
    await order(acc.workspace_id, cust["id"], "ORD-82001", status=OrderStatus.LOST)
    conv = await start(client, acc, cust, "ai")
    d = await say(client, acc, conv, "my order ORD-82001 never arrived")
    n_ai = len(ai_messages(d))
    aid = (await client.get("/api/approvals", params={"conversation_id": conv["id"]}, headers=manager.headers)).json()[
        0
    ]["id"]
    assert (await client.post(f"/api/approvals/{aid}/reject", json={}, headers=manager.headers)).status_code == 400
    r = await client.post(
        f"/api/approvals/{aid}/reject", json={"note": "Carrier found the parcel"}, headers=manager.headers
    )
    assert r.status_code == 200
    after = (await client.get(f"/api/conversations/{conv['id']}", headers=acc.headers)).json()
    assert len(ai_messages(after)) == n_ai  # a person explains refusals
    assert after["status"] == "waiting_for_agent" and after["handling_mode"] == "human"
    assert any("Carrier found the parcel" in n["body"] for n in after["notes"])


async def test_copilot_assembles_summary_articles_missing_info_and_suggested_actions(client):
    acc = await signup(client)
    other = await signup(client)
    cust = await make_customer(client, acc, "Mina Cho")
    await order(acc.workspace_id, cust["id"], "ORD-83001", status=OrderStatus.LOST)
    await faq(
        client, acc, "Q: What if my parcel is lost?\nA: If the carrier reports a parcel lost, we refund or replace it."
    )
    conv = await start(client, acc, cust, "copilot")
    await say(client, acc, conv, "my parcel ORD-83001 is lost, what now?")
    cp = (await client.get(f"/api/conversations/{conv['id']}/copilot", headers=acc.headers)).json()
    assert cp["analysed"] and not cp["stale"]
    assert "missing_delivery" in cp["summary"]["intents"]
    assert cp["suggested_reply"]["origin"] == "copilot" and cp["suggested_reply"]["quality"]["outcome"]
    # Copilot never executes write actions: the refund is only suggested, and flagged as needing approval.
    acts = cp["resolution"]["suggested_actions"]
    assert any(a["tool"] == "create_refund_request" and a["needs_approval"] for a in acts)
    assert (
        await client.get("/api/approvals", params={"conversation_id": conv["id"]}, headers=acc.headers)
    ).json() == []
    assert any("lost" in a["excerpt"].lower() for a in cp["articles"])
    assert "Issue:" in cp["note_draft"] and "ORD-83001" in cp["note_draft"]
    assert (await client.get(f"/api/conversations/{conv['id']}/copilot", headers=other.headers)).status_code == 404

    conv2 = await start(client, acc, cust, "copilot")
    await say(client, acc, conv2, "where is my order")
    cp2 = (await client.get(f"/api/conversations/{conv2['id']}/copilot", headers=acc.headers)).json()
    assert cp2["missing_information"] and cp2["missing_information"][0]["kind"] in (
        "missing_entity",
        "confirm",
        "choose_candidate",
    )


async def test_draft_check_flags_ungrounded_amounts_promises_and_secrets(client):
    acc = await signup(client)
    cust = await make_customer(client, acc, "Ravi Iyer")
    await order(acc.workspace_id, cust["id"], "ORD-84001", total="129.00")
    conv = await start(client, acc, cust, "human")
    await say(client, acc, conv, "I want a refund for ORD-84001")

    async def check(text):
        r = await client.post(
            f"/api/conversations/{conv['id']}/copilot/check", json={"text": text}, headers=acc.headers
        )
        assert r.status_code == 200
        return r.json()

    good = await check("Hi Ravi, I'm sorry about this. I've asked our team to review a refund of 129.00 for ORD-84001.")
    assert not good["critical_failures"], good["failed_checks"]
    wrong = await check("Hi Ravi, your refund of 150.00 for ORD-84001 has been processed.")
    assert (
        "identifiers_grounded" in wrong["critical_failures"]
        and "no_unexecuted_action_claims" in wrong["critical_failures"]
    )
    secret = await check("Please send me your card number and CVV so I can refund you.")
    assert "no_sensitive_data_request" in secret["critical_failures"]
    assert secret["suggestions"]
