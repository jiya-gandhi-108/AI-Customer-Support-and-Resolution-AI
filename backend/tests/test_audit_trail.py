"""Phase 9: AI decision audit trail, developer debugging view, tamper-evident audit log and exports."""

import json

from sqlalchemy import text

from tests.helpers import add_member, make_customer, signup
from tests.test_ai_graph import say, start


async def test_execution_search_filters_and_permissions(client):
    acc = await signup(client)
    cust = await make_customer(client, acc)
    conv = await start(client, acc, cust)
    await say(client, acc, conv, "Where is my order?")
    r = (await client.get("/api/audit/executions", headers=acc.headers)).json()
    assert r["total"] == 1 and "intent_classifier" in r["nodes"]
    ex = r["items"][0]
    by_conv = (await client.get("/api/audit/executions", params={"q": conv["id"]}, headers=acc.headers)).json()
    by_id = (await client.get("/api/audit/executions", params={"q": ex["id"]}, headers=acc.headers)).json()
    assert by_conv["total"] == by_id["total"] == 1
    assert (await client.get("/api/audit/executions", params={"q": "abc"}, headers=acc.headers)).status_code == 400
    none = (await client.get("/api/audit/executions", params={"node": "tool_executor"}, headers=acc.headers)).json()
    assert none["total"] == 0
    st = (await client.get("/api/audit/executions", params={"status": ex["status"]}, headers=acc.headers)).json()
    assert st["total"] == 1
    old = (
        await client.get(
            "/api/audit/executions", params={"start": "2020-01-01", "end": "2020-01-31"}, headers=acc.headers
        )
    ).json()
    assert old["total"] == 0
    agent = await add_member(client, acc, "support_agent")
    assert (await client.get("/api/audit/executions", headers=agent.headers)).status_code == 403
    other = await signup(client, "Other Co")
    assert (await client.get(f"/api/audit/executions/{ex['id']}", headers=other.headers)).status_code == 404


async def test_trail_and_timeline_are_built_from_recorded_events(client):
    acc = await signup(client)
    cust = await make_customer(client, acc, "Ana Ruiz")
    conv = await start(client, acc, cust)
    await say(client, acc, conv, "do you sell gift cards??")
    ex = (await client.get("/api/audit/executions", headers=acc.headers)).json()["items"][0]
    t = (await client.get(f"/api/audit/executions/{ex['id']}", headers=acc.headers)).json()
    tr = t["trail"]
    # The 17 decision points are present (some may legitimately be empty for this request).
    assert set(tr) >= {
        "original_message", "language", "normalized", "intents", "entities", "sentiment", "context", "knowledge",
        "retrieval", "plan", "policy", "tool_calls", "approvals", "response", "quality", "outcome",
    }  # fmt: skip
    assert tr["original_message"]["text"] == "do you sell gift cards??"
    assert tr["language"]["code"] == "en" and tr["intents"]
    assert tr["quality"]["outcome"] in ("pass", "review", "block")
    kinds = [e["kind"] for e in t["timeline"]]
    assert kinds[0] == "message" and "node" in kinds and kinds[-1] in ("execution", "audit", "reply")
    stamps = [e["at"] for e in t["timeline"]]
    assert stamps == sorted(stamps)
    assert any(e["kind"] == "audit" and e["label"].startswith("ai.execution.") for e in t["timeline"])
    # No private reasoning fields anywhere in the payload.
    blob = json.dumps(t).lower()
    assert "chain_of_thought" not in blob and "reasoning_trace" not in blob


async def test_debug_view_is_restricted(client):
    acc = await signup(client)
    cust = await make_customer(client, acc)
    conv = await start(client, acc, cust)
    await say(client, acc, conv, "hello, is anyone there")
    ex = (await client.get("/api/audit/executions", headers=acc.headers)).json()["items"][0]
    owner = (await client.get(f"/api/audit/executions/{ex['id']}", headers=acc.headers)).json()
    assert owner["debug"]["nodes"] and {"duration_ms", "attempt", "model_provider", "input_tokens", "output"} <= set(
        owner["debug"]["nodes"][0]
    )
    assert owner["debug"]["cost_known"] is False and owner["debug"]["estimated_cost_usd"] is None
    manager = await add_member(client, acc, "support_manager")
    mgr = (await client.get(f"/api/audit/executions/{ex['id']}", headers=manager.headers)).json()
    assert mgr["debug"] is None and mgr["trail"]["context"]["details"] is None


