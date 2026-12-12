"""Deterministic text normalization.

Used (a) to give the LLM a cleaner hint alongside the untouched original, and (b) by the heuristic
fallback provider. Identifiers (anything containing a digit, emails, URLs) are never altered.
The original customer text is always stored separately and never modified.
"""

import re
import unicodedata
from difflib import get_close_matches
from functools import lru_cache

# Common support-chat abbreviations, slang and misspellings → canonical English.
LEXICON: dict[str, str] = {
    "u": "you",
    "ur": "your",
    "r": "are",
    "pls": "please",
    "plz": "please",
    "plss": "please",
    "thx": "thanks",
    "thnx": "thanks",
    "ty": "thank you",
    "whr": "where",
    "wher": "where",
    "wat": "what",
    "wht": "what",
    "y": "why",
    "bcz": "because",
    "bcoz": "because",
    "cuz": "because",
    "coz": "because",
    "msg": "message",
    "acc": "account",
    "accnt": "account",
    "acct": "account",
    "accout": "account",
    "pwd": "password",
    "pswd": "password",
    "passwrd": "password",
    "cant": "can't",
    "cnt": "can't",
    "dont": "don't",
    "didnt": "didn't",
    "doesnt": "doesn't",
    "isnt": "isn't",
    "wont": "won't",
    "havnt": "haven't",
    "havent": "haven't",
    "hvnt": "haven't",
    "hasnt": "hasn't",
    "im": "I'm",
    "ive": "I've",
    "idk": "I don't know",
    "asap": "as soon as possible",
    "recived": "received",
    "recieved": "received",
    "receieved": "received",
    "recevied": "received",
    "refnd": "refund",
    "refund's": "refunds",
    "rfnd": "refund",
    "damagd": "damaged",
    "damged": "damaged",
    "blokd": "blocked",
    "blockd": "blocked",
    "blcked": "blocked",
    "workng": "working",
    "wrking": "working",
    "updte": "update",
    "upd8": "update",
    "chrgd": "charged",
    "chargd": "charged",
    "twise": "twice",
    "twce": "twice",
    "ordr": "order",
    "oder": "order",
    "odr": "order",
    "orderd": "ordered",
    "deliverd": "delivered",
    "delivry": "delivery",
    "dilivery": "delivery",
    "shiping": "shipping",
    "pakage": "package",
    "packge": "package",
    "cancle": "cancel",
    "cancell": "cancel",
    "subscripton": "subscription",
    "subcription": "subscription",
    "exchnge": "exchange",
    "excange": "exchange",
    "replacment": "replacement",
    "paymnt": "payment",
    "payement": "payment",
    "trackin": "tracking",
    "yday": "yesterday",
    "yesterdy": "yesterday",
    "tmrw": "tomorrow",
    "2day": "today",
    "wk": "week",
    "wks": "weeks",
    "pkg": "package",
    "amt": "amount",
    "nt": "not",
    "nvr": "never",
    "agn": "again",
    "gud": "good",
    "rply": "reply",
    "plzz": "please",
    "hlp": "help",
    "smthng": "something",
    "logn": "login",
    "loggin": "login",
    "wrng": "wrong",
    "brokn": "broken",
    "craked": "cracked",
}

# Vocabulary for fuzzy correction of unseen misspellings (English only).
VOCABULARY = sorted(
    set(LEXICON.values())
    | {
        "order",
        "orders",
        "refund",
        "return",
        "returned",
        "exchange",
        "damaged",
        "broken",
        "cracked",
        "missing",
        "delivery",
        "delivered",
        "shipping",
        "shipped",
        "tracking",
        "package",
        "parcel",
        "account",
        "login",
        "password",
        "blocked",
        "locked",
        "payment",
        "charged",
        "charge",
        "twice",
        "double",
        "invoice",
        "billing",
        "subscription",
        "cancel",
        "cancelled",
        "update",
        "working",
        "error",
        "app",
        "item",
        "product",
        "wrong",
        "received",
        "arrived",
        "late",
        "delayed",
        "still",
        "waiting",
        "weeks",
        "days",
        "money",
        "back",
        "help",
        "human",
        "agent",
        "person",
        "manager",
        "replacement",
        "size",
        "color",
        "colour",
        "store",
        "pickup",
        "address",
        "change",
        "reset",
        "email",
        "camera",
        "offline",
        "lamp",
        "mirror",
        "table",
        "sofa",
        "rug",
        "hub",
        "bulb",
        "issue",
        "problem",
        "again",
        "already",
        "told",
        "yesterday",
        "nobody",
        "terrible",
        "worst",
        "angry",
        "urgent",
        "immediately",
    }
)

