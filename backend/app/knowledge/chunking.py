"""Heading-aware chunking with overlap. Chunks never cross section boundaries."""

import re
from dataclasses import dataclass

from app.knowledge.parsing import Section


@dataclass
class Chunk:
    index: int
    heading_path: str
    content: str
    token_count: int


def estimate_tokens(text: str) -> int:
    # ~1.3 tokens per word for Latin scripts; non-space scripts fall back to characters / 3.
    words = len(text.split())
    return max(1, int(max(words * 1.3, len(text) / 4)))


_SENT = re.compile(r"(?<=[.!?؟।])\s+|\n+")


def chunk_sections(sections: list[Section], target: int = 350, overlap: int = 50) -> list[Chunk]:
    chunks: list[Chunk] = []
    for sec in sections:
        sentences = [s.strip() for s in _SENT.split(sec.text) if s.strip()]
        buf: list[str] = []
        size = 0
        for sent in sentences:
            t = estimate_tokens(sent)
            if buf and size + t > target:
                chunks.append(Chunk(len(chunks), sec.heading_path, " ".join(buf), size))
                # carry trailing sentences as overlap
                carry, csize = [], 0
                for prev in reversed(buf):
                    pt = estimate_tokens(prev)
                    if csize + pt > overlap:
                        break
                    carry.insert(0, prev)
                    csize += pt
                buf, size = carry, csize
            buf.append(sent)
            size += t
        if buf:
            chunks.append(Chunk(len(chunks), sec.heading_path, " ".join(buf), size))
    return chunks
