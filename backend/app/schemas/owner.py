from datetime import datetime
from decimal import Decimal
from typing import Optional
import uuid

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

from app.core.security import validate_password_byte_length
from app.models.enums import SubscriptionStatus


class PricingResponse(BaseModel):
    bw_per_page: Decimal
    color_per_page: Decimal
    single_sided_fee: Decimal
    double_sided_fee: Decimal
    a4_surcharge_per_page: Decimal
    a3_surcharge_per_page: Decimal
    copy_handling_fee: Decimal
    minimum_order_amount: Decimal
    currency: str

    model_config = {"from_attributes": True}


class PricingUpdateRequest(BaseModel):
    bw_per_page: Optional[Decimal] = Field(default=None, ge=Decimal("0.10"), le=Decimal("500.00"))
    color_per_page: Optional[Decimal] = Field(default=None, ge=Decimal("0.10"), le=Decimal("1000.00"))
    single_sided_fee: Optional[Decimal] = Field(default=None, ge=Decimal("0.00"), le=Decimal("200.00"))
    double_sided_fee: Optional[Decimal] = Field(default=None, ge=Decimal("0.00"), le=Decimal("200.00"))
    a4_surcharge_per_page: Optional[Decimal] = Field(default=None, ge=Decimal("0.00"), le=Decimal("200.00"))
    a3_surcharge_per_page: Optional[Decimal] = Field(default=None, ge=Decimal("0.00"), le=Decimal("500.00"))
    copy_handling_fee: Optional[Decimal] = Field(default=None, ge=Decimal("0.00"), le=Decimal("200.00"))
    minimum_order_amount: Optional[Decimal] = Field(default=None, ge=Decimal("0.00"), le=Decimal("500.00"))

    @model_validator(mode="after")
    def reject_explicit_nulls(self) -> "PricingUpdateRequest":
        for field_name in self.model_fields_set:
            if getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null.")
        return self


class ShopDetailResponse(BaseModel):
    id: uuid.UUID
    shop_code: str
    name: str
    mobile: str
    email: EmailStr
    address: str
    is_active: bool
    supports_a3: bool
    supports_color: bool
    supports_duplex: bool
    allow_cash: bool = False
    qr_target_url: Optional[str] = None
    pricing: Optional[PricingResponse] = None
    created_at: datetime


class ShopUpdateRequest(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=160)
    mobile: Optional[str] = Field(None, min_length=8, max_length=20)
    address: Optional[str] = Field(None, min_length=5, max_length=500)
    supports_a3: Optional[bool] = None
    supports_color: Optional[bool] = None
    supports_duplex: Optional[bool] = None
    allow_cash: Optional[bool] = None


class StaffCreateRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    email: EmailStr
    mobile: str = Field(..., min_length=8, max_length=20)
    password: str = Field(..., min_length=8, max_length=72)

    @field_validator("password")
    @classmethod
    def check_password_bytes(cls, value: str) -> str:
        return validate_password_byte_length(value)


class StaffResponse(BaseModel):
    staff_id: uuid.UUID
    user_id: uuid.UUID
    full_name: str
    email: EmailStr
    mobile: Optional[str]
    is_active: bool
    created_at: datetime


class QRResponse(BaseModel):
    id: uuid.UUID
    shop_id: uuid.UUID
    target_url: str
    image_path: str

    model_config = {"from_attributes": True}


class SubscriptionResponse(BaseModel):
    id: uuid.UUID
    shop_id: uuid.UUID
    plan_name: str
    status: SubscriptionStatus
    starts_at: datetime
    ends_at: Optional[datetime]

    model_config = {"from_attributes": True}
