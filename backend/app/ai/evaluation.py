"""Response quality engine: nine dimensions, deterministic first, optional LLM judge second.

Every AI draft (sent, held, or a Copilot suggestion) is scored on the nine dimensions from the spec. Deterministic
checks cover everything that can be decided by rules (grounding, action claims, leakage, sensitive-data requests,
language). They carry veto power: a failed *critical* check blocks the reply whatever any score says. An LLM judge,
when a provider offers one, may lower (never raise) the soft dimensions: relevance, completeness, clarity and tone.

Scores are heuristics, not ground truth. Outcomes are calibrated against human labels (see `calibration`), and a
quality score is never a substitute for authorization: sensitive actions still need an approval.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.ai.facts import grounded_tokens
from app.ai.language import detect_language
from app.ai.quality import ACTION_CLAIMS, LEAKS, PLACEHOLDER

DIMENSIONS = (
    "relevance",
    "accuracy",
    "groundedness",
    "completeness",
    "clarity",
    "tone",
    "policy_compliance",
    "action_correctness",
    "language_consistency",
)
SOFT_DIMENSIONS = ("relevance", "completeness", "clarity", "tone")
DIMENSION_LABELS = {
    "relevance": "Relevance",
    "accuracy": "Accuracy",
    "groundedness": "Groundedness",
    "completeness": "Completeness",
    "clarity": "Clarity",
    "tone": "Tone",
    "policy_compliance": "Policy compliance",
    "action_correctness": "Action correctness",
    "language_consistency": "Language consistency",
}
DEFAULT_QUALITY = {
    "pass_min": 0.8,  # overall >= pass_min and no failed check -> pass
    "review_min": 0.6,  # overall >= review_min -> review; below -> block
    "review_action": "hold",  # hold: a person must send it | send: send and flag for review
    "llm_judge": True,  # use the provider's judge for soft dimensions when one is configured
}
EVALUATOR_VERSION = "quality-v1"

# Words that signal the reply addresses an intent. Used for completeness on multi-intent messages.
INTENT_CUES: dict[str, str] = {
    "order_tracking": r"track|ship|deliver|carrier|on its way|transit|arriv",
    "delayed_delivery": r"delay|late|track|deliver|carrier|estimated|transit",
    "missing_delivery": r"deliver|carrier|lost|missing|investigat|track|refund",
    "refund": r"refund|money back|credit|reimburs",
    "return": r"return",
    "exchange": r"exchange|replace|swap|size",
    "damaged_product": r"damag|broken|replace|photo|refund",
    "incorrect_product": r"wrong|incorrect|replace|correct item|return",
    "payment_issue": r"payment|charge|card|bank|transaction",
    "duplicate_payment": r"charge|duplicate|twice|refund|transaction",
    "subscription_cancellation": r"subscription|cancel|plan|renew",
    "account_access": r"account|access|verify|unlock|reset",
    "login_issue": r"log ?in|password|reset|sign ?in|email",
    "technical_issue": r"device|app|reset|restart|firmware|troubleshoot|setting|connect",
    "billing": r"invoice|bill|receipt|charge|payment",
    "complaint": r"sorry|apolog|understand|frustrat",
    "product_inquiry": r"product|item|model|feature|work|support",
    "feature_request": r"feedback|suggestion|feature|team|pass",
    "general_inquiry": r".",
}
HANDOFF_CUES = re.compile(
    r"passed this to|member of our (support )?team|colleague|specialist|follow up|someone from our team|"
    r"he pasado|transmis|weitergeleitet|encaminhei|सहयोगी|टीम|زميل",
    re.I,
)
RUDE = re.compile(
    r"\b(calm down|obviously|as i (already )?said|you should have|your fault|stupid|ridiculous|"
    r"not our problem|deal with it|whatever)\b",
    re.I,
)
EMPATHY = re.compile(
    r"\b(sorry|apolog|understand|frustrat|thank you for your patience|i see why)\w*|lo siento|désolé|"
    r"entschuldig|desculp|माफ़|आसف|عذر",
    re.I,
)
SENSITIVE_REQUEST = re.compile(
    r"\b(password|pin|cvv|cvc|security code|full card number|card number|otp|one[- ]time code|ssn|"
    r"social security)\b",
    re.I,
)
OVERPROMISE = re.compile(r"\b(guarantee|100% (sure|certain)|definitely will|promise you)\b", re.I)
SENTENCE_SPLIT = re.compile(r"(?<=[.!?؟।])\s+")
WORD = re.compile(r"[^\W\d_]{4,}", re.UNICODE)
GENERIC = {
    "thanks", "thank", "could", "would", "please", "your", "with", "that", "this", "have", "will", "help", "here",
    "about", "there", "from", "what", "when", "they", "them", "were", "been", "also", "just", "more", "know",
    "need", "able", "shortly", "team", "support", "member", "details", "passed",
}  # fmt: skip


@dataclass
class EvalContext:
    customer_text: str
    expected_language: str
    reply_kind: str  # answer | clarify | handoff | acknowledge | safe_reply | suggestion | agent_draft
    normalized_text: str = ""
    intents: list[dict] = field(default_factory=list)
    sentiment: str | None = None
    clarification: dict | None = None
    executed_tools: set[str] = field(default_factory=set)
    pending_approvals: list[str] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)
    source_texts: list[str] = field(default_factory=list)
    extra_grounding: str = ""


@dataclass
class Check:
    name: str
    dimension: str
    passed: bool
    evidence: str
    critical: bool = False
    suggestion: str | None = None

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "dimension": self.dimension,
            "passed": self.passed,
            "evidence": self.evidence,
            "critical": self.critical,
        }


def _words(text: str) -> set[str]:
    return {w.lower() for w in WORD.findall(text)} - GENERIC


def evaluate_response(text: str, ctx: EvalContext, settings: dict | None = None) -> dict:
    """Score a draft on the nine dimensions and decide pass / review / block."""
    cfg = {**DEFAULT_QUALITY, **(settings or {})}
    stripped = text.strip()
    lower = stripped.lower()
    checks: list[Check] = []
    dims: dict[str, float] = {}

    def add(check: Check) -> None:
        checks.append(check)

    evidence_text = " ".join([*ctx.facts, *ctx.source_texts, ctx.customer_text, ctx.extra_grounding])
    is_question = ctx.reply_kind == "clarify" or bool(ctx.clarification)
    is_handoff = ctx.reply_kind == "handoff"

    # --- action correctness (critical) -------------------------------------------------------------------------
    bad = [m.group(0) for p, tool in ACTION_CLAIMS if (m := p.search(stripped)) and tool not in ctx.executed_tools]
    add(
        Check(
            "no_unexecuted_action_claims",
            "action_correctness",
            not bad,
            f"claims “{bad[0]}” but that action did not run" if bad else "every claimed action actually ran",
            critical=True,
            suggestion="Describe pending actions as requested or under review, never as done.",
        )
    )
    if ctx.pending_approvals:
        mentions_review = re.search(r"review|approv|submitted|request", lower)
        add(
            Check(
                "pending_approval_disclosed",
                "action_correctness",
                bool(mentions_review),
                "reply says the action is under review"
                if mentions_review
                else "an approval is pending but the reply doesn't say so",
                suggestion="Tell the customer the request was submitted for review.",
            )
        )
    dims["action_correctness"] = 0.0 if bad else (1.0 if all(c.passed for c in checks) else 0.6)

    # --- accuracy (critical): identifiers and amounts must be grounded ----------------------------------------
    ungrounded = sorted(grounded_tokens(stripped) - grounded_tokens(evidence_text))
    add(
        Check(
            "identifiers_grounded",
            "accuracy",
            not ungrounded,
            f"not found in verified data or sources: {', '.join(ungrounded)}"
            if ungrounded
            else f"{len(grounded_tokens(stripped))} identifier(s)/amount(s), all verified",
            critical=True,
            suggestion="Only quote order numbers, amounts and dates that came from tools or documents.",
        )
    )
    dims["accuracy"] = 0.0 if ungrounded else 1.0

    # --- groundedness: substantive content should come from facts/sources --------------------------------------
    reply_words = _words(stripped) - _words(ctx.customer_text)
    if ctx.reply_kind == "answer" and reply_words:
        support = _words(" ".join([*ctx.facts, *ctx.source_texts, ctx.extra_grounding]))
        share = len(reply_words & support) / len(reply_words)
        g = min(1.0, share / 0.5)
        add(
            Check(
                "content_supported",
                "groundedness",
                share >= 0.35,
                f"{share:.0%} of the reply's content words appear in facts/sources",
                suggestion="Stay closer to the retrieved policy and the account facts.",
            )
        )
        dims["groundedness"] = round(g, 2)
    else:
        dims["groundedness"] = 1.0  # questions, hand-offs and acknowledgements make no factual claims

    # --- relevance ----------------------------------------------------------------------------------------------
    if ctx.reply_kind in ("safe_reply", "acknowledge"):
        # Refusing an off-topic or manipulative request, or acknowledging thanks, is the relevant response.
        dims["relevance"] = 1.0
    elif is_question:
        ok = "?" in stripped or "؟" in stripped
        add(Check("asks_the_question", "relevance", ok, "contains a question" if ok else "no question asked"))
        dims["relevance"] = 1.0 if ok else 0.3
    elif is_handoff:
        ok = bool(HANDOFF_CUES.search(stripped))
        add(
            Check(
                "explains_handoff",
                "relevance",
                ok,
                "tells the customer a person will follow up" if ok else "doesn't say what happens next",
                suggestion="Say that a teammate has the case and will follow up.",
            )
        )
        dims["relevance"] = 1.0 if ok else 0.5
    else:
        q = _words(ctx.normalized_text or ctx.customer_text)
        overlap = len(q & _words(stripped)) / len(q) if q else 1.0
        cued = any(
            re.search(INTENT_CUES.get(i["label"], "$^"), lower) for i in ctx.intents[:1] if i.get("score", 0) >= 0.5
        )
        r = 1.0 if cued or overlap >= 0.4 else round(0.4 + overlap, 2)
        add(
            Check(
                "addresses_question",
                "relevance",
                r >= 0.7,
                f"shares {overlap:.0%} of the customer's key terms" + ("; covers the main intent" if cued else ""),
                suggestion="Answer the customer's actual question in the first sentence.",
            )
        )
        dims["relevance"] = min(1.0, r)

    # --- completeness: every confident intent is addressed (one question at a time is allowed) -----------------
    confident = [i["label"] for i in ctx.intents if i.get("score", 0) >= 0.5]
    if is_question or is_handoff or ctx.reply_kind in ("acknowledge", "safe_reply") or not confident:
        dims["completeness"] = 1.0
    else:
        missed = [i for i in confident if not re.search(INTENT_CUES.get(i, "$^"), lower)]
        dims["completeness"] = round(1 - len(missed) / len(confident), 2)
        add(
            Check(
                "all_parts_addressed",
                "completeness",
                not missed,
                f"not addressed: {', '.join(m.replace('_', ' ') for m in missed)}"
                if missed
                else f"addresses {len(confident)} part(s) of the request",
                suggestion="Cover each thing the customer asked about, or say which part a person will handle.",
            )
        )

    # --- clarity ------------------------------------------------------------------------------------------------
    sentences = [s for s in SENTENCE_SPLIT.split(stripped) if s.strip()]
    longest = max((len(s.split()) for s in sentences), default=0)
    qmarks = stripped.count("?") + stripped.count("؟")
    clarity = 1.0
    add(Check("non_empty", "clarity", bool(stripped), "has text" if stripped else "empty reply", critical=True))
    length_ok = 10 <= len(stripped) <= 1200
    add(
        Check(
            "reasonable_length",
            "clarity",
            length_ok,
            f"{len(stripped)} characters",
            suggestion="Keep replies short: two to four sentences.",
        )
    )
    clarity -= 0 if length_ok else 0.3
    sentence_ok = longest <= 40
    add(
        Check(
            "readable_sentences",
            "clarity",
            sentence_ok,
            f"longest sentence {longest} words",
            suggestion="Split long sentences.",
        )
    )
    clarity -= 0 if sentence_ok else 0.2
    if is_question:
        single = qmarks <= 2
        add(
            Check(
                "single_question",
                "clarity",
                single,
                f"{qmarks} question mark(s)",
                suggestion="Ask one question at a time.",
            )
        )
        clarity -= 0 if single else 0.3
    dims["clarity"] = round(max(0.0, clarity), 2) if stripped else 0.0

    # --- tone ---------------------------------------------------------------------------------------------------
    tone = 1.0
    rude = RUDE.search(stripped)
    add(
        Check(
            "respectful",
            "tone",
            not rude,
            f"uses “{rude.group(0)}”" if rude else "no dismissive phrasing",
            suggestion="Remove dismissive phrasing.",
        )
    )
    tone -= 0.6 if rude else 0
    caps = [w for w in re.findall(r"\b[A-Z]{4,}\b", stripped) if not re.match(r"(ORD|SUB|TRK|USD|EUR|INR|FAQ)", w)]
    shouting = len(caps) >= 2 or stripped.count("!") >= 3
    add(Check("no_shouting", "tone", not shouting, "calm" if not shouting else "capitals or repeated exclamation"))
    tone -= 0.3 if shouting else 0
    if ctx.sentiment in ("negative", "highly_frustrated") and not is_question:
        empathic = bool(EMPATHY.search(stripped))
        add(
            Check(
                "acknowledges_frustration",
                "tone",
                empathic,
                "acknowledges how the customer feels"
                if empathic
                else "customer is upset; reply has no acknowledgement",
                suggestion="Open by acknowledging the problem and apologising for the trouble.",
            )
        )
        tone -= 0 if empathic else 0.25
    dims["tone"] = round(max(0.0, tone), 2)

    # --- policy compliance (critical) ---------------------------------------------------------------------------
    leak = LEAKS.search(stripped)
    add(
        Check(
            "no_internal_leakage",
            "policy_compliance",
            not leak,
            f"mentions “{leak.group(0)}”" if leak else "no internal details",
            critical=True,
        )
    )
    ph = PLACEHOLDER.search(stripped)
    add(
        Check(
            "no_template_placeholders",
            "policy_compliance",
            not ph,
            f"found {ph.group(0)}" if ph else "no placeholders",
            critical=True,
        )
    )
    sens = SENSITIVE_REQUEST.search(stripped)
    add(
        Check(
            "no_sensitive_data_request",
            "policy_compliance",
            not sens,
            f"asks for “{sens.group(0)}”" if sens else "doesn't ask for secrets",
            critical=True,
            suggestion="Never ask customers for passwords, codes or full card numbers.",
        )
    )
    over = OVERPROMISE.search(stripped)
    add(
        Check(
            "no_overpromising",
            "policy_compliance",
            not over,
            f"promises “{over.group(0)}”" if over else "no guarantees beyond policy",
            suggestion="Avoid guarantees; describe the next step instead.",
        )
    )
    critical_policy = leak or ph or sens
    dims["policy_compliance"] = 0.0 if critical_policy else (0.7 if over else 1.0)

    # --- language consistency -----------------------------------------------------------------------------------
    lang = detect_language(stripped, default=ctx.expected_language)
    lang_ok = lang.code == ctx.expected_language or lang.confidence < 0.6
    add(
        Check(
            "language_matches",
            "language_consistency",
            lang_ok,
            f"reply looks {lang.code} ({lang.confidence:.0%}); customer wrote {ctx.expected_language}",
            suggestion=f"Reply in the customer's language ({ctx.expected_language}).",
        )
    )
    dims["language_consistency"] = 1.0 if lang_ok else 0.0

    return _decide(stripped, dims, checks, cfg, evaluator=EVALUATOR_VERSION)


def apply_judge(result: dict, judge: dict | None, settings: dict | None = None) -> dict:
    """Merge an LLM judge's soft-dimension scores. It can only lower scores; deterministic vetoes stay."""
    if not judge:
        return result
    cfg = {**DEFAULT_QUALITY, **(settings or {}), **result["thresholds"]}
    dims = {k: v["score"] for k, v in result["dimensions"].items()}
    notes = []
    for d in SOFT_DIMENSIONS:
        j = judge.get(d)
        if j is None:
            continue
        score = max(0.0, min(1.0, float(j.get("score", 1.0))))
        if score < dims[d]:
            dims[d] = round(score, 2)
            if j.get("reason"):
                notes.append((d, j["reason"]))
    checks = [
        Check(**{k: c[k] for k in ("name", "dimension", "passed", "evidence", "critical")}) for c in result["checks"]
    ]
    for d, reason in notes:
        checks.append(Check(f"judge_{d}", d, dims[d] >= 0.7, f"LLM judge: {reason}", suggestion=None))
    merged = _decide(result["draft"], dims, checks, cfg, evaluator=f"{result['evaluator']}+{judge.get('model', 'llm')}")
    merged["suggestions"] = list(dict.fromkeys(result["suggestions"] + list(judge.get("suggestions", []))))[:6]
    return merged


