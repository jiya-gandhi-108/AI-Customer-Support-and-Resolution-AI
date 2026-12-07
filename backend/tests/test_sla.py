"""Phase 7: business calendars, SLA monitoring, explained risk, pause/resume, escalation, workload, analytics."""

import uuid
from datetime import UTC, date, datetime, timedelta

from app.sla.calendar import BusinessCalendar
from tests.helpers import add_member, make_customer, signup

TWENTY_FOUR_SEVEN = {
    "name": "Default SLA",
    "is_default": True,
    "targets": {
        "critical": {"first_response_minutes": 15, "resolution_minutes": 240},
        "high": {"first_response_minutes": 60, "resolution_minutes": 480},
        "normal": {"first_response_minutes": 240, "resolution_minutes": 1440},
        "low": {"first_response_minutes": 480, "resolution_minutes": 2880},
    },
    "timezone": "UTC",
    "use_business_hours": False,
    "escalation_policy": [{"when": "at_risk", "priority_min": "critical", "action": "mark_escalated"}],
}


# ------------------------------------------------------------------ calendar


def test_business_minutes_skip_nights_weekends_and_holidays():
    cal = BusinessCalendar(
        timezone="Asia/Kolkata",
        hours={d: [["09:00", "18:00"]] for d in ("mon", "tue", "wed", "thu", "fri")},
        holidays={date(2026, 12, 8)},
    )
    # Friday 17:00 IST + 2 working hours -> Monday 10:00 IST (the weekend doesn't count)
    fri_5pm = datetime(2026, 12, 4, 11, 30, tzinfo=UTC)  # 17:00 IST
    due = cal.add_minutes(fri_5pm, 120)
    assert due.astimezone(cal.tz).strftime("%a %H:%M") == "Mon 10:00"
    # Monday 17:00 + 2h skips the Tuesday holiday -> Wednesday 10:00
    mon_5pm = datetime(2026, 12, 7, 11, 30, tzinfo=UTC)
    assert cal.add_minutes(mon_5pm, 120).astimezone(cal.tz).strftime("%a %H:%M") == "Wed 10:00"
    assert round(cal.minutes_between(fri_5pm, due)) == 120
    assert not cal.is_working_time(datetime(2026, 12, 5, 6, 0, tzinfo=UTC))  # Saturday
    always = BusinessCalendar(use_business_hours=False)
    assert always.add_minutes(fri_5pm, 120) == fri_5pm + timedelta(minutes=120)


# ------------------------------------------------------------------ helpers


async def setup(client, policy=TWENTY_FOUR_SEVEN):
    acc = await signup(client)
    pid = (await client.get("/api/sla/policies", headers=acc.headers)).json()[0]["id"]
    r = await client.put(f"/api/sla/policies/{pid}", json=policy, headers=acc.headers)
    assert r.status_code == 200, r.text
    return acc, pid


async def ticket(client, acc, cust, **kw):
    r = await client.post(
        "/api/tickets", json={"customer_id": cust["id"], "subject": "Order not received", **kw}, headers=acc.headers
    )
    assert r.status_code == 201, r.text
    return r.json()


async def age(ticket_id: str, minutes: int):
    """Move a ticket's clock back, as if it had been created `minutes` ago."""
    from sqlalchemy import update

    from app.db.session import get_sessionmaker
    from app.models import Ticket

    async with get_sessionmaker()() as db:
        t = await db.get(Ticket, uuid.UUID(ticket_id))
        delta = timedelta(minutes=minutes)
        await db.execute(
            update(Ticket)
            .where(Ticket.id == t.id)
            .values(
                created_at=t.created_at - delta,
                first_response_due_at=t.first_response_due_at - delta if t.first_response_due_at else None,
                resolution_due_at=t.resolution_due_at - delta if t.resolution_due_at else None,
            )
        )
        await db.commit()


# ------------------------------------------------------------------ monitoring


