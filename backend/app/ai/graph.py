"""The resolution graph (LangGraph).

Phase 3 implements understanding, memory, clarification and safe hand-off. Retrieval (Phase 4), tool
execution (Phase 4) and approvals/quality scoring (Phase 5) are explicit nodes that currently record a
`skipped` trace with the reason, so the execution timeline already shows the full pipeline shape.

Design notes
- One structured LLM call per message (in `intent_classifier`) returns intents, entities, sentiment and the
  normalized text together; the surrounding nodes validate, verify and decide deterministically. This keeps
  latency and cost to one call while every node still has its own trace and responsibility.
- Every node is wrapped by `traced`, which records duration, a concise decision summary and errors. A node
  error never crashes the run: later nodes see `error` and the planner hands off to a human.
"""

import operator
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated, Any, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph

from app.ai import followup as fu
from app.ai.entities import merge_entities, regex_entities, verify_entities
from app.ai.language import detect_language
from app.ai.normalize import detect_prompt_injection, normalize_text
from app.ai.policy import (
    DEFAULT_THRESHOLDS,
    NEEDS_ACTION,
    NEXT_STEPS,
    REQUIRED_ENTITY,
    URGENCY_TO_PRIORITY,
    Clarification,
)
from app.ai.providers import factory
from app.ai.providers.base import ReplyRequest, UnderstandingRequest
from app.ai.quality import evaluate_reply
from app.ai.schemas import Entity, Understanding

GRAPH_VERSION = "understanding-v1"


class GraphState(TypedDict, total=False):
    # inputs (loaded by the runtime before the graph starts)
    organization_id: str
    conversation_id: str
    message_id: str
    customer_id: str
    customer_name: str
    original_text: str
    handling_mode: str  # ai | copilot | human
    workspace_default_language: str
    enabled_languages: list[str]
    thresholds: dict
    history: list[dict]
    pending_question: dict | None
    entity_memory: dict
    customer_orders: list[dict]
    prior_customer_messages: int
    # produced by nodes
    normalized_hint: str
    injection_signals: list[str]
    language_guess: dict
    follow_up: dict
    understanding: dict
    provider: dict
    entities: list[dict]
    sentiment: str
    urgency: str
    priority: str
    escalation_signals: list[str]
    clarification: dict | None
    plan: dict
    reply: dict | None
    quality: dict | None
    persisted: dict
    error: str | None
    failed_node: str | None
    traces: Annotated[list[dict], operator.add]


Node = Callable[[GraphState, RunnableConfig], Awaitable[dict]]


def traced(name: str) -> Callable[[Node], Node]:
    def deco(fn: Node) -> Node:
        async def wrapper(state: GraphState, config: RunnableConfig) -> dict:
            started = datetime.now(UTC)
            t0 = time.perf_counter()
            if state.get("error") and name not in (
                "action_planner",
                "response_generator",
                "response_quality_evaluator",
                "conversation_persister",
                "audit_logger",
                "policy_validator",
            ):
                return {"traces": [_trace(name, started, 0, "skipped", "skipped after earlier error", {})]}
            try:
                out = await fn(state, config) or {}
                summary = out.pop("_summary", "")
                status = out.pop("_status", "ok")
                details = out.pop("_trace", {})
                ms = int((time.perf_counter() - t0) * 1000)
                return {**out, "traces": [_trace(name, started, ms, status, summary, details)]}
            except Exception as exc:  # noqa: BLE001 - recorded and handed off, never swallowed silently
                ms = int((time.perf_counter() - t0) * 1000)
                return {
                    "error": f"{type(exc).__name__}: {exc}",
                    "failed_node": name,
                    "traces": [
                        _trace(name, started, ms, "error", "node failed", {}, error=f"{type(exc).__name__}: {exc}")
                    ],
                }

        wrapper.__name__ = name
        return wrapper

    return deco


def _trace(node: str, started: datetime, ms: int, status: str, summary: str, details: dict, error: str | None = None):
    return {
        "node": node,
        "started_at": started.isoformat(),
        "duration_ms": ms,
        "status": status,
        "decision_summary": summary,
        "output": details.get("output", {}),
        "input_summary": details.get("input", {}),
        "model_provider": details.get("provider"),
        "model_name": details.get("model"),
        "input_tokens": details.get("input_tokens", 0),
        "output_tokens": details.get("output_tokens", 0),
        "fallback_reason": details.get("fallback_reason"),
        "error": error,
    }


