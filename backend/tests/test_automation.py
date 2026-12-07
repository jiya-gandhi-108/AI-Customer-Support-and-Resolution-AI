"""Phase 7: automation rules — validation, matching, actions, history, isolation."""

import pytest
from pydantic import ValidationError

from app.automation.schema import TEMPLATES, RuleIn
from tests.helpers import add_member, make_customer, signup


def tpl(key: str) -> dict:
    t = next(x for x in TEMPLATES if x["key"] == key)
    return {k: t[k] for k in ("name", "trigger", "conditions", "actions")}


def test_rules_are_declarative_and_validated():
    RuleIn.model_validate(tpl("escalate_critical_complaints"))
    for bad in (
        {**tpl("classify"), "trigger": "cron.every_minute"},
        {
            **tpl("classify"),
            "conditions": {"match": "all", "conditions": [{"field": "__import__('os')", "op": "eq", "value": 1}]},
        },
        {
            **tpl("classify"),
            "conditions": {"match": "all", "conditions": [{"field": "ticket.priority", "op": "gt", "value": "high"}]},
        },
        {
            **tpl("classify"),
            "conditions": {"match": "all", "conditions": [{"field": "ticket.priority", "op": "eq", "value": "urgent"}]},
        },
        {**tpl("classify"), "actions": [{"type": "run_python", "code": "print(1)"}]},
        {**tpl("classify"), "actions": [{"type": "add_internal_note", "body": "Hi {{customer.password}}"}]},
        {**tpl("classify"), "actions": []},
    ):
        with pytest.raises(ValidationError):
            RuleIn.model_validate(bad)


async def rule(client, acc, body, expect=201):
    r = await client.post("/api/automation/rules", json=body, headers=acc.headers)
    assert r.status_code == expect, r.text
    return r.json()


async def test_delivery_tickets_are_assigned_and_tagged_with_history(client):
    acc = await signup(client)
    agent = await add_member(client, acc, "support_agent", "Dee Livery")
    await rule(client, acc, tpl("assign_delivery"))
    cust = await make_customer(client, acc)
    t = (
        await client.post(
            "/api/tickets",
            json={"customer_id": cust["id"], "subject": "Parcel late", "category": "delayed_delivery"},
            headers=acc.headers,
        )
    ).json()
    tk = (await client.get(f"/api/tickets/{t['id']}", headers=acc.headers)).json()
    assert tk["assigned_agent_id"] == agent.user_id and "delivery" in tk["tags"]
    other = (
        await client.post(
            "/api/tickets",
            json={"customer_id": cust["id"], "subject": "Invoice", "category": "billing"},
            headers=acc.headers,
        )
    ).json()
    assert (await client.get(f"/api/tickets/{other['id']}", headers=acc.headers)).json()["assigned_agent_id"] is None
    ex = (await client.get("/api/automation/executions", headers=acc.headers)).json()
    assert ex["total"] == 1 and ex["items"][0]["status"] == "succeeded"
    assert ex["items"][0]["actions_result"][0]["conditions"][0].endswith("→ yes (is 'delayed_delivery')")
    rules = (await client.get("/api/automation/rules", headers=acc.headers)).json()
    assert rules[0]["execution_count"] == 1


async def test_disabled_rules_dont_run_and_managers_only_can_edit(client):
    acc = await signup(client)
    agent = await add_member(client, acc, "support_agent")
    await rule(client, agent, tpl("assign_delivery"), expect=403)
    r = await rule(client, acc, tpl("assign_delivery"))
    await client.patch(f"/api/automation/rules/{r['id']}", json={"is_enabled": False}, headers=acc.headers)
    cust = await make_customer(client, acc)
    t = (
        await client.post(
            "/api/tickets",
            json={"customer_id": cust["id"], "subject": "Late", "category": "shipping"},
            headers=acc.headers,
        )
    ).json()
    assert (await client.get(f"/api/tickets/{t['id']}", headers=acc.headers)).json()["assigned_agent_id"] is None
    other = await signup(client)
    assert (
        await client.put(f"/api/automation/rules/{r['id']}", json=tpl("classify"), headers=other.headers)
    ).status_code == 404


async def test_notify_escalate_note_and_dry_run(client):
    acc = await signup(client)
    manager = await add_member(client, acc, "support_manager")
    body = {
        "name": "Critical subject words",
        "trigger": "ticket.created",
        "conditions": {
            "match": "any",
            "conditions": [{"field": "ticket.subject", "op": "contains_any", "value": ["lawyer", "fraud"]}],
        },
        "actions": [
            {"type": "escalate", "reason": "Legal or fraud keywords"},
            {"type": "notify", "target": "managers", "message": "Ticket #{{ticket.number}}: {{ticket.subject}}"},
            {"type": "add_internal_note", "body": "Handle carefully for {{customer.first_name}}."},
        ],
    }
    await rule(client, acc, body)
    cust = await make_customer(client, acc, "Rita Moreno")
    t = (
        await client.post(
            "/api/tickets", json={"customer_id": cust["id"], "subject": "I will call my lawyer"}, headers=acc.headers
        )
    ).json()
    tk = (await client.get(f"/api/tickets/{t['id']}", headers=acc.headers)).json()
    assert tk["status"] == "escalated"
    n = (await client.get("/api/notifications", headers=manager.headers)).json()["items"]
    assert n[0]["body"] == f"Ticket #{t['number']}: I will call my lawyer"
    dry = (
        await client.post("/api/automation/test", json={"rule": body, "ticket_id": t["id"]}, headers=acc.headers)
    ).json()
    assert dry["matched"] and dry["would_run"][0] == "Escalate"
    t2 = (
        await client.post("/api/tickets", json={"customer_id": cust["id"], "subject": "Hello"}, headers=acc.headers)
    ).json()
    dry2 = (
        await client.post("/api/automation/test", json={"rule": body, "ticket_id": t2["id"]}, headers=acc.headers)
    ).json()
    assert not dry2["matched"] and dry2["would_run"] == []


