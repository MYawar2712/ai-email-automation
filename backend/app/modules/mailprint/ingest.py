"""Turn one sent Gmail message into MailPrint evidence.

fetch -> clean -> filter -> enrich (contact, context, language, the email it answered)
      -> statistics -> store (encrypted) -> style example (embeddings)
      -> match to our own draft (sent from the app / edited and sent from Gmail / rewritten)
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import structlog
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import Encryptor
from app.integrations.email.base import EmailProvider, NormalizedMessage
from app.modules.email_accounts.models import EmailAccount
from app.modules.emails.models import (
    DraftRevision,
    DraftStatus,
    Email,
    EmailDraft,
    EmailStatus,
    RevisionAuthor,
)
from app.modules.knowledge_base.embeddings import EmbeddingError, EmbeddingProvider
from app.modules.mailprint import stylometrics as sm
from app.modules.mailprint.cleaning import clean_body
from app.modules.mailprint.contexts import detect_language, domain_of, resolve_context
from app.modules.mailprint.feedback import record_outcome, similarity, strip_signature_text
from app.modules.mailprint.models import (
    MailPrintSettings,
    Outcome,
    SentMessage,
    SentSource,
    StyleExample,
)
from app.modules.mailprint.store import upsert_contact

log = structlog.get_logger(__name__)

MAX_RAW_CHARS = 20000
SITUATION_CHARS = 1500
MASS_MAIL_RECIPIENTS = 15
TEMPLATE_DISTANCE = 3
TEMPLATE_MIN_COPIES = 4
QUALITY = {
    SentSource.USER_WRITTEN: 1.0,
    SentSource.AI_REWRITTEN: 1.0,
    SentSource.PASTED: 1.0,
    SentSource.AI_EDITED_IN_APP: 0.8,
    SentSource.AI_EDITED_IN_GMAIL: 0.8,
    SentSource.AI_UNEDITED: 0.3,
}
OPEN_DRAFT_STATUSES = (DraftStatus.PENDING_APPROVAL, DraftStatus.DRAFTED, DraftStatus.SCHEDULED)


@dataclass(frozen=True)
class IngestResult:
    stored: bool
    eligible: bool
    source: str | None = None
    feedback_event_id: uuid.UUID | None = None


def _base_address(address: str) -> str:
    """bot+billing@example.com -> bot@example.com (plus-aliases reach the same mailbox)."""
    local, _, domain = address.strip().lower().partition("@")
    return f"{local.split('+', 1)[0]}@{domain}"


def _exclusion(
    settings: MailPrintSettings, message: NormalizedMessage, recipients: list[str], text: str
) -> str | None:
    h = message.headers
    auto = h.get("auto-submitted", "").lower()
    if auto and auto != "no":
        return "automatic message"
    if (
        "list-unsubscribe" in h
        or "list-id" in h
        or h.get("precedence", "").lower() in {"bulk", "list", "junk"}
    ):
        return "mailing list or bulk email"
    if len(recipients) > MASS_MAIL_RECIPIENTS:
        return "sent to many people"
    if any(
        a.mime_type == "text/calendar" or a.filename.endswith(".ics") for a in message.attachments
    ):
        return "calendar invite"
    domains = {d.lower().lstrip("@") for d in settings.excluded_domains}
    contacts = {_base_address(c) for c in settings.excluded_contacts}
    if any(domain_of(r) in domains or _base_address(r) in contacts for r in recipients):
        return "excluded recipient"
    haystack = f"{message.subject}\n{text}".lower()
    for keyword in settings.excluded_keywords:
        if keyword.strip() and keyword.lower().strip() in haystack:
            return "excluded keyword"
    return None


async def _is_template(session: AsyncSession, account_id: uuid.UUID, fingerprint: int) -> bool:
    recent = (
        await session.scalars(
            select(SentMessage.simhash)
            .where(SentMessage.email_account_id == account_id)
            .order_by(SentMessage.sent_at.desc())
            .limit(1000)
        )
    ).all()
    copies = sum(1 for h in recent if h and sm.hamming(h, fingerprint) <= TEMPLATE_DISTANCE)
    return copies >= TEMPLATE_MIN_COPIES


async def _parent(
    session: AsyncSession,
    enc: Encryptor,
    provider: EmailProvider | None,
    account: EmailAccount,
    message: NormalizedMessage,
) -> tuple[Email | None, str]:
    """The email this one answered (our stored copy if any) and its cleaned text."""
    if not message.in_reply_to:
        return None, ""
    stored = (
        await session.scalars(
            select(Email).where(
                Email.email_account_id == account.id,
                Email.rfc822_message_id == message.in_reply_to,
            )
        )
    ).first()
    if stored is not None and stored.body_encrypted:
        return stored, clean_body(enc.decrypt(stored.body_encrypted)).text
    if provider is None:
        return stored, ""
    try:
        thread = await provider.fetch_thread(message.provider_thread_id)
    except Exception as exc:  # the example just gets a thinner "situation"
        log.info("mailprint.parent_fetch_failed", error=type(exc).__name__)
        return stored, ""
    for item in thread:
        if item.rfc822_message_id == message.in_reply_to:
            return stored, clean_body(item.body_text[:MAX_RAW_CHARS]).text
    return stored, ""


async def _match_draft(
    session: AsyncSession,
    enc: Encryptor,
    provider: EmailProvider | None,
    account: EmailAccount,
    message: NormalizedMessage,
    parent: Email | None,
    own_text: str,
    signature: str,
) -> tuple[str, EmailDraft | None, uuid.UUID | None]:
    """Work out whether this sent email came from one of our drafts (and how it changed)."""
    ours = (
        await session.scalars(
            select(EmailDraft).where(
                EmailDraft.provider_sent_message_id == message.provider_message_id
            )
        )
    ).first()
    if ours is not None:
        # Sent through the app: compare what was sent (its current body) with the AI original.
        sent_body = enc.decrypt(ours.body_encrypted)
        unedited = not ours.edited
        event = await record_outcome(
            session,
            enc,
            ours,
            Outcome.SENT_UNEDITED if unedited else Outcome.SENT_EDITED,
            final_body=sent_body,
            channel="app",
            signature=signature,
        )
        return (
            SentSource.AI_UNEDITED if unedited else SentSource.AI_EDITED_IN_APP,
            ours,
            event,
        )
    if parent is None:
        return SentSource.USER_WRITTEN, None, None
    draft = (
        await session.scalars(
            select(EmailDraft)
            .where(
                EmailDraft.email_id == parent.id,
                EmailDraft.status.in_(OPEN_DRAFT_STATUSES),
                EmailDraft.provider_draft_id.is_not(None),
            )
            .order_by(EmailDraft.created_at.desc())
        )
    ).first()
    if draft is None or draft.provider_draft_id is None:
        return SentSource.USER_WRITTEN, None, None
    exists = True
    if provider is not None:
        try:
            exists = await provider.draft_exists(draft.provider_draft_id)
        except Exception:
            exists = True
    draft_text = strip_signature_text(enc.decrypt(draft.body_encrypted), signature)
    close = similarity(draft_text, own_text)
    now = datetime.now(UTC)
    if not exists and close >= 0.5:
        # The owner sent our draft from Gmail, possibly after editing it.
        outcome = Outcome.SENT_UNEDITED if close >= 0.97 else Outcome.SENT_EDITED
        source = SentSource.AI_UNEDITED if close >= 0.97 else SentSource.AI_EDITED_IN_GMAIL
        draft.status = DraftStatus.SENT
        draft.sent_at = message.received_at
        draft.provider_sent_message_id = message.provider_message_id
        parent.status = EmailStatus.SENT
        parent.status_reason = "Sent from Gmail" + (" after your edits" if close < 0.97 else "")
    else:
        # The owner wrote their own reply instead. Remove our stale draft so it can't be sent too.
        outcome, source = Outcome.REWRITTEN, SentSource.AI_REWRITTEN
        if exists and provider is not None:
            try:
                await provider.delete_draft(draft.provider_draft_id)
            except Exception as exc:
                log.info("mailprint.stale_draft_delete_failed", error=type(exc).__name__)
        draft.status = DraftStatus.CANCELLED
        draft.last_error = "You replied yourself, so this draft was removed."
        parent.status = EmailStatus.SENT
        parent.status_reason = "You replied yourself"
    draft.scheduled_send_at = None
    revision = (
        await session.scalar(
            select(func.max(DraftRevision.revision)).where(DraftRevision.draft_id == draft.id)
        )
    ) or 0
    session.add(
        DraftRevision(
            organization_id=draft.organization_id,
            draft_id=draft.id,
            revision=revision + 1,
            author=RevisionAuthor.USER_GMAIL,
            subject=message.subject[:1000],
            body_encrypted=enc.encrypt(own_text),
        )
    )
    event_id = await record_outcome(
        session, enc, draft, outcome, final_body=own_text, channel="gmail", signature=signature
    )
    log.info("mailprint.draft_matched", outcome=outcome, at=now.isoformat())
    return source, draft, event_id


async def ingest_sent(
    session: AsyncSession,
    enc: Encryptor,
    account: EmailAccount,
    settings: MailPrintSettings,
    message: NormalizedMessage,
    *,
    provider: EmailProvider | None = None,
    embedder: EmbeddingProvider | None = None,
    source_override: str | None = None,
) -> IngestResult:
    exists = await session.scalar(
        select(SentMessage.id).where(
            SentMessage.email_account_id == account.id,
            SentMessage.provider_message_id == message.provider_message_id,
        )
    )
    if exists is not None:
        return IngestResult(stored=False, eligible=False)
    signature = enc.decrypt(settings.signature_encrypted) if settings.signature_encrypted else ""
    cleaned = clean_body(message.body_text[:MAX_RAW_CHARS], signature or None)
    text = cleaned.text
    recipients = [a.email.lower() for a in [*message.to, *message.cc] if a.email]
    primary = message.to[0] if message.to else None

    reason = _exclusion(settings, message, recipients, text)
    if reason is None and cleaned.forward_only:
        reason = "forward without your own words"
    features = sm.message_features(text, primary.name if primary else "")
    if reason is None and features["words"] < 3:
        reason = "too short"
    fingerprint = sm.simhash(text) if text else 0
    if reason is None and fingerprint and await _is_template(session, account.id, fingerprint):
        reason = "template or mail merge"

    parent, situation = await _parent(session, enc, provider, account, message)
    source = source_override or SentSource.USER_WRITTEN
    draft: EmailDraft | None = None
    event_id: uuid.UUID | None = None
    if source_override is None:
        source, draft, event_id = await _match_draft(
            session, enc, provider, account, message, parent, text, signature
        )

    contact = None
    if primary is not None:
        contact = await upsert_contact(
            session,
            account,
            primary.email,
            primary.name,
            at=message.received_at,
            sent=True,
            formality=features["formality"] if reason is None else None,
            greeting=features["greeting"],
            sign_off=features["sign_off"],
        )
    context = resolve_context(
        contact.relationship if contact else "unknown",
        contact.relationship_confidence if contact else 0.0,
        category_key=parent.category_key if parent else None,
        user_set=bool(contact and contact.relationship_source == "user"),
    )
    language = detect_language(text)
    eligible = reason is None
    row = SentMessage(
        organization_id=account.organization_id,
        email_account_id=account.id,
        provider_message_id=message.provider_message_id,
        provider_thread_id=message.provider_thread_id,
        rfc822_message_id=message.rfc822_message_id,
        in_reply_to=message.in_reply_to,
        draft_id=draft.id if draft else None,
        source=source,
        contact_id=contact.id if contact else None,
        recipients=recipients[: MASS_MAIL_RECIPIENTS + 1],
        recipient_count=len(recipients),
        subject=message.subject[:1000],
        context_key=context.key,
        context_confidence=context.confidence,
        language=language,
        body_encrypted=enc.encrypt(text) if eligible else None,
        word_count=features["words"],
        features=features,
        simhash=fingerprint,
        eligible=eligible,
        exclusion_reason=reason,
        sent_at=message.received_at,
    )
    session.add(row)
    await session.flush()
    if eligible and source in SentSource.LEARNABLE:
        settings.new_evidence += 1
    if eligible and embedder is not None:
        await add_example(session, enc, embedder, row, text, situation, contact_id=row.contact_id)
    return IngestResult(stored=True, eligible=eligible, source=source, feedback_event_id=event_id)


def situation_text(subject: str, parent_text: str) -> str:
    if parent_text.strip():
        return f"Subject: {subject}\n\n{parent_text.strip()[:SITUATION_CHARS]}"
    return f"New email (not a reply). Subject: {subject}"


async def add_example(
    session: AsyncSession,
    enc: Encryptor,
    embedder: EmbeddingProvider,
    row: SentMessage,
    reply_text: str,
    parent_text: str,
    *,
    contact_id: uuid.UUID | None,
) -> bool:
    situation = situation_text(row.subject, parent_text)
    try:
        situation_vec, reply_vec = await embedder.embed([situation, reply_text[:4000]], "matching")
    except EmbeddingError as exc:
        log.info("mailprint.example_embed_failed", error=str(exc))
        return False
    session.add(
        StyleExample(
            organization_id=row.organization_id,
            sent_message_id=row.id,
            email_account_id=row.email_account_id,
            context_key=row.context_key,
            language=row.language,
            contact_id=contact_id,
            situation_encrypted=enc.encrypt(situation),
            reply_encrypted=enc.encrypt(reply_text),
            situation_embedding=situation_vec,
            reply_embedding=reply_vec,
            embedding_model=embedder.model,
            quality=QUALITY.get(row.source, 0.5),
            sent_at=row.sent_at,
        )
    )
    return True


async def forget_sent(
    session: AsyncSession, account_id: uuid.UUID, provider_message_ids: list[str]
) -> int:
    """The owner deleted these sent emails in Gmail: forget them (examples cascade)."""
    if not provider_message_ids:
        return 0
    result = await session.execute(
        delete(SentMessage).where(
            SentMessage.email_account_id == account_id,
            SentMessage.provider_message_id.in_(provider_message_ids),
        )
    )
    return int(getattr(result, "rowcount", 0) or 0)
