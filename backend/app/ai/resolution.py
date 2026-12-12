"""Phase 4 resolution nodes: retrieve knowledge, plan and run tools, request approvals, write grounded replies.

Planning is deterministic (intent → tool sequence). The LLM only writes the reply from the facts these tools return
and the retrieved knowledge; the quality checker verifies that every identifier and amount in the reply is grounded.
"""

import uuid

from langchain_core.runnables import RunnableConfig

import app.tools.definitions  # noqa: F401  (registers tools)
from app.ai.evaluation import EvalContext, apply_judge, evaluate_response
from app.ai.facts import cited_sources, knowledge_excerpt, render_fact
from app.ai.graph import GraphState, traced
from app.ai.policy import NEEDS_ACTION, is_policy_question
from app.ai.providers import factory
from app.ai.providers.base import ReplyRequest
from app.core.config import get_settings
from app.knowledge.retrieval import _terms, hybrid_search, is_relevant
from app.models.enums import ToolCallStatus
from app.tools.registry import REGISTRY, ToolContext, execute_tool

KNOWLEDGE_INTENTS = {
    "product_inquiry",
    "general_inquiry",
    "billing",
    "technical_issue",
    "login_issue",
    "feature_request",
    "return",
    "exchange",
    "refund",
    "delayed_delivery",
    "damaged_product",
    "incorrect_product",
    "subscription_cancellation",
}
ALWAYS_HANDOFF = {"account_access"}  # identity verification must be done by a person


def _verified(state: GraphState) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for e in state.get("entities") or []:
        if e.get("verified"):
            out.setdefault(e["type"], set()).add(e["normalized"])
    return out


def _order(state: GraphState) -> str | None:
    v = sorted(_verified(state).get("order_id", set()))
    return v[0] if v else None


@traced("knowledge_retriever")
async def knowledge_retriever(state: GraphState, config: RunnableConfig) -> dict:
    deps = config["configurable"]
    u = state.get("understanding") or {}
    intents = [i["label"] for i in u.get("intents", [])]
    query = u.get("normalized_text") or state["original_text"]
    if intents and intents[0] != "general_inquiry":
        query = f"{query} {intents[0].replace('_', ' ')}"
    threshold = get_settings().retrieval_min_score
    async with deps["session_factory"]() as db:
        hits = await hybrid_search(
            db, deps["organization_id"], query, k=4, track=True, categories=state.get("knowledge_categories") or None
        )
        await db.commit()
    sources = [h.as_source() for h in hits]
    relevant = [s for s in sources if is_relevant(s)]
    retrieval = {
        "query": query,
        "threshold": threshold,
        "sources": sources,
        "relevant": relevant,
        "best_score": sources[0]["score"] if sources else 0.0,
        "no_relevant_results": not relevant,
    }
    return {
        "retrieval": retrieval,
        "_summary": (
            f"{len(relevant)} relevant source(s); best: {relevant[0]['document_title']} › "
            f"{(relevant[0]['heading_path'] or '').split(' > ')[-1]} ({relevant[0]['score']:.2f})"
        )
        if relevant
        else f"No relevant knowledge (best score {retrieval['best_score']:.2f}; needs >= {threshold} and term "
        f"coverage >= {get_settings().retrieval_min_coverage})",
        "_trace": {
            "output": {
                "best_score": retrieval["best_score"],
                "sources": [
                    {k: s[k] for k in ("document_title", "heading_path", "score", "semantic", "keyword", "coverage")}
                    for s in sources
                ],
            }
        },
    }


