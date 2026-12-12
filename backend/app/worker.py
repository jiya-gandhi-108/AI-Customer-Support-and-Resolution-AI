"""Celery application for background work (ingestion, SLA sweeps, automation, gap detection, evals)."""

from celery import Celery

from app.core.config import get_settings

settings = get_settings()

celery_app = Celery("resolveai", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    timezone="UTC",
    enable_utc=True,
    beat_schedule={
        "sla-sweep": {"task": "sla.sweep_all", "schedule": float(settings.sla_sweep_interval_seconds or 60)}
    },
)


@celery_app.task(name="system.ping")
def ping() -> str:
    return "pong"


@celery_app.task(name="ai.process_message", bind=True, max_retries=2, default_retry_delay=5)
def process_message(
    self, organization_id: str, conversation_id: str, message_id: str, trigger: str = "inbound_message"
):
    """Run the resolution graph for one customer message (worker process)."""
    import asyncio
    import uuid

    from app.ai.runtime import run_message
    from app.core.ratelimit import close_redis
    from app.db.session import dispose_engine

    async def _run():
        try:
            execution_id = await run_message(
                uuid.UUID(organization_id), uuid.UUID(conversation_id), uuid.UUID(message_id), trigger
            )
            return str(execution_id) if execution_id else None
        finally:
            # Each task gets its own event loop; drop pooled connections bound to it.
            await dispose_engine()
            await close_redis()

    return asyncio.run(_run())


@celery_app.task(name="knowledge.ingest_document")
def ingest_document_task(document_id: str):
    import asyncio
    import uuid

    from app.core.ratelimit import close_redis
    from app.db.session import dispose_engine
    from app.knowledge.ingest import ingest_document

    async def _run():
        try:
            await ingest_document(uuid.UUID(document_id))
        finally:
            await dispose_engine()
            await close_redis()

    asyncio.run(_run())


@celery_app.task(name="sla.sweep_all")
def sla_sweep_all():
    import asyncio

    from app.core.ratelimit import close_redis
    from app.db.session import dispose_engine
    from app.sla.sweeper import sweep_all

    async def _run():
        try:
            return await sweep_all()
        finally:
            await dispose_engine()
            await close_redis()

    return asyncio.run(_run())


@celery_app.task(name="email.deliver", bind=True, max_retries=3, default_retry_delay=30)
def email_deliver(self, org_id: str, message_id: str):
    import asyncio
    import uuid

    from app.core.ratelimit import close_redis
    from app.db.session import dispose_engine
    from app.integrations.email_delivery import deliver

    async def _run():
        try:
            return await deliver(uuid.UUID(org_id), uuid.UUID(message_id))
        finally:
            await dispose_engine()
            await close_redis()

    return asyncio.run(_run())
