"""Connecting/disconnecting Gmail and handing out authenticated providers."""

import json
import secrets
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.crypto import Encryptor
from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.integrations.email.base import EmailProvider, ReauthorizationRequiredError
from app.integrations.email.gmail import oauth
from app.integrations.email.gmail.client import GmailProvider
from app.modules.automation.audit import audit
from app.modules.email_accounts.models import EmailAccount, EmailAccountStatus, OAuthCredential

log = structlog.get_logger(__name__)

_STATE_PREFIX = "oauth_state:"
_STATE_TTL_SECONDS = 600


class GmailNotConfiguredError(AppError):
    status_code = 503
    code = "gmail_not_configured"


def ensure_gmail_configured(settings: Settings) -> None:
    if not settings.gmail_configured:
        raise GmailNotConfiguredError(
            "Gmail is not set up yet. Add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET to "
            "backend/.env (see docs/google-cloud-setup.md)."
        )
    if settings.token_encryption_key is None:
        raise GmailNotConfiguredError("TOKEN_ENCRYPTION_KEY is missing in backend/.env.")


async def start_connect(
    redis: Redis, settings: Settings, organization_id: uuid.UUID, user_id: uuid.UUID
) -> str:
    ensure_gmail_configured(settings)
    nonce = secrets.token_urlsafe(32)
    verifier, challenge = oauth.make_pkce_pair()
    await redis.set(
        f"{_STATE_PREFIX}{nonce}",
        json.dumps({"org": str(organization_id), "user": str(user_id), "verifier": verifier}),
        ex=_STATE_TTL_SECONDS,
    )
    return oauth.authorization_url(settings, state=nonce, code_challenge=challenge)


async def pop_state(redis: Redis, nonce: str) -> dict[str, str] | None:
    # GETDEL makes the state single-use.
    raw = await redis.getdel(f"{_STATE_PREFIX}{nonce}")
    return json.loads(raw) if raw else None


async def complete_connect(
    session: AsyncSession,
    settings: Settings,
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    code: str,
    verifier: str,
    exchange: Callable[..., Any] = oauth.exchange_code,
    provider_factory: Callable[[str], GmailProvider] | None = None,
) -> EmailAccount:
    tokens: oauth.TokenSet = await exchange(settings, code, verifier)
    if not tokens.refresh_token:
        raise AppError(
            "Google did not return a refresh token. Remove the app's access at "
            "myaccount.google.com/permissions and connect again.",
            code="no_refresh_token",
        )
    missing = set(oauth.GMAIL_SCOPES) - set(tokens.scopes)
    if missing:
        raise AppError(
            "Gmail permission was not granted. Please tick the Gmail checkbox on Google's "
            "consent screen.",
            code="scope_denied",
        )

    async def static_token(_force: bool) -> str:
        return tokens.access_token

    provider = (provider_factory or (lambda _t: GmailProvider(static_token)))(tokens.access_token)
    try:
        profile = await provider.get_profile()
    finally:
        await provider.aclose()

    existing = (
        await session.scalars(
            select(EmailAccount).where(
                EmailAccount.provider == "gmail",
                EmailAccount.email_address == profile.email_address,
            )
        )
    ).one_or_none()
    if existing is not None and existing.organization_id != organization_id:
        raise ConflictError("This mailbox is already connected to another organization.")

    enc = Encryptor(settings)
    account = existing or EmailAccount(
        organization_id=organization_id, provider="gmail", email_address=profile.email_address
    )
    account.status = EmailAccountStatus.CONNECTED
    account.scopes = tokens.scopes
    account.last_error = None
    account.connected_by_user_id = user_id
    # Only mail that arrives after connecting is processed.
    account.history_id = profile.history_id
    account.last_synced_at = datetime.now(UTC)
    session.add(account)
    await session.flush()

    cred = (
        await session.scalars(
            select(OAuthCredential).where(OAuthCredential.email_account_id == account.id)
        )
    ).one_or_none() or OAuthCredential(email_account_id=account.id)
    cred.encrypted_refresh_token = enc.encrypt(tokens.refresh_token)
    cred.encrypted_access_token = enc.encrypt(tokens.access_token)
    cred.access_token_expires_at = tokens.expires_at
    session.add(cred)
    audit(
        session,
        organization_id,
        "gmail.connected",
        user_id=user_id,
        entity_type="email_account",
        entity_id=account.id,
        details={"email": profile.email_address},
    )
    await session.commit()
    log.info("gmail.connected", account_id=str(account.id))
    return account


