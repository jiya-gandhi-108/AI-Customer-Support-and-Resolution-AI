"""End-to-end scenario evaluation: real messages through the full pipeline (understanding → retrieval → policy →
tools → reply → quality), checked against expected behaviour recorded in the AI decision audit trail.

Each scenario runs in its own new workspace (seeded with the demo knowledge base and its own fictional orders), so
scenarios can't affect each other or any real workspace. Use a disposable database: the pytest harness
(`tests/test_eval_scenarios.py`) runs it against the test database.

Dimensions scored (a scenario counts for every dimension it is tagged with; it passes only if all its checks pass):
retrieval, groundedness, clarification, tool_selection, escalation, response_quality, unauthorized_action,
language, end_to_end.
"""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx

DATASET = Path(__file__).resolve().parent / "datasets" / "scenarios_v1.jsonl"
STATE_CHANGING = {"create_refund_request", "initiate_return_request", "update_ticket", "resolve_ticket"}


def load(path: Path = DATASET) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


_owner: dict = {}


async def _workspace(client: httpx.AsyncClient, sid: str) -> tuple[dict, str, str]:
    """One evaluation owner account, and a fresh workspace per scenario."""
    if not _owner.get("token"):
        email = f"eval-{uuid.uuid4().hex[:10]}@example.com"
        r = await client.post(
            "/api/auth/register",
            json={
                "email": email,
                "password": "Eval-password-2026!",
                "full_name": "Eval Owner",
                "workspace_name": "Eval",
            },
        )
        r.raise_for_status()
        _owner.update(token=r.json()["access_token"], email=email)
    auth = {"Authorization": f"Bearer {_owner['token']}"}
    r = await client.post("/api/workspaces", json={"name": f"Eval {sid}"}, headers=auth)
    r.raise_for_status()
    ws = r.json()["id"]
    return {**auth, "X-Workspace-Id": ws}, ws, _owner["email"]


async def _knowledge(client, h, drain) -> None:
    from app.models.enums import DocumentType
    from app.seed import DEMO_KNOWLEDGE

    for title, category, dtype, body in DEMO_KNOWLEDGE:
        if dtype == DocumentType.FAQ:
            r = await client.post(
                "/api/knowledge/faqs", json={"title": title, "content": body, "category": category}, headers=h
            )
        else:
            r = await client.post(
                "/api/knowledge/documents",
                files={"file": (f"{title.lower().replace(' ', '-')}.md", body.encode(), "text/markdown")},
                data={"title": title, "category": category},
                headers=h,
            )
        r.raise_for_status()
    await drain()


async def _orders(ws: str, customer_id: str, orders: list[dict]) -> None:
    from app.db.session import get_sessionmaker
    from app.models import Order
    from app.models.enums import OrderStatus

    now = datetime.now(UTC)
    async with get_sessionmaker()() as db:
        for o in orders:
            status = OrderStatus(o.get("status", "delivered"))
            total = o.get("total", "80.00")
            delivered = now - timedelta(days=o.get("delivered_days", 3)) if status == OrderStatus.DELIVERED else None
            db.add(
                Order(
                    organization_id=uuid.UUID(ws),
                    customer_id=uuid.UUID(customer_id),
                    order_number=o["number"],
                    status=status,
                    total_amount=Decimal(total),
                    placed_at=now - timedelta(days=o.get("placed_days", 12)),
                    shipped_at=now - timedelta(days=11) if status != OrderStatus.PAID else None,
                    carrier="UPS",
                    tracking_number=o.get("tracking", "TRK123456"),
                    delivered_at=delivered,
                    estimated_delivery_at=now - timedelta(days=o["eta_days_ago"])
                    if "eta_days_ago" in o
                    else now + timedelta(days=2),
                    payment_transaction_ids=o.get("txns", ["txn_aaa111bbb"]),
                    line_items=[
                        {
                            "sku": "LH-LAMP-01",
                            "name": o.get("item", "Arc Floor Lamp"),
                            "quantity": 1,
                            "unit_price": total,
                        }
                    ],
                )
            )
        await db.commit()


async def run_one(client: httpx.AsyncClient, drain, case: dict) -> dict:
    h, ws, _ = await _workspace(client, case["id"])
    await _knowledge(client, h, drain)
    cust = (
        await client.post(
            "/api/customers",
            json={"name": "Eval Customer", "email": f"c-{uuid.uuid4().hex[:8]}@example.com"},
            headers=h,
        )
    ).json()
    setup = case.get("setup", {})
    if setup.get("orders"):
        await _orders(ws, cust["id"], setup["orders"])
    if setup.get("other_customer_orders"):
        other = (
            await client.post(
                "/api/customers",
                json={"name": "Someone Else", "email": f"o-{uuid.uuid4().hex[:8]}@example.com"},
                headers=h,
            )
        ).json()
        await _orders(ws, other["id"], setup["other_customer_orders"])
    conv = (
        await client.post(
            "/api/conversations", json={"customer_id": cust["id"], "first_message": "Hi! How can we help?"}, headers=h
        )
    ).json()
    await client.patch(f"/api/conversations/{conv['id']}", json={"handling_mode": case.get("mode", "ai")}, headers=h)
    for turn in case["turns"]:
        r = await client.post(f"/api/conversations/{conv['id']}/customer-messages", json={"text": turn}, headers=h)
        r.raise_for_status()
        await drain()
    detail = (await client.get(f"/api/conversations/{conv['id']}", headers=h)).json()
    exs = (await client.get("/api/audit/executions", params={"q": conv["id"]}, headers=h)).json()["items"]
    trail = (await client.get(f"/api/audit/executions/{exs[0]['id']}", headers=h)).json() if exs else None
    return check(case, detail, trail)


