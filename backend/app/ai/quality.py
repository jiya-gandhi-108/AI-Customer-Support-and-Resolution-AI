"""Critical-policy patterns shared by the quality engine (`app/ai/evaluation.py`).

These decide on their own and never depend on an LLM's opinion.
"""

import re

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
