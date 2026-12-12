"""Knowledge gap detection: what the AI can't answer reliably, grouped into topics people can fix.

Signals are observed on every AI execution (see `record_gap_signals`) and stored as events. Events with similar
questions are grouped into a gap record. Gaps feed a dashboard, recommendations, and a review workflow:
draft (by template or LLM, always with placeholders for facts) → edit → approve → publish. Nothing is published
automatically, and drafts with unresolved placeholders can't be published.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.knowledge.retrieval import FILLER, _terms
from app.models import Conversation, KnowledgeGapEvent, KnowledgeGapRecord, Message
from app.models.enums import GapSignal, GapStatus, MessageSender

log = get_logger("knowledge.gaps")

KNOWLEDGE_INTENTS = {
    "product_inquiry", "general_inquiry", "billing", "technical_issue", "login_issue", "feature_request", "return",
    "exchange", "refund", "delayed_delivery", "damaged_product", "incorrect_product", "subscription_cancellation",
    "account_access", "order_tracking", "missing_delivery", "payment_issue",
}  # fmt: skip
CATEGORY_FOR_INTENT = {
    "return": "returns", "refund": "returns", "exchange": "returns", "damaged_product": "returns",
    "incorrect_product": "returns", "order_tracking": "shipping", "delayed_delivery": "shipping",
    "missing_delivery": "shipping", "billing": "billing", "payment_issue": "billing", "duplicate_payment": "billing",
    "subscription_cancellation": "subscriptions", "technical_issue": "technical", "login_issue": "account",
    "account_access": "account", "product_inquiry": "products", "feature_request": "products",
    "general_inquiry": "store",
}  # fmt: skip
SIGNAL_PRIORITY = [
    GapSignal.CONTRADICTORY_DOCS,
    GapSignal.NO_RETRIEVAL,
    GapSignal.UNRESOLVED,
    GapSignal.LOW_CONFIDENCE,
    GapSignal.REPEATED_CLARIFICATION,
    GapSignal.ESCALATED_TOPIC,
]
DIDNT_HELP = re.compile(
    r"\b(didn'?t|doesn'?t|does not|did not) (help|answer|work)|not what i (asked|meant)|that'?s not (it|right|what)|"
    r"still (don'?t|do not) (know|understand)|you didn'?t answer|no sirve|n'a pas aidé|hat nicht geholfen|não ajudou",
    re.I,
)
QUANT = re.compile(r"(\d+(?:[.,]\d+)?)\s*(business days|working days|days?|weeks?|hours?|months?|%|percent)\b", re.I)
MATCH_THRESHOLD = 0.6


def topic_terms(text: str, limit: int = 4) -> list[str]:
    """The few words that say what a question is about, in the order they appear."""
    terms = [t for t in _terms(text) if t not in FILLER and len(t) > 2 and not any(c.isdigit() for c in t)]
    terms = [t for t in terms if t not in {"ord", "sub", "trk", "txn"}]
    seen: list[str] = []
    for t in terms:
        if t not in seen:
            seen.append(t)
    salient = sorted(seen, key=lambda t: (-len(t), seen.index(t)))[:limit]
    return [t for t in seen if t in salient]


def stem(word: str) -> str:
    """Crude, language-agnostic stem for grouping: 'expire'/'expiry'/'expires' -> 'expir'."""
    w = word.lower()
    for suffix in ("ies", "es", "s"):
        if len(w) > 4 and w.endswith(suffix) and not w.endswith("ss"):
            w = w[: -len(suffix)] + ("y" if suffix == "ies" else "")
            break
    return w[:5]


def topic_key(terms: list[str]) -> str:
    return " ".join(sorted({stem(t) for t in terms}))


def similarity(a: set[str], b: set[str]) -> float:
    """Overlap of stemmed topic words. Two shared words, or one side contained in the other, is a match."""
    if not a or not b:
        return 0.0
    shared = len(a & b)
    if shared >= 2:
        return max(0.6, shared / min(len(a), len(b)))
    return shared / max(len(a), len(b))


def _label(terms: list[str]) -> str:
    return " ".join(terms).capitalize() if terms else "Unclassified questions"


def contradictions(sources: list[dict], query_terms: list[str]) -> list[dict]:
    """Different documents stating different numbers for the same kind of quantity on the same topic.

    Only sentences sharing at least two of the question's topic words are compared, so a 30-day return window and
    a 7-day delivery delay in unrelated sentences don't count as a conflict.
    """
    qt = set(query_terms)
    found: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for s in sources:
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", s.get("content", "")):
            words = set(_terms(sentence))
            if len(words & qt) < 2:
                continue
            for value, unit in QUANT.findall(sentence):
                u = unit.lower().rstrip("s").replace("percent", "%").replace("working day", "business day")
                found[u][value.replace(",", ".")].add(s.get("document_title") or s.get("title") or "document")
    out = []
    for unit, values in found.items():
        docs_per_value = {v: sorted(d) for v, d in values.items()}
        all_docs = {d for ds in docs_per_value.values() for d in ds}
        if len(docs_per_value) > 1 and len(all_docs) > 1:
            out.append({"unit": unit, "values": docs_per_value})
    return out


def detect_signals(state: dict, *, previous_ai_kind: str | None = None) -> list[tuple[GapSignal, dict]]:
    """Which gap signals this execution shows, with details. Pure; easy to test."""
    u = state.get("understanding") or {}
    intents = [i["label"] for i in u.get("intents") or [] if i.get("score", 0) >= 0.5]
    top = intents[0] if intents else None
    plan = state.get("plan") or {}
    action = plan.get("action")
    retrieval = state.get("retrieval") or {}
    clar = state.get("clarification") or {}
    out: list[tuple[GapSignal, dict]] = []
    if action in ("safe_reply", "acknowledge") or state.get("injection_signals"):
        return out
    knowledge_seeking = top in KNOWLEDGE_INTENTS and "relevant" in retrieval and not clar
    best = float(retrieval.get("best_score") or 0.0)
    threshold = float(retrieval.get("threshold") or 0.25)
    if knowledge_seeking:
        relevant = retrieval.get("relevant") or []
        if not relevant:
            sig = GapSignal.LOW_CONFIDENCE if best >= threshold * 0.8 else GapSignal.NO_RETRIEVAL
            out.append((sig, {"retrieval_score": best}))
        elif float(relevant[0].get("score", 0)) < threshold + 0.05:
            out.append((GapSignal.LOW_CONFIDENCE, {"retrieval_score": float(relevant[0]["score"])}))
        conflict = contradictions(relevant, topic_terms(u.get("normalized_text") or state.get("original_text", ""), 6))
        if conflict:
            out.append((GapSignal.CONTRADICTORY_DOCS, {"retrieval_score": best, "conflicts": conflict}))
    if clar and int(clar.get("attempts") or 1) >= 2:
        out.append((GapSignal.REPEATED_CLARIFICATION, {}))
    if action == "handoff" and not u.get("wants_human"):
        out.append((GapSignal.ESCALATED_TOPIC, {"reason": plan.get("reason")}))
    text = state.get("original_text", "")
    if previous_ai_kind == "answer" and (DIDNT_HELP.search(text) or u.get("wants_human")):
        out.append((GapSignal.UNRESOLVED, {}))
    return out


async def record_gap_signals(db: AsyncSession, state: dict, execution_id: uuid.UUID | None) -> list[uuid.UUID]:
    """Store this execution's signals and fold them into gap records. Returns the gap ids touched."""
    org_id = uuid.UUID(state["organization_id"])
    conv_id = uuid.UUID(state["conversation_id"])
    msg_id = uuid.UUID(state["message_id"])
    u = state.get("understanding") or {}
    if await db.scalar(select(Conversation.is_test).where(Conversation.id == conv_id)):
        return []  # widget test chats don't create knowledge-gap work

    # Previous AI reply and the customer question it answered (for "that didn't help" follow-ups).
    prev_ai = await db.scalar(
        select(Message)
        .where(Message.conversation_id == conv_id, Message.sender_type == MessageSender.AI, Message.id != msg_id)
        .order_by(Message.created_at.desc())
        .limit(1)
    )
    prev_kind = (prev_ai.ai_annotations or {}).get("kind") if prev_ai else None
    signals = detect_signals(state, previous_ai_kind=prev_kind)
    if not signals:
        return []
    existing = set(
        await db.scalars(
            select(KnowledgeGapEvent.signal).where(
                KnowledgeGapEvent.organization_id == org_id, KnowledgeGapEvent.message_id == msg_id
            )
        )
    )
    question = (u.get("normalized_text") or state.get("original_text") or "").strip()
    intents = [i["label"] for i in u.get("intents") or [] if i.get("score", 0) >= 0.5]
    touched = []
    for signal, details in signals:
        if signal in existing:
            continue  # the same message analysed twice (e.g. Copilot refresh) counts once
        q = question
        if signal == GapSignal.UNRESOLVED and prev_ai:
            prev_q = await db.scalar(
                select(Message)
                .where(
                    Message.conversation_id == conv_id,
                    Message.sender_type == MessageSender.CUSTOMER,
                    Message.created_at < prev_ai.created_at,
                )
                .order_by(Message.created_at.desc())
                .limit(1)
            )
            if prev_q:
                q = (prev_q.normalized_text or prev_q.original_text).strip()
        terms = topic_terms(q)
        if not terms:
            continue
        gap = await _match_or_create(db, org_id, terms, intents[0] if intents else None, signal)
        db.add(
            KnowledgeGapEvent(
                organization_id=org_id,
                gap_id=gap.id,
                conversation_id=conv_id,
                message_id=msg_id,
                execution_id=execution_id,
                signal=signal,
                question=q[:2000],
                language=u.get("language"),
                intent=intents[0] if intents else None,
                retrieval_score=details.get("retrieval_score"),
            )
        )
        _fold(gap, signal, q, conv_id, details)
        touched.append(gap.id)
    await db.flush()
    return touched


