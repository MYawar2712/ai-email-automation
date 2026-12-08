"""Connected mailboxes: connect Gmail (OAuth), list, sync now, disconnect."""

import uuid
from datetime import datetime
from typing import Annotated
from urllib.parse import urlencode

import structlog
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import select

from app.api.dependencies import (
    ACCESS_COOKIE,
    AppSettings,
    Context,
    CurrentContext,
    DbSession,
    Providers,
    Tasks,
    get_redis,
    require_roles,
)
from app.core.exceptions import AppError, NotFoundError
from app.core.security import InvalidTokenError, decode_access_token
from app.integrations.email.gmail.oauth import OAuthError
from app.modules.email_accounts import service
from app.modules.email_accounts.models import EmailAccount, EmailAccountStatus
from app.modules.organizations.models import OrganizationRole

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/integrations", tags=["integrations"])
Admin = Annotated[
    CurrentContext, Depends(require_roles(OrganizationRole.OWNER, OrganizationRole.ADMIN))
]
RedisDep = Annotated[Redis, Depends(get_redis)]


class EmailAccountOut(BaseModel):
    id: uuid.UUID
    provider: str
    email_address: str
    status: str
    last_synced_at: datetime | None
    watch_expires_at: datetime | None
    last_error: str | None
    created_at: datetime


class IntegrationsOut(BaseModel):
    gmail_configured: bool
    push_configured: bool
    accounts: list[EmailAccountOut]


class ConnectOut(BaseModel):
    authorization_url: str


@router.get("", response_model=IntegrationsOut)
async def list_integrations(
    ctx: Context, session: DbSession, settings: AppSettings
) -> IntegrationsOut:
    accounts = (
        await session.scalars(
            select(EmailAccount)
            .where(
                EmailAccount.organization_id == ctx.organization_id,
                EmailAccount.status != EmailAccountStatus.DISCONNECTED,
            )
            .order_by(EmailAccount.created_at)
        )
    ).all()
    return IntegrationsOut(
        gmail_configured=settings.gmail_configured and settings.token_encryption_key is not None,
        push_configured=bool(settings.google_pubsub_topic and settings.google_pubsub_subscription),
        accounts=[EmailAccountOut.model_validate(a, from_attributes=True) for a in accounts],
    )


@router.post("/gmail/connect", response_model=ConnectOut)
async def connect_gmail(ctx: Admin, redis: RedisDep, settings: AppSettings) -> ConnectOut:
    url = await service.start_connect(redis, settings, ctx.organization_id, ctx.user.id)
    return ConnectOut(authorization_url=url)


def _back_to_app(settings: AppSettings, **params: str) -> RedirectResponse:
    return RedirectResponse(
        f"{settings.frontend_url.rstrip('/')}/integrations?{urlencode(params)}", status_code=303
    )


@router.get("/gmail/callback", include_in_schema=False)
async def gmail_callback(
    request: Request,
    session: DbSession,
    redis: RedisDep,
    settings: AppSettings,
    tasks: Tasks,
    state: str = Query(default=""),
    code: str | None = Query(default=None),
    error: str | None = Query(default=None),
) -> RedirectResponse:
    data = await service.pop_state(redis, state) if state else None
    if data is None:
        return _back_to_app(settings, error="expired")
    if error or not code:
        return _back_to_app(settings, error="denied")
    # The browser must still be signed in as the user who started the flow.
    try:
        claims = decode_access_token(settings, request.cookies.get(ACCESS_COOKIE, ""))
    except InvalidTokenError:
        return _back_to_app(settings, error="signed_out")
    if str(claims.user_id) != data["user"] or str(claims.organization_id) != data["org"]:
        return _back_to_app(settings, error="wrong_user")
    try:
        account = await service.complete_connect(
            session,
            settings,
            organization_id=uuid.UUID(data["org"]),
            user_id=uuid.UUID(data["user"]),
            code=code,
            verifier=data["verifier"],
        )
    except AppError as exc:
        return _back_to_app(settings, error=exc.code)
    except OAuthError:
        log.warning("gmail.connect_failed")
        return _back_to_app(settings, error="oauth_failed")
    if settings.google_pubsub_topic:
        await service.start_watch(session, request.app.state.session_factory, settings, account.id)
    tasks.sync_account(account.id)
    return _back_to_app(settings, connected=account.email_address)


async def _account(session: DbSession, ctx: CurrentContext, account_id: uuid.UUID) -> EmailAccount:
    account = (
        await session.scalars(
            select(EmailAccount).where(
                EmailAccount.id == account_id, EmailAccount.organization_id == ctx.organization_id
            )
        )
    ).one_or_none()
    if account is None:
        raise NotFoundError("Mailbox not found.")
    return account


@router.post("/accounts/{account_id}/sync", status_code=202)
async def sync_now(account_id: uuid.UUID, ctx: Admin, session: DbSession, tasks: Tasks) -> None:
    account = await _account(session, ctx, account_id)
    if account.status != EmailAccountStatus.CONNECTED:
        raise AppError("Reconnect this mailbox first.", code="not_connected")
    tasks.sync_account(account.id)


@router.delete("/accounts/{account_id}", status_code=204)
async def disconnect_account(
    request: Request,
    account_id: uuid.UUID,
    ctx: Admin,
    session: DbSession,
    settings: AppSettings,
    providers: Providers,
) -> None:
    await service.disconnect(
        session,
        providers,
        settings,
        organization_id=ctx.organization_id,
        account_id=account_id,
        user_id=ctx.user.id,
    )