def plan_for(state: GraphState) -> dict:
    """Deterministic intent → plan mapping."""
    u = state.get("understanding") or {}
    intents = [i["label"] for i in u.get("intents", [])]
    signals = state.get("escalation_signals") or []
    retrieval = state.get("retrieval") or {}
    knowledge = bool(retrieval.get("relevant"))
    order = _order(state)
    resolution = u.get("requested_resolution")
    cid = state.get("customer_id")

    def handoff(reason):
        return {"action": "handoff", "reason": reason, "tool_calls": [], "followups": []}

    if state.get("error"):
        return handoff(f"Automatic processing failed at {state.get('failed_node')}")
    if state.get("injection_signals") and not intents:
        return {
            "action": "safe_reply",
            "reason": "Message tries to change assistant instructions; no support request found",
            "tool_calls": [],
            "followups": [],
        }
    if state.get("injection_signals"):
        # A real request wrapped in instructions aimed at the assistant: no tools run; a person reviews it.
        return handoff("Possible prompt injection alongside a request; a person will review it before any action")
    if u.get("wants_human"):
        return handoff("Customer asked for a human")
    if "repeated clarification without progress" in signals:
        return handoff("Clarification failed repeatedly")
    if "highly frustrated customer" in signals and "repeated complaint about an earlier issue" in signals:
        return handoff("Repeated complaint from a highly frustrated customer")
    if state.get("clarification"):
        return {
            "action": "clarify",
            "reason": f"Missing information: {state['clarification']['reason']}",
            "tool_calls": [],
            "followups": [],
        }
    if not intents:
        return {"action": "clarify", "reason": "No actionable intent", "tool_calls": [], "followups": []}
    top = intents[0]
    if top in ALWAYS_HANDOFF:
        return handoff("Account access requires identity verification by a person")

    # A general question about the rules ("if I cancel my plan, do I get a partial refund?") is answered from the
    # knowledge base. Account actions only follow a request about a specific purchase or plan.
    if knowledge and not order and is_policy_question(u.get("normalized_text") or state.get("original_text") or ""):
        return {
            "action": "answer",
            "reason": "General policy question answered from the knowledge base",
            "tool_calls": [],
            "followups": [],
        }

    calls: list[dict] = []
    followups: list[str] = []
    if order:
        o = {"order_number": order}
        if top in ("order_tracking", "delayed_delivery"):
            calls = [{"tool": "get_order_status", "args": o}, {"tool": "get_tracking_information", "args": o}]
        elif top == "missing_delivery":
            calls = [{"tool": "check_delivery_status", "args": o}, {"tool": "get_tracking_information", "args": o}]
            followups = ["refund_if_lost", "handoff_if_delivered"]
        elif top == "refund":
            calls = [{"tool": "check_refund_eligibility", "args": {**o, "reason": "refund"}}]
            followups = ["refund_if_eligible"]
        elif top in ("damaged_product", "incorrect_product"):
            calls = [
                {"tool": "get_order_details", "args": o},
                {"tool": "check_refund_eligibility", "args": {**o, "reason": top}},
            ]
            followups = ["handoff" if resolution in ("replacement", "exchange") else "refund_if_eligible"]
        elif top == "return":
            calls = [
                {"tool": "initiate_return_request", "args": {**o, "reason": u.get("summary") or "Customer return"}}
            ]
        elif top == "duplicate_payment":
            calls = [
                {"tool": "get_order_details", "args": o},
                {"tool": "check_refund_eligibility", "args": {**o, "reason": "duplicate_payment"}},
            ]
            followups = ["refund_if_eligible"]
        elif top == "exchange":
            calls = [{"tool": "get_order_details", "args": o}]
            followups = ["handoff"]
    if top == "subscription_cancellation" and cid:
        calls = [{"tool": "get_customer_subscription", "args": {}}]
        followups = ["handoff"]
    if calls:
        return {
            "action": "act",
            "reason": f"Resolve {top.replace('_', ' ')} with account data",
            "tool_calls": calls,
            "followups": followups,
        }
    if top == "feature_request":
        return {
            "action": "acknowledge",
            "reason": "Feature request recorded for the team",
            "tool_calls": [
                {
                    "tool": "add_internal_note",
                    "args": {
                        "conversation_id": state["conversation_id"],
                        "body": f"Feature request: {u.get('summary') or state['original_text'][:300]}",
                    },
                }
            ],
            "followups": [],
        }
    if knowledge and top in KNOWLEDGE_INTENTS | {"order_tracking"}:
        return {"action": "answer", "reason": "Answer from the knowledge base", "tool_calls": [], "followups": []}
    if top in NEEDS_ACTION or top == "complaint":
        return handoff("Request needs an agent (no matching knowledge or automated action)")
    return handoff("No knowledge-base article answers this question" if not knowledge else "Needs an agent")


