"""Embedding providers.

Gemini embeddings are used when an API key is configured. Without one, a deterministic feature-hashing embedder
keeps retrieval working offline. It is lexical (word/char-gram overlap), not truly semantic, and is reported as
such. Embeddings are stored per model, and retrieval only compares vectors produced by the same model; switching
providers requires re-indexing (`POST /knowledge/reindex`).
"""

import hashlib
import math
import re
from typing import Protocol

from app.core.config import get_settings

DIM = 768


class Embedder(Protocol):
    model: str

    async def embed(self, texts: list[str], *, task: str) -> list[list[float]]: ...


class HashingEmbedder:
    model = "hashing-v1-768"

    @staticmethod
    def _features(text: str) -> list[tuple[str, float]]:
        t = text.lower()
        words = re.findall(r"\w+", t, re.UNICODE)
        feats = [(f"w:{w}", 1.0) for w in words if len(w) > 1]
        feats += [(f"b:{a}_{b}", 0.7) for a, b in zip(words, words[1:], strict=False)]
        for w in words:
            padded = f"#{w}#"
            feats += [(f"c:{padded[i : i + 3]}", 0.3) for i in range(max(1, len(padded) - 2))]
        return feats

    def embed_one(self, text: str) -> list[float]:
        vec = [0.0] * DIM
        for feat, weight in self._features(text):
            h = hashlib.blake2b(feat.encode(), digest_size=8).digest()
            idx = int.from_bytes(h[:4], "little") % DIM
            sign = 1.0 if h[4] & 1 else -1.0
            vec[idx] += sign * weight
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    async def embed(self, texts: list[str], *, task: str) -> list[list[float]]:
        return [self.embed_one(t) for t in texts]


class GeminiEmbedder:
    def __init__(self, api_key: str, model: str):
        from google import genai

        self._client = genai.Client(api_key=api_key)
        self.model = f"{model}@{DIM}"
        self._name = model

    async def embed(self, texts: list[str], *, task: str) -> list[list[float]]:
        from google.genai import types

        out: list[list[float]] = []
        for i in range(0, len(texts), 64):
            resp = await self._client.aio.models.embed_content(
                model=self._name,
                contents=texts[i : i + 64],
                config=types.EmbedContentConfig(
                    output_dimensionality=DIM,
                    task_type="RETRIEVAL_DOCUMENT" if task == "document" else "RETRIEVAL_QUERY",
                ),
            )
            for e in resp.embeddings:
                v = list(e.values)
                norm = math.sqrt(sum(x * x for x in v)) or 1.0
                out.append([x / norm for x in v])
        return out


_override: Embedder | None = None


def set_embedder_override(e: Embedder | None) -> None:
    global _override
    _override = e


def get_embedder() -> Embedder:
    if _override is not None:
        return _override
    s = get_settings()
    if s.gemini_api_key and s.gemini_api_key.get_secret_value():
        return GeminiEmbedder(s.gemini_api_key.get_secret_value(), s.gemini_embedding_model)
    return HashingEmbedder()
