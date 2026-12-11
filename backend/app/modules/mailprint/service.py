"""MailPrint operations behind the API. Everything is scoped to one organization's mailbox."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import Encryptor
from app.core.exceptions import ConflictError, NotFoundError
from app.integrations.email.base import Address, NormalizedMessage
from app.modules.ai_config.repository import AiConfigRepository
from app.modules.email_accounts.models import EmailAccount, EmailAccountStatus
from app.modules.mailprint import calibration
from app.modules.mailprint.contexts import CONTEXTS, RELATIONSHIPS
from app.modules.mailprint.ingest import ingest_sent
from app.modules.mailprint.models import (
    ANY_LANGUAGE,
    BASE_CONTEXT,
    BackfillJob,
    Contact,
    EditObservation,
    FeedbackEvent,
    MailPrintSettings,
    MailPrintStatus,
    Outcome,
    SentMessage,
    SentSource,
    StyleExample,
    StyleProfile,
    StyleProfileVersion,
    Suggestion,
    SuggestionStatus,
)
from app.modules.mailprint.profile import (
    FIELD_LABELS,
    FIELD_PATHS,
    Profile,
    Source,
    describe_for_user,
    get_path,
    manual_layer,
    meta_entry,
    set_path,
    validate_value,
)
from app.modules.mailprint.store import get_profile_row, get_settings, save_profile

SETTINGS_FIELDS = (
    "lookback_days",
    "max_backfill",
    "excluded_domains",
    "excluded_contacts",
    "excluded_keywords",
    "auto_apply_mode",
    "example_redaction",
)


async def current_account(session: AsyncSession, organization_id: uuid.UUID) -> EmailAccount:
    account = (
        await session.scalars(
            select(EmailAccount)
            .where(
                EmailAccount.organization_id == organization_id,
                EmailAccount.status == EmailAccountStatus.CONNECTED,
            )
            .order_by(EmailAccount.created_at.desc())
        )
    ).first()
    if account is None:
        raise NotFoundError("Connect Gmail first: MailPrint learns from your sent emails.")
    return account


async def settings_for(session: AsyncSession, account: EmailAccount) -> MailPrintSettings:
    row = await get_settings(session, account, create=True)
    assert row is not None  # noqa: S101  (create=True)
    return row


# --- Consent, settings, lifecycle -----------------------------------------------------------


def apply_settings(row: MailPrintSettings, values: dict[str, Any]) -> None:
    for key in SETTINGS_FIELDS:
        if key in values and values[key] is not None:
            setattr(row, key, values[key])


async def enable(
    session: AsyncSession, account: EmailAccount, values: dict[str, Any]
) -> BackfillJob:
    row = await settings_for(session, account)
    apply_settings(row, values)
    row.enabled = True
    row.paused = False
    row.consent_at = row.consent_at or datetime.now(UTC)
    return await start_scan(session, account, row)


async def start_scan(
    session: AsyncSession, account: EmailAccount, row: MailPrintSettings
) -> BackfillJob:
    running = await session.scalar(
        select(BackfillJob).where(
            BackfillJob.email_account_id == account.id,
            BackfillJob.status.in_(("queued", "running")),
        )
    )
    if running is not None:
        return running
    job = BackfillJob(
        organization_id=account.organization_id,
        email_account_id=account.id,
        status="queued",
        estimate=row.max_backfill,
    )
    session.add(job)
    row.status = MailPrintStatus.SCANNING
    row.status_detail = "Reading your sent emails…"
    await session.flush()
    return job


async def update_settings(
    session: AsyncSession, account: EmailAccount, values: dict[str, Any]
) -> MailPrintSettings:
    row = await settings_for(session, account)
    apply_settings(row, values)
    if values.get("paused") is not None:
        row.paused = bool(values["paused"])
    return row


async def forget_learned(
    session: AsyncSession, account: EmailAccount, *, keep_user_fields: bool
) -> None:
    """Delete everything learned. With keep_user_fields, values the owner set stay."""
    for model in (SentMessage, Contact, FeedbackEvent, Suggestion, BackfillJob):
        await session.execute(delete(model).where(model.email_account_id == account.id))
    await session.execute(
        delete(EditObservation).where(EditObservation.email_account_id == account.id)
    )
    rows = (
        await session.scalars(
            select(StyleProfile).where(StyleProfile.email_account_id == account.id)
        )
    ).all()
    for row in rows:
        meta = {
            p: m
            for p, m in row.field_meta.items()
            if keep_user_fields and m.get("source") == Source.USER
        }
        if not meta:
            await session.execute(
                delete(StyleProfileVersion).where(
                    StyleProfileVersion.email_account_id == account.id,
                    StyleProfileVersion.context_key == row.context_key,
                    StyleProfileVersion.language == row.language,
                )
            )
            await session.delete(row)
            continue
        profile = Profile().model_dump(mode="json")
        for path in meta:
            set_path(profile, path, get_path(row.profile, path))
        await save_profile(
            session, row, profile, meta, source="reset", summary="Learned style cleared"
        )


async def reset(session: AsyncSession, account: EmailAccount) -> None:
    row = await settings_for(session, account)
    await forget_learned(session, account, keep_user_fields=True)
    row.signature_encrypted = None
    row.new_evidence = 0
    row.last_built_at = None
    row.status = MailPrintStatus.READY if row.enabled else MailPrintStatus.OFF
    row.status_detail = "Learned style cleared. Re-scan to learn again."


async def disable(session: AsyncSession, account: EmailAccount) -> None:
    """Withdraw consent: stop and delete all MailPrint data for this mailbox."""
    row = await settings_for(session, account)
    await forget_learned(session, account, keep_user_fields=False)
    row.enabled = False
    row.paused = False
    row.consent_at = None
    row.signature_encrypted = None
    row.new_evidence = 0
    row.last_built_at = None
    row.status = MailPrintStatus.OFF
    row.status_detail = None


async def purge_account(session: AsyncSession, account_id: uuid.UUID) -> None:
    """Mailbox disconnected: remove every MailPrint row for it."""
    account = await session.get(EmailAccount, account_id)
    if account is None:
        return
    await forget_learned(session, account, keep_user_fields=False)
    await session.execute(
        delete(MailPrintSettings).where(MailPrintSettings.email_account_id == account_id)
    )


# --- Profile editing ------------------------------------------------------------------------


def _check_context(context_key: str) -> None:
    if context_key != BASE_CONTEXT and context_key not in CONTEXTS:
        raise NotFoundError("Unknown context.")


def _check_path(path: str) -> None:
    if path not in FIELD_PATHS:
        raise NotFoundError("Unknown profile field.")


async def set_field(
    session: AsyncSession,
    account: EmailAccount,
    path: str,
    value: Any,
    *,
    context_key: str,
    user_id: uuid.UUID,
) -> None:
    _check_path(path)
    _check_context(context_key)
    row = await get_profile_row(session, account, context_key, ANY_LANGUAGE)
    assert row is not None  # noqa: S101
    profile, meta = dict(row.profile), dict(row.field_meta)
    set_path(profile, path, validate_value(path, value))
    meta[path] = meta_entry(Source.USER, locked=True)
    await save_profile(
        session,
        row,
        profile,
        meta,
        source="user",
        summary=f"You changed {FIELD_LABELS[path].lower()}",
        user_id=user_id,
    )


async def set_lock(
    session: AsyncSession,
    account: EmailAccount,
    path: str,
    locked: bool,
    *,
    context_key: str,
    user_id: uuid.UUID,
) -> None:
    """Unlocking = "let MailPrint manage this": learning may update it again."""
    _check_path(path)
    _check_context(context_key)
    row = await get_profile_row(session, account, context_key, ANY_LANGUAGE)
    assert row is not None  # noqa: S101
    meta = dict(row.field_meta)
    if path not in meta:
        if locked:
            meta[path] = meta_entry(Source.USER, locked=True)
        else:
            return
    entry = dict(meta[path])
    entry["locked"] = locked
    if not locked and entry.get("source") == Source.USER:
        entry["source"] = Source.LEARNED  # MailPrint owns it from now on
    meta[path] = entry
    await save_profile(
        session,
        row,
        dict(row.profile),
        meta,
        source="user",
        summary=("Locked " if locked else "MailPrint now manages ") + FIELD_LABELS[path].lower(),
        user_id=user_id,
    )


async def manage_all(session: AsyncSession, account: EmailAccount, user_id: uuid.UUID) -> None:
    for row in (
        await session.scalars(
            select(StyleProfile).where(StyleProfile.email_account_id == account.id)
        )
    ).all():
        for path, entry in row.field_meta.items():
            if entry.get("locked") or entry.get("source") == Source.USER:
                await set_lock(
                    session, account, path, False, context_key=row.context_key, user_id=user_id
                )


async def restore_version(
    session: AsyncSession,
    account: EmailAccount,
    version: int,
    *,
    context_key: str,
    language: str,
    user_id: uuid.UUID,
) -> None:
    snapshot = await session.scalar(
        select(StyleProfileVersion).where(
            StyleProfileVersion.email_account_id == account.id,
            StyleProfileVersion.context_key == context_key,
            StyleProfileVersion.language == language,
            StyleProfileVersion.version == version,
        )
    )
    if snapshot is None:
        raise NotFoundError("Version not found.")
    row = await get_profile_row(session, account, context_key, language)
    assert row is not None  # noqa: S101
    await save_profile(
        session,
        row,
        snapshot.snapshot,
        snapshot.field_meta,
        source="rollback",
        summary=f"Restored version {version}",
        user_id=user_id,
    )


# --- Calibration ----------------------------------------------------------------------------


async def submit_quiz(
    session: AsyncSession,
    account: EmailAccount,
    answers: dict[str, calibration.Choice],
    user_id: uuid.UUID,
) -> int:
    fields = calibration.answers_to_fields(answers)
    row = await get_profile_row(session, account, BASE_CONTEXT, ANY_LANGUAGE)
    assert row is not None  # noqa: S101
    profile, meta = dict(row.profile), dict(row.field_meta)
    changed = 0
    for path, value in fields.items():
        current = meta.get(path, {})
        if current.get("locked") or current.get("source") == Source.USER:
            continue  # the owner's own explicit choice wins over the quiz
        set_path(profile, path, validate_value(path, value))
        meta[path] = meta_entry(Source.CALIBRATION, confidence=0.6)
        changed += 1
    await save_profile(
        session,
        row,
        profile,
        meta,
        source="calibration",
        summary="Calibration quiz",
        user_id=user_id,
    )
    settings = await settings_for(session, account)
    if settings.status in (MailPrintStatus.NEEDS_CALIBRATION, MailPrintStatus.OFF):
        settings.status = MailPrintStatus.READY
        settings.status_detail = "Started from your quiz answers; refines as you send email."
    return changed


async def add_samples(
    session: AsyncSession, enc: Encryptor, account: EmailAccount, texts: list[str]
) -> int:
    settings = await settings_for(session, account)
    added = 0
    for text in texts:
        message = NormalizedMessage(
            provider_message_id=calibration.pasted_id(text),
            provider_thread_id="",
            rfc822_message_id=None,
            in_reply_to=None,
            references=None,
            sender=Address("", account.email_address),
            reply_to=None,
            to=[],
            cc=[],
            subject="(pasted sample)",
            body_text=text,
            received_at=calibration.now(),
            label_ids=["SENT"],
        )
        result = await ingest_sent(
            session, enc, account, settings, message, source_override=SentSource.PASTED
        )
        added += 1 if result.stored and result.eligible else 0
    return added


# --- Read models ----------------------------------------------------------------------------


def _field_out(path: str, profile: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    entry = meta.get(path, {})
    return {
        "path": path,
        "label": FIELD_LABELS[path],
        "value": get_path(profile, path),
        "set": path in meta,
        "source": entry.get("source"),
        "locked": bool(entry.get("locked")),
        "confidence": entry.get("confidence"),
        "evidence": entry.get("evidence", 0),
        "from_ai_settings": bool(entry.get("from_ai_settings")),
    }


async def overview(session: AsyncSession, account: EmailAccount) -> dict[str, Any]:
    settings = await settings_for(session, account)
    config, _ = await AiConfigRepository(session, account.organization_id).load()
    rows = (
        await session.scalars(
            select(StyleProfile).where(StyleProfile.email_account_id == account.id)
        )
    ).all()
    base = next(
        (r for r in rows if r.context_key == BASE_CONTEXT and r.language == ANY_LANGUAGE), None
    )
    base_profile = dict(base.profile) if base else Profile().model_dump(mode="json")
    base_meta = dict(base.field_meta) if base else {}
    manual = manual_layer(config.communication)
    for path, entry in manual.meta.items():
        if base_meta.get(path, {}).get("source") != Source.USER:
            set_path(base_profile, path, get_path(manual.profile, path))
            base_meta[path] = {**entry, "from_ai_settings": True}
    job = await session.scalar(
        select(BackfillJob)
        .where(BackfillJob.email_account_id == account.id)
        .order_by(BackfillJob.created_at.desc())
    )

    async def count(*conditions: Any) -> int:
        return int(await session.scalar(select(func.count()).where(*conditions)) or 0)

    sent = SentMessage.email_account_id == account.id
    contexts = []
    for row in rows:
        if row.context_key == BASE_CONTEXT:
            continue
        contexts.append(
            {
                "key": row.context_key,
                "label": CONTEXTS.get(row.context_key, row.context_key),
                "language": row.language,
                "emails": row.sample_size,
                "fields": [_field_out(p, row.profile, row.field_meta) for p in row.field_meta],
            }
        )
    languages = [
        {"language": r.language, "emails": r.sample_size}
        for r in rows
        if r.context_key == BASE_CONTEXT and r.language != ANY_LANGUAGE
    ]
    return {
        "account": {"id": str(account.id), "email": account.email_address},
        "settings": {
            "enabled": settings.enabled,
            "paused": settings.paused,
            "consent_at": settings.consent_at,
            "status": settings.status,
            "status_detail": settings.status_detail,
            "last_built_at": settings.last_built_at,
            **{k: getattr(settings, k) for k in SETTINGS_FIELDS},
        },
        "backfill": (
            {
                "status": job.status,
                "processed": job.processed,
                "stored": job.stored,
                "skipped": job.skipped,
                "estimate": job.estimate,
                "error": job.error,
            }
            if job
            else None
        ),
        "counts": {
            "analysed": await count(sent),
            "learnable": await count(
                sent, SentMessage.eligible.is_(True), SentMessage.source.in_(SentSource.LEARNABLE)
            ),
            "excluded": await count(sent, SentMessage.eligible.is_(False)),
            "examples": await count(StyleExample.email_account_id == account.id),
            "contacts": await count(Contact.email_account_id == account.id),
        },
        "profile": {
            "description": describe_for_user(Profile.model_validate(base_profile)),
            "fields": [_field_out(p, base_profile, base_meta) for p in FIELD_PATHS],
        },
        "contexts": contexts,
        "languages": languages,
        "kpis": await kpis(session, account.id),
    }


async def list_suggestions(session: AsyncSession, account: EmailAccount) -> list[Suggestion]:
    since = datetime.now(UTC) - timedelta(days=60)
    return list(
        (
            await session.scalars(
                select(Suggestion)
                .where(
                    Suggestion.email_account_id == account.id,
                    (Suggestion.status == SuggestionStatus.PENDING)
                    | (Suggestion.updated_at >= since),
                )
                .order_by(Suggestion.updated_at.desc())
                .limit(100)
            )
        ).all()
    )


async def versions(session: AsyncSession, account: EmailAccount) -> list[StyleProfileVersion]:
    return list(
        (
            await session.scalars(
                select(StyleProfileVersion)
                .where(StyleProfileVersion.email_account_id == account.id)
                .order_by(StyleProfileVersion.created_at.desc())
                .limit(50)
            )
        ).all()
    )


async def contacts(session: AsyncSession, account: EmailAccount) -> list[Contact]:
    return list(
        (
            await session.scalars(
                select(Contact)
                .where(Contact.email_account_id == account.id)
                .order_by(Contact.sent_count.desc(), Contact.last_contact_at.desc())
                .limit(200)
            )
        ).all()
    )


async def set_relationship(
    session: AsyncSession, account: EmailAccount, contact_id: uuid.UUID, relationship: str
) -> Contact:
    if relationship not in RELATIONSHIPS:
        raise ConflictError("Unknown relationship type.")
    contact = await session.scalar(
        select(Contact).where(Contact.id == contact_id, Contact.email_account_id == account.id)
    )
    if contact is None:
        raise NotFoundError("Contact not found.")
    contact.relationship = relationship
    contact.relationship_source = "user"
    contact.relationship_confidence = 1.0
    return contact


async def learned_emails(session: AsyncSession, account: EmailAccount) -> list[SentMessage]:
    return list(
        (
            await session.scalars(
                select(SentMessage)
                .where(SentMessage.email_account_id == account.id)
                .order_by(SentMessage.sent_at.desc())
                .limit(100)
            )
        ).all()
    )


async def exclude_email(session: AsyncSession, account: EmailAccount, sent_id: uuid.UUID) -> None:
    row = await session.scalar(
        select(SentMessage).where(
            SentMessage.id == sent_id, SentMessage.email_account_id == account.id
        )
    )
    if row is None:
        raise NotFoundError("Email not found.")
    row.eligible = False
    row.exclusion_reason = "excluded by you"
    row.body_encrypted = None
    await session.execute(delete(StyleExample).where(StyleExample.sent_message_id == row.id))


async def kpis(session: AsyncSession, account_id: uuid.UUID) -> dict[str, Any]:
    """How much the owner still changes drafts (falling = MailPrint is working)."""
    since = datetime.now(UTC) - timedelta(weeks=8)
    events = (
        await session.scalars(
            select(FeedbackEvent).where(
                FeedbackEvent.email_account_id == account_id, FeedbackEvent.created_at >= since
            )
        )
    ).all()
    sent_outcomes = (Outcome.SENT_UNEDITED, Outcome.SENT_EDITED, Outcome.REWRITTEN)
    weeks: dict[str, dict[str, Any]] = {}
    for e in events:
        if e.outcome not in sent_outcomes:
            continue
        start = (e.created_at - timedelta(days=e.created_at.weekday())).date().isoformat()
        w = weeks.setdefault(start, {"week": start, "sent": 0, "unedited": 0, "edit_size": []})
        w["sent"] += 1
        w["unedited"] += 1 if e.outcome == Outcome.SENT_UNEDITED else 0
        if e.outcome == Outcome.SENT_EDITED:
            w["edit_size"].append(float(e.metrics.get("edit_size", 0.0)))
    trend = []
    for start in sorted(weeks):
        w = weeks[start]
        sizes = w["edit_size"]
        trend.append(
            {
                "week": start,
                "sent": w["sent"],
                "unedited_share": round(w["unedited"] / w["sent"], 3) if w["sent"] else None,
                "avg_edit_size": round(sum(sizes) / len(sizes), 3) if sizes else None,
            }
        )
    sent_events = [e for e in events if e.outcome in sent_outcomes]
    total = len(sent_events)
    return {
        "drafts_sent": total,
        "unedited_share": (
            round(sum(1 for e in sent_events if e.outcome == Outcome.SENT_UNEDITED) / total, 3)
            if total
            else None
        ),
        "rewrite_share": (
            round(sum(1 for e in sent_events if e.outcome == Outcome.REWRITTEN) / total, 3)
            if total
            else None
        ),
        "regenerated": sum(1 for e in events if e.outcome == Outcome.REGENERATED),
        "trend": trend,
    }
