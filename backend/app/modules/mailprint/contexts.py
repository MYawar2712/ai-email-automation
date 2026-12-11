"""Who a message is to, and which writing context applies (colleague, client, casual, ...)."""

import re
from dataclasses import dataclass

CONTEXTS = {
    "professional": "Professional (default)",
    "colleague": "Colleagues",
    "client": "Clients",
    "customer_support": "Customer support",
    "vendor": "Vendors and suppliers",
    "casual": "Friends and family",
}
RELATIONSHIPS = ("colleague", "client", "customer", "vendor", "personal", "unknown")
_RELATIONSHIP_TO_CONTEXT = {
    "colleague": "colleague",
    "client": "client",
    "customer": "customer_support",
    "vendor": "vendor",
    "personal": "casual",
    "unknown": "professional",
}
_CATEGORY_TO_CONTEXT = {
    "customer_support": "customer_support",
    "complaint": "customer_support",
    "invoices_payments": "customer_support",
    "business_development": "vendor",
    "sales_inquiry": "client",
    "pricing_inquiry": "client",
    "partnership": "professional",
    "recruitment": "professional",
}
FREE_MAIL = {
    "gmail.com",
    "googlemail.com",
    "outlook.com",
    "hotmail.com",
    "hotmail.co.uk",
    "live.com",
    "msn.com",
    "yahoo.com",
    "yahoo.co.uk",
    "icloud.com",
    "me.com",
    "mac.com",
    "aol.com",
    "proton.me",
    "protonmail.com",
    "gmx.com",
    "gmx.de",
    "web.de",
    "mail.com",
    "yandex.com",
    "zoho.com",
    "btinternet.com",
    "sky.com",
    "virginmedia.com",
    "orange.fr",
    "free.fr",
}
CONTEXT_CONFIDENCE_FLOOR = 0.6


def domain_of(address: str) -> str:
    return address.rsplit("@", 1)[-1].lower() if "@" in address else ""


@dataclass(frozen=True)
class Inferred:
    relationship: str
    confidence: float


def infer_relationship(
    contact_email: str, own_email: str, *, formality: float | None = None
) -> Inferred:
    contact_domain, own_domain = domain_of(contact_email), domain_of(own_email)
    if contact_domain and contact_domain == own_domain and own_domain not in FREE_MAIL:
        return Inferred("colleague", 0.9)
    if contact_domain in FREE_MAIL:
        if formality is not None and formality < 0.4:
            return Inferred("personal", 0.75)
        return Inferred("personal", 0.55)
    return Inferred("unknown", 0.0)


@dataclass(frozen=True)
class ContextChoice:
    key: str
    confidence: float
    reason: str


def resolve_context(
    relationship: str,
    relationship_confidence: float,
    *,
    category_key: str | None = None,
    user_set: bool = False,
) -> ContextChoice:
    if user_set:
        return ContextChoice(
            _RELATIONSHIP_TO_CONTEXT.get(relationship, "professional"),
            1.0,
            "you set this contact's type",
        )
    by_category = _CATEGORY_TO_CONTEXT.get(category_key or "")
    by_relationship = _RELATIONSHIP_TO_CONTEXT.get(relationship, "professional")
    if relationship != "unknown" and relationship_confidence >= CONTEXT_CONFIDENCE_FLOOR:
        # A known colleague writing about a support issue is still a colleague.
        return ContextChoice(
            by_relationship, relationship_confidence, f"contact is a {relationship}"
        )
    if by_category:
        return ContextChoice(by_category, 0.7, f"email is about {category_key}")
    if relationship != "unknown":
        return ContextChoice(by_relationship, relationship_confidence, f"likely a {relationship}")
    return ContextChoice("professional", 0.5, "no strong signal; using your default style")


# --- Language ---------------------------------------------------------------------------------

_STOPWORDS = {
    "en": {"the", "and", "you", "for", "that", "with", "have", "this", "are", "will", "thanks"},
    "fr": {"le", "la", "les", "et", "vous", "pour", "que", "avec", "est", "merci", "une"},
    "de": {"der", "die", "und", "sie", "ich", "mit", "das", "ist", "nicht", "danke", "für"},
    "es": {"el", "la", "los", "que", "para", "con", "por", "una", "gracias", "usted", "está"},
    "it": {"il", "che", "per", "con", "una", "sono", "grazie", "non", "della", "questo"},
    "pt": {"que", "para", "com", "uma", "obrigado", "você", "não", "está", "por", "isso"},
    "nl": {"het", "een", "dat", "voor", "met", "zijn", "niet", "bedankt", "ook", "maar"},
}
_TOKEN = re.compile(r"[a-zà-ÿ]+")


def detect_language(text: str) -> str:
    tokens = _TOKEN.findall(text.lower())
    if len(tokens) < 4:
        return "und"
    scores = {lang: sum(1 for t in tokens if t in words) for lang, words in _STOPWORDS.items()}
    best = max(scores, key=lambda k: scores[k])
    return best if scores[best] >= 2 else "und"
