from datetime import datetime
from decimal import Decimal
from typing import Optional
import uuid

from pydantic import BaseModel, Field

from app.models.enums import JobStatus, PaymentStatus, RefundStatus


class PayJobResponse(BaseModel):
    payment_id: uuid.UUID
    order_id: uuid.UUID
    order_code: str
    job_id: uuid.UUID
    job_code: str
    provider: str
    provider_order_id: Optional[str] = None
    amount: Decimal
    amount_paise: int
    currency: str
    payment_status: PaymentStatus
    job_status: JobStatus


class DemoPaymentConfirmRequest(BaseModel):
    provider_order_id: Optional[str] = None
    job_id: Optional[uuid.UUID] = None
    payment_id: Optional[uuid.UUID] = None


class DemoPaymentFailRequest(BaseModel):
    provider_order_id: Optional[str] = None
    job_id: Optional[uuid.UUID] = None
    payment_id: Optional[uuid.UUID] = None
    reason: Optional[str] = Field(default=None, max_length=500)


class PaymentVerifyRequest(BaseModel):
    provider_order_id: Optional[str] = None
    job_id: Optional[uuid.UUID] = None
    payment_id: Optional[uuid.UUID] = None
    provider_payment_id: Optional[str] = None
    signature: Optional[str] = None


class JobQuoteRequest(BaseModel):
    total_pages: Optional[int] = Field(default=None, ge=1)
    total_amount: Optional[Decimal] = Field(default=None, gt=0)


class OwnerPaymentResponse(BaseModel):
    payment_id: uuid.UUID
    order_id: uuid.UUID
    print_job_id: Optional[uuid.UUID] = None
    amount: Decimal
    amount_paise: int
    currency: str
    payment_status: PaymentStatus
    payment_method: str
    provider: str
    provider_order_id: Optional[str] = None
    refund_id: Optional[uuid.UUID] = None
    refund_status: Optional[RefundStatus] = None
    refund_error_message: Optional[str] = None
    created_at: datetime


class RefundResponse(BaseModel):
    id: uuid.UUID
    payment_id: uuid.UUID
    print_job_id: uuid.UUID
    shop_id: uuid.UUID
    amount: Decimal
    amount_paise: int
    currency: str
    provider: str
    provider_refund_id: Optional[str] = None
    status: RefundStatus
    reason: Optional[str] = None
    error_message: Optional[str] = None
    created_at: datetime
