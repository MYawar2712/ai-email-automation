"""Record what happened to each AI draft (sent as-is, edited, rewritten, rejected,
regenerated). Analysis happens later in the background (see learning.py)."""

import difflib
import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import Encryptor
from app.modules.emails.models import DraftRevision, Email, EmailDraft
from app.modules.mailprint import stylometrics as sm
from app.modules.mailprint.models import FeedbackEvent


def similarity(a: str, b: str) -> float:
    """Word-level similarity, 0..1."""
    return difflib.SequenceMatcher(None, sm.words(a.lower()), sm.words(b.lower())).ratio()


def strip_signature_text(body: str, signature: str) -> str:
    sig = signature.strip()
    if sig and body.rstrip().endswith(sig):
        return body.rstrip()[: -len(sig)].rstrip()
    return body.strip()


def edit_metrics(original: str, final: str) -> dict[str, float]:
    orig_words = len(sm.words(original)) or 1
    return {
        "similarity": round(similarity(original, final), 3),
        "edit_size": round(1 - similarity(original, final), 3),
        "length_ratio": round(len(sm.words(final)) / orig_words, 3),
    }


async def original_text(session: AsyncSession, enc: Encryptor, draft: EmailDraft) -> str:
    first = (
        await session.scalars(
            select(DraftRevision)
            .where(DraftRevision.draft_id == draft.id)
            .order_by(DraftRevision.revision)
            .limit(1)
        )
    ).one_or_none()
    return enc.decrypt(first.body_encrypted if first else draft.body_encrypted)


async def record_outcome(
    session: AsyncSession,
    enc: Encryptor,
    draft: EmailDraft,
    outcome: str,
    *,
    final_body: str | None,
    channel: str = "app",
    guidance: str | None = None,
    signature: str = "",
) -> uuid.UUID | None:
    """Store the outcome once per draft. Returns the event id, or None if already recorded."""
    email = await session.get(Email, draft.email_id)
    if email is None:
        return None
    original = strip_signature_text(await original_text(session, enc, draft), signature)
    final = strip_signature_text(final_body, signature) if final_body is not None else None
    mailprint = draft.decision.get("mailprint") or {}
    contact = mailprint.get("contact_id")
    event_id: uuid.UUID | None = (
        await session.execute(
            insert(FeedbackEvent)
            .values(
                id=uuid.uuid4(),
                organization_id=draft.organization_id,
                draft_id=draft.id,
                email_id=email.id,
                email_account_id=email.email_account_id,
                thread_id=email.thread_id,
                outcome=outcome,
                channel=channel,
                context_key=mailprint.get("context") or "professional",
                contact_id=uuid.UUID(contact) if contact else None,
                original_encrypted=enc.encrypt(original),
                final_encrypted=enc.encrypt(final) if final is not None else None,
                guidance=(guidance or "")[:1000] or None,
                metrics=edit_metrics(original, final) if final is not None else {},
            )
            .on_conflict_do_nothing(index_elements=["draft_id"])
            .returning(FeedbackEvent.id)
        )
    ).scalar_one_or_none()
    return event_id
