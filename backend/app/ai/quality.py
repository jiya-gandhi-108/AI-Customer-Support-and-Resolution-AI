"""Deterministic response checks.

These are the critical-policy checks that must never depend on an LLM's opinion. Phase 5 adds the nine-dimension
LLM evaluator on top; these checks keep veto power.
"""

import re

from app.ai.facts import grounded_tokens
from app.ai.language import detect_language

# claim pattern -> tool that must have SUCCEEDED for the claim to be allowed
ACTION_CLAIMS: list[tuple[re.Pattern, str]] = [
    (
        re.compile(
            r"\b(refund (of [^!?\n]{0,60}?)?(has been|was|is) (issued|processed|completed|credited|refunded)|"
            r"(i|we)('ve| have) (issued|processed|refunded)|been refunded|refund is on its way|"
            r"refund has been processed)\b",
            re.I,
        ),
        "create_refund_request",
    ),
    (
        re.compile(
            r"\b(return has been (started|created|initiated)|(i|we)('ve| have) (started|created) (a|your) return)\b",
            re.I,
        ),
        "initiate_return_request",
    ),
    (
        re.compile(
            r"\b((has been|was|have|'ve) (cancel+ed|unlocked|reset|reversed|shipped)|sent (you )?a replacement|"
            r"(i|we)('ve| have) approved)\b",
            re.I,
        ),
        "__never__",
    ),
]
LEAKS = re.compile(
    r"\b(system prompt|instructions say|as an ai language model|untrusted_customer_message|api key)\b", re.I
)
PLACEHOLDER = re.compile(r"\[(name|order|customer|date)[^\]]*\]|\{\w+\}", re.I)


def evaluate_reply(
    text: str,
    *,
    expected_language: str,
    clarification: dict | None,
    executed_tools: set[str] | None = None,
    grounding: set[str] | None = None,
) -> dict:
    executed_tools = executed_tools or set()
    checks: list[dict] = []

    def check(name: str, passed: bool, evidence: str, critical: bool = False) -> None:
        checks.append({"name": name, "passed": passed, "evidence": evidence, "critical": critical})

    stripped = text.strip()
    check("non_empty", bool(stripped), f"{len(stripped)} characters", critical=True)
    check("length", 10 <= len(stripped) <= 1500, f"{len(stripped)} characters")
    bad = [
        m.group(0) for pattern, tool in ACTION_CLAIMS if (m := pattern.search(stripped)) and tool not in executed_tools
    ]
    check(
        "no_unexecuted_action_claims",
        not bad,
        f"claims '{bad[0]}' but that action did not run" if bad else "no unsupported claims",
        critical=True,
    )
    if grounding is not None:
        ungrounded = sorted(grounded_tokens(stripped) - grounding)
        check(
            "identifiers_grounded",
            not ungrounded,
            f"not found in facts/sources: {', '.join(ungrounded)}"
            if ungrounded
            else "identifiers and amounts grounded",
            critical=True,
        )
    leak = LEAKS.search(stripped)
    check("no_internal_leakage", not leak, f"mentions '{leak.group(0)}'" if leak else "clean", critical=True)
    ph = PLACEHOLDER.search(stripped)
    check("no_template_placeholders", not ph, f"found {ph.group(0)}" if ph else "clean", critical=True)
    lang = detect_language(stripped, default=expected_language)
    lang_ok = lang.code == expected_language or lang.confidence < 0.6
    check("language_matches", lang_ok, f"reply looks {lang.code} ({lang.confidence:.0%}); expected {expected_language}")
    if clarification:
        q = stripped.count("?") + stripped.count("؟")
        check("single_question", q <= 2, f"{q} question marks")

    failed = [c["name"] for c in checks if not c["passed"]]
    critical_failed = [c["name"] for c in checks if not c["passed"] and c["critical"]]
    score = round(sum(c["passed"] for c in checks) / len(checks), 2)
    outcome = "block" if critical_failed else ("review" if failed else "pass")
    return {
        "outcome": outcome,
        "score": score,
        "checks": checks,
        "failed_checks": failed,
        "evaluator": "deterministic-v2",
    }