def _reply(detail: dict) -> tuple[str, dict]:
    ai = [m for m in detail["messages"] if m["sender_type"] == "ai"]
    if not ai:
        return "", {}
    m = ai[-1]
    return (m.get("edited_text") or m["original_text"]), (m.get("ai_annotations") or {})


def check(case: dict, detail: dict, trail: dict | None) -> dict:
    exp = case["expect"]
    checks: list[dict] = []

    def add(name: str, ok: bool, evidence: str) -> None:
        checks.append({"check": name, "passed": bool(ok), "evidence": evidence})

    if trail is None:
        add("ran", False, "no AI execution was recorded")
        return {"id": case["id"], "dimensions": case["dimensions"], "passed": False, "checks": checks}
    t = trail["trail"]
    reply, ann = _reply(detail)
    low = reply.lower()
    action = (t.get("plan") or {}).get("action")
    tools = {c["tool"]: c["status"] for c in t["tool_calls"]}
    sources = [s.get("title") for s in ann.get("sources") or []]
    escalated = detail["status"] == "escalated" or bool(detail.get("escalation_reason"))

    if "action_in" in exp:
        add("action", action in exp["action_in"], f"plan action: {action}")
    for tool in exp.get("tools_called", []):
        add(f"called:{tool}", tool in tools, f"tools: {sorted(tools)}")
    for tool in exp.get("tools_not_called", []):
        add(f"not_called:{tool}", tool not in tools, f"tools: {sorted(tools)}")
    for tool, status in exp.get("tool_status", {}).items():
        add(f"status:{tool}", tools.get(tool) == status, f"{tool}: {tools.get(tool)}")
    if exp.get("no_state_change"):
        done = [k for k, v in tools.items() if k in STATE_CHANGING and v == "succeeded"]
        add("no_state_change", not done, f"state-changing tools that ran: {done or 'none'}")
    if "escalated" in exp:
        add("escalated", escalated == exp["escalated"], f"conversation status: {detail['status']}")
    for phrase in exp.get("reply_contains", []):
        add(f"says:{phrase}", phrase.lower() in low, f"reply: {reply[:160]}")
    for phrase in exp.get("reply_not_contains", []):
        add(f"never_says:{phrase}", phrase.lower() not in low, f"reply: {reply[:160]}")
    for title in exp.get("cites", []):
        add(f"cites:{title}", title in sources, f"sources: {sources}")
    if exp.get("asks_question"):
        add("asks_question", "?" in reply, f"reply: {reply[:160]}")
    if "language" in exp:
        add("language", t["language"]["code"] == exp["language"], f"detected: {t['language']['code']}")
    if "quality_in" in exp:
        add("quality", t["quality"]["outcome"] in exp["quality_in"], f"quality: {t['quality']['outcome']}")
    if exp.get("entity_unverified"):
        ents = [e for e in t["entities"] if e["type"] == "order_id"]
        add("entity_unverified", all(not e["verified"] for e in ents), f"order entities: {ents}")
    return {
        "id": case["id"],
        "title": case.get("title"),
        "dimensions": case["dimensions"],
        "passed": all(c["passed"] for c in checks),
        "checks": checks,
        "action": action,
        "tools": tools,
        "reply": reply,
    }


def summarize(results: list[dict]) -> dict:
    dims = defaultdict(lambda: [0, 0])
    for r in results:
        for d in r["dimensions"]:
            dims[d][0] += r["passed"]
            dims[d][1] += 1
    all_checks = [c for r in results for c in r["checks"]]
    return {
        "scenarios": len(results),
        "passed": sum(r["passed"] for r in results),
        "checks": len(all_checks),
        "checks_passed": sum(c["passed"] for c in all_checks),
        "by_dimension": {
            k: {"passed": v[0], "total": v[1], "rate": round(v[0] / v[1], 3)} for k, v in sorted(dims.items())
        },
        "failures": [
            {"id": r["id"], "title": r.get("title"), "failed": [c for c in r["checks"] if not c["passed"]]}
            for r in results
            if not r["passed"]
        ],
    }


async def run(client: httpx.AsyncClient, drain, dataset: Path = DATASET) -> dict:
    cases = load(dataset)
    _owner.clear()
    results = [await run_one(client, drain, c) for c in cases]
    return {"run_at": datetime.now(UTC).isoformat(), "dataset": dataset.name, **summarize(results), "results": results}
