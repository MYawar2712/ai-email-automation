from collections.abc import Sequence

from sqlalchemy import select

from app.database.repositories.base import OrgScopedRepository
from app.modules.organizations.models import OrganizationMember, OrganizationRole
from app.modules.users.models import User


class MemberRepository(OrgScopedRepository[OrganizationMember]):
    model = OrganizationMember

    async def list_with_users(self) -> Sequence[tuple[User, OrganizationRole]]:
        stmt = (
            select(User, OrganizationMember.role)
            .join(OrganizationMember, OrganizationMember.user_id == User.id)
            .where(OrganizationMember.organization_id == self.organization_id)
            .order_by(OrganizationMember.created_at)
        )
        return [(u, r) for u, r in (await self.session.execute(stmt)).all()]
