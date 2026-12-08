"""Mailbox synchronisation: turn provider history into stored, de-duplicated Email rows.

Notifications are only hints. The source of truth is always the provider's history API,
read from our stored cursor, so duplicate or missed notifications cannot cause duplicate or
lost emails (the unique (account, provider_message_id) constraint is the final guard).
"""

import uuid
from dataclasses import asdict
from datetime import UTC, datetime

import structlog
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import Encryptor
from app.integrations.email.base import (
    EmailProvider,
    HistoryExpiredError,
    NormalizedMessage,
)
from app.modules.email_accounts.models import EmailAccount, EmailAccountStatus
from app.modules.emails.models import Email, EmailStatus, EmailThread
from app.modules.emails.prefilter import skip_reason

log = structlog.get_logger(__name__)


async def _thread_for(
    session: AsyncSession, account: EmailAccount, message: NormalizedMessage
) -> uuid.UUID:
    stmt = (
        insert(EmailThread)
        .values(
            id=uuid.uuid4(),
            organization_id=account.organization_id,
            email_account_id=account.id,
            provider_thread_id=message.provider_thread_id,
            subject=message.subject[:1000],
            last_message_at=message.received_at,
        )
        .on_conflict_do_update(
            index_elements=["email_account_id", "provider_thread_id"],
            set_={"last_message_at": message.received_at},
        )
        .returning(EmailThread.id)
    )
    thread_id: uuid.UUID = (await session.execute(stmt)).scalar_one()
    return thread_id


async def store_message(
    session: AsyncSession, enc: Encryptor, account: EmailAccount, message: NormalizedMessage
) -> uuid.UUID | None:
    """Insert the message if new. Returns the new email id, or None if it already existed."""
    thread_id = await _thread_for(session, account, message)
    reason = skip_reason(message, account.email_address)
    values = {
        "id": uuid.uuid4(),
        "organization_id": account.organization_id,
        "email_account_id": account.id,
        "thread_id": thread_id,
        "provider_message_id": message.provider_message_id,
        "rfc822_message_id": message.rfc822_message_id,
        "in_reply_to": message.in_reply_to,
        "references": message.references,
        "sender_name": message.sender.name[:320],
        "sender_email": message.sender.email[:320],
        "reply_to_email": message.reply_to.email if message.reply_to else None,
        "to_addresses": [asdict(a) for a in message.to],
        "cc_addresses": [asdict(a) for a in message.cc],
        "subject": message.subject[:1000],
        "body_encrypted": enc.encrypt(message.body_text),
        "received_at": message.received_at,
        "label_ids": message.label_ids,
        "attachments": [asdict(a) for a in message.attachments],
        "headers": message.headers,
        "status": EmailStatus.SKIPPED if reason else EmailStatus.RECEIVED,
        "status_reason": reason,
    }
    stmt = (
        insert(Email)
        .values(**values)
        .on_conflict_do_nothing(index_elements=["email_account_id", "provider_message_id"])
        .returning(Email.id)
    )
    new_id: uuid.UUID | None = (await session.execute(stmt)).scalar_one_or_none()
    return new_id if new_id is not None and reason is None else None


async def sync_mailbox(
    session: AsyncSession,
    enc: Encryptor,
    account_id: uuid.UUID,
    provider: EmailProvider,
) -> list[uuid.UUID]:
    """Fetch everything new since the stored cursor. Returns ids of emails to process."""
    account = await session.get(EmailAccount, account_id, with_for_update=True)
    if account is None or account.status != EmailAccountStatus.CONNECTED:
        return []
    if not account.history_id:
        account.history_id = (await provider.get_profile()).history_id
        await session.commit()
        return []
    try:
        page = await provider.get_message_history(account.history_id)
        message_ids, new_cursor = page.message_ids, page.history_id
    except HistoryExpiredError:
        log.warning("gmail.history_expired", account_id=str(account.id))
        message_ids = await provider.list_recent_inbox_ids(newer_than_days=2)
        new_cursor = (await provider.get_profile()).history_id

    to_process: list[uuid.UUID] = []
    known = set(
        (
            await session.scalars(
                select(Email.provider_message_id).where(
                    Email.email_account_id == account.id,
                    Email.provider_message_id.in_(message_ids),
                )
            )
        ).all()
    )
    for message_id in message_ids:
        if message_id in known:
            continue
        message = await provider.fetch_message(message_id)
        # Only mail received after the mailbox was connected (protects against reconciling
        # the backlog of an expired history cursor into replies to stale threads).
        if account.created_at and message.received_at < account.created_at:
            continue
        new_id = await store_message(session, enc, account, message)
        if new_id is not None:
            to_process.append(new_id)
    account.history_id = new_cursor
    account.last_synced_at = datetime.now(UTC)
    account.last_error = None
    await session.commit()
    if message_ids:
        log.info("gmail.synced", account_id=str(account.id), new=len(to_process))
    return to_process
