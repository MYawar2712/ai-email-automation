"""Automation settings (kill switch, auto-send rails, per-category actions) and the audit log."""

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.dependencies import Context, CurrentContext, DbSession, Tasks, require_roles
from app.modules.ai_config.repository import AiConfigRepository
from app.modules.automation import service
from app.modules.automation.models import AuditLog
from app.modules.emails.models import Email, EmailStatus
from app.modules.organizations.models import OrganizationRole

router = APIRouter(tags=["automation"])
Admin = Annotated[
    CurrentContext, Depends(require_roles(OrganizationRole.OWNER, OrganizationRole.ADMIN))
]


@router.get("/automation", response_model=service.AutomationOut)
async def get_automation(ctx: Context, session: DbSession) -> service.AutomationOut:
    config, _ = await AiConfigRepository(session, ctx.organization_id).load()
    return await service.get_automation(session, ctx.organization_id, config)


@router.put("/automation", response_model=service.AutomationOut)
async def save_automation(
    data: service.AutomationIn, ctx: Admin, session: DbSession, tasks: Tasks
) -> service.AutomationOut:
    config, _ = await AiConfigRepository(session, ctx.organization_id).load()
    out, resumed = await service.save_automation(
        session, ctx.organization_id, ctx.user.id, data, config
    )
    if resumed:  # process everything that arrived while paused
        waiting = (
            await session.scalars(
                select(Email.id).where(
                    Email.organization_id == ctx.organization_id,
                    Email.status == EmailStatus.RECEIVED,
                )
            )
        ).all()
        for email_id in waiting:
            tasks.process_email(email_id)
    return out


class AuditEntry(BaseModel):
    id: uuid.UUID
    actor: str
    action: str
    entity_type: str | None
    entity_id: str | None
    details: dict[str, Any]
    created_at: datetime


class AuditPage(BaseModel):
    items: list[AuditEntry]
    total: int


@router.get("/audit-logs", response_model=AuditPage)
async def audit_logs(
    ctx: Context,
    session: DbSession,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> AuditPage:
    where = AuditLog.organization_id == ctx.organization_id
    total = await session.scalar(select(func.count()).select_from(AuditLog).where(where))
    rows = (
        await session.scalars(
            select(AuditLog)
            .where(where)
            .order_by(AuditLog.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return AuditPage(
        items=[AuditEntry.model_validate(r, from_attributes=True) for r in rows],
        total=int(total or 0),
    )
