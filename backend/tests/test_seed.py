from sqlalchemy import func, select


async def test_demo_seed_meets_spec_and_is_flagged(client):
    from app.db.session import get_sessionmaker
    from app.models import Conversation, Customer, Message, Ticket
    from app.seed import seed

    result = await seed()
    assert result["knowledge_documents"] == 5
    assert 30 <= result["customers"] <= 50 and 50 <= result["tickets"] <= 100 and result["conversations"] >= 30
    async with get_sessionmaker()() as db:
        import uuid

        org_id = uuid.UUID(result["workspace_id"])
        non_demo = await db.scalar(
            select(func.count()).select_from(Ticket).where(Ticket.organization_id == org_id, Ticket.is_demo.is_(False))
        )
        assert non_demo == 0
        langs = set(await db.scalars(select(Message.language).where(Message.organization_id == org_id).distinct()))
        assert {"en", "es", "fr", "de", "pt", "ar", "hi"} <= langs
        modes = set(await db.scalars(select(Conversation.handling_mode).where(Conversation.organization_id == org_id)))
        assert len(modes) == 3
        assert (
            await db.scalar(select(func.count()).select_from(Customer).where(Customer.organization_id == org_id)) == 42
        )

    from app.models import KnowledgeDocument
    from app.models.enums import DocumentStatus

    async with get_sessionmaker()() as db:
        statuses = set(
            await db.scalars(select(KnowledgeDocument.status).where(KnowledgeDocument.organization_id == org_id))
        )
    assert statuses == {DocumentStatus.INDEXED}

    r = await client.post("/api/auth/login", json={"email": result["login"], "password": result["password"]})
    assert r.status_code == 200
    assert any(w["is_demo"] for w in r.json()["workspaces"])
