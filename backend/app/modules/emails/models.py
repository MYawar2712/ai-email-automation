"""Ingested emails, threads, AI classifications, drafts, approvals, workflow runs, dedupe keys."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, OrganizationOwnedMixin, TimestampMixin, UUIDPrimaryKeyMixin


class EmailStatus:
    RECEIVED = "received"  # stored, waiting for the pipeline
    PROCESSING = "processing"
    SKIPPED = "skipped"  # filtered out before any AI call (newsletter, no-reply, ...)
    IGNORED = "ignored"  # classified; no reply needed
    DRAFTED = "drafted"  # draft saved in Gmail, nothing else pending
    AWAITING_APPROVAL = "awaiting_approval"
    SCHEDULED = "scheduled"  # auto-send queued (cancel window)
    SENT = "sent"
    ESCALATED = "escalated"
    FAILED = "failed"


class DraftStatus:
    PENDING_APPROVAL = "pending_approval"
    DRAFTED = "drafted"  # saved to Gmail drafts for the user to handle there
    SCHEDULED = "scheduled"  # auto-send after the cancel window
    SENDING = "sending"
    SENT = "sent"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    SUPERSEDED = "superseded"  # replaced by a regenerated draft
    FAILED = "failed"


class EmailThread(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "email_threads"
    __table_args__ = (UniqueConstraint("email_account_id", "provider_thread_id"),)

    email_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("email_accounts.id", ondelete="CASCADE"), index=True
    )
    provider_thread_id: Mapped[str] = mapped_column(String(100))
    subject: Mapped[str] = mapped_column(String(1000), default="")
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_auto_reply_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Email(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "emails"
    __table_args__ = (
        UniqueConstraint("email_account_id", "provider_message_id"),
        Index("ix_emails_org_received", "organization_id", "received_at"),
    )

    email_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("email_accounts.id", ondelete="CASCADE"), index=True
    )
    thread_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("email_threads.id", ondelete="CASCADE"), index=True
    )
    provider_message_id: Mapped[str] = mapped_column(String(100))
    rfc822_message_id: Mapped[str | None] = mapped_column(String(1000))
    in_reply_to: Mapped[str | None] = mapped_column(String(1000))
    references: Mapped[str | None] = mapped_column(Text)
    sender_name: Mapped[str] = mapped_column(String(320), default="")
    sender_email: Mapped[str] = mapped_column(String(320), index=True)
    reply_to_email: Mapped[str | None] = mapped_column(String(320))
    to_addresses: Mapped[list[dict[str, str]]] = mapped_column(JSONB, default=list)
    cc_addresses: Mapped[list[dict[str, str]]] = mapped_column(JSONB, default=list)
    subject: Mapped[str] = mapped_column(String(1000), default="")
    # Fernet-encrypted plain-text body; NULL once the retention period has passed.
    body_encrypted: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    label_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)
    attachments: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    headers: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(30), default=EmailStatus.RECEIVED, index=True)
    status_reason: Mapped[str | None] = mapped_column(String(500))
    category_key: Mapped[str | None] = mapped_column(String(50), index=True)


class EmailClassification(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "email_classifications"

    email_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("emails.id", ondelete="CASCADE"), unique=True
    )
    category_key: Mapped[str] = mapped_column(String(50))
    primary_intent: Mapped[str] = mapped_column(String(500))
    priority: Mapped[str] = mapped_column(String(10))
    sentiment: Mapped[str] = mapped_column(String(10))
    confidence: Mapped[float] = mapped_column(Float)
    requires_reply: Mapped[bool] = mapped_column(Boolean)
    is_spam: Mapped[bool] = mapped_column(Boolean)
    is_automated: Mapped[bool] = mapped_column(Boolean)
    needs_human: Mapped[bool] = mapped_column(Boolean)
    needs_human_reason: Mapped[str | None] = mapped_column(String(1000))
    language: Mapped[str] = mapped_column(String(50))
    injection_score: Mapped[float | None] = mapped_column(Float)
    model: Mapped[str] = mapped_column(String(100))
    raw: Mapped[dict[str, Any]] = mapped_column(JSONB)


class EmailDraft(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "email_drafts"

    email_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("emails.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(30), index=True)
    subject: Mapped[str] = mapped_column(String(1000))
    body_encrypted: Mapped[str] = mapped_column(Text)
    to_addresses: Mapped[list[dict[str, str]]] = mapped_column(JSONB)
    cc_addresses: Mapped[list[dict[str, str]]] = mapped_column(JSONB, default=list)
    provider_draft_id: Mapped[str | None] = mapped_column(String(100))
    provider_sent_message_id: Mapped[str | None] = mapped_column(String(100))
    # Idempotency key: a given draft can be sent at most once, even across retries.
    send_key: Mapped[str] = mapped_column(String(100), unique=True)
    decision: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    validation: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    missing_information: Mapped[list[str]] = mapped_column(JSONB, default=list)
    created_by: Mapped[str] = mapped_column(String(10), default="ai")  # ai | user
    edited: Mapped[bool] = mapped_column(Boolean, default=False)
    scheduled_send_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(500))


class RevisionAuthor:
    AI = "ai"
    AI_REGENERATED = "ai_regenerated"
    USER_APP = "user_app"  # edited in this app
    USER_GMAIL = "user_gmail"  # the text the owner finally sent from Gmail


class DraftRevision(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    """Every version of a draft, so the AI original survives edits (MailPrint learns from the
    difference between what the AI wrote and what the owner actually sent)."""

    __tablename__ = "email_draft_revisions"
    __table_args__ = (UniqueConstraint("draft_id", "revision"),)

    draft_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("email_drafts.id", ondelete="CASCADE"), index=True
    )
    revision: Mapped[int] = mapped_column(Integer)
    author: Mapped[str] = mapped_column(String(20))
    subject: Mapped[str] = mapped_column(String(1000))
    body_encrypted: Mapped[str] = mapped_column(Text)
    guidance: Mapped[str | None] = mapped_column(String(1000))


class Approval(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    """Who did what to a draft (approve/reject/edit/regenerate/cancel)."""

    __tablename__ = "approvals"

    draft_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("email_drafts.id", ondelete="CASCADE"), index=True
    )
    action: Mapped[str] = mapped_column(String(20))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    note: Mapped[str | None] = mapped_column(String(1000))


class WorkflowExecution(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "workflow_executions"

    email_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("emails.id", ondelete="CASCADE"), unique=True
    )
    status: Mapped[str] = mapped_column(String(20), index=True)  # queued|running|succeeded|failed
    current_step: Mapped[str | None] = mapped_column(String(50))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(1000))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)


class ProcessedEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Dedupe key for externally-triggered events (e.g. Pub/Sub message ids)."""

    __tablename__ = "processed_events"

    source: Mapped[str] = mapped_column(String(30))
    event_key: Mapped[str] = mapped_column(String(200))
    __table_args__ = (UniqueConstraint("source", "event_key"),)
