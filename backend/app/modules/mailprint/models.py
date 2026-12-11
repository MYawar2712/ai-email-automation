"""MailPrint storage: settings, the owner's cleaned sent mail, style examples, contacts,
writing profiles (versioned), feedback from draft edits, and learned suggestions."""

import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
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
from app.modules.knowledge_base.models import EMBEDDING_DIMENSIONS

BASE_CONTEXT = "base"
ANY_LANGUAGE = "und"


class MailPrintStatus:
    OFF = "off"
    SCANNING = "scanning"  # importing sent mail
    BUILDING = "building"  # writing the profile
    READY = "ready"
    NEEDS_CALIBRATION = "needs_calibration"  # too little sent mail; quiz recommended
    FAILED = "failed"


class SentSource:
    USER_WRITTEN = "user_written"
    AI_UNEDITED = "ai_unedited"
    AI_EDITED_IN_APP = "ai_edited_in_app"
    AI_EDITED_IN_GMAIL = "ai_edited_in_gmail"
    AI_REWRITTEN = "ai_rewritten"  # the owner ignored our draft and wrote their own reply
    PASTED = "pasted"  # sample pasted during calibration

    # Sources that show how the owner writes (unedited AI text would teach MailPrint itself).
    LEARNABLE = (USER_WRITTEN, AI_EDITED_IN_APP, AI_EDITED_IN_GMAIL, AI_REWRITTEN, PASTED)


class Outcome:
    SENT_UNEDITED = "sent_unedited"
    SENT_EDITED = "sent_edited"
    REWRITTEN = "rewritten"
    REJECTED = "rejected"
    REGENERATED = "regenerated"


class SuggestionKind:
    STYLE = "style"  # a change to the writing profile
    FACT = "fact"  # a business fact to add to AI settings (never applied automatically)
    CONTACT = "contact"  # a relationship for a contact


class SuggestionStatus:
    PENDING = "pending"
    APPLIED = "applied"
    AUTO_APPLIED = "auto_applied"
    DISMISSED = "dismissed"
    REVERTED = "reverted"


class MailPrintSettings(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "mailprint_settings"

    email_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("email_accounts.id", ondelete="CASCADE"), unique=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(30), default=MailPrintStatus.OFF)
    status_detail: Mapped[str | None] = mapped_column(String(500))
    lookback_days: Mapped[int] = mapped_column(Integer, default=365)
    max_backfill: Mapped[int] = mapped_column(Integer, default=3000)
    excluded_domains: Mapped[list[str]] = mapped_column(JSONB, default=list)
    excluded_contacts: Mapped[list[str]] = mapped_column(JSONB, default=list)
    excluded_keywords: Mapped[list[str]] = mapped_column(JSONB, default=list)
    auto_apply_mode: Mapped[str] = mapped_column(String(20), default="low_risk")  # off|low_risk
    example_redaction: Mapped[str] = mapped_column(String(20), default="cross_recipient")
    # Detected email signature (removed from every analysed email).
    signature_encrypted: Mapped[str | None] = mapped_column(Text)
    new_evidence: Mapped[int] = mapped_column(Integer, default=0)
    last_built_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_discovery_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BackfillJob(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "mailprint_backfill_jobs"

    email_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("email_accounts.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued|running|done|failed
    page_token: Mapped[str | None] = mapped_column(String(200))
    processed: Mapped[int] = mapped_column(Integer, default=0)
    stored: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    estimate: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(String(500))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Contact(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "mailprint_contacts"
    __table_args__ = (UniqueConstraint("email_account_id", "email"),)

    email_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("email_accounts.id", ondelete="CASCADE"), index=True
    )
    email: Mapped[str] = mapped_column(String(320))
    display_name: Mapped[str] = mapped_column(String(320), default="")
    domain: Mapped[str] = mapped_column(String(255), default="")
    # colleague | client | customer | vendor | personal | unknown
    relationship: Mapped[str] = mapped_column(String(20), default="unknown")
    relationship_source: Mapped[str] = mapped_column(String(10), default="inferred")
    relationship_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    sent_count: Mapped[int] = mapped_column(Integer, default=0)
    received_count: Mapped[int] = mapped_column(Integer, default=0)
    first_contact_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_contact_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    formality: Mapped[float | None] = mapped_column(Float)  # rolling mean, 0 casual .. 1 formal
    greeting_hint: Mapped[str | None] = mapped_column(String(100))
    sign_off_hint: Mapped[str | None] = mapped_column(String(100))


class SentMessage(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    """The owner's sent mail, cleaned to their own words (no quotes, no signature)."""

    __tablename__ = "mailprint_sent_messages"
    __table_args__ = (
        UniqueConstraint("email_account_id", "provider_message_id"),
        Index("ix_mailprint_sent_account_context", "email_account_id", "context_key", "sent_at"),
    )

    email_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("email_accounts.id", ondelete="CASCADE"), index=True
    )
    provider_message_id: Mapped[str] = mapped_column(String(100))
    provider_thread_id: Mapped[str] = mapped_column(String(100), default="")
    rfc822_message_id: Mapped[str | None] = mapped_column(String(1000))
    in_reply_to: Mapped[str | None] = mapped_column(String(1000))
    draft_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("email_drafts.id", ondelete="SET NULL")
    )
    source: Mapped[str] = mapped_column(String(30), default=SentSource.USER_WRITTEN)
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("mailprint_contacts.id", ondelete="SET NULL")
    )
    recipients: Mapped[list[str]] = mapped_column(JSONB, default=list)
    recipient_count: Mapped[int] = mapped_column(Integer, default=0)
    subject: Mapped[str] = mapped_column(String(1000), default="")
    context_key: Mapped[str] = mapped_column(String(30), default="professional")
    context_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    language: Mapped[str] = mapped_column(String(10), default="und")
    body_encrypted: Mapped[str | None] = mapped_column(Text)
    word_count: Mapped[int] = mapped_column(Integer, default=0)
    features: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    simhash: Mapped[int] = mapped_column(BigInteger, default=0)
    eligible: Mapped[bool] = mapped_column(Boolean, default=True)
    exclusion_reason: Mapped[str | None] = mapped_column(String(100))
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class StyleExample(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    """A (situation -> the owner's reply) pair, retrieved as a voice example at reply time."""

    __tablename__ = "mailprint_examples"
    __table_args__ = (
        Index(
            "ix_mailprint_examples_situation_hnsw",
            "situation_embedding",
            postgresql_using="hnsw",
            postgresql_ops={"situation_embedding": "vector_cosine_ops"},
        ),
    )

    sent_message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("mailprint_sent_messages.id", ondelete="CASCADE"), unique=True
    )
    email_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("email_accounts.id", ondelete="CASCADE"), index=True
    )
    context_key: Mapped[str] = mapped_column(String(30))
    language: Mapped[str] = mapped_column(String(10))
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("mailprint_contacts.id", ondelete="SET NULL")
    )
    situation_encrypted: Mapped[str] = mapped_column(Text)
    reply_encrypted: Mapped[str] = mapped_column(Text)
    situation_embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    reply_embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    embedding_model: Mapped[str] = mapped_column(String(100))
    quality: Mapped[float] = mapped_column(Float, default=1.0)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class StyleProfile(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    """Current writing profile. context_key='base' is the default; other contexts and
    languages store only the fields that differ (listed in field_meta)."""

    __tablename__ = "mailprint_profiles"
    __table_args__ = (UniqueConstraint("email_account_id", "context_key", "language"),)

    email_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("email_accounts.id", ondelete="CASCADE"), index=True
    )
    context_key: Mapped[str] = mapped_column(String(30), default=BASE_CONTEXT)
    language: Mapped[str] = mapped_column(String(10), default=ANY_LANGUAGE)
    version: Mapped[int] = mapped_column(Integer, default=0)
    profile: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # path -> {source: user|learned|feedback|calibration, confidence, evidence, locked, at}
    field_meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    stats: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    sample_size: Mapped[int] = mapped_column(Integer, default=0)


