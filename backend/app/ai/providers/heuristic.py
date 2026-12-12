"""Deterministic fallback provider.

Used when no LLM key is configured, when the LLM fails after a retry, and as a measured baseline in the
evaluation runner. It is intentionally transparent (keyword + fuzzy rules), and its accuracy is reported by
the eval runner like any other provider — it is not assumed to be good.
"""

import re

from app.ai.entities import regex_entities
from app.ai.language import detect_language
from app.ai.normalize import normalize_text
from app.ai.providers.base import ReplyRequest, UnderstandingRequest
from app.ai.schemas import Entity, GeneratedReply, IntentScore, ProviderMeta, Understanding

# intent -> list of (regex, weight). Patterns run on lowercased original + normalized text.
INTENT_RULES: dict[str, list[tuple[str, float]]] = {
    "order_tracking": [
        (r"\b(where|track|tracking|status)\b.*\b(order|package|parcel)\b", 0.8),
        (r"\b(order|package)\b.*\b(where|status)\b", 0.7),
        (r"\btrack(ing)?\b", 0.6),
        (r"dónde está|où est|wo ist|onde está", 0.6),
    ],
    "delayed_delivery": [
        (r"\b(late|delay(ed)?|supposed to arrive|still (not|waiting)|taking (so )?long|any update)\b", 0.75),
        (r"atrasad|retras|en retard|verspätet|verzögert", 0.8),
    ],
    "missing_delivery": [
        (r"\b(not|never|haven't|didn't|hasn't) (yet )?(received|arrived|got|get|come)\b", 0.85),
        (r"\b(missing|lost) (order|package|parcel|delivery)\b", 0.85),
        (r"\b(order|package|parcel|delivery|shipment)\b[^.?!]{0,30}\b(is|was|got|been|says|marked( as)?) lost\b", 0.85),
        (
            r"no (he )?recibido|pas reçu|nicht (erhalten|angekommen)|não (recebi|chegou)|nahi (aaya|mila)|नहीं (आया|मिला)|لم (أستلم|يصل)",
            0.85,
        ),
    ],
    "refund": [(r"\brefund(s|ed)?\b|money back|reembolso|rembours|rückerstattung|erstattung|استرداد|रिफंड", 0.85)],
    "return": [(r"\breturn(ing)?\b|send (it )?back|devolver|devolución|retourner|zurücksenden|rücksendung", 0.7)],
    "exchange": [
        (r"\bexchange\b|swap|different size|bigger size|smaller size|cambiar|échanger|umtauschen|trocar", 0.8)
    ],
    "damaged_product": [
        (r"\b(damaged|broken|cracked|shattered|dent(ed)?|defective|scratched)\b", 0.85),
        (r"dañad|roto|cassé|endommagé|kaputt|beschädigt|danificad|quebrad|टूट", 0.85),
    ],
    "incorrect_product": [
        (r"\b(wrong|incorrect|different) (item|product|color|colour|size|one)\b", 0.85),
        (r"\b(ordered|orderd) .+ but (got|received)\b|\bgot the .+ but\b", 0.8),
    ],
    "payment_issue": [
        (
            r"\bpayment (failed|declined|error|issue|problem)\b|\b(money|amount) (got )?deducted\b|card (declined|charged)",
            0.85,
        )
    ],
    "duplicate_payment": [
        (
            r"\b(charged|billed|paid|deducted) (me )?(twice|two times|double|2 times)\b|\bdouble (charge|charged|payment)\b|duplicate (charge|payment)",
            0.95,
        )
    ],
    "subscription_cancellation": [
        (r"\bcancel\b.*\b(subscription|plan|membership|care)\b|\b(subscription|plan|membership)\b.*\bcancel", 0.9),
        (r"\bunsubscribe\b|stop (my )?(subscription|plan|billing)", 0.8),
    ],
    "account_access": [
        (r"\baccount\b.*\b(blocked|locked|suspended|disabled|hacked)\b|\b(blocked|locked) (out|account)\b", 0.9)
    ],
    "login_issue": [
        (
            r"\b(can't|cannot|unable to|not able to) (log ?in|sign ?in)\b|\blog ?in (issue|problem|error)\b|password reset|reset (my )?password|forgot (my )?password",
            0.85,
        )
    ],
    "technical_issue": [
        (
            r"\b(not working|stopped working|doesn't work|isn't working|crash(es|ed|ing)?|bug|error|offline|keeps (going|disconnecting)|blinks?|won't (turn|connect|pair))\b",
            0.75,
        ),
        (r"\bafter (the )?update\b", 0.6),
    ],
    "product_inquiry": [
        (
            r"\b(does|do|is|can|will) (the |it |this |they )?.{0,40}\b(work|fit|support|compatible|come with|have)\b.*\?",
            0.7,
        ),
        (r"\b(specs?|dimensions|compatib|in stock|available in)\b", 0.6),
    ],
    "billing": [
        (r"\b(invoice|receipt|bill|gst|vat|tax) (copy|request|for|needed)?\b|\bneed (an? )?(invoice|receipt)\b", 0.8)
    ],
    "complaint": [
        (r"\b(terrible|worst|awful|horrible|unacceptable|ridiculous|disgusting|pathetic|scam|fraud)\b", 0.75),
        (r"\b(nobody|no one) (is )?(helping|replying|responding)\b|already told|complain", 0.75),
    ],
    "feature_request": [
        (r"\b(would (love|like) (it )?if|please add|feature request|it would be (great|nice)|suggestion)\b", 0.8)
    ],
    "general_inquiry": [
        (
            r"\b(open|hours|opening|closing|location|address|contact|phone number)\b.*\?|\bare you open\b|\br u open\b",
            0.6,
        )
    ],
}
QUESTION_RE = re.compile(
    r"\?$|^(do|does|did|can|could|is|are|will|would|how|what|when|where|which|who|why)\b",
    re.IGNORECASE,
)
HUMAN_RE = re.compile(
    r"\b(human|real person|agent|representative|manager|supervisor|talk to (someone|a person)|"
    r"call me|speak to)\b|hablar con (una persona|un agente)|parler à (un|une) (humain|conseiller)|"
    r"mit einem (menschen|mitarbeiter)",
    re.IGNORECASE,
)
NEG_WORDS = re.compile(
    r"\b(not|never|still|again|angry|upset|annoyed|disappointed|bad|problem|issue|wrong|broken|"
    r"damaged|late|missing|fix|unacceptable|frustrat\w*)\b",
    re.IGNORECASE,
)
STRONG_NEG = re.compile(
    r"\b(worst|terrible|horrible|ridiculous|unacceptable|scam|fraud|furious|disgusting|pathetic|"
    r"already told|nobody is helping|fix this now|right now|immediately|lawyer|chargeback)\b|!!+",
    re.IGNORECASE,
)
SHOUTING = re.compile(r"\b[A-Z]{4,}\b")  # case-sensitive on purpose: ALL-CAPS words
POS_WORDS = re.compile(
    r"\b(thanks|thank you|great|awesome|love|perfect|appreciate|happy|gracias|merci|danke|obrigad|"
    r"shukriya|dhanyavaad|شكرا)\b",
    re.IGNORECASE,
)
URGENT = re.compile(r"\b(urgent|asap|immediately|right now|today|emergency|now!)\b|!!+", re.IGNORECASE)


