"""FastAPI dependency providers. Shared resources live on app.state, created in the lifespan."""

from collections.abc import AsyncIterator

from fastapi import Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.session_factory() as session:
        yield session


def get_redis(request: Request) -> "Redis":
    client: Redis = request.app.state.redis
    return client
