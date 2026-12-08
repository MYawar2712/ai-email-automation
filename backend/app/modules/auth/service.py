"""Registration, login, refresh-token rotation and logout."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import (
    AuthenticationError,
    ConflictError,
    PermissionDeniedError,
    RateLimitedError,
)
from app.core.rate_limit import RateLimiter
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    password_needs_rehash,
    verify_password,
)
from app.modules.auth.models import RefreshToken
from app.modules.auth.schemas import LoginRequest, RegisterRequest
from app.modules.organizations.models import Organization, OrganizationMember, OrganizationRole
from app.modules.users.models import User

log = structlog.get_logger(__name__)

INVALID_CREDENTIALS = "Invalid email or password."
SESSION_EXPIRED = "Your session has expired. Please sign in again."
# Arbitrary constant identifying the "registration" advisory lock.
_REGISTRATION_LOCK_ID = 7_301_001


@dataclass(frozen=True)
class IssuedSession:
    access_token: str
    refresh_token: str
    user_id: uuid.UUID
    organization_id: uuid.UUID
    refresh_token_id: uuid.UUID


class AuthService:
    def __init__(
        self, session: AsyncSession, settings: Settings, rate_limiter: RateLimiter
    ) -> None:
        self.session = session
        self.settings = settings
        self.rate_limiter = rate_limiter

    # --- registration -------------------------------------------------------------------

    async def registration_open(self) -> bool:
        if self.settings.allow_registration:
            return True
        user_count = await self.session.scalar(select(func.count()).select_from(User))
        return user_count == 0

    async def register(self, data: RegisterRequest) -> IssuedSession:
        # Serialise registrations so two simultaneous "first user" signups can't both succeed.
        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(:id)"), {"id": _REGISTRATION_LOCK_ID}
        )
        if not await self.registration_open():
            raise PermissionDeniedError("Registration is closed.", code="registration_closed")
        if await self.session.scalar(select(User.id).where(User.email == data.email)):
            raise ConflictError("An account with this email already exists.", code="email_taken")

        user = User(
            email=data.email,
            password_hash=hash_password(data.password),
            full_name=data.full_name,
            last_login_at=datetime.now(UTC),
        )
        organization = Organization(name=data.organization_name)
        self.session.add_all([user, organization])
        await self.session.flush()
        self.session.add(
            OrganizationMember(
                organization_id=organization.id, user_id=user.id, role=OrganizationRole.OWNER
            )
        )
        issued = await self._issue(user.id, organization.id, family_id=uuid.uuid4())
        await self.session.commit()
        log.info("auth.registered", user_id=str(user.id), organization_id=str(organization.id))
        return issued

    # --- login --------------------------------------------------------------------------

    async def login(self, data: LoginRequest) -> IssuedSession:
        rate_key = f"login:{data.email}"
        allowed = await self.rate_limiter.hit(
            rate_key,
            limit=self.settings.login_rate_limit_attempts,
            window_seconds=self.settings.login_rate_limit_window_seconds,
        )
        if not allowed:
            raise RateLimitedError("Too many sign-in attempts. Please try again later.")

        user = await self.session.scalar(select(User).where(User.email == data.email))
        password_ok = verify_password(user.password_hash if user else None, data.password)
        if user is None or not password_ok or not user.is_active:
            log.info("auth.login_failed")
            raise AuthenticationError(INVALID_CREDENTIALS, code="invalid_credentials")

        membership = await self.session.scalar(
            select(OrganizationMember)
            .where(OrganizationMember.user_id == user.id)
            .order_by(OrganizationMember.created_at)
            .limit(1)
        )
        if membership is None:
            raise PermissionDeniedError("Your account is not part of any organization.")

        if password_needs_rehash(user.password_hash):
            user.password_hash = hash_password(data.password)
        user.last_login_at = datetime.now(UTC)
        issued = await self._issue(user.id, membership.organization_id, family_id=uuid.uuid4())
        await self.session.commit()
        await self.rate_limiter.reset(rate_key)
        log.info("auth.login", user_id=str(user.id))
        return issued

    # --- refresh ------------------------------------------------------------------------

    async def refresh(self, raw_token: str | None) -> IssuedSession:
        if not raw_token:
            raise AuthenticationError(SESSION_EXPIRED)
        now = datetime.now(UTC)
        token = await self.session.scalar(
            select(RefreshToken)
            .where(RefreshToken.token_hash == hash_refresh_token(raw_token))
            .with_for_update()
        )
        if token is None:
            raise AuthenticationError(SESSION_EXPIRED)

        if token.revoked_at is not None:
            grace = timedelta(seconds=self.settings.refresh_reuse_grace_seconds)
            if token.replaced_by_id is not None and now - token.revoked_at <= grace:
                # Benign race: another request already rotated this token moments ago.
                raise AuthenticationError(SESSION_EXPIRED, code="refresh_race")
            # A rotated token was replayed: assume it was stolen and end the whole session.
            await self._revoke_family(token.family_id, now)
            await self.session.commit()
            log.warning("auth.refresh_token_reuse", user_id=str(token.user_id))
            raise AuthenticationError(SESSION_EXPIRED, code="refresh_reused")

        if token.expires_at <= now:
            raise AuthenticationError(SESSION_EXPIRED)

        # The user must still be active and still a member of the organization.
        member = await self.session.scalar(
            select(OrganizationMember.id)
            .join(User, User.id == OrganizationMember.user_id)
            .where(
                OrganizationMember.user_id == token.user_id,
                OrganizationMember.organization_id == token.organization_id,
                User.is_active.is_(True),
            )
        )
        if member is None:
            await self._revoke_family(token.family_id, now)
            await self.session.commit()
            raise AuthenticationError(SESSION_EXPIRED)

        issued = await self._issue(token.user_id, token.organization_id, family_id=token.family_id)
        token.revoked_at = now
        token.replaced_by_id = issued.refresh_token_id
        await self.session.commit()
        return issued

    # --- logout -------------------------------------------------------------------------

    async def logout(self, raw_token: str | None) -> None:
        if not raw_token:
            return
        family_id = await self.session.scalar(
            select(RefreshToken.family_id).where(
                RefreshToken.token_hash == hash_refresh_token(raw_token)
            )
        )
        if family_id is not None:
            await self._revoke_family(family_id, datetime.now(UTC))
            await self.session.commit()

    # --- helpers ------------------------------------------------------------------------

    async def _issue(
        self, user_id: uuid.UUID, organization_id: uuid.UUID, *, family_id: uuid.UUID
    ) -> IssuedSession:
        raw_refresh = generate_refresh_token()
        row = RefreshToken(
            user_id=user_id,
            organization_id=organization_id,
            family_id=family_id,
            token_hash=hash_refresh_token(raw_refresh),
            expires_at=datetime.now(UTC) + timedelta(days=self.settings.refresh_token_ttl_days),
        )
        self.session.add(row)
        await self.session.flush()
        return IssuedSession(
            access_token=create_access_token(self.settings, user_id, organization_id),
            refresh_token=raw_refresh,
            user_id=user_id,
            organization_id=organization_id,
            refresh_token_id=row.id,
        )

    async def _revoke_family(self, family_id: uuid.UUID, now: datetime) -> None:
        await self.session.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