async def _match_or_create(
    db: AsyncSession, org_id: uuid.UUID, terms: list[str], intent: str | None, signal: GapSignal
) -> KnowledgeGapRecord:
    candidates = (
        await db.scalars(
            select(KnowledgeGapRecord)
            .where(KnowledgeGapRecord.organization_id == org_id, KnowledgeGapRecord.status != GapStatus.DISMISSED)
            .order_by(KnowledgeGapRecord.last_seen_at.desc())
            .limit(500)
        )
    ).all()
    mine = set(topic_key(terms).split())
    best, best_sim = None, 0.0
    for g in candidates:
        sim = similarity(mine, set(g.topic_key.split()))
        if sim > best_sim:
            best, best_sim = g, sim
    if best is not None and best_sim >= MATCH_THRESHOLD:
        return best
    now = datetime.now(UTC)
    gap = KnowledgeGapRecord(
        organization_id=org_id,
        topic=_label(terms),
        topic_key=topic_key(terms),
        signals=[],
        primary_signal=signal,
        status=GapStatus.OPEN,
        affected_conversations=0,
        sample_questions=[],
        conversation_ids=[],
        suggested_category=CATEGORY_FOR_INTENT.get(intent or "", None),
        first_seen_at=now,
        last_seen_at=now,
        evidence={},
    )
    db.add(gap)
    await db.flush()
    return gap