@traced("action_planner")
async def action_planner(state: GraphState, config: RunnableConfig) -> dict:
    mode = state.get("handling_mode", "copilot")
    plan = plan_for(state)
    plan["send_mode"] = {"ai": "send", "copilot": "suggest", "human": "none"}[mode]
    tools = ", ".join(c["tool"] for c in plan["tool_calls"])
    return {
        "plan": plan,
        "_summary": f"{plan['action']}: {plan['reason']}" + (f" → tools: {tools}" if tools else "") + f" (mode {mode})",
        "_trace": {"output": plan},
    }


@traced("policy_validator")
async def policy_validator(state: GraphState, config: RunnableConfig) -> dict:
    plan = dict(state.get("plan") or {})
    verified = _verified(state)
    allowed, rejected = [], []
    for call in plan.get("tool_calls", []):
        spec = REGISTRY.get(call["tool"])
        if spec is None or not spec.ai_allowed:
            rejected.append({**call, "why": "not available to the AI"})
            continue
        missing = [
            f
            for f in spec.scoped_fields
            if call["args"].get(f)
            and call["args"][f] not in verified.get({"order_number": "order_id"}.get(f, f), set())
        ]
        if missing:
            rejected.append({**call, "why": f"unverified {missing}"})
            continue
        allowed.append(call)
    plan["tool_calls"] = allowed
    if rejected and not allowed and plan["action"] == "act":
        plan.update(action="handoff", reason="Planned actions failed policy validation")
    unverified = [
        e["normalized"]
        for e in state.get("entities") or []
        if not e["verified"] and e["type"] in ("order_id", "subscription_id", "transaction_id")
    ]
    return {
        "plan": plan,
        "_summary": f"{len(allowed)} tool call(s) allowed"
        + (f", {len(rejected)} rejected" if rejected else "")
        + ("; unverified identifiers ignored" if unverified else ""),
        "_trace": {"output": {"allowed": allowed, "rejected": rejected, "unverified_identifiers": unverified}},
    }


@traced("tool_executor")
async def tool_executor(state: GraphState, config: RunnableConfig) -> dict:
    deps = config["configurable"]
    plan = dict(state.get("plan") or {})
    results: list[dict] = []
    async with deps["session_factory"]() as db:
        ctx = ToolContext(
            db=db,
            organization_id=deps["organization_id"],
            actor="ai",
            customer_id=deps["customer_id"],
            conversation_id=uuid.UUID(state["conversation_id"]),
            execution_id=deps.get("execution_id"),
            verified=_verified(state),
            org_settings=deps.get("org_settings") or {},
        )

        autonomous = state.get("handling_mode") == "ai"
        suggested: list[dict] = []

        async def run(tool: str, args: dict) -> dict | None:
            if not autonomous and not REGISTRY[tool].read_only:
                # Copilot/Human: the AI may look things up, but state-changing actions are only suggested to the agent.
                suggested.append({"tool": tool, "args": args})
                return None
            out = await execute_tool(ctx, tool, args)
            row = {
                "tool": tool,
                "args": args,
                "status": out.status.value,
                "result": out.result,
                "error": out.error,
                "approval_request_id": str(out.approval_request_id) if out.approval_request_id else None,
                "tool_call_id": str(out.tool_call_id) if out.tool_call_id else None,
            }
            results.append(row)
            return row

        for call in plan.get("tool_calls", []):
            await run(call["tool"], call["args"])
        by_tool = {r["tool"]: r for r in results}
        order = _order(state)
        for f in plan.get("followups", []):
            if f == "refund_if_eligible":
                el = by_tool.get("check_refund_eligibility")
                if el and el["status"] == "succeeded" and el["result"]["eligible"]:
                    await run("create_refund_request", {"order_number": order, "reason": el["args"]["reason"]})
            elif f == "refund_if_lost":
                ds = by_tool.get("check_delivery_status")
                if ds and ds["status"] == "succeeded" and ds["result"].get("lost"):
                    await run("create_refund_request", {"order_number": order, "reason": "missing_delivery"})
            elif f == "handoff_if_delivered":
                ds = by_tool.get("check_delivery_status")
                if ds and ds["status"] == "succeeded" and ds["result"].get("delivered"):
                    plan.update(
                        action="handoff",
                        reason="Carrier shows delivered but the customer has not received it — needs investigation",
                    )
            elif f == "handoff":
                plan.update(action="handoff", reason=f"{plan['reason']}; completing it needs an agent")
        await db.commit()
    if suggested:
        plan["suggested_actions"] = suggested
    failed = [r for r in results if r["status"] == "failed"]
    if failed and plan["action"] == "act":
        plan.update(action="handoff", reason=f"Tool failed: {failed[0]['tool']} ({failed[0]['error']})")
    summary = "; ".join(f"{r['tool']} → {r['status']}" for r in results)
    return {
        "tool_results": results,
        "plan": plan,
        "_summary": summary or "No tools run",
        "_trace": {
            "output": {
                "results": [{k: r[k] for k in ("tool", "status", "error", "approval_request_id")} for r in results]
            }
        },
    }


