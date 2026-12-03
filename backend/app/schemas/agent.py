from datetime import datetime
from typing import Any, Literal, Optional
import uuid

from pydantic import BaseModel, Field

from app.models.enums import ColorMode, DeviceStatus, DuplexMode, JobStatus, PaperSize


class DeviceCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)


class DeviceCreateResponse(BaseModel):
    id: uuid.UUID
    device_code: str
    name: str
    status: DeviceStatus
    is_active: bool
    last_seen_at: Optional[datetime] = None
    pairing_code: str
    pairing_expires_at: datetime
    created_at: datetime


class DeviceListItemResponse(BaseModel):
    id: uuid.UUID
    device_code: str
    name: str
    status: DeviceStatus
    is_active: bool
    last_seen_at: Optional[datetime] = None
    selected_printer: Optional[str] = None
    printers: list[Any] = Field(default_factory=list)
    created_at: datetime


class AgentPairRequest(BaseModel):
    pairing_code: str = Field(..., min_length=1, max_length=128)


class AgentPairResponse(BaseModel):
    device_id: uuid.UUID
    device_code: str
    name: str
    shop_id: uuid.UUID
    device_token: str


class AgentHeartbeatRequest(BaseModel):
    printers: list[Any] = Field(default_factory=list)
    selected_printer: Optional[str] = Field(default=None, max_length=255)


class AgentHeartbeatResponse(BaseModel):
    status: str = "ok"
    device_id: uuid.UUID
    last_seen_at: datetime


class AgentJobItemResponse(BaseModel):
    id: uuid.UUID
    original_filename: str
    copies: int
    color_mode: ColorMode
    duplex_mode: DuplexMode
    paper_size: PaperSize
    page_range_spec: str
    total_pages: Optional[int]
    selected_pages: Optional[int]


class AgentNextJobResponse(BaseModel):
    job_id: uuid.UUID
    job_code: str
    status: JobStatus
    download_path: str
    download_url: str
    copies: int
    color_mode: ColorMode
    duplex_mode: DuplexMode
    paper_size: PaperSize
    page_range: str
    retry_count: int
    locked_at: datetime
    lock_expires_at: datetime
    items: list[AgentJobItemResponse]


class AgentJobResultRequest(BaseModel):
    status: Literal["PRINTED", "FAILED"]
    error_message: Optional[str] = Field(default=None, max_length=1000)


class AgentJobResultResponse(BaseModel):
    job_id: uuid.UUID
    job_code: str
    status: JobStatus
    retry_count: int
    failure_reason: Optional[str] = None