def make_token_source(
    session_factory: async_sessionmaker[AsyncSession], settings: Settings, account_id: uuid.UUID
) -> Callable[[bool], Any]:
    """Async callable returning a valid access token, refreshing and persisting as needed."""
    enc = Encryptor(settings)

    async def token(force: bool) -> str:
        async with session_factory() as session:
            cred = (
                await session.scalars(
                    select(OAuthCredential)
                    .where(OAuthCredential.email_account_id == account_id)
                    .with_for_update()
                )
            ).one_or_none()
            if cred is None:
                raise ReauthorizationRequiredError("no stored credentials")
            fresh_until = datetime.now(UTC) + timedelta(seconds=60)
            if (
                not force
                and cred.encrypted_access_token
                and cred.access_token_expires_at
                and cred.access_token_expires_at > fresh_until
            ):
                return enc.decrypt(cred.encrypted_access_token)
            try:
                tokens = await oauth.refresh_access_token(
                    settings, enc.decrypt(cred.encrypted_refresh_token)
                )
            except ReauthorizationRequiredError:
                account = await session.get(EmailAccount, account_id)
                if account is not None:
                    account.status = EmailAccountStatus.REAUTH_REQUIRED
                    account.last_error = "Google access was revoked or expired. Reconnect Gmail."
                await session.commit()
                raise
            cred.encrypted_access_token = enc.encrypt(tokens.access_token)
            cred.access_token_expires_at = tokens.expires_at
            if tokens.refresh_token:
                cred.encrypted_refresh_token = enc.encrypt(tokens.refresh_token)
            await session.commit()
            return tokens.access_token

    return token


def provider_for_account(
    session_factory: async_sessionmaker[AsyncSession], settings: Settings, account_id: uuid.UUID
) -> GmailProvider:
    return GmailProvider(make_token_source(session_factory, settings, account_id))


async def start_watch(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    account_id: uuid.UUID,
) -> None:
    """Start Gmail push notifications (best effort: reconciliation still syncs without it)."""
    if not settings.google_pubsub_topic:
        return
    provider = provider_for_account(session_factory, settings, account_id)
    account = await session.get(EmailAccount, account_id)
    if account is None:
        return
    try:
        _, expires = await provider.register_webhook(settings.google_pubsub_topic)
        account.watch_expires_at = expires
    except Exception as exc:
        log.warning("gmail.watch_failed", error=type(exc).__name__)
        account.last_error = "Push notifications could not be enabled; syncing periodically."
    finally:
        await provider.aclose()
    await session.commit()


async def disconnect(
    session: AsyncSession,
    provider_for: Callable[[uuid.UUID], EmailProvider],
    settings: Settings,
    *,
    organization_id: uuid.UUID,
    account_id: uuid.UUID,
    user_id: uuid.UUID,
    revoke: Callable[[str], Awaitable[None]] = oauth.revoke_token,
) -> None:
    account = (
        await session.scalars(
            select(EmailAccount).where(
                EmailAccount.id == account_id, EmailAccount.organization_id == organization_id
            )
        )
    ).one_or_none()
    if account is None:
        raise NotFoundError("Mailbox not found.")
    cred = (
        await session.scalars(
            select(OAuthCredential).where(OAuthCredential.email_account_id == account.id)
        )
    ).one_or_none()
    if cred is not None and account.status == EmailAccountStatus.CONNECTED:
        provider = provider_for(account.id)
        try:
            await provider.stop_webhook()
        except Exception as exc:  # best effort; the token may already be invalid
            log.info("gmail.stop_failed", error=type(exc).__name__)
        finally:
            await provider.aclose()
        try:
            await revoke(Encryptor(settings).decrypt(cred.encrypted_refresh_token))
        except Exception as exc:
            log.info("gmail.revoke_failed", error=type(exc).__name__)
    if cred is not None:
        await session.delete(cred)
    account.status = EmailAccountStatus.DISCONNECTED
    account.watch_expires_at = None
    audit(
        session,
        organization_id,
        "gmail.disconnected",
        user_id=user_id,
        entity_type="email_account",
        entity_id=account.id,
    )
    await session.commit()
