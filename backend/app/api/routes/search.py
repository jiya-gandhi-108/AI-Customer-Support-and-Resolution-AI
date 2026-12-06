from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import TenantContext, get_tenant
from app.db.session import get_db
from app.models import Customer, Ticket

router = APIRouter(tags=["search"])


class SearchHit(BaseModel):
    kind: str
    id: str
    title: str
    subtitle: str | None
    href: str


@router.get("/search", response_model=list[SearchHit])
async def global_search(
    q: str = Query(min_length=2, max_length=100),
    ctx: TenantContext = Depends(get_tenant),
    db: AsyncSession = Depends(get_db),
):
    like = f"%{q.strip().lstrip('#')}%"
    hits: list[SearchHit] = []
    if ctx.can("tickets:read"):
        conds = [Ticket.subject.ilike(like)]
        if q.strip().lstrip("#").isdigit():
            conds.append(Ticket.number == int(q.strip().lstrip("#")))
        for t in await db.scalars(
            select(Ticket)
            .where(Ticket.organization_id == ctx.organization_id, or_(*conds))
            .order_by(Ticket.created_at.desc())
            .limit(6)
        ):
            hits.append(
                SearchHit(
                    kind="ticket",
                    id=str(t.id),
                    title=f"#{t.number} {t.subject}",
                    subtitle=t.status.value.replace("_", " "),
                    href=f"/tickets/{t.id}",
                )
            )
    if ctx.can("customers:read"):
        for c in await db.scalars(
            select(Customer)
            .where(
                Customer.organization_id == ctx.organization_id,
                or_(Customer.name.ilike(like), Customer.email.ilike(like)),
            )
            .order_by(Customer.name)
            .limit(6)
        ):
            hits.append(
                SearchHit(kind="customer", id=str(c.id), title=c.name, subtitle=c.email, href=f"/customers/{c.id}")
            )
    return hits