def _fold(gap: KnowledgeGapRecord, signal: GapSignal, question: str, conv_id: uuid.UUID, details: dict) -> None:
    now = datetime.now(UTC)
    gap.last_seen_at = now
    sigs = set(gap.signals or []) | {signal.value}
    gap.signals = sorted(sigs, key=lambda s: [x.value for x in SIGNAL_PRIORITY].index(s))
    gap.primary_signal = GapSignal(gap.signals[0])
    if str(conv_id) not in (gap.conversation_ids or []):
        gap.conversation_ids = [*(gap.conversation_ids or []), str(conv_id)][-200:]
        gap.affected_conversations = len(gap.conversation_ids)
    samples = list(gap.sample_questions or [])
    if question and question.lower() not in {s.lower() for s in samples}:
        gap.sample_questions = [question, *samples][:10]
    score = details.get("retrieval_score")
    if score is not None:
        prev = gap.avg_retrieval_score
        gap.avg_retrieval_score = round(score if prev is None else (prev * 0.8 + score * 0.2), 4)
    if details.get("conflicts"):
        gap.evidence = {**(gap.evidence or {}), "conflicts": details["conflicts"]}
    gap.recommendation = recommendation_for(gap)
    if gap.status == GapStatus.RESOLVED and gap.published_at:
        # Still being asked after publishing: counts toward "after" impact; stays resolved unless it keeps coming.
        gap.unresolved_after = (gap.unresolved_after or 0) + 1


