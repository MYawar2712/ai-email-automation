"""Per-organization automation policy and the audit log."""

import uuid
from typing import Any

from sqlalchemy import Boolean, Float, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, OrganizationOwnedMixin, TimestampMixin, UUIDPrimaryKeyMixin


class AutomationAction:
    AUTO_SEND = "auto_send"  # send automatically (only if all safety checks pass)
    REQUIRE_APPROVAL = "require_approval"  # draft + approval queue
    DRAFT = "draft"  # save to Gmail drafts only
    IGNORE = "ignore"  # no reply

    ALL = (AUTO_SEND, REQUIRE_APPROVAL, DRAFT, IGNORE)


class AutomationSettings(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "automation_settings"
    __table_args__ = (UniqueConstraint("organization_id"),)

    # Global switches. Auto-send stays off until explicitly enabled.
    processing_paused: Mapped[bool] = mapped_column(Boolean, default=False)
    auto_send_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    daily_send_cap: Mapped[int] = mapped_column(Integer, default=20)
    thread_cooldown_hours: Mapped[int] = mapped_column(Integer, default=24)
    send_delay_seconds: Mapped[int] = mapped_column(Integer, default=300)
    min_auto_send_confidence: Mapped[float] = mapped_column(Float, default=0.85)
    max_injection_score: Mapped[float] = mapped_column(Float, default=0.5)


class AutomationRule(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "automation_rules"
    __table_args__ = (UniqueConstraint("organization_id", "category_key"),)

    category_key: Mapped[str] = mapped_column(String(50))
    action: Mapped[str] = mapped_column(String(20))


class AuditLog(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "audit_logs"

    actor: Mapped[str] = mapped_column(String(10))  # user | system
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(60), index=True)
    entity_type: Mapped[str | None] = mapped_column(String(40))
    entity_id: Mapped[str | None] = mapped_column(String(60))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
