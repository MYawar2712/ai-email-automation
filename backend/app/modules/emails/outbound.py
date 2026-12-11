"""Drafts and sending. Sending is at-most-once per draft:

* every draft has a unique `send_key`;
* a send first moves the draft to SENDING with a conditional UPDATE (only one caller can win);
* if the provider call fails after that, the draft is marked FAILED and is never retried
  automatically (the mail may or may not have left), so a reply is never sent twice.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.crypto import Encryptor
from app.core.guards import must
from app.integrations.email.base import Address, EmailProvider, OutgoingReply
from app.integrations.email.gmail.client import GmailApiError
from app.modules.automation.audit import audit
from app.modules.email_accounts.models import EmailAccount
from app.modules.emails.models import (
    DraftRevision,
    DraftStatus,
    Email,
    EmailDraft,
    EmailStatus,
    EmailThread,
    RevisionAuthor,
)

log = structlog.get_logger(__name__)

ProviderFor = Callable[[uuid.UUID], EmailProvider]

LABEL_NEEDS_APPROVAL = "AI/Needs approval"
LABEL_ESCALATED = "AI/Escalated"
LABEL_DRAFTED = "AI/Drafted"
LABEL_SENT = "AI/Replied"
LABEL_IGNORED = "AI/No reply needed"

ACTIVE_DRAFT_STATUSES = (
    DraftStatus.PENDING_APPROVAL,
    DraftStatus.DRAFTED,
    DraftStatus.SCHEDULED,
    DraftStatus.SENDING,
)


def reply_recipients(email: Email) -> list[Address]:
    address = email.reply_to_email or email.sender_email
    name = email.sender_name if address == email.sender_email else ""
    return [Address(name, address)] if address else []


def build_outgoing(
    email: Email, account: EmailAccount, thread: EmailThread, subject: str, body: str
) -> OutgoingReply:
    return OutgoingReply(
        from_address=Address(account.display_name, account.email_address),
        to=reply_recipients(email),
        cc=[],
        subject=subject,
        body_text=body,
        provider_thread_id=thread.provider_thread_id,
        in_reply_to=email.rfc822_message_id,
        references=email.references,
    )


async def label_safely(provider: EmailProvider, message_id: str, label: str) -> None:
    """Labels are a convenience; failing to apply one must never fail the pipeline."""
    try:
        await provider.apply_label(message_id, label)
    except Exception as exc:
        log.info("gmail.label_failed", label=label, error=type(exc).__name__)


async def active_draft(session: AsyncSession, email_id: uuid.UUID) -> EmailDraft | None:
    return (
        await session.scalars(
            select(EmailDraft)
            .where(EmailDraft.email_id == email_id, EmailDraft.status.in_(ACTIVE_DRAFT_STATUSES))
            .order_by(EmailDraft.created_at.desc())
            .limit(1)
        )
    ).first()


@dataclass(frozen=True)
class NewDraft:
    subject: str
    body: str
    status: str
    decision: dict[str, Any]
    validation: dict[str, Any]
    missing_information: list[str]
    scheduled_send_at: datetime | None = None
    created_by: str = "ai"
    edited: bool = False
    revision_author: str = RevisionAuthor.AI
    guidance: str | None = None


async def add_revision(
    session: AsyncSession,
    enc: Encryptor,
    draft: EmailDraft,
    author: str,
    *,
    subject: str,
    body: str,
    guidance: str | None = None,
) -> None:
    """Keep every version of a draft (MailPrint compares the AI original with the final)."""
    last = (
        await session.scalar(
            select(func.max(DraftRevision.revision)).where(DraftRevision.draft_id == draft.id)
        )
    ) or 0
    session.add(
        DraftRevision(
            organization_id=draft.organization_id,
            draft_id=draft.id,
            revision=last + 1,
            author=author,
            subject=subject[:1000],
            body_encrypted=enc.encrypt(body),
            guidance=(guidance or "")[:1000] or None,
        )
    )


async def create_draft(
    session: AsyncSession,
    provider: EmailProvider,
    enc: Encryptor,
    email: Email,
    data: NewDraft,
) -> EmailDraft:
    """Save the reply as a Gmail draft (visible in Gmail) and record it."""
    account = await session.get(EmailAccount, email.email_account_id)
    thread = await session.get(EmailThread, email.thread_id)
    account = must(account, "account")
    thread = must(thread, "thread")
    outgoing = build_outgoing(email, account, thread, data.subject, data.body)
    provider_draft_id = await provider.create_draft(outgoing)
    draft = EmailDraft(
        organization_id=email.organization_id,
        email_id=email.id,
        status=data.status,
        subject=data.subject,
        body_encrypted=enc.encrypt(data.body),
        to_addresses=[{"name": a.name, "email": a.email} for a in outgoing.to],
        cc_addresses=[],
        provider_draft_id=provider_draft_id,
        send_key=f"draft:{uuid.uuid4()}",
        decision=data.decision,
        validation=data.validation,
        missing_information=data.missing_information,
        created_by=data.created_by,
        edited=data.edited,
        scheduled_send_at=data.scheduled_send_at,
    )
    session.add(draft)
    await session.flush()
    await add_revision(
        session,
        enc,
        draft,
        data.revision_author,
        subject=data.subject,
        body=data.body,
        guidance=data.guidance,
    )
    return draft


async def update_draft_content(
    session: AsyncSession,
    provider: EmailProvider,
    enc: Encryptor,
    draft: EmailDraft,
    subject: str,
    body: str,
    *,
    author: str = RevisionAuthor.USER_APP,
) -> None:
    email = await session.get(Email, draft.email_id)
    email = must(email, "email")
    account = await session.get(EmailAccount, email.email_account_id)
    thread = await session.get(EmailThread, email.thread_id)
    account = must(account, "account")
    thread = must(thread, "thread")
    outgoing = build_outgoing(email, account, thread, subject, body)
    if draft.provider_draft_id:
        try:
            draft.provider_draft_id = await provider.update_draft(draft.provider_draft_id, outgoing)
        except GmailApiError as exc:
            if exc.status != 404:
                raise
            draft.provider_draft_id = await provider.create_draft(outgoing)
    else:
        draft.provider_draft_id = await provider.create_draft(outgoing)
    draft.subject = subject
    draft.body_encrypted = enc.encrypt(body)
    await add_revision(session, enc, draft, author, subject=subject, body=body)


@dataclass(frozen=True)
class SendResult:
    sent: bool
    message: str


async def send_draft(
    session_factory: async_sessionmaker[AsyncSession],
    provider_for: ProviderFor,
    draft_id: uuid.UUID,
    *,
    from_statuses: tuple[str, ...],
    user_id: uuid.UUID | None = None,
    automatic: bool = False,
) -> SendResult:
    # 1. Claim: only one caller can move the draft to SENDING.
    async with session_factory() as session:
        claimed = (
            await session.execute(
                update(EmailDraft)
                .where(EmailDraft.id == draft_id, EmailDraft.status.in_(from_statuses))
                .values(status=DraftStatus.SENDING)
                .returning(EmailDraft.email_id, EmailDraft.provider_draft_id)
            )
        ).one_or_none()
        await session.commit()
    if claimed is None:
        return SendResult(False, "This reply was already sent, cancelled or changed.")
    email_id, provider_draft_id = claimed

    async with session_factory() as session:
        email = await session.get(Email, email_id)
        email = must(email, "email")
        provider = provider_for(email.email_account_id)
        draft = await session.get(EmailDraft, draft_id)
        draft = must(draft, "draft")
        try:
            if not provider_draft_id:
                raise GmailApiError(404, "no provider draft")
            sent_id = await provider.send_draft(provider_draft_id)
        except Exception as exc:
            gone = isinstance(exc, GmailApiError) and exc.status == 404
            draft.status = DraftStatus.CANCELLED if gone else DraftStatus.FAILED
            draft.last_error = (
                "The draft no longer exists in Gmail (it was sent or deleted there)."
                if gone
                else f"Sending failed ({type(exc).__name__}). Not retried automatically."
            )
            email.status = EmailStatus.FAILED if not gone else EmailStatus.DRAFTED
            email.status_reason = draft.last_error
            audit(
                session,
                draft.organization_id,
                "reply.send_failed",
                user_id=user_id,
                entity_type="email_draft",
                entity_id=draft.id,
                details={"error": type(exc).__name__},
            )
            await session.commit()
            await provider.aclose()
            log.warning("reply.send_failed", draft_id=str(draft_id), error=type(exc).__name__)
            return SendResult(False, draft.last_error)

        now = datetime.now(UTC)
        draft.status = DraftStatus.SENT
        draft.sent_at = now
        draft.provider_sent_message_id = sent_id
        draft.last_error = None
        email.status = EmailStatus.SENT
        email.status_reason = "Sent automatically" if automatic else "Sent after approval"
        if automatic:
            thread = await session.get(EmailThread, email.thread_id)
            if thread is not None:
                thread.last_auto_reply_at = now
        audit(
            session,
            draft.organization_id,
            "reply.sent",
            user_id=user_id,
            entity_type="email_draft",
            entity_id=draft.id,
            details={"automatic": automatic, "email_id": str(email.id)},
        )
        await session.commit()
        await label_safely(provider, email.provider_message_id, LABEL_SENT)
        await provider.aclose()
        log.info("reply.sent", draft_id=str(draft_id), automatic=automatic)
        return SendResult(True, "Sent.")
