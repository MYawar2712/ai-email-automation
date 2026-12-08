"""Load and save the AiConfig document to/from its normalized tables (one organization)."""

import uuid
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ai_config.models import (
    BlockedPhraseRow,
    BusinessRuleRow,
    CommunicationPreference,
    CompanyProfile,
    ConfigVersion,
    CustomInstructionRow,
    EmailCategoryRow,
    ProductServiceRow,
)
from app.modules.ai_config.schemas import (
    AiConfig,
    BusinessRule,
    Communication,
    CompanyInfo,
    EmailCategory,
    ProductService,
    default_config,
)

_CHILD_TABLES: list[Any] = [
    ProductServiceRow,
    EmailCategoryRow,
    BusinessRuleRow,
    BlockedPhraseRow,
    CustomInstructionRow,
]


class AiConfigRepository:
    def __init__(self, session: AsyncSession, organization_id: uuid.UUID) -> None:
        self.session = session
        self.organization_id = organization_id

    def _rows(self, model: Any) -> Any:
        return (
            select(model)
            .where(model.organization_id == self.organization_id)
            .order_by(model.position)
        )

    async def get_profile(self, *, lock: bool = False) -> CompanyProfile | None:
        stmt = select(CompanyProfile).where(CompanyProfile.organization_id == self.organization_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.session.scalars(stmt)).one_or_none()

    async def load(self) -> tuple[AiConfig, int]:
        """Return the current configuration and its version (0 = never saved, defaults)."""
        profile = await self.get_profile()
        if profile is None:
            return default_config(), 0
        comm = (
            await self.session.scalars(
                select(CommunicationPreference).where(
                    CommunicationPreference.organization_id == self.organization_id
                )
            )
        ).one()
        products = (await self.session.scalars(self._rows(ProductServiceRow))).all()
        categories = (await self.session.scalars(self._rows(EmailCategoryRow))).all()
        rules = (await self.session.scalars(self._rows(BusinessRuleRow))).all()
        phrases = (await self.session.scalars(self._rows(BlockedPhraseRow))).all()
        instructions = (await self.session.scalars(self._rows(CustomInstructionRow))).all()
        config = AiConfig(
            company=CompanyInfo(
                company_name=profile.company_name,
                industry=profile.industry,
                business_type=profile.business_type,
                description=profile.description,
                target_audience=profile.target_audience,
                website=profile.website,
            ),
            products=[
                ProductService(id=str(p.id), name=p.name, description=p.description)
                for p in products
            ],
            communication=Communication.model_validate(
                {f: getattr(comm, f) for f in Communication.model_fields}
            ),
            categories=[
                EmailCategory.model_validate({f: getattr(c, f) for f in EmailCategory.model_fields})
                for c in categories
            ],
            rules=[
                BusinessRule(id=str(r.id), kind=r.kind, text=r.text, category_key=r.category_key)
                for r in rules
            ],
            blocked_phrases=[p.phrase for p in phrases],
            instructions=[i.text for i in instructions],
        )
        return config, profile.current_version

    async def save(self, config: AiConfig, version: int) -> None:
        """Replace the stored configuration with `config` (caller holds the profile lock)."""
        org = self.organization_id
        profile = await self.get_profile(lock=True)
        if profile is None:
            profile = CompanyProfile(organization_id=org)
            self.session.add(profile)
            self.session.add(
                CommunicationPreference(organization_id=org, **config.communication.model_dump())
            )
        else:
            comm = (
                await self.session.scalars(
                    select(CommunicationPreference).where(
                        CommunicationPreference.organization_id == org
                    )
                )
            ).one()
            for field, value in config.communication.model_dump().items():
                setattr(comm, field, value)
        for field, value in config.company.model_dump().items():
            setattr(profile, field, value)
        profile.current_version = version

        for table in _CHILD_TABLES:
            await self.session.execute(delete(table).where(table.organization_id == org))
        self.session.add_all(
            [
                ProductServiceRow(
                    id=uuid.UUID(p.id),
                    organization_id=org,
                    name=p.name,
                    description=p.description,
                    position=i,
                )
                for i, p in enumerate(config.products)
            ]
            + [
                EmailCategoryRow(organization_id=org, position=i, **c.model_dump())
                for i, c in enumerate(config.categories)
            ]
            + [
                BusinessRuleRow(
                    id=uuid.UUID(r.id),
                    organization_id=org,
                    kind=r.kind,
                    text=r.text,
                    category_key=r.category_key,
                    position=i,
                )
                for i, r in enumerate(config.rules)
            ]
            + [
                BlockedPhraseRow(organization_id=org, phrase=p, position=i)
                for i, p in enumerate(config.blocked_phrases)
            ]
            + [
                CustomInstructionRow(organization_id=org, text=t, position=i)
                for i, t in enumerate(config.instructions)
            ]
        )
        await self.session.flush()

    async def list_versions(self, limit: int = 100) -> list[ConfigVersion]:
        stmt = (
            select(ConfigVersion)
            .where(ConfigVersion.organization_id == self.organization_id)
            .order_by(ConfigVersion.version.desc())
            .limit(limit)
        )
        return list((await self.session.scalars(stmt)).all())

    async def get_version(self, version: int) -> ConfigVersion | None:
        stmt = select(ConfigVersion).where(
            ConfigVersion.organization_id == self.organization_id,
            ConfigVersion.version == version,
        )
        return (await self.session.scalars(stmt)).one_or_none()
