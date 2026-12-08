"""Authentication endpoints. Tokens travel only in httpOnly cookies, never in response bodies."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status

from app.api.dependencies import (
    ACCESS_COOKIE,
    REFRESH_COOKIE,
    SESSION_HINT_COOKIE,
    AppSettings,
    Context,
    DbSession,
    get_rate_limiter,
)
from app.core.config import Settings
from app.core.rate_limit import RateLimiter
from app.modules.auth.schemas import (
    LoginRequest,
    MeResponse,
    OrganizationOut,
    RegisterRequest,
    RegistrationStatus,
    UserOut,
)
from app.modules.auth.service import AuthService, IssuedSession

router = APIRouter(prefix="/auth", tags=["auth"])

# The refresh cookie is only sent to the auth endpoints, never to the rest of the API.
REFRESH_COOKIE_PATH = "/api/v1/auth"


def _service(
    session: DbSession,
    settings: AppSettings,
    limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> AuthService:
    return AuthService(session, settings, limiter)


Service = Annotated[AuthService, Depends(_service)]


def _set_session_cookies(response: Response, issued: IssuedSession, settings: Settings) -> None:
    secure = settings.cookie_secure
    response.set_cookie(
        ACCESS_COOKIE,
        issued.access_token,
        max_age=settings.access_token_ttl_minutes * 60,
        httponly=True,
        path="/",
        secure=secure,
        samesite="lax",
    )
    refresh_max_age = settings.refresh_token_ttl_days * 86400
    response.set_cookie(
        REFRESH_COOKIE,
        issued.refresh_token,
        max_age=refresh_max_age,
        httponly=True,
        path=REFRESH_COOKIE_PATH,
        secure=secure,
        samesite="lax",
    )
    # Non-secret hint so the frontend can route signed-in users without seeing any token.
    response.set_cookie(
        SESSION_HINT_COOKIE,
        "1",
        max_age=refresh_max_age,
        httponly=False,
        path="/",
        secure=secure,
        samesite="lax",
    )


def _clear_session_cookies(response: Response, settings: Settings) -> None:
    for name, path in (
        (ACCESS_COOKIE, "/"),
        (REFRESH_COOKIE, REFRESH_COOKIE_PATH),
        (SESSION_HINT_COOKIE, "/"),
    ):
        response.delete_cookie(name, path=path, secure=settings.cookie_secure, samesite="lax")


@router.get("/registration-status", response_model=RegistrationStatus)
async def registration_status(service: Service) -> RegistrationStatus:
    return RegistrationStatus(open=await service.registration_open())


@router.post("/register", status_code=status.HTTP_204_NO_CONTENT)
async def register(
    data: RegisterRequest, response: Response, service: Service, settings: AppSettings
) -> None:
    issued = await service.register(data)
    _set_session_cookies(response, issued, settings)


@router.post("/login", status_code=status.HTTP_204_NO_CONTENT)
async def login(
    data: LoginRequest, response: Response, service: Service, settings: AppSettings
) -> None:
    issued = await service.login(data)
    _set_session_cookies(response, issued, settings)


@router.post("/refresh", status_code=status.HTTP_204_NO_CONTENT)
async def refresh(
    request: Request, response: Response, service: Service, settings: AppSettings
) -> None:
    issued = await service.refresh(request.cookies.get(REFRESH_COOKIE))
    _set_session_cookies(response, issued, settings)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request, response: Response, service: Service, settings: AppSettings
) -> None:
    await service.logout(request.cookies.get(REFRESH_COOKIE))
    _clear_session_cookies(response, settings)


@router.get("/me", response_model=MeResponse)
async def me(ctx: Context) -> MeResponse:
    return MeResponse(
        user=UserOut(id=ctx.user.id, email=ctx.user.email, full_name=ctx.user.full_name),
        organization=OrganizationOut(id=ctx.organization.id, name=ctx.organization.name),
        role=ctx.role,
    )