# ------------------------------------------------------------------------------------------- nodes


@traced("message_normalizer")
async def message_normalizer(state: GraphState, config: RunnableConfig) -> dict:
    text = state["original_text"]
    quick = detect_language(text)
    hint = normalize_text(text, language=quick.code)
    signals = detect_prompt_injection(text)
    return {
        "normalized_hint": hint,
        "injection_signals": signals,
        "_summary": ("Prompt-injection pattern flagged; treated as data. " if signals else "")
        + f"Cleaned text: {hint[:120]}",
        "_trace": {"output": {"normalized_hint": hint, "injection_signals": signals}},
    }


@traced("language_detector")
async def language_detector(state: GraphState, config: RunnableConfig) -> dict:
    g = detect_language(state["original_text"], default=state.get("workspace_default_language", "en"))
    guess = {"code": g.code, "confidence": g.confidence, "is_mixed": g.is_mixed, "evidence": g.evidence}
    return {
        "language_guess": guess,
        "_summary": f"Detected {g.code} ({g.confidence:.0%}){' mixed' if g.is_mixed else ''}",
        "_trace": {"output": guess},
    }


@traced("context_retriever")
async def context_retriever(state: GraphState, config: RunnableConfig) -> dict:
    res = fu.resolve_follow_up(
        state["original_text"], pending=state.get("pending_question"), memory=state.get("entity_memory") or {}
    )
    out = {
        "is_follow_up": res.is_follow_up,
        "affirmed": res.affirmed,
        "chosen_candidate": res.chosen_candidate,
        "refers_to_previous_issue": res.refers_to_previous_issue,
        "claims_already_provided": res.claims_already_provided,
        "notes": res.notes,
    }
    n_hist = len(state.get("history") or [])
    pend = state.get("pending_question")
    return {
        "follow_up": out,
        "_summary": f"{n_hist} prior messages; "
        + (f"pending question about {pend.get('entity') or pend.get('intent')}; " if pend else "")
        + ("; ".join(res.notes) if res.notes else "no follow-up signals"),
        "_trace": {"input": {"history_messages": n_hist, "pending_question": pend}, "output": out},
    }


def reconcile_understanding(
    u: Understanding, *, follow_up: dict, pending: dict | None, memory: dict, language_guess: dict
) -> dict:
    """Deterministic post-processing of the model's understanding (shared with the eval runner)."""
    intents = [i.model_dump() for i in u.intents]
    labels = {i["label"] for i in intents}
    is_follow_up = u.is_follow_up
    # An answer to our question continues that intent; it is not a new inquiry.
    if follow_up.get("is_follow_up") and pending and pending.get("intent"):
        strong_new = [
            i for i in intents if i["score"] >= 0.8 and i["label"] not in (pending["intent"], "general_inquiry")
        ]
        if not strong_new:
            prev_score = max((i["score"] for i in intents if i["label"] == pending["intent"]), default=0)
            intents = [i for i in intents if i["label"] != pending["intent"]]
            intents.insert(0, {"label": pending["intent"], "score": max(0.7, prev_score)})
            is_follow_up = True
    if follow_up.get("refers_to_previous_issue") and not labels - {"complaint", "general_inquiry"}:
        for prev in memory.get("last_intents", [])[:2]:
            if prev not in {i["label"] for i in intents}:
                intents.append({"label": prev, "score": 0.65})
        is_follow_up = True
    # Script-based detection is near-certain; otherwise trust the model.
    language = u.language
    if language_guess.get("confidence", 0) >= 0.9 and language_guess.get("code") != language:
        language = language_guess["code"]
    out = u.model_dump()
    out.update(intents=intents, is_follow_up=is_follow_up, language=language)
    if is_follow_up and intents and (not u.summary or "clarification" in u.summary.lower()):
        out["summary"] = memory.get("summary") or f"Customer reports {intents[0]['label'].replace('_', ' ')}."
    return out


