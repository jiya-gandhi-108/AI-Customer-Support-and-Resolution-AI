"""Import every model so Alembic autogenerate and metadata.create_all see the full schema."""

from app.models.ai import (
    AgentExecution,
    AgentTrace,
    ApprovalRequest,
    EvaluationRun,
    ResponseQualityScore,
    ToolCall,
)
from app.models.commerce import CommerceRequest, Customer, Order, Product, Subscription
from app.models.knowledge import DocumentChunk, Embedding, KnowledgeDocument, KnowledgeGapEvent, KnowledgeGapRecord
from app.models.ops import (
    AuditLog,
    AutomationExecution,
    AutomationRule,
    Integration,
    Notification,
    SLAEvent,
    SLAPolicy,
    SupportedLanguage,
    WidgetConfiguration,
    WidgetSession,
)
from app.models.support import Conversation, InternalNote, Message, Ticket, TicketEvent
from app.models.tenancy import Organization, OrganizationMember, Role, User, UserSession

__all__ = [
    "AgentExecution",
    "CommerceRequest",
    "AgentTrace",
    "ApprovalRequest",
    "AuditLog",
    "AutomationExecution",
    "AutomationRule",
    "Conversation",
    "Customer",
    "DocumentChunk",
    "Embedding",
    "EvaluationRun",
    "Integration",
    "InternalNote",
    "KnowledgeDocument",
    "KnowledgeGapEvent",
    "KnowledgeGapRecord",
    "Message",
    "Notification",
    "Order",
    "Organization",
    "OrganizationMember",
    "Product",
    "ResponseQualityScore",
    "Role",
    "SLAEvent",
    "SLAPolicy",
    "Subscription",
    "SupportedLanguage",
    "Ticket",
    "TicketEvent",
    "ToolCall",
    "User",
    "UserSession",
    "WidgetConfiguration",
    "WidgetSession",
]
