"""Normalized storage for the AI configuration, its version history and interpreter proposals."""

import uuid

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, OrganizationOwnedMixin, TimestampMixin, UUIDPrimaryKeyMixin


class CompanyProfile(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "company_profiles"
    __table_args__ = (UniqueConstraint("organization_id"),)

    company_name: Mapped[str] = mapped_column(String(200), default="")
    industry: Mapped[str] = mapped_column(String(200), default="")
    business_type: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    target_audience: Mapped[str] = mapped_column(Text, default="")
    website: Mapped[str] = mapped_column(String(200), default="")
    current_version: Mapped[int] = mapped_column(Integer, default=0)


class CommunicationPreference(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "communication_preferences"
    __table_args__ = (UniqueConstraint("organization_id"),)

    tone: Mapped[str] = mapped_column(String(32))
    response_length: Mapped[str] = mapped_column(String(16))
    greeting: Mapped[str] = mapped_column(String(200), default="")
    sign_off: Mapped[str] = mapped_column(String(200), default="")
    signature: Mapped[str] = mapped_column(Text, default="")
    avoid_jargon: Mapped[bool] = mapped_column(Boolean, default=True)
    use_emojis: Mapped[bool] = mapped_column(Boolean, default=False)
    language_mode: Mapped[str] = mapped_column(String(16))
    fixed_language: Mapped[str] = mapped_column(String(200), default="English")


class ProductServiceRow(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "products_services"

    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    position: Mapped[int] = mapped_column(Integer)


class EmailCategoryRow(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "email_categories"
    __table_args__ = (UniqueConstraint("organization_id", "key"),)

    key: Mapped[str] = mapped_column(String(50))
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    tone_override: Mapped[str | None] = mapped_column(String(32))
    length_override: Mapped[str | None] = mapped_column(String(16))
    instructions: Mapped[str] = mapped_column(Text, default="")
    position: Mapped[int] = mapped_column(Integer)


class BusinessRuleRow(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "business_rules"

    kind: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text)
    category_key: Mapped[str | None] = mapped_column(String(50))
    position: Mapped[int] = mapped_column(Integer)


class BlockedPhraseRow(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "blocked_phrases"

    phrase: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer)


class CustomInstructionRow(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "custom_instructions"

    text: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer)


class ConfigVersion(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    """Immutable history: one row per applied change to the AI configuration."""

    __tablename__ = "company_profile_versions"
    __table_args__ = (UniqueConstraint("organization_id", "version"),)

    version: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(16))  # manual | interpreter | rollback
    summary: Mapped[str] = mapped_column(String(500), default="")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    snapshot: Mapped[dict[str, object]] = mapped_column(JSONB)
    diff: Mapped[list[dict[str, object]]] = mapped_column(JSONB)


class InstructionProposal(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    """The interpreter's proposed changes, kept until the user applies or discards them."""

    __tablename__ = "instruction_proposals"

    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    input_text: Mapped[str] = mapped_column(Text)
    base_version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    result: Mapped[dict[str, object]] = mapped_column(JSONB)
    applied_version: Mapped[int | None] = mapped_column(Integer)
