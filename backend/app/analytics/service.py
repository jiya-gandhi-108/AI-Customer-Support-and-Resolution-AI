"""Analytics computed from recorded events and rows. Nothing here is sampled, simulated or estimated unless the
metric is explicitly marked `kind="estimate"` (AI cost).

Conventions:
- A period is [start, end) in the workspace's time zone; daily buckets use that zone.
- Widget test chats (`conversations.is_test`) never count.
- Each metric is {"value", "n", "kind", "unit"} plus "previous" (the same-length period before) where it makes sense,
  so the UI can say "no data" instead of showing a misleading zero.
"""

from __future__ import annotations

import statistics
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AgentExecution,
    ApprovalRequest,
    Conversation,
    EvaluationRun,
    KnowledgeDocument,
    KnowledgeGapEvent,
    KnowledgeGapRecord,
    Message,
    OrganizationMember,
    ResponseQualityScore,
    Ticket,
    TicketEvent,
    ToolCall,
    User,
)
from app.models.enums import (
    ApprovalStatus,
    ConversationStatus,
    MessageSender,
    TicketStatus,
    ToolCallStatus,
)

OPEN_TICKET = (
    TicketStatus.NEW,
    TicketStatus.OPEN,
    TicketStatus.IN_PROGRESS,
    TicketStatus.WAITING_FOR_CUSTOMER,
    TicketStatus.WAITING_FOR_INTERNAL,
    TicketStatus.ESCALATED,
)
KNOWLEDGE_INTENTS = {
    "product_inquiry", "general_inquiry", "billing", "technical_issue", "login_issue", "feature_request", "return",
    "exchange", "refund", "delayed_delivery", "damaged_product", "incorrect_product", "subscription_cancellation",
    "account_access", "order_tracking", "missing_delivery", "payment_issue",
}  # fmt: skip
MAX_DAYS = 366


@dataclass(frozen=True)
class Period:
    start: datetime
    end: datetime
    tz: ZoneInfo

    @property
    def days(self) -> list[date]:
        d0 = self.start.astimezone(self.tz).date()
        n = max(1, round((self.end - self.start).total_seconds() / 86400))
        return [d0 + timedelta(days=i) for i in range(n)]

    def previous(self) -> Period:
        span = self.end - self.start
        return Period(self.start - span, self.start, self.tz)

    def day(self, ts: datetime) -> str:
        return ts.astimezone(self.tz).date().isoformat()


def make_period(start: date | None, end: date | None, tz_name: str | None) -> Period:
    """Inclusive calendar dates in the workspace zone → [start 00:00, end+1 00:00). Defaults to the last 30 days."""
    try:
        tz = ZoneInfo(tz_name or "UTC")
    except Exception:  # noqa: BLE001 — an invalid stored zone falls back to UTC rather than failing analytics
        tz = ZoneInfo("UTC")
    today = datetime.now(tz).date()
    end = min(end or today, today)
    start = start or end - timedelta(days=29)
    if start > end:
        start, end = end, start
    if (end - start).days + 1 > MAX_DAYS:
        start = end - timedelta(days=MAX_DAYS - 1)
    s = datetime.combine(start, time.min, tz).astimezone(UTC)
    e = datetime.combine(end + timedelta(days=1), time.min, tz).astimezone(UTC)
    return Period(s, e, tz)


_NO_PREVIOUS = object()


def metric(value, n: int | None = None, kind: str = "measured", unit: str = "count", previous=_NO_PREVIOUS) -> dict:
    """kind: measured (from records) · evaluation (labelled test set) · estimate (e.g. AI cost from token prices)."""
    out = {"value": value, "n": n, "kind": kind, "unit": unit}
    if previous is not _NO_PREVIOUS:
        out["previous"] = previous
    return out


def ratio(a: float, b: float) -> float | None:
    return round(a / b, 4) if b else None


def mins(delta: timedelta) -> float:
    return max(0.0, delta.total_seconds() / 60)


def median(xs: list[float]) -> float | None:
    return round(statistics.median(xs), 1) if xs else None


def mean(xs: list[float]) -> float | None:
    return round(sum(xs) / len(xs), 1) if xs else None


