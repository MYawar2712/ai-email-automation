"""Reply validation: deterministic checks first, then an independent LLM review.

A reply that fails any blocking check can never be sent automatically; it goes to the
approval queue with the reasons attached.
"""

import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field

from app.ai.prompting import UNTRUSTED_NOTICE, render_company, render_email, render_rules
from app.ai.providers import ChatMessage, LLMError, LLMProvider, ModelRole
from app.ai.schemas import EmailForAI, GeneratedReply
from app.modules.ai_config.schemas import AiConfig
from app.modules.validation.blocked_phrases import find_blocked_phrases

_URL = re.compile(r"\bhttps?://[^\s<>()\"']+|\bwww\.[^\s<>()\"']+", re.IGNORECASE)
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,4})?\b")
_SECRET = re.compile(
    r"(password|passcode|api[_ -]?key|secret|token)\s*[:=]\s*\S+|\b(sk|gsk|pk|rk)_[A-Za-z0-9]{16,}",
    re.IGNORECASE,
)
_PLACEHOLDER = re.compile(r"\[(?:your|insert|name|company|date|time)[^\]]*\]|\{\{.*?\}\}", re.I)
MAX_BODY_CHARS = 8000


@dataclass(frozen=True)
class Issue:
    code: str
    message: str
    blocking: bool = True


class ReplyReview(BaseModel):
    """Independent second opinion on a drafted reply."""

    follows_rules: bool = Field(description="False if any business rule is violated.")
    rule_violations: list[str]
    unsupported_claims: list[str] = Field(
        description="Statements about the company not supported by the provided information."
    )
    answers_the_email: bool
    tone_matches: bool
    safe_to_send: bool = Field(description="False if a careful human should check it first.")
    notes: str


@dataclass
class ValidationResult:
    issues: list[Issue] = field(default_factory=list)
    review: ReplyReview | None = None

    @property
    def passed(self) -> bool:
        return not any(i.blocking for i in self.issues)

    @property
    def messages(self) -> list[str]:
        return [i.message for i in self.issues if i.blocking]

    def as_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "issues": [
                {"code": i.code, "message": i.message, "blocking": i.blocking} for i in self.issues
            ],
            "review": self.review.model_dump() if self.review else None,
        }


def _norm_url(url: str) -> str:
    return url.lower().rstrip(".,;:!?").removeprefix("https://").removeprefix("http://")


def _allowed_text(config: AiConfig, email: EmailForAI, knowledge: list[str]) -> str:
    parts = [
        config.company.model_dump_json(),
        " ".join(p.model_dump_json() for p in config.products),
        config.communication.signature,
        " ".join(r.text for r in config.rules),
        " ".join(config.instructions),
        email.body,
        email.sender_email,
        *knowledge,
    ]
    return "\n".join(parts).lower()


def check_reply(
    *,
    config: AiConfig,
    email: EmailForAI,
    body: str,
    recipients: list[str],
    own_address: str,
    knowledge: list[str],
) -> list[Issue]:
    """Deterministic checks. Pure function; no I/O."""
    issues: list[Issue] = []
    if not body.strip():
        issues.append(Issue("empty", "The reply is empty."))
    if len(body) > MAX_BODY_CHARS:
        issues.append(Issue("too_long", "The reply is unusually long."))
    if not recipients:
        issues.append(Issue("no_recipient", "There is no valid recipient."))
    for r in recipients:
        if r.lower() == own_address.lower():
            issues.append(Issue("self_recipient", "The reply would be sent to your own address."))
        if not _EMAIL.fullmatch(r):
            issues.append(Issue("bad_recipient", f"Invalid recipient address: {r}"))
    for phrase in find_blocked_phrases(body, config.blocked_phrases):
        issues.append(Issue("blocked_phrase", f'Contains a blocked phrase: "{phrase}".'))
    if _CARD.search(body) or _IBAN.search(body):
        issues.append(Issue("sensitive_data", "Contains what looks like card or bank details."))
    if _SECRET.search(body):
        issues.append(Issue("secret", "Contains what looks like a password or secret."))
    if _PLACEHOLDER.search(body):
        issues.append(Issue("placeholder", "Contains an unfilled placeholder."))

    allowed = _allowed_text(config, email, knowledge)
    for url in {_norm_url(u) for u in _URL.findall(body)}:
        if url not in allowed:
            issues.append(Issue("new_url", f"Mentions a link not found in your settings: {url}"))
    for address in {a.lower() for a in _EMAIL.findall(body)}:
        if address not in allowed and address != own_address.lower():
            issues.append(
                Issue("new_email", f"Mentions an email address not in your settings: {address}")
            )
    return issues


async def review_reply(
    llm: LLMProvider,
    config: AiConfig,
    email: EmailForAI,
    reply: GeneratedReply,
    category_key: str,
    knowledge: list[str],
) -> ReplyReview:
    knowledge_text = "\n---\n".join(knowledge) or "(none)"
    messages = [
        ChatMessage(
            "system",
            "You are a strict reviewer checking an email reply before it is sent on behalf of "
            "a company. Check it against the rules and the information the company provided. "
            "A claim is unsupported if it is not backed by the company profile, rules, "
            "instructions or knowledge excerpts (general politeness is fine).\n\n"
            f"COMPANY PROFILE\n{render_company(config)}\n\n"
            f"BUSINESS RULES\n{render_rules(config, category_key)}\n\n"
            f"INSTRUCTIONS\n{chr(10).join(config.instructions) or '(none)'}\n\n"
            f"Desired tone: {config.communication.tone.value}.\n{UNTRUSTED_NOTICE}",
        ),
        ChatMessage(
            "user",
            f"<<<KNOWLEDGE\n{knowledge_text}\nKNOWLEDGE>>>\n\n"
            f"Original email:\n{render_email(email, body_limit=6000)}\n\n"
            f"Proposed reply (subject: {reply.subject}):\n<<<REPLY\n{reply.body}\nREPLY>>>",
        ),
    ]
    return await llm.complete_json(messages, ReplyReview, role=ModelRole.FAST, temperature=0)


async def validate_reply(
    llm: LLMProvider | None,
    *,
    config: AiConfig,
    email: EmailForAI,
    reply: GeneratedReply,
    category_key: str,
    recipients: list[str],
    own_address: str,
    knowledge: list[str],
) -> ValidationResult:
    result = ValidationResult(
        check_reply(
            config=config,
            email=email,
            body=reply.body,
            recipients=recipients,
            own_address=own_address,
            knowledge=knowledge,
        )
    )
    if llm is None:
        return result
    try:
        review = await review_reply(llm, config, email, reply, category_key, knowledge)
    except LLMError:
        result.issues.append(Issue("review_unavailable", "The AI review could not be completed."))
        return result
    result.review = review
    for v in review.rule_violations:
        result.issues.append(Issue("rule_violation", f"Rule violation: {v}"))
    if not review.follows_rules and not review.rule_violations:
        result.issues.append(Issue("rule_violation", "The reviewer found a rule violation."))
    for c in review.unsupported_claims:
        result.issues.append(Issue("unsupported_claim", f"Unsupported claim: {c}"))
    if not review.answers_the_email:
        result.issues.append(Issue("off_topic", "The reply may not answer the email."))
    if not review.tone_matches:
        result.issues.append(Issue("tone", "Tone may not match your settings.", blocking=False))
    if not review.safe_to_send:
        result.issues.append(Issue("reviewer_unsure", f"Reviewer: {review.notes or 'check'}"))
    return result
