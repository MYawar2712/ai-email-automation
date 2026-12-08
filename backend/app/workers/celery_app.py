"""Celery application: background jobs and scheduled jobs (beat)."""

from celery import Celery
from celery.schedules import crontab

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.observability import configure_sentry

settings = get_settings()
configure_logging(settings)
configure_sentry(settings)

celery_app = Celery(
    "email_automation",
    broker=str(settings.redis_url),
    backend=str(settings.redis_url),
    include=["app.workers.tasks.system", "app.workers.tasks.email"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    # Reliability: ack only after the task finishes; re-queue if the worker dies mid-task.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_soft_time_limit=120,
    task_time_limit=180,
    result_expires=60 * 60 * 24,
    broker_connection_retry_on_startup=True,
    worker_hijack_root_logger=False,
    # Delayed sends use ETA; keep them invisible long enough not to be redelivered early.
    broker_transport_options={"visibility_timeout": 60 * 60 * 2},
    beat_schedule={
        "gmail-reconcile": {
            "task": "gmail.reconcile_all",
            "schedule": float(settings.gmail_reconcile_interval_seconds),
        },
        "gmail-renew-watches": {"task": "gmail.renew_watches", "schedule": 6 * 60 * 60.0},
        "send-due-drafts": {"task": "pipeline.send_due_drafts", "schedule": 60.0},
        "purge-old-data": {
            "task": "maintenance.purge_old_data",
            "schedule": crontab(hour=3, minute=17),
        },
    },
)
