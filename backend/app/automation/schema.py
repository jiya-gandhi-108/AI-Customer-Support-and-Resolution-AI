"""The automation rule language: Trigger → Conditions → Actions, as validated, declarative JSON.

Only fields, operators and actions listed here exist. There is no expression language, no templates beyond a
fixed set of placeholders, and nothing user-written is ever executed as code.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

TRIGGERS: dict[str, str] = {
    "ticket.created": "A ticket is created",
    "ticket.status_changed": "A ticket's status changes",
    "ticket.priority_changed": "A ticket's priority changes",
    "message.received": "A customer sends a message",
    "conversation.escalated": "A conversation is escalated to a person",
    "sla.at_risk": "A ticket's SLA becomes at risk",
    "sla.breached": "A ticket breaches its SLA",
}

PRIORITIES = ["low", "normal", "high", "critical"]
TICKET_STATUSES = [
    "new",
    "open",
    "in_progress",
    "waiting_for_customer",
    "waiting_for_internal",
    "escalated",
    "resolved",
    "closed",
]
SENTIMENTS = ["positive", "neutral", "negative", "highly_frustrated"]
CHANNELS = ["widget", "email", "api", "dashboard"]
CUSTOMER_STATUSES = ["active", "inactive", "blocked", "vip"]

# field -> (type, label, allowed values for enums)
FIELDS: dict[str, tuple[str, str, list[str] | None]] = {
    "ticket.priority": ("enum", "Ticket priority", PRIORITIES),
    "ticket.status": ("enum", "Ticket status", TICKET_STATUSES),
    "ticket.category": ("text", "Ticket category", None),
    "ticket.tags": ("list", "Ticket tags", None),
    "ticket.assigned": ("bool", "Ticket is assigned", None),
    "ticket.reopened_count": ("number", "Times reopened", None),
    "ticket.subject": ("text", "Ticket subject", None),
    "customer.status": ("enum", "Customer status", CUSTOMER_STATUSES),
    "customer.tags": ("list", "Customer tags", None),
    "customer.open_tickets": ("number", "Customer's open tickets", None),
    "conversation.sentiment": ("enum", "Conversation sentiment", SENTIMENTS),
    "conversation.language": ("text", "Conversation language", None),
    "conversation.channel": ("enum", "Channel", CHANNELS),
    "message.text": ("text", "Latest customer message", None),
    "ai.intent": ("text", "AI-detected intent", None),
    "sla.risk": ("number", "SLA breach risk (0–1)", None),
    "sla.status": ("enum", "SLA status", ["on_track", "at_risk", "breached", "paused"]),
}
OPS: dict[str, list[str]] = {
    "enum": ["eq", "neq", "in", "not_in"],
    "text": ["eq", "neq", "contains", "contains_any", "in", "is_empty", "is_not_empty"],
    "list": ["contains", "not_contains", "is_empty", "is_not_empty"],
    "bool": ["is_true", "is_false"],
    "number": ["eq", "gt", "gte", "lt", "lte"],
}
NO_VALUE = {"is_true", "is_false", "is_empty", "is_not_empty"}
PLACEHOLDERS = {
    "ticket.number", "ticket.subject", "ticket.priority", "ticket.status", "customer.name", "customer.first_name",
}  # fmt: skip
PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-z_.]+)\s*\}\}")


class Condition(BaseModel):
    field: str
    op: str
    value: Any = None

    @model_validator(mode="after")
    def check(self) -> Condition:
        if self.field not in FIELDS:
            raise ValueError(f"Unknown field: {self.field}")
        ftype, _, allowed = FIELDS[self.field]
        if self.op not in OPS[ftype]:
            raise ValueError(f"Operator '{self.op}' isn't valid for {self.field}")
        if self.op in NO_VALUE:
            self.value = None
            return self
        if self.op in ("in", "not_in", "contains_any"):
            if not isinstance(self.value, list) or not self.value or len(self.value) > 50:
                raise ValueError(f"{self.field}: provide a list of 1–50 values")
            vals = [str(v).strip() for v in self.value if str(v).strip()]
            if allowed and any(v not in allowed for v in vals):
                raise ValueError(f"{self.field}: allowed values are {', '.join(allowed)}")
            self.value = vals
        elif ftype == "number":
            try:
                self.value = float(self.value)
            except (TypeError, ValueError):
                raise ValueError(f"{self.field}: value must be a number") from None
        else:
            if self.value is None or str(self.value).strip() == "" or len(str(self.value)) > 200:
                raise ValueError(f"{self.field}: provide a value (up to 200 characters)")
            self.value = str(self.value).strip()
            if allowed and self.value not in allowed:
                raise ValueError(f"{self.field}: allowed values are {', '.join(allowed)}")
        return self


class ConditionGroup(BaseModel):
    match: Literal["all", "any"] = "all"
    conditions: list[Condition] = Field(default_factory=list, max_length=20)


def _template(v: str) -> str:
    for name in PLACEHOLDER_RE.findall(v):
        if name not in PLACEHOLDERS:
            raise ValueError(f"Unknown placeholder {{{{{name}}}}}. Allowed: {', '.join(sorted(PLACEHOLDERS))}")
    return v


class AssignAgent(BaseModel):
    type: Literal["assign_agent"]
    user_id: str


class AssignLeastLoaded(BaseModel):
    type: Literal["assign_least_loaded"]


class SetPriority(BaseModel):
    type: Literal["set_priority"]
    priority: Literal["low", "normal", "high", "critical"]


class SetCategory(BaseModel):
    type: Literal["set_category"]
    category: str = Field(min_length=1, max_length=60)


class ClassifyFromAI(BaseModel):
    type: Literal["classify_from_ai"]


class AddTag(BaseModel):
    type: Literal["add_tag"]
    tag: str = Field(min_length=1, max_length=60, pattern=r"^[\w\- ]+$")


class Escalate(BaseModel):
    type: Literal["escalate"]
    reason: str = Field(min_length=3, max_length=300)


class Notify(BaseModel):
    type: Literal["notify"]
    target: Literal["assignee", "managers", "user"]
    user_id: str | None = None
    message: str = Field(min_length=3, max_length=500)

    _t = field_validator("message")(classmethod(lambda cls, v: _template(v)))

    @model_validator(mode="after")
    def need_user(self) -> Notify:
        if self.target == "user" and not self.user_id:
            raise ValueError("Pick the user to notify")
        return self


class AddNote(BaseModel):
    type: Literal["add_internal_note"]
    body: str = Field(min_length=3, max_length=2000)

    _t = field_validator("body")(classmethod(lambda cls, v: _template(v)))


class RecommendArticles(BaseModel):
    type: Literal["recommend_articles"]


class SendFollowUp(BaseModel):
    type: Literal["send_follow_up"]
    message: str = Field(min_length=3, max_length=1000)

    _t = field_validator("message")(classmethod(lambda cls, v: _template(v)))


Action = Annotated[
    AssignAgent
    | AssignLeastLoaded
    | SetPriority
    | SetCategory
    | ClassifyFromAI
    | AddTag
    | Escalate
    | Notify
    | AddNote
    | RecommendArticles
    | SendFollowUp,
    Field(discriminator="type"),
]
ACTION_LABELS = {
    "assign_agent": "Assign to a teammate",
    "assign_least_loaded": "Assign to the least-loaded agent",
    "set_priority": "Set priority",
    "set_category": "Set category",
    "classify_from_ai": "Classify from the AI-detected intent",
    "add_tag": "Add tag",
    "escalate": "Escalate",
    "notify": "Notify",
    "add_internal_note": "Add internal note",
    "recommend_articles": "Recommend knowledge articles (internal note)",
    "send_follow_up": "Send the customer a follow-up message",
}


class RuleIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    trigger: str
    conditions: ConditionGroup = Field(default_factory=ConditionGroup)
    actions: list[Action] = Field(min_length=1, max_length=10)
    is_enabled: bool = True
    run_order: int = Field(default=100, ge=0, le=10_000)
    stop_processing: bool = False

    @field_validator("trigger")
    @classmethod
    def known_trigger(cls, v: str) -> str:
        if v not in TRIGGERS:
            raise ValueError(f"Unknown trigger. Choose one of: {', '.join(TRIGGERS)}")
        return v

    @model_validator(mode="after")
    def follow_up_needs_conversation(self) -> RuleIn:
        if any(a.type == "send_follow_up" for a in self.actions) and self.trigger.startswith("sla."):
            pass  # allowed: the ticket's linked conversation is used; skipped when there is none
        return self


TEMPLATES = [
    {
        "key": "escalate_critical_complaints",
        "name": "Escalate critical complaints",
        "description": "Very upset customers with high or critical tickets go straight to a person and managers hear about it.",
        "trigger": "ticket.created",
        "conditions": {
            "match": "all",
            "conditions": [
                {"field": "conversation.sentiment", "op": "eq", "value": "highly_frustrated"},
                {"field": "ticket.priority", "op": "in", "value": ["high", "critical"]},
            ],
        },
        "actions": [
            {"type": "escalate", "reason": "Highly frustrated customer on a high-priority ticket"},
            {
                "type": "notify",
                "target": "managers",
                "message": "Critical complaint: ticket #{{ticket.number}} — {{ticket.subject}}",
            },
        ],
    },
    {
        "key": "assign_delivery",
        "name": "Assign delivery tickets",
        "description": "Delivery problems go to the least-loaded agent so they don't wait in the queue.",
        "trigger": "ticket.created",
        "conditions": {
            "match": "any",
            "conditions": [
                {
                    "field": "ticket.category",
                    "op": "in",
                    "value": ["missing_delivery", "delayed_delivery", "order_tracking", "shipping"],
                },
            ],
        },
        "actions": [{"type": "assign_least_loaded"}, {"type": "add_tag", "tag": "delivery"}],
    },
    {
        "key": "notify_sla_risk",
        "name": "Rescue unassigned at-risk tickets",
        "description": "When an unowned ticket becomes at risk, give it to the least-loaded agent and tell them. (Assignees and managers are already alerted automatically.)",
        "trigger": "sla.at_risk",
        "conditions": {"match": "all", "conditions": [{"field": "ticket.assigned", "op": "is_false"}]},
        "actions": [
            {"type": "assign_least_loaded"},
            {
                "type": "notify",
                "target": "assignee",
                "message": "Ticket #{{ticket.number}} was assigned to you because it's at risk of missing its SLA",
            },
        ],
    },
    {
        "key": "repeated_unresolved",
        "name": "Detect repeated unresolved issues",
        "description": "Reopened tickets get a tag and a higher priority.",
        "trigger": "ticket.status_changed",
        "conditions": {
            "match": "all",
            "conditions": [
                {"field": "ticket.reopened_count", "op": "gte", "value": 2},
                {"field": "ticket.status", "op": "eq", "value": "open"},
            ],
        },
        "actions": [{"type": "add_tag", "tag": "repeat-issue"}, {"type": "set_priority", "priority": "high"}],
    },
    {
        "key": "classify",
        "name": "Classify new tickets",
        "description": "Use the AI-detected intent as the category when a ticket has none.",
        "trigger": "ticket.created",
        "conditions": {"match": "all", "conditions": [{"field": "ticket.category", "op": "is_empty"}]},
        "actions": [{"type": "classify_from_ai"}],
    },
    {
        "key": "recommend_articles",
        "name": "Recommend knowledge articles",
        "description": "Leave agents an internal note with the most relevant articles for each new ticket.",
        "trigger": "ticket.created",
        "conditions": {"match": "all", "conditions": []},
        "actions": [{"type": "recommend_articles"}],
    },
    {
        "key": "follow_up",
        "name": "Follow up when waiting on the customer",
        "description": "When a ticket moves to waiting for customer, send a short, polite follow-up.",
        "trigger": "ticket.status_changed",
        "conditions": {
            "match": "all",
            "conditions": [{"field": "ticket.status", "op": "eq", "value": "waiting_for_customer"}],
        },
        "actions": [
            {
                "type": "send_follow_up",
                "message": "Hi {{customer.first_name}}, just checking in on ticket #{{ticket.number}}. Reply here whenever you're ready and we'll pick it up.",
            }
        ],
    },
]
