"""Deterministic writing statistics. Cheap, exact and reproducible; the LLM's description of a
style is checked against these numbers before anything is stored."""

import hashlib
import math
import re
import statistics
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

_WORD = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ']+")
_SENTENCE_END = re.compile(r"[.!?]+(?=\s|$)")
_EMOJI = re.compile(
    "[\U0001f300-\U0001faff\U00002600-\U000027bf\U0001f1e6-\U0001f1ff\U0001f900-\U0001f9ff]"
)
_BULLET = re.compile(r"^\s*([-*•]|\d+[.)])\s+", re.M)
_CONTRACTION = re.compile(
    r"\b\w+'(s|re|ve|ll|d|m|t)\b|\b(can't|won't|don't|isn't|aren't|didn't|doesn't)\b", re.I
)
_GREETING_WORDS = re.compile(
    r"^(hi|hello|hey|heya|hiya|dear|good (morning|afternoon|evening)|morning|afternoon|"
    r"greetings|yo|hallo|bonjour|salut|hola|ciao|olá|ola)\b",
    re.I,
)
SIGN_OFFS = [
    "thanks so much",
    "thanks again",
    "many thanks",
    "thank you",
    "thanks",
    "thx",
    "cheers",
    "best regards",
    "kind regards",
    "warm regards",
    "warmest regards",
    "regards",
    "best wishes",
    "all the best",
    "best",
    "sincerely",
    "yours sincerely",
    "yours faithfully",
    "yours truly",
    "talk soon",
    "speak soon",
    "take care",
    "have a great day",
    "have a good one",
    "love",
    "xx",
    "x",
    "cordialement",
    "bien à vous",
    "mit freundlichen grüßen",
    "viele grüße",
    "liebe grüße",
    "saludos",
    "un saludo",
    "grazie",
    "obrigado",
]
_SIGN_OFF = re.compile(
    r"^(" + "|".join(re.escape(s) for s in sorted(SIGN_OFFS, key=len, reverse=True)) + r")\b"
    r"[\s,!.]*(.{0,40})$",
    re.I,
)
_FORMAL_SIGN_OFFS = {
    "kind regards",
    "best regards",
    "regards",
    "sincerely",
    "yours sincerely",
    "yours faithfully",
    "yours truly",
    "warm regards",
    "cordialement",
}
_CASUAL_SIGN_OFFS = {"cheers", "thx", "x", "xx", "love", "talk soon", "speak soon", "take care"}
_UK = re.compile(r"\b\w+(our|ise|ised|ising|isation|yse|tre)\b", re.I)
_US = re.compile(r"\b\w+(or|ize|ized|izing|ization|yze|ter)\b", re.I)
_UK_WORDS = {"colour", "favour", "organise", "realise", "centre", "apologise", "behaviour"}
_US_WORDS = {"color", "favor", "organize", "realize", "center", "apologize", "behavior"}

FREQUENCY_WORDS = ("never", "rarely", "sometimes", "usually", "always")


def words(text: str) -> list[str]:
    return _WORD.findall(text)


def sentences(text: str) -> list[str]:
    parts = [p.strip() for p in _SENTENCE_END.split(text) if p.strip()]
    return parts or ([text.strip()] if text.strip() else [])


def paragraphs(text: str) -> list[str]:
    return [p for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]


def _lines(text: str) -> list[str]:
    return [ln.strip() for ln in text.strip().split("\n") if ln.strip()]


def templatize_greeting(line: str, recipient_name: str = "") -> str:
    """'Hi Sarah,' -> 'Hi {first_name},'  /  'Dear Mr Smith,' -> 'Dear Mr {last_name},'."""
    out = line.strip()
    parts = [p for p in re.split(r"\s+", recipient_name.strip()) if p]
    if parts:
        first, last = parts[0], parts[-1]
        out = re.sub(rf"\b{re.escape(first)}\b", "{first_name}", out, flags=re.I)
        if last != first:
            out = re.sub(rf"\b{re.escape(last)}\b", "{last_name}", out, flags=re.I)
    if "{" not in out:
        # Unknown recipient: treat a capitalised word after the greeting word as a name.
        out = re.sub(
            r"^((?:hi|hello|hey|dear|hiya|morning)\s+)(?:(mr|mrs|ms|dr)\.?\s+)?([A-Z][\w'-]+)",
            lambda m: (
                m.group(1) + (f"{m.group(2)} {{last_name}}" if m.group(2) else "{first_name}")
            ),
            out,
            flags=re.I,
        )
    return out


