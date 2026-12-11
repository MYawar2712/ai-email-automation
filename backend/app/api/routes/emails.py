"""Inbox (processed emails), approval queue, and draft actions."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.dependencies import (
    LLM,
    AppSettings,
    Context,
    CurrentContext,
    DbSession,
    Embedder,
    Providers,
    Tasks,
    require_roles,
)
from app.core.crypto import Encryptor
from app.core.exceptions import ConflictError, NotFoundError
from app.modules.emails import approvals
from app.modules.emails.models import (
    Approval,
    DraftStatus,
    Email,
    EmailClassification,
    EmailDraft,
    EmailStatus,
    WorkflowExecution,
)
from app.modules.organizations.models import OrganizationRole

router = APIRouter(tags=["emails"])
Admin = Annotated[
    CurrentContext, Depends(require_roles(OrganizationRole.OWNER, OrganizationRole.ADMIN))
]


class EmailSummary(BaseModel):
    id: uuid.UUID
    sender_name: str
    sender_email: str
    subject: str
    received_at: datetime
    status: str
    status_reason: str | None
    category_key: str | None
    priority: str | None = None


class EmailPage(BaseModel):
    items: list[EmailSummary]
    total: int


class ClassificationOut(BaseModel):
    category_key: str
    primary_intent: str
    priority: str
    sentiment: str
    confidence: float
    requires_reply: bool
    needs_human: bool
    needs_human_reason: str | None
    language: str
    injection_score: float | None


class DraftOut(BaseModel):
    id: uuid.UUID
    email_id: uuid.UUID
    status: str
    subject: str
    body: str
    to_addresses: list[dict[str, str]]
    decision: dict[str, Any]
    validation: dict[str, Any]
    missing_information: list[str]
    created_by: str
    edited: bool
    scheduled_send_at: datetime | None
    sent_at: datetime | None
    last_error: str | None
    created_at: datetime


class ApprovalOut(BaseModel):
    action: str
    note: str | None
    created_at: datetime


class EmailDetail(EmailSummary):
    to_addresses: list[dict[str, str]]
    body: str | None
    attachments: list[dict[str, Any]]
    classification: ClassificationOut | None
    drafts: list[DraftOut]
    history: list[ApprovalOut]
    workflow: dict[str, Any] | None


class QueueItem(BaseModel):
    draft: DraftOut
    email: EmailSummary


def _draft_out(d: EmailDraft, enc: Encryptor) -> DraftOut:
    return DraftOut(
        id=d.id,
        email_id=d.email_id,
        status=d.status,
        subject=d.subject,
        body=enc.decrypt(d.body_encrypted),
        to_addresses=d.to_addresses,
        decision=d.decision,
        validation=d.validation,
        missing_information=d.missing_information,
        created_by=d.created_by,
        edited=d.edited,
        scheduled_send_at=d.scheduled_send_at,
        sent_at=d.sent_at,
        last_error=d.last_error,
        created_at=d.created_at,
    )


def _summary(e: Email, priority: str | None = None) -> EmailSummary:
    return EmailSummary(
        id=e.id,
        sender_name=e.sender_name,
        sender_email=e.sender_email,
        subject=e.subject,
        received_at=e.received_at,
        status=e.status,
        status_reason=e.status_reason,
        category_key=e.category_key,
        priority=priority,
    )


@router.get("/emails", response_model=EmailPage)
async def list_emails(
    ctx: Context,
    session: DbSession,
    status: str | None = Query(default=None),
    category: str | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    include_skipped: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> EmailPage:
    conditions = [Email.organization_id == ctx.organization_id]
    if status:
        conditions.append(Email.status == status)
    elif not include_skipped:
        conditions.append(Email.status != EmailStatus.SKIPPED)
    if category:
        conditions.append(Email.category_key == category)
    if q:
        like = f"%{q.lower()}%"
        conditions.append(
            func.lower(Email.subject).like(like) | func.lower(Email.sender_email).like(like)
        )
    total = await session.scalar(select(func.count()).select_from(Email).where(*conditions))
    rows = (
        await session.execute(
            select(Email, EmailClassification.priority)
            .outerjoin(EmailClassification, EmailClassification.email_id == Email.id)
            .where(*conditions)
            .order_by(Email.received_at.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return EmailPage(items=[_summary(e, p) for e, p in rows], total=int(total or 0))


async def _email(session: DbSession, ctx: CurrentContext, email_id: uuid.UUID) -> Email:
    email = (
        await session.scalars(
            select(Email).where(Email.id == email_id, Email.organization_id == ctx.organization_id)
        )
    ).one_or_none()
    if email is None:
        raise NotFoundError("Email not found.")
    return email


@router.get("/emails/{email_id}", response_model=EmailDetail)
async def get_email(
    email_id: uuid.UUID, ctx: Context, session: DbSession, settings: AppSettings
) -> EmailDetail:
    enc = Encryptor(settings)
    email = await _email(session, ctx, email_id)
    cls = (
        await session.scalars(
            select(EmailClassification).where(EmailClassification.email_id == email.id)
        )
    ).one_or_none()
    drafts = (
        await session.scalars(
            select(EmailDraft)
            .where(EmailDraft.email_id == email.id)
            .order_by(EmailDraft.created_at.desc())
        )
    ).all()
    history = (
        await session.scalars(
            select(Approval)
            .where(Approval.draft_id.in_([d.id for d in drafts]))
            .order_by(Approval.created_at)
        )
    ).all()
    workflow = (
        await session.scalars(
            select(WorkflowExecution).where(WorkflowExecution.email_id == email.id)
        )
    ).one_or_none()
    return EmailDetail(
        **_summary(email, cls.priority if cls else None).model_dump(),
        to_addresses=email.to_addresses,
        body=enc.decrypt(email.body_encrypted) if email.body_encrypted else None,
        attachments=email.attachments,
        classification=ClassificationOut.model_validate(cls, from_attributes=True) if cls else None,
        drafts=[_draft_out(d, enc) for d in drafts],
        history=[ApprovalOut.model_validate(h, from_attributes=True) for h in history],
        workflow={
            "status": workflow.status,
            "attempts": workflow.attempts,
            "steps": workflow.steps,
            "last_error": workflow.last_error,
        }
        if workflow
        else None,
    )


@router.post("/emails/{email_id}/reprocess", status_code=202)
async def reprocess_email(
    email_id: uuid.UUID, ctx: Admin, session: DbSession, tasks: Tasks
) -> None:
    """Run the AI again for an email that failed, was skipped or was ignored."""
    email = await _email(session, ctx, email_id)
    if email.status not in (
        EmailStatus.FAILED,
        EmailStatus.SKIPPED,
        EmailStatus.IGNORED,
        EmailStatus.RECEIVED,
    ):
        raise ConflictError("Only failed, skipped or ignored emails can be processed again.")
    if email.body_encrypted is None:
        raise ConflictError("The email body is no longer stored (retention period passed).")
    # Start fresh: drop the old classification so the current settings are used.
    cls = (
        await session.scalars(
            select(EmailClassification).where(EmailClassification.email_id == email.id)
        )
    ).one_or_none()
    if cls is not None:
        await session.delete(cls)
    email.status = EmailStatus.RECEIVED
    email.status_reason = "Queued again by you."
    await session.commit()
    tasks.process_email(email.id)


# --- Approval queue -------------------------------------------------------------------------


@router.get("/approvals", response_model=list[QueueItem])
async def approval_queue(
    ctx: Context, session: DbSession, settings: AppSettings
) -> list[QueueItem]:
    enc = Encryptor(settings)
    rows = (
        await session.execute(
            select(EmailDraft, Email, EmailClassification.priority)
            .join(Email, Email.id == EmailDraft.email_id)
            .outerjoin(EmailClassification, EmailClassification.email_id == Email.id)
            .where(
                EmailDraft.organization_id == ctx.organization_id,
                EmailDraft.status.in_([DraftStatus.PENDING_APPROVAL, DraftStatus.SCHEDULED]),
            )
            .order_by(EmailDraft.created_at.desc())
        )
    ).all()
    return [QueueItem(draft=_draft_out(d, enc), email=_summary(e, p)) for d, e, p in rows]


class EditIn(BaseModel):
    subject: str = Field(min_length=1, max_length=1000)
    body: str = Field(min_length=1, max_length=20000)


class ApproveIn(BaseModel):
    subject: str | None = Field(default=None, max_length=1000)
    body: str | None = Field(default=None, max_length=20000)


class RejectIn(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class RegenerateIn(BaseModel):
    guidance: str | None = Field(default=None, max_length=2000)


def _actor(ctx: CurrentContext) -> approvals.Actor:
    return approvals.Actor(ctx.organization_id, ctx.user.id)


@router.put("/drafts/{draft_id}", response_model=DraftOut)
async def edit_draft(
    draft_id: uuid.UUID,
    data: EditIn,
    ctx: Admin,
    session: DbSession,
    settings: AppSettings,
    providers: Providers,
) -> DraftOut:
    enc = Encryptor(settings)
    draft = await approvals.edit(
        session, providers, enc, _actor(ctx), draft_id, subject=data.subject, body=data.body
    )
    return _draft_out(draft, enc)


@router.post("/drafts/{draft_id}/approve")
async def approve_draft(
    request: Request,
    draft_id: uuid.UUID,
    data: ApproveIn,
    ctx: Admin,
    session: DbSession,
    settings: AppSettings,
    providers: Providers,
) -> dict[str, str]:
    result = await approvals.approve(
        session,
        request.app.state.session_factory,
        providers,
        Encryptor(settings),
        _actor(ctx),
        draft_id,
        subject=data.subject,
        body=data.body,
    )
    return {"message": result.message}


@router.post("/drafts/{draft_id}/reject", status_code=204)
async def reject_draft(
    draft_id: uuid.UUID,
    data: RejectIn,
    ctx: Admin,
    session: DbSession,
    settings: AppSettings,
    providers: Providers,
) -> None:
    await approvals.reject(
        session, providers, Encryptor(settings), _actor(ctx), draft_id, data.note
    )


@router.post("/drafts/{draft_id}/cancel", status_code=204)
async def cancel_draft(draft_id: uuid.UUID, ctx: Admin, session: DbSession) -> None:
    await approvals.cancel_scheduled(session, _actor(ctx), draft_id)


@router.post("/drafts/{draft_id}/regenerate", response_model=DraftOut)
async def regenerate_draft(
    draft_id: uuid.UUID,
    data: RegenerateIn,
    ctx: Admin,
    session: DbSession,
    settings: AppSettings,
    providers: Providers,
    llm: LLM,
    embedder: Embedder,
) -> DraftOut:
    enc = Encryptor(settings)
    draft = await approvals.regenerate(
        session, providers, enc, llm, embedder, _actor(ctx), draft_id, data.guidance
    )
    return _draft_out(draft, enc)


# --- Dashboard stats ------------------------------------------------------------------------


class Stats(BaseModel):
    received_7d: int
    replied_7d: int
    auto_sent_7d: int
    awaiting_approval: int
    scheduled: int
    failed: int
    skipped_7d: int
    by_category_7d: dict[str, int]
    by_status_7d: dict[str, int]


@router.get("/stats", response_model=Stats)
async def stats(ctx: Context, session: DbSession) -> Stats:
    since = datetime.now(UTC) - timedelta(days=7)
    org = ctx.organization_id
    by_status = dict(
        (
            await session.execute(
                select(Email.status, func.count())
                .where(Email.organization_id == org, Email.received_at >= since)
                .group_by(Email.status)
            )
        ).all()
    )
    by_category = dict(
        (
            await session.execute(
                select(Email.category_key, func.count())
                .where(
                    Email.organization_id == org,
                    Email.received_at >= since,
                    Email.category_key.is_not(None),
                )
                .group_by(Email.category_key)
            )
        ).all()
    )
    drafts = dict(
        (
            await session.execute(
                select(EmailDraft.status, func.count())
                .where(EmailDraft.organization_id == org)
                .where(
                    EmailDraft.status.in_(
                        [DraftStatus.PENDING_APPROVAL, DraftStatus.SCHEDULED, DraftStatus.FAILED]
                    )
                )
                .group_by(EmailDraft.status)
            )
        ).all()
    )
    auto_sent = await session.scalar(
        select(func.count())
        .select_from(EmailDraft)
        .where(
            EmailDraft.organization_id == org,
            EmailDraft.status == DraftStatus.SENT,
            EmailDraft.sent_at >= since,
            EmailDraft.scheduled_send_at.is_not(None),
        )
    )
    return Stats(
        received_7d=sum(by_status.values()),
        replied_7d=by_status.get(EmailStatus.SENT, 0),
        auto_sent_7d=int(auto_sent or 0),
        awaiting_approval=drafts.get(DraftStatus.PENDING_APPROVAL, 0),
        scheduled=drafts.get(DraftStatus.SCHEDULED, 0),
        failed=by_status.get(EmailStatus.FAILED, 0) + drafts.get(DraftStatus.FAILED, 0),
        skipped_7d=by_status.get(EmailStatus.SKIPPED, 0),
        by_category_7d={str(k): v for k, v in by_category.items()},
        by_status_7d={str(k): v for k, v in by_status.items()},
    )
