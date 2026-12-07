"""Knowledge gaps: dashboard, review and publishing workflow.

Draft → edit → approve and publish. Publishing needs `knowledge:publish`, an explicit confirmation, and a draft with
no placeholders left. AI drafts never reach the knowledge base on their own.
"""

import uuid
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.providers import factory
from app.api.deps import TenantContext, require
from app.api.routes.knowledge import _create
from app.core.errors import bad_request, not_found
from app.db.session import get_db
from app.knowledge.gaps import (
    KNOWLEDGE_INTENTS,
    impact,
    recommendation_for,
    template_draft,
    unresolved_placeholders,
)
from app.knowledge.retrieval import hybrid_search, is_relevant
from app.models import AgentExecution, KnowledgeDocument, KnowledgeGapEvent, KnowledgeGapRecord
from app.models.enums import DocumentStatus, DocumentType, GapSignal, GapStatus
from app.schemas.common import Page
from app.services.audit import record_audit

router = APIRouter(prefix="/knowledge/gaps", tags=["knowledge-gaps"])


class GapOut(BaseModel):
    id: uuid.UUID
    topic: str
    status: str
    signals: list[str]
    primary_signal: str
    affected_conversations: int
    sample_questions: list[str]
    suggested_category: str | None
    recommendation: str | None
    avg_retrieval_score: float | None
    first_seen_at: datetime
    last_seen_at: datetime
    has_draft: bool
    published_at: datetime | None
    published_document_id: uuid.UUID | None
    evidence: dict


class GapDetail(GapOut):
    draft_title: str | None
    draft_content: str | None
    draft_origin: str | None
    draft_placeholders: list[str]
    recent_events: list[dict]
    impact: dict | None
    events_by_language: dict[str, int]


def _out(g: KnowledgeGapRecord) -> GapOut:
    return GapOut(
        id=g.id,
        topic=g.topic,
        status=g.status.value,
        signals=list(g.signals or []),
        primary_signal=g.primary_signal.value,
        affected_conversations=g.affected_conversations,
        sample_questions=list(g.sample_questions or [])[:5],
        suggested_category=g.suggested_category,
        recommendation=g.recommendation,
        avg_retrieval_score=g.avg_retrieval_score,
        first_seen_at=g.first_seen_at,
        last_seen_at=g.last_seen_at,
        has_draft=bool(g.draft_content),
        published_at=g.published_at,
        published_document_id=g.draft_document_id,
        evidence=g.evidence or {},
    )


async def _gap(db: AsyncSession, ctx: TenantContext, gap_id: uuid.UUID, lock: bool = False) -> KnowledgeGapRecord:
    q = select(KnowledgeGapRecord).where(
        KnowledgeGapRecord.id == gap_id, KnowledgeGapRecord.organization_id == ctx.organization_id
    )
    g = await db.scalar(q.with_for_update() if lock else q)
    if g is None:
        raise not_found("Knowledge gap")
    return g