class HeuristicProvider:
    name = "heuristic"

    async def understand(self, req: UnderstandingRequest) -> tuple[Understanding, ProviderMeta]:
        return self.understand_sync(req), ProviderMeta(provider=self.name, model="rules-v1")

    def understand_sync(self, req: UnderstandingRequest) -> Understanding:
        lang = detect_language(req.original_text)
        normalized = normalize_text(req.original_text, language=lang.code)
        haystack = f"{req.original_text.lower()} \n {normalized.lower()}"

        scores: dict[str, float] = {}
        for intent, rules in INTENT_RULES.items():
            best = 0.0
            for pattern, weight in rules:
                if re.search(pattern, haystack, re.IGNORECASE):
                    best = max(best, weight)
            if best:
                scores[intent] = best
        # Resolve common overlaps.
        if "duplicate_payment" in scores:
            scores.pop("payment_issue", None)
        if "missing_delivery" in scores and "delayed_delivery" in scores:
            scores["delayed_delivery"] *= 0.8
        if "refund" in scores and "return" in scores and re.search(r"returned", haystack):
            scores["return"] *= 0.6

        entities: list[Entity] = regex_entities(req.original_text)
        if not scores and entities and req.pending_question:
            scores[req.pending_question.get("intent", "general_inquiry")] = 0.6
        if not scores and QUESTION_RE.search(req.original_text.strip()) and len(req.original_text.split()) >= 3:
            # A plain question with no recognised topic is a general inquiry: retrieval decides whether we can
            # answer it from the knowledge base, otherwise it is handed off. Scored just above intent_min (0.5) and below every keyword rule (>= 0.6).
            scores["general_inquiry"] = 0.55

        wants_human = bool(HUMAN_RE.search(req.original_text))
        strong = len(STRONG_NEG.findall(req.original_text)) + len(
            [w for w in SHOUTING.findall(req.original_text) if not w.startswith(("ORD", "SUB", "TXN"))]
        )
        neg = len(NEG_WORDS.findall(haystack))
        pos = len(POS_WORDS.findall(haystack))
        if strong >= 1 and (neg >= 1 or strong >= 2):
            sentiment = "highly_frustrated"
        elif neg > pos:
            sentiment = "negative"
        elif pos > neg:
            sentiment = "positive"
        else:
            sentiment = "neutral"
        urgency = "high" if URGENT.search(req.original_text) or sentiment == "highly_frustrated" else "normal"
        if "duplicate_payment" in scores and sentiment == "highly_frustrated":
            urgency = "critical"

        intents = [IntentScore(label=k, score=round(v, 2)) for k, v in sorted(scores.items(), key=lambda kv: -kv[1])]
        top = intents[0].label if intents else None
        resolution = {
            "refund": "refund",
            "return": "return",
            "exchange": "exchange",
            "subscription_cancellation": "cancellation",
            "order_tracking": "information",
        }.get(top or "")
        if wants_human:
            resolution = "human_agent"
        return Understanding(
            normalized_text=normalized,
            language=lang.code,
            is_mixed_language=lang.is_mixed,
            intents=intents[:3],
            entities=entities,
            requested_resolution=resolution,
            sentiment=sentiment,
            urgency=urgency,
            is_follow_up=False,
            wants_human=wants_human,
            summary=(f"Customer reports {top.replace('_', ' ')}." if top else "Customer message needs clarification."),
        )

    async def reply(self, req: ReplyRequest) -> tuple[GeneratedReply, ProviderMeta]:
        return GeneratedReply(text=template_reply(req), language=req.language), ProviderMeta(
            provider=self.name, model="templates-v1"
        )


