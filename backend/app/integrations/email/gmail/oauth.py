"""Google OAuth 2.0 (authorization-code flow with PKCE) for Gmail access."""

import base64
import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import httpx

from app.core.config import Settings
from app.integrations.email.base import ReauthorizationRequiredError

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - endpoint URL, not a secret
REVOKE_URL = "https://oauth2.googleapis.com/revoke"

# gmail.modify is the narrowest single scope that covers reading, labelling, drafts and sending
# replies (it cannot permanently delete mail). No other Google data is requested.
GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]


class OAuthError(Exception):
    pass


@dataclass(frozen=True)
class TokenSet:
    access_token: str
    expires_at: datetime
    refresh_token: str | None
    scopes: list[str]


def make_pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    return verifier, challenge.decode()


def authorization_url(settings: Settings, *, state: str, code_challenge: str) -> str:
    params = {
        "client_id": settings.google_client_id,
        "redirect_uri": settings.google_redirect_uri,
        "response_type": "code",
        "scope": " ".join(GMAIL_SCOPES),
        "access_type": "offline",  # we need a refresh token for background processing
        "prompt": "consent",
        "include_granted_scopes": "true",  # incremental authorization
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    return f"{AUTH_URL}?{urlencode(params)}"


def _token_set(data: dict[str, object]) -> TokenSet:
    return TokenSet(
        access_token=str(data["access_token"]),
        expires_at=datetime.now(UTC) + timedelta(seconds=int(str(data.get("expires_in", 3600)))),
        refresh_token=str(data["refresh_token"]) if data.get("refresh_token") else None,
        scopes=str(data.get("scope", "")).split(),
    )


async def exchange_code(
    settings: Settings, code: str, code_verifier: str, client: httpx.AsyncClient | None = None
) -> TokenSet:
    assert settings.google_client_secret is not None  # noqa: S101 - checked by caller
    async with client or httpx.AsyncClient(timeout=20) as c:
        resp = await c.post(
            TOKEN_URL,
            data={
                "code": code,
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret.get_secret_value(),
                "redirect_uri": settings.google_redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": code_verifier,
            },
        )
    if resp.status_code != 200:
        raise OAuthError(f"token exchange failed ({resp.status_code})")
    return _token_set(resp.json())


async def refresh_access_token(
    settings: Settings, refresh_token: str, client: httpx.AsyncClient | None = None
) -> TokenSet:
    assert settings.google_client_secret is not None  # noqa: S101
    async with client or httpx.AsyncClient(timeout=20) as c:
        resp = await c.post(
            TOKEN_URL,
            data={
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret.get_secret_value(),
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
    if resp.status_code == 400 and "invalid_grant" in resp.text:
        raise ReauthorizationRequiredError("Google refused the refresh token (revoked/expired)")
    if resp.status_code != 200:
        raise OAuthError(f"token refresh failed ({resp.status_code})")
    return _token_set(resp.json())


async def revoke_token(token: str) -> None:
    async with httpx.AsyncClient(timeout=10) as c:
        await c.post(REVOKE_URL, data={"token": token})
