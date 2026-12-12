import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Cookie, Depends, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthUser, get_auth_user
from app.core.config import get_settings
from app.core.errors import AppError, bad_request, conflict, unauthorized
from app.core.ratelimit import client_ip, enforce_rate_limit
from app.core.security import (
    create_access_token,
    hash_password,
    hash_token,
    new_opaque_token,
    verify_password_or_dummy,
)
from app.db.session import get_db
from app.models import OrganizationMember, User, UserSession
from app.models.enums import MemberStatus
from app.schemas.auth import AcceptInviteIn, LoginIn, MeOut, RegisterIn, TokenOut, UserOut
from app.services.audit import record_audit
from app.services.workspaces import create_workspace, list_user_workspaces

router = APIRouter(prefix="/auth", tags=["auth"])

REFRESH_COOKIE = "ra_refresh"
COOKIE_PATH = "/api/auth"


def _set_refresh_cookie(response: Response, token: str) -> None:
    s = get_settings()
    response.set_cookie(
        REFRESH_COOKIE,
        token,
        max_age=s.refresh_token_ttl_days * 86400,
        httponly=True,
        secure=s.is_production,
        samesite="lax",
        path=COOKIE_PATH,
    )


async def _start_session(
    db: AsyncSession, user: User, request: Request, response: Response, family_id: uuid.UUID | None = None
) -> tuple[TokenOut, UserSession]:
    s = get_settings()
    refresh = new_opaque_token()
    session = UserSession(
        user_id=user.id,
        family_id=family_id or uuid.uuid4(),
        refresh_token_hash=hash_token(refresh),
        expires_at=datetime.now(UTC) + timedelta(days=s.refresh_token_ttl_days),
        user_agent=(request.headers.get("user-agent") or "")[:500],
        ip_address=client_ip(request),
    )
    db.add(session)
    await db.flush()
    access, ttl = create_access_token(user.id, session.id)
    _set_refresh_cookie(response, refresh)
    out = TokenOut(
        access_token=access,
        expires_in=ttl,
        user=UserOut.model_validate(user),
        workspaces=await list_user_workspaces(db, user.id),
    )
    return out, session


