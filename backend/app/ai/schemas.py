"""Structured LLM outputs used by the email pipeline. All are validated with Pydantic."""

import enum
from dataclasses import dataclass, field

from pydantic import BaseModel, Field, field_validator


class Priority(enum.StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class Sentiment(enum.StrEnum):
    POSITIVE = "positive"
    NEUTRAL = "neutral"
    NEGATIVE = "negative"


@dataclass(frozen=True)
class ThreadMessage:
    sender: str
    text: str
    from_us: bool


@dataclass(frozen=True)
class EmailForAI:
    """Provider-independent view of an email, as seen by the AI. All fields are untrusted."""

    sender_name: str
    sender_email: str
    subject: str
    body: str
    thread: list[ThreadMessage] = field(default_factory=list)


@dataclass(frozen=True)
class StyleGuidance:
    """Personal writing style for one reply (from MailPrint): profile lines for the system
    prompt, the owner's own past replies as voice examples, and fixes for a second attempt."""

    lines: list[str] = field(default_factory=list)
    examples: list[str] = field(default_factory=list)
    fixes: list[str] = field(default_factory=list)


class Classification(BaseModel):
    primary_intent: str = Field(description="What the sender wants, in a few words.")
    category_key: str = Field(description="One of the provided category keys.")
    priority: Priority
    sentiment: Sentiment
    customer_intent: str = Field(description="e.g. 'buy', 'get help', 'complain', 'sell to us'.")
    requires_reply: bool
    is_spam: bool
    is_automated: bool = Field(description="Sent by a system (notifications, receipts, etc.).")
    needs_human: bool = Field(description="True if a person should handle this personally.")
    needs_human_reason: str | None
    language: str = Field(description="Language the email is written in, e.g. 'English'.")
    confidence: float = Field(description="0..1 confidence in category_key.")

    @field_validator("confidence")
    @classmethod
    def _clamp(cls, v: float) -> float:
        return min(max(v, 0.0), 1.0)


class GeneratedReply(BaseModel):
    subject: str
    body: str = Field(description="Full reply body: greeting, content and sign-off. No signature.")
    language: str
    missing_information: list[str] = Field(
        description="Facts needed for a complete answer that were not in the provided context."
    )
    claims: list[str] = Field(
        description="Factual statements about the company made in the reply, each one sentence."
    )
    confidence: float

    @field_validator("confidence")
    @classmethod
    def _clamp(cls, v: float) -> float:
        return min(max(v, 0.0), 1.0)
