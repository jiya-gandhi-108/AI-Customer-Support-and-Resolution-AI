"""Decides where an AI execution runs: in-process task, Celery worker, or not at all.

Executions are always started AFTER the request transaction commits, so the graph never reads
uncommitted data and the HTTP response is never delayed by model calls.
"""

import asyncio
import uuid

from app.core.config import get_settings
from app.core.logging import get_logger
from app.services.realtime import after_commit

log = get_logger("ai.dispatch")
_tasks: set[asyncio.Task] = set()


async def _run_inline(org_id: uuid.UUID, conv_id: uuid.UUID, msg_id: uuid.UUID, trigger: str) -> None:
    from app.ai.runtime import run_message

    try:
        await run_message(org_id, conv_id, msg_id, trigger)
    except Exception:  # never let a background failure surface as a request error
        log.exception("inline_ai_failed", conversation_id=str(conv_id))


def _start(org_id: uuid.UUID, conv_id: uuid.UUID, msg_id: uuid.UUID, trigger: str) -> None:
    mode = get_settings().ai_execution_mode
    if mode == "celery":
        from app.worker import process_message

        process_message.delay(str(org_id), str(conv_id), str(msg_id), trigger)
        return
    task = asyncio.get_running_loop().create_task(_run_inline(org_id, conv_id, msg_id, trigger))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def schedule_ai(
    _background, org_id: uuid.UUID, conv_id: uuid.UUID, msg_id: uuid.UUID, trigger: str = "inbound_message"
) -> str:
    mode = get_settings().ai_execution_mode
    if mode == "off":
        return "off"
    if not after_commit(lambda: _start(org_id, conv_id, msg_id, trigger)):
        _start(org_id, conv_id, msg_id, trigger)
    return "queued" if mode == "celery" else "scheduled"


async def drain(max_wait: float = 30) -> None:
    """Wait for in-process executions (tests, graceful shutdown)."""
    while _tasks:
        await asyncio.wait(list(_tasks), timeout=max_wait)


# ----------------------------------------------------------------------------- generic background jobs


async def _guard(coro_fn, *args) -> None:
    try:
        await coro_fn(*args)
    except Exception:
        log.exception("background_job_failed", job=getattr(coro_fn, "__name__", "job"))


def run_after_commit(coro_fn, *args, celery_task: str | None = None) -> None:
    """Run `coro_fn(*args)` after the request commits: in-process task, or the named Celery task in celery mode."""

    def start() -> None:
        if get_settings().ai_execution_mode == "celery" and celery_task:
            from app.worker import celery_app

            celery_app.send_task(celery_task, args=[str(a) for a in args])
            return
        task = asyncio.get_running_loop().create_task(_guard(coro_fn, *args))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)

    if not after_commit(start):
        start()
