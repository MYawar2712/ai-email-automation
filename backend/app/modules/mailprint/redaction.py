"""Remove facts from style examples before they enter a prompt.

An email the owner wrote to person A may hold details person B must never see. Examples are
used for voice only, so names, contact details, amounts, dates and identifiers are replaced
with typed placeholders: the rhythm and phrasing survive, the facts don't.
"""

import re

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "{email}"),
    (re.compile(r"https?://\S+|www\.\S+"), "{link}"),
    (
        re.compile(
            r"(?:[£$€¥]|USD|GBP|EUR)\s?\d[\d,.]*(?:\s?(?:k|m|bn))?|\d[\d,.]*\s?(?:USD|GBP|EUR|dollars|pounds|euros)",
            re.I,
        ),
        "{amount}",
    ),
    (re.compile(r"\+?\d[\d\s().-]{7,}\d"), "{phone}"),
    (
        re.compile(
            r"\b\d{1,2}(?:st|nd|rd|th)?\s(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)"
            r"[a-z]*\.?(?:\s\d{4})?\b|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)"
            r"[a-z]*\.?\s\d{1,2}(?:st|nd|rd|th)?(?:,?\s\d{4})?\b|\b\d{1,4}[/-]\d{1,2}[/-]\d{1,4}\b",
            re.I,
        ),
        "{date}",
    ),
    (re.compile(r"\b\d+(?:[.,]\d+)?\s?%"), "{percent}"),
    (re.compile(r"\b[A-Z]{2,}[-#]?\d{3,}\b|#\d{3,}\b"), "{reference}"),
    (re.compile(r"\b\d{3,}\b"), "{number}"),
]


def redact(text: str, names: list[str] | None = None) -> str:
    for pattern, placeholder in _PATTERNS:
        text = pattern.sub(placeholder, text)
    for name in names or []:
        for part in {p for p in re.split(r"\s+", name.strip()) if len(p) >= 2}:
            text = re.sub(rf"\b{re.escape(part)}\b", "{name}", text)
    return text


_FACT_TOKEN = re.compile(r"[£$€¥]\s?\d[\d,.]*|\d+(?:[.,]\d+)?\s?%|\b\d[\d,.:/-]*\d\b|https?://\S+")


def fact_tokens(text: str) -> set[str]:
    """Numbers, amounts, percentages, dates and links: the things that must not be copied."""
    return {t.strip(".,").lower().replace(" ", "") for t in _FACT_TOKEN.findall(text)}
