"""Test doubles. External providers are only mocked in tests."""

import hashlib
import math
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel

from app.ai.providers.base import ChatMessage, ModelRole, ModelT
from app.integrations.email.base import (
    Address,
    HistoryExpiredError,
    HistoryPage,
    MailboxProfile,
    MessageNotFoundError,
    MessagePage,
    NormalizedMessage,
    OutgoingReply,
)
from app.integrations.email.gmail.client import GmailApiError


class FakeLLM:
    """Returns canned responses per output schema and records every call."""

    def __init__(self, responses: dict[type[BaseModel], Any] | None = None) -> None:
        self.responses: dict[type[BaseModel], Any] = responses or {}
        self.calls: list[tuple[type[BaseModel], list[ChatMessage], ModelRole]] = []
        self.injection: float | None = 0.0

    def set(self, schema: type[BaseModel], value: Any) -> None:
        self.responses[schema] = value

    async def complete_json(
        self,
        messages: list[ChatMessage],
        schema: type[ModelT],
        *,
        role: ModelRole = ModelRole.REASONING,
        temperature: float = 0.2,
    ) -> ModelT:
        self.calls.append((schema, messages, role))
        value = self.responses[schema]
        if isinstance(value, Callable):  # type: ignore[arg-type]
            value = value(messages)
        if isinstance(value, BaseModel):
            return schema.model_validate(value.model_dump())
        return schema.model_validate(value)

    async def injection_score(self, text: str) -> float | None:
        return self.injection

    def prompts_for(self, schema: type[BaseModel]) -> list[str]:
        return ["\n".join(m.content for m in msgs) for s, msgs, _ in self.calls if s is schema]


# --- Mailbox -------------------------------------------------------------------------------


class FakeMailbox:
    """In-memory Gmail stand-in. One instance is shared by every provider handed out."""

    def __init__(self, address: str = "me@example.com") -> None:
        self.address = address
        self.messages: dict[str, NormalizedMessage] = {}
        self.history: list[str] = []
        self.history_id = 100
        self.drafts: dict[str, OutgoingReply] = {}
        self.sent: list[OutgoingReply] = []
        self.labels: list[tuple[str, str]] = []
        self.fail_send: Exception | None = None
        self.history_expired = False
        self.vanished: set[str] = set()
        self.watch_calls = 0
        self.deleted: list[tuple[int, str]] = []  # (history id at deletion, message id)
        self._next = 0

    def deliver(self, message: NormalizedMessage) -> None:
        self.messages[message.provider_message_id] = message
        self.history.append(message.provider_message_id)
        self.history_id += 1

    def vanish(self, message_id: str) -> None:
        """Like Gmail after a delete: still listed in history, but fetching it 404s."""
        self.vanished.add(message_id)

    def delete(self, message_id: str) -> None:
        self.messages.pop(message_id, None)
        self.history_id += 1
        self.deleted.append((self.history_id, message_id))

    def provider(self, _account_id: uuid.UUID | None = None) -> "FakeProvider":
        return FakeProvider(self)


class FakeProvider:
    def __init__(self, box: FakeMailbox) -> None:
        self.box = box

    async def get_profile(self) -> MailboxProfile:
        return MailboxProfile(self.box.address, str(self.box.history_id))

    async def fetch_message(self, message_id: str) -> NormalizedMessage:
        if message_id in self.box.vanished:
            raise MessageNotFoundError(message_id)
        return self.box.messages[message_id]

    async def fetch_thread(self, thread_id: str) -> list[NormalizedMessage]:
        return [m for m in self.box.messages.values() if m.provider_thread_id == thread_id]

    async def get_message_history(self, start_history_id: str, label: str = "INBOX") -> HistoryPage:
        if self.box.history_expired:
            raise HistoryExpiredError(start_history_id)
        start = int(start_history_id)
        deletions_since = sum(1 for at, _ in self.box.deleted if at > start)
        first = len(self.box.history) - (self.box.history_id - start - deletions_since)
        added = [
            mid
            for mid in self.box.history[max(first, 0) :]
            if mid in self.box.messages and label in self.box.messages[mid].label_ids
        ]
        deleted = [mid for at, mid in self.box.deleted if at > start] if label == "SENT" else []
        return HistoryPage(added, str(self.box.history_id), deleted)

    async def list_sent_ids(
        self, newer_than_days: int, page_token: str | None = None, page_size: int = 50
    ) -> MessagePage:
        sent = [
            mid
            for mid in reversed(self.box.history)
            if mid in self.box.messages and "SENT" in self.box.messages[mid].label_ids
        ]
        start = int(page_token or 0)
        page = sent[start : start + page_size]
        more = start + page_size < len(sent)
        return MessagePage(page, str(start + page_size) if more else None)

    async def draft_exists(self, draft_id: str) -> bool:
        return draft_id in self.box.drafts

    async def list_recent_inbox_ids(self, newer_than_days: int) -> list[str]:
        return list(self.box.history)

    async def create_draft(self, reply: OutgoingReply) -> str:
        self.box._next += 1
        draft_id = f"d{self.box._next}"
        self.box.drafts[draft_id] = reply
        return draft_id

    async def update_draft(self, draft_id: str, reply: OutgoingReply) -> str:
        if draft_id not in self.box.drafts:
            raise GmailApiError(404, "not found")
        self.box.drafts[draft_id] = reply
        return draft_id

    async def delete_draft(self, draft_id: str) -> None:
        self.box.drafts.pop(draft_id, None)

    async def send_draft(self, draft_id: str) -> str:
        if self.box.fail_send is not None:
            raise self.box.fail_send
        if draft_id not in self.box.drafts:
            raise GmailApiError(404, "not found")
        self.box.sent.append(self.box.drafts.pop(draft_id))
        return f"sent-{draft_id}"

    async def send_email(self, reply: OutgoingReply) -> str:
        self.box.sent.append(reply)
        return f"sent-{len(self.box.sent)}"

    async def apply_label(self, message_id: str, label_name: str) -> None:
        self.box.labels.append((message_id, label_name))

    async def register_webhook(self, topic: str) -> tuple[str, datetime]:
        self.box.watch_calls += 1
        return str(self.box.history_id), datetime.now(UTC) + timedelta(days=7)

    async def stop_webhook(self) -> None:
        return None

    async def aclose(self) -> None:
        return None


