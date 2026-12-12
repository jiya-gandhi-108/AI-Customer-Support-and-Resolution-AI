"""Phase 9: analytics from real records, CSAT from customers only, insights with evidence, exports, evaluations."""

import csv
import io

from tests.helpers import add_member, make_customer, signup
from tests.test_ai_graph import say, start
from tests.test_widget import SHOP, configure, init, send


async def test_empty_workspace_reports_no_data_instead_of_zeros(client):
    acc = await signup(client)
    ov = (await client.get("/api/analytics/overview", headers=acc.headers)).json()
    k = ov["kpis"]
    assert k["total_conversations"]["value"] == 0
    # Rates and averages have no denominator yet: they are null with n=0, never a made-up 0 %.
    for key in ("csat", "ai_resolution_rate", "sla_compliance", "first_response_minutes"):
        assert k[key]["value"] is None, key
    assert ov["period"]["days"] == 30
    assert (await client.get("/api/analytics/insights", headers=acc.headers)).json()["items"] == []
    ai = (await client.get("/api/analytics/ai", headers=acc.headers)).json()
    assert (
        ai["metrics"]["intent_accuracy"]["kind"] == "evaluation" and ai["metrics"]["intent_accuracy"]["value"] is None
    )
    assert ai["metrics"]["estimated_cost_usd"]["kind"] == "estimate"
    assert ai["cost_note"]  # explains why cost isn't estimated offline


async def test_support_metrics_follow_ticket_records(client):
    acc = await signup(client)
    cust = await make_customer(client, acc)
    ids = []
    for i in range(6):
        r = await client.post(
            "/api/tickets",
            json={"customer_id": cust["id"], "subject": f"Charge {i}", "category": "billing", "priority": "high"},
            headers=acc.headers,
        )
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    for tid in ids[:2]:
        r = await client.patch(f"/api/tickets/{tid}", json={"status": "resolved"}, headers=acc.headers)
        assert r.status_code == 200, r.text
    s = (await client.get("/api/analytics/support", headers=acc.headers)).json()
    m = s["metrics"]
    assert m["tickets_created"]["value"] == 6 and m["tickets_created"]["previous"] == 0
    assert m["tickets_resolved"]["value"] == 2 and m["open_tickets"]["value"] == 4
    assert m["resolution_minutes"]["n"] == 2
    assert s["categories"][0] == {"key": "billing", "count": 6}
    assert next(p for p in s["priorities"] if p["key"] == "high")["count"] == 6
    assert sum(d["created"] for d in s["daily"]) == 6 and s["daily"][-1]["backlog"] == 4
    items = (await client.get("/api/analytics/insights", headers=acc.headers)).json()["items"]
    rising = next(i for i in items if i["kind"] == "rising_category")
    assert rising["evidence"] == {"category": "billing", "current": 6, "previous": 0} and rising["link"]
    assert any(i["kind"] == "automation_opportunity" and i["evidence"]["category"] == "billing" for i in items)


async def test_date_range_is_respected_and_validated(client):
    acc = await signup(client)
    r = await client.get(
        "/api/analytics/support", params={"start": "2026-01-01", "end": "2026-01-07"}, headers=acc.headers
    )
    assert r.status_code == 200
    body = r.json()
    assert body["period"]["start"] == "2026-01-01" and body["period"]["end"] == "2026-01-07" and len(body["daily"]) == 7
    r = await client.get("/api/analytics/support", params={"start": "nope"}, headers=acc.headers)
    assert r.status_code == 422


async def test_csat_comes_only_from_the_customer_and_test_chats_are_excluded(client):
    acc = await signup(client)
    w = await configure(client, acc)
    tok = (await init(client, w["public_key"], SHOP)).json()["session_token"]
    h = {"X-Widget-Session": tok, "Origin": SHOP}
    await send(client, h, "hello, I have a question")
    assert (await client.post("/api/widget/csat", json={"score": 5}, headers=h)).status_code == 400  # not resolved
    conv = (await client.get("/api/conversations", headers=acc.headers)).json()["items"][0]
    # Agents can't set a rating: the field isn't accepted and nothing changes.
    await client.patch(f"/api/conversations/{conv['id']}", json={"csat_score": 1}, headers=acc.headers)
    await client.patch(f"/api/conversations/{conv['id']}", json={"status": "resolved"}, headers=acc.headers)
    assert (await client.post("/api/widget/csat", json={"score": 6}, headers=h)).status_code == 422
    r = await client.post("/api/widget/csat", json={"score": 4, "comment": "Quick and clear"}, headers=h)
    assert r.status_code == 200
    assert (await client.post("/api/widget/csat", json={"score": 1}, headers=h)).status_code == 409
    d = (await client.get(f"/api/conversations/{conv['id']}", headers=acc.headers)).json()
    assert d["csat_score"] == 4 and d["csat_comment"] == "Quick and clear"

    # A preview (test) chat rated 1 doesn't affect the numbers.
    ptok = (await init(client, w["public_key"], "http://localhost:3000")).json()["session_token"]
    ph = {"X-Widget-Session": ptok, "Origin": "http://localhost:3000"}
    await send(client, ph, "testing the widget")
    test_conv = next(
        c for c in (await client.get("/api/conversations", headers=acc.headers)).json()["items"] if c["is_test"]
    )
    await client.patch(f"/api/conversations/{test_conv['id']}", json={"status": "resolved"}, headers=acc.headers)
    assert (await client.post("/api/widget/csat", json={"score": 1}, headers=ph)).status_code == 200
    m = (await client.get("/api/analytics/support", headers=acc.headers)).json()["metrics"]
    assert m["csat"]["value"] == 4 and m["csat"]["n"] == 1 and m["csat_satisfied"]["value"] == 1
    ov = (await client.get("/api/analytics/overview", headers=acc.headers)).json()
    assert ov["kpis"]["total_conversations"]["value"] == 1


