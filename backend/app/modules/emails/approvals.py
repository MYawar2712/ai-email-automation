"""Human-in-the-loop actions on AI drafts: approve, edit, reject, regenerate, cancel."""

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.providers import LLMProvider
from app.ai.response_generation import generate_reply
from app.ai.schemas import Classification, EmailForAI
from app.core.crypto import Encryptor
from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.core.guards import must
from app.modules.ai_config.repository import AiConfigRepository
from app.modules.automation.audit import audit
from app.modules.email_accounts.models import EmailAccount
from app.modules.emails.models import (
    Approval,
    DraftStatus,
    Email,
    EmailClassification,
    EmailDraft,
    EmailStatus,
    RevisionAuthor,
)
from app.modules.emails.outbound import (
    NewDraft,
    ProviderFor,
    SendResult,
    create_draft,
    reply_recipients,
    send_draft,
    update_draft_content,
)
from app.modules.knowledge_base import service as knowledge
from app.modules.knowledge_base.embeddings import EmbeddingError, EmbeddingProvider
from app.modules.mailprint.feedback import record_outcome
from app.modules.mailprint.models import Outcome
from app.modules.mailprint.runtime import prepare_style, review_draft
from app.modules.validation.validator import Issue, check_reply, validate_reply

EDITABLE = (DraftStatus.PENDING_APPROVAL, DraftStatus.SCHEDULED, DraftStatus.DRAFTED)


@dataclass
class Actor:
    organization_id: uuid.UUID
    user_id: uuid.UUID


async def get_draft(session: AsyncSession, actor: Actor, draft_id: uuid.UUID) -> EmailDraft:
    draft = (
        await session.scalars(
            select(EmailDraft).where(
                EmailDraft.id == draft_id, EmailDraft.organization_id == actor.organization_id
            )
        )
    ).one_or_none()
    if draft is None:
        raise NotFoundError("Draft not found.")
    return draft


def _record(
    session: AsyncSession, actor: Actor, draft: EmailDraft, action: str, note: str | None = None
) -> None:
    session.add(
        Approval(
            organization_id=actor.organization_id,
            draft_id=draft.id,
            action=action,
            user_id=actor.user_id,
            note=note,
        )
    )
    audit(
        session,
        actor.organization_id,
        f"draft.{action}",
        user_id=actor.user_id,
        entity_type="email_draft",
        entity_id=draft.id,
    )


async def edit(
    session: AsyncSession,
    provider_for: ProviderFor,
    enc: Encryptor,
    actor: Actor,
    draft_id: uuid.UUID,
    *,
    subject: str,
    body: str,
) -> EmailDraft:
    draft = await get_draft(session, actor, draft_id)
    if draft.status not in EDITABLE:
        raise ConflictError("This draft can no longer be edited.")
    email = await session.get(Email, draft.email_id)
    account = await session.get(EmailAccount, email.email_account_id) if email else None
    email = must(email, "email")
    account = must(account, "account")
    provider = provider_for(email.email_account_id)
    try:
        await update_draft_content(session, provider, enc, draft, subject.strip(), body.strip())
    finally:
        await provider.aclose()
    if draft.status == DraftStatus.SCHEDULED:
        # An edited reply always needs a human to approve it.
        draft.status = DraftStatus.PENDING_APPROVAL
        draft.scheduled_send_at = None
        email.status = EmailStatus.AWAITING_APPROVAL
    config, _ = await AiConfigRepository(session, actor.organization_id).load()
    issues = check_reply(
        config=config,
        email=EmailForAI(email.sender_name, email.sender_email, email.subject, ""),
        body=body,
        recipients=[a["email"] for a in draft.to_addresses],
        own_address=account.email_address,
        knowledge=[body],  # links/addresses typed by the user are trusted
    )
    draft.validation = {
        **draft.validation,
        "manual_check": [
            {"code": i.code, "message": i.message, "blocking": i.blocking} for i in issues
        ],
    }
    draft.edited = True
    _record(session, actor, draft, "edited")
    await session.commit()
    return draft


async def approve(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    provider_for: ProviderFor,
    enc: Encryptor,
    actor: Actor,
    draft_id: uuid.UUID,
    *,
    subject: str | None = None,
    body: str | None = None,
) -> SendResult:
    draft = await get_draft(session, actor, draft_id)
    if draft.status not in EDITABLE:
        raise ConflictError("This draft was already handled.")
    if body is not None and (
        body.strip() != enc.decrypt(draft.body_encrypted).strip()
        or (subject is not None and subject.strip() != draft.subject)
    ):
        await edit(
            session,
            provider_for,
            enc,
            actor,
            draft_id,
            subject=subject or draft.subject,
            body=body,
        )
    _record(session, actor, draft, "approved")
    await session.commit()
    result = await send_draft(
        session_factory,
        provider_for,
        draft_id,
        from_statuses=EDITABLE,
        user_id=actor.user_id,
    )
    if not result.sent:
        raise AppError(result.message, code="send_failed")
    return result


