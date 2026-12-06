"""Workspace-scoped real-time events over Redis pub/sub, delivered to browsers via SSE."""

import contextvars
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from app.core.logging import get_logger
from app.core.ratelimit import get_redis

log = get_logger("realtime")


# Events raised inside a DB transaction are held here and sent only after COMMIT, so a client that
# refetches on an event never reads the pre-commit state.
_pending: contextvars.ContextVar[list[tuple[uuid.UUID, str]] | None] = contextvars.ContextVar(
    "realtime_pending", default=None
)


_after_commit: contextvars.ContextVar[list | None] = contextvars.ContextVar("after_commit", default=None)


def after_commit(callback) -> bool:
    """Register a zero-arg callable to run after the request transaction commits. Returns False outside a request."""
    hooks = _after_commit.get()
    if hooks is None:
        return False
    hooks.append(callback)
    return True


def channel_for(organization_id: uuid.UUID) -> str:
    return f"rt:org:{organization_id}"


def begin_deferred() -> tuple[contextvars.Token, contextvars.Token]:
    return _pending.set([]), _after_commit.set([])


async def flush_deferred(tokens: tuple[contextvars.Token, contextvars.Token], *, send: bool) -> None:
    pending = _pending.get() or []
    hooks = _after_commit.get() or []
    for var, token in zip((_pending, _after_commit), tokens, strict=True):
        try:
            var.reset(token)
        except ValueError:  # exited in a different context; nothing else holds the list
            var.set(None)
    if send:
        for org_id, message in pending:
            await _send(org_id, message)
        for hook in hooks:
            try:
                hook()
            except Exception as exc:  # noqa: BLE001
                log.warning("after_commit_hook_failed", error=type(exc).__name__)


async def _send(organization_id: uuid.UUID, message: str) -> None:
    try:
        await get_redis().publish(channel_for(organization_id), message)
    except Exception as exc:  # noqa: BLE001
        log.warning("realtime_publish_failed", error=type(exc).__name__)


async def publish(organization_id: uuid.UUID, event: str, data: dict[str, Any]) -> None:
    """Best effort: a Redis outage must never fail the write that triggered the event."""
    message = json.dumps({"event": event, "data": data, "ts": datetime.now(UTC).isoformat()}, default=str)
    pending = _pending.get()
    if pending is not None:
        pending.append((organization_id, message))
    else:
        await _send(organization_id, message)
