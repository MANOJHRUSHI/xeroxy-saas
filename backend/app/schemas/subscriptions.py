from datetime import datetime
from decimal import Decimal
from typing import Optional
import uuid

from pydantic import BaseModel, Field

from app.models.enums import SubscriptionPaymentStatus, SubscriptionStatus


class PublicPlanResponse(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    price_paise: int
    price_inr: Decimal
    billing_period_days: int
    max_devices: int
    max_jobs_per_month: Optional[int] = None
    is_active: bool

    model_config = {"from_attributes": True}


class SubscriptionDetailResponse(BaseModel):
    id: uuid.UUID
    shop_id: uuid.UUID
    plan_code: str
    next_plan_code: Optional[str] = None
    plan_name: str
    plan: Optional[PublicPlanResponse] = None
    status: SubscriptionStatus
    starts_at: datetime
    ends_at: Optional[datetime]
    cancel_at_period_end: bool = False
    days_left: int = 0
    in_grace: bool = False
    grace_days_left: int = 0
    warning: Optional[str] = None
    devices_used: int = 0
    max_devices: int = 0
    devices_over_limit: bool = False
    jobs_used_this_month: int = 0
    max_jobs_per_month: Optional[int] = None
    usage_period: str = "UTC_MONTH"


class SubscriptionCheckoutRequest(BaseModel):
    plan_code: str = Field(..., min_length=1, max_length=32)


class SubscriptionCheckoutResponse(BaseModel):
    payment_id: uuid.UUID
    shop_id: uuid.UUID
    plan_code: str
    next_plan_code: Optional[str] = None
    plan_name: str
    amount_paise: int
    currency: str
    provider: str
    provider_order_id: Optional[str] = None
    status: SubscriptionPaymentStatus
    billing_period_days: int


class SubscriptionDemoConfirmRequest(BaseModel):
    payment_id: Optional[uuid.UUID] = None
    provider_order_id: Optional[str] = None


class SubscriptionVerifyRequest(BaseModel):
    payment_id: Optional[uuid.UUID] = None
    provider_order_id: Optional[str] = None
    provider_payment_id: Optional[str] = None
    signature: Optional[str] = None


class SubscriptionConfirmResponse(BaseModel):
    payment_id: uuid.UUID
    payment_status: SubscriptionPaymentStatus
    plan_code: str
    next_plan_code: Optional[str] = None
    subscription_status: SubscriptionStatus
    starts_at: datetime
    ends_at: Optional[datetime]
    days_left: int


class AdminShopResponse(BaseModel):
    id: uuid.UUID
    shop_code: str
    name: str
    email: str
    mobile: str
    is_active: bool
    suspended_reason: Optional[str] = None
    message: Optional[str] = None
    owner_id: uuid.UUID
    device_count: int
    plan_code: str
    subscription_status: SubscriptionStatus
    subscription_ends_at: Optional[datetime] = None
    created_at: datetime


class AdminSubscriptionResponse(BaseModel):
    id: uuid.UUID
    shop_id: uuid.UUID
    shop_code: str
    shop_name: str
    plan_code: str
    next_plan_code: Optional[str] = None
    status: SubscriptionStatus
    starts_at: datetime
    ends_at: Optional[datetime]
    cancel_at_period_end: bool
    days_left: int
    in_grace: bool
    needs_refund: bool = False


class AdminExtendSubscriptionRequest(BaseModel):
    days: int = Field(..., ge=1, le=3650)
    reason: str = Field(..., min_length=3, max_length=500)


class AdminShopActionRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)


class AdminPlanUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=64)
    price_paise: Optional[int] = Field(default=None, ge=0)
    billing_period_days: Optional[int] = Field(default=None, ge=1, le=3650)
    max_devices: Optional[int] = Field(default=None, ge=1, le=1000)
    max_jobs_per_month: Optional[int] = Field(default=None, ge=1)
    is_active: Optional[bool] = None
