from dataclasses import dataclass, field
from typing import Literal, Protocol

from app.ai.schemas import GeneratedReply, ProviderMeta, Understanding

ReplyKind = Literal["clarify", "handoff", "safe_reply", "acknowledge", "answer"]


@dataclass
class UnderstandingRequest:
    original_text: str
    normalized_hint: str
    language_hint: str
    history: list[dict] = field(default_factory=list)  # [{"role": "customer"|"agent"|"ai", "text": ...}]
    pending_question: dict | None = None
    entity_memory: dict = field(default_factory=dict)
    customer_orders: list[str] = field(default_factory=list)  # e.g. ["ORD-10482 (delivered, 2026-11-20)"]
    agent_language: str = "en"  # internal summaries are written for agents in the workspace language


@dataclass
class ReplyRequest:
    kind: ReplyKind
    language: str
    customer_name: str
    understanding_summary: str
    clarification: dict | None = None  # Clarification as dict
    handoff_reason: str | None = None
    latest_customer_text: str = ""
    facts: list[str] = field(default_factory=list)  # verified statements from tools
    sources: list[dict] = field(default_factory=list)  # [{"title", "section", "excerpt"}] from the knowledge base
    also_handing_off: bool = False
    sentiment: str | None = None  # negative / highly_frustrated -> acknowledge the trouble first


class LLMProvider(Protocol):
    name: str

    async def understand(self, req: UnderstandingRequest) -> tuple[Understanding, ProviderMeta]: ...

    async def reply(self, req: ReplyRequest) -> tuple[GeneratedReply, ProviderMeta]: ...


class ProviderError(Exception):
    pass
