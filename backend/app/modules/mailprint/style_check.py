"""Deterministic checks that a drafted reply matches the owner's profile, and that it did not
copy facts from the style examples. No model calls."""

import re
from dataclasses import dataclass

from app.modules.mailprint import stylometrics as sm
from app.modules.mailprint.profile import ResolvedStyle
from app.modules.mailprint.redaction import fact_tokens

COPY_NGRAM = 8


@dataclass(frozen=True)
class StyleIssue:
    code: str
    message: str
    fix: str  # instruction for one regeneration attempt
    blocking: bool = False  # copying facts from examples must go to a human


def _norm(text: str) -> str:
    return re.sub(r"[^\w{}]+", " ", text.lower()).strip()


def _prefix(template: str) -> str:
    """'Hi {first_name},' -> 'hi' ; 'Good morning {first_name}' -> 'good morning'."""
    return _norm(template.split("{", 1)[0])


def _ngrams(text: str, n: int) -> set[tuple[str, ...]]:
    tokens = _norm(text).split()
    return {tuple(tokens[i : i + n]) for i in range(len(tokens) - n + 1)}


def check_style(
    body: str,
    style: ResolvedStyle,
    *,
    signature: str = "",
    examples: list[str] | None = None,
    allowed_facts_text: str = "",
) -> list[StyleIssue]:
    text = body.replace(signature.strip(), "") if signature.strip() else body
    p = style.profile
    issues: list[StyleIssue] = []
    lines = [ln.strip() for ln in text.strip().split("\n") if ln.strip()]

    if style.has("greeting") and p.greeting.default and lines:
        expected = _prefix(p.greeting.default)
        variants = [_prefix(v.use) for v in p.greeting.variants]
        if expected and not any(_norm(lines[0]).startswith(x) for x in [expected, *variants] if x):
            issues.append(
                StyleIssue(
                    "greeting",
                    f'Greeting differs from your usual "{p.greeting.default}".',
                    f'Open with "{p.greeting.default}" (fill in the name).',
                )
            )
    if style.has("sign_off") and p.sign_off.default:
        wanted = [_norm(p.sign_off.default), *(_norm(v.use) for v in p.sign_off.variants)]
        tail = _norm("\n".join(lines[-4:]))
        if not any(w and w in tail for w in wanted):
            issues.append(
                StyleIssue(
                    "sign_off",
                    f'Sign-off differs from your usual "{p.sign_off.default}".',
                    f'End with "{p.sign_off.default}".',
                )
            )
    if style.has("length") and p.length.words_max:
        count = len(sm.words(text))
        if count > p.length.words_max * 1.25:
            issues.append(
                StyleIssue(
                    "too_long",
                    f"{count} words; you usually write {p.length.words_min}-{p.length.words_max}.",
                    f"Shorten it to at most {p.length.words_max} words.",
                )
            )
        elif p.length.words_min and count < p.length.words_min * 0.75:
            issues.append(
                StyleIssue(
                    "too_short",
                    f"{count} words; you usually write {p.length.words_min}-{p.length.words_max}.",
                    f"Write at least {p.length.words_min} words if there is enough to say.",
                )
            )
    lowered = text.lower()
    for phrase in p.vocabulary.avoid if style.has("vocabulary.avoid") else []:
        if phrase.strip() and phrase.lower().strip() in lowered:
            issues.append(
                StyleIssue(
                    "avoid_phrase", f'Uses "{phrase}", which you never use.', f'Remove "{phrase}".'
                )
            )
    if (
        style.has("formatting")
        and p.formatting.emoji == "never"
        and sm.message_features(text)["emojis"]
    ):
        issues.append(StyleIssue("emoji", "Contains emojis; you never use them.", "Remove emojis."))

    for example in examples or []:
        if _ngrams(text, COPY_NGRAM) & _ngrams(example, COPY_NGRAM):
            issues.append(
                StyleIssue(
                    "copied_text",
                    "Reuses a long passage from one of your old emails.",
                    "Rephrase in your own words instead of copying the example emails.",
                )
            )
            break
    allowed = fact_tokens(allowed_facts_text)
    example_facts: set[str] = set()
    for example in examples or []:
        example_facts |= fact_tokens(example)
    leaked = sorted((fact_tokens(text) & example_facts) - allowed)
    if leaked:
        issues.append(
            StyleIssue(
                "copied_fact",
                "Contains details from an old email that aren't in the knowledge base or this "
                f"conversation: {', '.join(leaked[:5])}.",
                f"Remove these details (they came from an old email): {', '.join(leaked[:5])}.",
                blocking=True,
            )
        )
    return issues
