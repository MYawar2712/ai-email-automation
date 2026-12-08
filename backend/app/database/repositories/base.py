"""Tenant-scoped repository base.

Every query for organization-owned data goes through a repository bound to one organization.
There is no way to construct one without an organization_id, and every read and write is filtered
by it, so a missing `WHERE organization_id = …` cannot happen by accident.
"""

import uuid
from collections.abc import Sequence
from typing import Any, ClassVar, Protocol

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute


class _OrgOwned(Protocol):
    id: Any
    organization_id: Any


class OrgScopedRepository[ModelT: _OrgOwned]:
    model: ClassVar[type[Any]]

    def __init__(self, session: AsyncSession, organization_id: uuid.UUID) -> None:
        self.session = session
        self.organization_id = organization_id

    def _org_column(self) -> InstrumentedAttribute[uuid.UUID]:
        column: InstrumentedAttribute[uuid.UUID] = self.model.organization_id
        return column

    def scoped_select(self) -> Select[Any]:
        return select(self.model).where(self._org_column() == self.organization_id)

    async def get(self, entity_id: uuid.UUID) -> ModelT | None:
        stmt = self.scoped_select().where(self.model.id == entity_id)
        entity: ModelT | None = (await self.session.scalars(stmt)).one_or_none()
        return entity

    async def list(self) -> Sequence[ModelT]:
        entities: Sequence[ModelT] = (await self.session.scalars(self.scoped_select())).all()
        return entities

    def add(self, entity: ModelT) -> ModelT:
        if entity.organization_id is None:
            entity.organization_id = self.organization_id
        elif entity.organization_id != self.organization_id:
            raise PermissionError("Entity belongs to a different organization")
        self.session.add(entity)
        return entity