@traced("intent_classifier")
async def intent_classifier(state: GraphState, config: RunnableConfig) -> dict:
    req = UnderstandingRequest(
        original_text=state["original_text"],
        normalized_hint=state.get("normalized_hint", ""),
        language_hint=state.get("language_guess", {}).get("code", "en"),
        history=state.get("history") or [],
        pending_question=state.get("pending_question"),
        entity_memory=state.get("entity_memory") or {},
        customer_orders=[
            f"{o['order_number']} ({o['status']}, placed {o['placed_at'][:10]})"
            for o in state.get("customer_orders") or []
        ],
    )
    u, meta = await factory.understand(req)
    understanding = reconcile_understanding(
        u,
        follow_up=state.get("follow_up") or {},
        pending=state.get("pending_question"),
        memory=state.get("entity_memory") or {},
        language_guess=state.get("language_guess") or {},
    )
    intents = understanding["intents"]
    u.is_follow_up = understanding["is_follow_up"]
    usage = meta.usage
    top = intents[0] if intents else None
    return {
        "understanding": understanding,
        "provider": meta.model_dump(),
        "_summary": (f"Intent: {top['label']} ({top['score']:.2f})" if top else "No clear intent")
        + (f" + {', '.join(i['label'] for i in intents[1:3])}" if len(intents) > 1 else "")
        + (" · follow-up" if u.is_follow_up else "")
        + (f" · fallback: {meta.provider}" if meta.fallback_reason else ""),
        "_trace": {
            "provider": meta.provider,
            "model": meta.model,
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "fallback_reason": meta.fallback_reason,
            "output": {
                "intents": intents,
                "language": u.language,
                "is_follow_up": u.is_follow_up,
                "wants_human": u.wants_human,
            },
        },
    }


@traced("entity_extractor")
async def entity_extractor(state: GraphState, config: RunnableConfig) -> dict:
    deps = config["configurable"]
    u = state["understanding"]
    llm_entities = [Entity(**e) for e in u.get("entities", [])]
    merged = merge_entities(llm_entities, regex_entities(state["original_text"]))
    fol = state.get("follow_up") or {}
    sources = ["message"] * len(merged)
    if fol.get("chosen_candidate") and not any(e.normalized == fol["chosen_candidate"] for e in merged):
        pend = state.get("pending_question") or {}
        merged.append(
            Entity(
                type=pend.get("entity") or "order_id", value=fol["chosen_candidate"], normalized=fol["chosen_candidate"]
            )
        )
        sources.append("pending_question")
    async with deps["session_factory"]() as db:
        verified = []
        for e, src in zip(merged, sources, strict=True):
            verified += await verify_entities(
                db, organization_id=deps["organization_id"], customer_id=deps["customer_id"], entities=[e], source=src
            )
    rows = [v.model_dump() for v in verified]
    ok = [r for r in rows if r["verified"]]
    bad = [r for r in rows if not r["verified"] and r["type"] in ("order_id", "subscription_id", "transaction_id")]
    return {
        "entities": rows,
        "_summary": f"{len(rows)} entities; verified: {', '.join(r['normalized'] for r in ok) or 'none'}"
        + (
            f"; unverified: {', '.join(r['normalized'] + ' (' + (r['reason'] or '') + ')' for r in bad)}" if bad else ""
        ),
        "_trace": {"output": {"entities": rows}},
    }


@traced("sentiment_analyzer")
async def sentiment_analyzer(state: GraphState, config: RunnableConfig) -> dict:
    u = state["understanding"]
    fol = state.get("follow_up") or {}
    signals: list[str] = []
    sentiment, urgency = u.get("sentiment", "neutral"), u.get("urgency", "normal")
    if u.get("wants_human"):
        signals.append("customer requested a human")
    if fol.get("refers_to_previous_issue"):
        signals.append("repeated complaint about an earlier issue")
        if sentiment in ("negative", "highly_frustrated"):
            urgency = "high" if urgency in ("low", "normal") else urgency
    if (state.get("prior_customer_messages") or 0) >= 4 and not u.get("is_follow_up"):
        signals.append("long unresolved conversation")
    if sentiment == "highly_frustrated":
        signals.append("highly frustrated customer")
    if state.get("injection_signals"):
        signals.append("possible prompt injection")
    labels = [i["label"] for i in u.get("intents", [])]
    if "duplicate_payment" in labels and urgency in ("low", "normal"):
        urgency = "high"
    priority = URGENCY_TO_PRIORITY[urgency].value
    return {
        "sentiment": sentiment,
        "urgency": urgency,
        "priority": priority,
        "escalation_signals": signals,
        "_summary": f"Sentiment {sentiment}, urgency {urgency}"
        + (f"; signals: {', '.join(signals)}" if signals else ""),
        "_trace": {"output": {"sentiment": sentiment, "urgency": urgency, "signals": signals}},
    }


