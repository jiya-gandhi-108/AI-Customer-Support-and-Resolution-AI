from tests.helpers import add_member, make_customer, signup


async def _ticket(client, acc, cust, **kw):
    r = await client.post(
        "/api/tickets", json={"customer_id": cust["id"], "subject": "Order not received", **kw}, headers=acc.headers
    )
    assert r.status_code == 201, r.text
    return r.json()


async def test_ticket_lifecycle_records_events_and_sla(client):
    owner = await signup(client)
    agent = await add_member(client, owner, "support_agent", "Arun")
    cust = await make_customer(client, owner)
    t = await _ticket(client, owner, cust, priority="high")
    assert t["status"] == "new" and t["number"] == 1001
    assert t["resolution_due_at"] is not None and t["sla_status"] == "on_track"

    r = await client.patch(f"/api/tickets/{t['id']}", json={"assigned_agent_id": agent.user_id}, headers=owner.headers)
    assert r.json()["status"] == "open" and r.json()["assigned_agent"]["full_name"] == "Arun"
    for s in ("in_progress", "waiting_for_customer", "resolved"):
        r = await client.patch(f"/api/tickets/{t['id']}", json={"status": s}, headers=agent.headers)
        assert r.status_code == 200, r.text
    assert r.json()["resolved_at"] is not None

    # Resolved tickets cannot jump to in_progress; they must be reopened.
    r = await client.patch(f"/api/tickets/{t['id']}", json={"status": "in_progress"}, headers=agent.headers)
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_transition"
    r = await client.post(f"/api/tickets/{t['id']}/reopen", headers=agent.headers)
    assert r.json()["status"] == "open" and r.json()["reopened_count"] == 1 and r.json()["resolved_at"] is None

    events = [
        e["event_type"] for e in (await client.get(f"/api/tickets/{t['id']}/events", headers=owner.headers)).json()
    ]
    assert events[0] == "created" and "assigned" in events and "reopened" in events
    assert events.count("status_changed") >= 3


async def test_ticket_numbers_are_sequential_per_workspace(client):
    a, b = await signup(client, "Alpha"), await signup(client, "Beta")
    ca, cb = await make_customer(client, a), await make_customer(client, b)
    nums_a = [(await _ticket(client, a, ca))["number"] for _ in range(3)]
    nums_b = [(await _ticket(client, b, cb))["number"] for _ in range(2)]
    assert nums_a == [1001, 1002, 1003] and nums_b == [1001, 1002]


async def test_filters_sorting_pagination(client):
    acc = await signup(client)
    cust = await make_customer(client, acc, "Priya Sharma")
    for i, p in enumerate(["low", "critical", "normal", "high", "critical"]):
        await _ticket(client, acc, cust, subject=f"Issue {i}", priority=p, category="delivery" if i % 2 else "billing")
    r = await client.get("/api/tickets", params={"priority": ["critical"]}, headers=acc.headers)
    assert r.json()["total"] == 2
    r = await client.get("/api/tickets", params={"category": "delivery"}, headers=acc.headers)
    assert r.json()["total"] == 2
    r = await client.get("/api/tickets", params={"sort": "priority", "page_size": 2}, headers=acc.headers)
    page1 = r.json()
    assert page1["total"] == 5 and [t["priority"] for t in page1["items"]] == ["critical", "critical"]
    page3 = (
        await client.get("/api/tickets", params={"sort": "priority", "page_size": 2, "page": 3}, headers=acc.headers)
    ).json()
    assert [t["priority"] for t in page3["items"]] == ["low"]
    r = await client.get("/api/tickets", params={"q": "priya"}, headers=acc.headers)
    assert r.json()["total"] == 5  # matches customer name
    r = await client.get("/api/tickets", params={"q": "#1003"}, headers=acc.headers)
    assert [t["number"] for t in r.json()["items"]] == [1003]
    r = await client.get("/api/tickets", params={"assigned": "unassigned"}, headers=acc.headers)
    assert r.json()["total"] == 5


async def test_bulk_update_is_atomic(client):
    acc = await signup(client)
    cust = await make_customer(client, acc)
    t1 = await _ticket(client, acc, cust)
    t2 = await _ticket(client, acc, cust)
    await client.patch(f"/api/tickets/{t2['id']}", json={"status": "closed"}, headers=acc.headers)
    # closed -> in_progress is invalid for t2, so nothing (not even t1) changes.
    r = await client.post(
        "/api/tickets/bulk", json={"ticket_ids": [t1["id"], t2["id"]], "status": "in_progress"}, headers=acc.headers
    )
    assert r.status_code == 400
    assert (await client.get(f"/api/tickets/{t1['id']}", headers=acc.headers)).json()["status"] == "new"
    r = await client.post(
        "/api/tickets/bulk",
        json={"ticket_ids": [t1["id"]], "priority": "critical", "assigned_agent_id": acc.user_id},
        headers=acc.headers,
    )
    assert r.status_code == 200
    got = (await client.get(f"/api/tickets/{t1['id']}", headers=acc.headers)).json()
    assert got["priority"] == "critical" and got["assigned_agent_id"] == acc.user_id


async def test_duplicate_detection_and_merge(client):
    acc = await signup(client)
    cust = await make_customer(client, acc)
    other = await make_customer(client, acc, "Someone Else")
    t1 = await _ticket(client, acc, cust, subject="I haven't received my order ORD-1001")
    t2 = await _ticket(client, acc, cust, subject="havent recieved my order ORD-1001 yet")
    t3 = await _ticket(client, acc, cust, subject="Change my billing address")
    await _ticket(client, acc, other, subject="I haven't received my order ORD-1001")

    dups = (await client.get(f"/api/tickets/{t1['id']}/duplicates", headers=acc.headers)).json()
    assert [d["ticket"]["id"] for d in dups] == [t2["id"]]
    assert 0.55 <= dups[0]["similarity"] <= 1

    r = await client.post(f"/api/tickets/{t1['id']}/merge", json={"source_ticket_ids": [t2["id"]]}, headers=acc.headers)
    assert r.status_code == 200
    merged = (await client.get(f"/api/tickets/{t2['id']}", headers=acc.headers)).json()
    assert merged["status"] == "closed" and merged["merged_into_id"] == t1["id"]
    # Merged tickets drop out of the default list and cannot be edited.
    ids = [t["id"] for t in (await client.get("/api/tickets", headers=acc.headers)).json()["items"]]
    assert t2["id"] not in ids and t3["id"] in ids
    r = await client.patch(f"/api/tickets/{t2['id']}", json={"status": "open"}, headers=acc.headers)
    assert r.status_code == 409
    # Cross-customer merge is refused.
    t_other = (await client.get("/api/tickets", params={"customer_id": other["id"]}, headers=acc.headers)).json()[
        "items"
    ][0]
    r = await client.post(
        f"/api/tickets/{t1['id']}/merge", json={"source_ticket_ids": [t_other["id"]]}, headers=acc.headers
    )
    assert r.status_code == 400


async def test_notes_and_csv_export(client):
    acc = await signup(client)
    cust = await make_customer(client, acc, "Export Person")
    t = await _ticket(client, acc, cust, subject="Refund, please")
    n = await client.post(f"/api/tickets/{t['id']}/notes", json={"body": "Checked with warehouse"}, headers=acc.headers)
    assert n.status_code == 201 and n.json()["author_name"] == "Owner"
    r = await client.get("/api/tickets/export.csv", headers=acc.headers)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    lines = r.text.strip().splitlines()
    assert lines[0].startswith("number,subject") and '"Refund, please"' in lines[1]