async def test_due_dates_risk_alerts_breach_and_no_duplicate_alerts(client):
    acc, _ = await setup(client)
    agent = await add_member(client, acc, "support_agent", "Ava Agent")
    manager = await add_member(client, acc, "support_manager", "Max Manager")
    cust = await make_customer(client, acc)
    t = await ticket(client, acc, cust, priority="critical", assigned_agent_id=agent.user_id)
    created = datetime.fromisoformat(t["created_at"])
    assert abs((datetime.fromisoformat(t["resolution_due_at"]) - created).total_seconds() - 240 * 60) < 5
    sla = (await client.get(f"/api/tickets/{t['id']}/sla", headers=acc.headers)).json()
    assert sla["active_metric"] == "first_response" and sla["status"] == "on_track" and sla["model"] == "rules-v1"

    await age(t["id"], 12)  # 12 of 15 first-response minutes used on a critical ticket
    r = (await client.post("/api/sla/sweep", headers=acc.headers)).json()
    assert r["at_risk"] == 1 and r["transitions"] == 1
    sla = (await client.get(f"/api/tickets/{t['id']}/sla", headers=acc.headers)).json()
    assert sla["status"] == "at_risk" and sla["risk"] >= 0.75
    keys = [f["key"] for f in sla["factors"]]
    assert keys[0] == "time_used" and "priority" in keys
    assert "80% of the 15m target used" in sla["factors"][0]["detail"]
    agent_n = (await client.get("/api/notifications", headers=agent.headers)).json()
    assert agent_n["unread"] == 1 and agent_n["items"][0]["type"] == "sla.at_risk"
    mgr_n = (await client.get("/api/notifications", headers=manager.headers)).json()
    assert any(n["type"] == "sla.critical_at_risk" for n in mgr_n["items"])
    tk = (await client.get(f"/api/tickets/{t['id']}", headers=acc.headers)).json()
    assert tk["status"] == "escalated"  # escalation policy: critical + at risk -> mark escalated

    again = (await client.post("/api/sla/sweep", headers=acc.headers)).json()
    assert again["transitions"] == 0
    assert (await client.get("/api/notifications", headers=agent.headers)).json()["unread"] == 1

    await age(t["id"], 10)
    (await client.post("/api/sla/sweep", headers=acc.headers)).json()
    sla = (await client.get(f"/api/tickets/{t['id']}/sla", headers=acc.headers)).json()
    assert sla["status"] == "breached" and sla["risk"] == 1.0
    types = [e["type"] for e in sla["events"]]
    assert "breached" in types and "at_risk" in types and "escalated" in types


async def test_waiting_on_customer_pauses_and_a_reply_resumes(client):
    acc, _ = await setup(client)
    cust = await make_customer(client, acc)
    conv = (
        await client.post(
            "/api/conversations",
            json={"customer_id": cust["id"], "subject": "Lamp", "first_message": "hi"},
            headers=acc.headers,
        )
    ).json()
    t = await ticket(client, acc, cust, priority="normal", conversation_id=conv["id"], assigned_agent_id=acc.user_id)
    due_before = datetime.fromisoformat(t["resolution_due_at"])
    r = await client.patch(f"/api/tickets/{t['id']}", json={"status": "waiting_for_customer"}, headers=acc.headers)
    assert r.status_code == 200
    sla = (await client.get(f"/api/tickets/{t['id']}/sla", headers=acc.headers)).json()
    assert sla["status"] == "paused" and sla["paused_since"]
    from sqlalchemy import update

    from app.db.session import get_sessionmaker
    from app.models import Ticket

    async with get_sessionmaker()() as db:  # paused for an hour
        await db.execute(
            update(Ticket)
            .where(Ticket.id == uuid.UUID(t["id"]))
            .values(sla_paused_at=datetime.now(UTC) - timedelta(hours=1))
        )
        await db.commit()
    await client.post(
        f"/api/conversations/{conv['id']}/customer-messages", json={"text": "here are the photos"}, headers=acc.headers
    )
    tk = (await client.get(f"/api/tickets/{t['id']}", headers=acc.headers)).json()
    assert tk["status"] == "open"
    shift = (datetime.fromisoformat(tk["resolution_due_at"]) - due_before).total_seconds() / 60
    assert 59 <= shift <= 61  # the deadline moved by the paused hour
    sla = (await client.get(f"/api/tickets/{t['id']}/sla", headers=acc.headers)).json()
    assert sla["paused_minutes"] == 60 and [e["type"] for e in sla["events"]][:2] == ["resumed", "paused"]
    await client.patch(f"/api/tickets/{t['id']}", json={"status": "resolved"}, headers=acc.headers)
    sla = (await client.get(f"/api/tickets/{t['id']}/sla", headers=acc.headers)).json()
    assert sla["status"] == "met" and sla["events"][0]["type"] == "met"


