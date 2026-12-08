"""Error monitoring. Sentry is only enabled when SENTRY_DSN is set."""

import sentry_sdk

from app.core.config import Settings


def configure_sentry(settings: Settings) -> None:
    if settings.sentry_dsn is None:
        return
    sentry_sdk.init(
        dsn=settings.sentry_dsn.get_secret_value(),
        environment=settings.app_env,
        # Email content, addresses and tokens must never reach Sentry: collect no user data,
        # request bodies, query data, task arguments or local variables.
        data_collection={
            "user_info": False,
            "http_bodies": [],
            "database_query_data": False,
            "queues": False,
            "stack_frame_variables": False,
        },
        traces_sample_rate=0.0,
    )
