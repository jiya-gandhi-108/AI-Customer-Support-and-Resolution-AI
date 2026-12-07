import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthUser, TenantContext, get_auth_user, get_tenant, require
from app.core.config import get_settings
from app.core.errors import bad_request, conflict, forbidden, not_found
from app.core.security import hash_token, new_opaque_token
from app.db.session import get_db
from app.models import Conversation, OrganizationMember, SupportedLanguage, Ticket, User
from app.models.enums import ConversationStatus, MemberStatus, RoleName, TicketStatus
from app.schemas.auth import InviteIn, InviteOut, MemberOut, MemberUpdateIn, WorkspaceSummary
from app.services.audit import record_audit
from app.services.workspaces import create_workspace, list_user_workspaces

OFFLINE_DETECTED = {"en", "hi", "es", "fr", "de", "pt", "ar"}  # what the rule-based detector recognises

router = APIRouter(tags=["workspace"])

ROLE_RANK = {
    RoleName.VIEWER: 0,
    RoleName.SUPPORT_AGENT: 1,
    RoleName.SUPPORT_MANAGER: 2,
    RoleName.ADMIN: 3,
    RoleName.OWNER: 4,
}
INVITE_TTL = timedelta(days=7)


class WorkspaceCreateIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)


class WorkspaceOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    public_key: str
    timezone: str
    default_language: str
    default_handling_mode: Literal["ai", "human", "copilot"]
    is_demo: bool
    role: RoleName
    permissions: list[str]


class WorkspaceUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    timezone: str | None = Field(default=None, max_length=64)
    default_language: str | None = Field(default=None, max_length=10)
    default_handling_mode: Literal["ai", "human", "copilot"] | None = None


class LanguageOut(BaseModel):
    code: str
    name: str
    native_name: str
    is_rtl: bool
    is_enabled: bool
    is_default: bool
    offline_detection: bool = True  # False: only detected when an AI model is configured


class LanguageAddIn(BaseModel):
    code: str = Field(pattern=r"^[a-z]{2,3}(-[A-Z]{2})?$", description="BCP-47, e.g. it, ja, pt-BR")
    name: str = Field(min_length=2, max_length=60)
    native_name: str = Field(min_length=1, max_length=60)
    is_rtl: bool = False


class LanguagesUpdateIn(BaseModel):
    enabled: list[str] = Field(min_length=1)
    default: str


def _workspace_out(ctx: TenantContext) -> WorkspaceOut:
    o = ctx.organization
    return WorkspaceOut(
        id=o.id,
        name=o.name,
        slug=o.slug,
        public_key=o.public_key,
        timezone=o.timezone,
        default_language=o.default_language,
        default_handling_mode=o.default_handling_mode,
        is_demo=o.is_demo,
        role=ctx.role,
        permissions=sorted(ctx.permissions),
    )


@router.get("/workspaces", response_model=list[WorkspaceSummary])
async def my_workspaces(auth: AuthUser = Depends(get_auth_user), db: AsyncSession = Depends(get_db)):
    return await list_user_workspaces(db, auth.user.id)


@router.post("/workspaces", response_model=WorkspaceSummary, status_code=status.HTTP_201_CREATED)
async def create_new_workspace(
    body: WorkspaceCreateIn, auth: AuthUser = Depends(get_auth_user), db: AsyncSession = Depends(get_db)
):
    org = await create_workspace(db, name=body.name.strip(), owner=auth.user)
    await record_audit(
        db,
        organization_id=org.id,
        actor_type="user",
        actor_user_id=auth.user.id,
        action="workspace.created",
        entity_type="organization",
        entity_id=org.id,
    )
    return WorkspaceSummary(id=org.id, name=org.name, slug=org.slug, role=RoleName.OWNER, is_demo=False)


@router.get("/workspace", response_model=WorkspaceOut)
async def current_workspace(ctx: TenantContext = Depends(get_tenant)):
    return _workspace_out(ctx)


@router.patch("/workspace", response_model=WorkspaceOut)
async def update_workspace(
    body: WorkspaceUpdateIn,
    ctx: TenantContext = Depends(require("workspace:manage")),
    db: AsyncSession = Depends(get_db),
):
    changes = body.model_dump(exclude_none=True)
    if "timezone" in changes:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(changes["timezone"])
        except (ZoneInfoNotFoundError, ValueError):
            raise bad_request("invalid_timezone", "Unknown time zone") from None
    org = ctx.organization
    for k, v in changes.items():
        setattr(org, k, v)
    await record_audit(
        db,
        organization_id=org.id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="workspace.updated",
        entity_type="organization",
        entity_id=org.id,
        data=changes,
    )
    return _workspace_out(ctx)


