"""Deterministic routing policy: thresholds, required information, clarification and escalation rules.

Thresholds are per-workspace settings. Defaults are starting points to be replaced by values calibrated on the
labelled evaluation set (see eval/README.md) — they are not taken from the model's self-reported confidence.
"""

import re
from dataclasses import dataclass, field

from app.models.enums import Intent, Priority

DEFAULT_THRESHOLDS = {
    "intent_min": 0.5,  # below: we do not know what the customer wants -> ask
    "language_min": 0.5,  # below: reply in workspace default language
    "max_clarifications": 2,  # same pending question asked this many times -> escalate
}

ORDER_INTENTS = {
    Intent.ORDER_TRACKING,
    Intent.DELAYED_DELIVERY,
    Intent.MISSING_DELIVERY,
    Intent.REFUND,
    Intent.RETURN,
    Intent.EXCHANGE,
    Intent.DAMAGED_PRODUCT,
    Intent.INCORRECT_PRODUCT,
}
REQUIRED_ENTITY: dict[str, tuple[str, ...]] = {
    **{i.value: ("order_id",) for i in ORDER_INTENTS},
    Intent.DUPLICATE_PAYMENT.value: ("order_id", "transaction_id"),
    Intent.SUBSCRIPTION_CANCELLATION.value: ("subscription_id",),
}
# Intents that need a human or Phase 4+ tooling to actually resolve.
NEEDS_ACTION = set(REQUIRED_ENTITY) | {
    Intent.PAYMENT_ISSUE.value,
    Intent.ACCOUNT_ACCESS.value,
    Intent.LOGIN_ISSUE.value,
    Intent.TECHNICAL_ISSUE.value,
    Intent.BILLING.value,
    Intent.COMPLAINT.value,
}
URGENCY_TO_PRIORITY = {
    "low": Priority.LOW,
    "normal": Priority.NORMAL,
    "high": Priority.HIGH,
    "critical": Priority.CRITICAL,
}
PRIORITY_RANK = {Priority.LOW: 0, Priority.NORMAL: 1, Priority.HIGH: 2, Priority.CRITICAL: 3}

NEXT_STEPS: dict[str, str] = {
    "order_tracking": "Look up the carrier tracking for the verified order and share the latest scan.",
    "delayed_delivery": "Check carrier status and estimated delivery; offer an update or escalation to the carrier.",
    "missing_delivery": "Confirm the delivery scan/address with the carrier; if lost, replace or refund per policy.",
    "refund": "Check refund eligibility and status for the verified order; approval is required before issuing.",
    "return": "Check the return window for the items and send return instructions.",
    "exchange": "Check stock for the requested variant and the return window; arrange the exchange.",
    "damaged_product": "Request a photo if missing; offer replacement or refund per damage policy (requires approval).",
    "incorrect_product": "Confirm the item received vs ordered; arrange the correct item and a return label.",
    "payment_issue": "Verify the payment state with the payment provider before promising anything.",
    "duplicate_payment": "Compare charges on the verified order/transaction; refund the duplicate after approval.",
    "subscription_cancellation": "Confirm the subscription and cancellation terms; cancel after confirmation.",
    "account_access": "Verify identity through the standard process, then unlock or reset access.",
    "login_issue": "Check the account email and send a password reset; verify spam folder delivery.",
    "technical_issue": "Collect device/app version and steps to reproduce; check known issues.",
    "billing": "Look up the invoice/billing record and respond with the requested document.",
    "complaint": "Acknowledge, review the history, and own the resolution personally.",
}


@dataclass
class Clarification:
    reason: str  # unknown_intent | missing_entity | choose_candidate | confirm | unverified_entity
    intent: str | None
    entity: str | None = None
    candidates: list[str] = field(default_factory=list)
    candidate_labels: list[str] = field(default_factory=list)


def bump_priority(current: Priority, proposed: Priority) -> Priority:
    """Automation may raise priority, never lower it."""
    return proposed if PRIORITY_RANK[proposed] > PRIORITY_RANK[current] else current


# General policy questions ("how many days do I have to return an item?") are answered from the knowledge base
# without asking for an order number first. A question about a specific purchase ("where is my order?") still asks.
POLICY_CUES = re.compile(
    r"\b(how (long|many|much|do|does)|what('s| is| are)|who (pays|covers)|what happens|policy|window|is there|"
    r"are there|do you|can (i|you)|"
    # Hypotheticals about the rules: "if I cancel, do I get…", "would I be charged…", "what if…"
    r"what if|(do|would|will|could) i (get|be|have|still|receive|pay)|if i (cancel|return|change|order|pay)|"
    r"within|allowed|cuánto|cuántos|política|combien|politique|wie lange|richtlinie|quanto|política|कितने|नीति|كم)\b",
    re.I,
)
SPECIFIC = re.compile(
    r"\bmy (order|package|parcel|refund|payment|delivery|shipment)\b|\b(this|that) (order|package|parcel)\b|"
    r"mi pedido|ma commande|meine bestellung|meu pedido|मेरा ऑर्डर|طلبي",
    re.I,
)
QUESTION = re.compile(r"[?؟]\s*$|^(how|what|who|can|do|does|is|are|when|which|cuánto|combien|wie|quanto)\b", re.I)


def is_policy_question(text: str) -> bool:
    t = (text or "").strip()
    return bool(QUESTION.search(t) and POLICY_CUES.search(t) and not SPECIFIC.search(t))