T = {
    "greet_anon": {
        "en": "Hi!",
        "es": "¡Hola!",
        "fr": "Bonjour !",
        "de": "Hallo!",
        "pt": "Olá!",
        "hi": "नमस्ते!",
        "ar": "مرحباً!",
    },
    "greet": {
        "en": "Hi {name},",
        "es": "Hola {name},",
        "fr": "Bonjour {name},",
        "de": "Hallo {name},",
        "pt": "Olá {name},",
        "hi": "नमस्ते {name},",
        "ar": "مرحباً {name}،",
    },
    "sorry": {
        "en": "I'm sorry for the trouble.",
        "es": "Lamento las molestias.",
        "fr": "Je suis désolé pour ce désagrément.",
        "de": "Entschuldigen Sie die Unannehmlichkeiten.",
        "pt": "Desculpe pelo transtorno.",
        "hi": "असुविधा के लिए माफ़ी चाहते हैं।",
        "ar": "نعتذر عن الإزعاج.",
    },
    "ask_order": {
        "en": "could you share your order number (it starts with ORD-) so I can look into this?",
        "es": "¿podría indicarme su número de pedido (empieza por ORD-) para revisarlo?",
        "fr": "pourriez-vous m'indiquer votre numéro de commande (il commence par ORD-) ?",
        "de": "könnten Sie mir Ihre Bestellnummer (sie beginnt mit ORD-) mitteilen?",
        "pt": "poderia informar o número do seu pedido (começa com ORD-)?",
        "hi": "क्या आप अपना ऑर्डर नंबर (यह ORD- से शुरू होता है) बता सकते हैं?",
        "ar": "هل يمكنك مشاركة رقم طلبك (يبدأ بـ ORD-) لأتمكن من المساعدة؟",
    },
    "choose": {
        "en": "which order is this about? {options}",
        "es": "¿a qué pedido se refiere? {options}",
        "fr": "de quelle commande s'agit-il ? {options}",
        "de": "um welche Bestellung geht es? {options}",
        "pt": "a qual pedido se refere? {options}",
        "hi": "यह किस ऑर्डर के बारे में है? {options}",
        "ar": "عن أي طلب تتحدث؟ {options}",
    },
    "confirm": {
        "en": "is this about order {options}?",
        "es": "¿se trata del pedido {options}?",
        "fr": "s'agit-il de la commande {options} ?",
        "de": "geht es um die Bestellung {options}?",
        "pt": "trata-se do pedido {options}?",
        "hi": "क्या यह ऑर्डर {options} के बारे में है?",
        "ar": "هل يتعلق الأمر بالطلب {options}؟",
    },
    "unverified": {
        "en": "I couldn't find order {options} on your account. Could you double-check the number?",
        "es": "no encuentro el pedido {options} en su cuenta. ¿Podría verificar el número?",
        "fr": "je ne trouve pas la commande {options} sur votre compte. Pourriez-vous vérifier le numéro ?",
        "de": "ich finde die Bestellung {options} nicht in Ihrem Konto. Könnten Sie die Nummer prüfen?",
        "pt": "não encontrei o pedido {options} na sua conta. Poderia verificar o número?",
        "hi": "मुझे आपके खाते में ऑर्डर {options} नहीं मिला। क्या आप नंबर दोबारा जाँच सकते हैं?",
        "ar": "لم أجد الطلب {options} في حسابك. هل يمكنك التحقق من الرقم؟",
    },
    "ask_sub": {
        "en": "could you confirm which subscription you mean (it starts with SUB-)?",
        "es": "¿podría confirmar a qué suscripción se refiere?",
        "fr": "pourriez-vous confirmer l'abonnement concerné ?",
        "de": "welches Abonnement meinen Sie?",
        "pt": "poderia confirmar a qual assinatura se refere?",
        "hi": "आप किस सब्सक्रिप्शन की बात कर रहे हैं?",
        "ar": "أي اشتراك تقصد؟",
    },
    "unknown": {
        "en": "could you tell me a bit more about what you need help with?",
        "es": "¿podría contarme un poco más sobre lo que necesita?",
        "fr": "pourriez-vous m'en dire un peu plus sur votre demande ?",
        "de": "könnten Sie mir etwas mehr darüber sagen, wobei Sie Hilfe brauchen?",
        "pt": "poderia me contar um pouco mais sobre o que precisa?",
        "hi": "क्या आप थोड़ा और बता सकते हैं कि आपको किस चीज़ में मदद चाहिए?",
        "ar": "هل يمكنك إخباري بالمزيد عما تحتاج المساعدة فيه؟",
    },
    "handoff": {
        "en": "thanks for the details. I've passed this to a member of our support team, who will follow up here shortly.",
        "es": "gracias por los detalles. He pasado su caso a nuestro equipo de soporte, que le responderá aquí en breve.",
        "fr": "merci pour ces précisions. J'ai transmis votre demande à notre équipe, qui vous répondra ici rapidement.",
        "de": "danke für die Details. Ich habe Ihr Anliegen an unser Support-Team weitergegeben, das sich hier in Kürze meldet.",
        "pt": "obrigado pelos detalhes. Encaminhei seu caso para nossa equipe, que responderá aqui em breve.",
        "hi": "जानकारी के लिए धन्यवाद। मैंने आपका मामला हमारी सपोर्ट टीम को भेज दिया है, वे जल्द ही यहाँ जवाब देंगे।",
        "ar": "شكراً على التفاصيل. لقد أحلت طلبك إلى فريق الدعم وسيتواصلون معك هنا قريباً.",
    },
    "safe": {
        "en": "I can only help with questions about your orders and account. How can I help you today?",
        "es": "solo puedo ayudar con preguntas sobre sus pedidos y su cuenta. ¿En qué puedo ayudarle?",
        "fr": "je peux uniquement vous aider pour vos commandes et votre compte. Que puis-je faire pour vous ?",
        "de": "ich kann nur bei Fragen zu Ihren Bestellungen und Ihrem Konto helfen. Wie kann ich helfen?",
        "pt": "só posso ajudar com dúvidas sobre seus pedidos e sua conta. Como posso ajudar?",
        "hi": "मैं केवल आपके ऑर्डर और खाते से जुड़े सवालों में मदद कर सकता हूँ। मैं कैसे मदद करूँ?",
        "ar": "يمكنني المساعدة فقط في الأسئلة المتعلقة بطلباتك وحسابك. كيف يمكنني مساعدتك؟",
    },
}


