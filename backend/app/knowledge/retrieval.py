"""Hybrid retrieval: pgvector cosine similarity + PostgreSQL full-text rank, fused and filtered per tenant.

Tenant and activity filters are applied inside SQL before ranking, so other workspaces' chunks are never
candidates. A lightweight lexical re-rank (query term coverage) breaks ties. Results carry every score so
retrieval quality can be inspected and tracked.
"""

import re
import uuid
from dataclasses import asdict, dataclass

from sqlalchemy import func, literal, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.knowledge.embeddings import get_embedder
from app.models import DocumentChunk, Embedding, KnowledgeDocument

log = get_logger("knowledge.retrieval")
SEMANTIC_WEIGHT, KEYWORD_WEIGHT, COVERAGE_WEIGHT = 0.55, 0.30, 0.15
STOP = {
    "the",
    "a",
    "an",
    "is",
    "are",
    "my",
    "i",
    "you",
    "to",
    "of",
    "and",
    "or",
    "for",
    "in",
    "on",
    "it",
    "do",
    "does",
    "can",
    "what",
    "how",
    "me",
    "your",
    "with",
    "be",
    "this",
    "that",
    "was",
    "have",
    "has",
    "not",
    "please",
}


@dataclass
class Hit:
    chunk_id: str
    document_id: str
    document_title: str
    heading_path: str | None
    content: str
    category: str | None
    semantic: float
    keyword: float
    coverage: float
    score: float

    def as_source(self) -> dict:
        d = asdict(self)
        d["snippet"] = self.content[:400]
        return d


# Words that carry no topic in a support question.
FILLER = {
    "what", "how", "can", "could", "would", "will", "does", "did", "have", "has", "had", "please", "hello", "hey",
    "thanks", "thank", "need", "want", "know", "tell", "there", "any", "still", "help", "about", "with", "this",
    "that", "your", "yours", "mine", "when", "where", "which", "who", "why", "get", "got", "now", "just", "also",
    "really", "very", "much", "many", "some", "should", "they", "them", "their", "from", "into", "for", "the", "you",
    "hi", "ok", "okay", "pls", "plz", "do", "is", "are", "was", "were", "be", "it", "its", "if", "me", "we", "us",
    "our", "an", "on", "in", "at", "by", "or", "not", "dont", "don't", "cant", "can't", "isn't", "im", "i'm",
    "long", "take", "takes", "show", "ever", "same", "find", "found", "buy", "bought", "offer", "offers", "other",
    "hacen", "hace", "para", "pour", "est", "les", "des", "une", "como", "qué", "que", "wie", "ist", "der", "die",
}  # fmt: skip

IDENTIFIER_PREFIXES = {"ord", "sub", "trk", "txn"}


def is_relevant(hit: "Hit | dict") -> bool:
    """Single relevance rule used by the AI and the playground, so what agents test is what the AI does."""
    from app.core.config import get_settings

    st = get_settings()
    get = hit.get if isinstance(hit, dict) else lambda k: getattr(hit, k)
    if get("score") < st.retrieval_min_score:
        return False
    return get("coverage") >= st.retrieval_min_coverage or get("semantic") >= st.retrieval_strong_semantic


def _terms(q: str) -> list[str]:
    return [t for t in re.findall(r"\w+", q.lower(), re.UNICODE) if len(t) > 1 and t not in STOP][:24]


async def hybrid_search(
    db: AsyncSession,
    organization_id: uuid.UUID,
    query: str,
    *,
    k: int = 5,
    category: str | None = None,
    language: str | None = None,
    candidates: int = 25,
    categories: list[str] | None = None,
    track: bool = False,
) -> list[Hit]:
    terms = _terms(query)
    if not terms:
        return []
    # Order numbers and other identifiers never appear in policies; they shouldn't count against coverage.
    topic_terms = [
        t for t in terms if not any(c.isdigit() for c in t) and t not in IDENTIFIER_PREFIXES and t not in FILLER
    ] or terms
    base_filters = [
        DocumentChunk.organization_id == organization_id,
        KnowledgeDocument.is_active.is_(True),
        KnowledgeDocument.organization_id == organization_id,
    ]
    if category:
        base_filters.append(KnowledgeDocument.category == category)
    if categories:  # e.g. the website widget limited to public help categories
        base_filters.append(KnowledgeDocument.category.in_(categories))
    if language:
        base_filters.append(KnowledgeDocument.language == language)

    sem: dict[uuid.UUID, float] = {}
    embedder = get_embedder()
    try:
        qvec = (await embedder.embed([query], task="query"))[0]
        dist = Embedding.embedding.cosine_distance(qvec)
        rows = (
            await db.execute(
                select(DocumentChunk.id, (literal(1.0) - dist).label("sim"))
                .join(
                    Embedding,
                    (Embedding.chunk_id == DocumentChunk.id)
                    & (Embedding.model == embedder.model)
                    & (Embedding.organization_id == organization_id),
                )
                .join(KnowledgeDocument, KnowledgeDocument.id == DocumentChunk.document_id)
                .where(*base_filters)
                .order_by(dist)
                .limit(candidates)
            )
        ).all()
        sem = {cid: max(0.0, float(s)) for cid, s in rows}
    except Exception as exc:  # embedding provider down -> keyword-only retrieval, recorded in logs
        log.warning("semantic_search_unavailable", error=type(exc).__name__)

    tsq = func.to_tsquery(text("'simple'"), " | ".join(terms))
    rank = func.ts_rank_cd(DocumentChunk.search_vector, tsq)
    kw_rows = (
        await db.execute(
            select(DocumentChunk.id, rank.label("rank"))
            .join(KnowledgeDocument, KnowledgeDocument.id == DocumentChunk.document_id)
            .where(*base_filters, DocumentChunk.search_vector.op("@@")(tsq))
            .order_by(rank.desc())
            .limit(candidates)
        )
    ).all()
    max_rank = max((float(r) for _, r in kw_rows), default=0.0) or 1.0
    kw = {cid: float(r) / max_rank for cid, r in kw_rows}

    ids = set(sem) | set(kw)
    if not ids:
        return []
    details = (
        await db.execute(
            select(
                DocumentChunk.id,
                DocumentChunk.document_id,
                DocumentChunk.heading_path,
                DocumentChunk.content,
                KnowledgeDocument.title,
                KnowledgeDocument.category,
            )
            .join(KnowledgeDocument, KnowledgeDocument.id == DocumentChunk.document_id)
            .where(DocumentChunk.id.in_(ids), DocumentChunk.organization_id == organization_id)
        )
    ).all()
    hits = []
    for cid, did, heading, content, title, cat in details:
        lowered = f"{heading or ''} {content}".lower()
        coverage = sum(1 for t in topic_terms if t in lowered) / len(topic_terms) if topic_terms else 0.0
        s, kscore = sem.get(cid, 0.0), kw.get(cid, 0.0)
        score = SEMANTIC_WEIGHT * s + KEYWORD_WEIGHT * kscore + COVERAGE_WEIGHT * coverage
        hits.append(
            Hit(
                str(cid),
                str(did),
                title,
                heading,
                content,
                cat,
                round(s, 4),
                round(kscore, 4),
                round(coverage, 4),
                round(score, 4),
            )
        )
    hits.sort(key=lambda h: h.score, reverse=True)
    top = hits[:k]
    if track and top:
        await db.execute(
            update(KnowledgeDocument)
            .where(KnowledgeDocument.id.in_({uuid.UUID(h.document_id) for h in top}))
            .values(retrieval_count=KnowledgeDocument.retrieval_count + 1)
        )
    return top
