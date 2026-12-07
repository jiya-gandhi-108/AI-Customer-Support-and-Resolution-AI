"""AI Copilot for human agents.

Assembles, for one conversation: a summary, a suggested reply, relevant articles, missing information, a
resolution recommendation (with any write actions the AI may only *suggest*), and a drafted internal note. It also
checks an agent's own draft against the same deterministic policy checks the AI's replies must pass.

Everything is a suggestion. Agents edit before anything is sent; nothing here sends or executes on its own.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.evaluation import DEFAULT_QUALITY, EvalContext, evaluate_response
from app.ai.facts import knowledge_excerpt
from app.ai.policy import NEXT_STEPS
from app.knowledge.retrieval import _terms, hybrid_search, is_relevant
from app.models import AgentExecution, ApprovalRequest, Conversation, Message, Organization
from app.models.enums import ApprovalStatus, MessageSender
from app.tools.registry import REGISTRY

ACTION_LABELS = {
    "clarify": "Ask the customer for the missing detail",
    "answer": "Answer from the knowledge base",
    "act": "Resolve with account data",
    "await_approval": "Waiting on an approval",
    "handoff": "Needs a person",
    "safe_reply": "Decline politely (off-topic or unsafe request)",
    "acknowledge": "Acknowledge and close the loop",
}


async def _latest_customer_message(db: AsyncSession, conv: Conversation) -> Message | None:
    return await db.scalar(
        select(Message)
        .where(Message.conversation_id == conv.id, Message.sender_type == MessageSender.CUSTOMER)
        .order_by(Message.created_at.desc())
        .limit(1)
    )


async def _latest_execution(db: AsyncSession, conv: Conversation) -> AgentExecution | None:
    return await db.scalar(
        select(AgentExecution)
        .where(AgentExecution.conversation_id == conv.id, AgentExecution.organization_id == conv.organization_id)
        .order_by(AgentExecution.started_at.desc())
        .limit(1)
    )


async def copilot_view(db: AsyncSession, conv: Conversation) -> dict:
    last = await _latest_customer_message(db, conv)
    ex = await _latest_execution(db, conv)
    s = (ex.summary or {}) if ex else {}
    intents = [i["label"] for i in s.get("intents") or []]
    plan = s.get("plan") or {}
    clar = s.get("clarification") or {}
    entities = s.get("entities") or []
    reply = s.get("reply") or {}
    quality = s.get("quality") or {}

    # Suggested reply: a Copilot suggestion, or an AI draft that was held for review.
    held = (conv.handoff_summary or {}).get("held_draft")
    suggestion = None
    if s.get("suggested_reply"):
        suggestion = {"text": s["suggested_reply"], "origin": "copilot"}
    elif held:
        suggestion = {"text": held, "origin": "held_draft"}
    if suggestion and quality:
        suggestion["quality"] = {k: quality.get(k) for k in ("outcome", "score", "failed_checks", "suggestions")}

    missing = []
    if clar:
        wanted = (clar.get("entity") or "detail").replace("_", " ")
        missing.append(
            {
                "kind": clar.get("reason"),
                "detail": {
                    "missing_entity": f"The customer hasn't given a {wanted}.",
                    "choose_candidate": "Several records match; confirm which one the customer means.",
                    "confirm": "Confirm the record with the customer before acting.",
                    "unverified_entity": "An identifier the customer gave doesn't match their records.",
                    "unknown_intent": "It isn't clear yet what the customer needs.",
                }.get(clar.get("reason"), "Something needs clarifying."),
                "options": clar.get("candidate_labels") or clar.get("candidates") or [],
            }
        )
    for e in entities:
        if e.get("verified") is False:
            missing.append(
                {
                    "kind": "unverified_entity",
                    "detail": f"{e['type'].replace('_', ' ').capitalize()} “{e.get('normalized') or e.get('value')}” "
                    f"isn't verified: {e.get('reason') or 'not found for this customer'}.",
                    "options": [],
                }
            )

    articles = []
    query = (last.normalized_text or last.original_text) if last else ""
    if query.strip():
        hits = await hybrid_search(db, conv.organization_id, query, k=4)
        terms = _terms(query)
        for h in hits:
            if is_relevant(h):
                articles.append(
                    {
                        "document_id": h.document_id,
                        "title": h.document_title,
                        "section": (h.heading_path or "").split(" > ")[-1],
                        "excerpt": knowledge_excerpt(h.content, terms),
                        "score": round(h.score, 3),
                    }
                )

    pending = (
        await db.scalars(
            select(ApprovalRequest).where(
                ApprovalRequest.conversation_id == conv.id, ApprovalRequest.status == ApprovalStatus.PENDING
            )
        )
    ).all()
    suggested_actions = [
        {
            "tool": a["tool"],
            "args": a["args"],
            "description": REGISTRY[a["tool"]].description if a["tool"] in REGISTRY else a["tool"],
            "needs_approval": REGISTRY[a["tool"]].approval != "never" if a["tool"] in REGISTRY else True,
        }
        for a in plan.get("suggested_actions") or []
    ]
    resolution = {
        "recommended": ACTION_LABELS.get(plan.get("action"), None) if plan else None,
        "reason": plan.get("reason"),
        "next_steps": [NEXT_STEPS[i] for i in intents if i in NEXT_STEPS][:3],
        "suggested_actions": suggested_actions,
        "pending_approvals": [{"id": str(a.id), "summary": a.action_summary} for a in pending],
        "facts": reply.get("facts", []),
    }

    summary_text = conv.summary or ((conv.handoff_summary or {}).get("issue")) or None
    return {
        "conversation_id": str(conv.id),
        "execution_id": str(ex.id) if ex else None,
        "analysed_at": ex.started_at.isoformat() if ex else None,
        "stale": bool(last and ex and ex.trigger_message_id and ex.trigger_message_id != last.id),
        "analysed": ex is not None,
        "summary": {
            "text": summary_text,
            "intents": intents,
            "sentiment": s.get("sentiment") or (conv.sentiment.value if conv.sentiment else None),
            "language": s.get("language") or conv.language,
        },
        "suggested_reply": suggestion,
        "articles": articles,
        "missing_information": missing,
        "resolution": resolution,
        "note_draft": _note_draft(summary_text, intents, entities, s, resolution, articles),
    }


def _note_draft(summary, intents, entities, s, resolution, articles) -> str:
    lines = [f"Issue: {summary or 'see conversation'}"]
    if intents:
        lines.append("Intent: " + ", ".join(i.replace("_", " ") for i in intents[:3]))
    ver = [
        f"{e['type'].replace('_', ' ')} {e.get('normalized') or e.get('value')}"
        + (" (verified)" if e.get("verified") else " (unverified)")
        for e in entities
    ]
    if ver:
        lines.append("Details: " + "; ".join(ver))
    done = [f"{t['tool']} → {t['status']}" for t in s.get("tool_results") or []]
    if done:
        lines.append("Checked: " + "; ".join(done))
    if resolution["facts"]:
        lines.append("Facts: " + " ".join(resolution["facts"]))
    if articles:
        lines.append("Relevant: " + "; ".join(f"{a['title']} › {a['section']}" for a in articles[:2]))
    if resolution["next_steps"]:
        lines.append("Next: " + resolution["next_steps"][0])
    return "\n".join(lines)


async def check_draft(db: AsyncSession, org: Organization, conv: Conversation, text: str) -> dict:
    """Run an agent's draft through the deterministic checks (grounding, promises, leaks, secrets, language, tone).

    Agents are not blocked by this; it is advice. It reuses the AI's grounding evidence so an agent can see, for
    example, that a quoted amount doesn't match the order.
    """
    last = await _latest_customer_message(db, conv)
    ex = await _latest_execution(db, conv)
    s = (ex.summary or {}) if ex else {}
    reply = s.get("reply") or {}
    executed = {t["tool"] for t in s.get("tool_results") or [] if t["status"] == "succeeded"}
    pending = [t["tool"] for t in s.get("tool_results") or [] if t["status"] == "awaiting_approval"]
    articles = []
    query = (last.normalized_text or last.original_text) if last else ""
    if query.strip():
        articles = [h.content for h in await hybrid_search(db, conv.organization_id, query, k=4) if is_relevant(h)]
    ctx = EvalContext(
        customer_text=last.original_text if last else "",
        normalized_text=(last.normalized_text or "") if last else "",
        expected_language=conv.language or s.get("language") or org.default_language or "en",
        reply_kind="agent_draft",
        intents=s.get("intents") or [],
        sentiment=s.get("sentiment"),
        executed_tools=executed,
        pending_approvals=pending,
        facts=reply.get("facts", []),
        source_texts=articles,
        extra_grounding=await _customer_record_text(db, conv),
    )
    settings = {**DEFAULT_QUALITY, **((org.settings or {}).get("ai", {}).get("quality", {}))}
    result = evaluate_response(text, ctx, settings)
    result.pop("draft", None)
    return result


async def _customer_record_text(db: AsyncSession, conv: Conversation) -> str:
    """Identifiers and amounts an agent can legitimately quote: this customer's own orders and subscriptions."""
    from app.models import Order, Subscription

    orders = await db.scalars(select(Order).where(Order.customer_id == conv.customer_id).limit(50))
    subs = await db.scalars(select(Subscription).where(Subscription.customer_id == conv.customer_id).limit(20))
    parts = []
    for o in orders:
        parts.append(
            f"{o.order_number} {o.total_amount} {o.tracking_number or ''} {' '.join(o.payment_transaction_ids or [])}"
        )
    for sub in subs:
        parts.append(f"{sub.subscription_number} {sub.amount}")
    return " ".join(parts)
