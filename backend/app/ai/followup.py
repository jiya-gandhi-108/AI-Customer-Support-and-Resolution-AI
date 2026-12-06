"""Follow-up understanding: short replies that only make sense in context.

"yes", "that one", "the previous order", "same issue", "I already sent it" are resolved against the
conversation's pending question and entity memory instead of being classified as new inquiries.
"""

import re
from dataclasses import dataclass, field

AFFIRM = {
    "yes",
    "y",
    "yeah",
    "yep",
    "yup",
    "ya",
    "ok",
    "okay",
    "k",
    "sure",
    "correct",
    "right",
    "exactly",
    "haan",
    "ha",
    "han",
    "ji",
    "sí",
    "si",
    "oui",
    "ja",
    "sim",
    "نعم",
    "हाँ",
    "हां",
    "that's it",
    "thats it",
    "that one",
    "this one",
    "that",
    "this",
}
NEGATE = {"no", "nope", "nah", "not that", "wrong one", "nahi", "nahin", "non", "nein", "não", "nao", "لا", "नहीं"}
# "one"/"two" are deliberately absent: "the second one" must not match "one".
ORDINALS = {
    "first": 0,
    "1st": 0,
    "second": 1,
    "2nd": 1,
    "third": 2,
    "3rd": 2,
    "fourth": 3,
    "4th": 3,
    "last": -1,
    "latest": -1,
    "most recent": -1,
    "previous": -1,
    "newest": -1,
}
SAME_ISSUE = re.compile(
    r"\b(same (issue|problem|thing)|again|still (not|no)|already (told|said|sent|mentioned)|"
    r"as i said|like i said|told (u|you) (this )?(yesterday|before|already))\b",
    re.IGNORECASE,
)
ALREADY_SENT = re.compile(
    r"\b(already (sent|gave|shared|provided|told)|i sent (it|that)|check (above|my last))\b", re.IGNORECASE
)


def _clean(text: str) -> str:
    return re.sub(r"[^\w\s']", " ", text.lower()).strip()


@dataclass
class FollowUpResolution:
    is_follow_up: bool = False
    affirmed: bool | None = None
    chosen_candidate: str | None = None
    refers_to_previous_issue: bool = False
    claims_already_provided: bool = False
    notes: list[str] = field(default_factory=list)


def resolve_follow_up(text: str, *, pending: dict | None, memory: dict) -> FollowUpResolution:
    res = FollowUpResolution()
    t = _clean(text)
    words = t.split()
    short = len(words) <= 6

    if SAME_ISSUE.search(text):
        res.refers_to_previous_issue = bool(memory.get("last_intents"))
        res.is_follow_up = res.refers_to_previous_issue
        res.notes.append("refers to an earlier issue")
    if ALREADY_SENT.search(text):
        res.claims_already_provided = True
        res.is_follow_up = True
        res.notes.append("customer says the information was already provided")

    if pending:
        candidates: list[str] = pending.get("candidates") or []
        # Explicit candidate mention ("ORD-10482" or just "10482").
        for cand in candidates:
            digits = re.sub(r"\D", "", cand)
            if cand.lower() in text.lower() or (digits and re.search(rf"\b{digits}\b", text)):
                res.chosen_candidate, res.is_follow_up = cand, True
                res.notes.append(f"chose {cand}")
                break
        if res.chosen_candidate is None and candidates:
            for word, idx in ORDINALS.items():
                if re.search(rf"\b{re.escape(word)}\b", t) and short:
                    if -len(candidates) <= idx < len(candidates):
                        res.chosen_candidate, res.is_follow_up = candidates[idx], True
                        res.notes.append(f"ordinal '{word}' -> {candidates[idx]}")
                    break
            if res.chosen_candidate is None and re.fullmatch(r"\s*[1-9]\s*", t) and int(t) <= len(candidates):
                res.chosen_candidate, res.is_follow_up = candidates[int(t) - 1], True
        if short and (t in AFFIRM or any(t.startswith(a + " ") for a in AFFIRM if len(a) > 2)):
            res.affirmed, res.is_follow_up = True, True
            if pending.get("kind") == "confirm" and len(candidates) == 1 and not res.chosen_candidate:
                res.chosen_candidate = candidates[0]
                res.notes.append(f"confirmed {candidates[0]}")
        elif short and (t in NEGATE or any(t.startswith(n + " ") for n in NEGATE)):
            res.affirmed, res.is_follow_up = False, True
        if short and not res.is_follow_up:
            # A short answer right after our question is most likely the answer to it.
            res.is_follow_up = True
            res.notes.append("short reply to a pending question")
    return res