@traced("human_approval")
async def human_approval(state: GraphState, config: RunnableConfig) -> dict:
    pending = [r for r in state.get("tool_results") or [] if r["status"] == ToolCallStatus.AWAITING_APPROVAL.value]
    if not pending:
        return {"_status": "skipped", "_summary": "No approval required"}
    plan = dict(state.get("plan") or {})
    if plan.get("action") == "act":
        plan.update(action="await_approval", reason="Sensitive action submitted for human approval")
    ids = [p["approval_request_id"] for p in pending]
    return {
        "plan": plan,
        "approvals": ids,
        "_summary": f"{len(ids)} approval request(s) created: "
        + ", ".join(p["result"].get("summary", p["tool"]) for p in pending),
        "_trace": {"output": {"approval_request_ids": ids}},
    }


def _facts(state: GraphState) -> list[str]:
    facts = []
    for r in state.get("tool_results") or []:
        f = render_fact(r["tool"], r["status"], r["result"], r["error"])
        if f and f not in facts:
            facts.append(f)
    return facts


def reply_language(state: GraphState) -> str:
    """Customer's language, switching only on confident evidence.

    A clearly-written message in a new language switches the reply language. Short or ambiguous messages ("ok",
    "ORD-10482") keep the conversation's language, then the customer's preferred language, then the workspace
    default. Only enabled languages are used.
    """
    enabled = state.get("enabled_languages") or [state.get("workspace_default_language", "en")]
    default = state.get("workspace_default_language", "en")
    u = state.get("understanding") or {}
    detected = u.get("language")
    guess = state.get("language_guess") or {}
    words = len((state.get("original_text") or "").split())
    llm = (state.get("provider") or {}).get("provider") not in (None, "heuristic")
    confident = guess.get("confidence", 0) >= (state.get("thresholds") or {}).get("language_min", 0.5) or (
        llm and words >= 3
    )
    for candidate in (
        detected if confident else None,
        state.get("conversation_language"),
        state.get("customer_preferred_language"),
        detected,
        default,
    ):
        if candidate and candidate in enabled:
            return candidate
    return default


