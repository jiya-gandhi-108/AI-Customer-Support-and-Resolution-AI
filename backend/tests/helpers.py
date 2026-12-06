import uuid
from dataclasses import dataclass

import httpx

PASSWORD = "Sup3r-secret-pass"


@dataclass
class Account:
    email: str
    token: str
    user_id: str
    workspace_id: str

    @property
    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}", "X-Workspace-Id": self.workspace_id}


def unique_email(prefix: str = "user") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@example.com"


async def signup(client: httpx.AsyncClient, workspace: str = "Acme Support", name: str = "Owner") -> Account:
    email = unique_email("owner")
    r = await client.post(
        "/api/auth/register",
        json={"full_name": name, "email": email, "password": PASSWORD, "workspace_name": workspace},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    return Account(email, body["access_token"], body["user"]["id"], body["workspaces"][0]["id"])


async def add_member(client: httpx.AsyncClient, owner: Account, role: str, name: str = "Member") -> Account:
    email = unique_email(role)
    r = await client.post("/api/team/invites", json={"email": email, "role": role}, headers=owner.headers)
    assert r.status_code == 201, r.text
    token = r.json()["invite_url"].rsplit("/", 1)[1]
    client.cookies.clear()
    r = await client.post("/api/auth/invites/accept", json={"token": token, "full_name": name, "password": PASSWORD})
    assert r.status_code == 200, r.text
    body = r.json()
    return Account(email, body["access_token"], body["user"]["id"], owner.workspace_id)


async def make_customer(client: httpx.AsyncClient, acc: Account, name: str = "Jane Doe") -> dict:
    r = await client.post("/api/customers", json={"name": name, "email": unique_email("cust")}, headers=acc.headers)
    assert r.status_code == 201, r.text
    return r.json()
