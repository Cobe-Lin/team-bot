"""Request and response bodies for the auth API."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


def _normalize_email(value: str) -> str:
    return value.strip().lower()


class RegisterRequest(BaseModel):
    """Body of ``POST /api/auth/register``."""

    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(min_length=1, max_length=64)

    _norm = field_validator("email")(_normalize_email)

    @field_validator("display_name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("display_name must not be blank")
        return value


class AdminCreateUserRequest(RegisterRequest):
    """Body of ``POST /api/admin/users``; the account starts verified."""

    is_admin: bool = False


class LoginRequest(BaseModel):
    """Body of ``POST /api/auth/login``."""

    email: EmailStr
    password: str = Field(max_length=128)

    _norm = field_validator("email")(_normalize_email)


class EmailRequest(BaseModel):
    """Body carrying only an email address."""

    email: EmailStr

    _norm = field_validator("email")(_normalize_email)


class VerifyRequest(BaseModel):
    """Body of ``POST /api/auth/verify``."""

    token: str = Field(min_length=1, max_length=256)


class DirectoryUser(BaseModel):
    """A colleague as other members see them, e.g. when inviting to a group."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    display_name: str


class UserOut(BaseModel):
    """Public view of a user."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    display_name: str
    is_admin: bool
    is_verified: bool
    created_at: datetime


class RegisterResponse(BaseModel):
    """Result of registration."""

    user: UserOut
    verification_required: bool


class TokenResponse(BaseModel):
    """An access token plus the user it belongs to.

    The refresh token travels separately in an HttpOnly cookie.
    """

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut
