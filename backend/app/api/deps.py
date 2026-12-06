"""Request dependencies: authentication, tenant resolution and permission checks.

Every tenant-scoped route depends on `get_tenant` (or `require(...)`), which is the ONLY source of
`organization_id` for services. Organization IDs from request bodies are never trusted.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import jwt
import structlog
from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import forbidden, not_found, unauthorized
from app.core.permissions import permissions_for
from app.core.security import decode_access_token
from app.db.session import get_db
from app.models import Organization, OrganizationMember, User, UserSession
from app.models.enums import MemberStatus, RoleName

_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class AuthUser:
    user: User
    session_id: uuid.UUID


@dataclass(frozen=True)
class TenantContext:
    user: User
    organization: Organization
    membership: OrganizationMember
    role: RoleName
    permissions: frozenset[str]
    request_id: str | None
    ip: str | None

    @property
    def organization_id(self) -> uuid.UUID:
        return self.organization.id

    @property
    def user_id(self) -> uuid.UUID:
        return self.user.id

    def can(self, permission: str) -> bool:
        return permission in self.permissions

    def ensure(self, permission: str) -> None:
        if not self.can(permission):
            raise forbidden()


async def get_auth_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: AsyncSession = Depends(get_db),
) -> AuthUser:
    if creds is None or creds.scheme.lower() != "bearer":
        raise unauthorized()
    try:
        payload = decode_access_token(creds.credentials)
        user_id, session_id = uuid.UUID(payload["sub"]), uuid.UUID(payload["sid"])
    except (jwt.PyJWTError, ValueError, KeyError):
        raise unauthorized("Invalid or expired token") from None

    session = await db.get(UserSession, session_id)
    if session is None or session.revoked_at is not None or session.expires_at < datetime.now(UTC):
        raise unauthorized("Session has ended")
    user = await db.get(User, user_id)
    if user is None or not user.is_active or session.user_id != user.id:
        raise unauthorized()
    structlog.contextvars.bind_contextvars(user_id=str(user.id))
    return AuthUser(user=user, session_id=session_id)


async def get_tenant(
    request: Request,
    x_workspace_id: str | None = Header(default=None, alias="X-Workspace-Id"),
    auth: AuthUser = Depends(get_auth_user),
    db: AsyncSession = Depends(get_db),
) -> TenantContext:
    if not x_workspace_id:
        raise forbidden("Select a workspace (X-Workspace-Id header)")
    try:
        org_id = uuid.UUID(x_workspace_id)
    except ValueError:
        raise not_found("Workspace") from None

    row = (
        await db.execute(
            select(OrganizationMember, Organization)
            .join(Organization, Organization.id == OrganizationMember.organization_id)
            .where(
                OrganizationMember.organization_id == org_id,
                OrganizationMember.user_id == auth.user.id,
                OrganizationMember.status == MemberStatus.ACTIVE,
            )
        )
    ).first()
    if row is None:
        raise not_found("Workspace")
    membership, org = row
    structlog.contextvars.bind_contextvars(organization_id=str(org.id))
    return TenantContext(
        user=auth.user,
        organization=org,
        membership=membership,
        role=membership.role,
        permissions=permissions_for(membership.role),
        request_id=request.headers.get("X-Request-Id"),
        ip=request.client.host if request.client else None,
    )


def require(*perms: str):
    """Dependency factory: tenant context that holds every listed permission."""

    async def _dep(ctx: TenantContext = Depends(get_tenant)) -> TenantContext:
        for p in perms:
            ctx.ensure(p)
        return ctx

    return _dep
