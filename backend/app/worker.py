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
    # Periodic jobs are registered as their phases land (SLA sweep: Phase 7, gap aggregation: Phase 6).
    beat_schedule={},
)


@celery_app.task(name="system.ping")
def ping() -> str:
    return "pong"
