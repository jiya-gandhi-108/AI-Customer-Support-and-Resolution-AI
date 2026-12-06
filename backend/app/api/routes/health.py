from fastapi import APIRouter, Depends, Response, status
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_db

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
async def live() -> dict:
    """Process is up. Used by container liveness probes."""
    return {"status": "ok"}


@router.get("/ready")
async def ready(response: Response, db: AsyncSession = Depends(get_db)) -> dict:
    """Dependencies reachable: PostgreSQL (with pgvector), Redis, migrations applied."""
    checks: dict[str, dict] = {}

    try:
        await db.execute(text("SELECT 1"))
        checks["database"] = {"ok": True}
        ext = await db.scalar(text("SELECT extversion FROM pg_extension WHERE extname = 'vector'"))
        checks["pgvector"] = {"ok": ext is not None, "version": ext}
        rev = await db.scalar(text("SELECT version_num FROM alembic_version LIMIT 1"))
        checks["migrations"] = {"ok": rev is not None, "revision": rev}
    except Exception as exc:  # noqa: BLE001
        checks.setdefault("database", {"ok": False, "error": type(exc).__name__})

    redis = Redis.from_url(get_settings().redis_url)
    try:
        checks["redis"] = {"ok": bool(await redis.ping())}
    except Exception as exc:  # noqa: BLE001
        checks["redis"] = {"ok": False, "error": type(exc).__name__}
    finally:
        await redis.aclose()

    healthy = all(c.get("ok") for c in checks.values())
    if not healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ok" if healthy else "degraded", "checks": checks}
