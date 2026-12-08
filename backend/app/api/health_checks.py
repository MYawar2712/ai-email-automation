"""Readiness probes for the services the API depends on."""

from dataclasses import dataclass

from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class CheckResult:
    ok: bool
    detail: str


async def check_database(session: AsyncSession) -> CheckResult:
    try:
        await session.execute(text("SELECT 1"))
        has_vector = await session.scalar(
            text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')")
        )
    except Exception as exc:
        return CheckResult(ok=False, detail=f"unreachable ({type(exc).__name__})")
    if not has_vector:
        return CheckResult(ok=False, detail="connected, but pgvector missing (run migrations)")
    return CheckResult(ok=True, detail="connected, pgvector installed")


async def check_redis(client: "Redis") -> CheckResult:
    try:
        await client.ping()
    except Exception as exc:
        return CheckResult(ok=False, detail=f"unreachable ({type(exc).__name__})")
    return CheckResult(ok=True, detail="connected")
