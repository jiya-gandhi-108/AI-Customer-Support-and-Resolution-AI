"""Deterministic rendering of tool results and knowledge into short factual statements.

Replies are generated FROM these facts. Each fact also lists the identifiers and amounts it contains, so the
quality checker can verify that every number or ID in a reply is grounded.
"""

import re
from datetime import datetime


def _date(iso: str | None) -> str | None:
    if not iso:
        return None
    try:
        return datetime.fromisoformat(iso).strftime("%b %d, %Y")
    except ValueError:
        return iso[:10]


def _status(s: str) -> str:
    return s.replace("_", " ")


def render_fact(tool: str, status: str, result: dict | None, error: str | None) -> str | None:
    r = result or {}
    if status == "blocked":
        reason = (error or "").removeprefix("Not eligible: ")
        if tool == "create_refund_request":
            return f"A refund can't be issued automatically: {reason}"
        if tool == "initiate_return_request":
            return f"A return can't be started: {reason}"
        return None
    if status == "failed":
        return None  # failures are handled by hand-off, never narrated as facts
    if status == "awaiting_approval":
        if tool == "create_refund_request":
            return f"A refund request ({r.get('summary', '').removeprefix('Refund ')}) has been submitted to our team for review."
        return "The request has been submitted to our team for review."
    if tool == "get_order_status":
        parts = [f"Order {r['order_number']} is currently {_status(r['status'])}."]
        if r.get("delivered_at"):
            parts.append(f"It was delivered on {_date(r['delivered_at'])}.")
        elif r.get("estimated_delivery_at"):
            parts.append(f"The estimated delivery date is {_date(r['estimated_delivery_at'])}.")
        return " ".join(parts)
    if tool == "get_tracking_information":
        ev = (r.get("events") or [])[-1:] or [{}]
        latest = ev[0]
        carrier = (
            f"It is shipping with {r['carrier']} (tracking number {r['tracking_number']})." if r.get("carrier") else ""
        )
        last = (
            (
                f" The latest tracking update is '{_status(latest.get('status', ''))}'"
                + (f" at {latest['location']}" if latest.get("location") else "")
                + (f" on {_date(latest.get('at'))}" if latest.get("at") else "")
                + "."
            )
            if latest
            else ""
        )
        return (carrier + last).strip() or None
    if tool == "check_delivery_status":
        if r.get("lost"):
            return f"The carrier has reported order {r['order_number']} as lost."
        if r.get("delivered"):
            return f"The carrier marked order {r['order_number']} as delivered."
        if r.get("late"):
            return f"Order {r['order_number']} is {r['days_late']} day(s) past its estimated delivery date."
        return f"Order {r['order_number']} is on its way and not late."
    if tool == "get_order_details":
        items = ", ".join(f"{i.get('quantity', 1)}× {i.get('name')}" for i in r.get("items", []))
        extra = f" {r['payment_count']} payments are recorded for it." if r.get("payment_count", 0) > 1 else ""
        return f"Order {r['order_number']} ({items}) totals {r['total_amount']} {r['currency']}.{extra}"
    if tool == "check_refund_eligibility":
        if r.get("eligible"):
            return f"Order {r['order_number']} qualifies for a refund of up to {r['max_amount']} {r['currency']}: {r['explanation']}"
        return f"Order {r['order_number']} does not qualify for a refund right now: {r['explanation']}"
    if tool == "create_refund_request":
        if r.get("status") == "completed":
            return f"A refund of {r['amount']} {r['currency']} for order {r['order_number']} has been issued to the original payment method."
        return f"A refund of {r['amount']} {r['currency']} for order {r['order_number']} has been submitted to the payment provider."
    if tool == "initiate_return_request":
        return f"A return has been started for order {r['order_number']} (reference {r['external_ref']}); return instructions will follow."
    if tool == "check_return_status":
        if not r.get("found"):
            return "No return has been started for this order yet."
        return f"The return {r['external_ref']} is currently '{_status(r['status'])}'."
    if tool == "get_customer_subscription":
        subs = r.get("subscriptions") or []
        if not subs:
            return "There is no subscription on this account."
        return " ".join(
            f"Subscription {s['subscription_number']} ({s['plan']}) is {s['status']}"
            + (f", current period ends {_date(s['current_period_end'])}." if s.get("current_period_end") else ".")
            for s in subs
        )
    return None


def knowledge_excerpt(content: str, query_terms: list[str], max_sentences: int = 3) -> str:
    """Most relevant sentences of a chunk (used by the offline fallback and as LLM grounding)."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", content) if len(s.strip()) > 3]
    scored = sorted(enumerate(sentences), key=lambda kv: (-sum(t in kv[1].lower() for t in query_terms), kv[0]))
    chosen = sorted(scored[:max_sentences], key=lambda kv: kv[0])
    return " ".join(s for _, s in chosen if not s.lower().startswith(("q:",))).replace("A: ", "")


def cited_sources(reply_text: str, sources: list[dict], min_overlap: float = 0.5) -> list[dict]:
    """Sources the reply actually draws on, so citations are never decorative.

    A source counts when the reply names its document, or when at least half (and at least three) of the excerpt's content
    words appear in the reply (paraphrase-tolerant without an extra model call).
    """
    text = reply_text.lower()
    words = set(re.findall(r"[a-z\u00c0-\uffff]{4,}", text))
    used: list[dict] = []
    titled: set[str] = set()
    for s in sources:
        ex = set(re.findall(r"[a-z\u00c0-\uffff]{4,}", s.get("excerpt", "").lower()))
        shared = len(ex & words)
        if (
            ex and shared >= 3 and shared / len(ex) >= min_overlap
        ):  # >= 3 words: "gift cards" alone is a topic, not a quote
            used.append(s)
            titled.add(s["document_id"])
    for s in sources:
        # Naming a document cites one section of it (the best-ranked), not every section retrieved.
        if s not in used and s["document_id"] not in titled and s["title"].lower() in text:
            used.append(s)
            titled.add(s["document_id"])
    return used


IDENTIFIER_RE = re.compile(r"\b(?:ORD|SUB|TRK)[-_]?\d{3,}\b|\btxn_[a-z0-9]{6,}\b|\b\d+[.,]\d{2}\b", re.IGNORECASE)


def grounded_tokens(text: str) -> set[str]:
    return {m.group(0).upper().replace(",", ".") for m in IDENTIFIER_RE.finditer(text)}