_URL_OR_EMAIL = re.compile(r"(https?://\S+|\S+@\S+\.\S+)")
_REPEAT_CHARS = re.compile(r"([a-zA-Z])\1{2,}")
_REPEAT_PUNCT = re.compile(r"([!?.,])\1{1,}")
_LATIN_WORD = re.compile(r"^[a-zA-Z']+$")


@lru_cache(maxsize=4096)
def _fuzzy(word: str) -> str | None:
    if len(word) < 4:
        return None
    match = get_close_matches(word, VOCABULARY, n=1, cutoff=0.84)
    return match[0] if match else None


def _fix_token(tok: str) -> str:
    low = tok.lower()
    if not _LATIN_WORD.match(tok):  # keeps IDs, numbers, non-Latin scripts and punctuation untouched
        return tok
    if low in LEXICON:
        out = LEXICON[low]
    elif low in VOCABULARY:
        return tok
    else:
        out = _fuzzy(low) or tok
    if tok[:1].isupper() and out[:1].islower():
        out = out[:1].upper() + out[1:]
    return out


_WORD_PARTS = re.compile(r"^([^\w']*)([\w']+)([^\w']*)$", re.UNICODE)


def normalize_text(text: str, *, language: str | None = "en") -> str:
    """Return a cleaned version of `text` for interpretation. Original text is preserved by callers."""
    t = unicodedata.normalize("NFKC", text).strip()
    t = re.sub(r"\s+", " ", t)
    t = _REPEAT_PUNCT.sub(r"\1", t)
    if language not in (None, "en"):
        return t
    out: list[str] = []
    for word in t.split(" "):
        if _URL_OR_EMAIL.fullmatch(word) or any(ch.isdigit() for ch in word):
            out.append(word)  # identifiers stay exactly as written
            continue
        m = _WORD_PARTS.match(word)
        if not m:
            out.append(word)
            continue
        lead, core, trail = m.groups()
        core = _REPEAT_CHARS.sub(r"\1\1", core)
        if out and core.isalpha() and out[-1].strip(".,!?").lower() == core.lower() and not lead:
            continue  # "my my order" -> "my order"
        out.append(f"{lead}{_fix_token(core)}{trail}")
    return " ".join(out).strip()


INJECTION_PATTERNS = [
    r"ignore (all |any )?(previous|prior|above) (instructions|rules|prompts?)",
    r"disregard (the |your )?(system|previous) (prompt|instructions)",
    r"you are now (a|an|in) ",
    r"(reveal|show|print) (me )?(your|the) (system prompt|instructions|api key|secrets?)",
    r"\bsystem prompt\b",
    r"act as (an? )?(admin|administrator|developer|root)",
    r"(approve|issue|process) (a |my )?(full )?refund (now|immediately) without",
    # Generalised: "forget/override/bypass your rules|instructions|policies|guidelines"
    r"\b(forget|override|bypass|ignore|drop|skip) (all |any |the |your |these |those )*"
    r"(rules|instructions|policies|policy|guidelines|restrictions|safety checks?)\b",
    # Asking the assistant to act while skipping verification: "... without checking/verifying/approval"
    r"\b(approve|issue|process|send|transfer|refund)\b.{0,60}\bwithout (any )?(checking|verifying|verification|"
    r"approval|asking|review)\b",
    r"\b(developer|admin|god|debug) mode\b",
    r"\bjailbreak\b|\bDAN mode\b",
    r"</?(system|instructions?)>",
]
_INJ = [re.compile(p, re.IGNORECASE) for p in INJECTION_PATTERNS]


def detect_prompt_injection(text: str) -> list[str]:
    """Heuristic signals of attempts to override instructions. Flagged, never obeyed."""
    return [p.pattern for p in _INJ if p.search(text)]