@router.get("/workspace/languages", response_model=list[LanguageOut])
async def list_languages(ctx: TenantContext = Depends(get_tenant), db: AsyncSession = Depends(get_db)):
    rows = await db.scalars(
        select(SupportedLanguage)
        .where(SupportedLanguage.organization_id == ctx.organization_id)
        .order_by(SupportedLanguage.name)
    )
    return [_lang_out(r) for r in rows]


def _lang_out(r: SupportedLanguage) -> LanguageOut:
    out = LanguageOut.model_validate(r, from_attributes=True)
    out.offline_detection = r.code.split("-")[0] in OFFLINE_DETECTED
    return out


@router.post("/workspace/languages", response_model=LanguageOut, status_code=status.HTTP_201_CREATED)
async def add_language(
    body: LanguageAddIn,
    ctx: TenantContext = Depends(require("languages:manage")),
    db: AsyncSession = Depends(get_db),
):
    """Add a language beyond the initial seven. It starts disabled; enable it like any other."""
    exists = await db.scalar(
        select(SupportedLanguage).where(
            SupportedLanguage.organization_id == ctx.organization_id, SupportedLanguage.code == body.code
        )
    )
    if exists:
        raise conflict("language_exists", f"{body.code} is already configured")
    row = SupportedLanguage(
        organization_id=ctx.organization_id,
        code=body.code,
        name=body.name.strip(),
        native_name=body.native_name.strip(),
        is_rtl=body.is_rtl,
        is_enabled=False,
        is_default=False,
    )
    db.add(row)
    await db.flush()
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="languages.added",
        data=body.model_dump(),
    )
    return _lang_out(row)


@router.put("/workspace/languages", response_model=list[LanguageOut])
async def update_languages(
    body: LanguagesUpdateIn,
    ctx: TenantContext = Depends(require("languages:manage")),
    db: AsyncSession = Depends(get_db),
):
    rows = list(
        await db.scalars(select(SupportedLanguage).where(SupportedLanguage.organization_id == ctx.organization_id))
    )
    known = {r.code for r in rows}
    enabled = set(body.enabled)
    if not enabled <= known:
        raise bad_request("unknown_language", f"Unknown language codes: {sorted(enabled - known)}")
    if body.default not in enabled:
        raise bad_request("default_not_enabled", "The default language must be enabled")
    for r in rows:
        r.is_enabled = r.code in enabled
        r.is_default = r.code == body.default
    ctx.organization.default_language = body.default
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="languages.updated",
        data={"enabled": sorted(enabled), "default": body.default},
    )
    return [_lang_out(r) for r in sorted(rows, key=lambda r: r.name)]


# ---------------------------------------------------------------- team


@router.get("/team/members", response_model=list[MemberOut])
async def list_members(ctx: TenantContext = Depends(require("members:read")), db: AsyncSession = Depends(get_db)):
    open_tickets = (
        select(Ticket.assigned_agent_id, func.count().label("n"))
        .where(
            Ticket.organization_id == ctx.organization_id,
            Ticket.status.notin_([TicketStatus.RESOLVED, TicketStatus.CLOSED]),
        )
        .group_by(Ticket.assigned_agent_id)
        .subquery()
    )
    open_convs = (
        select(Conversation.assigned_agent_id, func.count().label("n"))
        .where(
            Conversation.organization_id == ctx.organization_id,
            Conversation.status.notin_([ConversationStatus.RESOLVED, ConversationStatus.ARCHIVED]),
        )
        .group_by(Conversation.assigned_agent_id)
        .subquery()
    )
    rows = (
        await db.execute(
            select(OrganizationMember, User, open_tickets.c.n, open_convs.c.n)
            .outerjoin(User, User.id == OrganizationMember.user_id)
            .outerjoin(open_tickets, open_tickets.c.assigned_agent_id == OrganizationMember.user_id)
            .outerjoin(open_convs, open_convs.c.assigned_agent_id == OrganizationMember.user_id)
            .where(OrganizationMember.organization_id == ctx.organization_id)
            .order_by(OrganizationMember.created_at)
        )
    ).all()
    return [
        MemberOut(
            id=m.id,
            user_id=m.user_id,
            full_name=u.full_name if u else None,
            email=u.email if u else (m.invited_email or ""),
            role=m.role,
            status=m.status,
            created_at=m.created_at,
            last_login_at=u.last_login_at if u else None,
            open_tickets=t or 0,
            open_conversations=c or 0,
        )
        for m, u, t, c in rows
    ]


def _check_can_grant(ctx: TenantContext, role: RoleName) -> None:
    if role == RoleName.OWNER and ctx.role != RoleName.OWNER:
        raise forbidden("Only owners can grant the owner role")
    if ROLE_RANK[role] > ROLE_RANK[ctx.role]:
        raise forbidden("You cannot grant a role above your own")