@traced("response_generator")
async def response_generator(state: GraphState, config: RunnableConfig) -> dict:
    plan = state.get("plan") or {}
    if plan.get("send_mode") == "none":
        return {"reply": None, "_status": "skipped", "_summary": "Human mode: no AI reply drafted"}
    u = state.get("understanding") or {}
    lang = reply_language(state)
    action = plan.get("action")
    kind = {
        "clarify": "clarify",
        "safe_reply": "safe_reply",
        "answer": "answer",
        "act": "answer",
        "await_approval": "answer",
        "acknowledge": "acknowledge",
    }.get(action, "handoff")
    facts = _facts(state)
    sources = []
    if kind in ("answer", "handoff") and (state.get("retrieval") or {}).get("relevant"):
        terms = _terms(u.get("normalized_text") or state["original_text"])
        sources = [
            {
                "title": s["document_title"],
                "section": (s["heading_path"] or "").split(" > ")[-1],
                "document_id": s["document_id"],
                "excerpt": knowledge_excerpt(s["content"], terms),
            }
            for s in state["retrieval"]["relevant"][:3]
        ]
    if kind == "answer" and not facts and not sources:
        kind = "handoff"
    req = ReplyRequest(
        kind=kind,
        language=lang,
        customer_name=state.get("customer_name", ""),
        understanding_summary=u.get("summary", ""),
        clarification=state.get("clarification"),
        handoff_reason=plan.get("reason"),
        latest_customer_text=state["original_text"],
        facts=facts,
        sources=sources if kind == "answer" else [],
        also_handing_off=action == "handoff" and bool(facts),
        sentiment=state.get("sentiment"),
    )
    reply, meta = await factory.reply(req)
    cited = cited_sources(reply.text, req.sources)
    return {
        "reply": {
            "text": reply.text,
            "language": reply.language,
            "kind": kind,
            "facts": facts,
            "sources": [{k: s[k] for k in ("title", "section", "document_id")} for s in cited],
        },
        "_summary": f"Drafted {kind} reply in {reply.language} ({len(facts)} fact(s), {len(cited)} of "
        f"{len(req.sources)} source(s) cited)",
        "_trace": {
            "provider": meta.provider,
            "model": meta.model,
            "input_tokens": meta.usage.input_tokens,
            "output_tokens": meta.usage.output_tokens,
            "fallback_reason": meta.fallback_reason,
            "output": {"text": reply.text, "facts": facts},
        },
    }


@traced("response_quality_evaluator")
async def response_quality_evaluator(state: GraphState, config: RunnableConfig) -> dict:
    """Nine-dimension evaluation. Deterministic checks decide; an LLM judge may only lower soft scores."""
    reply = state.get("reply")
    if not reply:
        return {"quality": None, "_status": "skipped", "_summary": "No reply to evaluate"}
    u = state.get("understanding") or {}
    results = state.get("tool_results") or []
    clar = state.get("clarification") or {}
    settings = state.get("quality_settings") or {}
    ctx = EvalContext(
        customer_text=state["original_text"],
        normalized_text=u.get("normalized_text") or "",
        expected_language=reply["language"],
        reply_kind=reply.get("kind", "answer"),
        intents=u.get("intents") or [],
        sentiment=state.get("sentiment"),
        clarification=state.get("clarification"),
        executed_tools={r["tool"] for r in results if r["status"] == "succeeded"},
        pending_approvals=[r["tool"] for r in results if r["status"] == "awaiting_approval"],
        facts=reply.get("facts", []),
        source_texts=[s["content"] for s in (state.get("retrieval") or {}).get("relevant", [])[:3]],
        extra_grounding=" ".join(clar.get("candidate_labels") or []),
    )
    result = evaluate_response(reply["text"], ctx, settings)
    judge_meta = None
    if settings.get("llm_judge", True) and not result["critical_failures"]:
        verdict, judge_meta = await factory.judge(state["original_text"], reply["text"], reply["language"])
        if verdict is not None:
            j = verdict.model_dump()
            j["model"] = judge_meta.model
            result = apply_judge(result, j, settings)
    trace = {"output": {k: v for k, v in result.items() if k != "draft"}}
    if judge_meta is not None:
        trace.update(
            provider=judge_meta.provider,
            model=judge_meta.model,
            input_tokens=judge_meta.usage.input_tokens,
            output_tokens=judge_meta.usage.output_tokens,
        )
    return {
        "quality": result,
        "_summary": f"{result['outcome'].upper()} ({result['score']:.2f})"
        + (f" — failed: {', '.join(result['failed_checks'])}" if result["failed_checks"] else ""),
        "_trace": trace,
    }