class StyleProfileVersion(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "mailprint_profile_versions"
    __table_args__ = (UniqueConstraint("email_account_id", "context_key", "language", "version"),)

    email_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("email_accounts.id", ondelete="CASCADE"), index=True
    )
    context_key: Mapped[str] = mapped_column(String(30))
    language: Mapped[str] = mapped_column(String(10))
    version: Mapped[int] = mapped_column(Integer)
    # bootstrap | rebuild | user | feedback | calibration | rollback | reset
    source: Mapped[str] = mapped_column(String(20))
    summary: Mapped[str] = mapped_column(String(500), default="")
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    field_meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    diff: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class FeedbackEvent(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    """What happened to one AI draft: sent as-is, edited, rewritten, rejected, regenerated."""

    __tablename__ = "mailprint_feedback_events"

    draft_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("email_drafts.id", ondelete="CASCADE"), unique=True
    )
    email_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("emails.id", ondelete="CASCADE"), index=True
    )
    email_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("email_accounts.id", ondelete="CASCADE"), index=True
    )
    thread_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("email_threads.id", ondelete="SET NULL")
    )
    outcome: Mapped[str] = mapped_column(String(20))
    channel: Mapped[str] = mapped_column(String(10), default="app")  # app | gmail
    context_key: Mapped[str] = mapped_column(String(30), default="professional")
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("mailprint_contacts.id", ondelete="SET NULL")
    )
    original_encrypted: Mapped[str] = mapped_column(Text)
    final_encrypted: Mapped[str | None] = mapped_column(Text)
    guidance: Mapped[str | None] = mapped_column(String(1000))
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    analysed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)


class EditObservation(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "mailprint_observations"
    __table_args__ = (
        Index("ix_mailprint_obs_lookup", "email_account_id", "feature", "observed_at"),
    )

    feedback_event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("mailprint_feedback_events.id", ondelete="CASCADE"), index=True
    )
    email_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("email_accounts.id", ondelete="CASCADE")
    )
    thread_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("email_threads.id", ondelete="SET NULL")
    )
    context_key: Mapped[str] = mapped_column(String(30))
    kind: Mapped[str] = mapped_column(String(10))  # style | content
    feature: Mapped[str] = mapped_column(String(30))
    value: Mapped[dict[str, Any]] = mapped_column(JSONB)
    confidence: Mapped[float] = mapped_column(Float)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Suggestion(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    """Something MailPrint learned: a profile change, a business fact or a contact type."""

    __tablename__ = "mailprint_suggestions"

    email_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("email_accounts.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(10))
    context_key: Mapped[str] = mapped_column(String(30), default=BASE_CONTEXT)
    language: Mapped[str] = mapped_column(String(10), default=ANY_LANGUAGE)
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("mailprint_contacts.id", ondelete="CASCADE")
    )
    path: Mapped[str] = mapped_column(String(50), default="")
    value: Mapped[Any] = mapped_column(JSONB)
    previous: Mapped[Any] = mapped_column(JSONB, nullable=True)
    title: Mapped[str] = mapped_column(String(300))
    rationale: Mapped[str] = mapped_column(Text, default="")
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    risk: Mapped[str] = mapped_column(String(10), default="low")
    status: Mapped[str] = mapped_column(String(15), default=SuggestionStatus.PENDING, index=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