def _order_label(o: dict) -> str:
    return f"{o['order_number']} ({o['status'].replace('_', ' ')}, {o['placed_at'][:10]})"


@traced("ambiguity_detector")
async def ambiguity_detector(state: GraphState, config: RunnableConfig) -> dict:
    u = state["understanding"]
    th = {**DEFAULT_THRESHOLDS, **(state.get("thresholds") or {})}
    intents = u.get("intents", [])
    top = intents[0] if intents else None
    entities = state.get("entities") or []
    memory = state.get("entity_memory") or {}
    pending = state.get("pending_question") or {}
    clar: Clarification | None = None
    memory_entities: list[dict] = []

    if u.get("wants_human") or (state.get("injection_signals") and not top):
        return {"clarification": None, "_summary": "No clarification: routing decided by request type"}
    if not top or top["score"] < th["intent_min"]:
        clar = Clarification(reason="unknown_intent", intent=None)
    else:
        needed = REQUIRED_ENTITY.get(top["label"])
        if needed:
            have_verified = [e for e in entities if e["type"] in needed and e["verified"]]
            have_unverified = [e for e in entities if e["type"] in needed and not e["verified"]]
            remembered = {t: memory.get("verified", {}).get(t) for t in needed if memory.get("verified", {}).get(t)}
            if have_verified:
                clar = None
            elif have_unverified:
                clar = Clarification(
                    reason="unverified_entity",
                    intent=top["label"],
                    entity=have_unverified[0]["type"],
                    candidates=[have_unverified[0]["normalized"]],
                    candidate_labels=[have_unverified[0]["normalized"]],
                )
            elif remembered:
                # Already provided (and verified) earlier in this conversation: never ask again.
                clar = None
                memory_entities = [
                    {
                        "type": t,
                        "value": v,
                        "normalized": v,
                        "verified": True,
                        "source": "memory",
                        "reason": "verified earlier in this conversation",
                        "record_id": None,
                    }
                    for t, v in remembered.items()
                ]
            elif "order_id" in needed:
                orders = state.get("customer_orders") or []
                recent = orders[:4]
                if len(recent) == 1:
                    clar = Clarification(
                        reason="confirm",
                        intent=top["label"],
                        entity="order_id",
                        candidates=[recent[0]["order_number"]],
                        candidate_labels=[_order_label(recent[0])],
                    )
                elif recent:
                    clar = Clarification(
                        reason="choose_candidate",
                        intent=top["label"],
                        entity="order_id",
                        candidates=[o["order_number"] for o in recent],
                        candidate_labels=[_order_label(o) for o in recent],
                    )
                else:
                    clar = Clarification(reason="missing_entity", intent=top["label"], entity="order_id")
            else:
                clar = Clarification(reason="missing_entity", intent=top["label"], entity=needed[0])

    attempts = 0
    if clar and pending and pending.get("intent") == clar.intent and pending.get("entity") == clar.entity:
        attempts = int(pending.get("attempts", 1))
    if clar and attempts >= th["max_clarifications"]:
        return {
            "clarification": None,
            "escalation_signals": [*(state.get("escalation_signals") or []), "repeated clarification without progress"],
            "_summary": f"Asked {attempts}× already without progress — escalate instead of asking again",
        }
    data = None if clar is None else {**clar.__dict__, "attempts": attempts + 1}
    extra = {"entities": [*entities, *memory_entities]} if memory_entities else {}
    return {
        "clarification": data,
        **extra,
        "_summary": "No clarification needed"
        if clar is None
        else f"Clarify: {clar.reason}" + (f" ({clar.entity})" if clar.entity else ""),
        "_trace": {"output": {"clarification": data}},
    }


