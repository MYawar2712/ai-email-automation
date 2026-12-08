"""Use cases for the AI configuration: read, save (versioned), restore, interpret, apply."""

import uuid
from typing import Any

import structlog
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.interpreter import interpret_instructions
from app.ai.providers import LLMProvider
from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.modules.ai_config.diff import Change, diff_configs
from app.modules.ai_config.models import ConfigVersion, InstructionProposal
from app.modules.ai_config.operations import (
    ConfigOperation,
    OperationError,
    apply_operations,
    check_operation,
)
from app.modules.ai_config.repository import AiConfigRepository
from app.modules.ai_config.schemas import AiConfig

log = structlog.get_logger(__name__)


class ProposedOperation(BaseModel):
    index: int
    operation: ConfigOperation
    error: str | None  # why it can't be applied to the current configuration, if anything


class ProposalOut(BaseModel):
    id: uuid.UUID
    status: str
    input_text: str
    base_version: int
    summary: str
    operations: list[ProposedOperation]
    questions: list[str]
    conflicts: list[str]
    preview_changes: list[Change]
    applied_version: int | None


class SaveResult(BaseModel):
    version: int
    changes: list[Change]
    config: AiConfig


class AiConfigService:
    def __init__(self, session: AsyncSession, organization_id: uuid.UUID) -> None:
        self.session = session
        self.organization_id = organization_id
        self.repo = AiConfigRepository(session, organization_id)

    async def get(self) -> tuple[AiConfig, int]:
        return await self.repo.load()

    async def save(
        self,
        new_config: AiConfig,
        *,
        base_version: int,
        source: str,
        summary: str,
        user_id: uuid.UUID | None,
    ) -> SaveResult:
        # Lock the profile row (if any) so concurrent saves are serialised.
        await self.repo.get_profile(lock=True)
        current, version = await self.repo.load()
        if base_version != version:
            raise ConflictError(
                "The configuration was changed elsewhere. Reload and try again.",
                code="version_conflict",
            )
        before = current.model_dump(mode="json")
        after = new_config.model_dump(mode="json")
        changes = diff_configs(before, after)
        if not changes and version > 0:
            return SaveResult(version=version, changes=[], config=current)

        new_version = version + 1
        await self.repo.save(new_config, new_version)
        self.session.add(
            ConfigVersion(
                organization_id=self.organization_id,
                version=new_version,
                source=source,
                summary=summary[:500],
                created_by_user_id=user_id,
                snapshot=after,
                diff=[c.model_dump(mode="json") for c in changes],
            )
        )
        await self.session.commit()
        log.info("ai_config.saved", version=new_version, source=source, changes=len(changes))
        return SaveResult(version=new_version, changes=changes, config=new_config)

    async def restore(self, version: int, *, base_version: int, user_id: uuid.UUID) -> SaveResult:
        row = await self.repo.get_version(version)
        if row is None:
            raise NotFoundError(f"Version {version} does not exist.")
        snapshot = AiConfig.model_validate(row.snapshot)
        return await self.save(
            snapshot,
            base_version=base_version,
            source="rollback",
            summary=f"Restored version {version}",
            user_id=user_id,
        )

    # --- interpreter --------------------------------------------------------------------

    async def interpret(self, llm: LLMProvider, text: str, *, user_id: uuid.UUID) -> ProposalOut:
        current, version = await self.repo.load()
        result = await interpret_instructions(llm, current, text)
        proposal = InstructionProposal(
            organization_id=self.organization_id,
            created_by_user_id=user_id,
            input_text=text,
            base_version=version,
            status="pending",
            result=result.model_dump(mode="json"),
        )
        self.session.add(proposal)
        await self.session.commit()
        return self._proposal_out(proposal, current)

    async def get_proposal(self, proposal_id: uuid.UUID) -> ProposalOut:
        proposal = await self._load_proposal(proposal_id)
        current, _ = await self.repo.load()
        return self._proposal_out(proposal, current)

    async def apply_proposal(
        self,
        proposal_id: uuid.UUID,
        selected: list[int],
        *,
        user_id: uuid.UUID,
    ) -> SaveResult:
        proposal = await self._load_proposal(proposal_id, lock=True)
        if proposal.status != "pending":
            raise ConflictError("This proposal was already applied or discarded.")
        raw_ops: list[Any] = list(proposal.result.get("operations", []))  # type: ignore[call-overload]
        ops = [ConfigOperation.model_validate(o) for o in raw_ops]
        if not selected:
            raise AppError("Select at least one change to apply.", code="nothing_selected")
        if any(i < 0 or i >= len(ops) for i in selected):
            raise AppError("Unknown change selected.", code="bad_selection")
        chosen = [ops[i] for i in sorted(set(selected))]

        current, version = await self.repo.load()
        try:
            new_config = apply_operations(current, chosen)
        except OperationError as exc:
            raise AppError(str(exc), code="invalid_change") from exc
        summary = "; ".join(op.summary for op in chosen)
        result = await self.save(
            new_config,
            base_version=version,
            source="interpreter",
            summary=summary,
            user_id=user_id,
        )
        proposal.status = "applied"
        proposal.applied_version = result.version
        await self.session.commit()
        return result

    async def discard_proposal(self, proposal_id: uuid.UUID) -> None:
        proposal = await self._load_proposal(proposal_id, lock=True)
        if proposal.status == "pending":
            proposal.status = "discarded"
            await self.session.commit()

    async def _load_proposal(
        self, proposal_id: uuid.UUID, *, lock: bool = False
    ) -> InstructionProposal:
        stmt = select(InstructionProposal).where(
            InstructionProposal.id == proposal_id,
            InstructionProposal.organization_id == self.organization_id,
        )
        if lock:
            stmt = stmt.with_for_update()
        proposal = (await self.session.scalars(stmt)).one_or_none()
        if proposal is None:
            raise NotFoundError("Proposal not found.")
        return proposal

    def _proposal_out(self, proposal: InstructionProposal, current: AiConfig) -> ProposalOut:
        result: dict[str, Any] = dict(proposal.result)
        ops = [ConfigOperation.model_validate(o) for o in result.get("operations", [])]
        proposed = [
            ProposedOperation(index=i, operation=op, error=check_operation(current, op))
            for i, op in enumerate(ops)
        ]
        valid_ops = [p.operation for p in proposed if p.error is None]
        try:
            preview = diff_configs(
                current.model_dump(mode="json"),
                apply_operations(current, valid_ops).model_dump(mode="json"),
            )
        except OperationError:
            preview = []
        return ProposalOut(
            id=proposal.id,
            status=proposal.status,
            input_text=proposal.input_text,
            base_version=proposal.base_version,
            summary=str(result.get("summary", "")),
            operations=proposed,
            questions=list(result.get("questions", [])),
            conflicts=list(result.get("conflicts", [])),
            preview_changes=preview,
            applied_version=proposal.applied_version,
        )
