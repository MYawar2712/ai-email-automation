"""MailPrint: personal writing-style learning. Works alongside the manual AI settings;
values the owner sets anywhere always win over what MailPrint learns."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from app.api.dependencies import (
    LLM,
    AppSettings,
    Context,
    CurrentContext,
    DbSession,
    Embedder,
    Tasks,
    require_roles,
)
from app.core.crypto import Encryptor
from app.core.exceptions import ConflictError
from app.modules.mailprint import calibration, service
from app.modules.mailprint import suggestions as suggestion_ops
from app.modules.mailprint.models import ANY_LANGUAGE, BASE_CONTEXT, MailPrintStatus
from app.modules.organizations.models import OrganizationRole

router = APIRouter(prefix="/mailprint", tags=["mailprint"])

Editor = Annotated[
    CurrentContext, Depends(require_roles(OrganizationRole.OWNER, OrganizationRole.ADMIN))
]


class SettingsIn(BaseModel):
    lookback_days: int | None = Field(default=None, ge=30, le=730)
    max_backfill: int | None = Field(default=None, ge=50, le=5000)
    excluded_domains: list[str] | None = Field(default=None, max_length=200)
    excluded_contacts: list[str] | None = Field(default=None, max_length=500)
    excluded_keywords: list[str] | None = Field(default=None, max_length=200)
    auto_apply_mode: Literal["off", "low_risk"] | None = None
    example_redaction: Literal["cross_recipient", "always", "never"] | None = None
    paused: bool | None = None


class EnableIn(SettingsIn):
    consent: Literal[True]


class FieldIn(BaseModel):
    value: Any
    context_key: str = BASE_CONTEXT


class LockIn(BaseModel):
    locked: bool
    context_key: str = BASE_CONTEXT


class RestoreIn(BaseModel):
    context_key: str = BASE_CONTEXT
    language: str = ANY_LANGUAGE


class QuizIn(BaseModel):
    answers: dict[str, Literal["a", "b", "either"]]


class SamplesIn(BaseModel):
    samples: list[Annotated[str, Field(min_length=20, max_length=20000)]] = Field(
        min_length=1, max_length=20
    )


class RelationshipIn(BaseModel):
    relationship: str


class SuggestionOut(BaseModel):
    id: uuid.UUID
    kind: str
    title: str
    rationale: str
    path: str
    context_key: str
    value: Any
    previous: Any
    risk: str
    status: str
    evidence: dict[str, Any]
    created_at: datetime
    applied_at: datetime | None


class VersionOut(BaseModel):
    context_key: str
    language: str
    version: int
    source: str
    summary: str
    changes: list[dict[str, Any]]
    created_at: datetime


class ContactOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    relationship: str
    relationship_source: str
    sent_count: int
    received_count: int
    last_contact_at: datetime | None


class SentOut(BaseModel):
    id: uuid.UUID
    subject: str
    recipients: list[str]
    source: str
    context_key: str
    language: str
    word_count: int
    eligible: bool
    exclusion_reason: str | None
    sent_at: datetime


@router.get("")
async def get_overview(ctx: Context, session: DbSession) -> dict[str, Any]:
    account = await service.current_account(session, ctx.organization_id)
    result = await service.overview(session, account)
    await session.commit()  # settings row may have been created
    return result


@router.post("/enable", status_code=status.HTTP_202_ACCEPTED)
async def enable(data: EnableIn, ctx: Editor, session: DbSession, tasks: Tasks) -> dict[str, str]:
    account = await service.current_account(session, ctx.organization_id)
    await service.enable(session, account, data.model_dump(exclude={"consent"}))
    await session.commit()
    tasks.mailprint_backfill(account.id)
    return {"status": MailPrintStatus.SCANNING}


@router.patch("/settings")
async def update_settings(data: SettingsIn, ctx: Editor, session: DbSession) -> dict[str, str]:
    account = await service.current_account(session, ctx.organization_id)
    await service.update_settings(session, account, data.model_dump(exclude_none=True))
    await session.commit()
    return {"status": "saved"}


@router.post("/rescan", status_code=status.HTTP_202_ACCEPTED)
async def rescan(ctx: Editor, session: DbSession, tasks: Tasks) -> dict[str, str]:
    account = await service.current_account(session, ctx.organization_id)
    row = await service.settings_for(session, account)
    if not row.enabled:
        raise ConflictError("Switch MailPrint on first.")
    await service.start_scan(session, account, row)
    await session.commit()
    tasks.mailprint_backfill(account.id)
    return {"status": MailPrintStatus.SCANNING}


@router.post("/rebuild", status_code=status.HTTP_202_ACCEPTED)
async def rebuild(ctx: Editor, session: DbSession, tasks: Tasks) -> dict[str, str]:
    account = await service.current_account(session, ctx.organization_id)
    row = await service.settings_for(session, account)
    if not row.enabled:
        raise ConflictError("Switch MailPrint on first.")
    tasks.mailprint_build(account.id, "manual")
    return {"status": MailPrintStatus.BUILDING}


@router.post("/reset")
async def reset(ctx: Editor, session: DbSession) -> dict[str, str]:
    account = await service.current_account(session, ctx.organization_id)
    await service.reset(session, account)
    await session.commit()
    return {"status": "reset"}


@router.post("/disable")
async def disable(ctx: Editor, session: DbSession) -> dict[str, str]:
    """Switch off and delete everything MailPrint stored for this mailbox."""
    account = await service.current_account(session, ctx.organization_id)
    await service.disable(session, account)
    await session.commit()
    return {"status": MailPrintStatus.OFF}


@router.put("/profile/fields/{path}")
async def set_field(path: str, data: FieldIn, ctx: Editor, session: DbSession) -> dict[str, str]:
    account = await service.current_account(session, ctx.organization_id)
    await service.set_field(
        session, account, path, data.value, context_key=data.context_key, user_id=ctx.user.id
    )
    await session.commit()
    return {"status": "saved"}


@router.post("/profile/fields/{path}/lock")
async def lock_field(path: str, data: LockIn, ctx: Editor, session: DbSession) -> dict[str, str]:
    account = await service.current_account(session, ctx.organization_id)
    await service.set_lock(
        session, account, path, data.locked, context_key=data.context_key, user_id=ctx.user.id
    )
    await session.commit()
    return {"status": "saved"}


@router.post("/profile/manage-all")
async def manage_all(ctx: Editor, session: DbSession) -> dict[str, str]:
    account = await service.current_account(session, ctx.organization_id)
    await service.manage_all(session, account, ctx.user.id)
    await session.commit()
    return {"status": "saved"}


@router.get("/versions", response_model=list[VersionOut])
async def list_versions(ctx: Context, session: DbSession) -> list[VersionOut]:
    account = await service.current_account(session, ctx.organization_id)
    return [
        VersionOut(
            context_key=v.context_key,
            language=v.language,
            version=v.version,
            source=v.source,
            summary=v.summary,
            changes=list(v.diff),
            created_at=v.created_at,
        )
        for v in await service.versions(session, account)
    ]


@router.post("/versions/{version}/restore")
async def restore_version(
    version: int, data: RestoreIn, ctx: Editor, session: DbSession
) -> dict[str, str]:
    account = await service.current_account(session, ctx.organization_id)
    await service.restore_version(
        session,
        account,
        version,
        context_key=data.context_key,
        language=data.language,
        user_id=ctx.user.id,
    )
    await session.commit()
    return {"status": "restored"}


def _suggestion_out(row: Any) -> SuggestionOut:
    return SuggestionOut(
        id=row.id,
        kind=row.kind,
        title=row.title,
        rationale=row.rationale,
        path=row.path,
        context_key=row.context_key,
        value=row.value,
        previous=row.previous,
        risk=row.risk,
        status=row.status,
        evidence={k: v for k, v in row.evidence.items() if k != "observations"},
        created_at=row.created_at,
        applied_at=row.applied_at,
    )


@router.get("/suggestions", response_model=list[SuggestionOut])
async def list_suggestions(ctx: Context, session: DbSession) -> list[SuggestionOut]:
    account = await service.current_account(session, ctx.organization_id)
    return [_suggestion_out(r) for r in await service.list_suggestions(session, account)]


@router.post("/suggestions/{suggestion_id}/{action}", response_model=SuggestionOut)
async def act_on_suggestion(
    suggestion_id: uuid.UUID,
    action: Literal["apply", "dismiss", "revert"],
    ctx: Editor,
    session: DbSession,
) -> SuggestionOut:
    account = await service.current_account(session, ctx.organization_id)
    row = await suggestion_ops.get(session, account.id, suggestion_id)
    if action == "apply":
        await suggestion_ops.apply(session, account, row, user_id=ctx.user.id)
    elif action == "dismiss":
        suggestion_ops.dismiss(row)
    else:
        await suggestion_ops.revert(session, account, row, user_id=ctx.user.id)
    await session.commit()
    await session.refresh(row)
    return _suggestion_out(row)


@router.get("/calibration")
async def get_quiz(ctx: Context, llm: LLM) -> list[dict[str, str]]:
    return await calibration.quiz(llm)


@router.post("/calibration")
async def submit_quiz(data: QuizIn, ctx: Editor, session: DbSession) -> dict[str, int]:
    account = await service.current_account(session, ctx.organization_id)
    changed = await service.submit_quiz(session, account, data.answers, ctx.user.id)
    await session.commit()
    return {"changed": changed}


@router.post("/samples")
async def add_samples(
    data: SamplesIn,
    ctx: Editor,
    session: DbSession,
    settings: AppSettings,
    tasks: Tasks,
    embedder: Embedder,
) -> dict[str, int]:
    account = await service.current_account(session, ctx.organization_id)
    row = await service.settings_for(session, account)
    if not row.enabled:
        raise ConflictError("Switch MailPrint on first.")
    added = await service.add_samples(session, Encryptor(settings), account, data.samples)
    await session.commit()
    if added:
        tasks.mailprint_build(account.id, "samples")
    return {"added": added}


@router.get("/contacts", response_model=list[ContactOut])
async def list_contacts(ctx: Context, session: DbSession) -> list[ContactOut]:
    account = await service.current_account(session, ctx.organization_id)
    return [
        ContactOut(
            id=c.id,
            email=c.email,
            display_name=c.display_name,
            relationship=c.relationship,
            relationship_source=c.relationship_source,
            sent_count=c.sent_count,
            received_count=c.received_count,
            last_contact_at=c.last_contact_at,
        )
        for c in await service.contacts(session, account)
    ]


@router.put("/contacts/{contact_id}", response_model=dict[str, str])
async def set_relationship(
    contact_id: uuid.UUID, data: RelationshipIn, ctx: Editor, session: DbSession
) -> dict[str, str]:
    account = await service.current_account(session, ctx.organization_id)
    contact = await service.set_relationship(session, account, contact_id, data.relationship)
    await session.commit()
    return {"relationship": contact.relationship}


@router.get("/emails", response_model=list[SentOut])
async def learned_emails(ctx: Context, session: DbSession) -> list[SentOut]:
    account = await service.current_account(session, ctx.organization_id)
    return [
        SentOut(
            id=m.id,
            subject=m.subject,
            recipients=m.recipients[:5],
            source=m.source,
            context_key=m.context_key,
            language=m.language,
            word_count=m.word_count,
            eligible=m.eligible,
            exclusion_reason=m.exclusion_reason,
            sent_at=m.sent_at,
        )
        for m in await service.learned_emails(session, account)
    ]


@router.post("/emails/{sent_id}/exclude")
async def exclude_email(sent_id: uuid.UUID, ctx: Editor, session: DbSession) -> dict[str, str]:
    account = await service.current_account(session, ctx.organization_id)
    await service.exclude_email(session, account, sent_id)
    await session.commit()
    return {"status": "excluded"}