@traced("knowledge_retriever")
async def knowledge_retriever(state: GraphState, config: RunnableConfig) -> dict:
    return {"_status": "skipped", "_summary": "Knowledge base retrieval is not enabled yet (Phase 4)"}


@traced("action_planner")
async def action_planner(state: GraphState, config: RunnableConfig) -> dict:
    mode = state.get("handling_mode", "copilot")
    u = state.get("understanding") or {}
    intents = [i["label"] for i in u.get("intents", [])]
    signals = state.get("escalation_signals") or []
    if state.get("error"):
        plan = {"action": "handoff", "reason": f"Automatic processing failed at {state.get('failed_node')}"}
    elif state.get("injection_signals") and not intents:
        plan = {
            "action": "safe_reply",
            "reason": "Message tries to change assistant instructions; no support request found",
        }
    elif u.get("wants_human"):
        plan = {"action": "handoff", "reason": "Customer asked for a human"}
    elif "repeated clarification without progress" in signals:
        plan = {"action": "handoff", "reason": "Clarification failed repeatedly"}
    elif "highly frustrated customer" in signals and "repeated complaint about an earlier issue" in signals:
        plan = {"action": "handoff", "reason": "Repeated complaint from a highly frustrated customer"}
    elif state.get("clarification"):
        plan = {"action": "clarify", "reason": f"Missing information: {state['clarification']['reason']}"}
    elif any(i in NEEDS_ACTION for i in intents) or intents:
        plan = {
            "action": "handoff",
            "reason": "Understood the request; resolving it needs knowledge or account actions not automated yet",
        }
    else:
        plan = {"action": "clarify", "reason": "No actionable intent"}
    plan["tool_calls"] = []  # Phase 4 adds tool planning
    plan["send_mode"] = {"ai": "send", "copilot": "suggest", "human": "none"}[mode]
    return {"plan": plan, "_summary": f"{plan['action']}: {plan['reason']} (mode {mode})", "_trace": {"output": plan}}


@traced("policy_validator")
async def policy_validator(state: GraphState, config: RunnableConfig) -> dict:
    plan = state.get("plan") or {}
    unverified_used = [
        e
        for e in (state.get("entities") or [])
        if not e["verified"] and e["type"] in ("order_id", "subscription_id", "transaction_id")
    ]
    checks = {
        "state_changing_tool_calls": len(plan.get("tool_calls", [])),
        "unverified_identifiers_present": [e["normalized"] for e in unverified_used],
        "result": "allowed",
    }
    return {
        "_summary": "No state-changing actions proposed; unverified identifiers will not be acted on"
        if unverified_used
        else "No state-changing actions proposed",
        "_trace": {"output": checks},
    }


@traced("tool_executor")
async def tool_executor(state: GraphState, config: RunnableConfig) -> dict:
    return {"_status": "skipped", "_summary": "No tools executed (tool registry arrives in Phase 4)"}


@traced("human_approval")
async def human_approval(state: GraphState, config: RunnableConfig) -> dict:
    return {"_status": "skipped", "_summary": "No approval required (no sensitive actions planned)"}


@traced("response_generator")
async def response_generator(state: GraphState, config: RunnableConfig) -> dict:
    plan = state.get("plan") or {}
    if plan.get("send_mode") == "none":
        return {"reply": None, "_status": "skipped", "_summary": "Human mode: no AI reply drafted"}
    u = state.get("understanding") or {}
    lang = u.get("language") or state.get("workspace_default_language", "en")
    enabled = state.get("enabled_languages") or [lang]
    if lang not in enabled:
        lang = state.get("workspace_default_language", "en")
    kind = {"clarify": "clarify", "safe_reply": "safe_reply"}.get(plan.get("action"), "handoff")
    req = ReplyRequest(
        kind=kind,
        language=lang,
        customer_name=state.get("customer_name", ""),
        understanding_summary=u.get("summary", ""),
        clarification=state.get("clarification"),
        handoff_reason=plan.get("reason"),
        latest_customer_text=state["original_text"],
    )
    reply, meta = await factory.reply(req)
    return {
        "reply": {"text": reply.text, "language": reply.language, "kind": kind},
        "_summary": f"Drafted {kind} reply in {reply.language}",
        "_trace": {
            "provider": meta.provider,
            "model": meta.model,
            "input_tokens": meta.usage.input_tokens,
            "output_tokens": meta.usage.output_tokens,
            "fallback_reason": meta.fallback_reason,
            "output": {"text": reply.text},
        },
    }


