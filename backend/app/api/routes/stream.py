"""Server-sent events for the dashboard. Auth is resolved with a short-lived DB session so a long-lived
stream never pins a database connection."""

import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Header, Request
from fastapi.responses import StreamingResponse
from fastapi.security.utils import get_authorization_scheme_param
from redis.asyncio import Redis

from app.api.deps import get_auth_user, get_tenant
from app.core.config import get_settings
from app.core.errors import unauthorized
from app.db.session import get_sessionmaker
from app.services.realtime import channel_for

router = APIRouter(tags=["realtime"])
HEARTBEAT_SECONDS = 15


@router.get("/stream")
async def stream(
    request: Request,
    authorization: str | None = Header(default=None),
    x_workspace_id: str | None = Header(default=None, alias="X-Workspace-Id"),
):
    scheme, token = get_authorization_scheme_param(authorization)
    if scheme.lower() != "bearer" or not token:
        raise unauthorized()
    from fastapi.security import HTTPAuthorizationCredentials

    async with get_sessionmaker()() as db:
        auth = await get_auth_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token), db)
        ctx = await get_tenant(request, x_workspace_id, auth, db)
        ctx.ensure("conversations:read")
        org_id = ctx.organization_id

    async def events() -> AsyncIterator[bytes]:
        redis = Redis.from_url(get_settings().redis_url, decode_responses=True)
        pubsub = redis.pubsub()
        await pubsub.subscribe(channel_for(org_id))
        try:
            yield b": connected\n\n"
            while True:
                if await request.is_disconnected():
                    break
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=HEARTBEAT_SECONDS)
                if msg is None:
                    yield b": ping\n\n"
                    continue
                payload = json.loads(msg["data"])
                yield f"event: {payload['event']}\ndata: {json.dumps(payload['data'])}\n\n".encode()
        except asyncio.CancelledError:
            pass
        finally:
            await pubsub.unsubscribe()
            await pubsub.aclose()
            await redis.aclose()

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
