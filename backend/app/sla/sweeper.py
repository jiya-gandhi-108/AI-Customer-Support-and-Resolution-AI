"""Run SLA sweeps for every workspace: from Celery beat (worker) or an in-process loop (single process)."""

import asyncio

from sqlalchemy import select

from app.core.logging import get_logger
from app.db.session import get_sessionmaker
from app.models import Organization

log = get_logger("sla.sweeper")


async def sweep_all() -> dict:
    from app.sla.engine import sweep_org

    totals = {"workspaces": 0, "checked": 0, "transitions": 0}
    async with get_sessionmaker()() as db:
        org_ids = list(await db.scalars(select(Organization.id).where(Organization.slug.not_like("archived-%"))))
    for org_id in org_ids:
        try:
            async with get_sessionmaker()() as db:
                org = await db.get(Organization, org_id)
                r = await sweep_org(db, org)
                await db.commit()
            totals["workspaces"] += 1
            totals["checked"] += r["checked"]
            totals["transitions"] += r["transitions"]
        except Exception as exc:  # noqa: BLE001 — one workspace must not stop the others
            log.warning("sla_sweep_failed", organization_id=str(org_id), error=f"{type(exc).__name__}: {exc}")
    return totals


async def loop(interval: int) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            r = await sweep_all()
            if r["transitions"]:
                log.info("sla_sweep", **r)
        except Exception as exc:  # noqa: BLE001
            log.warning("sla_sweep_loop_error", error=str(exc))
