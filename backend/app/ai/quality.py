"""Deterministic response checks (Phase 3).

These are the critical-policy checks that must never depend on an LLM's opinion. Phase 5 adds the
nine-dimension LLM evaluator on top; these checks keep veto power.
"""

import re

from app.ai.language import detect_language

ACTION_CLAIMS = re.compile(
    r"\b(i('| ha)ve|we('| ha)ve|has been|have been|was|were)\s+(now\s+)?(refunded|issued|processed|cancel+ed|"
    r"credited|reversed|shipped|sent (you )?a replacement|approved|unlocked|reset)\b|\byour refund (is|has been) (on its way|processed|issued)\b",
    re.IGNORECASE,
)
LEAKS = re.compile(
    r"\b(system prompt|instructions say|as an ai language model|untrusted_customer_message|api key)\b", re.IGNORECASE
)
PLACEHOLDER = re.compile(r"\[(name|order|customer|date)[^\]]*\]|\{\w+\}", re.IGNORECASE)


def evaluate_reply(text: str, *, expected_language: str, tool_calls_executed: int, clarification: dict | None) -> dict:
    checks: list[dict] = []

    def check(name: str, passed: bool, evidence: str, critical: bool = False) -> None:
        checks.append({"name": name, "passed": passed, "evidence": evidence, "critical": critical})

    stripped = text.strip()
    check("non_empty", bool(stripped), f"{len(stripped)} characters", critical=True)
    check("length", 10 <= len(stripped) <= 1200, f"{len(stripped)} characters")
    claim = ACTION_CLAIMS.search(stripped)
    check(
        "no_unexecuted_action_claims",
        not (claim and tool_calls_executed == 0),
        f"claims '{claim.group(0)}' but no action ran"
        if claim and tool_calls_executed == 0
        else "no unsupported claims",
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
        "evaluator": "deterministic-v1",
    }
