"""Persistence helpers shared by MailPrint's ingestion, learning, pipeline and API code."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.email_accounts.models import EmailAccount
from app.modules.mailprint.contexts import domain_of, infer_relationship
from app.modules.mailprint.models import (
    ANY_LANGUAGE,
    BASE_CONTEXT,
    Contact,
    MailPrintSettings,
    StyleProfile,
    StyleProfileVersion,
)
from app.modules.mailprint.profile import (
    Layer,
    Profile,
    ProfileChange,
    diff_profiles,
)


async def get_settings(
    session: AsyncSession, account: EmailAccount, *, create: bool = False, lock: bool = False
) -> MailPrintSettings | None:
    stmt = select(MailPrintSettings).where(MailPrintSettings.email_account_id == account.id)
    if lock:
        stmt = stmt.with_for_update()
    row = (await session.scalars(stmt)).one_or_none()
    if row is None and create:
        await session.execute(
            insert(MailPrintSettings)
            .values(
                id=uuid.uuid4(),
                organization_id=account.organization_id,
                email_account_id=account.id,
            )
            .on_conflict_do_nothing(index_elements=["email_account_id"])
        )
        row = (await session.scalars(stmt)).one()
    return row


async def active_settings(
    session: AsyncSession, account_id: uuid.UUID, *, lock: bool = False
) -> MailPrintSettings | None:
    """Settings if MailPrint is switched on and not paused for this mailbox."""
    stmt = select(MailPrintSettings).where(MailPrintSettings.email_account_id == account_id)
    if lock:
        stmt = stmt.with_for_update()
    row = (await session.scalars(stmt)).one_or_none()
    if row is None or not row.enabled or row.paused:
        return None
    return row


async def upsert_contact(
    session: AsyncSession,
    account: EmailAccount,
    email: str,
    name: str,
    *,
    at: datetime,
    sent: bool = False,
    received: bool = False,
    formality: float | None = None,
    greeting: str | None = None,
    sign_off: str | None = None,
) -> Contact:
    address = email.lower().strip()[:320]
    await session.execute(
        insert(Contact)
        .values(
            id=uuid.uuid4(),
            organization_id=account.organization_id,
            email_account_id=account.id,
            email=address,
            display_name=name[:320],
            domain=domain_of(address)[:255],
        )
        .on_conflict_do_nothing(index_elements=["email_account_id", "email"])
    )
    contact = (
        await session.scalars(
            select(Contact)
            .where(Contact.email_account_id == account.id, Contact.email == address)
            .with_for_update()
        )
    ).one()
    if name and not contact.display_name:
        contact.display_name = name[:320]
    if sent:
        contact.sent_count += 1
    if received:
        contact.received_count += 1
    if contact.first_contact_at is None or at < contact.first_contact_at:
        contact.first_contact_at = at
    if contact.last_contact_at is None or at > contact.last_contact_at:
        contact.last_contact_at = at
    if formality is not None:
        # Rolling mean with a cap so recent behaviour keeps mattering.
        n = min(contact.sent_count, 20)
        contact.formality = (
            formality
            if contact.formality is None or n <= 1
            else round((contact.formality * (n - 1) + formality) / n, 3)
        )
    if greeting:
        contact.greeting_hint = greeting[:100]
    if sign_off:
        contact.sign_off_hint = sign_off[:100]
    if contact.relationship_source != "user":
        inferred = infer_relationship(address, account.email_address, formality=contact.formality)
        if (
            inferred.confidence >= contact.relationship_confidence
            or inferred.relationship != "unknown"
        ):
            contact.relationship = inferred.relationship
            contact.relationship_confidence = inferred.confidence
    return contact


# --- Profiles ---------------------------------------------------------------------------------


async def profile_rows(session: AsyncSession, account_id: uuid.UUID) -> list[StyleProfile]:
    return list(
        (
            await session.scalars(
                select(StyleProfile).where(StyleProfile.email_account_id == account_id)
            )
        ).all()
    )


async def get_profile_row(
    session: AsyncSession,
    account: EmailAccount,
    context_key: str = BASE_CONTEXT,
    language: str = ANY_LANGUAGE,
    *,
    create: bool = True,
) -> StyleProfile | None:
    stmt = (
        select(StyleProfile)
        .where(
            StyleProfile.email_account_id == account.id,
            StyleProfile.context_key == context_key,
            StyleProfile.language == language,
        )
        .with_for_update()
    )
    row = (await session.scalars(stmt)).one_or_none()
    if row is None and create:
        await session.execute(
            insert(StyleProfile)
            .values(
                id=uuid.uuid4(),
                organization_id=account.organization_id,
                email_account_id=account.id,
                context_key=context_key,
                language=language,
                version=0,
                profile=Profile().model_dump(mode="json"),
                field_meta={},
                stats={},
                sample_size=0,
            )
            .on_conflict_do_nothing(index_elements=["email_account_id", "context_key", "language"])
        )
        row = (await session.scalars(stmt)).one()
    return row


def layers_from_rows(rows: list[StyleProfile], context_key: str, language: str) -> list[Layer]:
    """Order: base/any-language, base/language, context/any-language, context/language."""
    wanted = [
        (BASE_CONTEXT, ANY_LANGUAGE),
        (BASE_CONTEXT, language),
        (context_key, ANY_LANGUAGE),
        (context_key, language),
    ]
    by_key = {(r.context_key, r.language): r for r in rows}
    seen: set[tuple[str, str]] = set()
    layers: list[Layer] = []
    for key in wanted:
        if key in seen or key not in by_key:
            continue
        seen.add(key)
        row = by_key[key]
        layers.append(Layer(row.profile, row.field_meta))
    return layers


def _change_dicts(changes: list[ProfileChange]) -> list[dict[str, Any]]:
    return [{"path": c.path, "before": c.before, "after": c.after} for c in changes]


async def save_profile(
    session: AsyncSession,
    row: StyleProfile,
    profile: dict[str, Any],
    meta: dict[str, Any],
    *,
    source: str,
    summary: str,
    user_id: uuid.UUID | None = None,
    stats: dict[str, Any] | None = None,
    sample_size: int | None = None,
) -> list[ProfileChange]:
    """Validate, store and version a profile. Returns the field changes (empty = no-op)."""
    validated = Profile.model_validate(profile).model_dump(mode="json")
    changes = diff_profiles(row.profile, validated)
    meta_changed = meta != row.field_meta
    if stats is not None:
        row.stats = stats
    if sample_size is not None:
        row.sample_size = sample_size
    if not changes and not meta_changed:
        return []
    row.version += 1
    row.profile = validated
    row.field_meta = meta
    session.add(
        StyleProfileVersion(
            organization_id=row.organization_id,
            email_account_id=row.email_account_id,
            context_key=row.context_key,
            language=row.language,
            version=row.version,
            source=source,
            summary=summary[:500],
            snapshot=validated,
            field_meta=meta,
            diff=_change_dicts(changes),
            created_by_user_id=user_id,
        )
    )
    return changes
