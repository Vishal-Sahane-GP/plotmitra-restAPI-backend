"""Request bodies, unchanged from FastAPI's schemas/auth.py"""
import re

from pydantic import BaseModel, Field, StrictBool, field_validator


class SendOTPRequest(BaseModel):
    mobile: str

    @field_validator("mobile")
    @classmethod
    def validate_mobile(cls, v):
        v = re.sub(r"[\s\-]", "", v.strip())
        if not re.fullmatch(r"(\+?91)?[6-9]\d{9}", v):
            raise ValueError("Enter a valid 10-digit Indian mobile number.")
        return v


class VerifyOTPRequest(BaseModel):
    mobile: str
    otp: str


class ResendOTPRequest(BaseModel):
    mobile: str
    retry_type: str = "text"


class RefreshTokenRequest(BaseModel):
    refresh_token: str


class ConsentIn(BaseModel):
    # StrictBool: only a real true/false counts, not "yes" or 1
    terms_accepted: StrictBool
    disclaimer_accepted: StrictBool
    marketing_opt_in: StrictBool | None = None  # left out = keep the earlier choice
    platform: str | None = Field(default=None, max_length=20)


class DeleteAccountRequest(BaseModel):
    otp: str = Field(min_length=4, max_length=10, pattern=r"^[0-9]+$")


# ── Optional profile details (PUT /api/v1/users/profile) ───────────────────────

PROFESSIONS = ("Buyer", "Broker / Agent", "Developer", "Architect", "Lawyer", "Surveyor", "Investor", "Other")
EMAIL_RE = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")


def _blank_to_none(v):
    if v is None:
        return None
    v = str(v).strip()
    return v or None


class ProfileIn(BaseModel):
    """Every field optional; empty text = not given"""

    email: str | None = Field(default=None, max_length=255)
    profession: str | None = Field(default=None, max_length=50)
    company: str | None = Field(default=None, max_length=150)

    @field_validator("email", "profession", "company", mode="before")
    @classmethod
    def blank_to_none(cls, v):
        return _blank_to_none(v)

    @field_validator("email")
    @classmethod
    def validate_email(cls, v):
        if v is not None and not EMAIL_RE.fullmatch(v):
            raise ValueError("Enter a valid email address.")
        return v

    @field_validator("profession")
    @classmethod
    def validate_profession(cls, v):
        if v is not None and v not in PROFESSIONS:
            raise ValueError("Choose a profession from the list.")
        return v
