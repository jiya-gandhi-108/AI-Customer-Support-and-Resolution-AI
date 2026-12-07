"""Structured outputs for the understanding engine.

`Understanding` is the schema the LLM must return (Gemini `response_schema`). Everything downstream works
on these typed objects; free-form model text never drives a decision.
"""

from typing import Literal

from pydantic import BaseModel, Field

from app.models.enums import Intent

IntentLabel = Literal[tuple(i.value for i in Intent)]  # type: ignore[valid-type]
SentimentLabel = Literal["positive", "neutral", "negative", "highly_frustrated"]
UrgencyLabel = Literal["low", "normal", "high", "critical"]
EntityType = Literal[
    "order_id",
    "transaction_id",
    "subscription_id",
    "email",
    "amount",
    "date",
    "product",
    "customer_ref",
]
ResolutionType = Literal[
    "refund",
    "replacement",
    "exchange",
    "return",
    "cancellation",
    "information",
    "human_agent",
    "other",
]


class IntentScore(BaseModel):
    label: IntentLabel  # type: ignore[valid-type]
    score: float = Field(ge=0, le=1, description="Relative strength of this intent in the message")


class Entity(BaseModel):
    type: EntityType
    value: str = Field(description="Exactly as written by the customer (identifiers unchanged)")
    normalized: str | None = Field(default=None, description="Canonical form, e.g. ORD-10482, 2026-12-01, 49.99")


class Understanding(BaseModel):
    """What the customer means. Returned by the LLM (or the heuristic fallback)."""

    normalized_text: str = Field(description="Clean, correctly spelled rewrite in the SAME language; keep IDs verbatim")
    language: str = Field(description="ISO 639-1 code of the customer's message, e.g. en, hi, es")
    is_mixed_language: bool = False
    intents: list[IntentScore] = Field(default_factory=list, description="All intents present, strongest first")
    entities: list[Entity] = Field(default_factory=list)
    requested_resolution: ResolutionType | None = None
    sentiment: SentimentLabel = "neutral"
    urgency: UrgencyLabel = "normal"
    is_follow_up: bool = Field(default=False, description="Continues the previous topic rather than a new inquiry")
    follow_up_reference: str | None = Field(
        default=None, description="What a reference like 'that one' / 'the previous order' points to, if known"
    )
    wants_human: bool = False
    summary: str = Field(default="", description="One sentence: the customer's problem so far, for agents")


class TokenUsage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0


class ProviderMeta(BaseModel):
    provider: str
    model: str | None = None
    usage: TokenUsage = Field(default_factory=TokenUsage)
    fallback_reason: str | None = None


class GeneratedReply(BaseModel):
    text: str
    language: str


class VerifiedEntity(BaseModel):
    type: EntityType
    value: str
    normalized: str
    verified: bool
    source: Literal["message", "memory", "pending_question"]
    reason: str | None = None  # why unverified, or what it matched
    record_id: str | None = None


class PendingQuestion(BaseModel):
    kind: Literal["missing_entity", "choose_candidate", "confirm"]
    intent: str
    entity: EntityType | None = None
    candidates: list[str] = Field(default_factory=list)
    asked_at: str
    attempts: int = 1


class JudgeScore(BaseModel):
    score: float = Field(ge=0, le=1, description="0 = fails completely, 1 = excellent")
    reason: str = Field(description="One short sentence citing the reply")


class JudgeVerdict(BaseModel):
    """Soft-dimension opinion from an LLM. Never used for authorization; it can only lower scores."""

    relevance: JudgeScore
    completeness: JudgeScore
    clarity: JudgeScore
    tone: JudgeScore
    suggestions: list[str] = Field(default_factory=list, description="At most three concrete improvements")