def recommendation_for(gap: KnowledgeGapRecord) -> str:
    n = gap.affected_conversations or 0
    if gap.status == GapStatus.RESOLVED and gap.published_at:
        return (
            f"An article was published on {gap.published_at:%b %d, %Y}. "
            "Watch whether questions on this topic drop over the next two weeks."
        )
    topic = gap.topic.lower()
    convs = f"{n} conversation{'s' if n != 1 else ''}"
    p = gap.primary_signal
    if p == GapSignal.CONTRADICTORY_DOCS:
        units = ", ".join(c["unit"] for c in (gap.evidence or {}).get("conflicts", []))
        return (
            f"Documents disagree about “{topic}” ({units or 'numbers'}). Customers asked about it in {convs}. "
            "Reconcile the documents so there's one correct answer."
        )
    if p == GapSignal.NO_RETRIEVAL:
        return (
            f"Customers asked about “{topic}” in {convs}, but no knowledge-base article answers it. "
            "Add an FAQ or article that covers it."
        )
    if p == GapSignal.UNRESOLVED:
        return (
            f"Customers said the answer about “{topic}” didn't help ({convs}). "
            "Review the article for missing details or unclear wording."
        )
    if p == GapSignal.LOW_CONFIDENCE:
        return (
            f"Articles only partly match questions about “{topic}” ({convs}). "
            "Add a section that answers these questions directly."
        )
    if p == GapSignal.REPEATED_CLARIFICATION:
        return (
            f"The AI had to ask repeatedly to understand requests about “{topic}” ({convs}). Consider a guide or FAQ."
        )
    return f"Requests about “{topic}” were handed to people in {convs}. Check whether an article could resolve them."


def template_draft(gap: KnowledgeGapRecord) -> tuple[str, str]:
    """Deterministic draft: the real questions, with placeholders where the business must supply the facts."""
    questions = []
    for q in gap.sample_questions or []:
        q = q.strip().rstrip("?") + "?"
        q = q[0].upper() + q[1:]
        if q.lower() not in {x.lower() for x in questions}:
            questions.append(q)
    body = "\n".join(
        f"Q: {q}\nA: [Write the answer. Confirm the actual policy before publishing.]" for q in questions[:5]
    )
    return gap.topic, body


PLACEHOLDER = re.compile(r"\[(write the answer|confirm)[^\]]*\]", re.I)


def unresolved_placeholders(text: str) -> list[str]:
    return [m.group(0) for m in PLACEHOLDER.finditer(text or "")]


async def impact(db: AsyncSession, gap: KnowledgeGapRecord, window_days: int = 14) -> dict | None:
    """Questions on this topic in the window before publishing vs since publishing (scaled to the same window)."""
    if not gap.published_at:
        return None
    start = gap.published_at - timedelta(days=window_days)
    before = await db.scalar(
        select(func.count()).where(
            KnowledgeGapEvent.gap_id == gap.id,
            KnowledgeGapEvent.created_at >= start,
            KnowledgeGapEvent.created_at < gap.published_at,
        )
    )
    after = await db.scalar(
        select(func.count()).where(KnowledgeGapEvent.gap_id == gap.id, KnowledgeGapEvent.created_at >= gap.published_at)
    )
    days_since = max((datetime.now(UTC) - gap.published_at).total_seconds() / 86400, 0.0)
    return {
        "window_days": window_days,
        "before": before or 0,
        "after": after or 0,
        "days_since_publish": round(days_since, 1),
        "after_per_window": round((after or 0) / max(days_since, 1) * window_days, 1),
        "enough_time": days_since >= window_days,
    }


async def conversation_customer_ids(db: AsyncSession, conv_ids: list[str]) -> int:
    if not conv_ids:
        return 0
    return (
        await db.scalar(
            select(func.count(func.distinct(Conversation.customer_id))).where(
                Conversation.id.in_([uuid.UUID(c) for c in conv_ids])
            )
        )
        or 0
    )
