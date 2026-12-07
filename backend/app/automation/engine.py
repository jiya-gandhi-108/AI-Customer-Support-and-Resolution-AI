"""Evaluate automation rules for an event and run their actions.

Rules run in `run_order`. Actions performed by automation never fire further triggers (no loops). Each matched rule
runs inside a savepoint: a failing rule is recorded and rolled back without affecting the request that caused it.
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime

from pydantic import TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.automation.schema import FIELDS, PLACEHOLDER_RE, Action, ConditionGroup
from app.core.logging import get_logger
from app.models import (
    AutomationExecution,
    AutomationRule,
    Conversation,
    Customer,
    InternalNote,
    Message,
    OrganizationMember,
    Ticket,
    TicketEvent,
)
from app.models.enums import (
    ConversationStatus,
    HandlingMode,
    MemberStatus,
    MessageSender,
    Priority,
    TicketStatus,
)
from app.services import realtime
from app.services.audit import record_audit

log = get_logger("automation")
ACTIONS = TypeAdapter(list[Action])
_depth = 0  # actions taken by automation don't re-trigger automation


class Subject:
    """Everything a rule may look at, loaded once per event."""

    def __init__(
        self,
        ticket: Ticket | None,
        conversation: Conversation | None,
        customer: Customer | None,
        message: Message | None,
        customer_open_tickets: int,
    ):
        self.ticket, self.conversation, self.customer, self.message = ticket, conversation, customer, message
        self.customer_open_tickets = customer_open_tickets

    def get(self, field: str):
        t, c, cu, m = self.ticket, self.conversation, self.customer, self.message
        match field:
            case "ticket.priority":
                return t.priority.value if t else None
            case "ticket.status":
                return t.status.value if t else None
            case "ticket.category":
                return (t.category if t else None) or (c.category if c else None)
            case "ticket.tags":
                return list(t.tags or []) if t else []
            case "ticket.assigned":
                return bool(t and t.assigned_agent_id)
            case "ticket.reopened_count":
                return t.reopened_count if t else 0
            case "ticket.subject":
                return (t.subject if t else None) or (c.subject if c else None)
            case "customer.status":
                return cu.status.value if cu else None
            case "customer.tags":
                return list(cu.tags or []) if cu else []
            case "customer.open_tickets":
                return self.customer_open_tickets
            case "conversation.sentiment":
                return c.sentiment.value if c and c.sentiment else None
            case "conversation.language":
                return c.language if c else None
            case "conversation.channel":
                return c.channel.value if c else None
            case "message.text":
                return m.original_text if m else None
            case "ai.intent":
                intents = ((m.ai_annotations or {}).get("intents") if m else None) or []
                return intents[0]["label"] if intents else (c.category if c else None)
            case "sla.risk":
                return t.sla_risk_score if t else None
            case "sla.status":
                return t.sla_status if t else None
        return None


def check_condition(cond: dict, subject: Subject) -> tuple[bool, str]:
    field, op, value = cond["field"], cond["op"], cond.get("value")
    actual = subject.get(field)
    label = FIELDS[field][1]
    if op == "is_true":
        ok = bool(actual)
    elif op == "is_false":
        ok = not actual
    elif op == "is_empty":
        ok = actual in (None, "", [])
    elif op == "is_not_empty":
        ok = actual not in (None, "", [])
    elif actual is None:
        ok = False
    elif op == "eq":
        ok = (float(actual) == float(value)) if isinstance(value, float) else str(actual).lower() == str(value).lower()
    elif op == "neq":
        ok = str(actual).lower() != str(value).lower()
    elif op == "in":
        ok = str(actual).lower() in {str(v).lower() for v in value}
    elif op == "not_in":
        ok = str(actual).lower() not in {str(v).lower() for v in value}
    elif op == "contains":
        ok = (
            str(value).lower() in [str(a).lower() for a in actual]
            if isinstance(actual, list)
            else str(value).lower() in str(actual).lower()
        )
    elif op == "not_contains":
        ok = str(value).lower() not in [str(a).lower() for a in actual]
    elif op == "contains_any":
        ok = any(str(v).lower() in str(actual).lower() for v in value)
    elif op in ("gt", "gte", "lt", "lte"):
        a, v = float(actual), float(value)
        ok = {"gt": a > v, "gte": a >= v, "lt": a < v, "lte": a <= v}[op]
    else:
        ok = False
    shown = actual if not isinstance(actual, str) or len(actual) < 60 else actual[:57] + "…"
    return (
        ok,
        f"{label} {op.replace('_', ' ')} {value if value is not None else ''} → {'yes' if ok else 'no'} (is {shown!r})",
    )


def evaluate(conditions: dict, subject: Subject) -> tuple[bool, list[str]]:
    group = ConditionGroup.model_validate(conditions or {})
    results = [check_condition(c.model_dump(), subject) for c in group.conditions]
    if not results:
        return True, ["No conditions: always matches"]
    oks = [r[0] for r in results]
    matched = all(oks) if group.match == "all" else any(oks)
    return matched, [r[1] for r in results]


def render(template: str, subject: Subject) -> str:
    t, cu = subject.ticket, subject.customer
    values = {
        "ticket.number": f"{t.number}" if t else "",
        "ticket.subject": (t.subject if t else "") or "",
        "ticket.priority": t.priority.value if t else "",
        "ticket.status": t.status.value.replace("_", " ") if t else "",
        "customer.name": cu.name if cu else "",
        "customer.first_name": (cu.name.split(" ")[0] if cu and cu.name else "there"),
    }
    return PLACEHOLDER_RE.sub(lambda m: values.get(m.group(1), ""), template)


async def load_subject(
    db: AsyncSession,
    org_id: uuid.UUID,
    ticket_id: uuid.UUID | None,
    conversation_id: uuid.UUID | None,
    message_id: uuid.UUID | None = None,
) -> Subject | None:
    ticket = await db.get(Ticket, ticket_id) if ticket_id else None
    if ticket and ticket.organization_id != org_id:
        return None
    conv_id = conversation_id or (ticket.conversation_id if ticket else None)
    conv = await db.get(Conversation, conv_id) if conv_id else None
    if conv and conv.organization_id != org_id:
        return None
    if ticket is None and conv is not None:
        ticket = await db.scalar(
            select(Ticket).where(Ticket.conversation_id == conv.id, Ticket.merged_into_id.is_(None)).limit(1)
        )
    cust_id = (ticket.customer_id if ticket else None) or (conv.customer_id if conv else None)
    customer = await db.get(Customer, cust_id) if cust_id else None
    msg = await db.get(Message, message_id) if message_id else None
    if msg is None and conv is not None:
        msg = await db.scalar(
            select(Message)
            .where(Message.conversation_id == conv.id, Message.sender_type == MessageSender.CUSTOMER)
            .order_by(Message.created_at.desc())
            .limit(1)
        )
    open_n = 0
    if cust_id:
        open_n = (
            await db.scalar(
                select(func.count()).where(
                    Ticket.customer_id == cust_id,
                    Ticket.status.notin_((TicketStatus.RESOLVED, TicketStatus.CLOSED)),
                    Ticket.merged_into_id.is_(None),
                )
            )
            or 0
        )
    return Subject(ticket, conv, customer, msg, open_n)


async def dispatch(
    db: AsyncSession,
    org_id: uuid.UUID,
    trigger: str,
    *,
    ticket_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
    message_id: uuid.UUID | None = None,
) -> list[dict]:
    """Run every enabled rule for this trigger. Never raises: failures are recorded on the rule's history."""
    global _depth
    if _depth > 0:
        return []
    rules = (
        await db.scalars(
            select(AutomationRule)
            .where(
                AutomationRule.organization_id == org_id,
                AutomationRule.trigger == trigger,
                AutomationRule.is_enabled.is_(True),
            )
            .order_by(AutomationRule.run_order, AutomationRule.created_at)
        )
    ).all()
    if not rules:
        return []
    subject = await load_subject(db, org_id, ticket_id, conversation_id, message_id)
    if subject is None or (subject.ticket is None and subject.conversation is None):
        return []
    out = []
    _depth += 1
    try:
        for rule in rules:
            t0 = time.perf_counter()
            matched, explanation = evaluate(rule.conditions, subject)
            if not matched:
                continue
            results: list[dict] = []
            status, error = "succeeded", None
            try:
                async with db.begin_nested():
                    for action in ACTIONS.validate_python(rule.actions):
                        results.append(await run_action(db, org_id, rule, action, subject))
            except Exception as exc:  # noqa: BLE001 — recorded, never propagated
                status, error = "failed", f"{type(exc).__name__}: {exc}"
                log.warning("automation_failed", rule_id=str(rule.id), error=error)
            subject_type, subject_id = (
                ("ticket", subject.ticket.id) if subject.ticket else ("conversation", subject.conversation.id)
            )
            db.add(
                AutomationExecution(
                    organization_id=org_id,
                    rule_id=rule.id,
                    trigger_event=trigger,
                    subject_type=subject_type,
                    subject_id=subject_id,
                    matched=True,
                    actions_result=[{"conditions": explanation}, *results],
                    status=status,
                    error=error,
                    duration_ms=int((time.perf_counter() - t0) * 1000),
                )
            )
            rule.execution_count += 1
            rule.last_executed_at = datetime.now(UTC)
            out.append({"rule": rule.name, "status": status, "results": results})
            if rule.stop_processing and status == "succeeded":
                break
    finally:
        _depth -= 1
    return out