async def test_failing_rule_is_recorded_and_doesnt_break_the_request(client, monkeypatch):
    import app.automation.engine as eng

    async def boom(*a, **k):
        raise RuntimeError("downstream unavailable")

    acc = await signup(client)
    await rule(client, acc, tpl("assign_delivery"))
    monkeypatch.setattr(eng, "run_action", boom)
    cust = await make_customer(client, acc)
    r = await client.post(
        "/api/tickets", json={"customer_id": cust["id"], "subject": "Late", "category": "shipping"}, headers=acc.headers
    )
    assert r.status_code == 201
    ex = (await client.get("/api/automation/executions", params={"status": "failed"}, headers=acc.headers)).json()
    assert ex["total"] == 1 and "downstream unavailable" in ex["items"][0]["error"]
    assert (await client.get("/api/automation/rules", headers=acc.headers)).json()[0]["failures_7d"] == 1


async def test_follow_up_is_policy_checked(client):
    acc = await signup(client)
    await rule(client, acc, tpl("follow_up"))
    cust = await make_customer(client, acc, "Omar Haddad")
    conv = (
        await client.post(
            "/api/conversations",
            json={"customer_id": cust["id"], "subject": "Lamp", "first_message": "hi"},
            headers=acc.headers,
        )
    ).json()
    t = (
        await client.post(
            "/api/tickets",
            json={"customer_id": cust["id"], "subject": "Lamp", "conversation_id": conv["id"]},
            headers=acc.headers,
        )
    ).json()
    await client.patch(f"/api/tickets/{t['id']}", json={"status": "open"}, headers=acc.headers)
    await client.patch(f"/api/tickets/{t['id']}", json={"status": "waiting_for_customer"}, headers=acc.headers)
    msgs = (await client.get(f"/api/conversations/{conv['id']}", headers=acc.headers)).json()["messages"]
    fu = [m for m in msgs if (m["ai_annotations"] or {}).get("kind") == "automation_follow_up"]
    assert len(fu) == 1 and fu[0]["original_text"].startswith(f"Hi Omar, just checking in on ticket #{t['number']}")
    bad = {
        **tpl("follow_up"),
        "name": "Bad",
        "actions": [{"type": "send_follow_up", "message": "Please send your password so we can check."}],
    }
    await rule(client, acc, bad)
    await client.patch(f"/api/tickets/{t['id']}", json={"status": "open"}, headers=acc.headers)
    await client.patch(f"/api/tickets/{t['id']}", json={"status": "waiting_for_customer"}, headers=acc.headers)
    ex = (await client.get("/api/automation/executions", headers=acc.headers)).json()["items"]
    blocked = next(e for e in ex if e["rule_name"] == "Bad")
    assert "blocked by policy checks" in blocked["actions_result"][1]["skipped"]


async def test_catalogue_lists_only_whitelisted_building_blocks(client):
    acc = await signup(client)
    c = (await client.get("/api/automation/catalogue", headers=acc.headers)).json()
    assert {t["key"] for t in c["triggers"]} >= {"ticket.created", "sla.at_risk", "message.received"}
    assert all(f["ops"] for f in c["fields"]) and len(c["templates"]) >= 6


async def test_unassigned_at_risk_ticket_is_rescued_by_the_sla_trigger(client):
    from tests.test_sla import TWENTY_FOUR_SEVEN, age

    acc = await signup(client)
    pid = (await client.get("/api/sla/policies", headers=acc.headers)).json()[0]["id"]
    await client.put(
        f"/api/sla/policies/{pid}", json={**TWENTY_FOUR_SEVEN, "escalation_policy": []}, headers=acc.headers
    )
    agent = await add_member(client, acc, "support_agent", "Rex Rescuer")
    await rule(client, acc, tpl("notify_sla_risk"))
    cust = await make_customer(client, acc)
    t = (
        await client.post(
            "/api/tickets", json={"customer_id": cust["id"], "subject": "Help", "priority": "high"}, headers=acc.headers
        )
    ).json()
    await age(t["id"], 50)  # 50 of 60 first-response minutes, unassigned
    await client.post("/api/sla/sweep", headers=acc.headers)
    tk = (await client.get(f"/api/tickets/{t['id']}", headers=acc.headers)).json()
    assert tk["assigned_agent_id"] == agent.user_id
    n = (await client.get("/api/notifications", headers=agent.headers)).json()["items"]
    assert any("was assigned to you" in (x["body"] or "") for x in n)
