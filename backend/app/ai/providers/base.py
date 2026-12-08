"""Provider-independent LLM interface. Application code depends only on this module."""

import enum
from dataclasses import dataclass
from typing import Protocol, TypeVar

from pydantic import BaseModel

ModelT = TypeVar("ModelT", bound=BaseModel)


class ModelRole(enum.StrEnum):
    """Which class of model a call needs; providers map roles to concrete model ids."""

    REASONING = "reasoning"
    FAST = "fast"


@dataclass(frozen=True)
class ChatMessage:
    role: str  # "system" | "user" | "assistant"
    content: str


class LLMError(Exception):
    """The LLM call failed or returned output that could not be validated."""


class LLMNotConfiguredError(LLMError):
    pass


class LLMProvider(Protocol):
    async def complete_json(
        self,
        messages: list[ChatMessage],
        schema: type[ModelT],
        *,
        role: ModelRole = ModelRole.REASONING,
        temperature: float = 0.2,
    ) -> ModelT:
        """Return the model's answer parsed and validated as `schema`."""
        ...

    async def injection_score(self, text: str) -> float | None:
        """Probability (0..1) that `text` contains a prompt-injection attempt, if supported."""
        ...
