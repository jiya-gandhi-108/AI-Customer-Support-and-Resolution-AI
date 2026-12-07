"""Phase 1 foundation tests: schema shape, tenancy invariants, RBAC, logging redaction, health."""

import httpx
import pytest

import app.models  # noqa: F401
from app.core.logging import redact_text
from app.core.permissions import ALL_PERMISSIONS, SYSTEM_ROLE_PERMISSIONS, has_permission, permissions_for
from app.db.base import Base
from app.models.enums import RoleName

EXPECTED_TABLES = {
    "users",
    "organizations",
    "organization_members",
    "roles",
    "customers",
    "conversations",
    "messages",
    "tickets",
    "ticket_events",
    "internal_notes",
    "orders",
    "products",
    "subscriptions",
    "knowledge_documents",
    "document_chunks",
    "embeddings",
    "agent_executions",
    "agent_traces",
    "tool_calls",
    "approval_requests",
    "automation_rules",
    "automation_executions",
    "integrations",
    "notifications",
    "audit_logs",
    "evaluation_runs",
    "response_quality_scores",
    "supported_languages",
    "sla_policies",
    "sla_events",
    "widget_configurations",
    "widget_sessions",
    "knowledge_gap_records",
    "user_sessions",  # Phase 2: refresh-token sessions
    "commerce_requests",  # Phase 4: refund/return requests
    "knowledge_gap_events",  # Phase 6: one row per observed gap signal
}
# Tables that are global or whose organization link is intentionally optional.
NON_TENANT_TABLES = {"users", "organizations", "user_sessions"}
OPTIONAL_TENANT_TABLES = {"roles", "audit_logs"}  # system roles / platform-level audit events


def test_all_spec_tables_exist():
    assert set(Base.metadata.tables) == EXPECTED_TABLES


@pytest.mark.parametrize("table_name", sorted(EXPECTED_TABLES - NON_TENANT_TABLES))
def test_tenant_owned_tables_are_scoped_to_an_organization(table_name):
    table = Base.metadata.tables[table_name]
    assert "organization_id" in table.c, f"{table_name} must carry organization_id"
    col = table.c.organization_id
    fk_targets = {fk.target_fullname for fk in col.foreign_keys}
    assert fk_targets == {"organizations.id"}
    if table_name not in OPTIONAL_TENANT_TABLES:
        assert col.nullable is False, f"{table_name}.organization_id must be NOT NULL"
    indexed = any(idx.columns.keys()[0] == "organization_id" for idx in table.indexes)
    assert indexed, f"{table_name} needs an index leading with organization_id"


def test_messages_preserve_original_text_and_language_metadata():
    cols = Base.metadata.tables["messages"].c
    for name in ("original_text", "normalized_text", "language", "language_confidence", "is_mixed_language"):
        assert name in cols
    assert cols.original_text.nullable is False


def test_tool_calls_have_tenant_scoped_idempotency():
    uniques = [
        tuple(c.name for c in con.columns)
        for con in Base.metadata.tables["tool_calls"].constraints
        if con.__class__.__name__ == "UniqueConstraint"
    ]
    assert ("organization_id", "idempotency_key") in uniques


def test_role_hierarchy_is_monotonic():
    order = [RoleName.VIEWER, RoleName.SUPPORT_AGENT, RoleName.SUPPORT_MANAGER, RoleName.ADMIN, RoleName.OWNER]
    for lower, higher in zip(order, order[1:], strict=False):
        assert permissions_for(lower) <= permissions_for(higher), f"{lower} must be a subset of {higher}"
    assert permissions_for(RoleName.OWNER) == ALL_PERMISSIONS
    for spec in SYSTEM_ROLE_PERMISSIONS.values():
        assert set(spec["permissions"]) <= ALL_PERMISSIONS


def test_sensitive_permissions():
    assert not has_permission(RoleName.SUPPORT_AGENT, "approvals:decide_financial")
    assert has_permission(RoleName.SUPPORT_MANAGER, "approvals:decide_financial")
    assert not has_permission(RoleName.VIEWER, "conversations:reply")
    assert not has_permission(RoleName.ADMIN, "workspace:delete")
    assert not has_permission(RoleName.SUPPORT_MANAGER, "audit:debug")


def test_log_redaction():
    out = redact_text("mail me at jane.doe@example.com or +91 98765 43210, card 4111 1111 1111 1111")
    assert "jane.doe" not in out and "98765" not in out and "4111" not in out
    assert "ORD-10482" in redact_text("order ORD-10482")


async def test_liveness_endpoint():
    from app.main import app as fastapi_app

    transport = httpx.ASGITransport(app=fastapi_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.get("/api/health/live")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert r.headers.get("x-request-id")


def test_cors_origins_accepts_comma_separated_and_json(monkeypatch):
    from app.core.config import Settings

    monkeypatch.setenv("CORS_ORIGINS", "http://a.test, http://b.test")
    assert Settings().cors_origins == ["http://a.test", "http://b.test"]
    monkeypatch.setenv("CORS_ORIGINS", '["http://c.test"]')
    assert Settings().cors_origins == ["http://c.test"]
