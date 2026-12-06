"""Workspace-scoped real-time events over Redis pub/sub, delivered to browsers via SSE."""

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from app.core.logging import get_logger
from app.core.ratelimit import get_redis

log = get_logger("realtime")


def channel_for(organization_id: uuid.UUID) -> str:
    return f"rt:org:{organization_id}"


async def publish(organization_id: uuid.UUID, event: str, data: dict[str, Any]) -> None:
    """Best effort: a Redis outage must never fail the write that triggered the event."""
    message = json.dumps({"event": event, "data": data, "ts": datetime.now(UTC).isoformat()}, default=str)
    try:
        await get_redis().publish(channel_for(organization_id), message)
    except Exception as exc:  # noqa: BLE001
        log.warning("realtime_publish_failed", event_name=event, error=type(exc).__name__)
