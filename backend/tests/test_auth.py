from tests.helpers import PASSWORD, add_member, signup, unique_email


async def test_register_creates_workspace_with_defaults(client):
    acc = await signup(client, workspace="Northwind Retail")
    r = await client.get("/api/workspace", headers=acc.headers)
    assert r.status_code == 200
    ws = r.json()
    assert ws["name"] == "Northwind Retail" and ws["role"] == "owner"
    assert ws["public_key"].startswith("pk_") and "workspace:delete" in ws["permissions"]
    langs = (await client.get("/api/workspace/languages", headers=acc.headers)).json()
    assert {lng["code"] for lng in langs} == {"en", "hi", "es", "fr", "de", "pt", "ar"}
    assert next(lng for lng in langs if lng["code"] == "ar")["is_rtl"] is True


async def test_register_rejects_weak_password_and_duplicate_email(client):
    r = await client.post(
        "/api/auth/register",
        json={"full_name": "A", "email": unique_email(), "password": "short", "workspace_name": "WS"},
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    acc = await signup(client)
    r = await client.post(
        "/api/auth/register",
        json={"full_name": "A", "email": acc.email.upper(), "password": PASSWORD, "workspace_name": "WS"},
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "email_taken"


async def test_login_wrong_password_is_generic(client):
    acc = await signup(client)
    bad = await client.post("/api/auth/login", json={"email": acc.email, "password": "Wrong-pass-123"})
    missing = await client.post("/api/auth/login", json={"email": unique_email(), "password": "Wrong-pass-123"})
    assert bad.status_code == missing.status_code == 401
    assert bad.json() == missing.json()


async def test_refresh_rotates_and_detects_reuse(client):
    acc = await signup(client)
    old_cookie = client.cookies.get("ra_refresh")
    r = await client.post("/api/auth/refresh")
    assert r.status_code == 200
    new_token = r.json()["access_token"]
    assert client.cookies.get("ra_refresh") != old_cookie
    assert (await client.get("/api/auth/me", headers={"Authorization": f"Bearer {new_token}"})).status_code == 200

    # Replaying the rotated token revokes the whole family, including the newest session.
    client.cookies.clear()
    client.cookies.set("ra_refresh", old_cookie, domain="test.local", path="/api/auth")
    r = await client.post("/api/auth/refresh")
    assert r.status_code == 401
    assert (await client.get("/api/auth/me", headers={"Authorization": f"Bearer {new_token}"})).status_code == 401
    assert (await client.get("/api/auth/me", headers={"Authorization": f"Bearer {acc.token}"})).status_code == 401


async def test_logout_ends_session(client):
    acc = await signup(client)
    assert (await client.post("/api/auth/logout")).status_code == 204
    assert (await client.get("/api/auth/me", headers={"Authorization": f"Bearer {acc.token}"})).status_code == 401


async def test_protected_routes_require_auth(client):
    assert (await client.get("/api/tickets")).status_code == 401
    r = await client.get("/api/tickets", headers={"Authorization": "Bearer not-a-jwt"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "unauthorized"


async def test_login_rate_limited(client):
    acc = await signup(client)
    codes = [
        (await client.post("/api/auth/login", json={"email": acc.email, "password": "Wrong-pass-123"})).status_code
        for _ in range(11)
    ]
    assert codes[:10] == [401] * 10 and codes[10] == 429


async def test_invite_flow_and_role_limits(client):
    owner = await signup(client)
    manager = await add_member(client, owner, "support_manager", "Mia Manager")
    # Managers can invite agents but not admins (role above their own).
    r = await client.post("/api/team/invites", json={"email": unique_email(), "role": "admin"}, headers=manager.headers)
    assert r.status_code == 403
    agent = await add_member(client, manager, "support_agent", "Arun Agent")
    members = (await client.get("/api/team/members", headers=owner.headers)).json()
    roles = {m["email"]: m["role"] for m in members}
    assert roles[manager.email] == "support_manager" and roles[agent.email] == "support_agent"
    # Agents cannot manage members.
    agent_member = next(m for m in members if m["email"] == agent.email)
    r = await client.patch(f"/api/team/members/{agent_member['id']}", json={"role": "admin"}, headers=agent.headers)
    assert r.status_code == 403


async def test_last_owner_cannot_be_removed(client):
    owner = await signup(client)
    admin = await add_member(client, owner, "admin")
    members = (await client.get("/api/team/members", headers=admin.headers)).json()
    owner_member = next(m for m in members if m["role"] == "owner")
    r = await client.delete(f"/api/team/members/{owner_member['id']}", headers=admin.headers)
    assert r.status_code == 403  # admin cannot touch a member above their role


async def test_language_settings(client):
    acc = await signup(client)
    r = await client.put(
        "/api/workspace/languages", json={"enabled": ["en", "hi"], "default": "fr"}, headers=acc.headers
    )
    assert r.status_code == 400 and r.json()["error"]["code"] == "default_not_enabled"
    r = await client.put(
        "/api/workspace/languages", json={"enabled": ["en", "hi"], "default": "hi"}, headers=acc.headers
    )
    assert r.status_code == 200
    enabled = {lng["code"] for lng in r.json() if lng["is_enabled"]}
    assert enabled == {"en", "hi"}
    assert (await client.get("/api/workspace", headers=acc.headers)).json()["default_language"] == "hi"


async def test_users_can_edit_their_display_name(client):
    from tests.helpers import signup

    acc = await signup(client)
    r = await client.patch("/api/auth/me", json={"full_name": "  Jiya   Gandhi "}, headers=acc.headers)
    assert r.status_code == 200 and r.json()["user"]["full_name"] == "Jiya Gandhi"
    assert (await client.get("/api/auth/me", headers=acc.headers)).json()["user"]["full_name"] == "Jiya Gandhi"
    assert (await client.patch("/api/auth/me", json={"full_name": "   "}, headers=acc.headers)).status_code == 400
    assert (await client.patch("/api/auth/me", json={"full_name": "x" * 121}, headers=acc.headers)).status_code == 422
    logs = (await client.get("/api/audit/logs", params={"action": "user.profile_updated"}, headers=acc.headers)).json()
    assert logs["total"] == 1
