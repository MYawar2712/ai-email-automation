"""Celery tasks for MailPrint. They run on the `learning` queue so long backfills and
profile builds never delay replies to incoming email."""

import uuid
from typing import Any

from celery import Task

from app.workers import mailprint_jobs
from app.workers.celery_app import celery_app
from app.workers.runtime import run
from app.workflows.email_pipeline import TRANSIENT_ERRORS


class MailPrintCeleryDispatcher:
    def mailprint_backfill(self, account_id: uuid.UUID) -> None:
        backfill_page.delay(str(account_id))

    def mailprint_build(self, account_id: uuid.UUID, reason: str) -> None:
        build_profile.delay(str(account_id), reason)


dispatch = MailPrintCeleryDispatcher()


@celery_app.task(
    name="mailprint.backfill_page",
    bind=True,
    max_retries=8,
    soft_time_limit=600,
    time_limit=660,
)
def backfill_page(self: Task[Any, Any], account_id: str) -> dict[str, Any]:
    try:
        return run(lambda ctx: mailprint_jobs.backfill_page(ctx, dispatch, uuid.UUID(account_id)))
    except TRANSIENT_ERRORS as exc:
        # Resumable: the stored page token means a retry continues where it stopped.
        raise self.retry(exc=exc, countdown=60 * 2**self.request.retries) from exc


@celery_app.task(
    name="mailprint.ingest_sent",
    bind=True,
    max_retries=5,
    soft_time_limit=600,
    time_limit=660,
)
def ingest_sent(
    self: Task[Any, Any], account_id: str, message_ids: list[str], deleted_ids: list[str]
) -> int:
    try:
        return run(
            lambda ctx: mailprint_jobs.ingest_new_sent(
                ctx, uuid.UUID(account_id), message_ids, deleted_ids
            )
        )
    except TRANSIENT_ERRORS as exc:
        raise self.retry(exc=exc, countdown=60 * 2**self.request.retries) from exc


@celery_app.task(
    name="mailprint.build_profile",
    bind=True,
    max_retries=2,
    soft_time_limit=1500,
    time_limit=1560,
)
def build_profile(self: Task[Any, Any], account_id: str, reason: str = "rebuild") -> Any:
    try:
        return run(lambda ctx: mailprint_jobs.build(ctx, uuid.UUID(account_id), reason))
    except TRANSIENT_ERRORS as exc:
        raise self.retry(exc=exc, countdown=300) from exc


@celery_app.task(name="mailprint.process_feedback", soft_time_limit=900, time_limit=960)
def process_feedback() -> dict[str, int]:
    return run(mailprint_jobs.process_feedback)


@celery_app.task(name="mailprint.maybe_rebuild")
def maybe_rebuild() -> int:
    return run(lambda ctx: mailprint_jobs.maybe_rebuild(ctx, dispatch))


@celery_app.task(name="mailprint.discover", soft_time_limit=900, time_limit=960)
def discover() -> int:
    return run(mailprint_jobs.discover_all)