async def run_action(db: AsyncSession, org_id: uuid.UUID, rule: AutomationRule, action, subject: Subject) -> dict:
    t, conv = subject.ticket, subject.conversation
    kind = action.type

    def ticket_event(event: str, frm=None, to=None):
        if t:
            db.add(
                TicketEvent(
                    organization_id=org_id,
                    ticket_id=t.id,
                    actor_type="automation",
                    event_type=event,
                    from_value=frm,
                    to_value=to,
                    data={"rule_id": str(rule.id), "rule": rule.name},
                )
            )

    async def audit(detail: dict):
        await record_audit(
            db,
            organization_id=org_id,
            actor_type="system",
            action=f"automation.{kind}",
            entity_type="ticket" if t else "conversation",
            entity_id=(t or conv).id,
            data={"rule_id": str(rule.id), "rule": rule.name, **detail},
        )

    if kind in ("assign_agent", "assign_least_loaded"):
        if not t:
            return {"action": kind, "skipped": "no ticket"}
        if kind == "assign_agent":
            to = uuid.UUID(action.user_id)
            active = await db.scalar(
                select(OrganizationMember.id).where(
                    OrganizationMember.organization_id == org_id,
                    OrganizationMember.user_id == to,
                    OrganizationMember.status == MemberStatus.ACTIVE,
                )
            )
            if not active:
                return {"action": kind, "skipped": "teammate no longer active"}
        else:
            from app.sla.engine import least_loaded_agent, org_context

            to = await least_loaded_agent(db, org_id, await org_context(db, org_id))
            if to is None:
                return {"action": kind, "skipped": "no active agents"}
        if t.assigned_agent_id == to:
            return {"action": kind, "skipped": "already assigned"}
        ticket_event("assigned", str(t.assigned_agent_id) if t.assigned_agent_id else None, str(to))
        t.assigned_agent_id = to
        if conv and conv.assigned_agent_id is None:
            conv.assigned_agent_id = to
        await audit({"assigned_to": str(to)})
        return {"action": kind, "assigned_to": str(to)}
    if kind == "set_priority":
        if not t:
            return {"action": kind, "skipped": "no ticket"}
        new = Priority(action.priority)
        if t.priority == new:
            return {"action": kind, "skipped": "unchanged"}
        ticket_event("priority_changed", t.priority.value, new.value)
        t.priority = new
        if conv:
            conv.priority = new
        from app.sla.engine import apply_targets

        await apply_targets(db, t)
        await audit({"priority": new.value})
        return {"action": kind, "priority": new.value}
    if kind in ("set_category", "classify_from_ai"):
        target = t or conv
        cat = action.category if kind == "set_category" else subject.get("ai.intent")
        if not cat:
            return {"action": kind, "skipped": "no AI intent available yet"}
        if getattr(target, "category", None) == cat:
            return {"action": kind, "skipped": "unchanged"}
        ticket_event("category_changed", getattr(t, "category", None), cat)
        target.category = cat
        if t and conv and not conv.category:
            conv.category = cat
        await audit({"category": cat})
        return {"action": kind, "category": cat}
    if kind == "add_tag":
        if not t:
            return {"action": kind, "skipped": "no ticket"}
        tag = action.tag.strip().lower()
        if tag in (t.tags or []):
            return {"action": kind, "skipped": "already tagged"}
        t.tags = [*(t.tags or []), tag]
        ticket_event("tag_added", None, tag)
        return {"action": kind, "tag": tag}
    if kind == "escalate":
        if t and t.status != TicketStatus.ESCALATED:
            ticket_event("status_changed", t.status.value, "escalated")
            t.status = TicketStatus.ESCALATED
        if conv and conv.status != ConversationStatus.ESCALATED:
            conv.status = ConversationStatus.ESCALATED
            conv.escalation_reason = action.reason
            conv.handling_mode = HandlingMode.HUMAN
        await audit({"reason": action.reason})
        return {"action": kind, "reason": action.reason}
    if kind == "notify":
        from app.sla.engine import managers, notify

        users = (
            [t.assigned_agent_id]
            if action.target == "assignee" and t
            else await managers(db, org_id)
            if action.target == "managers"
            else [uuid.UUID(action.user_id)]
            if action.user_id
            else []
        )
        users = [u for u in users if u]
        if not users:
            return {"action": kind, "skipped": "nobody to notify"}
        link = f"/tickets/{t.id}" if t else f"/inbox?c={conv.id}"
        await notify(
            db, org_id, users, "automation", rule.name, render(action.message, subject), link, {"rule_id": str(rule.id)}
        )
        return {"action": kind, "notified": len(users)}
    if kind in ("add_internal_note", "recommend_articles"):
        if kind == "add_internal_note":
            body = render(action.body, subject)
        else:
            from app.knowledge.retrieval import hybrid_search, is_relevant

            query = (subject.get("message.text") or subject.get("ticket.subject") or "").strip()
            hits = [h for h in await hybrid_search(db, org_id, query, k=3) if is_relevant(h)] if query else []
            if not hits:
                return {"action": kind, "skipped": "no relevant articles"}
            body = "Suggested articles:\n" + "\n".join(
                f"• {h.document_title} › {(h.heading_path or '').split(' > ')[-1]}" for h in hits
            )
        db.add(
            InternalNote(
                organization_id=org_id,
                ticket_id=t.id if t else None,
                conversation_id=conv.id if conv else None,
                body=f"[Automation: {rule.name}] {body}",
                is_ai_drafted=False,
            )
        )
        return {"action": kind, "note": body[:200]}
    if kind == "send_follow_up":
        if not conv or conv.status in (ConversationStatus.RESOLVED,):
            return {"action": kind, "skipped": "no open conversation"}
        text = render(action.message, subject)
        from app.ai.evaluation import EvalContext, evaluate_response

        q = evaluate_response(
            text, EvalContext(customer_text="", expected_language=conv.language or "en", reply_kind="acknowledge")
        )
        if q["critical_failures"]:
            return {"action": kind, "skipped": f"blocked by policy checks: {', '.join(q['critical_failures'])}"}
        msg = Message(
            organization_id=org_id,
            conversation_id=conv.id,
            sender_type=MessageSender.AI,
            original_text=text,
            language=conv.language,
            ai_annotations={"kind": "automation_follow_up", "rule_id": str(rule.id), "rule": rule.name},
        )
        db.add(msg)
        conv.last_message_at = datetime.now(UTC)
        await db.flush()
        await realtime.publish(org_id, "message.created", {"conversation_id": str(conv.id), "message_id": str(msg.id)})
        await audit({"message": text[:200]})
        return {"action": kind, "sent": True}
    return {"action": kind, "skipped": "unknown action"}