def _t(key: str, lang: str) -> str:
    return T[key].get(lang) or T[key]["en"]


def template_reply(req: ReplyRequest) -> str:
    text = _template_reply(req)
    # After a full-sentence apology the next sentence must start with a capital ("… trouble. Thanks …").
    return re.sub(r"([.!?।]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), text)


def _template_reply(req: ReplyRequest) -> str:
    lang = req.language if req.language in T["greet"] else "en"
    first = (req.customer_name or "").split(" ")[0] or ""
    # No name (anonymous website visitors): a standalone greeting, so the next sentence starts a new one.
    greet = _t("greet", lang).format(name=first) if first else _t("greet_anon", lang)
    apologised = req.sentiment in ("negative", "highly_frustrated") and req.kind in ("answer", "handoff")
    if apologised:
        greet = f"{greet} {_t('sorry', lang)}"
    if req.kind == "clarify" and req.clarification:
        c = req.clarification
        labels = c.get("candidate_labels") or c.get("candidates") or []
        options = (
            "; ".join(f"{i + 1}) {lbl}" for i, lbl in enumerate(labels))
            if len(labels) > 1
            else (labels[0] if labels else "")
        )
        body = {
            "choose_candidate": _t("choose", lang),
            "confirm": _t("confirm", lang),
            "unverified_entity": _t("unverified", lang),
            "missing_entity": _t("ask_sub", lang) if c.get("entity") == "subscription_id" else _t("ask_order", lang),
        }.get(c.get("reason", ""), _t("unknown", lang))
        return f"{greet} {body.format(options=options)}"
    if req.kind == "safe_reply":
        return f"{greet} {_t('safe', lang)}"
    if req.kind == "acknowledge":
        return f"{greet} {_t('ack', lang)}"
    if req.kind == "answer":
        # Offline fallback: facts and knowledge excerpts are English; the quality gate holds non-English mismatches.
        body = " ".join(req.facts)
        if req.sources and not req.facts:
            # Account facts already answer action replies; quoting a loosely related policy would only add noise.
            src = req.sources[0]
            body = (
                body + " " if body else ""
            ) + f"according to our {src['title']} ({src['section']}): {src['excerpt']}"
        tail = f" {_t('handoff', lang)}" if req.also_handing_off else ""
        return f"{greet} {body}{tail}".strip()
    facts = (" " + " ".join(req.facts)) if req.facts else ""
    return f"{greet}{facts} {_t('handoff', lang)}"