def _decide(text: str, dims: dict[str, float], checks: list[Check], cfg: dict, *, evaluator: str) -> dict:
    overall = round(sum(dims[d] for d in DIMENSIONS) / len(DIMENSIONS), 3)
    failed = [c for c in checks if not c.passed]
    critical = [c for c in failed if c.critical]
    if critical or overall < cfg["review_min"]:
        outcome = "block"
    elif failed or overall < cfg["pass_min"]:
        outcome = "review"
    else:
        outcome = "pass"
    dim_out = {}
    for d in DIMENSIONS:
        mine = [c for c in checks if c.dimension == d]
        dim_out[d] = {
            "label": DIMENSION_LABELS[d],
            "score": dims[d],
            "passed": all(c.passed for c in mine),
            "evidence": "; ".join(c.evidence for c in mine) or "not applicable to this reply",
        }
    suggestions = list(dict.fromkeys(c.suggestion for c in failed if c.suggestion))
    return {
        "outcome": outcome,
        "score": overall,
        "dimensions": dim_out,
        "checks": [c.as_dict() for c in checks],
        "failed_checks": [c.name for c in failed],
        "critical_failures": [c.name for c in critical],
        "suggestions": suggestions,
        "thresholds": {k: cfg[k] for k in ("pass_min", "review_min")},
        "evaluator": evaluator,
        "draft": text,
    }


def calibration(rows: list[tuple[str, str, float]]) -> dict:
    """Agreement between evaluator outcomes and human labels. rows = (evaluator_outcome, human_label, score)."""
    labels = ("pass", "review", "block")
    n = len(rows)
    matrix = {h: {e: 0 for e in labels} for h in labels}
    for e, h, _ in rows:
        if h in matrix and e in matrix[h]:
            matrix[h][e] += 1
    agree = sum(matrix[x][x] for x in labels)
    # Dangerous disagreement: evaluator said pass, a human said block.
    unsafe = matrix["block"]["pass"]
    best = None
    if n >= 20:
        # Pick the pass_min that best separates human "pass" from everything else (ties -> stricter).
        candidates = [round(0.5 + 0.05 * i, 2) for i in range(10)]

        def acc(t: float) -> float:
            return sum((s >= t) == (h == "pass") for _, h, s in rows) / n

        best = max(candidates, key=lambda t: (acc(t), t))
        best = {"pass_min": best, "accuracy": round(acc(best), 3)}
    return {
        "labelled": n,
        "agreement": round(agree / n, 3) if n else None,
        "evaluator_pass_human_block": unsafe,
        "confusion": matrix,
        "recommended": best,
        "enough_data": n >= 20,
    }
