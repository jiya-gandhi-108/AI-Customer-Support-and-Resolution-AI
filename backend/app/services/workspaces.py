"""Workspace (organization) bootstrap and membership queries."""

import re
import secrets
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import new_public_key
from app.models import (
    Organization,
    OrganizationMember,
    SLAPolicy,
    SupportedLanguage,
    User,
    WidgetConfiguration,
)
from app.models.enums import MemberStatus, RoleName
from app.schemas.auth import WorkspaceSummary

# Initial language catalogue. Adding a language = adding a row here (and to the eval set).
DEFAULT_LANGUAGES: list[dict] = [
    {"code": "en", "name": "English", "native_name": "English", "is_rtl": False},
    {"code": "hi", "name": "Hindi", "native_name": "हिन्दी", "is_rtl": False},
    {"code": "es", "name": "Spanish", "native_name": "Español", "is_rtl": False},
    {"code": "fr", "name": "French", "native_name": "Français", "is_rtl": False},
    {"code": "de", "name": "German", "native_name": "Deutsch", "is_rtl": False},
    {"code": "pt", "name": "Portuguese", "native_name": "Português", "is_rtl": False},
    {"code": "ar", "name": "Arabic", "native_name": "العربية", "is_rtl": True},
]

DEFAULT_SLA_TARGETS = {
    "critical": {"first_response_minutes": 15, "resolution_minutes": 240},
    "high": {"first_response_minutes": 60, "resolution_minutes": 480},
    "normal": {"first_response_minutes": 240, "resolution_minutes": 1440},
    "low": {"first_response_minutes": 480, "resolution_minutes": 2880},
}
# Built in regardless: assignees hear about at-risk tickets; managers hear about critical ones.
DEFAULT_ESCALATION = [
    {"when": "breached", "priority_min": "high", "action": "notify_manager"},
    {"when": "at_risk", "priority_min": "critical", "action": "mark_escalated"},
]
DEFAULT_BUSINESS_HOURS = {d: [["09:00", "18:00"]] for d in ("mon", "tue", "wed", "thu", "fri")}


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60]
    return slug or "workspace"


async def _unique_slug(db: AsyncSession, name: str) -> str:
    base = slugify(name)
    slug = base
    while await db.scalar(select(Organization.id).where(Organization.slug == slug)):
        slug = f"{base}-{secrets.token_hex(3)}"
    return slug


async def create_workspace(
    db: AsyncSession, *, name: str, owner: User, is_demo: bool = False, timezone: str = "UTC"
) -> Organization:
    org = Organization(
        name=name,
        slug=await _unique_slug(db, name),
        public_key=new_public_key(),
        timezone=timezone,
        is_demo=is_demo,
        settings={"quality_thresholds": {"pass": 0.8, "review": 0.6}},
    )
    db.add(org)
    await db.flush()
    db.add(OrganizationMember(organization_id=org.id, user_id=owner.id, role=RoleName.OWNER))
    for lang in DEFAULT_LANGUAGES:
        db.add(SupportedLanguage(organization_id=org.id, is_enabled=True, is_default=lang["code"] == "en", **lang))
    db.add(
        WidgetConfiguration(
            organization_id=org.id,
            title=f"{name} Support",
            supported_languages=[lng["code"] for lng in DEFAULT_LANGUAGES],
        )
    )
    db.add(
        SLAPolicy(
            organization_id=org.id,
            name="Default SLA",
            is_default=True,
            targets=DEFAULT_SLA_TARGETS,
            timezone=timezone,
            business_hours=DEFAULT_BUSINESS_HOURS,
            escalation_policy=DEFAULT_ESCALATION,
        )
    )
    await db.flush()
    return org


async def list_user_workspaces(db: AsyncSession, user_id: uuid.UUID) -> list[WorkspaceSummary]:
    rows = (
        await db.execute(
            select(Organization, OrganizationMember.role)
            .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
            .where(OrganizationMember.user_id == user_id, OrganizationMember.status == MemberStatus.ACTIVE)
            .order_by(Organization.name)
        )
    ).all()
    return [WorkspaceSummary(id=o.id, name=o.name, slug=o.slug, role=r, is_demo=o.is_demo) for o, r in rows]