async def reject(
    session: AsyncSession,
    provider_for: ProviderFor,
    enc: Encryptor,
    actor: Actor,
    draft_id: uuid.UUID,
    note: str | None,
) -> None:
    draft = await get_draft(session, actor, draft_id)
    if draft.status not in EDITABLE:
        raise ConflictError("This draft was already handled.")
    email = await session.get(Email, draft.email_id)
    email = must(email, "email")
    if draft.provider_draft_id:
        provider = provider_for(email.email_account_id)
        try:
            await provider.delete_draft(draft.provider_draft_id)
        finally:
            await provider.aclose()
    draft.status = DraftStatus.REJECTED
    draft.scheduled_send_at = None
    await record_outcome(session, enc, draft, Outcome.REJECTED, final_body=None, guidance=note)
    email.status = EmailStatus.IGNORED
    email.status_reason = "Reply rejected by you."
    _record(session, actor, draft, "rejected", note)
    await session.commit()


async def cancel_scheduled(session: AsyncSession, actor: Actor, draft_id: uuid.UUID) -> None:
    """Stop an auto-send during its cancel window; the draft moves to the approval queue."""
    draft = await get_draft(session, actor, draft_id)
    if draft.status != DraftStatus.SCHEDULED:
        raise ConflictError("This reply is not scheduled (it may already have been sent).")
    draft.status = DraftStatus.PENDING_APPROVAL
    draft.scheduled_send_at = None
    email = await session.get(Email, draft.email_id)
    if email is not None:
        email.status = EmailStatus.AWAITING_APPROVAL
        email.status_reason = "Auto-send cancelled by you."
    _record(session, actor, draft, "cancelled")
    await session.commit()


async def regenerate(
    session: AsyncSession,
    provider_for: ProviderFor,
    enc: Encryptor,
    llm: LLMProvider,
    embedder: EmbeddingProvider | None,
    actor: Actor,
    draft_id: uuid.UUID,
    guidance: str | None,
) -> EmailDraft:
    """Write a new reply (optionally following the user's guidance) replacing this draft."""
    old = await get_draft(session, actor, draft_id)
    if old.status not in EDITABLE:
        raise ConflictError("This draft was already handled.")
    email = await session.get(Email, old.email_id)
    email = must(email, "email")
    account = await session.get(EmailAccount, email.email_account_id)
    stored = (
        await session.scalars(
            select(EmailClassification).where(EmailClassification.email_id == email.id)
        )
    ).one_or_none()
    if stored is None or email.body_encrypted is None or account is None:
        raise ConflictError("The original email is no longer available for regeneration.")
    classification = Classification.model_validate(stored.raw)
    config, _ = await AiConfigRepository(session, actor.organization_id).load()
    view = EmailForAI(
        email.sender_name, email.sender_email, email.subject, enc.decrypt(email.body_encrypted)
    )
    chunks: list[str] = []
    if embedder is not None:
        try:
            found = await knowledge.search(
                session, embedder, actor.organization_id, f"{view.subject}\n{view.body[:3000]}"
            )
            chunks = [c.content for c in found]
        except EmbeddingError:
            chunks = []
    plan = await prepare_style(
        session,
        enc,
        embedder,
        account,
        config,
        sender_email=email.sender_email,
        sender_name=email.sender_name,
        subject=email.subject,
        body=view.body,
        category_key=classification.category_key,
        count_contact=False,
    )
    reply = await generate_reply(
        llm,
        config,
        view,
        classification,
        chunks,
        extra_guidance=(guidance or "").strip() or None,
        personal=plan.guidance() if plan else None,
    )
    style_issues = (
        review_draft(plan, reply.body, config, email_body=view.body, knowledge=chunks)
        if plan
        else []
    )
    validation = await validate_reply(
        llm,
        config=config,
        email=view,
        reply=reply,
        category_key=classification.category_key,
        recipients=[a.email for a in reply_recipients(email)],
        own_address=account.email_address,
        knowledge=chunks,
    )
    for issue in style_issues:
        validation.issues.append(Issue(f"style_{issue.code}", issue.message, issue.blocking))
    await record_outcome(session, enc, old, Outcome.REGENERATED, final_body=None, guidance=guidance)
    provider = provider_for(email.email_account_id)
    try:
        if old.provider_draft_id:
            await provider.delete_draft(old.provider_draft_id)
        old.status = DraftStatus.SUPERSEDED
        old.scheduled_send_at = None
        new = await create_draft(
            session,
            provider,
            enc,
            email,
            NewDraft(
                subject=reply.subject,
                body=reply.body,
                status=DraftStatus.PENDING_APPROVAL,
                decision={
                    **old.decision,
                    "action": "require_approval",
                    "reasons": ["Regenerated by you; needs approval."],
                    "guidance": guidance,
                    **({"mailprint": plan.as_decision(style_issues)} if plan else {}),
                },
                validation=validation.as_dict(),
                missing_information=reply.missing_information,
                revision_author=RevisionAuthor.AI_REGENERATED,
                guidance=guidance,
            ),
        )
    finally:
        await provider.aclose()
    email.status = EmailStatus.AWAITING_APPROVAL
    _record(session, actor, old, "regenerated", guidance)
    await session.commit()
    return new
