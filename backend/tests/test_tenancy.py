"""Tenant isolation and RBAC: another workspace's records must be invisible (404), not merely forbidden."""

from tests.helpers import add_member, make_customer, signup


async def test_cross_tenant_access_returns_404(client):
    a = await signup(client, workspace="Tenant A")
    b = await signup(client, workspace="Tenant B")
    cust_a = await make_customer(client, a, "Alice of A")
    t = (
        await client.post(
            "/api/tickets", json={"customer_id": cust_a["id"], "subject": "Where is my order"}, headers=a.headers
        )
    ).json()
    conv = (
        await client.post(
            "/api/conversations", json={"customer_id": cust_a["id"], "first_message": "Hi"}, headers=a.headers
        )
    ).json()

    for path in (
        f"/api/customers/{cust_a['id']}",
        f"/api/tickets/{t['id']}",
        f"/api/conversations/{conv['id']}",
        f"/api/tickets/{t['id']}/events",
        f"/api/customers/{cust_a['id']}/orders",
    ):
        r = await client.get(path, headers=b.headers)
        assert r.status_code == 404, path

    r = await client.patch(f"/api/tickets/{t['id']}", json={"status": "closed"}, headers=b.headers)
    assert r.status_code == 404
    # B cannot create a ticket for A's customer either.
    r = await client.post("/api/tickets", json={"customer_id": cust_a["id"], "subject": "x"}, headers=b.headers)
    assert r.status_code == 404
    # Lists never leak.
    assert (await client.get("/api/tickets", headers=b.headers)).json()["total"] == 0
    assert (await client.get("/api/customers", headers=b.headers)).json()["total"] == 0
    hits = (await client.get("/api/search", params={"q": "Alice"}, headers=b.headers)).json()
    assert hits == []


async def test_workspace_header_must_be_a_membership(client):
    a = await signup(client, workspace="Tenant A")
    b = await signup(client, workspace="Tenant B")
    spoofed = {"Authorization": f"Bearer {a.token}", "X-Workspace-Id": b.workspace_id}
    assert (await client.get("/api/tickets", headers=spoofed)).status_code == 404
    no_ws = {"Authorization": f"Bearer {a.token}"}
    assert (await client.get("/api/tickets", headers=no_ws)).status_code == 403


async def test_cannot_assign_to_user_from_other_workspace(client):
    a = await signup(client, workspace="Tenant A")
    b = await signup(client, workspace="Tenant B")
    cust = await make_customer(client, a)
    r = await client.post(
        "/api/tickets",
        json={"customer_id": cust["id"], "subject": "S", "assigned_agent_id": b.user_id},
        headers=a.headers,
    )
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_assignee"


async def test_viewer_is_read_only(client):
    owner = await signup(client)
    viewer = await add_member(client, owner, "viewer")
    cust = await make_customer(client, owner)
    assert (await client.get("/api/tickets", headers=viewer.headers)).status_code == 200
    assert (
        await client.post("/api/tickets", json={"customer_id": cust["id"], "subject": "S"}, headers=viewer.headers)
    ).status_code == 403
    conv = (
        await client.post(
            "/api/conversations", json={"customer_id": cust["id"], "first_message": "Hi"}, headers=owner.headers
        )
    ).json()
    r = await client.post(f"/api/conversations/{conv['id']}/messages", json={"text": "x"}, headers=viewer.headers)
    assert r.status_code == 403
    assert (
        await client.patch(f"/api/conversations/{conv['id']}", json={"status": "resolved"}, headers=viewer.headers)
    ).status_code == 403


async def test_agent_cannot_bulk_or_merge(client):
    owner = await signup(client)
    agent = await add_member(client, owner, "support_agent")
    cust = await make_customer(client, owner)
    t1 = (
        await client.post("/api/tickets", json={"customer_id": cust["id"], "subject": "A"}, headers=owner.headers)
    ).json()
    t2 = (
        await client.post("/api/tickets", json={"customer_id": cust["id"], "subject": "B"}, headers=owner.headers)
    ).json()
    assert (
        await client.post(
            "/api/tickets/bulk", json={"ticket_ids": [t1["id"]], "status": "closed"}, headers=agent.headers
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/tickets/{t1['id']}/merge", json={"source_ticket_ids": [t2["id"]]}, headers=agent.headers
        )
    ).status_code == 403
