"""Liveness and readiness endpoints."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_db_session, get_redis
from app.api.health_checks import check_database, check_redis

router = APIRouter(prefix="/health", tags=["health"])


class ComponentStatus(BaseModel):
    ok: bool
    detail: str


class ReadinessResponse(BaseModel):
    status: Literal["ok", "degraded"]
    components: dict[str, ComponentStatus]


@router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready", response_model=ReadinessResponse)
async def ready(
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    redis: Annotated["Redis", Depends(get_redis)],
) -> ReadinessResponse:
    db = await check_database(session)
    cache = await check_redis(redis)
    components = {
        "database": ComponentStatus(ok=db.ok, detail=db.detail),
        "redis": ComponentStatus(ok=cache.ok, detail=cache.detail),
    }
    all_ok = all(c.ok for c in components.values())
    if not all_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(status="ok" if all_ok else "degraded", components=components)