_GREETING_CLAUSE = re.compile(r"^(.{2,60}?[,!:.\u2014])(?:\s|$)")


def extract_greeting(text: str, recipient_name: str = "") -> str | None:
    lines = _lines(text)
    if not lines:
        return None
    first = lines[0]
    if not _GREETING_WORDS.match(first):
        return None
    # Only the opening clause: "Hey Tom! Thanks for reaching out!" -> "Hey Tom!".
    clause = _GREETING_CLAUSE.match(first)
    greeting = clause.group(1) if clause else first
    if len(greeting.split()) > 6:
        return None
    return templatize_greeting(greeting, recipient_name)


def extract_sign_off(text: str) -> str | None:
    """The closing phrase ('Thanks,', 'Best,') within the last lines, normalised."""
    for line in reversed(_lines(text)[-4:]):
        if len(line.split()) > 7:
            continue
        match = _SIGN_OFF.match(line)
        if match:
            phrase = match.group(1)
            punct = "," if "," in line[len(phrase) : len(phrase) + 3] else ""
            return phrase[0].upper() + phrase[1:].lower() + punct
    return None


def body_without_greeting_and_sign_off(text: str) -> str:
    lines = _lines(text)
    if lines and extract_greeting(lines[0]):
        lines = lines[1:]
    for i in range(len(lines) - 1, max(len(lines) - 4, -1), -1):
        if _SIGN_OFF.match(lines[i]) and len(lines[i].split()) <= 7:
            lines = lines[:i]
            break
    return "\n".join(lines)


def spelling_variant(text: str) -> str | None:
    lower = set(w.lower() for w in words(text))
    uk = len(lower & _UK_WORDS)
    us = len(lower & _US_WORDS)
    if uk > us:
        return "en-GB"
    if us > uk:
        return "en-US"
    return None


def formality_score(features: dict[str, Any]) -> float:
    """0 = very casual, 1 = very formal. Heuristic, used for ranking and contexts."""
    score = 0.5
    greeting = (features.get("greeting") or "").lower()
    sign_off = (features.get("sign_off") or "").lower().rstrip(",")
    if greeting.startswith("dear") or greeting.startswith("good "):
        score += 0.2
    elif greeting.startswith(("hey", "hiya", "yo")):
        score -= 0.2
    elif not greeting:
        score -= 0.05
    if sign_off in _FORMAL_SIGN_OFFS:
        score += 0.15
    elif sign_off in _CASUAL_SIGN_OFFS:
        score -= 0.15
    score -= min(features.get("contractions_per_100", 0.0), 6.0) * 0.03
    score -= min(features.get("exclamations", 0), 3) * 0.05
    score -= 0.15 if features.get("emojis", 0) else 0.0
    score -= 0.1 if features.get("lowercase_start") else 0.0
    avg = float(features.get("avg_sentence_words", 12.0))
    score += max(min((avg - 12.0) * 0.015, 0.1), -0.1)
    return round(max(0.0, min(1.0, float(score))), 3)


def message_features(text: str, recipient_name: str = "") -> dict[str, Any]:
    body = body_without_greeting_and_sign_off(text)
    w = words(text)
    sents = sentences(body) or sentences(text)
    n_words = len(w)
    features: dict[str, Any] = {
        "words": n_words,
        "sentences": len(sents),
        "paragraphs": len(paragraphs(body)) or 1,
        "avg_sentence_words": round(
            statistics.mean([len(words(s)) for s in sents]) if sents else 0.0, 2
        ),
        "contractions_per_100": round(
            100.0 * len(_CONTRACTION.findall(text)) / n_words if n_words else 0.0, 2
        ),
        "exclamations": text.count("!"),
        "questions": text.count("?"),
        "emojis": len(_EMOJI.findall(text)),
        "bullets": len(_BULLET.findall(text)),
        "em_dashes": text.count("—") + text.count(" - "),
        "lowercase_start": bool(body.strip()) and body.strip()[0].islower(),
        "i_count": sum(1 for x in w if x.lower() in {"i", "i'm", "i've", "i'll", "i'd"}),
        "we_count": sum(1 for x in w if x.lower() in {"we", "we're", "we've", "we'll", "our"}),
        "greeting": extract_greeting(text, recipient_name),
        "sign_off": extract_sign_off(text),
        "spelling": spelling_variant(text),
    }
    features["formality"] = formality_score(features)
    return features


