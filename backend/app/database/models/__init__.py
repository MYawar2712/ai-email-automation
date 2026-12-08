"""Import every ORM model module here so Alembic autogenerate can see it."""

from app.modules.ai_config.models import (
    BlockedPhraseRow,
    BusinessRuleRow,
    CommunicationPreference,
    CompanyProfile,
    ConfigVersion,
    CustomInstructionRow,
    EmailCategoryRow,
    InstructionProposal,
    ProductServiceRow,
)
from app.modules.auth.models import RefreshToken
from app.modules.automation.models import AuditLog, AutomationRule, AutomationSettings
from app.modules.email_accounts.models import EmailAccount, OAuthCredential
from app.modules.emails.models import (
    Approval,
    Email,
    EmailClassification,
    EmailDraft,
    EmailThread,
    ProcessedEvent,
    WorkflowExecution,
)
from app.modules.knowledge_base.models import KnowledgeChunk, KnowledgeDocument
from app.modules.organizations.models import Organization, OrganizationMember, OrganizationRole
from app.modules.users.models import User

__all__ = [
    "Approval",
    "AuditLog",
    "AutomationRule",
    "AutomationSettings",
    "BlockedPhraseRow",
    "BusinessRuleRow",
    "CommunicationPreference",
    "CompanyProfile",
    "ConfigVersion",
    "CustomInstructionRow",
    "Email",
    "EmailAccount",
    "EmailCategoryRow",
    "EmailClassification",
    "EmailDraft",
    "EmailThread",
    "InstructionProposal",
    "KnowledgeChunk",
    "KnowledgeDocument",
    "OAuthCredential",
    "Organization",
    "OrganizationMember",
    "OrganizationRole",
    "ProcessedEvent",
    "ProductServiceRow",
    "RefreshToken",
    "User",
    "WorkflowExecution",
]
