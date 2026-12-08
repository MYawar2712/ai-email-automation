"""Connected mailboxes and their (encrypted) OAuth credentials."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, OrganizationOwnedMixin, TimestampMixin, UUIDPrimaryKeyMixin


class EmailAccountStatus:
    CONNECTED = "connected"
    REAUTH_REQUIRED = "reauth_required"
    ERROR = "error"
    DISCONNECTED = "disconnected"


class EmailAccount(UUIDPrimaryKeyMixin, OrganizationOwnedMixin, TimestampMixin, Base):
    __tablename__ = "email_accounts"
    # A mailbox can be connected to only one organization (Pub/Sub notifications identify the
    # mailbox by address, so this guarantees an unambiguous mailbox -> tenant mapping).
    __table_args__ = (UniqueConstraint("provider", "email_address"),)

    provider: Mapped[str] = mapped_column(String(20), default="gmail")
    email_address: Mapped[str] = mapped_column(String(320))
    display_name: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(20), default=EmailAccountStatus.CONNECTED)
    scopes: Mapped[list[str]] = mapped_column(JSONB, default=list)
    history_id: Mapped[str | None] = mapped_column(String(40))
    watch_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(500))
    connected_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class OAuthCredential(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "oauth_credentials"

    email_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("email_accounts.id", ondelete="CASCADE"), unique=True
    )
    # Fernet-encrypted; never returned by the API or logged.
    encrypted_refresh_token: Mapped[str] = mapped_column(Text)
    encrypted_access_token: Mapped[str | None] = mapped_column(Text)
    access_token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
