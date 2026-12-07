"""Provider selection with retry + deterministic fallback."""

import asyncio

from app.ai.providers.base import LLMProvider, ProviderError, ReplyRequest, UnderstandingRequest
from app.ai.providers.heuristic import HeuristicProvider
from app.ai.schemas import GeneratedReply, JudgeVerdict, ProviderMeta, Understanding
from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger("ai.provider")
_override: LLMProvider | None = None


def set_provider_override(provider: LLMProvider | None) -> None:
    """Tests and the eval runner inject providers here."""
    global _override
    _override = provider


def primary_provider() -> LLMProvider:
    if _override is not None:
        return _override
    s = get_settings()
    if s.llm_provider == "gemini" and s.gemini_api_key and s.gemini_api_key.get_secret_value():
        from app.ai.providers.gemini import GeminiProvider

        return GeminiProvider(s.gemini_api_key.get_secret_value(), s.gemini_chat_model, s.llm_timeout_seconds)
    return HeuristicProvider()


def provider_status() -> dict:
    s = get_settings()
    configured = bool(s.gemini_api_key and s.gemini_api_key.get_secret_value())
    return {
        "provider": "gemini" if configured else "heuristic",
        "configured": configured,
        "model": s.gemini_chat_model if configured else "rules-v1",
        "fallback": "heuristic",
        "pricing_configured": s.llm_price_input_per_m is not None and s.llm_price_output_per_m is not None,
    }


async def understand(req: UnderstandingRequest) -> tuple[Understanding, ProviderMeta]:
    provider = primary_provider()
    last_error = None
    for attempt in range(2):
        try:
            return await provider.understand(req)
        except ProviderError as exc:
            last_error = str(exc)
            log.warning("understand_failed", provider=provider.name, attempt=attempt + 1, error=last_error)
            await asyncio.sleep(0.3 * (attempt + 1))
    result, meta = await HeuristicProvider().understand(req)
    meta.fallback_reason = last_error
    return result, meta


async def reply(req: ReplyRequest) -> tuple[GeneratedReply, ProviderMeta]:
    provider = primary_provider()
    try:
        return await provider.reply(req)
    except ProviderError as exc:
        log.warning("reply_failed", provider=provider.name, error=str(exc))
        out, meta = await HeuristicProvider().reply(req)
        meta.fallback_reason = str(exc)
        return out, meta


async def judge(customer_text: str, reply_text: str, language: str) -> tuple[JudgeVerdict | None, ProviderMeta | None]:
    """LLM opinion on soft dimensions, or (None, None) when no judge is available. Failures never block a reply;
    the deterministic checks still run and decide on their own."""
    provider = primary_provider()
    fn = getattr(provider, "judge", None)
    if fn is None:
        return None, None
    try:
        return await fn(customer_text, reply_text, language)
    except ProviderError as exc:
        log.warning("judge_failed", provider=provider.name, error=str(exc))
        return None, None


async def draft_article(topic: str, questions: list[str], language: str) -> tuple[str | None, ProviderMeta | None]:
    """LLM-drafted FAQ (with placeholders for facts), or (None, None) when no model is available."""
    provider = primary_provider()
    fn = getattr(provider, "draft_article", None)
    if fn is None:
        return None, None
    try:
        return await fn(topic, questions, language)
    except ProviderError as exc:
        log.warning("draft_failed", provider=provider.name, error=str(exc))
        return None, None


async def translate(text: str, target: str) -> tuple[str | None, ProviderMeta | None]:
    """Model translation, or (None, None) when no model is configured. Never a fake or word-by-word translation."""
    provider = primary_provider()
    fn = getattr(provider, "translate", None)
    if fn is None:
        return None, None
    try:
        return await fn(text, target)
    except ProviderError as exc:
        log.warning("translate_failed", provider=provider.name, error=str(exc))
        return None, None


def estimate_cost(input_tokens: int, output_tokens: int) -> float | None:
    """Only when per-token prices are configured; otherwise unknown (never fabricated)."""
    s = get_settings()
    if s.llm_price_input_per_m is None or s.llm_price_output_per_m is None:
        return None
    return round(input_tokens / 1e6 * s.llm_price_input_per_m + output_tokens / 1e6 * s.llm_price_output_per_m, 6)
