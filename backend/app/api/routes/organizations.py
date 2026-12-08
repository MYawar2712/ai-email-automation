"""The signed-in organization. There is deliberately no "get organization by id" endpoint:
every route acts on the organization from the session, so another tenant can't be addressed."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator

from app.api.dependencies import Context, CurrentContext, DbSession, require_roles
from app.modules.auth.schemas import OrganizationOut
from app.modules.organizations.models import OrganizationRole
from app.modules.organizations.repository import MemberRepository

router = APIRouter(prefix="/organizations", tags=["organizations"])


class OrganizationUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=200)

    @field_validator("name")
    @classmethod
    def _strip(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value.strip()


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    full_name: str
    role: OrganizationRole


@router.get("/current", response_model=OrganizationOut)
async def get_current_organization(ctx: Context) -> OrganizationOut:
    return OrganizationOut(id=ctx.organization.id, name=ctx.organization.name)


@router.patch("/current", response_model=OrganizationOut)
async def update_current_organization(
    data: OrganizationUpdate,
    session: DbSession,
    ctx: Annotated[
        CurrentContext, Depends(require_roles(OrganizationRole.OWNER, OrganizationRole.ADMIN))
    ],
) -> OrganizationOut:
    organization = await session.merge(ctx.organization)
    organization.name = data.name
    await session.commit()
    return OrganizationOut(id=organization.id, name=organization.name)


@router.get("/current/members", response_model=list[MemberOut])
async def list_members(ctx: Context, session: DbSession) -> list[MemberOut]:
    rows = await MemberRepository(session, ctx.organization_id).list_with_users()
    return [
        MemberOut(user_id=u.id, email=u.email, full_name=u.full_name, role=role) for u, role in rows
    ]
