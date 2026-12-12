"""Analytics and reporting: support, AI, knowledge and agent metrics, rule-based insights, CSV export, and
evaluation runs that measure intent and entity accuracy on the labelled dataset."""

import csv
import io
import uuid
from datetime import UTC, date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics import service as svc
from app.analytics.insights import insights as build_insights
from app.api.deps import TenantContext, require
from app.core.errors import conflict
from app.core.logging import get_logger
from app.db.session import get_db, get_sessionmaker
from app.models import EvaluationRun
from app.services.audit import record_audit

router = APIRouter(prefix="/analytics", tags=["analytics"])
log = get_logger("analytics")


def _period(ctx: TenantContext, start: date | None, end: date | None) -> svc.Period:
    return svc.make_period(start, end, ctx.organization.timezone)


def _meta(p: svc.Period) -> dict:
    last = p.days[-1]
    return {"start": p.days[0].isoformat(), "end": last.isoformat(), "timezone": str(p.tz), "days": len(p.days)}


@router.get("/overview")
async def overview(
    ctx: TenantContext = Depends(require("analytics:read")),
    db: AsyncSession = Depends(get_db),
    start: date | None = None,
    end: date | None = None,
):
    p = _period(ctx, start, end)
    return {"period": _meta(p), **await svc.overview(db, ctx.organization_id, p)}


@router.get("/insights")
async def insights(
    ctx: TenantContext = Depends(require("analytics:read")),
    db: AsyncSession = Depends(get_db),
    start: date | None = None,
    end: date | None = None,
):
    p = _period(ctx, start, end)
    return {"period": _meta(p), "generated_by": "rules", "items": await build_insights(db, ctx.organization_id, p)}


SECTIONS = {"support": svc.support, "ai": svc.ai, "knowledge": svc.knowledge, "agents": svc.agents}


@router.get("/{section}")
async def section(
    section: Literal["support", "ai", "knowledge", "agents"],
    ctx: TenantContext = Depends(require("analytics:read")),
    db: AsyncSession = Depends(get_db),
    start: date | None = None,
    end: date | None = None,
):
    p = _period(ctx, start, end)
    return {"period": _meta(p), **await SECTIONS[section](db, ctx.organization_id, p)}


def _cell(v) -> str:
    """Spreadsheet-safe value: never lets a cell start a formula."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


@router.get("/{section}/export")
async def export(
    section: Literal["support", "ai", "knowledge", "agents"],
    ctx: TenantContext = Depends(require("analytics:export")),
    db: AsyncSession = Depends(get_db),
    start: date | None = None,
    end: date | None = None,
):
    p = _period(ctx, start, end)
    data = await SECTIONS[section](db, ctx.organization_id, p)
    meta = _meta(p)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["# ResolveAI analytics", section, f"{meta['start']} to {meta['end']}", meta["timezone"]])
    w.writerow(["# kind: measured = from records; evaluation = labelled test set; estimate = derived from prices"])
    if "metrics" in data:
        w.writerow([])
        w.writerow(["metric", "value", "sample_size", "kind", "unit", "previous_period"])
        for k, m in data["metrics"].items():
            w.writerow([_cell(x) for x in (k, m["value"], m["n"], m["kind"], m["unit"], m.get("previous"))])
    tables = {
        "daily": data.get("daily"),
        "agents": data.get("agents"),
        "tools": data.get("tools"),
        "categories": data.get("categories"),
        "cited_articles": data.get("cited_articles"),
        "unanswered": data.get("unanswered"),
    }
    for name, rows in tables.items():
        if not rows:
            continue
        w.writerow([])
        w.writerow([f"# {name}"])
        cols = list(rows[0].keys())
        w.writerow(cols)
        for r in rows:
            w.writerow([_cell(r.get(c)) for c in cols])
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="analytics.exported",
        entity_type="analytics",
        entity_id=section,
        data=meta,
    )
    await db.commit()
    name = f"resolveai-{section}-{meta['start']}-to-{meta['end']}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"},
    )


# ------------------------------------------------------------------ evaluations


@router.get("/evaluations/latest")
async def latest_evaluation(
    ctx: TenantContext = Depends(require("analytics:read")), db: AsyncSession = Depends(get_db)
):
    return {"evaluation": await svc.latest_evaluation(db, ctx.organization_id)}


@router.post("/evaluations", status_code=status.HTTP_202_ACCEPTED)
async def run_evaluation(ctx: TenantContext = Depends(require("quality:manage")), db: AsyncSession = Depends(get_db)):
    """Score the understanding engine on the labelled dataset with the provider this workspace uses."""
    from app.ai.providers.factory import provider_status
    from app.evaluation.understanding import DEFAULT_DATASET
    from app.services.ai_dispatch import run_after_commit

    running = await db.scalar(
        select(EvaluationRun.id).where(
            EvaluationRun.organization_id == ctx.organization_id,
            EvaluationRun.run_type == "understanding",
            EvaluationRun.status == "running",
        )
    )
    if running:
        raise conflict("evaluation_running", "An evaluation is already running.")
    ps = provider_status()
    run = EvaluationRun(
        organization_id=ctx.organization_id,
        name="Understanding evaluation",
        run_type="understanding",
        dataset_version=DEFAULT_DATASET.stem,
        status="running",
        model_config_={"provider": ps["provider"], "model": ps["model"], "requested_by": str(ctx.user_id)},
        started_at=datetime.now(UTC),
    )
    db.add(run)
    await db.flush()
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="evaluation.started",
        entity_type="evaluation_run",
        entity_id=run.id,
        data={"provider": ps["provider"], "dataset": DEFAULT_DATASET.stem},
    )
    run_after_commit(_evaluate, run.id)
    return {"id": str(run.id), "status": "running"}


async def _evaluate(run_id: uuid.UUID) -> None:
    from app.ai.providers.factory import primary_provider
    from app.evaluation.understanding import run

    async with get_sessionmaker()() as db:
        row = await db.get(EvaluationRun, run_id)
        if row is None:
            return
        try:
            report = await run(primary_provider())
            row.case_count = report["cases"]
            row.metrics = report["metrics"]
            row.per_language_metrics = report["per_language_intent_accuracy"]
            row.failures = report["failures"][:200]
            row.model_config_ = {
                **(row.model_config_ or {}),
                "human_reviewed_cases": report["human_reviewed_cases"],
                "provider_errors": report["provider_errors"],
                "total_tokens": report["total_tokens"],
                "recommended_intent_min": report["recommended_intent_min"],
            }
            row.status = "completed"
        except Exception as exc:  # noqa: BLE001 — recorded on the run so the UI can show it
            log.warning("evaluation_failed", error=f"{type(exc).__name__}: {exc}")
            row.status = "failed"
            row.model_config_ = {**(row.model_config_ or {}), "error": f"{type(exc).__name__}"}
        row.finished_at = datetime.now(UTC)
        await db.commit()


@router.get("/evaluations/{run_id}/failures")
async def evaluation_failures(
    run_id: uuid.UUID,
    ctx: TenantContext = Depends(require("analytics:read")),
    db: AsyncSession = Depends(get_db),
    limit: int = Query(50, ge=1, le=200),
):
    row = await db.scalar(
        select(EvaluationRun).where(EvaluationRun.id == run_id, EvaluationRun.organization_id == ctx.organization_id)
    )
    if row is None:
        from app.core.errors import not_found

        raise not_found("Evaluation")
    return {"failures": (row.failures or [])[:limit]}
