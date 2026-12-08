from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI
from httpx import AsyncClient

from app.api.dependencies import get_db_session, get_redis
from app.api.health_checks import check_database, check_redis


class FakeSession:
    def __init__(self, *, fail: bool = False, has_vector: bool = True) -> None:
        self.fail = fail
        self.has_vector = has_vector

    async def execute(self, _stmt: Any) -> None:
        if self.fail:
            raise ConnectionError("db down")

    async def scalar(self, _stmt: Any) -> bool:
        return self.has_vector


class FakeRedis:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail

    async def ping(self) -> bool:
        if self.fail:
            raise ConnectionError("redis down")
        return True


def override(app: FastAPI, session: FakeSession, redis: FakeRedis) -> None:
    async def _session() -> AsyncIterator[FakeSession]:
        yield session

    app.dependency_overrides[get_db_session] = _session
    app.dependency_overrides[get_redis] = lambda: redis


async def test_live(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/health/live")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


async def test_ready_when_all_dependencies_healthy(app: FastAPI, client: AsyncClient) -> None:
    override(app, FakeSession(), FakeRedis())
    resp = await client.get("/api/v1/health/ready")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["components"]["database"]["ok"] is True
    assert body["components"]["redis"]["ok"] is True


async def test_ready_returns_503_when_redis_down(app: FastAPI, client: AsyncClient) -> None:
    override(app, FakeSession(), FakeRedis(fail=True))
    resp = await client.get("/api/v1/health/ready")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["components"]["redis"]["ok"] is False


async def test_ready_degraded_when_pgvector_missing(app: FastAPI, client: AsyncClient) -> None:
    override(app, FakeSession(has_vector=False), FakeRedis())
    resp = await client.get("/api/v1/health/ready")
    assert resp.status_code == 503
    assert "pgvector" in resp.json()["components"]["database"]["detail"]


async def test_check_database_hides_error_details() -> None:
    result = await check_database(FakeSession(fail=True))  # type: ignore[arg-type]
    assert result.ok is False
    # Only the exception type is reported, never the message (may contain connection strings).
    assert result.detail == "unreachable (ConnectionError)"


async def test_check_redis_ok() -> None:
    result = await check_redis(FakeRedis())  # type: ignore[arg-type]
    assert result.ok is True
