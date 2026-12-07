"""Google Gemini provider (google-genai SDK) with schema-constrained JSON output."""

from pydantic import ValidationError

from app.ai.prompts import (
    DRAFT_SYSTEM,
    JUDGE_SYSTEM,
    REPLY_SYSTEM,
    TRANSLATE_SYSTEM,
    UNDERSTAND_SYSTEM,
    draft_prompt,
    judge_prompt,
    reply_prompt,
    translate_prompt,
    understanding_prompt,
)
from app.ai.providers.base import ProviderError, ReplyRequest, UnderstandingRequest
from app.ai.schemas import GeneratedReply, JudgeVerdict, ProviderMeta, TokenUsage, Understanding


class GeminiProvider:
    name = "gemini"

    def __init__(self, api_key: str, model: str, timeout_s: float = 30.0):
        from google import genai

        self._client = genai.Client(api_key=api_key, http_options={"timeout": int(timeout_s * 1000)})
        self.model = model

    @staticmethod
    def _usage(resp) -> TokenUsage:
        meta = getattr(resp, "usage_metadata", None)
        if not meta:
            return TokenUsage()
        return TokenUsage(
            input_tokens=getattr(meta, "prompt_token_count", 0) or 0,
            output_tokens=(getattr(meta, "candidates_token_count", 0) or 0)
            + (getattr(meta, "thoughts_token_count", 0) or 0),
        )

    async def understand(self, req: UnderstandingRequest) -> tuple[Understanding, ProviderMeta]:
        from google.genai import types

        try:
            resp = await self._client.aio.models.generate_content(
                model=self.model,
                contents=understanding_prompt(req),
                config=types.GenerateContentConfig(
                    system_instruction=UNDERSTAND_SYSTEM,
                    response_mime_type="application/json",
                    response_schema=Understanding,
                    temperature=0,
                ),
            )
        except Exception as exc:  # network, quota, safety blocks
            raise ProviderError(f"gemini request failed: {type(exc).__name__}: {exc}") from exc
        meta = ProviderMeta(provider=self.name, model=self.model, usage=self._usage(resp))
        parsed = getattr(resp, "parsed", None)
        try:
            result = parsed if isinstance(parsed, Understanding) else Understanding.model_validate_json(resp.text or "")
        except ValidationError as exc:
            raise ProviderError(f"gemini returned invalid structure: {exc.error_count()} errors") from exc
        return result, meta

    async def reply(self, req: ReplyRequest) -> tuple[GeneratedReply, ProviderMeta]:
        from google.genai import types

        try:
            resp = await self._client.aio.models.generate_content(
                model=self.model,
                contents=reply_prompt(req),
                config=types.GenerateContentConfig(
                    system_instruction=REPLY_SYSTEM, temperature=0.3, max_output_tokens=400
                ),
            )
        except Exception as exc:
            raise ProviderError(f"gemini request failed: {type(exc).__name__}: {exc}") from exc
        text = (resp.text or "").strip()
        if not text:
            raise ProviderError("gemini returned an empty reply")
        return GeneratedReply(text=text, language=req.language), ProviderMeta(
            provider=self.name, model=self.model, usage=self._usage(resp)
        )

    async def judge(self, customer_text: str, reply_text: str, language: str) -> tuple[JudgeVerdict, ProviderMeta]:
        from google.genai import types

        try:
            resp = await self._client.aio.models.generate_content(
                model=self.model,
                contents=judge_prompt(customer_text, reply_text, language),
                config=types.GenerateContentConfig(
                    system_instruction=JUDGE_SYSTEM,
                    response_mime_type="application/json",
                    response_schema=JudgeVerdict,
                    temperature=0,
                ),
            )
            parsed = getattr(resp, "parsed", None)
            verdict = parsed if isinstance(parsed, JudgeVerdict) else JudgeVerdict.model_validate_json(resp.text or "")
        except Exception as exc:
            raise ProviderError(f"gemini judge failed: {type(exc).__name__}: {exc}") from exc
        return verdict, ProviderMeta(provider=self.name, model=self.model, usage=self._usage(resp))

    async def draft_article(self, topic: str, questions: list[str], language: str) -> tuple[str, ProviderMeta]:
        from google.genai import types

        try:
            resp = await self._client.aio.models.generate_content(
                model=self.model,
                contents=draft_prompt(topic, questions, language),
                config=types.GenerateContentConfig(
                    system_instruction=DRAFT_SYSTEM, temperature=0.2, max_output_tokens=900
                ),
            )
        except Exception as exc:
            raise ProviderError(f"gemini draft failed: {type(exc).__name__}: {exc}") from exc
        text = (resp.text or "").strip()
        if not text:
            raise ProviderError("gemini returned an empty draft")
        return text, ProviderMeta(provider=self.name, model=self.model, usage=self._usage(resp))

    async def translate(self, text: str, target: str) -> tuple[str, ProviderMeta]:
        from google.genai import types

        try:
            resp = await self._client.aio.models.generate_content(
                model=self.model,
                contents=translate_prompt(text, target),
                config=types.GenerateContentConfig(
                    system_instruction=TRANSLATE_SYSTEM, temperature=0, max_output_tokens=800
                ),
            )
        except Exception as exc:
            raise ProviderError(f"gemini translate failed: {type(exc).__name__}: {exc}") from exc
        out = (resp.text or "").strip()
        if not out:
            raise ProviderError("gemini returned an empty translation")
        return out, ProviderMeta(provider=self.name, model=self.model, usage=self._usage(resp))
