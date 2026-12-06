"""Deterministic business rules for refunds and returns. No LLM is involved in these decisions."""

from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.tools.commerce.base import OrderInfo

DAMAGE_REASONS = {"damaged_product", "incorrect_product", "missing_delivery"}
DEFAULT_RETURN_WINDOW_DAYS = 30
DAMAGE_CLAIM_WINDOW_DAYS = 30
LATE_DELIVERY_GRACE_DAYS = 7


@dataclass
class Eligibility:
    eligible: bool
    rule: str
    explanation: str
    max_amount: Decimal
    currency: str
    requires_approval: bool = True

    def as_dict(self) -> dict:
        d = asdict(self)
        d["max_amount"] = str(self.max_amount)
        return d


def refund_eligibility(
    order: OrderInfo, reason: str, *, now: datetime | None = None, return_window_days: int = DEFAULT_RETURN_WINDOW_DAYS
) -> Eligibility:
    now = now or datetime.now(UTC)
    remaining = max(Decimal("0"), order.total_amount - order.refunded_amount)
    cur = order.currency

    def no(rule: str, why: str) -> Eligibility:
        return Eligibility(False, rule, why, Decimal("0"), cur)

    if remaining <= 0 or order.status == "refunded":
        return no("already_refunded", "This order has already been fully refunded.")
    if order.status == "cancelled":
        return no("cancelled", "This order was cancelled; any payment is returned automatically.")
    if reason == "duplicate_payment":
        if len(order.payment_transaction_ids) >= 2:
            return Eligibility(
                True,
                "duplicate_charge",
                "More than one payment is recorded for this order; the duplicate charge can be refunded.",
                min(remaining, order.total_amount),
                cur,
            )
        return no(
            "single_charge", "Only one payment is recorded for this order, so there is no duplicate charge to refund."
        )
    if order.status == "lost":
        return Eligibility(True, "lost_in_transit", "The carrier reported the parcel as lost.", remaining, cur)
    if order.status == "delivered":
        delivered = order.delivered_at or order.placed_at
        age = now - delivered
        if reason in DAMAGE_REASONS and age <= timedelta(days=DAMAGE_CLAIM_WINDOW_DAYS):
            return Eligibility(
                True,
                "damage_or_wrong_item",
                f"Reported within {DAMAGE_CLAIM_WINDOW_DAYS} days of delivery.",
                remaining,
                cur,
            )
        if age <= timedelta(days=return_window_days):
            return Eligibility(
                True,
                "within_return_window",
                f"Delivered {age.days} days ago, inside the {return_window_days}-day return window. "
                "Refund is issued once the return is received.",
                remaining,
                cur,
            )
        return no(
            "outside_return_window", f"Delivered {age.days} days ago; the return window is {return_window_days} days."
        )
    # Not delivered yet.
    eta = order.estimated_delivery_at
    if eta and now > eta + timedelta(days=LATE_DELIVERY_GRACE_DAYS):
        return Eligibility(
            True,
            "severely_late",
            f"More than {LATE_DELIVERY_GRACE_DAYS} days past the estimated delivery date.",
            remaining,
            cur,
        )
    return no(
        "not_yet_delivered",
        "The order is still on its way; refunds for undelivered orders are possible once it is "
        f"more than {LATE_DELIVERY_GRACE_DAYS} days late or reported lost.",
    )


def return_eligibility(
    order: OrderInfo, *, now: datetime | None = None, return_window_days: int = DEFAULT_RETURN_WINDOW_DAYS
) -> Eligibility:
    now = now or datetime.now(UTC)
    if order.status != "delivered":
        return Eligibility(
            False,
            "not_delivered",
            "Returns can be started once the order has been delivered.",
            Decimal("0"),
            order.currency,
            requires_approval=False,
        )
    age = now - (order.delivered_at or order.placed_at)
    if age > timedelta(days=return_window_days):
        return Eligibility(
            False,
            "outside_return_window",
            f"Delivered {age.days} days ago; the return window is {return_window_days} days.",
            Decimal("0"),
            order.currency,
            requires_approval=False,
        )
    return Eligibility(
        True,
        "within_return_window",
        f"Delivered {age.days} days ago, inside the {return_window_days}-day window.",
        order.total_amount - order.refunded_amount,
        order.currency,
        requires_approval=False,
    )


def return_window_for(order: OrderInfo, product_windows: dict[str, int]) -> int:
    """Shortest window among the order's items (e.g. smart-home devices have 14 days)."""
    windows = [product_windows[li["sku"]] for li in order.line_items if li.get("sku") in product_windows]
    return min(windows) if windows else DEFAULT_RETURN_WINDOW_DAYS


def auto_refund_allowed(settings: dict, amount: Decimal, rule: str) -> bool:
    """Narrow, opt-in policy for automatic refunds. Disabled unless a workspace sets `auto_refund_max_amount`."""
    limit = Decimal(str(settings.get("auto_refund_max_amount", 0) or 0))
    allowed_rules = set(settings.get("auto_refund_rules", ["damage_or_wrong_item", "lost_in_transit"]))
    return limit > 0 and amount <= limit and rule in allowed_rules
