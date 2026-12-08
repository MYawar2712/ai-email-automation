import asyncio
import os
import sys
from collections.abc import AsyncIterator, Callable, Iterator, Mapping
from typing import Any

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.database.session import create_engine, create_session_factory
from app.main import create_app

TEST_DB_NAME = "email_automation_test"
TEST_JWT_SECRET = "test-secret-" + "x" * 40


def pytest_asyncio_loop_factories(config: Any, item: Any) -> Mapping[str, Callable[[], Any]]:
    # psycopg's async driver cannot run on Windows' default Proactor event loop.
    if sys.platform == "win32":
        return {"selector": asyncio.SelectorEventLoop}
    return {"default": asyncio.new_event_loop}


def _base_settings(**overrides: Any) -> Settings:
    dev = Settings(jwt_secret_key=TEST_JWT_SECRET)  # reads DATABASE_URL/REDIS_URL from env/.env
    db_url = str(dev.database_url).rsplit("/", 1)[0] + f"/{TEST_DB_NAME}"
    redis_url = str(dev.redis_url).rsplit("/", 1)[0] + "/15"
    values: dict[str, Any] = {
        "app_env": "test",
        "sentry_dsn": None,
        "database_url": db_url,
        "redis_url": redis_url,
        "jwt_secret_key": TEST_JWT_SECRET,
        "allow_registration": False,
        "login_rate_limit_attempts": 3,
    }
    values.update(overrides)
    return Settings(**values)


@pytest.fixture
def test_settings() -> Settings:
    return _base_settings()


@pytest.fixture
def app(test_settings: Settings) -> FastAPI:
    return create_app(test_settings)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    # ASGITransport does not run the lifespan, so no real Postgres/Redis is touched.
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver.local") as c:
        yield c


# --- Integration fixtures (real Postgres + Redis from docker compose) ----------------------


def _plain_dsn(sqlalchemy_url: str) -> str:
    return sqlalchemy_url.replace("postgresql+psycopg://", "postgresql://")


@pytest.fixture(scope="session")
def migrated_test_database() -> Iterator[str]:
    settings = _base_settings()
    test_url = str(settings.database_url)
    admin_dsn = _plain_dsn(test_url).rsplit("/", 1)[0] + "/postgres"
    try:
        with psycopg.connect(admin_dsn, autocommit=True, connect_timeout=3) as conn:
            exists = conn.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s", (TEST_DB_NAME,)
            ).fetchone()
            if not exists:
                conn.execute(f'CREATE DATABASE "{TEST_DB_NAME}"')
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres not reachable ({type(exc).__name__}); run `docker compose up -d db`")

    # Run the real migrations so they're tested too.
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = test_url
    os.environ.setdefault("JWT_SECRET_KEY", TEST_JWT_SECRET)
    get_settings.cache_clear()
    try:
        cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
        command.upgrade(cfg, "head")
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous
        get_settings.cache_clear()
    yield test_url


@pytest.fixture
async def db_app(migrated_test_database: str, test_settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(test_settings)
    engine = create_engine(test_settings)
    redis = Redis.from_url(str(test_settings.redis_url))
    try:
        await redis.ping()
    except Exception as exc:
        pytest.skip(f"Redis not reachable ({type(exc).__name__}); run `docker compose up -d redis`")
    async with engine.begin() as conn:
        await conn.exec_driver_sql(
            "TRUNCATE refresh_tokens, organization_members, organizations, users CASCADE"
        )
    await redis.flushdb()
    app.state.session_factory = create_session_factory(engine)
    app.state.redis = redis
    yield app
    await redis.aclose()
    await engine.dispose()


@pytest.fixture
async def api(db_app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=db_app), base_url="http://testserver.local"
    ) as c:
        yield c


@pytest.fixture
def db_session_factory(db_app: FastAPI) -> async_sessionmaker[AsyncSession]:
    factory: async_sessionmaker[AsyncSession] = db_app.state.session_factory
    return factory
