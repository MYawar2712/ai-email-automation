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
    include=["app.workers.tasks.system", "app.workers.tasks.email", "app.workers.tasks.mailprint"],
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
    # MailPrint's long jobs (reading years of sent mail, building profiles) get their own
    # queue and worker, so replies to new email are never stuck behind them.
    task_routes={"mailprint.*": {"queue": "learning"}},
    beat_schedule={
        **(
            {
                "gmail-poll": {
                    "task": "gmail.poll",
                    "schedule": float(settings.gmail_poll_interval_seconds),
                    # A poll that waited too long is pointless; the next one is seconds away.
                    "options": {"expires": float(settings.gmail_poll_interval_seconds) * 2},
                }
            }
            if settings.gmail_poll_interval_seconds > 0
            else {}
        ),
        "gmail-reconcile": {
            "task": "gmail.reconcile_all",
            "schedule": float(settings.gmail_reconcile_interval_seconds),
        },
        "gmail-renew-watches": {"task": "gmail.renew_watches", "schedule": 6 * 60 * 60.0},
        "send-due-drafts": {"task": "pipeline.send_due_drafts", "schedule": 60.0},
        "mailprint-feedback": {"task": "mailprint.process_feedback", "schedule": 15 * 60.0},
        "mailprint-rebuild": {"task": "mailprint.maybe_rebuild", "schedule": 60 * 60.0},
        "mailprint-discover": {
            "task": "mailprint.discover",
            "schedule": crontab(day_of_week=0, hour=4, minute=7),
        },
        "purge-old-data": {
            "task": "maintenance.purge_old_data",
            "schedule": crontab(hour=3, minute=17),
        },
    },
)