async def test_audit_log_filters_verify_and_tamper_resistance(client, db_engine=None):
    from app.db.session import get_sessionmaker

    acc = await signup(client)
    await make_customer(client, acc, "Logged Person")
    logs = (await client.get("/api/audit/logs", headers=acc.headers)).json()
    assert logs["total"] >= 2 and "user" in logs["facets"]["actor_types"]
    created = (await client.get("/api/audit/logs", params={"action": "customer."}, headers=acc.headers)).json()
    assert created["total"] == 1 and created["items"][0]["actor"]
    v = (await client.get("/api/audit/logs/verify", headers=acc.headers)).json()
    assert v["ok"] is True and v["checked"] == logs["total"] and v["first_broken_id"] is None

    # Append-only: the database refuses edits and deletes.
    import pytest

    async with get_sessionmaker()() as db:
        with pytest.raises(Exception):  # noqa: B017 — the trigger raises a database error
            await db.execute(
                text("UPDATE audit_logs SET action = 'tampered' WHERE id = :i"), {"i": created["items"][0]["id"]}
            )
            await db.commit()
        await db.rollback()
        with pytest.raises(Exception):  # noqa: B017
            await db.execute(text("DELETE FROM audit_logs WHERE id = :i"), {"i": created["items"][0]["id"]})
            await db.commit()
    assert (await client.get("/api/audit/logs/verify", headers=acc.headers)).json()["ok"] is True

    # Exports are permissioned and are themselves audited.
    r = await client.get("/api/audit/logs/export", params={"format": "json"}, headers=acc.headers)
    assert r.status_code == 200 and isinstance(r.json(), list) and r.json()
    after = (await client.get("/api/audit/logs", params={"action": "audit.logs_exported"}, headers=acc.headers)).json()
    assert after["total"] == 1
    manager = await add_member(client, acc, "support_manager")
    assert (await client.get("/api/audit/logs", headers=manager.headers)).status_code == 200
    assert (await client.get("/api/audit/logs/export", headers=manager.headers)).status_code == 403
    r = await client.get("/api/audit/executions/export", headers=acc.headers)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")


async def test_logs_of_another_workspace_are_invisible(client):
    a = await signup(client, "A Co")
    b = await signup(client, "B Co")
    await make_customer(client, a, "Only In A")
    rows = (await client.get("/api/audit/logs", params={"action": "customer."}, headers=b.headers)).json()
    assert rows["total"] == 0


async def test_trail_shows_tools_policy_and_the_human_approval_in_order(client):
    from app.models.enums import OrderStatus
    from tests.test_ai_resolution import order

    acc = await signup(client)
    manager = await add_member(client, acc, "support_manager", "Mira Manager")
    cust = await make_customer(client, acc, "Lena Park")
    await order(acc.workspace_id, cust["id"], "ORD-81001", status=OrderStatus.LOST)
    conv = await start(client, acc, cust, "ai")
    await say(client, acc, conv, "my order ORD-81001 never arrived")
    approval = (
        await client.get("/api/approvals", params={"conversation_id": conv["id"]}, headers=manager.headers)
    ).json()[0]
    await client.post(f"/api/approvals/{approval['id']}/approve", json={}, headers=manager.headers)
    ex = (await client.get("/api/audit/executions", params={"q": conv["id"]}, headers=acc.headers)).json()["items"][0]
    t = (await client.get(f"/api/audit/executions/{ex['id']}", headers=acc.headers)).json()
    tr = t["trail"]
    assert [e["normalized"] for e in tr["entities"]] == ["ORD-81001"] and tr["entities"][0]["verified"] is True
    tools = {c["tool"]: c for c in tr["tool_calls"]}
    assert tools["create_refund_request"]["status"] == "succeeded" and tools["create_refund_request"]["state_changing"]
    assert tr["approvals"][0]["status"] == "approved" and tr["approvals"][0]["decided_by"] == "Mira Manager"
    assert tr["response"]["sent"] and "ORD-81001" in tr["response"]["text"]
    assert tr["policy"]["summary"]
    labels = [e["label"] for e in t["timeline"]]
    req = next(i for i, x in enumerate(labels) if x.startswith("Human approval requested"))
    dec = next(i for i, x in enumerate(labels) if x.startswith("Approval approved by Mira Manager"))
    assert labels[0] == "Customer message received" and req < dec
    # Without audit:debug, tool results don't expose customer data.
    mgr_view = (await client.get(f"/api/audit/executions/{ex['id']}", headers=manager.headers)).json()
    res = next(c for c in mgr_view["trail"]["tool_calls"] if c["tool"] == "check_delivery_status")["result"]
    assert set(res) <= {"ok", "keys"}
