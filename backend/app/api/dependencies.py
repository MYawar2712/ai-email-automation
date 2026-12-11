"""FastAPI dependency providers. Shared resources live on app.state, created in the lifespan."""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Protocol

from fastapi import Depends, Request
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.providers import LLMNotConfiguredError, LLMProvider, build_llm_provider
from app.core.config import Settings
from app.core.exceptions import AIUnavailableError, AuthenticationError, PermissionDeniedError
from app.core.rate_limit import RateLimiter
from app.core.security import InvalidTokenError, decode_access_token
from app.modules.emails.outbound import ProviderFor
from app.modules.knowledge_base.embeddings import EmbeddingProvider, build_embedding_provider
from app.modules.organizations.models import Organization, OrganizationMember, OrganizationRole
from app.modules.users.models import User

ACCESS_COOKIE = "access_token"
REFRESH_COOKIE = "refresh_token"
SESSION_HINT_COOKIE = "has_session"


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.session_factory() as session:
        yield session


def get_redis(request: Request) -> Redis:
    client: Redis = request.app.state.redis
    return client


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_rate_limiter(redis: Annotated[Redis, Depends(get_redis)]) -> RateLimiter:
    return RateLimiter(redis)


DbSession = Annotated[AsyncSession, Depends(get_db_session)]
AppSettings = Annotated[Settings, Depends(get_settings_dep)]


@dataclass(frozen=True)
class CurrentContext:
    """The authenticated user and the organization this request acts on behalf of."""

    user: User
    organization: Organization
    role: OrganizationRole

    @property
    def organization_id(self) -> uuid.UUID:
        return self.organization.id


async def get_current_context(
    request: Request, session: DbSession, settings: AppSettings
) -> CurrentContext:
    token = request.cookies.get(ACCESS_COOKIE)
    if not token:
        raise AuthenticationError("Not signed in.")
    try:
        claims = decode_access_token(settings, token)
    except InvalidTokenError as exc:
        raise AuthenticationError("Not signed in.", code="invalid_token") from exc

    # Membership is re-checked on every request, so removing a member takes effect immediately.
    row = (
        await session.execute(
            select(User, Organization, OrganizationMember.role)
            .join(OrganizationMember, OrganizationMember.user_id == User.id)
            .join(Organization, Organization.id == OrganizationMember.organization_id)
            .where(
                User.id == claims.user_id,
                Organization.id == claims.organization_id,
                User.is_active.is_(True),
            )
        )
    ).one_or_none()
    if row is None:
        raise AuthenticationError("Not signed in.", code="invalid_token")
    user, organization, role = row
    return CurrentContext(user=user, organization=organization, role=role)


Context = Annotated[CurrentContext, Depends(get_current_context)]


def require_roles(
    *roles: OrganizationRole,
) -> Callable[[CurrentContext], Awaitable[CurrentContext]]:
    allowed = frozenset(roles)

    async def _check(ctx: Context) -> CurrentContext:
        if ctx.role not in allowed:
            raise PermissionDeniedError("You don't have permission to do this.")
        return ctx

    return _check


def get_llm(request: Request) -> LLMProvider:
    """Lazily build the LLM provider once per process; 503 if no key is configured."""
    llm: LLMProvider | None = getattr(request.app.state, "llm", None)
    if llm is None:
        settings: Settings = request.app.state.settings
        try:
            llm = build_llm_provider(settings)
        except LLMNotConfiguredError as exc:
            raise AIUnavailableError(
                "The AI provider is not configured. Add GROQ_API_KEY to backend/.env."
            ) from exc
        request.app.state.llm = llm
    return llm


class TaskQueue(Protocol):
    """Enqueues background work. Celery in production; a recorder in tests."""

    def sync_account(self, account_id: uuid.UUID) -> None: ...

    def process_email(self, email_id: uuid.UUID) -> None: ...

    def send_draft_at(self, draft_id: uuid.UUID, eta: datetime) -> None: ...

    def index_document(self, document_id: uuid.UUID) -> None: ...

    def mailprint_backfill(self, account_id: uuid.UUID) -> None: ...

    def mailprint_build(self, account_id: uuid.UUID, reason: str) -> None: ...


def get_task_queue(request: Request) -> TaskQueue:
    queue: TaskQueue | None = getattr(request.app.state, "task_queue", None)
    if queue is None:
        from app.workers.tasks.email import dispatch  # imported lazily: pulls in Celery

        queue = dispatch
        request.app.state.task_queue = queue
    return queue


Tasks = Annotated[TaskQueue, Depends(get_task_queue)]
LLM = Annotated[LLMProvider, Depends(get_llm)]


def get_provider_for(request: Request) -> ProviderFor:
    """Factory for authenticated mailbox clients (overridden with fakes in tests)."""
    factory: ProviderFor | None = getattr(request.app.state, "provider_for", None)
    if factory is not None:
        return factory
    from app.modules.email_accounts.service import provider_for_account

    settings: Settings = request.app.state.settings
    session_factory = request.app.state.session_factory
    return lambda account_id: provider_for_account(session_factory, settings, account_id)


def get_embedder(request: Request) -> EmbeddingProvider | None:
    embedder: EmbeddingProvider | None = getattr(request.app.state, "embedder", None)
    if embedder is None:
        settings: Settings = request.app.state.settings
        if settings.jina_api_key is None:
            return None
        embedder = build_embedding_provider(settings)
        request.app.state.embedder = embedder
    return embedder


Providers = Annotated[ProviderFor, Depends(get_provider_for)]
Embedder = Annotated[EmbeddingProvider | None, Depends(get_embedder)]
