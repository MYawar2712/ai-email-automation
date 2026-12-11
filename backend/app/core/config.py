"""Application settings loaded from environment variables (and an optional .env file)."""

from functools import lru_cache
from typing import Any, Literal

from pydantic import Field, PostgresDsn, RedisDsn, SecretStr, field_validator, model_validator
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

    # --- LLM (Groq, OpenAI-compatible) -----------------------------------------------
    groq_api_key: SecretStr | None = None
    groq_base_url: str = "https://api.groq.com/openai/v1"
    # Strong model: instruction interpreter, reply generation, reply review.
    llm_model_reasoning: str = "openai/gpt-oss-120b"
    # Fast model: email classification.
    llm_model_fast: str = "openai/gpt-oss-20b"
    # Prompt-injection detector (returns a 0..1 score).
    llm_model_prompt_guard: str = "meta-llama/llama-prompt-guard-2-86m"
    llm_timeout_seconds: float = 60.0

    # --- Embeddings (Jina) -----------------------------------------------------------
    jina_api_key: SecretStr | None = None
    jina_base_url: str = "https://api.jina.ai/v1"
    embedding_model: str = "jina-embeddings-v3"
    embedding_dimensions: int = 1024

    # --- App URLs ----------------------------------------------------------------------
    # Where the browser reaches the app (used for OAuth redirects back to the UI).
    frontend_url: str = "http://localhost:3000"

    # --- Encryption at rest (OAuth tokens, email bodies) ---------------------------------
    # Fernet key. Generate with:
    #   python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"
    token_encryption_key: SecretStr | None = None

    # --- Google / Gmail --------------------------------------------------------------
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    # Must match an authorised redirect URI on the OAuth client. Goes through the Next.js proxy
    # so the session cookie is sent with the callback.
    google_redirect_uri: str = "http://localhost:3000/api/v1/integrations/gmail/callback"
    # projects/<project>/topics/<topic> — Gmail publishes mailbox changes here.
    google_pubsub_topic: str | None = None
    # projects/<project>/subscriptions/<subscription> — pulled by the `ingest` service.
    google_pubsub_subscription: str | None = None
    # Path (inside the container) to a service-account JSON key allowed to pull the subscription.
    google_service_account_file: str | None = None
    # Fallback/catch-up sync interval when push notifications are missed.
    gmail_reconcile_interval_seconds: int = 15 * 60
    # How often to check connected mailboxes for new mail (0 = off; rely on Pub/Sub push).
    gmail_poll_interval_seconds: int = 5

    # --- LangSmith (eval runs only; live mail is never traced) -------------------------
    langsmith_api_key: SecretStr | None = None
    langsmith_project: str = "email-automation-evals"

    # --- Email processing -------------------------------------------------------------
    email_body_retention_days: int = 90

    @property
    def gmail_configured(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)

    @field_validator(
        "sentry_dsn",
        "groq_api_key",
        "jina_api_key",
        "langsmith_api_key",
        "token_encryption_key",
        "google_client_id",
        "google_client_secret",
        "google_pubsub_topic",
        "google_pubsub_subscription",
        "google_service_account_file",
        mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value: Any) -> Any:
        # `KEY=` in .env means "not configured", not "configured with an empty value".
        return None if isinstance(value, str) and not value.strip() else value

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
