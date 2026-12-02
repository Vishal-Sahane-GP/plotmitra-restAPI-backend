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
