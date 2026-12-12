"""Batch serialization helpers (avoid N+1 lookups for agents/customers)."""

import uuid
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Customer, Ticket, User
from app.schemas.support import AgentBrief, CustomerBrief, TicketOut


async def agent_map(db: AsyncSession, ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, AgentBrief]:
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    rows = await db.execute(select(User.id, User.full_name).where(User.id.in_(wanted)))
    return {i: AgentBrief(id=i, full_name=n) for i, n in rows.all()}


async def customer_map(db: AsyncSession, org_id: uuid.UUID, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, CustomerBrief]:
    wanted = set(ids)
    if not wanted:
        return {}
    rows = await db.scalars(select(Customer).where(Customer.organization_id == org_id, Customer.id.in_(wanted)))
    return {c.id: CustomerBrief.model_validate(c) for c in rows}


async def tickets_out(db: AsyncSession, org_id: uuid.UUID, tickets: list[Ticket]) -> list[TicketOut]:
    agents = await agent_map(db, (t.assigned_agent_id for t in tickets))
    customers = await customer_map(db, org_id, (t.customer_id for t in tickets))
    return [
        TicketOut.model_validate(t).model_copy(
            update={"customer": customers.get(t.customer_id), "assigned_agent": agents.get(t.assigned_agent_id)}
        )
        for t in tickets
    ]


def not_test(column):
    """Filter for analytics: rows not tied to a widget test conversation (rows without a conversation count)."""
    from sqlalchemy import or_, select

    from app.models import Conversation

    return or_(column.is_(None), column.not_in(select(Conversation.id).where(Conversation.is_test.is_(True))))
