"""What MailPrint learned, as suggestions: create (de-duplicated), apply, dismiss, revert.

Style changes may be applied automatically (low risk, auto-apply on, field not locked). Business
facts and contact types are never applied without the owner."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError
from app.modules.ai_config.service import AiConfigService
from app.modules.email_accounts.models import EmailAccount
from app.modules.mailprint.models import (
    ANY_LANGUAGE,
    BASE_CONTEXT,
    Contact,
    MailPrintSettings,
    Suggestion,
    SuggestionKind,
    SuggestionStatus,
)
from app.modules.mailprint.profile import (
    LOW_RISK_PATHS,
    Source,
    get_path,
    is_locked,
    meta_entry,
    set_path,
    validate_value,
)
from app.modules.mailprint.store import get_profile_row, save_profile

AUTO_APPLY_WEEKLY_CAP = 3
DEDUPE_DAYS = 30
COOLDOWN_DAYS = 30


async def find_similar(
    session: AsyncSession,
    account_id: uuid.UUID,
    *,
    kind: str,
    path: str,
    context_key: str,
    value: Any,
    title: str,
) -> Suggestion | None:
    since = datetime.now(UTC) - timedelta(days=DEDUPE_DAYS)
    rows = (
        await session.scalars(
            select(Suggestion).where(
                Suggestion.email_account_id == account_id,
                Suggestion.kind == kind,
                Suggestion.path == path,
                Suggestion.context_key == context_key,
                Suggestion.created_at >= since,
            )
        )
    ).all()
    for row in rows:
        if kind == SuggestionKind.FACT and row.title.lower() == title.lower():
            return row
        if kind != SuggestionKind.FACT and row.value == value:
            return row
    return None


async def in_cooldown(
    session: AsyncSession, account_id: uuid.UUID, path: str, context: str
) -> bool:
    since = datetime.now(UTC) - timedelta(days=COOLDOWN_DAYS)
    hit = await session.scalar(
        select(Suggestion.id).where(
            Suggestion.email_account_id == account_id,
            Suggestion.path == path,
            Suggestion.context_key == context,
            Suggestion.status == SuggestionStatus.REVERTED,
            Suggestion.updated_at >= since,
        )
    )
    return hit is not None


async def auto_applied_this_week(session: AsyncSession, account_id: uuid.UUID) -> int:
    since = datetime.now(UTC) - timedelta(days=7)
    return int(
        await session.scalar(
            select(func.count()).where(
                Suggestion.email_account_id == account_id,
                Suggestion.status == SuggestionStatus.AUTO_APPLIED,
                Suggestion.applied_at >= since,
            )
        )
        or 0
    )


async def suggest(
    session: AsyncSession,
    account: EmailAccount,
    settings: MailPrintSettings,
    *,
    kind: str,
    title: str,
    rationale: str,
    value: Any,
    path: str = "",
    previous: Any = None,
    evidence: dict[str, Any] | None = None,
    context_key: str = BASE_CONTEXT,
    language: str = ANY_LANGUAGE,
    contact_id: uuid.UUID | None = None,
    allow_auto: bool = True,
) -> Suggestion | None:
    """Create a suggestion unless an equivalent one exists; auto-apply when allowed."""
    if await find_similar(
        session, account.id, kind=kind, path=path, context_key=context_key, value=value, title=title
    ):
        return None
    risk = "low" if kind == SuggestionKind.STYLE and path in LOW_RISK_PATHS else "high"
    row = Suggestion(
        organization_id=account.organization_id,
        email_account_id=account.id,
        kind=kind,
        context_key=context_key,
        language=language,
        contact_id=contact_id,
        path=path,
        value=value,
        previous=previous,
        title=title[:300],
        rationale=rationale,
        evidence=evidence or {},
        risk=risk,
    )
    session.add(row)
    await session.flush()
    if (
        allow_auto
        and kind == SuggestionKind.STYLE
        and risk == "low"
        and settings.auto_apply_mode == "low_risk"
        and await auto_applied_this_week(session, account.id) < AUTO_APPLY_WEEKLY_CAP
        and not await in_cooldown(session, account.id, path, context_key)
    ):
        profile_row = await get_profile_row(session, account, context_key, language)
        if profile_row is not None and not is_locked(profile_row.field_meta, path):
            await apply(session, account, row, user_id=None, automatic=True)
    return row


async def get(session: AsyncSession, account_id: uuid.UUID, suggestion_id: uuid.UUID) -> Suggestion:
    row = await session.scalar(
        select(Suggestion).where(
            Suggestion.id == suggestion_id, Suggestion.email_account_id == account_id
        )
    )
    if row is None:
        raise NotFoundError("Suggestion not found.")
    return row


async def apply(
    session: AsyncSession,
    account: EmailAccount,
    row: Suggestion,
    *,
    user_id: uuid.UUID | None,
    automatic: bool = False,
) -> None:
    if row.status not in (SuggestionStatus.PENDING,):
        raise ConflictError("This suggestion was already handled.")
    if row.kind == SuggestionKind.STYLE:
        profile_row = await get_profile_row(session, account, row.context_key, row.language)
        assert profile_row is not None  # noqa: S101  (create=True)
        profile = dict(profile_row.profile)
        meta = dict(profile_row.field_meta)
        row.previous = get_path(profile, row.path) if row.path in meta else None
        set_path(profile, row.path, validate_value(row.path, row.value))
        # Accepting by hand makes it the owner's choice; automatic changes stay MailPrint's.
        meta[row.path] = meta_entry(
            Source.FEEDBACK if automatic else Source.USER,
            confidence=0.8,
            evidence=int(row.evidence.get("events", 0)),
            locked=False,
        )
        await save_profile(
            session,
            profile_row,
            profile,
            meta,
            source="feedback" if automatic else "user",
            summary=row.title,
            user_id=user_id,
        )
    elif row.kind == SuggestionKind.FACT:
        service = AiConfigService(session, account.organization_id)
        config, version = await service.get()
        text = str(row.value).strip()
        if text and text not in config.instructions:
            updated = config.model_copy(update={"instructions": [*config.instructions, text]})
            await service.save(
                updated,
                base_version=version,
                source="mailprint",
                summary=f"MailPrint: {row.title}"[:500],
                user_id=user_id,
            )
    elif row.kind == SuggestionKind.CONTACT and row.contact_id is not None:
        contact = await session.get(Contact, row.contact_id)
        if contact is not None:
            contact.relationship = str(row.value)
            contact.relationship_source = "user"
            contact.relationship_confidence = 1.0
    row.status = SuggestionStatus.AUTO_APPLIED if automatic else SuggestionStatus.APPLIED
    row.applied_at = datetime.now(UTC)


def dismiss(row: Suggestion) -> None:
    if row.status != SuggestionStatus.PENDING:
        raise ConflictError("This suggestion was already handled.")
    row.status = SuggestionStatus.DISMISSED


async def revert(
    session: AsyncSession, account: EmailAccount, row: Suggestion, *, user_id: uuid.UUID | None
) -> None:
    """Undo an applied style change (also starts a cool-down for that field)."""
    if row.kind != SuggestionKind.STYLE or row.status not in (
        SuggestionStatus.APPLIED,
        SuggestionStatus.AUTO_APPLIED,
    ):
        raise ConflictError("Only applied style changes can be undone.")
    profile_row = await get_profile_row(session, account, row.context_key, row.language)
    assert profile_row is not None  # noqa: S101
    profile = dict(profile_row.profile)
    meta = dict(profile_row.field_meta)
    if row.previous is None:
        meta.pop(row.path, None)
    else:
        set_path(profile, row.path, row.previous)
        meta[row.path] = meta_entry(Source.USER if user_id else Source.LEARNED, locked=False)
    await save_profile(
        session,
        profile_row,
        profile,
        meta,
        source="rollback",
        summary=f"Undid: {row.title}",
        user_id=user_id,
    )
    row.status = SuggestionStatus.REVERTED