@router.post("/register", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
async def register(body: RegisterIn, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    await enforce_rate_limit(f"register:{client_ip(request)}", limit=10, window_seconds=3600)
    email = body.email.lower()
    if await db.scalar(select(User.id).where(func.lower(User.email) == email)):
        raise conflict("email_taken", "An account with this email already exists")
    user = User(email=email, full_name=body.full_name.strip(), password_hash=hash_password(body.password))
    db.add(user)
    await db.flush()
    org = await create_workspace(db, name=body.workspace_name.strip(), owner=user)
    await record_audit(
        db,
        organization_id=org.id,
        actor_type="user",
        actor_user_id=user.id,
        action="workspace.created",
        entity_type="organization",
        entity_id=org.id,
        ip_address=client_ip(request),
    )
    user.last_login_at = datetime.now(UTC)
    return (await _start_session(db, user, request, response))[0]


@router.post("/login", response_model=TokenOut)
async def login(body: LoginIn, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    email = body.email.lower()
    await enforce_rate_limit(f"login:ip:{client_ip(request)}", limit=30, window_seconds=300)
    await enforce_rate_limit(f"login:email:{email}", limit=10, window_seconds=300)
    user = await db.scalar(select(User).where(func.lower(User.email) == email))
    ok = verify_password_or_dummy(body.password, user.password_hash if user else None)
    if not ok or user is None or not user.is_active:
        raise AppError(status.HTTP_401_UNAUTHORIZED, "invalid_credentials", "Incorrect email or password")
    user.last_login_at = datetime.now(UTC)
    return (await _start_session(db, user, request, response))[0]


@router.post("/refresh", response_model=TokenOut)
async def refresh(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    ra_refresh: str | None = Cookie(default=None),
):
    if not ra_refresh:
        raise unauthorized("No session")
    await enforce_rate_limit(f"refresh:{client_ip(request)}", limit=120, window_seconds=300)
    session = await db.scalar(select(UserSession).where(UserSession.refresh_token_hash == hash_token(ra_refresh)))
    now = datetime.now(UTC)
    if session is None:
        raise unauthorized("Session not found")
    if session.revoked_at is not None:
        # A rotated token was replayed: assume theft and end the whole session family.
        await db.execute(
            update(UserSession)
            .where(UserSession.family_id == session.family_id, UserSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        await db.commit()
        response.delete_cookie(REFRESH_COOKIE, path=COOKIE_PATH)
        raise unauthorized("Session reuse detected; please sign in again")
    if session.expires_at < now:
        raise unauthorized("Session expired")
    user = await db.get(User, session.user_id)
    if user is None or not user.is_active:
        raise unauthorized()
    session.revoked_at = now
    out, new_session = await _start_session(db, user, request, response, family_id=session.family_id)
    session.replaced_by_id = new_session.id
    return out


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response, db: AsyncSession = Depends(get_db), ra_refresh: str | None = Cookie(default=None)):
    if ra_refresh:
        await db.execute(
            update(UserSession)
            .where(UserSession.refresh_token_hash == hash_token(ra_refresh), UserSession.revoked_at.is_(None))
            .values(revoked_at=datetime.now(UTC))
        )
    response.delete_cookie(REFRESH_COOKIE, path=COOKIE_PATH)


@router.get("/me", response_model=MeOut)
async def me(auth: AuthUser = Depends(get_auth_user), db: AsyncSession = Depends(get_db)):
    return MeOut(user=UserOut.model_validate(auth.user), workspaces=await list_user_workspaces(db, auth.user.id))


class ProfileIn(BaseModel):
    full_name: str = Field(min_length=1, max_length=120)


@router.patch("/me", response_model=MeOut)
async def update_me(body: ProfileIn, auth: AuthUser = Depends(get_auth_user), db: AsyncSession = Depends(get_db)):
    """Users edit their own display name (shown to teammates, and by first name to customers)."""
    name = " ".join(body.full_name.split())
    if not name:
        raise bad_request("invalid_name", "Enter your name")
    old = auth.user.full_name
    auth.user.full_name = name
    for ws in await list_user_workspaces(db, auth.user.id):
        await record_audit(
            db,
            organization_id=uuid.UUID(str(ws.id)),
            actor_type="user",
            actor_user_id=auth.user.id,
            action="user.profile_updated",
            entity_type="user",
            entity_id=auth.user.id,
            data={"full_name": {"from": old, "to": name}},
        )
    await db.commit()
    return MeOut(user=UserOut.model_validate(auth.user), workspaces=await list_user_workspaces(db, auth.user.id))


@router.get("/invites/{token}")
async def invite_info(token: str, db: AsyncSession = Depends(get_db)):
    from app.models import Organization

    member = await db.scalar(
        select(OrganizationMember).where(OrganizationMember.invite_token_hash == hash_token(token))
    )
    if (
        member is None
        or member.status != MemberStatus.INVITED
        or (member.invite_expires_at and member.invite_expires_at < datetime.now(UTC))
    ):
        raise bad_request("invalid_invite", "This invitation is invalid or has expired")
    org = await db.get(Organization, member.organization_id)
    has_account = bool(await db.scalar(select(User.id).where(func.lower(User.email) == member.invited_email)))
    return {"workspace_name": org.name, "email": member.invited_email, "role": member.role, "has_account": has_account}


@router.post("/invites/accept", response_model=TokenOut)
async def accept_invite(body: AcceptInviteIn, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    await enforce_rate_limit(f"invite:{client_ip(request)}", limit=20, window_seconds=3600)
    member = await db.scalar(
        select(OrganizationMember)
        .where(OrganizationMember.invite_token_hash == hash_token(body.token))
        .with_for_update()
    )
    now = datetime.now(UTC)
    if (
        member is None
        or member.status != MemberStatus.INVITED
        or (member.invite_expires_at and member.invite_expires_at < now)
    ):
        raise bad_request("invalid_invite", "This invitation is invalid or has expired")

    user = await db.scalar(select(User).where(func.lower(User.email) == member.invited_email))
    if user is None:
        if not body.password or not body.full_name:
            raise bad_request("account_required", "Full name and password are required to create your account")
        user = User(
            email=member.invited_email, full_name=body.full_name.strip(), password_hash=hash_password(body.password)
        )
        db.add(user)
        await db.flush()
    elif not body.password or not verify_password_or_dummy(body.password, user.password_hash):
        # Existing account: prove ownership with the account password.
        raise AppError(status.HTTP_401_UNAUTHORIZED, "invalid_credentials", "Enter your existing account password")

    if await db.scalar(
        select(OrganizationMember.id).where(
            OrganizationMember.organization_id == member.organization_id, OrganizationMember.user_id == user.id
        )
    ):
        raise conflict("already_member", "You are already a member of this workspace")
    member.user_id = user.id
    member.status = MemberStatus.ACTIVE
    member.invite_token_hash = None
    await record_audit(
        db,
        organization_id=member.organization_id,
        actor_type="user",
        actor_user_id=user.id,
        action="member.joined",
        entity_type="organization_member",
        entity_id=member.id,
        data={"role": member.role.value},
        ip_address=client_ip(request),
    )
    user.last_login_at = now
    return (await _start_session(db, user, request, response))[0]
