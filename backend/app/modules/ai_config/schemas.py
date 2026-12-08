"""The organization's AI configuration ("Company Intelligence Profile") as one validated document.

It is persisted across normalized tables (see models.py) and snapshotted as JSON for every
version. Everything the AI knows about how to write for this company comes from here.
"""

import enum
import re
import uuid
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Tone(enum.StrEnum):
    FORMAL = "formal"
    PROFESSIONAL = "professional"
    FRIENDLY_PROFESSIONAL = "friendly_professional"
    INFORMAL = "informal"
    EMPATHETIC = "empathetic"
    TECHNICAL = "technical"
    PERSUASIVE = "persuasive"


class ResponseLength(enum.StrEnum):
    SHORT = "short"
    MEDIUM = "medium"
    DETAILED = "detailed"


class LanguageMode(enum.StrEnum):
    MATCH_SENDER = "match_sender"
    FIXED = "fixed"


class RuleKind(enum.StrEnum):
    ALWAYS = "always"
    NEVER = "never"
    PREFER = "prefer"


Text200 = Annotated[str, Field(max_length=200)]
Text2000 = Annotated[str, Field(max_length=2000)]
Text5000 = Annotated[str, Field(max_length=5000)]
CategoryKey = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,49}$")]


def new_id() -> str:
    return str(uuid.uuid4())


class _Base(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid", validate_assignment=True)


class CompanyInfo(_Base):
    company_name: Text200 = ""
    industry: Text200 = ""
    business_type: Text200 = ""
    description: Text5000 = ""
    target_audience: Text2000 = ""
    website: Text200 = ""


class ProductService(_Base):
    id: str = Field(default_factory=new_id)
    name: Annotated[str, Field(min_length=1, max_length=200)]
    description: Text2000 = ""


class Communication(_Base):
    tone: Tone = Tone.PROFESSIONAL
    response_length: ResponseLength = ResponseLength.MEDIUM
    greeting: Text200 = ""
    sign_off: Text200 = ""
    signature: Text2000 = ""
    avoid_jargon: bool = True
    use_emojis: bool = False
    language_mode: LanguageMode = LanguageMode.MATCH_SENDER
    fixed_language: Text200 = "English"


class EmailCategory(_Base):
    key: CategoryKey
    name: Annotated[str, Field(min_length=1, max_length=100)]
    description: Text2000 = ""
    is_default: bool = False
    enabled: bool = True
    tone_override: Tone | None = None
    length_override: ResponseLength | None = None
    instructions: Text2000 = ""


class BusinessRule(_Base):
    id: str = Field(default_factory=new_id)
    kind: RuleKind
    text: Annotated[str, Field(min_length=1, max_length=1000)]
    category_key: CategoryKey | None = None


class AiConfig(_Base):
    company: CompanyInfo = Field(default_factory=CompanyInfo)
    products: list[ProductService] = Field(default_factory=list, max_length=200)
    communication: Communication = Field(default_factory=Communication)
    categories: list[EmailCategory] = Field(default_factory=list, max_length=100)
    rules: list[BusinessRule] = Field(default_factory=list, max_length=300)
    blocked_phrases: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(
        default_factory=list, max_length=300
    )
    instructions: list[Annotated[str, Field(min_length=1, max_length=2000)]] = Field(
        default_factory=list, max_length=100
    )

    @field_validator("blocked_phrases", "instructions")
    @classmethod
    def _dedupe(cls, values: list[str]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for v in values:
            if v.lower() not in seen:
                seen.add(v.lower())
                out.append(v)
        return out

    @model_validator(mode="after")
    def _check_references(self) -> "AiConfig":
        keys = [c.key for c in self.categories]
        if len(keys) != len(set(keys)):
            raise ValueError("category keys must be unique")
        known = set(keys)
        for rule in self.rules:
            if rule.category_key is not None and rule.category_key not in known:
                raise ValueError(f"rule refers to unknown category '{rule.category_key}'")
        return self

    def category(self, key: str) -> EmailCategory | None:
        return next((c for c in self.categories if c.key == key), None)


DEFAULT_CATEGORIES: list[tuple[str, str, str]] = [
    ("sales_inquiry", "Sales inquiries", "Prospects asking about products or services."),
    ("pricing_inquiry", "Pricing inquiries", "Questions about prices, quotes or packages."),
    ("customer_support", "Customer support", "Existing customers needing help."),
    ("complaint", "Complaints", "Dissatisfied customers or escalations."),
    ("partnership", "Partnership inquiries", "Proposals to partner or collaborate."),
    ("business_development", "Business development", "Vendor pitches and BD outreach."),
    ("meeting_request", "Meeting requests", "Requests to schedule a call or meeting."),
    ("recruitment", "Recruitment", "Job applications and recruiter emails."),
    ("invoices_payments", "Invoices and payments", "Billing, invoices and payment matters."),
    ("general", "General business", "Other legitimate business communication."),
    ("other", "Other", "Anything that fits no other category."),
]


def default_config() -> AiConfig:
    return AiConfig(
        categories=[
            EmailCategory(key=k, name=n, description=d, is_default=True)
            for k, n, d in DEFAULT_CATEGORIES
        ]
    )


def slugify_category(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    if not slug or not slug[0].isalpha():
        slug = f"c_{slug}"
    return slug[:50]
