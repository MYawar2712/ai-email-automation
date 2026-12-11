"""Async runtime for Celery tasks: each task run gets its own engine, Redis and API clients."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

# Register every ORM model so foreign keys (e.g. email_accounts -> users) resolve in workers,
# which don't import the API routers that otherwise pull these modules in.
import app.database.models  # noqa: F401
from app.ai.providers import LLMProvider, build_llm_provider
from app.core.config import Settings, get_settings
from app.database.session import create_engine, create_session_factory
from app.integrations.email.base import EmailProvider
from app.modules.email_accounts.service import provider_for_account
from app.modules.knowledge_base.embeddings import EmbeddingProvider, build_embedding_provider


@dataclass
class WorkerContext:
    settings: Settings
    session_factory: async_sessionmaker[AsyncSession]
    redis: Redis
    _clients: dict[str, Any] = field(default_factory=dict)

    @property
    def llm(self) -> LLMProvider:
        if "llm" not in self._clients:
            self._clients["llm"] = build_llm_provider(self.settings)
        client: LLMProvider = self._clients["llm"]
        return client

    @property
    def embedder(self) -> EmbeddingProvider | None:
        """None when no embedding key is configured (retrieval is then skipped)."""
        if self.settings.jina_api_key is None:
            return None
        if "embedder" not in self._clients:
            self._clients["embedder"] = build_embedding_provider(self.settings)
        client: EmbeddingProvider = self._clients["embedder"]
        return client

    def provider_for(self, account_id: uuid.UUID) -> EmailProvider:
        return provider_for_account(self.session_factory, self.settings, account_id)

    async def aclose(self) -> None:
        for client in self._clients.values():
            if hasattr(client, "aclose"):
                await client.aclose()


@asynccontextmanager
async def worker_context(settings: Settings | None = None) -> AsyncIterator[WorkerContext]:
    settings = settings or get_settings()
    engine = create_engine(settings)
    redis = Redis.from_url(str(settings.redis_url))
    ctx = WorkerContext(settings, create_session_factory(engine), redis)
    try:
        yield ctx
    finally:
        await ctx.aclose()
        await redis.aclose()
        await engine.dispose()


def run[T](fn: Callable[[WorkerContext], Awaitable[T]]) -> T:
    """Run an async job inside a fresh worker context (Celery tasks are synchronous)."""

    async def _main() -> T:
        async with worker_context() as ctx:
            return await fn(ctx)

    return asyncio.run(_main())