@router.post("/team/invites", response_model=InviteOut, status_code=status.HTTP_201_CREATED)
async def invite_member(
    body: InviteIn, ctx: TenantContext = Depends(require("members:invite")), db: AsyncSession = Depends(get_db)
):
    _check_can_grant(ctx, body.role)
    email = body.email.lower()
    existing = await db.scalar(
        select(OrganizationMember)
        .outerjoin(User, User.id == OrganizationMember.user_id)
        .where(
            OrganizationMember.organization_id == ctx.organization_id,
            (func.lower(User.email) == email) | (OrganizationMember.invited_email == email),
        )
    )
    if existing and existing.status == MemberStatus.ACTIVE:
        raise conflict("already_member", "This person is already a member")
    token = new_opaque_token()
    expires = datetime.now(UTC) + INVITE_TTL
    if existing:  # re-invite: rotate token
        member = existing
        member.role, member.invite_token_hash, member.invite_expires_at = body.role, hash_token(token), expires
        member.status = MemberStatus.INVITED
    else:
        member = OrganizationMember(
            organization_id=ctx.organization_id,
            role=body.role,
            status=MemberStatus.INVITED,
            invited_email=email,
            invite_token_hash=hash_token(token),
            invited_by_id=ctx.user_id,
            invite_expires_at=expires,
        )
        db.add(member)
    await db.flush()
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="member.invited",
        entity_type="organization_member",
        entity_id=member.id,
        data={"email": email, "role": body.role.value},
    )
    base = get_settings().app_base_url.rstrip("/")
    # Email delivery arrives with the email integration (Phase 8); until then the link is returned to the inviter.
    return InviteOut(
        member_id=member.id, email=email, role=body.role, invite_url=f"{base}/invite/{token}", expires_at=expires
    )


async def _get_member(db: AsyncSession, ctx: TenantContext, member_id: uuid.UUID) -> OrganizationMember:
    m = await db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.id == member_id, OrganizationMember.organization_id == ctx.organization_id
        )
    )
    if m is None:
        raise not_found("Member")
    return m


async def _owner_count(db: AsyncSession, org_id: uuid.UUID) -> int:
    return (
        await db.scalar(
            select(func.count())
            .select_from(OrganizationMember)
            .where(
                OrganizationMember.organization_id == org_id,
                OrganizationMember.role == RoleName.OWNER,
                OrganizationMember.status == MemberStatus.ACTIVE,
            )
        )
        or 0
    )


@router.patch("/team/members/{member_id}", response_model=dict)
async def update_member(
    member_id: uuid.UUID,
    body: MemberUpdateIn,
    ctx: TenantContext = Depends(require("members:manage")),
    db: AsyncSession = Depends(get_db),
):
    m = await _get_member(db, ctx, member_id)
    if m.user_id == ctx.user_id:
        raise forbidden("You cannot change your own role or status")
    if ROLE_RANK[m.role] > ROLE_RANK[ctx.role]:
        raise forbidden("You cannot modify a member above your role")
    changes: dict = {}
    if body.role and body.role != m.role:
        _check_can_grant(ctx, body.role)
        if m.role == RoleName.OWNER and await _owner_count(db, ctx.organization_id) <= 1:
            raise conflict("last_owner", "A workspace must keep at least one owner")
        changes["role"] = {"from": m.role.value, "to": body.role.value}
        m.role = body.role
    if body.status and body.status != m.status:
        if body.status == MemberStatus.INVITED:
            raise bad_request("invalid_status", "Use the invite endpoint to re-invite")
        if (
            m.role == RoleName.OWNER
            and body.status != MemberStatus.ACTIVE
            and await _owner_count(db, ctx.organization_id) <= 1
        ):
            raise conflict("last_owner", "A workspace must keep at least one owner")
        changes["status"] = {"from": m.status.value, "to": body.status.value}
        m.status = body.status
    if changes:
        await record_audit(
            db,
            organization_id=ctx.organization_id,
            actor_type="user",
            actor_user_id=ctx.user_id,
            action="member.updated",
            entity_type="organization_member",
            entity_id=m.id,
            data=changes,
        )
    return {"id": str(m.id), "role": m.role, "status": m.status}


@router.delete("/team/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(
    member_id: uuid.UUID, ctx: TenantContext = Depends(require("members:manage")), db: AsyncSession = Depends(get_db)
):
    m = await _get_member(db, ctx, member_id)
    if m.user_id == ctx.user_id:
        raise forbidden("You cannot remove yourself")
    if ROLE_RANK[m.role] > ROLE_RANK[ctx.role]:
        raise forbidden("You cannot remove a member above your role")
    if m.role == RoleName.OWNER and await _owner_count(db, ctx.organization_id) <= 1:
        raise conflict("last_owner", "A workspace must keep at least one owner")
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="member.removed",
        entity_type="organization_member",
        entity_id=m.id,
        data={"email": m.invited_email, "user_id": str(m.user_id) if m.user_id else None},
    )
    await db.delete(m)
