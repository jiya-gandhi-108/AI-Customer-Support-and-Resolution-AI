"""RBAC permission catalogue and system role definitions.

Permissions are `resource:action` strings checked by deterministic code (never by the LLM).
"""

from app.models.enums import RoleName

ALL_PERMISSIONS: frozenset[str] = frozenset(
    {
        "workspace:read",
        "workspace:manage",
        "workspace:billing",
        "workspace:delete",
        "members:read",
        "members:invite",
        "members:manage",
        "conversations:read",
        "conversations:reply",
        "conversations:assign",
        "conversations:mode",
        "tickets:read",
        "tickets:write",
        "tickets:assign",
        "tickets:bulk",
        "tickets:merge",
        "customers:read",
        "customers:write",
        "knowledge:read",
        "knowledge:write",
        "knowledge:publish",
        "approvals:read",
        "approvals:decide",
        "approvals:decide_financial",
        "tools:execute_read",
        "tools:execute_write",
        "automation:read",
        "automation:manage",
        "sla:read",
        "sla:manage",
        "integrations:read",
        "integrations:manage",
        "widget:manage",
        "analytics:read",
        "analytics:export",
        "quality:read",
        "quality:manage",
        "audit:read",
        "audit:debug",
        "audit:export",
        "settings:manage",
        "languages:manage",
    }
)

_VIEWER = {
    "workspace:read",
    "conversations:read",
    "tickets:read",
    "customers:read",
    "knowledge:read",
    "analytics:read",
    "sla:read",
    "quality:read",
    "automation:read",
    "integrations:read",
    "approvals:read",
}
_AGENT = _VIEWER | {
    "members:read",
    "conversations:reply",
    "conversations:assign",
    "conversations:mode",
    "tickets:write",
    "tickets:assign",
    "customers:write",
    "tools:execute_read",
    "tools:execute_write",
}
_MANAGER = _AGENT | {
    "tickets:bulk",
    "tickets:merge",
    "knowledge:write",
    "knowledge:publish",
    "approvals:decide",
    "approvals:decide_financial",
    "automation:manage",
    "sla:manage",
    "analytics:export",
    "quality:manage",
    "audit:read",
    "members:invite",
}
_ADMIN = ALL_PERMISSIONS - {"workspace:delete", "workspace:billing"}

SYSTEM_ROLE_PERMISSIONS: dict[str, dict] = {
    RoleName.OWNER.value: {
        "description": "Full control, including billing and deletion",
        "permissions": ALL_PERMISSIONS,
    },
    RoleName.ADMIN.value: {"description": "Manage workspace, team, integrations and settings", "permissions": _ADMIN},
    RoleName.SUPPORT_MANAGER.value: {
        "description": "Run the support team: approvals, SLA, automation, knowledge",
        "permissions": _MANAGER,
    },
    RoleName.SUPPORT_AGENT.value: {"description": "Handle conversations and tickets", "permissions": _AGENT},
    RoleName.VIEWER.value: {"description": "Read-only access", "permissions": _VIEWER},
}


def permissions_for(role: RoleName | str) -> frozenset[str]:
    spec = SYSTEM_ROLE_PERMISSIONS.get(RoleName(role).value)
    return frozenset(spec["permissions"]) if spec else frozenset()


def has_permission(role: RoleName | str, permission: str) -> bool:
    return permission in permissions_for(role)
