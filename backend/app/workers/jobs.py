"""Background jobs as plain async functions (Celery tasks are thin wrappers around these).

Jobs never call Celery directly; they enqueue follow-up work through a `Dispatcher`, so they
can be tested without a broker.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Protocol

import structlog
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert

from app.core.crypto import Encryptor
from app.integrations.email.base import ReauthorizationRequiredError
from app.modules.automation import service as automation
from app.modules.automation.models import AutomationSettings
from app.modules.email_accounts.models import EmailAccount, EmailAccountStatus
from app.modules.emails.ingestion import sync_mailbox_full
from app.modules.emails.models import (
    DraftStatus,
    Email,
    EmailDraft,
    EmailStatus,
    ProcessedEvent,
)
from app.modules.emails.outbound import SendResult, send_draft
from app.modules.knowledge_base import service as knowledge
from app.modules.mailprint.store import active_settings
from app.workers.runtime import WorkerContext
from app.workflows.email_pipeline import PipelineDeps, PipelineResult, process_email

log = structlog.get_logger(__name__)

SYNC_LOCK_SECONDS = 300
EMAIL_LOCK_SECONDS = 900
POLL_DEDUPE_SECONDS = 4


class Dispatcher(Protocol):
    def sync_account(self, account_id: uuid.UUID) -> None: ...

    def process_email(self, email_id: uuid.UUID) -> None: ...

    def send_draft_at(self, draft_id: uuid.UUID, eta: datetime) -> None: ...

    def mailprint_ingest(
        self, account_id: uuid.UUID, message_ids: list[str], deleted_ids: list[str]
    ) -> None: ...


def pipeline_deps(ctx: WorkerContext) -> PipelineDeps:
    return PipelineDeps(
        session_factory=ctx.session_factory,
        settings=ctx.settings,
        llm=ctx.llm,
        provider_for=ctx.provider_for,
        embedder=ctx.embedder,
    )


# --- Gmail ----------------------------------------------------------------------------------


async def handle_notification(
    ctx: WorkerContext, dispatch: Dispatcher, event_id: str, email_address: str
) -> bool:
    """A Pub/Sub push hint. Returns False if it was a duplicate or for an unknown mailbox."""
    async with ctx.session_factory() as session:
        inserted = (
            await session.execute(
                insert(ProcessedEvent)
                .values(id=uuid.uuid4(), source="gmail_pubsub", event_key=event_id[:200])
                .on_conflict_do_nothing(index_elements=["source", "event_key"])
                .returning(ProcessedEvent.id)
            )
        ).scalar_one_or_none()
        await session.commit()
        if inserted is None:
            return False
        account_id = await session.scalar(
            select(EmailAccount.id).where(
                EmailAccount.provider == "gmail",
                EmailAccount.email_address == email_address.lower(),
                EmailAccount.status == EmailAccountStatus.CONNECTED,
            )
        )
    if account_id is None:
        return False
    dispatch.sync_account(account_id)
    return True


async def sync_account(ctx: WorkerContext, dispatch: Dispatcher, account_id: uuid.UUID) -> int:
    lock = f"lock:sync:{account_id}"
    again = f"sync:again:{account_id}"
    if not await ctx.redis.set(lock, "1", nx=True, ex=SYNC_LOCK_SECONDS):
        # A sync is running; make sure it runs once more afterwards so nothing is missed.
        await ctx.redis.set(again, "1", ex=SYNC_LOCK_SECONDS)
        return 0
    provider = ctx.provider_for(account_id)
    try:
        async with ctx.session_factory() as session:
            learning = await active_settings(session, account_id) is not None
            result = await sync_mailbox_full(
                session, Encryptor(ctx.settings), account_id, provider, include_sent=learning
            )
        new_ids = result.new_email_ids
    except ReauthorizationRequiredError:
        log.warning("gmail.reauth_required", account_id=str(account_id))
        return 0
    except Exception as exc:
        async with ctx.session_factory() as session:
            await session.execute(
                update(EmailAccount)
                .where(EmailAccount.id == account_id)
                .values(last_error=f"Sync failed ({type(exc).__name__}); will retry.")
            )
            await session.commit()
        raise
    finally:
        await provider.aclose()
        await ctx.redis.delete(lock)
    for email_id in new_ids:
        dispatch.process_email(email_id)
    if result.sent_message_ids or result.deleted_sent_ids:
        dispatch.mailprint_ingest(account_id, result.sent_message_ids, result.deleted_sent_ids)
    if await ctx.redis.getdel(again):
        dispatch.sync_account(account_id)
    return len(new_ids)


async def poll_all(ctx: WorkerContext, dispatch: Dispatcher) -> int:
    """Frequent check for new mail: queue a sync per connected mailbox. Cheap when nothing
    changed (one History call); the sync lock means overlapping polls never pile up."""
    async with ctx.session_factory() as session:
        accounts = (
            await session.scalars(
                select(EmailAccount.id).where(EmailAccount.status == EmailAccountStatus.CONNECTED)
            )
        ).all()
    queued = 0
    for account_id in accounts:
        # Skip if a sync is already running or queued recently; it will pick up new mail.
        if await ctx.redis.set(f"poll:queued:{account_id}", "1", nx=True, ex=POLL_DEDUPE_SECONDS):
            dispatch.sync_account(account_id)
            queued += 1
    return queued


async def reconcile_all(ctx: WorkerContext, dispatch: Dispatcher) -> None:
    """Catch-up job: sync every mailbox and re-queue emails whose processing got lost."""
    now = datetime.now(UTC)
    async with ctx.session_factory() as session:
        accounts = (
            await session.scalars(
                select(EmailAccount.id).where(EmailAccount.status == EmailAccountStatus.CONNECTED)
            )
        ).all()
        paused_orgs = select(AutomationSettings.organization_id).where(
            AutomationSettings.processing_paused.is_(True)
        )
        stuck = (
            await session.scalars(
                select(Email.id).where(
                    Email.organization_id.not_in(paused_orgs),
                    (
                        (Email.status == EmailStatus.RECEIVED)
                        & (Email.created_at < now - timedelta(minutes=2))
                    )
                    | (
                        (Email.status == EmailStatus.PROCESSING)
                        & (Email.updated_at < now - timedelta(minutes=30))
                    ),
                )
            )
        ).all()
    for account_id in accounts:
        dispatch.sync_account(account_id)
    for email_id in stuck:
        dispatch.process_email(email_id)


async def renew_watches(ctx: WorkerContext) -> int:
    topic = ctx.settings.google_pubsub_topic
    if not topic:
        return 0
    soon = datetime.now(UTC) + timedelta(days=2)
    renewed = 0
    async with ctx.session_factory() as session:
        accounts = (
            await session.scalars(
                select(EmailAccount).where(
                    EmailAccount.status == EmailAccountStatus.CONNECTED,
                    (EmailAccount.watch_expires_at.is_(None))
                    | (EmailAccount.watch_expires_at < soon),
                )
            )
        ).all()
        for account in accounts:
            provider = ctx.provider_for(account.id)
            try:
                _, expires = await provider.register_webhook(topic)
                account.watch_expires_at = expires
                renewed += 1
            except Exception as exc:
                account.last_error = f"Could not renew Gmail push ({type(exc).__name__})."
                log.warning("gmail.watch_failed", account_id=str(account.id), error=str(exc))
            finally:
                await provider.aclose()
        await session.commit()
    return renewed


# --- Pipeline ------------------------------------------------------------------------------


async def run_pipeline(
    ctx: WorkerContext, dispatch: Dispatcher, email_id: uuid.UUID, *, final_attempt: bool
) -> PipelineResult | None:
    lock = f"lock:email:{email_id}"
    if not await ctx.redis.set(lock, "1", nx=True, ex=EMAIL_LOCK_SECONDS):
        return None  # already being processed by another worker
    try:
        result = await process_email(pipeline_deps(ctx), email_id, final_attempt=final_attempt)
    finally:
        await ctx.redis.delete(lock)
    if result.scheduled_draft_id and result.scheduled_send_at:
        dispatch.send_draft_at(result.scheduled_draft_id, result.scheduled_send_at)
    return result


async def send_scheduled(ctx: WorkerContext, draft_id: uuid.UUID) -> SendResult:
    """Send an auto-reply once its cancel window has passed, re-checking the kill switch."""
    async with ctx.session_factory() as session:
        draft = await session.get(EmailDraft, draft_id)
        if draft is None or draft.status != DraftStatus.SCHEDULED:
            return SendResult(False, "not scheduled")
        if draft.scheduled_send_at and draft.scheduled_send_at > datetime.now(UTC):
            return SendResult(False, "not due yet")
        row = await automation.get_settings_row(session, draft.organization_id)
        if not row.auto_send_enabled or row.processing_paused:
            draft.status = DraftStatus.PENDING_APPROVAL
            draft.scheduled_send_at = None
            email = await session.get(Email, draft.email_id)
            if email is not None:
                email.status = EmailStatus.AWAITING_APPROVAL
                email.status_reason = "Auto-send was switched off before sending."
            await session.commit()
            return SendResult(False, "auto-send disabled; moved to approvals")
        await session.commit()
    return await send_draft(
        ctx.session_factory,
        ctx.provider_for,
        draft_id,
        from_statuses=(DraftStatus.SCHEDULED,),
        automatic=True,
    )


async def due_drafts(ctx: WorkerContext) -> list[uuid.UUID]:
    async with ctx.session_factory() as session:
        return list(
            (
                await session.scalars(
                    select(EmailDraft.id).where(
                        EmailDraft.status == DraftStatus.SCHEDULED,
                        EmailDraft.scheduled_send_at <= datetime.now(UTC),
                    )
                )
            ).all()
        )


# --- Knowledge base -------------------------------------------------------------------------


async def index_document(ctx: WorkerContext, document_id: uuid.UUID) -> None:
    embedder = ctx.embedder
    async with ctx.session_factory() as session:
        if embedder is None:
            await knowledge.mark_failed(
                session,
                document_id,
                "No embedding provider configured. Add JINA_API_KEY to backend/.env, "
                "then click Re-index.",
            )
            return
        await knowledge.index_document(session, embedder, document_id)


# --- Maintenance ---------------------------------------------------------------------------


async def purge_old_data(ctx: WorkerContext) -> int:
    """Data minimisation: drop email bodies after the retention period."""
    cutoff = datetime.now(UTC) - timedelta(days=ctx.settings.email_body_retention_days)
    async with ctx.session_factory() as session:
        result = await session.execute(
            update(Email)
            .where(Email.received_at < cutoff, Email.body_encrypted.is_not(None))
            .values(body_encrypted=None)
        )
        await session.execute(
            delete(ProcessedEvent).where(
                ProcessedEvent.created_at < datetime.now(UTC) - timedelta(days=7)
            )
        )
        await session.commit()
    return int(getattr(result, "rowcount", 0) or 0)
