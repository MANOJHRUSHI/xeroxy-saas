from datetime import datetime
from typing import Optional
import uuid

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.core.security import validate_password_byte_length
from app.models.enums import UserRole


class CustomerRegisterRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    email: EmailStr
    mobile: Optional[str] = Field(default=None, min_length=8, max_length=20)
    password: str = Field(..., min_length=8, max_length=72)

    @field_validator("password")
    @classmethod
    def check_password_bytes(cls, value: str) -> str:
        return validate_password_byte_length(value)


class ShopRegisterRequest(BaseModel):
    shop_name: str = Field(..., min_length=2, max_length=160)
    owner_name: str = Field(..., min_length=2, max_length=120)
    mobile: str = Field(..., min_length=8, max_length=20)
    email: EmailStr
    address: str = Field(..., min_length=5, max_length=500)
    password: str = Field(..., min_length=8, max_length=72)
    supports_a3: bool = False
    supports_color: bool = True
    supports_duplex: bool = True

    @field_validator("password")
    @classmethod
    def check_password_bytes(cls, value: str) -> str:
        return validate_password_byte_length(value)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    refresh_token: str


class LogoutRequest(BaseModel):
    refresh_token: Optional[str] = None


class VerifyEmailRequest(BaseModel):
    token: str


class ResendVerificationRequest(BaseModel):
    email: EmailStr


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str = Field(..., min_length=8, max_length=72)

    @field_validator("new_password")
    @classmethod
    def check_new_password_bytes(cls, value: str) -> str:
        return validate_password_byte_length(value)


class MessageResponse(BaseModel):
    message: str


class UserResponse(BaseModel):
    id: uuid.UUID
    email: str
    mobile: Optional[str]
    full_name: str
    role: UserRole
    is_active: bool
    email_verified: bool
    shop_id: Optional[uuid.UUID] = None
    shop_code: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: UserResponse


class ShopRegistrationResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: UserResponse
    shop_id: uuid.UUID
    shop_code: str
    shop_name: str
    qr_target_url: str