async def test_ai_metrics_come_from_executions(client):
    acc = await signup(client)
    cust = await make_customer(client, acc)
    conv = await start(client, acc, cust)
    await say(client, acc, conv, "I want to talk to a human please")
    await say(client, acc, conv, "hello?")
    a = (await client.get("/api/analytics/ai", headers=acc.headers)).json()
    m = a["metrics"]
    assert m["executions"]["value"] == 2
    assert m["ai_handled_conversations"]["value"] >= 1
    assert m["latency_p50_ms"]["n"] == 2 and m["latency_p50_ms"]["value"] is not None
    assert m["quality_score"]["n"] >= 1
    assert sum(o["count"] for o in a["outcomes"]) == 2
    assert a["providers"][0]["key"].startswith("heuristic")


async def test_csv_export_is_permissioned_audited_and_formula_safe(client):
    acc = await signup(client)
    cust = await make_customer(client, acc, "=HYPERLINK(evil)")
    await client.post(
        "/api/tickets",
        json={"customer_id": cust["id"], "subject": "x", "category": "=cmd|calc"},
        headers=acc.headers,
    )
    r = await client.get("/api/analytics/support/export", headers=acc.headers)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "attachment;" in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0][0] == "# ResolveAI analytics"
    assert ["metric", "value", "sample_size", "kind", "unit", "previous_period"] in rows
    assert any(row and row[0] == "'=cmd|calc" for row in rows)  # never a live formula
    logs = (await client.get("/api/audit/logs", params={"action": "analytics.exported"}, headers=acc.headers)).json()
    assert logs["total"] == 1
    viewer = await add_member(client, acc, "viewer")
    assert (await client.get("/api/analytics/support/export", headers=viewer.headers)).status_code == 403
    assert (await client.get("/api/analytics/support", headers=viewer.headers)).status_code == 200


async def test_evaluation_run_measures_intent_and_entity_accuracy(client):
    from app.services.ai_dispatch import drain

    acc = await signup(client)
    viewer = await add_member(client, acc, "viewer")
    assert (await client.post("/api/analytics/evaluations", headers=viewer.headers)).status_code == 403
    r = await client.post("/api/analytics/evaluations", headers=acc.headers)
    assert r.status_code == 202
    await drain()
    ev = (await client.get("/api/analytics/evaluations/latest", headers=acc.headers)).json()["evaluation"]
    assert ev["status"] == "completed" and ev["cases"] >= 200 and ev["provider"] == "heuristic"
    n = ev["metrics"]["intent_top1"]["n"]
    assert n >= 180 and 0 < ev["metrics"]["intent_top1"]["value"] <= 1
    m = (await client.get("/api/analytics/ai", headers=acc.headers)).json()["metrics"]
    assert m["intent_accuracy"]["value"] == ev["metrics"]["intent_top1"]["value"] and m["intent_accuracy"]["n"] == n
    assert m["entity_recall"]["kind"] == "evaluation"
    fails = (
        await client.get(f"/api/analytics/evaluations/{ev['id']}/failures", params={"limit": 200}, headers=acc.headers)
    ).json()
    assert len(fails["failures"]) == ev["failures"]
    # Another workspace doesn't see it.
    other = await signup(client, "Other Co")
    assert (await client.get("/api/analytics/evaluations/latest", headers=other.headers)).json()["evaluation"] is None
    assert (
        await client.get(f"/api/analytics/evaluations/{ev['id']}/failures", headers=other.headers)
    ).status_code == 404


async def test_agent_metrics(client):
    acc = await signup(client)
    agent = await add_member(client, acc, "support_agent", "Ava Agent")
    cust = await make_customer(client, acc)
    me = (await client.get("/api/auth/me", headers=agent.headers)).json()
    uid = me["user"]["id"] if "user" in me else me["id"]
    t = (
        await client.post(
            "/api/tickets",
            json={"customer_id": cust["id"], "subject": "Help", "assigned_agent_id": uid},
            headers=acc.headers,
        )
    ).json()
    await client.patch(f"/api/tickets/{t['id']}", json={"status": "resolved"}, headers=agent.headers)
    rows = (await client.get("/api/analytics/agents", headers=acc.headers)).json()["agents"]
    ava = next(r for r in rows if r["name"] == "Ava Agent")
    assert ava["tickets_resolved"] == 1 and ava["open_workload"] == 0 and ava["assigned_in_period"] == 1
    assert ava["csat"] is None and ava["csat_n"] == 0