_REF_TOKEN = re.compile(r"\b[\w/.-]*\d[\w/.-]*\b")
_REF = re.compile(r"[^\w#]+")


def simhash(text: str) -> int:
    """63-bit SimHash over word 3-grams (fits a signed BIGINT); near-duplicates stay close.
    Tokens with digits (invoice numbers, dates, amounts) are folded to "#", so templated
    messages that differ only in references still look alike."""
    tokens = [_REF.sub("#", t.lower()) for t in _REF_TOKEN.sub("#", text).split()]
    grams = [" ".join(tokens[i : i + 3]) for i in range(max(len(tokens) - 2, 1))]
    weights = [0] * 63
    for gram in grams:
        h = int(hashlib.blake2b(gram.encode(), digest_size=8).hexdigest(), 16)
        for bit in range(63):
            weights[bit] += 1 if h >> bit & 1 else -1
    return sum(1 << bit for bit in range(63) if weights[bit] > 0)


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


# --- Aggregation ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Sample:
    features: dict[str, Any]
    sent_at: datetime


def _weights(samples: list[Sample], half_life_days: float) -> list[float]:
    now = datetime.now(UTC)
    return [0.5 ** (max((now - s.sent_at).days, 0) / half_life_days) for s in samples]


def _weighted_quantile(values: list[float], weights: list[float], q: float) -> float:
    pairs = sorted(zip(values, weights, strict=True))
    total = sum(w for _, w in pairs) or 1.0
    acc = 0.0
    for value, weight in pairs:
        acc += weight
        if acc / total >= q:
            return value
    return pairs[-1][0]


def frequency_word(rate: float) -> str:
    """Share of emails (0..1) -> never/rarely/sometimes/usually/always."""
    if rate < 0.05:
        return "never"
    if rate < 0.25:
        return "rarely"
    if rate < 0.6:
        return "sometimes"
    if rate < 0.9:
        return "usually"
    return "always"


def aggregate(samples: list[Sample], *, half_life_days: float = 120.0) -> dict[str, Any]:
    """Recency-weighted summary used to verify and constrain the profile."""
    if not samples:
        return {"count": 0}
    weights = _weights(samples, half_life_days)
    total = sum(weights) or 1.0

    def quantiles(key: str) -> dict[str, float]:
        values = [float(s.features.get(key, 0) or 0) for s in samples]
        return {
            "p25": round(_weighted_quantile(values, weights, 0.25), 2),
            "median": round(_weighted_quantile(values, weights, 0.5), 2),
            "p75": round(_weighted_quantile(values, weights, 0.75), 2),
        }

    def share(predicate: Any) -> float:
        return round(
            sum(w for s, w in zip(samples, weights, strict=True) if predicate(s)) / total, 3
        )

    def table(key: str) -> list[list[Any]]:
        counts: dict[str, float] = {}
        for s, w in zip(samples, weights, strict=True):
            value = s.features.get(key) or ""
            counts[value] = counts.get(value, 0.0) + w
        ranked = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:6]
        return [[k, round(v / total, 3)] for k, v in ranked]

    spelling = Counter(s.features.get("spelling") for s in samples if s.features.get("spelling"))
    return {
        "count": len(samples),
        "words": quantiles("words"),
        "paragraphs": quantiles("paragraphs"),
        "avg_sentence_words": quantiles("avg_sentence_words"),
        "contractions_per_100": quantiles("contractions_per_100"),
        "formality": quantiles("formality"),
        "greetings": table("greeting"),  # [["Hi {first_name},", 0.62], ["", 0.2], ...]
        "sign_offs": table("sign_off"),
        "share_with_contractions": share(lambda s: s.features.get("contractions_per_100", 0) > 0),
        "share_with_exclamation": share(lambda s: s.features.get("exclamations", 0) > 0),
        "share_with_emoji": share(lambda s: s.features.get("emojis", 0) > 0),
        "share_with_bullets": share(lambda s: s.features.get("bullets", 0) > 0),
        "share_lowercase_start": share(lambda s: bool(s.features.get("lowercase_start"))),
        "spelling": spelling.most_common(1)[0][0] if spelling else None,
    }


def formality_level(score: float) -> int:
    """0..1 heuristic -> 1..5 scale used in the profile."""
    return max(1, min(5, math.floor(score * 5) + 1))


def phrase_share(phrase: str, texts: list[str]) -> float:
    if not texts:
        return 0.0
    needle = phrase.lower().strip()
    return sum(1 for t in texts if needle and needle in t.lower()) / len(texts)