_counter = 0


def make_message(
    *,
    sender: str = "alice@customer.com",
    sender_name: str = "Alice",
    subject: str = "Pricing question",
    body: str = "Hi, how much does the Pro plan cost per month?",
    thread_id: str | None = None,
    labels: list[str] | None = None,
    headers: dict[str, str] | None = None,
    received_at: datetime | None = None,
) -> NormalizedMessage:
    global _counter
    _counter += 1
    mid = f"m{_counter}-{uuid.uuid4().hex[:6]}"
    return NormalizedMessage(
        provider_message_id=mid,
        provider_thread_id=thread_id or f"t-{mid}",
        rfc822_message_id=f"<{mid}@mail.example>",
        in_reply_to=None,
        references=None,
        sender=Address(sender_name, sender),
        reply_to=None,
        to=[Address("", "me@example.com")],
        cc=[],
        subject=subject,
        body_text=body,
        received_at=received_at or datetime.now(UTC),
        label_ids=labels if labels is not None else ["INBOX", "UNREAD"],
        headers=headers or {},
    )


# --- Embeddings ----------------------------------------------------------------------------


class FakeEmbedder:
    """Deterministic bag-of-words vectors: texts sharing words are close in cosine distance."""

    model = "fake-embed"

    def __init__(self, dims: int = 1024) -> None:
        self.dims = dims
        self.calls = 0

    def _vector(self, text: str) -> list[float]:
        vec = [0.0] * self.dims
        for word in re.findall(r"[a-z]{3,}", text.lower()):
            vec[int(hashlib.md5(word.encode()).hexdigest(), 16) % self.dims] += 1.0  # noqa: S324
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    async def embed(self, texts: list[str], task: str) -> list[list[float]]:
        self.calls += 1
        return [self._vector(t) for t in texts]


class RecordingQueue:
    """TaskQueue/Dispatcher stand-in that records what would have been enqueued."""

    def __init__(self) -> None:
        self.synced: list[uuid.UUID] = []
        self.processed: list[uuid.UUID] = []
        self.scheduled: list[tuple[uuid.UUID, datetime]] = []
        self.indexed: list[uuid.UUID] = []
        self.sent_ingests: list[tuple[uuid.UUID, list[str], list[str]]] = []
        self.backfills: list[uuid.UUID] = []
        self.builds: list[tuple[uuid.UUID, str]] = []

    def mailprint_ingest(
        self, account_id: uuid.UUID, message_ids: list[str], deleted_ids: list[str]
    ) -> None:
        self.sent_ingests.append((account_id, message_ids, deleted_ids))

    def mailprint_backfill(self, account_id: uuid.UUID) -> None:
        self.backfills.append(account_id)

    def mailprint_build(self, account_id: uuid.UUID, reason: str) -> None:
        self.builds.append((account_id, reason))

    def sync_account(self, account_id: uuid.UUID) -> None:
        self.synced.append(account_id)

    def process_email(self, email_id: uuid.UUID) -> None:
        self.processed.append(email_id)

    def send_draft_at(self, draft_id: uuid.UUID, eta: datetime) -> None:
        self.scheduled.append((draft_id, eta))

    def index_document(self, document_id: uuid.UUID) -> None:
        self.indexed.append(document_id)
