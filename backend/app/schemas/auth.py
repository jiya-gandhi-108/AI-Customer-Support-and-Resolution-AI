import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.models.enums import MemberStatus, RoleName
from app.schemas.common import ORM


def _password_rules(v: str) -> str:
    if len(v) < 10:
        raise ValueError("Password must be at least 10 characters")
    if v.isdigit() or v.isalpha():
        raise ValueError("Password must mix letters with numbers or symbols")
    return v


class RegisterIn(BaseModel):
    full_name: str = Field(min_length=1, max_length=200)
    email: EmailStr
    password: str = Field(max_length=200)
    workspace_name: str = Field(min_length=2, max_length=200)

    _pw = field_validator("password")(_password_rules)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=200)


class AcceptInviteIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    full_name: str | None = Field(default=None, max_length=200)
    password: str | None = Field(default=None, max_length=200)

    @field_validator("password")
    @classmethod
    def _pw(cls, v: str | None) -> str | None:
        return _password_rules(v) if v is not None else v


class UserOut(ORM):
    id: uuid.UUID
    email: str
    full_name: str
    avatar_url: str | None = None


class WorkspaceSummary(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    role: RoleName
    is_demo: bool


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut
    workspaces: list[WorkspaceSummary]


class MeOut(BaseModel):
    user: UserOut
    workspaces: list[WorkspaceSummary]


class InviteIn(BaseModel):
    email: EmailStr
    role: RoleName


class InviteOut(BaseModel):
    member_id: uuid.UUID
    email: str
    role: RoleName
    invite_url: str
    expires_at: datetime


class MemberOut(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID | None
    full_name: str | None
    email: str
    role: RoleName
    status: MemberStatus
    created_at: datetime
    last_login_at: datetime | None = None
    open_tickets: int = 0
    open_conversations: int = 0


class MemberUpdateIn(BaseModel):
    role: RoleName | None = None
    status: MemberStatus | None = None