@traced("response_quality_evaluator")
async def response_quality_evaluator(state: GraphState, config: RunnableConfig) -> dict:
    reply = state.get("reply")
    if not reply:
        return {"quality": None, "_status": "skipped", "_summary": "No reply to evaluate"}
    result = evaluate_reply(
        reply["text"],
        expected_language=reply["language"],
        tool_calls_executed=0,
        clarification=state.get("clarification"),
    )
    return {
        "quality": result,
        "_summary": f"{result['outcome'].upper()} ({result['score']:.2f})"
        + (f" — failed: {', '.join(result['failed_checks'])}" if result["failed_checks"] else ""),
        "_trace": {"output": result},
    }


def build_graph(persister: Node, auditor: Node):
    g = StateGraph(GraphState)
    for name, fn in [
        ("message_normalizer", message_normalizer),
        ("language_detector", language_detector),
        ("context_retriever", context_retriever),
        ("intent_classifier", intent_classifier),
        ("entity_extractor", entity_extractor),
        ("sentiment_analyzer", sentiment_analyzer),
        ("ambiguity_detector", ambiguity_detector),
        ("knowledge_retriever", knowledge_retriever),
        ("action_planner", action_planner),
        ("policy_validator", policy_validator),
        ("tool_executor", tool_executor),
        ("human_approval", human_approval),
        ("response_generator", response_generator),
        ("response_quality_evaluator", response_quality_evaluator),
        ("conversation_persister", persister),
        ("audit_logger", auditor),
    ]:
        g.add_node(name, fn)
    chain = [
        "message_normalizer",
        "language_detector",
        "context_retriever",
        "intent_classifier",
        "entity_extractor",
        "sentiment_analyzer",
        "ambiguity_detector",
    ]
    g.add_edge(START, chain[0])
    for a, b in zip(chain, chain[1:], strict=False):
        g.add_edge(a, b)
    # Clarifications skip retrieval; everything else retrieves knowledge before planning.
    g.add_conditional_edges(
        "ambiguity_detector",
        lambda s: "action_planner" if s.get("clarification") or s.get("error") else "knowledge_retriever",
        ["action_planner", "knowledge_retriever"],
    )
    g.add_edge("knowledge_retriever", "action_planner")
    g.add_edge("action_planner", "policy_validator")
    g.add_conditional_edges(
        "policy_validator",
        lambda s: "tool_executor" if (s.get("plan") or {}).get("tool_calls") else "response_generator",
        ["tool_executor", "response_generator"],
    )
    g.add_edge("tool_executor", "human_approval")
    g.add_edge("human_approval", "response_generator")
    g.add_edge("response_generator", "response_quality_evaluator")
    g.add_edge("response_quality_evaluator", "conversation_persister")
    g.add_edge("conversation_persister", "audit_logger")
    g.add_edge("audit_logger", END)
    return g.compile()


def handoff_summary(state: GraphState) -> dict[str, Any]:
    u = state.get("understanding") or {}
    intents = [i["label"] for i in u.get("intents", [])]
    return {
        "issue": u.get("summary") or "See conversation",
        "intents": intents,
        "entities": [
            {k: e[k] for k in ("type", "normalized", "verified", "reason")} for e in state.get("entities") or []
        ],
        "sentiment": state.get("sentiment"),
        "language": u.get("language"),
        "reason": (state.get("plan") or {}).get("reason"),
        "recent_messages": (state.get("history") or [])[-6:]
        + [{"role": "customer", "text": state.get("original_text")}],
        "previous_actions": (state.get("entity_memory") or {}).get("actions", [])[-5:],
        "retrieved_sources": [],
        "suggested_next_steps": [NEXT_STEPS[i] for i in intents if i in NEXT_STEPS][:3],
    }


__all__ = ["GRAPH_VERSION", "GraphState", "Understanding", "build_graph", "handoff_summary"]
