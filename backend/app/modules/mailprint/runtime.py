"""MailPrint at reply time: resolve contact, context and layered profile, retrieve voice
examples, and check the draft afterwards. Used by the email pipeline and by "Regenerate"."""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.prompting import render_company
from app.ai.schemas import StyleGuidance
from app.core.crypto import Encryptor
from app.modules.ai_config.schemas import AiConfig
from app.modules.email_accounts.models import EmailAccount
from app.modules.knowledge_base.embeddings import EmbeddingError, EmbeddingProvider
from app.modules.mailprint.cleaning import clean_body
from app.modules.mailprint.contexts import ContextChoice, detect_language, resolve_context
from app.modules.mailprint.ingest import situation_text
from app.modules.mailprint.profile import (
    Profile,
    ResolvedStyle,
    layers_for,
    render_style,
    resolve,
)
from app.modules.mailprint.retrieval import Example, find_examples
from app.modules.mailprint.store import (
    active_settings,
    layers_from_rows,
    profile_rows,
    upsert_contact,
)
from app.modules.mailprint.style_check import StyleIssue, check_style

log = structlog.get_logger(__name__)


@dataclass
class StylePlan:
    style: ResolvedStyle
    context: ContextChoice
    contact_id: uuid.UUID | None
    lines: list[str]
    examples: list[Example] = field(default_factory=list)

    def guidance(self, fixes: list[str] | None = None) -> StyleGuidance:
        return StyleGuidance(
            lines=self.lines, examples=[e.text for e in self.examples], fixes=fixes or []
        )

    def as_decision(self, issues: list[StyleIssue]) -> dict[str, Any]:
        return {
            "context": self.context.key,
            "context_reason": self.context.reason,
            "context_confidence": round(self.context.confidence, 2),
            "contact_id": str(self.contact_id) if self.contact_id else None,
            "profile_fields": sorted(self.style.meta),
            "examples": len(self.examples),
            "examples_redacted": sum(1 for e in self.examples if e.redacted),
            "style_issues": [{"code": i.code, "message": i.message} for i in issues],
        }


async def prepare_style(
    session: AsyncSession,
    enc: Encryptor,
    embedder: EmbeddingProvider | None,
    account: EmailAccount,
    config: AiConfig,
    *,
    sender_email: str,
    sender_name: str,
    subject: str,
    body: str,
    category_key: str | None,
    count_contact: bool = True,
) -> StylePlan | None:
    """None when MailPrint is off or paused for this mailbox (replies use AI settings only)."""
    settings = await active_settings(session, account.id)
    if settings is None:
        return None
    contact = await upsert_contact(
        session, account, sender_email, sender_name, at=datetime.now(UTC), received=count_contact
    )
    context = resolve_context(
        contact.relationship,
        contact.relationship_confidence,
        category_key=category_key,
        user_set=contact.relationship_source == "user",
    )
    language = detect_language(body)
    layers = layers_for(
        config, layers_from_rows(await profile_rows(session, account.id), context.key, language)
    )
    data, meta = resolve(layers)
    style = ResolvedStyle(Profile.model_validate(data), meta, context.key, language)
    lines = render_style(style)
    if (
        contact.greeting_hint
        and contact.sent_count >= 3
        and not meta.get("greeting", {}).get("source") == "user"
    ):
        lines.append(f'With this person you usually open with "{contact.greeting_hint}".')
    plan = StylePlan(style, context, contact.id, lines)
    if embedder is not None:
        try:
            plan.examples = await find_examples(
                session,
                enc,
                embedder,
                account.id,
                situation=situation_text(subject, clean_body(body).text),
                contact_id=contact.id,
                contact_names=[n for n in (contact.display_name, sender_name) if n],
                context_key=context.key,
                language=language,
                redaction_mode=settings.example_redaction,
            )
        except EmbeddingError as exc:
            log.info("mailprint.examples_unavailable", error=str(exc))
    return plan


def allowed_facts(config: AiConfig, email_body: str, knowledge: list[str]) -> str:
    """Text whose numbers/dates/links a reply may legitimately contain."""
    rules = "\n".join(r.text for r in config.rules)
    return "\n".join([render_company(config), rules, *config.instructions, email_body, *knowledge])


def review_draft(
    plan: StylePlan,
    body: str,
    config: AiConfig,
    *,
    email_body: str,
    knowledge: list[str],
) -> list[StyleIssue]:
    return check_style(
        body,
        plan.style,
        signature=config.communication.signature,
        examples=[e.text for e in plan.examples],
        allowed_facts_text=allowed_facts(config, email_body, knowledge),
    )
