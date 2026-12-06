"""Redis fixed-window rate limiting."""

from fastapi import Request, status
from redis.asyncio import Redis

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.logging import get_logger

log = get_logger("ratelimit")
_redis: Redis | None = None


def get_redis() -> Redis:
    global _redis
    if _redis is None:
        _redis = Redis.from_url(get_settings().redis_url, decode_responses=True)
    return _redis


async def close_redis() -> None:
    global _redis
    if _redis is not None:
        await _redis.aclose()
    _redis = None


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


async def enforce_rate_limit(key: str, limit: int, window_seconds: int) -> None:
    """Raise 429 when `key` exceeds `limit` hits per window. Fails open (logged) if Redis is down."""
    try:
        r = get_redis()
        bucket = f"rl:{key}"
        count = await r.incr(bucket)
        if count == 1:
            await r.expire(bucket, window_seconds)
        if count > limit:
            ttl = await r.ttl(bucket)
            raise AppError(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "rate_limited",
                "Too many requests. Please wait and try again.",
                {"Retry-After": str(max(ttl, 1))},
            )
    except AppError:
        raise
    except Exception as exc:  # noqa: BLE001
        log.warning("rate_limit_unavailable", error=type(exc).__name__)
