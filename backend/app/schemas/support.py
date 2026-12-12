import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

from app.models.enums import (
    AIHandlingStatus,
    Channel,
    ConversationStatus,
    CustomerStatus,
    HandlingMode,
    MessageSender,
    OrderStatus,
    Priority,
    Sentiment,
    SubscriptionStatus,
    TicketStatus,
)
from app.schemas.common import ORM


# ----------------------------------------------------------------- customers
class CustomerBrief(ORM):
    id: uuid.UUID
    name: str
    email: str | None
    phone: str | None
    status: CustomerStatus
    tags: list[str]
    is_demo: bool


class CustomerOut(CustomerBrief):
    external_id: str | None
    preferred_language: str | None
    registered_at: datetime | None
    last_interaction_at: datetime | None
    notes: str | None
    ai_summary: str | None
    created_at: datetime
    open_tickets: int = 0
    total_tickets: int = 0
    total_orders: int = 0
    lifetime_value: Decimal = Decimal("0")


class CustomerCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    external_id: str | None = Field(default=None, max_length=120)
    tags: list[str] = Field(default_factory=list, max_length=20)
    preferred_language: str | None = Field(default=None, max_length=10)
    status: CustomerStatus = CustomerStatus.ACTIVE


class CustomerUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    tags: list[str] | None = Field(default=None, max_length=20)
    preferred_language: str | None = Field(default=None, max_length=10)
    status: CustomerStatus | None = None
    notes: str | None = Field(default=None, max_length=5000)


class OrderOut(ORM):
    id: uuid.UUID
    order_number: str
    status: OrderStatus
    total_amount: Decimal
    currency: str
    line_items: list[dict]
    carrier: str | None
    tracking_number: str | None
    placed_at: datetime
    estimated_delivery_at: datetime | None
    delivered_at: datetime | None
    refunded_amount: Decimal


class SubscriptionOut(ORM):
    id: uuid.UUID
    subscription_number: str
    plan_name: str
    status: SubscriptionStatus
    amount: Decimal
    currency: str
    billing_interval: str
    started_at: datetime
    current_period_end: datetime | None
    cancelled_at: datetime | None


class ActivityItem(BaseModel):
    at: datetime
    kind: str
    title: str
    ref_id: uuid.UUID | None = None


# ----------------------------------------------------------------- agents
class AgentBrief(BaseModel):
    id: uuid.UUID
    full_name: str


# ----------------------------------------------------------------- tickets
class TicketOut(ORM):
    id: uuid.UUID
    number: int
    subject: str
    description: str | None
    category: str | None
    priority: Priority
    status: TicketStatus
    ai_handling_status: AIHandlingStatus
    tags: list[str]
    customer_id: uuid.UUID
    conversation_id: uuid.UUID | None
    assigned_agent_id: uuid.UUID | None
    merged_into_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None
    first_response_at: datetime | None
    resolution_due_at: datetime | None
    sla_status: str | None
    reopened_count: int
    is_demo: bool
    customer: CustomerBrief | None = None
    assigned_agent: AgentBrief | None = None


class TicketCreateIn(BaseModel):
    customer_id: uuid.UUID
    subject: str = Field(min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=20000)
    category: str | None = Field(default=None, max_length=60)
    priority: Priority = Priority.NORMAL
    tags: list[str] = Field(default_factory=list, max_length=20)
    assigned_agent_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None


class TicketUpdateIn(BaseModel):
    subject: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=20000)
    category: str | None = Field(default=None, max_length=60)
    priority: Priority | None = None
    status: TicketStatus | None = None
    tags: list[str] | None = Field(default=None, max_length=20)
    # Explicit null unassigns; omit to leave unchanged.
    assigned_agent_id: uuid.UUID | None | Literal["unchanged"] = "unchanged"


class BulkTicketIn(BaseModel):
    ticket_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    status: TicketStatus | None = None
    priority: Priority | None = None
    assigned_agent_id: uuid.UUID | None | Literal["unchanged"] = "unchanged"


class MergeIn(BaseModel):
    source_ticket_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)


class TicketEventOut(ORM):
    id: uuid.UUID
    actor_type: str
    actor_user_id: uuid.UUID | None
    event_type: str
    from_value: str | None
    to_value: str | None
    data: dict
    created_at: datetime


class NoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=10000)


class NoteOut(ORM):
    id: uuid.UUID
    body: str
    author_user_id: uuid.UUID | None
    is_ai_drafted: bool
    created_at: datetime
    author_name: str | None = None


class DuplicateCandidate(BaseModel):
    ticket: TicketOut
    similarity: float


# ----------------------------------------------------------------- conversations
class MessageOut(ORM):
    id: uuid.UUID
    sender_type: MessageSender
    sender_user_id: uuid.UUID | None
    original_text: str
    normalized_text: str | None
    language: str | None
    is_mixed_language: bool
    ai_annotations: dict | None
    attachments: list[dict]
    edited_at: datetime | None
    edited_text: str | None
    created_at: datetime
    sender_name: str | None = None


class ConversationOut(ORM):
    id: uuid.UUID
    channel: Channel
    status: ConversationStatus
    handling_mode: HandlingMode
    priority: Priority
    sentiment: Sentiment | None
    category: str | None
    subject: str | None
    language: str | None
    summary: str | None
    unread_count: int
    last_message_at: datetime | None
    first_response_at: datetime | None
    resolved_at: datetime | None
    escalation_reason: str | None
    handoff_summary: dict | None = None
    pending_question: dict | None = None
    created_at: datetime
    is_demo: bool
    is_test: bool = False
    csat_score: int | None = None
    csat_comment: str | None = None
    csat_submitted_at: datetime | None = None
    customer: CustomerBrief
    assigned_agent: AgentBrief | None = None
    last_message_preview: str | None = None
    last_message_sender: MessageSender | None = None
    ticket_id: uuid.UUID | None = None
    ticket_number: int | None = None


class ConversationDetail(ConversationOut):
    messages: list[MessageOut]
    notes: list[NoteOut]


class SendMessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=10000)
    client_message_id: str | None = Field(default=None, max_length=80)


class EditMessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=10000)


class ConversationUpdateIn(BaseModel):
    status: ConversationStatus | None = None
    priority: Priority | None = None
    handling_mode: HandlingMode | None = None
    category: str | None = Field(default=None, max_length=60)
    assigned_agent_id: uuid.UUID | None | Literal["unchanged"] = "unchanged"


class EscalateIn(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)
    assign_to: uuid.UUID | None = None


class CustomerMessageIn(BaseModel):
    """Simulates an inbound customer message (dashboard test channel). The widget uses its own public API."""

    text: str = Field(min_length=1, max_length=10000)


class TypingIn(BaseModel):
    is_typing: bool


InboxFolder = Literal[
    "all", "unassigned", "mine", "ai", "waiting_customer", "waiting_agent", "escalated", "resolved", "archived"
]
