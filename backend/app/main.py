"""FastAPI application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from app.api.routes import (
    ai_config,
    auth,
    automation,
    emails,
    health,
    integrations,
    knowledge,
    mailprint,
    organizations,
)
from app.core.config import Settings, get_settings
from app.core.csrf import make_csrf_middleware
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.core.observability import configure_sentry
from app.database.session import create_engine, create_session_factory


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)
    configure_sentry(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        app.state.session_factory = create_session_factory(engine)
        app.state.redis = Redis.from_url(str(settings.redis_url))
        try:
            yield
        finally:
            await app.state.redis.aclose()
            await engine.dispose()
            for name in ("llm", "embedder"):
                client = getattr(app.state, name, None)
                if client is not None and hasattr(client, "aclose"):
                    await client.aclose()

    app = FastAPI(
        title=settings.app_name,
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
    )
    app.state.settings = settings
    register_exception_handlers(app)
    app.middleware("http")(make_csrf_middleware(settings.cors_origins))
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    for router in (
        health.router,
        auth.router,
        organizations.router,
        ai_config.router,
        integrations.router,
        emails.router,
        automation.router,
        knowledge.router,
        mailprint.router,
    ):
        app.include_router(router, prefix=settings.api_prefix)
    return app


app = create_app()
