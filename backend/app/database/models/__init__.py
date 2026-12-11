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
    DraftRevision,
    Email,
    EmailClassification,
    EmailDraft,
    EmailThread,
    ProcessedEvent,
    WorkflowExecution,
)
from app.modules.knowledge_base.models import KnowledgeChunk, KnowledgeDocument
from app.modules.mailprint.models import (
    BackfillJob,
    Contact,
    EditObservation,
    FeedbackEvent,
    MailPrintSettings,
    SentMessage,
    StyleExample,
    StyleProfile,
    StyleProfileVersion,
    Suggestion,
)
from app.modules.organizations.models import Organization, OrganizationMember, OrganizationRole
from app.modules.users.models import User

__all__ = [
    "Approval",
    "AuditLog",
    "AutomationRule",
    "AutomationSettings",
    "BackfillJob",
    "BlockedPhraseRow",
    "BusinessRuleRow",
    "CommunicationPreference",
    "CompanyProfile",
    "ConfigVersion",
    "Contact",
    "CustomInstructionRow",
    "DraftRevision",
    "EditObservation",
    "Email",
    "EmailAccount",
    "EmailCategoryRow",
    "EmailClassification",
    "EmailDraft",
    "EmailThread",
    "FeedbackEvent",
    "InstructionProposal",
    "KnowledgeChunk",
    "KnowledgeDocument",
    "MailPrintSettings",
    "OAuthCredential",
    "Organization",
    "OrganizationMember",
    "OrganizationRole",
    "ProcessedEvent",
    "ProductServiceRow",
    "RefreshToken",
    "SentMessage",
    "StyleExample",
    "StyleProfile",
    "StyleProfileVersion",
    "Suggestion",
    "User",
    "WorkflowExecution",
]
