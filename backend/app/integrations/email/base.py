"""Provider-independent email integration interface and normalized message model.

Gmail is the first implementation; Outlook/Microsoft Graph can be added behind the same
interface without touching the processing pipeline.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class Address:
    name: str
    email: str

    def formatted(self) -> str:
        return f"{self.name} <{self.email}>" if self.name else self.email


@dataclass(frozen=True)
class AttachmentMeta:
    filename: str
    mime_type: str
    size: int


@dataclass(frozen=True)
class NormalizedMessage:
    provider_message_id: str
    provider_thread_id: str
    rfc822_message_id: str | None
    in_reply_to: str | None
    references: str | None
    sender: Address
    reply_to: Address | None
    to: list[Address]
    cc: list[Address]
    subject: str
    body_text: str
    received_at: datetime
    label_ids: list[str]
    attachments: list[AttachmentMeta] = field(default_factory=list)
    # Selected raw headers used by the deterministic pre-filter (lower-cased names).
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class OutgoingReply:
    """A reply in an existing thread. Threading headers are always set from the original."""

    from_address: Address
    to: list[Address]
    cc: list[Address]
    subject: str
    body_text: str
    provider_thread_id: str
    in_reply_to: str | None
    references: str | None


@dataclass(frozen=True)
class MailboxProfile:
    email_address: str
    history_id: str


@dataclass(frozen=True)
class HistoryPage:
    message_ids: list[str]
    history_id: str
    deleted_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class MessagePage:
    message_ids: list[str]
    next_page_token: str | None


class HistoryExpiredError(Exception):
    """The stored sync cursor is too old; a full reconciliation is required."""


class MessageNotFoundError(Exception):
    """The message no longer exists (e.g. deleted after it showed up in history)."""


class ReauthorizationRequiredError(Exception):
    """The user revoked access or the refresh token expired; they must reconnect."""


class EmailProvider(Protocol):
    async def get_profile(self) -> MailboxProfile: ...

    async def fetch_message(self, message_id: str) -> NormalizedMessage: ...

    async def fetch_thread(self, thread_id: str) -> list[NormalizedMessage]: ...

    async def get_message_history(
        self, start_history_id: str, label: str = "INBOX"
    ) -> HistoryPage: ...

    async def list_recent_inbox_ids(self, newer_than_days: int) -> list[str]: ...

    async def list_sent_ids(
        self, newer_than_days: int, page_token: str | None = None, page_size: int = 50
    ) -> MessagePage: ...

    async def draft_exists(self, draft_id: str) -> bool: ...

    async def create_draft(self, reply: OutgoingReply) -> str: ...

    async def update_draft(self, draft_id: str, reply: OutgoingReply) -> str: ...

    async def delete_draft(self, draft_id: str) -> None: ...

    async def send_draft(self, draft_id: str) -> str: ...

    async def send_email(self, reply: OutgoingReply) -> str: ...

    async def apply_label(self, message_id: str, label_name: str) -> None: ...

    async def register_webhook(self, topic: str) -> tuple[str, datetime]:
        """Start push notifications; returns (history_id, expiration)."""
        ...

    async def stop_webhook(self) -> None: ...

    async def aclose(self) -> None: ...
