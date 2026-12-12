"""AI response quality: stored evaluations, human labels for calibration, and aggregate views.

Everything here is computed from stored evaluations. Empty workspaces get empty results, never sample numbers.
"""

import uuid
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.evaluation import DIMENSION_LABELS, DIMENSIONS, calibration
from app.api.deps import TenantContext, require
from app.core.errors import not_found
from app.db.session import get_db
from app.models import AgentExecution, Conversation, Customer, ResponseQualityScore
from app.models.enums import QualityOutcome
from app.schemas.common import Page
from app.services.audit import record_audit
from app.services.serialize import not_test

router = APIRouter(prefix="/quality", tags=["quality"])


class ScoreOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    execution_id: uuid.UUID | None
    message_id: uuid.UUID | None
    conversation_id: uuid.UUID | None
    customer_name: str | None = None
    draft_text: str
    overall_score: float
    outcome: str
    dimensions: dict
    deterministic_checks: list[dict]
    failed_checks: list[str]
    suggestions: list[str]
    thresholds: dict
    evaluator_model: str | None
    sent: bool
    human_label: str | None
    human_reviewer_id: uuid.UUID | None


def _out(r: ResponseQualityScore, customer_name: str | None = None) -> ScoreOut:
    return ScoreOut(
        id=r.id,
        created_at=r.created_at,
        execution_id=r.execution_id,
        message_id=r.message_id,
        conversation_id=r.conversation_id,
        customer_name=customer_name,
        draft_text=r.draft_text,
        overall_score=r.overall_score,
        outcome=r.outcome.value,
        dimensions=r.dimensions or {},
        deterministic_checks=r.deterministic_checks or [],
        failed_checks=r.failed_checks or [],
        suggestions=r.suggestions or [],
        thresholds=r.thresholds or {},
        evaluator_model=r.evaluator_model,
        sent=r.message_id is not None,
        human_label=r.human_label,
        human_reviewer_id=r.human_reviewer_id,
    )


