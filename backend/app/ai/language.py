"""Deterministic language identification: Unicode script + stopword evidence.

Fast first pass (and the fallback when no LLM is configured). The LLM's language judgement, when available,
is reconciled with this result in the graph; identifiers are ignored when scoring.
"""

import re
from dataclasses import dataclass

STOPWORDS: dict[str, set[str]] = {
    "en": {
        "the",
        "is",
        "my",
        "i",
        "you",
        "it",
        "not",
        "and",
        "to",
        "of",
        "where",
        "what",
        "have",
        "was",
        "for",
        "this",
        "please",
        "order",
        "refund",
        "can",
        "me",
        "a",
        "your",
        "on",
        "with",
        "still",
        "why",
    },
    "es": {
        "el",
        "la",
        "los",
        "las",
        "de",
        "que",
        "mi",
        "no",
        "es",
        "por",
        "para",
        "pedido",
        "hola",
        "gracias",
        "dónde",
        "donde",
        "está",
        "esta",
        "un",
        "una",
        "y",
        "con",
        "he",
        "recibido",
        "cuándo",
        "reembolso",
    },
    "fr": {
        "le",
        "la",
        "les",
        "de",
        "des",
        "je",
        "mon",
        "ma",
        "pas",
        "est",
        "une",
        "un",
        "et",
        "pour",
        "bonjour",
        "merci",
        "commande",
        "remboursement",
        "reçu",
        "toujours",
        "où",
        "n'ai",
        "j'ai",
        "avec",
        "vous",
    },
    "de": {
        "der",
        "die",
        "das",
        "und",
        "ist",
        "ich",
        "nicht",
        "mein",
        "meine",
        "bestellung",
        "ein",
        "eine",
        "kam",
        "kaputt",
        "was",
        "nun",
        "mit",
        "für",
        "hallo",
        "danke",
        "noch",
        "wo",
        "bitte",
        "lieferung",
    },
    "pt": {
        "o",
        "a",
        "os",
        "as",
        "de",
        "que",
        "meu",
        "minha",
        "não",
        "é",
        "um",
        "uma",
        "pedido",
        "obrigado",
        "olá",
        "está",
        "atrasado",
        "quando",
        "chega",
        "reembolso",
        "com",
        "para",
        "recebi",
        "ainda",
    },
}
# Romanized Hindi markers (Hinglish code-switching).
HINGLISH = {
    "mera",
    "meri",
    "mere",
    "kab",
    "kya",
    "hai",
    "hain",
    "nahi",
    "nahin",
    "bhai",
    "aayega",
    "ayega",
    "kar",
    "diya",
    "diye",
    "tha",
    "thi",
    "ho",
    "gaya",
    "gya",
    "abhi",
    "tak",
    "kyun",
    "kyu",
    "paisa",
    "paise",
    "wapas",
    "jaldi",
    "yaar",
    "bhaiya",
    "karo",
    "kijiye",
    "mujhe",
    "hua",
    "nhi",
    "kb",
    "aaya",
    "aya",
}

_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_ARABIC = re.compile(r"[؀-ۿݐ-ݿ]")
_LATIN = re.compile(r"[A-Za-zÀ-ÿ]")
_WORDS = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?", re.UNICODE)


@dataclass(frozen=True)
class LanguageGuess:
    code: str
    confidence: float
    is_mixed: bool
    evidence: str


def detect_language(text: str, default: str = "en") -> LanguageGuess:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return LanguageGuess(default, 0.2, False, "no letters")
    dev = len(_DEVANAGARI.findall(text))
    arb = len(_ARABIC.findall(text))
    lat = len(_LATIN.findall(text))
    total = dev + arb + lat or 1
    if dev / total > 0.5:
        return LanguageGuess("hi", 0.95, lat / total > 0.15, "devanagari script")
    if arb / total > 0.5:
        return LanguageGuess("ar", 0.95, lat / total > 0.15, "arabic script")

    words = [w.lower() for w in _WORDS.findall(text)]
    if not words:
        return LanguageGuess(default, 0.3, False, "no words")
    hing = sum(w in HINGLISH for w in words)
    scores = {lang: sum(w in sw for w in words) for lang, sw in STOPWORDS.items()}
    if hing >= 2 or (hing >= 1 and hing >= max(scores.values())):
        return LanguageGuess("hi", min(0.9, 0.5 + 0.1 * hing), scores["en"] > 0, "romanized hindi markers")
    best = max(scores, key=lambda k: scores[k])
    ranked = sorted(scores.values(), reverse=True)
    if ranked[0] == 0:
        # Unknown Latin words (often typo-heavy English): low-confidence default.
        return LanguageGuess(default, 0.4, False, "no stopword evidence")
    margin = (ranked[0] - ranked[1]) / ranked[0]
    confidence = round(min(0.95, 0.45 + 0.1 * ranked[0]) * (0.6 + 0.4 * margin), 2)
    mixed = ranked[1] >= 2 and margin < 0.5
    return LanguageGuess(best, confidence, mixed, f"stopwords {scores}")
