"""MailPrint background jobs: read sent mail, build the profile, learn from edits.

Like jobs.py these are plain async functions; Celery wrappers live in tasks/mailprint.py.
Every job re-checks consent (active_settings) so pausing or switching off takes effect at once.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import structlog
from sqlalchemy import select

from app.core.crypto import Encryptor
from app.integrations.email.base import MessageNotFoundError, ReauthorizationRequiredError
from app.modules.email_accounts.models import EmailAccount, EmailAccountStatus
from app.modules.mailprint import discovery, learning
from app.modules.mailprint.builder import build_profile
from app.modules.mailprint.cleaning import detect_signature
from app.modules.mailprint.ingest import forget_sent, ingest_sent
from app.modules.mailprint.models import BackfillJob, MailPrintSettings, MailPrintStatus
from app.modules.mailprint.store import active_settings
from app.workers.runtime import WorkerContext

log = structlog.get_logger(__name__)

BACKFILL_PAGE = 50
BUILD_LOCK_SECONDS = 900
REBUILD_AFTER_EVIDENCE = 25
REBUILD_EVERY = timedelta(days=7)


class MailPrintDispatcher(Protocol):
    def mailprint_backfill(self, account_id: uuid.UUID) -> None: ...

    def mailprint_build(self, account_id: uuid.UUID, reason: str) -> None: ...


async def _account(ctx: WorkerContext, account_id: uuid.UUID) -> EmailAccount | None:
    async with ctx.session_factory() as session:
        account = await session.get(EmailAccount, account_id)
        if account is None or account.status != EmailAccountStatus.CONNECTED:
            return None
        return account


async def backfill_page(
    ctx: WorkerContext, dispatch: MailPrintDispatcher, account_id: uuid.UUID
) -> dict[str, Any]:
    """Read one page of sent mail. Re-queues itself until done, then asks for a build.
    Resumable: the page token is stored after every page."""
    enc = Encryptor(ctx.settings)
    provider = ctx.provider_for(account_id)
    try:
        async with ctx.session_factory() as session:
            settings = await active_settings(session, account_id, lock=True)
            account = await session.get(EmailAccount, account_id)
            job = await session.scalar(
                select(BackfillJob)
                .where(
                    BackfillJob.email_account_id == account_id,
                    BackfillJob.status.in_(("queued", "running")),
                )
                .order_by(BackfillJob.created_at.desc())
                .with_for_update()
            )
            if settings is None or account is None or job is None:
                return {"skipped": True}
            first = job.status == "queued"
            job.status = "running"
            job.started_at = job.started_at or datetime.now(UTC)
            page = await provider.list_sent_ids(
                settings.lookback_days, page_token=job.page_token, page_size=BACKFILL_PAGE
            )
            messages = []
            for mid in page.message_ids:
                try:
                    messages.append(await provider.fetch_message(mid))
                except MessageNotFoundError:
                    continue
            if first and settings.signature_encrypted is None:
                signature = detect_signature([m.body_text for m in messages])
                if signature:
                    settings.signature_encrypted = enc.encrypt(signature)
            for message in messages:
                result = await ingest_sent(
                    session, enc, account, settings, message, provider=provider
                )
                job.processed += 1
                if result.stored and result.eligible:
                    job.stored += 1
                else:
                    job.skipped += 1
            job.page_token = page.next_page_token
            more = bool(page.next_page_token) and job.processed < settings.max_backfill
            settings.status_detail = f"Read {job.processed} sent emails…"
            if not more:
                job.status = "done"
                job.finished_at = datetime.now(UTC)
                settings.status = MailPrintStatus.BUILDING
                settings.status_detail = "Building your MailPrint…"
            await session.commit()
            summary = {"processed": job.processed, "stored": job.stored, "more": more}
    except ReauthorizationRequiredError:
        await _fail(ctx, account_id, "Gmail needs to be reconnected.")
        return {"failed": True}
    finally:
        await provider.aclose()
    if summary["more"]:
        dispatch.mailprint_backfill(account_id)
    else:
        dispatch.mailprint_build(account_id, "bootstrap")
    return summary


async def _fail(ctx: WorkerContext, account_id: uuid.UUID, detail: str) -> None:
    async with ctx.session_factory() as session:
        settings = await active_settings(session, account_id)
        if settings is not None:
            settings.status = MailPrintStatus.FAILED
            settings.status_detail = detail
        job = await session.scalar(
            select(BackfillJob).where(
                BackfillJob.email_account_id == account_id,
                BackfillJob.status.in_(("queued", "running")),
            )
        )
        if job is not None:
            job.status = "failed"
            job.error = detail
        await session.commit()


async def ingest_new_sent(
    ctx: WorkerContext,
    account_id: uuid.UUID,
    message_ids: list[str],
    deleted_ids: list[str],
) -> int:
    """Sent mail seen by the regular sync (also matches drafts sent or replaced in Gmail)."""
    enc = Encryptor(ctx.settings)
    provider = ctx.provider_for(account_id)
    stored = 0
    try:
        async with ctx.session_factory() as session:
            settings = await active_settings(session, account_id, lock=True)
            account = await session.get(EmailAccount, account_id)
            if settings is None or account is None:
                return 0
            await forget_sent(session, account_id, deleted_ids)
            for message_id in message_ids:
                try:
                    message = await provider.fetch_message(message_id)
                except MessageNotFoundError:
                    continue
                result = await ingest_sent(
                    session,
                    enc,
                    account,
                    settings,
                    message,
                    provider=provider,
                    embedder=ctx.embedder,
                )
                stored += 1 if result.stored else 0
            await session.commit()
    finally:
        await provider.aclose()
    return stored


async def build(ctx: WorkerContext, account_id: uuid.UUID, reason: str) -> dict[str, Any]:
    lock = f"lock:mailprint:build:{account_id}"
    if not await ctx.redis.set(lock, "1", nx=True, ex=BUILD_LOCK_SECONDS):
        return {"skipped": "already building"}
    try:
        async with ctx.session_factory() as session:
            settings = await active_settings(session, account_id)
            account = await session.get(EmailAccount, account_id)
            if settings is None or account is None:
                return {"skipped": True}
            try:
                return await build_profile(
                    session,
                    Encryptor(ctx.settings),
                    ctx.llm,
                    ctx.embedder,
                    account,
                    settings,
                    reason=reason,
                )
            except Exception as exc:
                await session.rollback()
                settings = await active_settings(session, account_id)
                if settings is not None:
                    settings.status = MailPrintStatus.FAILED
                    settings.status_detail = (
                        f"Building failed ({type(exc).__name__}); it will be retried."
                    )
                    await session.commit()
                raise
    finally:
        await ctx.redis.delete(lock)


async def _learning_accounts(ctx: WorkerContext) -> list[uuid.UUID]:
    async with ctx.session_factory() as session:
        return list(
            (
                await session.scalars(
                    select(MailPrintSettings.email_account_id).where(
                        MailPrintSettings.enabled.is_(True),
                        MailPrintSettings.paused.is_(False),
                    )
                )
            ).all()
        )


async def process_feedback(ctx: WorkerContext) -> dict[str, int]:
    """Analyse new draft outcomes, then promote recurring edits into suggestions/changes."""
    enc = Encryptor(ctx.settings)
    totals = {"events": 0, "observations": 0, "suggestions": 0}
    for account_id in await _learning_accounts(ctx):
        async with ctx.session_factory() as session:
            settings = await active_settings(session, account_id)
            account = await session.get(EmailAccount, account_id)
            if settings is None or account is None:
                continue
            events = await learning.pending_events(session, account_id)
            for event in events:
                totals["observations"] += await learning.analyse_event(
                    session, enc, ctx.llm, account, settings, event
                )
                totals["events"] += 1
            if events:
                totals["suggestions"] += await learning.promote(session, account, settings)
            await session.commit()
    return totals


async def maybe_rebuild(ctx: WorkerContext, dispatch: MailPrintDispatcher) -> int:
    queued = 0
    now = datetime.now(UTC)
    async with ctx.session_factory() as session:
        rows = (
            await session.scalars(
                select(MailPrintSettings).where(
                    MailPrintSettings.enabled.is_(True),
                    MailPrintSettings.paused.is_(False),
                    MailPrintSettings.status.in_(
                        (MailPrintStatus.READY, MailPrintStatus.NEEDS_CALIBRATION)
                    ),
                    MailPrintSettings.new_evidence > 0,
                )
            )
        ).all()
    for row in rows:
        stale = row.last_built_at is None or now - row.last_built_at > REBUILD_EVERY
        if row.new_evidence >= REBUILD_AFTER_EVIDENCE or stale:
            dispatch.mailprint_build(row.email_account_id, "rebuild")
            queued += 1
    return queued


async def discover_all(ctx: WorkerContext) -> int:
    made = 0
    for account_id in await _learning_accounts(ctx):
        async with ctx.session_factory() as session:
            settings = await active_settings(session, account_id)
            account = await session.get(EmailAccount, account_id)
            if settings is None or account is None:
                continue
            made += await discovery.discover(session, account, settings)
            await session.commit()
    return made