def pct(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    k = min(len(s) - 1, max(0, round(q * (len(s) - 1))))
    return round(s[k], 1)


def _not_test_conv(col):
    return or_(col.is_(None), col.not_in(select(Conversation.id).where(Conversation.is_test.is_(True))))


def _tickets(org: uuid.UUID):
    return [Ticket.organization_id == org, Ticket.merged_into_id.is_(None), _not_test_conv(Ticket.conversation_id)]


def _convs(org: uuid.UUID):
    return [Conversation.organization_id == org, Conversation.is_test.is_(False)]


def _in(col, p: Period):
    return and_(col >= p.start, col < p.end)


# ---------------------------------------------------------------------------------------------------- support


async def _support_core(db: AsyncSession, org: uuid.UUID, p: Period) -> dict:
    created = await db.scalar(select(func.count()).select_from(Ticket).where(*_tickets(org), _in(Ticket.created_at, p)))
    resolved_rows = (
        await db.execute(
            select(Ticket.created_at, Ticket.resolved_at, Ticket.resolution_due_at).where(
                *_tickets(org), _in(Ticket.resolved_at, p)
            )
        )
    ).all()
    fr_rows = (
        await db.execute(
            select(Ticket.created_at, Ticket.first_response_at, Ticket.first_response_due_at).where(
                *_tickets(org), _in(Ticket.created_at, p), Ticket.first_response_at.is_not(None)
            )
        )
    ).all()
    escalated = await db.scalar(
        select(func.count(func.distinct(TicketEvent.ticket_id))).where(
            TicketEvent.organization_id == org,
            TicketEvent.to_value == TicketStatus.ESCALATED.value,
            _in(TicketEvent.created_at, p),
            TicketEvent.ticket_id.in_(select(Ticket.id).where(*_tickets(org))),
        )
    )
    csat = (
        (await db.execute(select(Conversation.csat_score).where(*_convs(org), _in(Conversation.csat_submitted_at, p))))
        .scalars()
        .all()
    )
    res_minutes = [mins(r - c) for c, r, _ in resolved_rows]
    fr_minutes = [mins(f - c) for c, f, _ in fr_rows]
    sla_decided = [(r, d) for _, r, d in resolved_rows if d is not None]
    fr_decided = [(f, d) for _, f, d in fr_rows if d is not None]
    return {
        "tickets_created": created or 0,
        "tickets_resolved": len(resolved_rows),
        "escalated": escalated or 0,
        "first_response": {"mean": mean(fr_minutes), "median": median(fr_minutes), "n": len(fr_minutes)},
        "resolution": {"mean": mean(res_minutes), "median": median(res_minutes), "n": len(res_minutes)},
        "csat": {
            "mean": round(sum(csat) / len(csat), 2) if csat else None,
            "satisfied": ratio(sum(1 for s in csat if s >= 4), len(csat)),
            "n": len(csat),
        },
        "sla_resolution": {"rate": ratio(sum(r <= d for r, d in sla_decided), len(sla_decided)), "n": len(sla_decided)},
        "sla_first_response": {
            "rate": ratio(sum(f <= d for f, d in fr_decided), len(fr_decided)),
            "n": len(fr_decided),
        },
    }


async def support(db: AsyncSession, org: uuid.UUID, p: Period) -> dict:
    cur, prev = await _support_core(db, org, p), await _support_core(db, org, p.previous())
    open_now = await db.scalar(
        select(func.count()).select_from(Ticket).where(*_tickets(org), Ticket.status.in_(OPEN_TICKET))
    )
    # Daily series and backlog at the end of each day.
    tickets = (
        await db.execute(
            select(
                Ticket.created_at,
                Ticket.resolved_at,
                Ticket.first_response_at,
                Ticket.resolution_due_at,
                Ticket.category,
                Ticket.priority,
            ).where(*_tickets(org), Ticket.created_at < p.end)
        )
    ).all()
    days = [d.isoformat() for d in p.days]
    created_d, resolved_d = Counter(), Counter()
    fr_d, res_d, sla_d = defaultdict(list), defaultdict(list), defaultdict(lambda: [0, 0])
    categories, priorities = Counter(), Counter()
    for c, r, f, due, cat, prio in tickets:
        if c >= p.start:
            created_d[p.day(c)] += 1
            categories[cat or "uncategorized"] += 1
            priorities[prio.value] += 1
            if f:
                fr_d[p.day(c)].append(mins(f - c))
        if r and p.start <= r < p.end:
            resolved_d[p.day(r)] += 1
            res_d[p.day(r)].append(mins(r - c))
            if due:
                sla_d[p.day(r)][0] += r <= due
                sla_d[p.day(r)][1] += 1
    backlog = []
    for d in p.days:
        cutoff = datetime.combine(d + timedelta(days=1), time.min, p.tz)
        backlog.append(sum(1 for c, r, *_ in tickets if c < cutoff and (r is None or r >= cutoff)))
    csat_rows = (
        await db.execute(
            select(Conversation.csat_submitted_at, Conversation.csat_score).where(
                *_convs(org), _in(Conversation.csat_submitted_at, p)
            )
        )
    ).all()
    csat_d = defaultdict(list)
    for ts, score in csat_rows:
        csat_d[p.day(ts)].append(score)
    daily = [
        {
            "date": d,
            "created": created_d[d],
            "resolved": resolved_d[d],
            "backlog": backlog[i],
            "first_response_median_min": median(fr_d[d]),
            "resolution_median_min": median(res_d[d]),
            "csat": round(sum(csat_d[d]) / len(csat_d[d]), 2) if csat_d[d] else None,
            "csat_n": len(csat_d[d]),
            "sla_rate": ratio(*sla_d[d]) if sla_d[d][1] else None,
            "sla_n": sla_d[d][1],
        }
        for i, d in enumerate(days)
    ]
    return {
        "metrics": {
            "tickets_created": metric(cur["tickets_created"], previous=prev["tickets_created"]),
            "tickets_resolved": metric(cur["tickets_resolved"], previous=prev["tickets_resolved"]),
            "open_tickets": metric(open_now or 0, unit="count"),
            "escalated": metric(cur["escalated"], previous=prev["escalated"]),
            "backlog": metric(backlog[-1] if backlog else 0),
            "first_response_minutes": metric(
                cur["first_response"]["mean"],
                cur["first_response"]["n"],
                unit="minutes",
                previous=prev["first_response"]["mean"],
            ),
            "first_response_median_minutes": metric(
                cur["first_response"]["median"], cur["first_response"]["n"], unit="minutes"
            ),
            "resolution_minutes": metric(
                cur["resolution"]["mean"], cur["resolution"]["n"], unit="minutes", previous=prev["resolution"]["mean"]
            ),
            "resolution_median_minutes": metric(cur["resolution"]["median"], cur["resolution"]["n"], unit="minutes"),
            "csat": metric(cur["csat"]["mean"], cur["csat"]["n"], unit="score_5", previous=prev["csat"]["mean"]),
            "csat_satisfied": metric(cur["csat"]["satisfied"], cur["csat"]["n"], unit="ratio"),
            "sla_compliance": metric(
                cur["sla_resolution"]["rate"],
                cur["sla_resolution"]["n"],
                unit="ratio",
                previous=prev["sla_resolution"]["rate"],
            ),
            "sla_first_response": metric(
                cur["sla_first_response"]["rate"], cur["sla_first_response"]["n"], unit="ratio"
            ),
        },
        "daily": daily,
        "categories": [{"key": k, "count": v} for k, v in categories.most_common()],
        "priorities": [{"key": k, "count": priorities.get(k, 0)} for k in ("urgent", "high", "normal", "low")],
    }


# ---------------------------------------------------------------------------------------------------- AI


async def _conversation_resolution(db: AsyncSession, org: uuid.UUID, p: Period) -> dict:
    """Conversations resolved in the period, split by who answered: AI only, or with an agent."""
    rows = (
        await db.execute(
            select(Conversation.id, Conversation.resolved_at).where(
                *_convs(org), Conversation.status == ConversationStatus.RESOLVED, _in(Conversation.resolved_at, p)
            )
        )
    ).all()
    ids = [r[0] for r in rows]
    senders: dict[uuid.UUID, set] = defaultdict(set)
    if ids:
        for cid, st in (
            await db.execute(
                select(Message.conversation_id, Message.sender_type)
                .where(Message.conversation_id.in_(ids))
                .group_by(Message.conversation_id, Message.sender_type)
            )
        ).all():
            senders[cid].add(st)
    ai_d, human_d = Counter(), Counter()
    ai = human = 0
    for cid, ts in rows:
        s = senders[cid]
        if MessageSender.AGENT in s:
            human += 1
            human_d[p.day(ts)] += 1
        elif MessageSender.AI in s:
            ai += 1
            ai_d[p.day(ts)] += 1
    return {"ai": ai, "human": human, "ai_daily": ai_d, "human_daily": human_d}


async def ai(db: AsyncSession, org: uuid.UUID, p: Period) -> dict:
    exe = (
        await db.execute(
            select(
                AgentExecution.started_at,
                AgentExecution.status,
                AgentExecution.outcome,
                AgentExecution.duration_ms,
                AgentExecution.total_input_tokens,
                AgentExecution.total_output_tokens,
                AgentExecution.estimated_cost_usd,
                AgentExecution.summary,
                AgentExecution.trigger,
            ).where(
                AgentExecution.organization_id == org,
                _in(AgentExecution.started_at, p),
                _not_test_conv(AgentExecution.conversation_id),
                AgentExecution.trigger != "eval",
            )
        )
    ).all()
    n = len(exe)
    status = Counter(r.status.value for r in exe)
    outcomes = Counter(r.outcome or "unknown" for r in exe)
    latency = [r.duration_ms for r in exe if r.duration_ms is not None]
    tokens_in = sum(r.total_input_tokens for r in exe)
    tokens_out = sum(r.total_output_tokens for r in exe)
    cost_known = [r for r in exe if (r.summary or {}).get("cost_known")]
    cost = float(sum(r.estimated_cost_usd or 0 for r in cost_known))
    providers = Counter(
        f"{(r.summary or {}).get('provider') or '?'} · {(r.summary or {}).get('model') or '?'}" for r in exe
    )
    retr = [(r.summary or {}).get("retrieval") or {} for r in exe]
    retr_known = [x for x in retr if x.get("no_relevant_results") is not None]
    best = [x["best_score"] for x in retr_known if x.get("best_score") is not None]
    exec_d = defaultdict(lambda: {"succeeded": 0, "escalated": 0, "failed": 0, "other": 0})
    for r in exe:
        key = r.status.value if r.status.value in ("succeeded", "escalated", "failed") else "other"
        exec_d[p.day(r.started_at)][key] += 1

    # Conversations the AI took part in during the period, and how many a person then took over.
    handled = set(
        (
            await db.execute(
                select(Message.conversation_id)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .where(
                    Message.organization_id == org,
                    Message.sender_type == MessageSender.AI,
                    _in(Message.created_at, p),
                    Conversation.is_test.is_(False),
                )
                .distinct()
            )
        )
        .scalars()
        .all()
    )
    taken_over = set()
    if handled:
        taken_over = set(
            (
                await db.execute(
                    select(Message.conversation_id)
                    .where(Message.conversation_id.in_(handled), Message.sender_type == MessageSender.AGENT)
                    .distinct()
                )
            )
            .scalars()
            .all()
        ) | set(
            (
                await db.execute(
                    select(Conversation.id).where(
                        Conversation.id.in_(handled), Conversation.escalation_reason.is_not(None)
                    )
                )
            )
            .scalars()
            .all()
        )
    res = await _conversation_resolution(db, org, p)

    tools = (
        await db.execute(
            select(ToolCall.tool_name, ToolCall.status, ToolCall.duration_ms).where(
                ToolCall.organization_id == org,
                _in(ToolCall.created_at, p),
                _not_test_conv(ToolCall.conversation_id),
            )
        )
    ).all()
    t_status = Counter(t.status.value for t in tools)
    finished = t_status["succeeded"] + t_status["failed"]
    per_tool = defaultdict(lambda: {"calls": 0, "succeeded": 0, "failed": 0, "blocked": 0, "latency": []})
    for t in tools:
        x = per_tool[t.tool_name]
        x["calls"] += 1
        if t.status == ToolCallStatus.SUCCEEDED:
            x["succeeded"] += 1
        elif t.status == ToolCallStatus.FAILED:
            x["failed"] += 1
        elif t.status == ToolCallStatus.BLOCKED:
            x["blocked"] += 1
        if t.duration_ms is not None:
            x["latency"].append(t.duration_ms)

    q = (
        await db.execute(
            select(ResponseQualityScore.overall_score, ResponseQualityScore.outcome).where(
                ResponseQualityScore.organization_id == org,
                _in(ResponseQualityScore.created_at, p),
                _not_test_conv(ResponseQualityScore.conversation_id),
            )
        )
    ).all()
    q_out = Counter(o.value for _, o in q)
    approvals = Counter(
        s.value
        for s in (
            await db.execute(
                select(ApprovalRequest.status).where(
                    ApprovalRequest.organization_id == org, _in(ApprovalRequest.created_at, p)
                )
            )
        )
        .scalars()
        .all()
    )
    pending_approvals = await db.scalar(
        select(func.count())
        .select_from(ApprovalRequest)
        .where(ApprovalRequest.organization_id == org, ApprovalRequest.status == ApprovalStatus.PENDING)
    )
    ev = await latest_evaluation(db, org)
    evm = (ev or {}).get("metrics", {})
    days = [d.isoformat() for d in p.days]
    return {
        "metrics": {
            "executions": metric(n),
            "execution_success": metric(
                ratio(n - status["failed"], n), n, unit="ratio"
            ),  # anything but a crash: answered, clarified, acted, escalated or waiting for approval
            "ai_handled_conversations": metric(len(handled)),
            "ai_resolved_conversations": metric(res["ai"]),
            "human_resolved_conversations": metric(res["human"]),
            "ai_resolution_rate": metric(
                ratio(res["ai"], res["ai"] + res["human"]), res["ai"] + res["human"], unit="ratio"
            ),
            "human_takeover_rate": metric(ratio(len(taken_over), len(handled)), len(handled), unit="ratio"),
            "clarification_rate": metric(ratio(outcomes["clarified"], n), n, unit="ratio"),
            "escalation_rate": metric(ratio(outcomes["escalated"], n), n, unit="ratio"),
            "tool_success": metric(ratio(t_status["succeeded"], finished), finished, unit="ratio"),
            "quality_score": metric(mean([float(s) for s, _ in q]), len(q), unit="score_1"),
            "quality_pass_rate": metric(ratio(q_out["pass"], len(q)), len(q), unit="ratio"),
            "retrieval_relevant_rate": metric(
                ratio(sum(1 for x in retr_known if not x["no_relevant_results"]), len(retr_known)),
                len(retr_known),
                unit="ratio",
            ),
            "retrieval_best_score": metric(
                round(sum(best) / len(best), 3) if best else None, len(best), unit="score_1"
            ),
            "latency_p50_ms": metric(pct(latency, 0.5), len(latency), unit="ms"),
            "latency_p95_ms": metric(pct(latency, 0.95), len(latency), unit="ms"),
            "tokens": metric(tokens_in + tokens_out, n, unit="tokens"),
            "estimated_cost_usd": metric(round(cost, 4) if cost_known else None, len(cost_known), "estimate", "usd"),
            "pending_approvals": metric(pending_approvals or 0),
            "intent_accuracy": metric(
                (evm.get("intent_top1") or {}).get("value"),
                (evm.get("intent_top1") or {}).get("n"),
                "evaluation",
                "ratio",
            ),
            "entity_precision": metric(
                (evm.get("entity_order_id_precision") or {}).get("value"),
                (evm.get("entity_order_id_precision") or {}).get("n"),
                "evaluation",
                "ratio",
            ),
            "entity_recall": metric(
                (evm.get("entity_order_id_recall") or {}).get("value"),
                (evm.get("entity_order_id_recall") or {}).get("n"),
                "evaluation",
                "ratio",
            ),
        },
        "tokens": {"input": tokens_in, "output": tokens_out},
        "outcomes": [{"key": k, "count": v} for k, v in outcomes.most_common()],
        "quality_outcomes": [{"key": k, "count": q_out.get(k, 0)} for k in ("pass", "review", "block")],
        "approvals": dict(approvals),
        "providers": [{"key": k, "count": v} for k, v in providers.most_common()],
        "tools": sorted(
            (
                {
                    "tool": k,
                    "calls": v["calls"],
                    "succeeded": v["succeeded"],
                    "failed": v["failed"],
                    "blocked": v["blocked"],
                    "success_rate": ratio(v["succeeded"], v["succeeded"] + v["failed"]),
                    "latency_p50_ms": pct(v["latency"], 0.5),
                }
                for k, v in per_tool.items()
            ),
            key=lambda x: -x["calls"],
        ),
        "evaluation": ev,
        "cost_note": None
        if cost_known
        else "Cost isn't estimated: the offline rules engine has no per-token price. Set LLM prices to estimate it.",
        "daily": [
            {
                "date": d,
                **exec_d[d],
                "ai_resolved": res["ai_daily"][d],
                "human_resolved": res["human_daily"][d],
            }
            for d in days
        ],
    }


async def latest_evaluation(db: AsyncSession, org: uuid.UUID) -> dict | None:
    run = await db.scalar(
        select(EvaluationRun)
        .where(EvaluationRun.organization_id == org, EvaluationRun.run_type == "understanding")
        .order_by(EvaluationRun.started_at.desc())
        .limit(1)
    )
    if run is None:
        return None
    return {
        "id": str(run.id),
        "status": run.status,
        "dataset": run.dataset_version,
        "cases": run.case_count,
        "provider": (run.model_config_ or {}).get("provider"),
        "model": (run.model_config_ or {}).get("model"),
        "human_reviewed_cases": (run.model_config_ or {}).get("human_reviewed_cases", 0),
        "started_at": run.started_at.isoformat(),
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "metrics": run.metrics or {},
        "per_language": run.per_language_metrics or {},
        "failures": len(run.failures or []),
        "error": (run.model_config_ or {}).get("error"),
    }


# ---------------------------------------------------------------------------------------------------- knowledge


async def knowledge(db: AsyncSession, org: uuid.UUID, p: Period) -> dict:
    rows = (
        await db.execute(
            select(AgentExecution.started_at, AgentExecution.summary).where(
                AgentExecution.organization_id == org,
                _in(AgentExecution.started_at, p),
                _not_test_conv(AgentExecution.conversation_id),
            )
        )
    ).all()
    per_day = defaultdict(lambda: [0, 0])
    for started, s in rows:
        s = s or {}
        r = s.get("retrieval") or {}
        intents = s.get("intents") or []
        if r.get("no_relevant_results") is None or not intents or intents[0]["label"] not in KNOWLEDGE_INTENTS:
            continue
        if (s.get("plan") or {}).get("action") in ("safe_reply", "acknowledge", "clarify"):
            continue
        d = p.day(started)
        per_day[d][1] += 1
        per_day[d][0] += 0 if r["no_relevant_results"] else 1
    answered = sum(v[0] for v in per_day.values())
    asked = sum(v[1] for v in per_day.values())

    gap_events = (
        await db.execute(
            select(KnowledgeGapEvent.signal, KnowledgeGapEvent.question).where(
                KnowledgeGapEvent.organization_id == org, _in(KnowledgeGapEvent.created_at, p)
            )
        )
    ).all()
    signals = Counter(e.signal.value if hasattr(e.signal, "value") else e.signal for e in gap_events)
    unanswered = Counter(
        (e.question or "").strip()[:160]
        for e in gap_events
        if (e.signal.value if hasattr(e.signal, "value") else e.signal) in ("no_retrieval", "low_confidence")
        and e.question
    )
    gap_status = Counter(
        s.value if hasattr(s, "value") else s
        for s in (await db.execute(select(KnowledgeGapRecord.status).where(KnowledgeGapRecord.organization_id == org)))
        .scalars()
        .all()
    )
    new_gaps = await db.scalar(
        select(func.count())
        .select_from(KnowledgeGapRecord)
        .where(KnowledgeGapRecord.organization_id == org, _in(KnowledgeGapRecord.first_seen_at, p))
    )
    resolved_gaps = await db.scalar(
        select(func.count())
        .select_from(KnowledgeGapRecord)
        .where(KnowledgeGapRecord.organization_id == org, _in(KnowledgeGapRecord.resolved_at, p))
    )
    top_gaps = (
        await db.execute(
            select(KnowledgeGapRecord.id, KnowledgeGapRecord.topic, KnowledgeGapRecord.affected_conversations)
            .where(
                KnowledgeGapRecord.organization_id == org,
                KnowledgeGapRecord.status.in_(("open", "drafting", "in_review")),
            )
            .order_by(KnowledgeGapRecord.affected_conversations.desc())
            .limit(5)
        )
    ).all()

    # Articles cited in AI replies during the period (from the sources recorded on each reply).
    cited = Counter()
    titles: dict[str, str] = {}
    for ann in (
        await db.execute(
            select(Message.ai_annotations).where(
                Message.organization_id == org,
                Message.sender_type == MessageSender.AI,
                _in(Message.created_at, p),
                _not_test_conv(Message.conversation_id),
            )
        )
    ).scalars():
        for s in (ann or {}).get("sources") or []:
            if s.get("document_id"):
                cited[s["document_id"]] += 1
                titles[s["document_id"]] = s.get("title") or titles.get(s["document_id"], "")
    docs = (
        await db.execute(
            select(
                KnowledgeDocument.id,
                KnowledgeDocument.title,
                KnowledgeDocument.category,
                KnowledgeDocument.retrieval_count,
                KnowledgeDocument.is_active,
                KnowledgeDocument.status,
            ).where(KnowledgeDocument.organization_id == org)
        )
    ).all()
    active = [d for d in docs if d.is_active]
    by_id = {str(d.id): d for d in docs}
    never = [d for d in active if not d.retrieval_count]
    return {
        "metrics": {
            "retrieval_success": metric(ratio(answered, asked), asked, unit="ratio"),
            "unanswered_questions": metric(sum(signals[s] for s in ("no_retrieval", "low_confidence"))),
            "open_gaps": metric(sum(gap_status[s] for s in ("open", "drafting", "in_review"))),
            "new_gaps": metric(new_gaps or 0),
            "resolved_gaps": metric(resolved_gaps or 0),
            "active_documents": metric(len(active)),
            "documents_never_retrieved": metric(len(never), len(active)),
        },
        "daily": [
            {"date": d.isoformat(), "answered": per_day[d.isoformat()][0], "asked": per_day[d.isoformat()][1]}
            for d in p.days
        ],
        "signals": [{"key": k, "count": v} for k, v in signals.most_common()],
        "unanswered": [{"question": q, "count": c} for q, c in unanswered.most_common(10)],
        "top_gaps": [{"id": str(g.id), "topic": g.topic, "conversations": g.affected_conversations} for g in top_gaps],
        "cited_articles": [
            {
                "document_id": k,
                "title": (by_id[k].title if k in by_id else titles.get(k)) or "Deleted document",
                "category": by_id[k].category if k in by_id else None,
                "citations": v,
            }
            for k, v in cited.most_common(10)
        ],
        "most_retrieved_all_time": [
            {"document_id": str(d.id), "title": d.title, "category": d.category, "retrievals": d.retrieval_count}
            for d in sorted(active, key=lambda d: -(d.retrieval_count or 0))[:10]
            if d.retrieval_count
        ],
        "never_retrieved": [{"document_id": str(d.id), "title": d.title} for d in never[:10]],
    }


# ---------------------------------------------------------------------------------------------------- agents


async def agents(db: AsyncSession, org: uuid.UUID, p: Period) -> dict:
    members = (
        await db.execute(
            select(User.id, User.full_name, OrganizationMember.role)
            .join(OrganizationMember, OrganizationMember.user_id == User.id)
            .where(OrganizationMember.organization_id == org, OrganizationMember.role != "viewer")
        )
    ).all()
    resolved = (
        await db.execute(
            select(Ticket.assigned_agent_id, Ticket.created_at, Ticket.resolved_at, Ticket.resolution_due_at).where(
                *_tickets(org), _in(Ticket.resolved_at, p), Ticket.assigned_agent_id.is_not(None)
            )
        )
    ).all()
    open_load = dict(
        (
            await db.execute(
                select(Ticket.assigned_agent_id, func.count())
                .where(*_tickets(org), Ticket.status.in_(OPEN_TICKET), Ticket.assigned_agent_id.is_not(None))
                .group_by(Ticket.assigned_agent_id)
            )
        ).all()
    )
    assigned_in = (
        await db.execute(
            select(Ticket.id, Ticket.assigned_agent_id).where(
                *_tickets(org), _in(Ticket.created_at, p), Ticket.assigned_agent_id.is_not(None)
            )
        )
    ).all()
    escalated_ids = set(
        (
            await db.execute(
                select(TicketEvent.ticket_id).where(
                    TicketEvent.organization_id == org,
                    TicketEvent.to_value == TicketStatus.ESCALATED.value,
                    TicketEvent.ticket_id.in_([t.id for t in assigned_in] or [uuid.uuid4()]),
                )
            )
        )
        .scalars()
        .all()
    )
    replies = dict(
        (
            await db.execute(
                select(Message.sender_user_id, func.count())
                .join(Conversation, Conversation.id == Message.conversation_id)
                .where(
                    Message.organization_id == org,
                    Message.sender_type == MessageSender.AGENT,
                    _in(Message.created_at, p),
                    Conversation.is_test.is_(False),
                )
                .group_by(Message.sender_user_id)
            )
        ).all()
    )
    csat = defaultdict(list)
    for agent, score in (
        await db.execute(
            select(Conversation.assigned_agent_id, Conversation.csat_score).where(
                *_convs(org), _in(Conversation.csat_submitted_at, p), Conversation.assigned_agent_id.is_not(None)
            )
        )
    ).all():
        csat[agent].append(score)
    by_agent = defaultdict(list)
    sla = defaultdict(lambda: [0, 0])
    for a, c, r, due in resolved:
        by_agent[a].append(mins(r - c))
        if due:
            sla[a][0] += r <= due
            sla[a][1] += 1
    assigned_count = Counter(t.assigned_agent_id for t in assigned_in)
    escalated_count = Counter(t.assigned_agent_id for t in assigned_in if t.id in escalated_ids)
    rows = []
    for uid, name, role in members:
        rows.append(
            {
                "user_id": str(uid),
                "name": name,
                "role": role.value if hasattr(role, "value") else role,
                "tickets_resolved": len(by_agent[uid]),
                "resolution_median_min": median(by_agent[uid]),
                "replies": replies.get(uid, 0),
                "open_workload": open_load.get(uid, 0),
                "csat": round(sum(csat[uid]) / len(csat[uid]), 2) if csat[uid] else None,
                "csat_n": len(csat[uid]),
                "sla_rate": ratio(*sla[uid]) if sla[uid][1] else None,
                "escalation_rate": ratio(escalated_count[uid], assigned_count[uid]),
                "assigned_in_period": assigned_count[uid],
            }
        )
    rows.sort(key=lambda r: (-r["tickets_resolved"], -r["open_workload"], r["name"] or ""))
    return {"agents": rows}


# ---------------------------------------------------------------------------------------------------- overview


async def overview(db: AsyncSession, org: uuid.UUID, p: Period) -> dict:
    s = await support(db, org, p)
    a = await ai(db, org, p)
    team = await agents(db, org, p)
    total_convs = await db.scalar(
        select(func.count()).select_from(Conversation).where(*_convs(org), _in(Conversation.created_at, p))
    )
    prev = p.previous()
    prev_convs = await db.scalar(
        select(func.count()).select_from(Conversation).where(*_convs(org), _in(Conversation.created_at, prev))
    )
    escalated_convs = await db.scalar(
        select(func.count())
        .select_from(Conversation)
        .where(*_convs(org), _in(Conversation.created_at, p), Conversation.escalation_reason.is_not(None))
    )
    at_risk = await db.scalar(
        select(func.count())
        .select_from(Ticket)
        .where(*_tickets(org), Ticket.status.in_(OPEN_TICKET), Ticket.sla_status == "at_risk")
    )
    sm, am = s["metrics"], a["metrics"]
    return {
        "kpis": {
            "total_conversations": metric(total_convs or 0, previous=prev_convs or 0),
            "open_tickets": sm["open_tickets"],
            "resolved_tickets": sm["tickets_resolved"],
            "ai_resolved_conversations": am["ai_resolved_conversations"],
            "human_escalated_conversations": metric(escalated_convs or 0),
            "first_response_minutes": sm["first_response_minutes"],
            "resolution_minutes": sm["resolution_minutes"],
            "csat": sm["csat"],
            "ai_resolution_rate": am["ai_resolution_rate"],
            "sla_compliance": sm["sla_compliance"],
            "pending_approvals": am["pending_approvals"],
            "sla_at_risk": metric(at_risk or 0),
        },
        "daily": [
            {**sd, **{k: v for k, v in ad.items() if k != "date"}}
            for sd, ad in zip(s["daily"], a["daily"], strict=True)
        ],
        "categories": s["categories"],
        "priorities": s["priorities"],
        "workload": [
            {"name": r["name"], "open": r["open_workload"], "resolved": r["tickets_resolved"]}
            for r in team["agents"]
            if r["open_workload"] or r["tickets_resolved"]
        ],
    }
