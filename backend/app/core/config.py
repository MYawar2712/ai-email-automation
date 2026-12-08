"""Application settings loaded from environment variables (and an optional .env file)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, PostgresDsn, RedisDsn, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "AI Email Automation"
    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    api_prefix: str = "/api/v1"

    database_url: PostgresDsn = Field(
        default=PostgresDsn("postgresql+psycopg://app:app@127.0.0.1:5432/email_automation")
    )
    redis_url: RedisDsn = Field(default=RedisDsn("redis://127.0.0.1:6379/0"))

    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    sentry_dsn: SecretStr | None = None

    # --- Auth -------------------------------------------------------------------------
    # Required. Generate with: python -c "import secrets;print(secrets.token_urlsafe(64))"
    jwt_secret_key: SecretStr = SecretStr("")
    jwt_algorithm: str = "HS256"
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 30
    # Reusing a rotated refresh token within this window is treated as a benign race
    # (two tabs refreshing at once) instead of token theft.
    refresh_reuse_grace_seconds: int = 10
    # v0 is single-user: signup is open only until the first account exists,
    # unless explicitly re-opened here.
    allow_registration: bool = False
    # Secure cookies require HTTPS; off for local http://localhost development.
    cookie_secure: bool = False

    # Login rate limiting per email address, fixed window. (Per-IP limiting needs trusted
    # proxy headers, deferred until deployment behind a known reverse proxy.)
    login_rate_limit_attempts: int = 10
    login_rate_limit_window_seconds: int = 15 * 60

    @model_validator(mode="after")
    def _require_strong_secret(self) -> "Settings":
        if len(self.jwt_secret_key.get_secret_value()) < 32:
            raise ValueError("JWT_SECRET_KEY must be set and at least 32 characters long")
        if self.is_production and not self.cookie_secure:
            raise ValueError("COOKIE_SECURE must be true in production")
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