@router.get("/scores", response_model=Page[ScoreOut])
async def list_scores(
    ctx: TenantContext = Depends(require("quality:read")),
    db: AsyncSession = Depends(get_db),
    outcome: QualityOutcome | None = None,
    conversation_id: uuid.UUID | None = None,
    labelled: bool | None = None,
    failed_check: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
):
    f = [ResponseQualityScore.organization_id == ctx.organization_id]
    if outcome:
        f.append(ResponseQualityScore.outcome == outcome)
    if conversation_id:
        f.append(ResponseQualityScore.conversation_id == conversation_id)
    if labelled is not None:
        f.append(
            ResponseQualityScore.human_label.is_not(None) if labelled else ResponseQualityScore.human_label.is_(None)
        )
    if failed_check:
        f.append(ResponseQualityScore.failed_checks.contains([failed_check]))
    total = await db.scalar(select(func.count()).select_from(ResponseQualityScore).where(*f))
    rows = (
        await db.execute(
            select(ResponseQualityScore, Customer.name)
            .outerjoin(Conversation, Conversation.id == ResponseQualityScore.conversation_id)
            .outerjoin(Customer, Customer.id == Conversation.customer_id)
            .where(*f)
            .order_by(ResponseQualityScore.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    return Page(items=[_out(r, n) for r, n in rows], total=total or 0, page=page, page_size=page_size)


@router.get("/scores/{score_id}", response_model=ScoreOut)
async def get_score(
    score_id: uuid.UUID, ctx: TenantContext = Depends(require("quality:read")), db: AsyncSession = Depends(get_db)
):
    row = await _get(db, ctx, score_id)
    return _out(row)


class LabelIn(BaseModel):
    label: QualityOutcome
    note: str | None = Field(default=None, max_length=1000)


@router.post("/scores/{score_id}/label", response_model=ScoreOut)
async def label_score(
    score_id: uuid.UUID,
    body: LabelIn,
    ctx: TenantContext = Depends(require("quality:manage")),
    db: AsyncSession = Depends(get_db),
):
    """A person's verdict on what the outcome *should* have been. Used to calibrate the evaluator."""
    row = await _get(db, ctx, score_id)
    previous = row.human_label
    row.human_label = body.label.value
    row.human_reviewer_id = ctx.user_id
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="quality.labelled",
        entity_type="response_quality_score",
        entity_id=row.id,
        data={"label": body.label.value, "previous": previous, "evaluator": row.outcome.value, "note": body.note},
    )
    return _out(row)


@router.get("/summary")
async def summary(
    ctx: TenantContext = Depends(require("quality:read")),
    db: AsyncSession = Depends(get_db),
    days: int = Query(30, ge=1, le=365),
):
    since = datetime.now(UTC) - timedelta(days=days)
    rows = (
        await db.scalars(
            select(ResponseQualityScore).where(
                ResponseQualityScore.organization_id == ctx.organization_id,
                ResponseQualityScore.created_at >= since,
                not_test(ResponseQualityScore.conversation_id),
            )
        )
    ).all()
    n = len(rows)
    outcomes = Counter(r.outcome.value for r in rows)
    dim_sum: dict[str, float] = defaultdict(float)
    dim_n: dict[str, int] = defaultdict(int)
    failed = Counter()
    daily: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        for d in DIMENSIONS:
            v = (r.dimensions or {}).get(d, {}).get("score")
            if v is not None:
                dim_sum[d] += v
                dim_n[d] += 1
        failed.update(r.failed_checks or [])
        daily[r.created_at.date().isoformat()].append(r.overall_score)
    ex_ids = [r.execution_id for r in rows if r.execution_id]
    reply_lang: dict = {}
    if ex_ids:
        for eid, summ in (
            await db.execute(select(AgentExecution.id, AgentExecution.summary).where(AgentExecution.id.in_(ex_ids)))
        ).all():
            reply_lang[eid] = ((summ or {}).get("reply") or {}).get("language") or (summ or {}).get("language")
    by_lang: dict[str, list] = defaultdict(list)
    for r in rows:
        by_lang[reply_lang.get(r.execution_id) or "unknown"].append(r)
    return {
        "days": days,
        "evaluated": n,
        "by_language": [
            {
                "language": lang,
                "evaluated": len(rs),
                "average": round(sum(x.overall_score for x in rs) / len(rs), 3),
                "pass_rate": round(sum(1 for x in rs if x.outcome == QualityOutcome.PASS) / len(rs), 3),
                "language_mismatch": sum(
                    1 for x in rs if not ((x.dimensions or {}).get("language_consistency") or {}).get("passed", True)
                ),
            }
            for lang, rs in sorted(by_lang.items(), key=lambda kv: -len(kv[1]))
        ],
        "average_score": round(sum(r.overall_score for r in rows) / n, 3) if n else None,
        "outcomes": {o.value: outcomes.get(o.value, 0) for o in QualityOutcome},
        "sent": sum(1 for r in rows if r.message_id is not None),
        "dimensions": [
            {
                "key": d,
                "label": DIMENSION_LABELS[d],
                "average": round(dim_sum[d] / dim_n[d], 3) if dim_n[d] else None,
            }
            for d in DIMENSIONS
        ],
        "top_failed_checks": [{"check": c, "count": k} for c, k in failed.most_common(6)],
        "daily": [{"date": d, "average": round(sum(v) / len(v), 3), "count": len(v)} for d, v in sorted(daily.items())],
        "labelled": sum(1 for r in rows if r.human_label),
    }


@router.get("/calibration")
async def get_calibration(ctx: TenantContext = Depends(require("quality:read")), db: AsyncSession = Depends(get_db)):
    rows = (
        await db.execute(
            select(
                ResponseQualityScore.outcome, ResponseQualityScore.human_label, ResponseQualityScore.overall_score
            ).where(
                ResponseQualityScore.organization_id == ctx.organization_id,
                ResponseQualityScore.human_label.is_not(None),
                not_test(ResponseQualityScore.conversation_id),
            )
        )
    ).all()
    return calibration([(o.value, h, s) for o, h, s in rows])


async def _get(db: AsyncSession, ctx: TenantContext, score_id: uuid.UUID) -> ResponseQualityScore:
    row = await db.scalar(
        select(ResponseQualityScore).where(
            ResponseQualityScore.id == score_id, ResponseQualityScore.organization_id == ctx.organization_id
        )
    )
    if row is None:
        raise not_found("Quality score")
    return row
