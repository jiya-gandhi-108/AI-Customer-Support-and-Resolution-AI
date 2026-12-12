"""Runs the resolution graph for one inbound customer message and persists the outcome.

Transactions are short: context is loaded in one session, the graph (including LLM calls) runs outside any
transaction, and results are written in a final session. A per-conversation Redis lock serializes executions
so conversation memory is never updated concurrently.
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from langchain_core.runnables import RunnableConfig
from sqlalchemy import func, select

from app.ai.evaluation import DEFAULT_QUALITY
from app.ai.graph import GRAPH_VERSION, GraphState, build_graph, handoff_summary, traced
from app.ai.policy import DEFAULT_THRESHOLDS, PRIORITY_RANK
from app.ai.providers.factory import estimate_cost
from app.core.logging import get_logger
from app.core.ratelimit import get_redis
from app.db.session import get_sessionmaker
from app.models import (
    AgentExecution,
    AgentTrace,
    Conversation,
    Customer,
    InternalNote,
    Message,
    Order,
    Organization,
    ResponseQualityScore,
    SupportedLanguage,
    Ticket,
    TicketEvent,
)
from app.models.enums import (
    AIHandlingStatus,
    ConversationStatus,
    ExecutionStatus,
    HandlingMode,
    MessageSender,
    Priority,
    QualityOutcome,
    Sentiment,
    TicketStatus,
    TraceStatus,
)
from app.services import realtime
from app.services.audit import record_audit

log = get_logger("ai.runtime")
MAX_MEMORY_ACTIONS = 20


def ai_settings(org: Organization) -> dict:
    ai = (org.settings or {}).get("ai", {})
    return {
        "thresholds": {**DEFAULT_THRESHOLDS, **ai.get("thresholds", {})},
        "analyze_in_human_mode": ai.get("analyze_in_human_mode", True),
        "quality": {**DEFAULT_QUALITY, **ai.get("quality", {})},
    }


async def _load(organization_id: uuid.UUID, conversation_id: uuid.UUID, message_id: uuid.UUID, trigger: str):
    async with get_sessionmaker()() as db:
        conv = await db.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id, Conversation.organization_id == organization_id
            )
        )
        msg = await db.scalar(
            select(Message).where(
                Message.id == message_id,
                Message.conversation_id == conversation_id,
                Message.organization_id == organization_id,
            )
        )
        if conv is None or msg is None or msg.sender_type != MessageSender.CUSTOMER:
            return None
        org = await db.get(Organization, organization_id)
        settings = ai_settings(org)
        if conv.handling_mode == HandlingMode.HUMAN and not settings["analyze_in_human_mode"] and trigger != "copilot":
            return None
        customer = await db.get(Customer, conv.customer_id)
        history_rows = (
            await db.scalars(
                select(Message)
                .where(
                    Message.organization_id == organization_id,
                    Message.conversation_id == conv.id,
                    Message.created_at < msg.created_at,
                )
                .order_by(Message.created_at.desc())
                .limit(12)
            )
        ).all()
        history = [
            {"role": m.sender_type.value, "text": (m.edited_text or m.original_text)[:600]}
            for m in reversed(history_rows)
        ]
        prior_customer = await db.scalar(
            select(func.count())
            .select_from(Message)
            .where(
                Message.conversation_id == conv.id,
                Message.sender_type == MessageSender.CUSTOMER,
                Message.created_at < msg.created_at,
            )
        )
        orders = (
            await db.scalars(
                select(Order)
                .where(Order.organization_id == organization_id, Order.customer_id == conv.customer_id)
                .order_by(Order.placed_at.desc())
                .limit(10)
            )
        ).all()
        langs = (
            await db.scalars(
                select(SupportedLanguage.code).where(
                    SupportedLanguage.organization_id == organization_id, SupportedLanguage.is_enabled.is_(True)
                )
            )
        ).all()
        execution = AgentExecution(
            organization_id=organization_id,
            conversation_id=conv.id,
            trigger_message_id=msg.id,
            trigger=trigger,
            graph_version=GRAPH_VERSION,
            status=ExecutionStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
        db.add(execution)
        await db.commit()
        state: GraphState = {
            "organization_id": str(organization_id),
            "conversation_id": str(conv.id),
            "message_id": str(msg.id),
            "customer_id": str(conv.customer_id),
            # Anonymous website visitors have a placeholder name: never greet them by it.
            "customer_name": "" if not customer or (customer.attributes or {}).get("anonymous") else customer.name,
            "original_text": msg.original_text,
            "handling_mode": conv.handling_mode.value,
            "workspace_default_language": org.default_language,
            "conversation_language": conv.language,
            "customer_preferred_language": customer.preferred_language if customer else None,
            "enabled_languages": list(langs) or [org.default_language],
            "thresholds": settings["thresholds"],
            "quality_settings": settings["quality"],
            "knowledge_categories": await _widget_categories(db, conv),
            "history": history,
            "pending_question": conv.pending_question,
            "entity_memory": conv.entity_memory or {},
            "prior_customer_messages": prior_customer or 0,
            "customer_orders": [
                {"order_number": o.order_number, "status": o.status.value, "placed_at": o.placed_at.isoformat()}
                for o in orders
            ],
            "traces": [],
            "_org_settings": org.settings or {},
        }
        return state, execution.id, conv.customer_id


async def _widget_categories(db, conv: Conversation) -> list[str]:
    """Widget conversations may be limited to the knowledge categories the business made public."""
    from app.models import WidgetConfiguration
    from app.models.enums import Channel

    if conv.channel != Channel.WIDGET:
        return []
    cfg = await db.scalar(
        select(WidgetConfiguration).where(WidgetConfiguration.organization_id == conv.organization_id)
    )
    return list(cfg.knowledge_categories or []) if cfg else []


def _merge_memory(memory: dict, state: GraphState) -> dict:
    mem = {**(memory or {})}
    verified = dict(mem.get("verified", {}))
    for e in state.get("entities") or []:
        if e["verified"]:
            verified[e["type"]] = e["normalized"]
    mem["verified"] = verified
    summary = (state.get("understanding") or {}).get("summary")
    if summary and "clarification" not in summary.lower():
        mem["summary"] = summary
    intents = [i["label"] for i in (state.get("understanding") or {}).get("intents", [])]
    if intents:
        mem["last_intents"] = list(dict.fromkeys(intents + mem.get("last_intents", [])))[:5]
    plan = state.get("plan") or {}
    if plan:
        actions = mem.get("actions", [])
        actions.append(
            {"at": datetime.now(UTC).isoformat(), "action": plan.get("action"), "reason": plan.get("reason")}
        )
        mem["actions"] = actions[-MAX_MEMORY_ACTIONS:]
    return mem


def make_persister(execution_id: uuid.UUID):
    @traced("conversation_persister")
    async def conversation_persister(state: GraphState, config: RunnableConfig) -> dict:
        org_id = uuid.UUID(state["organization_id"])
        conv_id = uuid.UUID(state["conversation_id"])
        u = state.get("understanding") or {}
        plan = state.get("plan") or {}
        reply = state.get("reply")
        quality = state.get("quality") or {}
        now = datetime.now(UTC)
        sent_message_id = None
        changes: list[str] = []
        async with get_sessionmaker()() as db:
            conv = await db.scalar(select(Conversation).where(Conversation.id == conv_id).with_for_update())
            msg = await db.get(Message, uuid.UUID(state["message_id"]))
            if u:
                msg.normalized_text = u.get("normalized_text")
                msg.language = u.get("language")
                msg.language_confidence = (state.get("language_guess") or {}).get("confidence")
                msg.is_mixed_language = bool(u.get("is_mixed_language"))
            annotations = dict(msg.ai_annotations or {})
            annotations.update(
                {
                    "execution_id": str(execution_id),
                    "intents": u.get("intents", []),
                    "entities": state.get("entities") or [],
                    "sentiment": state.get("sentiment"),
                    "urgency": state.get("urgency"),
                    "is_follow_up": u.get("is_follow_up"),
                    "requested_resolution": u.get("requested_resolution"),
                    "wants_human": u.get("wants_human"),
                    "injection_signals": state.get("injection_signals") or [],
                    "provider": (state.get("provider") or {}).get("provider"),
                }
            )
            msg.ai_annotations = annotations

            conv.entity_memory = _merge_memory(conv.entity_memory, state)
            if u.get("summary") and not (conv.summary and "clarification" in u["summary"].lower()):
                conv.summary = u["summary"]
            if u.get("language") and (state.get("language_guess") or {}).get("confidence", 0) >= state[
                "thresholds"
            ].get("language_min", 0.5):
                conv.language = u["language"]
            if state.get("sentiment"):
                conv.sentiment = Sentiment(state["sentiment"])
            intents = u.get("intents") or []
            if intents and not conv.category:
                conv.category = intents[0]["label"]
            if state.get("priority"):
                proposed = Priority(state["priority"])
                if PRIORITY_RANK[proposed] > PRIORITY_RANK[conv.priority]:
                    conv.priority = proposed
                    changes.append(f"priority → {proposed.value}")

            # Pending question bookkeeping: set when we ask, cleared once the answer moved us forward.
            clar = state.get("clarification")
            if plan.get("action") == "clarify" and clar:
                conv.pending_question = {
                    "kind": {"choose_candidate": "choose_candidate", "confirm": "confirm"}.get(
                        clar["reason"], "missing_entity"
                    ),
                    "intent": clar.get("intent"),
                    "entity": clar.get("entity"),
                    "candidates": clar.get("candidates", []),
                    "asked_at": now.isoformat(),
                    "attempts": clar.get("attempts", 1),
                }
            else:
                conv.pending_question = None

            review_action = (state.get("quality_settings") or {}).get("review_action", "hold")
            send = (
                plan.get("send_mode") == "send"
                and reply
                and (
                    quality.get("outcome") == "pass" or (quality.get("outcome") == "review" and review_action == "send")
                )
            )
            if send:
                ai_msg = Message(
                    organization_id=org_id,
                    conversation_id=conv.id,
                    sender_type=MessageSender.AI,
                    original_text=reply["text"],
                    language=reply["language"],
                    ai_annotations={
                        "execution_id": str(execution_id),
                        "kind": reply["kind"],
                        "sources": reply.get("sources", []),
                        "tools": [{"tool": r["tool"], "status": r["status"]} for r in state.get("tool_results") or []],
                        "quality": {"outcome": quality.get("outcome"), "score": quality.get("score")},
                    },
                    execution_id=execution_id,
                )
                db.add(ai_msg)
                await db.flush()
                sent_message_id = ai_msg.id
                conv.first_response_at = conv.first_response_at or now
                conv.last_message_at = now
                changes.append("ai reply sent")

            if reply and quality:
                db.add(
                    ResponseQualityScore(
                        organization_id=org_id,
                        execution_id=execution_id,
                        message_id=sent_message_id,
                        conversation_id=conv.id,
                        draft_text=reply["text"],
                        overall_score=quality["score"],
                        dimensions=quality["dimensions"],
                        deterministic_checks=quality["checks"],
                        failed_checks=quality["failed_checks"],
                        suggestions=quality.get("suggestions", []),
                        outcome=QualityOutcome(quality["outcome"]),
                        thresholds=quality.get("thresholds", {}),
                        evaluator_model=quality.get("evaluator"),
                    )
                )

            ticket = await db.scalar(
                select(Ticket).where(
                    Ticket.organization_id == org_id, Ticket.conversation_id == conv.id, Ticket.merged_into_id.is_(None)
                )
            )
            is_ai_mode = conv.handling_mode == HandlingMode.AI
            blocked = plan.get("send_mode") == "send" and reply and not send
            if is_ai_mode and (plan.get("action") == "handoff" or blocked):
                reason = plan.get("reason") if not blocked else f"AI reply held for review ({quality.get('outcome')})"
                summary = handoff_summary(state)
                if blocked:
                    summary["held_draft"] = reply["text"]
                conv.handoff_summary = summary
                conv.escalation_reason = reason
                conv.status = ConversationStatus.WAITING_FOR_AGENT if blocked else ConversationStatus.ESCALATED
                conv.handling_mode = HandlingMode.HUMAN
                changes.append(f"handed off: {reason}")
                if ticket is None:
                    from app.services.tickets import _next_number, apply_sla_targets

                    number = await _next_number(db, org_id)
                    top = intents[0]["label"] if intents else None
                    ticket = Ticket(
                        organization_id=org_id,
                        number=number,
                        customer_id=conv.customer_id,
                        conversation_id=conv.id,
                        subject=(u.get("summary") or conv.subject or "Customer request")[:300],
                        description=state["original_text"],
                        category=top,
                        priority=conv.priority,
                        status=TicketStatus.OPEN,
                        created_at=now,
                        ai_handling_status=AIHandlingStatus.ESCALATED,
                    )
                    db.add(ticket)
                    await db.flush()
                    await apply_sla_targets(db, ticket)
                    db.add(
                        TicketEvent(
                            organization_id=org_id,
                            ticket_id=ticket.id,
                            actor_type="ai",
                            event_type="created",
                            to_value=ticket.status.value,
                            data={"execution_id": str(execution_id)},
                        )
                    )
                    changes.append(f"ticket #{number} created")
                else:
                    ticket.ai_handling_status = AIHandlingStatus.ESCALATED
                db.add(
                    InternalNote(
                        organization_id=org_id,
                        conversation_id=conv.id,
                        is_ai_drafted=True,
                        body=f"AI hand-off: {reason}\nIssue: {summary['issue']}\n"
                        + (
                            f"Next steps: {' '.join(summary['suggested_next_steps'])}"
                            if summary["suggested_next_steps"]
                            else ""
                        ),
                    )
                )
            elif is_ai_mode and send:
                if plan.get("action") == "await_approval":
                    # The customer now waits on us: keep it in the agents' queue and track it on a ticket.
                    conv.status = ConversationStatus.WAITING_FOR_AGENT
                    if ticket is None:
                        from app.services.tickets import _next_number, apply_sla_targets

                        top = intents[0]["label"] if intents else None
                        ticket = Ticket(
                            organization_id=org_id,
                            number=await _next_number(db, org_id),
                            customer_id=conv.customer_id,
                            conversation_id=conv.id,
                            subject=(u.get("summary") or "Customer request")[:300],
                            description=state["original_text"],
                            category=top,
                            priority=conv.priority,
                            status=TicketStatus.WAITING_FOR_INTERNAL,
                            created_at=now,
                            ai_handling_status=AIHandlingStatus.AI_HANDLING,
                        )
                        db.add(ticket)
                        await db.flush()
                        await apply_sla_targets(db, ticket)
                        db.add(
                            TicketEvent(
                                organization_id=org_id,
                                ticket_id=ticket.id,
                                actor_type="ai",
                                event_type="created",
                                to_value=ticket.status.value,
                                data={"execution_id": str(execution_id)},
                            )
                        )
                        changes.append(f"ticket #{ticket.number} created (awaiting approval)")
                    changes.append("approval requested")
                else:
                    if ticket is not None and ticket.ai_handling_status == AIHandlingStatus.NOT_HANDLED:
                        ticket.ai_handling_status = AIHandlingStatus.AI_HANDLING
                    if conv.status in (ConversationStatus.OPEN, ConversationStatus.WAITING_FOR_AGENT):
                        conv.status = ConversationStatus.WAITING_FOR_CUSTOMER
            from app.automation.engine import dispatch

            await db.flush()
            if any(c.startswith("ticket #") and "created" in c for c in changes):
                await dispatch(db, org_id, "ticket.created", ticket_id=ticket.id)
            if any(c.startswith("handed off") for c in changes):
                await dispatch(db, org_id, "conversation.escalated", conversation_id=conv.id)
            channel = conv.channel
            await db.commit()
        if sent_message_id:
            from app.integrations.email_delivery import maybe_deliver

            maybe_deliver(channel, org_id, sent_message_id)
            await realtime.publish(
                org_id, "message.created", {"conversation_id": str(conv_id), "message_id": str(sent_message_id)}
            )
        await realtime.publish(org_id, "conversation.updated", {"id": str(conv_id), "ai": True})
        return {
            "persisted": {"sent_message_id": str(sent_message_id) if sent_message_id else None, "changes": changes},
            "_summary": "; ".join(changes) or "annotations and memory updated",
            "_trace": {"output": {"changes": changes}},
        }

    return conversation_persister


def make_auditor(execution_id: uuid.UUID):
    @traced("audit_logger")
    async def audit_logger(state: GraphState, config: RunnableConfig) -> dict:
        import time

        t0, started = time.perf_counter(), datetime.now(UTC)
        org_id = uuid.UUID(state["organization_id"])
        traces = state.get("traces") or []
        plan = state.get("plan") or {}
        in_tok = sum(t.get("input_tokens") or 0 for t in traces)
        out_tok = sum(t.get("output_tokens") or 0 for t in traces)
        cost = estimate_cost(in_tok, out_tok)
        provider = state.get("provider") or {}
        async with get_sessionmaker()() as db:
            ex = await db.get(AgentExecution, execution_id)
            finished = datetime.now(UTC)
            ex.finished_at = finished
            ex.duration_ms = int((finished - ex.started_at).total_seconds() * 1000)
            ex.status = (
                ExecutionStatus.FAILED
                if state.get("error")
                else ExecutionStatus.ESCALATED
                if plan.get("action") == "handoff"
                else ExecutionStatus.WAITING_APPROVAL
                if plan.get("action") == "await_approval"
                else ExecutionStatus.SUCCEEDED
            )
            ex.outcome = {
                "clarify": "clarified",
                "handoff": "escalated",
                "safe_reply": "blocked",
                "answer": "answered",
                "act": "resolved_with_data",
                "await_approval": "awaiting_approval",
                "acknowledge": "acknowledged",
            }.get(plan.get("action"), plan.get("action"))
            ex.outcome_reason = plan.get("reason")
            ex.error = state.get("error")
            ex.total_input_tokens, ex.total_output_tokens = in_tok, out_tok
            ex.estimated_cost_usd = Decimal(str(cost)) if cost is not None else Decimal("0")
            u = state.get("understanding") or {}
            ex.summary = {
                "intents": u.get("intents", []),
                "language": u.get("language"),
                "sentiment": state.get("sentiment"),
                "entities": state.get("entities") or [],
                "plan": plan,
                "clarification": state.get("clarification"),
                "reply": state.get("reply"),
                "quality": state.get("quality"),
                "suggested_reply": (state.get("reply") or {}).get("text")
                if plan.get("send_mode") == "suggest"
                else None,
                "provider": provider.get("provider"),
                "model": provider.get("model"),
                "fallback_reason": provider.get("fallback_reason"),
                "cost_known": cost is not None,
                "persisted": state.get("persisted"),
                "retrieval": {
                    k: (state.get("retrieval") or {}).get(k) for k in ("best_score", "threshold", "no_relevant_results")
                }
                | {
                    "sources": [
                        {
                            k: x[k]
                            for k in ("document_id", "document_title", "heading_path", "score", "semantic", "keyword")
                        }
                        for x in (state.get("retrieval") or {}).get("sources", [])
                    ]
                },
                "tool_results": [
                    {k: r[k] for k in ("tool", "status", "error", "approval_request_id", "tool_call_id")}
                    for r in state.get("tool_results") or []
                ],
                "handoff": handoff_summary(state) if plan.get("action") == "handoff" else None,
            }
            for seq, t in enumerate(traces, start=1):
                db.add(
                    AgentTrace(
                        organization_id=org_id,
                        execution_id=execution_id,
                        sequence=seq,
                        node=t["node"],
                        status=TraceStatus(t["status"]),
                        started_at=datetime.fromisoformat(t["started_at"]),
                        duration_ms=t["duration_ms"],
                        input_summary=t.get("input_summary") or {},
                        output=t.get("output") or {},
                        decision_summary=t.get("decision_summary"),
                        model_provider=t.get("model_provider"),
                        model_name=t.get("model_name"),
                        input_tokens=t.get("input_tokens") or 0,
                        output_tokens=t.get("output_tokens") or 0,
                        estimated_cost_usd=Decimal(
                            str(estimate_cost(t.get("input_tokens") or 0, t.get("output_tokens") or 0) or 0)
                        ),
                        error=t.get("error"),
                    )
                )
            db.add(
                AgentTrace(
                    organization_id=org_id,
                    execution_id=execution_id,
                    sequence=len(traces) + 1,
                    node="audit_logger",
                    status=TraceStatus.OK,
                    started_at=started,
                    duration_ms=int((time.perf_counter() - t0) * 1000),
                    decision_summary=f"Execution recorded ({len(traces) + 1} steps, {in_tok + out_tok} tokens)",
                )
            )
            # Observability: structured lines per node and per execution (ids, timing, tokens, model; no text).
            ids = {
                "organization_id": str(org_id),
                "conversation_id": state["conversation_id"],
                "execution_id": str(execution_id),
            }
            for t in traces:
                log.info(
                    "ai.node",
                    node=t["node"],
                    status=t["status"],
                    duration_ms=t["duration_ms"],
                    model_provider=t.get("model_provider"),
                    model=t.get("model_name"),
                    input_tokens=t.get("input_tokens") or 0,
                    output_tokens=t.get("output_tokens") or 0,
                    error=t.get("error"),
                    **ids,
                )
            log.info(
                "ai.execution",
                status=ex.status.value,
                outcome=ex.outcome,
                duration_ms=ex.duration_ms,
                input_tokens=in_tok,
                output_tokens=out_tok,
                estimated_cost_usd=float(ex.estimated_cost_usd or 0) if (ex.summary or {}).get("cost_known") else None,
                provider=provider.get("provider"),
                **ids,
            )
            await record_audit(
                db,
                organization_id=org_id,
                actor_type="ai",
                action=f"ai.execution.{ex.status.value}",
                entity_type="conversation",
                entity_id=state["conversation_id"],
                conversation_id=uuid.UUID(state["conversation_id"]),
                execution_id=execution_id,
                data={"outcome": ex.outcome, "reason": ex.outcome_reason, "provider": provider.get("provider")},
            )
            await db.commit()
        try:  # knowledge-gap signals are best effort: they must never break a customer reply
            from app.knowledge.gaps import record_gap_signals

            async with get_sessionmaker()() as db:
                if await record_gap_signals(db, state, execution_id):
                    await db.commit()
        except Exception as exc:  # noqa: BLE001
            log.warning("gap_signals_failed", error=f"{type(exc).__name__}: {exc}")
        await realtime.publish(
            org_id,
            "ai.execution.completed",
            {
                "conversation_id": state["conversation_id"],
                "execution_id": str(execution_id),
                "outcome": plan.get("action"),
            },
        )
        return {"_summary": f"Execution recorded ({len(traces) + 1} steps, {in_tok + out_tok} tokens)"}

    return audit_logger


async def run_message(
    organization_id: uuid.UUID, conversation_id: uuid.UUID, message_id: uuid.UUID, trigger: str = "inbound_message"
) -> uuid.UUID | None:
    lock = get_redis().lock(f"ai-lock:{conversation_id}", timeout=180, blocking_timeout=90)
    acquired = await lock.acquire()
    loaded = None
    try:
        loaded = await _load(organization_id, conversation_id, message_id, trigger)
        if loaded is None:
            return None
        state, execution_id, customer_id = loaded
        await realtime.publish(
            organization_id,
            "typing",
            {"conversation_id": str(conversation_id), "sender_type": "ai", "name": "AI assistant", "is_typing": True},
        )
        graph = build_graph(make_persister(execution_id), make_auditor(execution_id))
        config = {
            "configurable": {
                "session_factory": get_sessionmaker(),
                "organization_id": organization_id,
                "customer_id": customer_id,
                "execution_id": execution_id,
                "org_settings": state.pop("_org_settings", {}),
            }
        }
        try:
            await graph.ainvoke(state, config=config)
        except Exception as exc:  # graph-level failure: mark execution failed so it is visible
            log.exception("graph_failed", execution_id=str(execution_id))
            async with get_sessionmaker()() as db:
                ex = await db.get(AgentExecution, execution_id)
                ex.status, ex.error, ex.finished_at = (
                    ExecutionStatus.FAILED,
                    f"{type(exc).__name__}: {exc}",
                    datetime.now(UTC),
                )
                await db.commit()
        return execution_id
    finally:
        if loaded is not None:
            await realtime.publish(
                organization_id,
                "typing",
                {
                    "conversation_id": str(conversation_id),
                    "sender_type": "ai",
                    "name": "AI assistant",
                    "is_typing": False,
                },
            )
        if acquired:
            try:
                await lock.release()
            except Exception:  # noqa: BLE001 - lock may have expired
                pass