async def test_policy_validation_category_policies_and_permissions(client):
    acc, pid = await setup(client)
    agent = await add_member(client, acc, "support_agent")
    bad_tz = await client.put(
        f"/api/sla/policies/{pid}", json={**TWENTY_FOUR_SEVEN, "timezone": "Mars/Base"}, headers=acc.headers
    )
    assert bad_tz.status_code == 422
    missing = {**TWENTY_FOUR_SEVEN, "targets": {"critical": TWENTY_FOUR_SEVEN["targets"]["critical"]}}
    assert (await client.put(f"/api/sla/policies/{pid}", json=missing, headers=acc.headers)).status_code == 422
    hours = {**TWENTY_FOUR_SEVEN, "business_hours": {"mon": [["18:00", "09:00"]]}}
    assert (await client.put(f"/api/sla/policies/{pid}", json=hours, headers=acc.headers)).status_code == 422
    assert (
        await client.put(f"/api/sla/policies/{pid}", json=TWENTY_FOUR_SEVEN, headers=agent.headers)
    ).status_code == 403
    vip = {
        **TWENTY_FOUR_SEVEN,
        "name": "Billing fast lane",
        "is_default": False,
        "applies_to_categories": ["billing"],
        "targets": {
            **TWENTY_FOUR_SEVEN["targets"],
            "normal": {"first_response_minutes": 30, "resolution_minutes": 120},
        },
    }
    r = await client.post("/api/sla/policies", json=vip, headers=acc.headers)
    assert r.status_code == 201
    cust = await make_customer(client, acc)
    t = await ticket(client, acc, cust, category="billing")
    sla = (await client.get(f"/api/tickets/{t['id']}/sla", headers=acc.headers)).json()
    assert sla["policy"]["name"] == "Billing fast lane" and sla["target_minutes"] == 30
    assert (await client.delete(f"/api/sla/policies/{pid}", headers=acc.headers)).status_code == 409
    assert (await client.delete(f"/api/sla/policies/{r.json()['id']}", headers=acc.headers)).status_code == 204
    sla = (await client.get(f"/api/tickets/{t['id']}/sla", headers=acc.headers)).json()
    assert sla["policy"]["name"] == "Default SLA"


async def test_workload_flags_overload_and_recommends_moves(client):
    acc, _ = await setup(client)
    busy = await add_member(client, acc, "support_agent", "Busy Bee")
    await add_member(client, acc, "support_agent", "Free Fox")
    assert (await client.put("/api/sla/settings", json={"agent_capacity": 3}, headers=acc.headers)).status_code == 200
    cust = await make_customer(client, acc)
    for _ in range(5):
        await ticket(client, acc, cust, assigned_agent_id=busy.user_id)
    w = (await client.get("/api/sla/workload", headers=acc.headers)).json()
    b = next(a for a in w["agents"] if a["name"] == "Busy Bee")
    assert b["open_tickets"] == 5 and b["overloaded"] and w["capacity"] == 3
    assert w["recommendations"] and w["recommendations"][0]["to"]["name"] == "Free Fox"
    assert len(w["recommendations"]) == 2  # 5 open vs capacity 3


async def test_risk_uses_history_and_analytics_report_compliance(client):
    acc, _ = await setup(client)
    cust = await make_customer(client, acc)
    from sqlalchemy import update

    from app.db.session import get_sessionmaker
    from app.models import Ticket

    # Six past "warranty" tickets that each took ~30h against a 24h normal target.
    for _ in range(6):
        t = await ticket(client, acc, cust, category="warranty")
        async with get_sessionmaker()() as db:
            now = datetime.now(UTC)
            await db.execute(
                update(Ticket)
                .where(Ticket.id == uuid.UUID(t["id"]))
                .values(
                    created_at=now - timedelta(hours=40),
                    resolved_at=now - timedelta(hours=10),
                    status="resolved",
                    resolution_due_at=now - timedelta(hours=16),
                    first_response_at=now - timedelta(hours=39),
                )
            )
            await db.commit()
    fresh = await ticket(client, acc, cust, category="warranty")
    sla = (await client.get(f"/api/tickets/{fresh['id']}/sla", headers=acc.headers)).json()
    hist = next(f for f in sla["factors"] if f["key"] == "history")
    assert "n=6" in hist["detail"]
    a = (await client.get("/api/sla/analytics", headers=acc.headers)).json()
    assert a["resolution"] == {"met": 0, "breached": 6, "compliance": 0.0}
    assert a["by_category"][0]["category"] == "warranty"
    other = await signup(client)
    assert (await client.get("/api/sla/analytics", headers=other.headers)).json()["resolution"]["compliance"] is None


async def test_notifications_are_private_and_can_be_marked_read(client):
    acc, _ = await setup(client)
    agent = await add_member(client, acc, "support_agent")
    cust = await make_customer(client, acc)
    t = await ticket(client, acc, cust, priority="critical", assigned_agent_id=agent.user_id)
    await age(t["id"], 13)
    await client.post("/api/sla/sweep", headers=acc.headers)
    items = (await client.get("/api/notifications", headers=agent.headers)).json()["items"]
    assert (await client.post(f"/api/notifications/{items[0]['id']}/read", headers=acc.headers)).status_code == 404
    assert (await client.post(f"/api/notifications/{items[0]['id']}/read", headers=agent.headers)).json()["read_at"]
    assert (await client.get("/api/notifications", headers=agent.headers)).json()["unread"] == 0
    await client.post("/api/notifications/read-all", headers=acc.headers)
    assert (await client.get("/api/notifications", params={"unread": True}, headers=acc.headers)).json()["items"] == []
