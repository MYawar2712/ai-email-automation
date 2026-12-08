"""FastAPI dependency providers. Shared resources live on app.state, created in the lifespan."""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AuthenticationError, PermissionDeniedError
from app.core.rate_limit import RateLimiter
from app.core.security import InvalidTokenError, decode_access_token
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
