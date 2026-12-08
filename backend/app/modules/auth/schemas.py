import uuid

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.modules.organizations.models import OrganizationRole


def _normalise_email(value: str) -> str:
    return value.strip().lower()


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)
    full_name: str = Field(min_length=1, max_length=200)
    organization_name: str = Field(min_length=1, max_length=200)

    _norm_email = field_validator("email")(_normalise_email)

    @field_validator("full_name", "organization_name")
    @classmethod
    def _strip(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be blank")
        return stripped


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)

    _norm_email = field_validator("email")(_normalise_email)


class RegistrationStatus(BaseModel):
    open: bool


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str


class OrganizationOut(BaseModel):
    id: uuid.UUID
    name: str


class MeResponse(BaseModel):
    user: UserOut
    organization: OrganizationOut
    role: OrganizationRole
