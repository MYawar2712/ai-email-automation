from app.ai.providers.base import (
    ChatMessage,
    LLMError,
    LLMNotConfiguredError,
    LLMProvider,
    ModelRole,
)
from app.core.config import Settings


def build_llm_provider(settings: Settings) -> LLMProvider:
    """The single place that decides which LLM vendor is used."""
    if settings.groq_api_key is None:
        raise LLMNotConfiguredError("GROQ_API_KEY is not configured in backend/.env")
    from app.ai.providers.groq import GroqProvider

    return GroqProvider(settings)


__all__ = [
    "ChatMessage",
    "LLMError",
    "LLMNotConfiguredError",
    "LLMProvider",
    "ModelRole",
    "build_llm_provider",
]
