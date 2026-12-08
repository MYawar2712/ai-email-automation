"""Auth flows against real Postgres + Redis (test database, see conftest)."""

from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response

from app.api.dependencies import ACCESS_COOKIE, REFRESH_COOKIE, SESSION_HINT_COOKIE

PASSWORD = "a-long-enough-password"


def owner_payload(email: str = "owner@example.com", org: str = "Acme Ltd") -> dict[str, Any]:
    return {
        "email": email,
        "password": PASSWORD,
        "full_name": "Olive Owner",
        "organization_name": org,
    }


async def register(api: AsyncClient, **kwargs: Any) -> Response:
    resp = await api.post("/api/v1/auth/register", json=owner_payload(**kwargs))
    return resp


async def test_first_user_can_register_and_becomes_owner(api: AsyncClient) -> None:
    status = await api.get("/api/v1/auth/registration-status")
    assert status.json() == {"open": True}

    resp = await register(api, email="  Owner@Example.com ")
    assert resp.status_code == 204
    assert resp.content == b""  # tokens are never in the body
    for name in (ACCESS_COOKIE, REFRESH_COOKIE, SESSION_HINT_COOKIE):
        assert name in resp.cookies
    set_cookie = resp.headers.get_list("set-cookie")
    assert any(c.startswith(f"{ACCESS_COOKIE}=") and "HttpOnly" in c for c in set_cookie)
    assert any(c.startswith(f"{REFRESH_COOKIE}=") and "Path=/api/v1/auth" in c for c in set_cookie)

    me = await api.get("/api/v1/auth/me")
    assert me.status_code == 200
    body = me.json()
    assert body["user"]["email"] == "owner@example.com"  # normalised
    assert body["organization"]["name"] == "Acme Ltd"
    assert body["role"] == "owner"


async def test_registration_closes_after_first_user(api: AsyncClient) -> None:
    assert (await register(api)).status_code == 204
    assert (await api.get("/api/v1/auth/registration-status")).json() == {"open": False}

    second = await register(api, email="intruder@example.com")
    assert second.status_code == 403
    assert second.json()["error"]["code"] == "registration_closed"


@pytest.mark.parametrize("password", ["short", "x" * 129])
async def test_password_length_enforced(api: AsyncClient, password: str) -> None:
    payload = owner_payload() | {"password": password}
    resp = await api.post("/api/v1/auth/register", json=payload)
    assert resp.status_code == 422


async def test_login_success_and_generic_failure_messages(api: AsyncClient) -> None:
    await register(api)
    api.cookies.clear()

    wrong_pw = await api.post(
        "/api/v1/auth/login", json={"email": "owner@example.com", "password": "nope-nope"}
    )
    unknown = await api.post(
        "/api/v1/auth/login", json={"email": "ghost@example.com", "password": "nope-nope"}
    )
    assert wrong_pw.status_code == unknown.status_code == 401
    # Same message either way, so emails can't be enumerated.
    assert wrong_pw.json()["error"]["message"] == unknown.json()["error"]["message"]

    ok = await api.post(
        "/api/v1/auth/login", json={"email": "OWNER@example.com", "password": PASSWORD}
    )
    assert ok.status_code == 204
    assert (await api.get("/api/v1/auth/me")).status_code == 200


async def test_login_is_rate_limited(api: AsyncClient) -> None:
    await register(api)
    api.cookies.clear()
    bad = {"email": "owner@example.com", "password": "wrong-password"}
    for _ in range(3):  # test limit is 3
        assert (await api.post("/api/v1/auth/login", json=bad)).status_code == 401
    blocked = await api.post("/api/v1/auth/login", json=bad)
    assert blocked.status_code == 429
    # Even the right password is refused while limited.
    good = {"email": "owner@example.com", "password": PASSWORD}
    assert (await api.post("/api/v1/auth/login", json=good)).status_code == 429


async def test_me_requires_authentication(api: AsyncClient) -> None:
    assert (await api.get("/api/v1/auth/me")).status_code == 401
    api.cookies.set(ACCESS_COOKIE, "garbage")
    resp = await api.get("/api/v1/auth/me")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_token"


def _refresh_cookie(api: AsyncClient) -> str:
    value = api.cookies.get(REFRESH_COOKIE, path="/api/v1/auth")
    assert value
    return value


async def test_refresh_rotates_token(api: AsyncClient) -> None:
    await register(api)
    first = _refresh_cookie(api)
    resp = await api.post("/api/v1/auth/refresh")
    assert resp.status_code == 204
    second = _refresh_cookie(api)
    assert second != first
    assert (await api.get("/api/v1/auth/me")).status_code == 200


async def test_reused_refresh_token_revokes_whole_session(
    api: AsyncClient, db_app: FastAPI
) -> None:
    db_app.state.settings.refresh_reuse_grace_seconds = 0
    await register(api)
    stolen = _refresh_cookie(api)
    assert (await api.post("/api/v1/auth/refresh")).status_code == 204
    current = _refresh_cookie(api)

    # Attacker replays the old token.
    replay = await api.post(
        "/api/v1/auth/refresh", headers={"cookie": f"{REFRESH_COOKIE}={stolen}"}
    )
    assert replay.status_code == 401
    assert replay.json()["error"]["code"] == "refresh_reused"

    # The legitimate, newer token is now dead too.
    after = await api.post(
        "/api/v1/auth/refresh", headers={"cookie": f"{REFRESH_COOKIE}={current}"}
    )
    assert after.status_code == 401


async def test_concurrent_refresh_within_grace_does_not_kill_session(api: AsyncClient) -> None:
    await register(api)
    old = _refresh_cookie(api)
    assert (await api.post("/api/v1/auth/refresh")).status_code == 204
    current = _refresh_cookie(api)

    race = await api.post("/api/v1/auth/refresh", headers={"cookie": f"{REFRESH_COOKIE}={old}"})
    assert race.status_code == 401
    assert race.json()["error"]["code"] == "refresh_race"

    still_ok = await api.post(
        "/api/v1/auth/refresh", headers={"cookie": f"{REFRESH_COOKIE}={current}"}
    )
    assert still_ok.status_code == 204


async def test_logout_revokes_refresh_and_clears_cookies(api: AsyncClient) -> None:
    await register(api)
    token = _refresh_cookie(api)
    resp = await api.post("/api/v1/auth/logout")
    assert resp.status_code == 204
    assert ACCESS_COOKIE not in api.cookies
    reuse = await api.post("/api/v1/auth/refresh", headers={"cookie": f"{REFRESH_COOKIE}={token}"})
    assert reuse.status_code == 401


async def test_refresh_without_cookie_is_401(api: AsyncClient) -> None:
    assert (await api.post("/api/v1/auth/refresh")).status_code == 401


async def test_cross_origin_post_rejected(api: AsyncClient) -> None:
    resp = await api.post(
        "/api/v1/auth/login",
        json={"email": "a@example.com", "password": "x"},
        headers={"origin": "https://evil.example"},
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "csrf_rejected"

    trusted = await api.post(
        "/api/v1/auth/register",
        json=owner_payload(),
        headers={"origin": "http://localhost:3000"},
    )
    assert trusted.status_code == 204
