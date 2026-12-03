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
    refund_status: Optional[RefundStatus] = None
    created_at: datetime
