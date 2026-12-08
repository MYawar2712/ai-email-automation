"""Tenant isolation and role checks against real Postgres."""

import uuid

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import hash_password
from app.modules.organizations.models import OrganizationMember, OrganizationRole
from app.modules.organizations.repository import MemberRepository
from app.modules.users.models import User

PASSWORD = "a-long-enough-password"


async def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver.local")


async def _register(c: AsyncClient, email: str, org: str) -> None:
    resp = await c.post(
        "/api/v1/auth/register",
        json={"email": email, "password": PASSWORD, "full_name": email, "organization_name": org},
    )
    assert resp.status_code == 204, resp.text


@pytest.fixture
def multi_tenant(db_app: FastAPI) -> FastAPI:
    db_app.state.settings.allow_registration = True
    return db_app


async def test_users_only_see_their_own_organization(multi_tenant: FastAPI) -> None:
    async with await _client(multi_tenant) as alice, await _client(multi_tenant) as bob:
        await _register(alice, "alice@a.com", "Org A")
        await _register(bob, "bob@b.com", "Org B")

        a_members = (await alice.get("/api/v1/organizations/current/members")).json()
        b_members = (await bob.get("/api/v1/organizations/current/members")).json()
        assert [m["email"] for m in a_members] == ["alice@a.com"]
        assert [m["email"] for m in b_members] == ["bob@b.com"]

        # Renaming only affects the caller's organization.
        resp = await alice.patch("/api/v1/organizations/current", json={"name": "Org A2"})
        assert resp.status_code == 200
        assert (await bob.get("/api/v1/organizations/current")).json()["name"] == "Org B"


async def test_duplicate_email_conflict(multi_tenant: FastAPI) -> None:
    async with await _client(multi_tenant) as c:
        await _register(c, "same@x.com", "One")
        c.cookies.clear()
        resp = await c.post(
            "/api/v1/auth/register",
            json={
                "email": "same@x.com",
                "password": PASSWORD,
                "full_name": "x",
                "organization_name": "Two",
            },
        )
        assert resp.status_code == 409


async def test_member_role_cannot_rename_organization(
    multi_tenant: FastAPI, db_session_factory: async_sessionmaker[AsyncSession]
) -> None:
    async with await _client(multi_tenant) as owner:
        await _register(owner, "owner@a.com", "Org A")
        org_id = uuid.UUID((await owner.get("/api/v1/organizations/current")).json()["id"])

    async with db_session_factory() as s:
        member = User(email="member@a.com", password_hash=hash_password(PASSWORD), full_name="M")
        s.add(member)
        await s.flush()
        s.add(
            OrganizationMember(
                organization_id=org_id, user_id=member.id, role=OrganizationRole.MEMBER
            )
        )
        await s.commit()

    async with await _client(multi_tenant) as m:
        login = await m.post(
            "/api/v1/auth/login", json={"email": "member@a.com", "password": PASSWORD}
        )
        assert login.status_code == 204
        assert (await m.get("/api/v1/auth/me")).json()["role"] == "member"
        resp = await m.patch("/api/v1/organizations/current", json={"name": "Hijacked"})
        assert resp.status_code == 403


async def test_removed_member_loses_access_immediately(
    multi_tenant: FastAPI, db_session_factory: async_sessionmaker[AsyncSession]
) -> None:
    async with await _client(multi_tenant) as c:
        await _register(c, "temp@a.com", "Org T")
        assert (await c.get("/api/v1/auth/me")).status_code == 200
        async with db_session_factory() as s:
            await s.execute(delete(OrganizationMember))
            await s.commit()
        # Access token is still unexpired, but membership is re-checked on every request.
        assert (await c.get("/api/v1/auth/me")).status_code == 401
        assert (await c.post("/api/v1/auth/refresh")).status_code == 401


async def test_scoped_repository_refuses_other_tenants(
    multi_tenant: FastAPI, db_session_factory: async_sessionmaker[AsyncSession]
) -> None:
    async with await _client(multi_tenant) as a, await _client(multi_tenant) as b:
        await _register(a, "a@a.com", "A")
        await _register(b, "b@b.com", "B")
        org_a = uuid.UUID((await a.get("/api/v1/organizations/current")).json()["id"])
        org_b = uuid.UUID((await b.get("/api/v1/organizations/current")).json()["id"])

    async with db_session_factory() as s:
        repo_a = MemberRepository(s, org_a)
        members_b = await MemberRepository(s, org_b).list()
        assert len(members_b) == 1
        # Fetching B's row through A's repository finds nothing.
        assert await repo_a.get(members_b[0].id) is None
        with pytest.raises(PermissionError):
            repo_a.add(
                OrganizationMember(
                    organization_id=org_b,
                    user_id=members_b[0].user_id,
                    role=OrganizationRole.MEMBER,
                )
            )
