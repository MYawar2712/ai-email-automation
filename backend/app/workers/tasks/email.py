"""Celery tasks for Gmail sync, the AI pipeline, sending, knowledge indexing and maintenance."""

import uuid
from datetime import datetime
from typing import Any

import structlog
from celery import Task

from app.modules.knowledge_base.embeddings import EmbeddingError
from app.workers import jobs
from app.workers.celery_app import celery_app
from app.workers.runtime import run
from app.workflows.email_pipeline import TRANSIENT_ERRORS

log = structlog.get_logger(__name__)

RETRYABLE = TRANSIENT_ERRORS


class CeleryDispatcher:
    def sync_account(self, account_id: uuid.UUID) -> None:
        sync_account.delay(str(account_id))

    def process_email(self, email_id: uuid.UUID) -> None:
        process_email.delay(str(email_id))

    def send_draft_at(self, draft_id: uuid.UUID, eta: datetime) -> None:
        send_scheduled_draft.apply_async(args=(str(draft_id),), eta=eta)

    def index_document(self, document_id: uuid.UUID) -> None:
        index_document.delay(str(document_id))

    def mailprint_ingest(
        self, account_id: uuid.UUID, message_ids: list[str], deleted_ids: list[str]
    ) -> None:
        celery_app.send_task(
            "mailprint.ingest_sent", args=(str(account_id), message_ids, deleted_ids)
        )

    def mailprint_backfill(self, account_id: uuid.UUID) -> None:
        celery_app.send_task("mailprint.backfill_page", args=(str(account_id),))

    def mailprint_build(self, account_id: uuid.UUID, reason: str) -> None:
        celery_app.send_task("mailprint.build_profile", args=(str(account_id), reason))


dispatch = CeleryDispatcher()


@celery_app.task(name="gmail.handle_notification")
def handle_notification(event_id: str, email_address: str) -> bool:
    return run(lambda ctx: jobs.handle_notification(ctx, dispatch, event_id, email_address))


@celery_app.task(
    name="gmail.sync_account",
    bind=True,
    max_retries=5,
    autoretry_for=RETRYABLE,
    retry_backoff=True,
    retry_backoff_max=600,
)
def sync_account(self: Task[Any, Any], account_id: str) -> int:
    return run(lambda ctx: jobs.sync_account(ctx, dispatch, uuid.UUID(account_id)))


@celery_app.task(name="gmail.poll", expires=10, ignore_result=True)
def poll() -> int:
    return run(lambda ctx: jobs.poll_all(ctx, dispatch))


@celery_app.task(name="gmail.reconcile_all")
def reconcile_all() -> None:
    run(lambda ctx: jobs.reconcile_all(ctx, dispatch))


@celery_app.task(name="gmail.renew_watches")
def renew_watches() -> int:
    return run(jobs.renew_watches)


@celery_app.task(
    name="pipeline.process_email",
    bind=True,
    max_retries=3,
    soft_time_limit=600,
    time_limit=660,
)
def process_email(self: Task[Any, Any], email_id: str) -> str | None:
    final = self.request.retries >= (self.max_retries or 0)
    try:
        result = run(
            lambda ctx: jobs.run_pipeline(ctx, dispatch, uuid.UUID(email_id), final_attempt=final)
        )
    except RETRYABLE as exc:
        if final:
            raise
        raise self.retry(exc=exc, countdown=30 * 2**self.request.retries) from exc
    return result.outcome if result else None


@celery_app.task(name="pipeline.send_scheduled_draft")
def send_scheduled_draft(draft_id: str) -> str:
    # Never retried: a send is at-most-once.
    return run(lambda ctx: jobs.send_scheduled(ctx, uuid.UUID(draft_id))).message


@celery_app.task(name="pipeline.send_due_drafts")
def send_due_drafts() -> int:
    """Safety net in case a delayed send task was lost (e.g. Redis restarted)."""
    due = run(jobs.due_drafts)
    for draft_id in due:
        send_scheduled_draft.delay(str(draft_id))
    return len(due)


@celery_app.task(
    name="knowledge.index_document",
    bind=True,
    max_retries=3,
    soft_time_limit=600,
    time_limit=660,
)
def index_document(self: Task[Any, Any], document_id: str) -> None:
    try:
        run(lambda ctx: jobs.index_document(ctx, uuid.UUID(document_id)))
    except EmbeddingError as exc:
        if self.request.retries >= (self.max_retries or 0):
            raise
        raise self.retry(exc=exc, countdown=60) from exc


@celery_app.task(name="maintenance.purge_old_data")
def purge_old_data() -> int:
    return run(jobs.purge_old_data)
