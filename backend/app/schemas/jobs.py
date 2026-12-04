from datetime import datetime
from decimal import Decimal
from typing import Optional
import uuid

from pydantic import BaseModel, Field

from app.models.enums import ColorMode, DuplexMode, JobStatus, PaperSize


class PublicPricingResponse(BaseModel):
    bw_per_page: Decimal
    color_per_page: Decimal
    copy_handling_fee: Decimal
    single_sided_fee: Decimal
    double_sided_fee: Decimal
    a4_surcharge_per_page: Decimal
    a3_surcharge_per_page: Decimal
    minimum_order_amount: Decimal
    currency: str

    model_config = {"from_attributes": True}


class PublicShopResponse(BaseModel):
    shop_code: str
    name: str
    is_active: bool
    supports_a3: bool
    supports_color: bool
    supports_duplex: bool
    pricing: PublicPricingResponse


class PrintJobItemResponse(BaseModel):
    id: uuid.UUID
    original_filename: str
    file_size_bytes: int
    total_pages: Optional[int]
    selected_pages: Optional[int]
    pages_status: str
    page_range_spec: str
    color_mode: ColorMode
    duplex_mode: DuplexMode
    paper_size: PaperSize
    copies: int
    calculated_price: Decimal


class PrintJobResponse(BaseModel):
    id: uuid.UUID
    job_code: str
    job_number: Optional[int] = None
    shop_id: uuid.UUID
    shop_code: str
    customer_id: Optional[uuid.UUID]
    customer_phone: Optional[str] = None
    status: JobStatus
    total_amount: Decimal
    currency: str
    notes: Optional[str]
    owner_note: Optional[str] = None
    page_count_estimated: bool
    file_deleted: bool
    retry_count: int = 0
    failure_reason: Optional[str] = None
    claimed_by_device_id: Optional[uuid.UUID] = None
    locked_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    items: list[PrintJobItemResponse]


class JobStatusUpdateRequest(BaseModel):
    status: JobStatus
    message: Optional[str] = Field(default=None, max_length=500)


class PublicUploadShopResponse(BaseModel):
    slug: str
    name: str
    is_active: bool
    supports_a3: bool
    supports_color: bool
    supports_duplex: bool
    allow_cash: bool
    max_upload_mb: int
    allowed_file_types: list[str]
    pricing: PublicPricingResponse


class PublicJobCreateResponse(BaseModel):
    job_number: int
    job_code: str
    shop_slug: str
    shop_name: str
    status: JobStatus
    status_token: str
    total_amount: Decimal
    currency: str
    page_count_estimated: bool
    original_filename: str
    copies: int
    color_mode: ColorMode
    duplex_mode: DuplexMode
    paper_size: PaperSize
    page_range: str
    total_pages: Optional[int]
    selected_pages: Optional[int]
    created_at: datetime


class PublicJobStatusResponse(BaseModel):
    job_number: int
    job_code: str
    shop_slug: str
    shop_name: str
    status: JobStatus
    total_amount: Decimal
    currency: str
    page_count_estimated: bool
    file_deleted: bool
    failure_reason: Optional[str] = None
    original_filename: str
    copies: int
    color_mode: ColorMode
    duplex_mode: DuplexMode
    paper_size: PaperSize
    page_range: str
    total_pages: Optional[int]
    selected_pages: Optional[int]
    created_at: datetime
    updated_at: datetime