@router.get("", response_model=Page[GapOut])
async def list_gaps(
    ctx: TenantContext = Depends(require("knowledge:read")),
    db: AsyncSession = Depends(get_db),
    status: GapStatus | None = None,
    signal: GapSignal | None = None,
    active: bool = True,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    f = [KnowledgeGapRecord.organization_id == ctx.organization_id]
    if status:
        f.append(KnowledgeGapRecord.status == status)
    elif active:
        f.append(KnowledgeGapRecord.status.in_([GapStatus.OPEN, GapStatus.DRAFTING, GapStatus.IN_REVIEW]))
    if signal:
        f.append(KnowledgeGapRecord.signals.contains([signal.value]))
    total = await db.scalar(select(func.count()).select_from(KnowledgeGapRecord).where(*f))
    rows = await db.scalars(
        select(KnowledgeGapRecord)
        .where(*f)
        .order_by(KnowledgeGapRecord.affected_conversations.desc(), KnowledgeGapRecord.last_seen_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return Page(items=[_out(g) for g in rows], total=total or 0, page=page, page_size=page_size)


@router.get("/summary")
async def gaps_summary(
    ctx: TenantContext = Depends(require("knowledge:read")),
    db: AsyncSession = Depends(get_db),
    days: int = Query(30, ge=1, le=365),
):
    since = datetime.now(UTC) - timedelta(days=days)
    org = ctx.organization_id
    events = (
        await db.scalars(
            select(KnowledgeGapEvent).where(
                KnowledgeGapEvent.organization_id == org, KnowledgeGapEvent.created_at >= since
            )
        )
    ).all()
    active = (
        await db.scalars(
            select(KnowledgeGapRecord)
            .where(
                KnowledgeGapRecord.organization_id == org,
                KnowledgeGapRecord.status.in_([GapStatus.OPEN, GapStatus.DRAFTING, GapStatus.IN_REVIEW]),
            )
            .order_by(KnowledgeGapRecord.affected_conversations.desc(), KnowledgeGapRecord.last_seen_at.desc())
        )
    ).all()
    categories_present = set(
        await db.scalars(
            select(func.lower(KnowledgeDocument.category)).where(
                KnowledgeDocument.organization_id == org,
                KnowledgeDocument.is_active.is_(True),
                KnowledgeDocument.status == DocumentStatus.INDEXED,
                KnowledgeDocument.category.is_not(None),
            )
        )
    )
    missing: dict[str, dict] = {}
    for g in active:
        c = (g.suggested_category or "").lower()
        if c and c not in categories_present and g.primary_signal == GapSignal.NO_RETRIEVAL:
            m = missing.setdefault(c, {"category": c, "gaps": 0, "conversations": 0})
            m["gaps"] += 1
            m["conversations"] += g.affected_conversations

    unanswered = Counter()
    for e in events:
        if e.signal in (GapSignal.NO_RETRIEVAL, GapSignal.LOW_CONFIDENCE):
            unanswered[e.question.strip().rstrip("?").lower()] += 1
    knowledge_gaps = [g for g in active if g.primary_signal != GapSignal.ESCALATED_TOPIC]
    faq_additions = [
        {
            "gap_id": str(g.id),
            "topic": g.topic,
            "question": g.sample_questions[0],
            "conversations": g.affected_conversations,
        }
        for g in knowledge_gaps
        if g.sample_questions
        and len(g.sample_questions[0].split()) <= 15
        and g.primary_signal != GapSignal.CONTRADICTORY_DOCS
    ][:6]
    articles = [
        {
            "gap_id": str(g.id),
            "topic": g.topic,
            "recommendation": g.recommendation,
            "conversations": g.affected_conversations,
        }
        for g in knowledge_gaps
        if g.affected_conversations >= 3
        or len(g.sample_questions or []) >= 3
        or g.primary_signal == GapSignal.CONTRADICTORY_DOCS
    ][:6]
    return {
        "days": days,
        "open_gaps": len(active),
        "affected_conversations": len({str(e.conversation_id) for e in events if e.conversation_id}),
        "signals": {s.value: sum(1 for e in events if e.signal == s) for s in GapSignal},
        "top_gaps": [_out(g).model_dump(mode="json") for g in active[:8]],
        "unanswered_questions": [{"question": q, "count": n} for q, n in unanswered.most_common(8)],
        "missing_categories": sorted(missing.values(), key=lambda m: -m["conversations"]),
        "recommended_faqs": faq_additions,
        "suggested_articles": articles,
        "coverage": await _coverage(db, org, since),
    }


async def _coverage(db: AsyncSession, org: uuid.UUID, since: datetime) -> dict:
    """Share of knowledge questions the AI found a relevant source for, per day. Computed from executions."""
    rows = (
        await db.execute(
            select(AgentExecution.started_at, AgentExecution.summary).where(
                AgentExecution.organization_id == org, AgentExecution.started_at >= since
            )
        )
    ).all()
    per_day: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for started, s in rows:
        s = s or {}
        r = s.get("retrieval") or {}
        intents = s.get("intents") or []
        if r.get("no_relevant_results") is None or not intents or intents[0]["label"] not in KNOWLEDGE_INTENTS:
            continue
        if (s.get("plan") or {}).get("action") in ("safe_reply", "acknowledge", "clarify"):
            continue
        d = started.date().isoformat()
        per_day[d][1] += 1
        per_day[d][0] += 0 if r["no_relevant_results"] else 1
    answered = sum(v[0] for v in per_day.values())
    total = sum(v[1] for v in per_day.values())
    return {
        "answered": answered,
        "total": total,
        "rate": round(answered / total, 3) if total else None,
        "daily": [
            {"date": d, "answered": a, "total": t, "rate": round(a / t, 3)} for d, (a, t) in sorted(per_day.items())
        ],
    }


@router.get("/{gap_id}", response_model=GapDetail)
async def get_gap(
    gap_id: uuid.UUID, ctx: TenantContext = Depends(require("knowledge:read")), db: AsyncSession = Depends(get_db)
):
    g = await _gap(db, ctx, gap_id)
    events = (
        await db.scalars(
            select(KnowledgeGapEvent)
            .where(KnowledgeGapEvent.gap_id == g.id)
            .order_by(KnowledgeGapEvent.created_at.desc())
            .limit(15)
        )
    ).all()
    langs = (
        await db.execute(
            select(KnowledgeGapEvent.language, func.count())
            .where(KnowledgeGapEvent.gap_id == g.id)
            .group_by(KnowledgeGapEvent.language)
        )
    ).all()
    return GapDetail(
        **_out(g).model_dump(),
        draft_title=g.draft_title,
        draft_content=g.draft_content,
        draft_origin=g.draft_origin,
        draft_placeholders=unresolved_placeholders(g.draft_content or ""),
        recent_events=[
            {
                "signal": e.signal.value,
                "question": e.question,
                "language": e.language,
                "conversation_id": str(e.conversation_id) if e.conversation_id else None,
                "retrieval_score": e.retrieval_score,
                "created_at": e.created_at.isoformat(),
            }
            for e in events
        ],
        impact=await impact(db, g),
        events_by_language={(lang or "unknown"): n for lang, n in langs},
    )


class GapStatusIn(BaseModel):
    status: Literal["open", "dismissed"]
    note: str | None = Field(default=None, max_length=500)


@router.patch("/{gap_id}", response_model=GapOut)
async def update_gap(
    gap_id: uuid.UUID,
    body: GapStatusIn,
    ctx: TenantContext = Depends(require("knowledge:write")),
    db: AsyncSession = Depends(get_db),
):
    g = await _gap(db, ctx, gap_id, lock=True)
    prev = g.status.value
    g.status = GapStatus(body.status)
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action=f"knowledge.gap.{body.status}",
        entity_type="knowledge_gap",
        entity_id=g.id,
        data={"from": prev, "note": body.note},
    )
    return _out(g)


class GenerateIn(BaseModel):
    use_ai: bool = True


@router.post("/{gap_id}/draft", response_model=GapDetail)
async def generate_draft(
    gap_id: uuid.UUID,
    body: GenerateIn,
    ctx: TenantContext = Depends(require("knowledge:write")),
    db: AsyncSession = Depends(get_db),
):
    """Draft an article from the real customer questions. Facts are left as placeholders for a person to fill."""
    g = await _gap(db, ctx, gap_id, lock=True)
    origin, title, content = "template", *template_draft(g)
    if body.use_ai:
        lang = ctx.organization.default_language or "en"
        text, meta = await factory.draft_article(g.topic, list(g.sample_questions or []), lang)
        if text:
            origin, content = "llm", text
    g.draft_title, g.draft_content, g.draft_origin = title, content, origin
    g.draft_updated_by_id = ctx.user_id
    g.status = GapStatus.IN_REVIEW
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="knowledge.gap.draft_generated",
        entity_type="knowledge_gap",
        entity_id=g.id,
        data={"origin": origin},
    )
    await db.flush()
    return await get_gap(gap_id, ctx, db)


class DraftIn(BaseModel):
    title: str = Field(min_length=3, max_length=300)
    content: str = Field(min_length=10, max_length=50_000)
    category: str | None = Field(default=None, max_length=120)


@router.put("/{gap_id}/draft", response_model=GapDetail)
async def save_draft(
    gap_id: uuid.UUID,
    body: DraftIn,
    ctx: TenantContext = Depends(require("knowledge:write")),
    db: AsyncSession = Depends(get_db),
):
    g = await _gap(db, ctx, gap_id, lock=True)
    if g.status == GapStatus.RESOLVED:
        raise bad_request("already_published", "This gap was already resolved by a published article")
    g.draft_title, g.draft_content = body.title.strip(), body.content
    g.draft_origin = g.draft_origin if g.draft_origin and g.draft_origin != "human" else "human"
    if body.category is not None:
        g.suggested_category = body.category or None
    g.draft_updated_by_id = ctx.user_id
    g.status = GapStatus.IN_REVIEW
    await db.flush()
    return await get_gap(gap_id, ctx, db)


class PublishIn(BaseModel):
    confirm_accurate: bool = Field(description="The approver confirms the content is accurate company policy")


@router.post("/{gap_id}/publish", response_model=GapDetail)
async def publish_draft(
    gap_id: uuid.UUID,
    body: PublishIn,
    ctx: TenantContext = Depends(require("knowledge:publish")),
    db: AsyncSession = Depends(get_db),
):
    g = await _gap(db, ctx, gap_id, lock=True)
    if not g.draft_content:
        raise bad_request("no_draft", "Write or generate a draft first")
    if not body.confirm_accurate:
        raise bad_request("confirmation_required", "Confirm the content is accurate before publishing")
    left = unresolved_placeholders(g.draft_content)
    if left:
        raise bad_request("placeholders_left", f"Replace {len(left)} placeholder(s) with real policy first")
    is_faq = "Q:" in g.draft_content and "A:" in g.draft_content
    doc = await _create(
        db,
        ctx,
        title=g.draft_title or g.topic,
        dtype=DocumentType.FAQ if is_faq else DocumentType.MARKDOWN,
        category=g.suggested_category,
        language=ctx.organization.default_language or "en",
        tags=["from-knowledge-gap"],
        content_text=g.draft_content,
    )
    now = datetime.now(UTC)
    doc.source_gap_id, doc.approved_by_id, doc.published_at = g.id, ctx.user_id, now
    since = now - timedelta(days=14)
    g.unresolved_before = await db.scalar(
        select(func.count()).where(KnowledgeGapEvent.gap_id == g.id, KnowledgeGapEvent.created_at >= since)
    )
    g.unresolved_after = 0
    g.status, g.resolved_at, g.published_at, g.draft_document_id = GapStatus.RESOLVED, now, now, doc.id
    g.recommendation = recommendation_for(g)
    await record_audit(
        db,
        organization_id=ctx.organization_id,
        actor_type="user",
        actor_user_id=ctx.user_id,
        action="knowledge.gap.published",
        entity_type="knowledge_gap",
        entity_id=g.id,
        data={"document_id": str(doc.id), "origin": g.draft_origin, "confirmed_accurate": True},
    )
    await db.flush()
    return await get_gap(gap_id, ctx, db)


@router.post("/{gap_id}/recheck")
async def recheck_gap(
    gap_id: uuid.UUID, ctx: TenantContext = Depends(require("knowledge:read")), db: AsyncSession = Depends(get_db)
):
    """Would the knowledge base answer these questions now? Runs the AI's retrieval over the sample questions."""
    g = await _gap(db, ctx, gap_id)
    results = []
    for q in (g.sample_questions or [])[:5]:
        hits = [h for h in await hybrid_search(db, ctx.organization_id, q, k=3) if is_relevant(h)]
        results.append(
            {
                "question": q,
                "covered": bool(hits),
                "best": {"title": hits[0].document_title, "score": round(hits[0].score, 3)} if hits else None,
            }
        )
    covered = sum(r["covered"] for r in results)
    return {"covered": covered, "total": len(results), "results": results}
