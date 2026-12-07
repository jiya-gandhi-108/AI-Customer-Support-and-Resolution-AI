"""The signed-in user's notifications in the current workspace (SLA alerts, escalations, automation)."""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import TenantContext, get_tenant
from app.core.errors import not_found
from app.db.session import get_db
from app.models import Notification

router = APIRouter(prefix="/notifications", tags=["notifications"])


class NotificationOut(BaseModel):
    id: uuid.UUID
    type: str
    title: str
    body: str | None
    link: str | None
    data: dict
    read_at: datetime | None
    created_at: datetime


@router.get("")
async def list_notifications(
    ctx: TenantContext = Depends(get_tenant),
    db: AsyncSession = Depends(get_db),
    unread: bool = False,
    limit: int = Query(30, ge=1, le=100),
):
    f = [Notification.organization_id == ctx.organization_id, Notification.user_id == ctx.user_id]
    unread_count = await db.scalar(select(func.count()).where(*f, Notification.read_at.is_(None)))
    if unread:
        f.append(Notification.read_at.is_(None))
    rows = await db.scalars(select(Notification).where(*f).order_by(Notification.created_at.desc()).limit(limit))
    return {
        "unread": unread_count or 0,
        "items": [NotificationOut.model_validate(n, from_attributes=True).model_dump(mode="json") for n in rows],
    }


@router.post("/{notification_id}/read", response_model=NotificationOut)
async def mark_read(
    notification_id: uuid.UUID, ctx: TenantContext = Depends(get_tenant), db: AsyncSession = Depends(get_db)
):
    n = await db.scalar(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.organization_id == ctx.organization_id,
            Notification.user_id == ctx.user_id,
        )
    )
    if n is None:
        raise not_found("Notification")
    n.read_at = n.read_at or datetime.now(UTC)
    return NotificationOut.model_validate(n, from_attributes=True)


@router.post("/read-all")
async def mark_all_read(ctx: TenantContext = Depends(get_tenant), db: AsyncSession = Depends(get_db)):
    r = await db.execute(
        update(Notification)
        .where(
            Notification.organization_id == ctx.organization_id,
            Notification.user_id == ctx.user_id,
            Notification.read_at.is_(None),
        )
        .values(read_at=datetime.now(UTC))
    )
    return {"marked": r.rowcount}
