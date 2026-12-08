"""AI configuration: profile, versions, natural-language instructions and the "Try it" preview."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from app.ai.classifier import classify_email
from app.ai.providers import LLMProvider
from app.ai.response_generation import generate_reply
from app.ai.schemas import Classification, EmailForAI
from app.api.dependencies import (
    Context,
    CurrentContext,
    DbSession,
    get_llm,
    require_roles,
)
from app.modules.ai_config.diff import Change
from app.modules.ai_config.schemas import AiConfig
from app.modules.ai_config.service import AiConfigService, ProposalOut, SaveResult
from app.modules.organizations.models import OrganizationRole
from app.modules.validation.blocked_phrases import find_blocked_phrases

router = APIRouter(prefix="/ai-config", tags=["ai-config"])

Editor = Annotated[
    CurrentContext, Depends(require_roles(OrganizationRole.OWNER, OrganizationRole.ADMIN))
]
LLM = Annotated[LLMProvider, Depends(get_llm)]


class ConfigOut(BaseModel):
    version: int
    config: AiConfig


class ConfigSave(BaseModel):
    base_version: int
    config: AiConfig
    summary: str = Field(default="Manual edit", max_length=500)


class VersionOut(BaseModel):
    version: int
    source: str
    summary: str
    created_at: datetime
    changes: list[Change]


class InterpretRequest(BaseModel):
    text: str = Field(min_length=3, max_length=8000)


class ApplyRequest(BaseModel):
    selected: list[int] = Field(max_length=200)


class RestoreRequest(BaseModel):
    base_version: int


class PreviewRequest(BaseModel):
    sender_name: str = Field(default="Sample Sender", max_length=200)
    sender_email: str = Field(default="sender@example.com", max_length=320)
    subject: str = Field(default="", max_length=500)
    body: str = Field(min_length=1, max_length=20000)


class PreviewOut(BaseModel):
    classification: Classification
    subject: str
    body: str
    missing_information: list[str]
    blocked_phrases_found: list[str]


def _service(ctx: CurrentContext, session: DbSession) -> AiConfigService:
    return AiConfigService(session, ctx.organization_id)


@router.get("", response_model=ConfigOut)
async def get_config(ctx: Context, session: DbSession) -> ConfigOut:
    config, version = await _service(ctx, session).get()
    return ConfigOut(version=version, config=config)


@router.put("", response_model=SaveResult)
async def save_config(data: ConfigSave, ctx: Editor, session: DbSession) -> SaveResult:
    return await _service(ctx, session).save(
        data.config,
        base_version=data.base_version,
        source="manual",
        summary=data.summary,
        user_id=ctx.user.id,
    )


@router.get("/versions", response_model=list[VersionOut])
async def list_versions(ctx: Context, session: DbSession) -> list[VersionOut]:
    rows = await _service(ctx, session).repo.list_versions()
    return [
        VersionOut(
            version=r.version,
            source=r.source,
            summary=r.summary,
            created_at=r.created_at,
            changes=[Change.model_validate(c) for c in r.diff],
        )
        for r in rows
    ]


@router.post("/versions/{version}/restore", response_model=SaveResult)
async def restore_version(
    version: int, data: RestoreRequest, ctx: Editor, session: DbSession
) -> SaveResult:
    return await _service(ctx, session).restore(
        version, base_version=data.base_version, user_id=ctx.user.id
    )


@router.post("/interpret", response_model=ProposalOut, status_code=status.HTTP_201_CREATED)
async def interpret(
    data: InterpretRequest, ctx: Editor, session: DbSession, llm: LLM
) -> ProposalOut:
    return await _service(ctx, session).interpret(llm, data.text, user_id=ctx.user.id)


@router.get("/proposals/{proposal_id}", response_model=ProposalOut)
async def get_proposal(proposal_id: uuid.UUID, ctx: Context, session: DbSession) -> ProposalOut:
    return await _service(ctx, session).get_proposal(proposal_id)


@router.post("/proposals/{proposal_id}/apply", response_model=SaveResult)
async def apply_proposal(
    proposal_id: uuid.UUID, data: ApplyRequest, ctx: Editor, session: DbSession
) -> SaveResult:
    return await _service(ctx, session).apply_proposal(
        proposal_id, data.selected, user_id=ctx.user.id
    )


@router.post("/proposals/{proposal_id}/discard", status_code=status.HTTP_204_NO_CONTENT)
async def discard_proposal(proposal_id: uuid.UUID, ctx: Editor, session: DbSession) -> None:
    await _service(ctx, session).discard_proposal(proposal_id)


@router.post("/preview", response_model=PreviewOut)
async def preview(data: PreviewRequest, ctx: Context, session: DbSession, llm: LLM) -> PreviewOut:
    """Try the current configuration on a sample email. Nothing is stored or sent."""
    config, _ = await _service(ctx, session).get()
    email = EmailForAI(
        sender_name=data.sender_name,
        sender_email=data.sender_email,
        subject=data.subject,
        body=data.body,
    )
    classification = await classify_email(llm, config, email)
    reply = await generate_reply(llm, config, email, classification, knowledge=[])
    return PreviewOut(
        classification=classification,
        subject=reply.subject,
        body=reply.body,
        missing_information=reply.missing_information,
        blocked_phrases_found=find_blocked_phrases(reply.body, config.blocked_phrases),
    )
