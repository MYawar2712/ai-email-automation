import pytest

from app.core.config import Settings
from app.workers.celery_app import celery_app
from app.workers.tasks.system import ping


def test_settings_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@db:5432/x")
    monkeypatch.setenv("REDIS_URL", "redis://cache:6379/1")
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("COOKIE_SECURE", "true")
    monkeypatch.setenv("JWT_SECRET_KEY", "x" * 40)
    settings = Settings(_env_file=None)
    assert str(settings.database_url) == "postgresql+psycopg://u:p@db:5432/x"
    assert str(settings.redis_url) == "redis://cache:6379/1"
    assert settings.is_production is True


def test_invalid_environment_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "staging-typo")
    with pytest.raises(ValueError):
        Settings(_env_file=None)


def test_celery_reliability_settings() -> None:
    assert celery_app.conf.task_acks_late is True
    assert celery_app.conf.task_reject_on_worker_lost is True
    assert celery_app.conf.task_serializer == "json"


def test_ping_task_runs_locally() -> None:
    assert ping.apply().get() == "pong"
