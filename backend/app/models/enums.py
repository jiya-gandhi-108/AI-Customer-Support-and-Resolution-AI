"""Domain enums. Stored as VARCHAR + CHECK constraint (non-native) so adding values is a simple migration."""

from enum import StrEnum

from sqlalchemy import Enum as SAEnum


def db_enum(enum_cls: type[StrEnum], name: str) -> SAEnum:
    return SAEnum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=40,
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )


class RoleName(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    SUPPORT_MANAGER = "support_manager"
    SUPPORT_AGENT = "support_agent"
    VIEWER = "viewer"


class MemberStatus(StrEnum):
    INVITED = "invited"
    ACTIVE = "active"
    DISABLED = "disabled"


class CustomerStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    BLOCKED = "blocked"
    VIP = "vip"


class OrderStatus(StrEnum):
    PENDING = "pending"
    PAID = "paid"
    PROCESSING = "processing"
    SHIPPED = "shipped"
    IN_TRANSIT = "in_transit"
    OUT_FOR_DELIVERY = "out_for_delivery"
    DELIVERED = "delivered"
    DELAYED = "delayed"
    LOST = "lost"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"
    RETURNED = "returned"


class SubscriptionStatus(StrEnum):
    TRIALING = "trialing"
    ACTIVE = "active"
    PAST_DUE = "past_due"
    CANCELLED = "cancelled"
    PAUSED = "paused"


class Channel(StrEnum):
    WIDGET = "widget"
    EMAIL = "email"
    API = "api"
    DASHBOARD = "dashboard"


class ConversationStatus(StrEnum):
    OPEN = "open"
    WAITING_FOR_CUSTOMER = "waiting_for_customer"
    WAITING_FOR_AGENT = "waiting_for_agent"
    ESCALATED = "escalated"
    RESOLVED = "resolved"
    ARCHIVED = "archived"


class HandlingMode(StrEnum):
    AI = "ai"
    HUMAN = "human"
    COPILOT = "copilot"


class MessageSender(StrEnum):
    CUSTOMER = "customer"
    AI = "ai"
    AGENT = "agent"
    SYSTEM = "system"


class Sentiment(StrEnum):
    POSITIVE = "positive"
    NEUTRAL = "neutral"
    NEGATIVE = "negative"
    HIGHLY_FRUSTRATED = "highly_frustrated"


class Priority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"


class TicketStatus(StrEnum):
    NEW = "new"
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    WAITING_FOR_CUSTOMER = "waiting_for_customer"
    WAITING_FOR_INTERNAL = "waiting_for_internal"
    ESCALATED = "escalated"
    RESOLVED = "resolved"
    CLOSED = "closed"


class AIHandlingStatus(StrEnum):
    NOT_HANDLED = "not_handled"
    AI_HANDLING = "ai_handling"
    AI_RESOLVED = "ai_resolved"
    HUMAN_TAKEOVER = "human_takeover"
    ESCALATED = "escalated"


class Intent(StrEnum):
    ORDER_TRACKING = "order_tracking"
    DELAYED_DELIVERY = "delayed_delivery"
    MISSING_DELIVERY = "missing_delivery"
    REFUND = "refund"
    RETURN = "return"
    EXCHANGE = "exchange"
    DAMAGED_PRODUCT = "damaged_product"
    INCORRECT_PRODUCT = "incorrect_product"
    PAYMENT_ISSUE = "payment_issue"
    DUPLICATE_PAYMENT = "duplicate_payment"
    SUBSCRIPTION_CANCELLATION = "subscription_cancellation"
    ACCOUNT_ACCESS = "account_access"
    LOGIN_ISSUE = "login_issue"
    TECHNICAL_ISSUE = "technical_issue"
    PRODUCT_INQUIRY = "product_inquiry"
    BILLING = "billing"
    COMPLAINT = "complaint"
    FEATURE_REQUEST = "feature_request"
    GENERAL_INQUIRY = "general_inquiry"


class DocumentType(StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    TXT = "txt"
    CSV = "csv"
    MARKDOWN = "markdown"
    HTML = "html"
    FAQ = "faq"


class DocumentStatus(StrEnum):
    UPLOADED = "uploaded"
    PROCESSING = "processing"
    INDEXED = "indexed"
    FAILED = "failed"
    INACTIVE = "inactive"


class ExecutionStatus(StrEnum):
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    SUCCEEDED = "succeeded"
    ESCALATED = "escalated"
    FAILED = "failed"


class TraceStatus(StrEnum):
    OK = "ok"
    ERROR = "error"
    SKIPPED = "skipped"


class ToolCallStatus(StrEnum):
    PROPOSED = "proposed"
    BLOCKED = "blocked"
    AWAITING_APPROVAL = "awaiting_approval"
    EXECUTING = "executing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


class QualityOutcome(StrEnum):
    PASS = "pass"
    REVIEW = "review"
    BLOCK = "block"


class SLAMetric(StrEnum):
    FIRST_RESPONSE = "first_response"
    RESOLUTION = "resolution"


class SLAEventType(StrEnum):
    STARTED = "started"
    PAUSED = "paused"
    RESUMED = "resumed"
    AT_RISK = "at_risk"
    BREACHED = "breached"
    MET = "met"
    ESCALATED = "escalated"


class IntegrationStatus(StrEnum):
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    ERROR = "error"


class GapStatus(StrEnum):
    OPEN = "open"
    DRAFTING = "drafting"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


class GapSignal(StrEnum):
    NO_RETRIEVAL = "no_retrieval"
    LOW_CONFIDENCE = "low_confidence"
    REPEATED_CLARIFICATION = "repeated_clarification"
    ESCALATED_TOPIC = "escalated_topic"
    UNRESOLVED = "unresolved"
    CONTRADICTORY_DOCS = "contradictory_docs"


class CommerceRequestKind(StrEnum):
    REFUND = "refund"
    RETURN = "return"
    EXCHANGE = "exchange"


class CommerceRequestStatus(StrEnum):
    PENDING_APPROVAL = "pending_approval"
    REJECTED = "rejected"
    SUBMITTED = "submitted"  # sent to the commerce platform
    COMPLETED = "completed"
    FAILED = "failed"
