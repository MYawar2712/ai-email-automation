"""CSRF protection for cookie-authenticated requests.

Cookies are SameSite=Lax, which already blocks cross-site POST/PUT/PATCH/DELETE in modern
browsers. As a second layer, state-changing requests that carry an Origin (or Referer) header
must come from a trusted origin. Requests with neither header are not from a browser page and
cannot ride on the user's cookies via CSRF, so they are allowed.
"""

from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

from fastapi import Request, Response
from fastapi.responses import JSONResponse

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _origin_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def make_csrf_middleware(
    trusted_origins: list[str],
) -> Callable[[Request, Callable[[Request], Awaitable[Response]]], Awaitable[Response]]:
    trusted = {o.rstrip("/") for o in trusted_origins}

    async def csrf_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.method not in SAFE_METHODS:
            origin = request.headers.get("origin")
            referer = request.headers.get("referer")
            source = origin or (_origin_of(referer) if referer else None)
            if source is not None and source.rstrip("/") not in trusted:
                return JSONResponse(
                    status_code=403,
                    content={"error": {"code": "csrf_rejected", "message": "Untrusted origin."}},
                )
        return await call_next(request)

    return csrf_middleware
