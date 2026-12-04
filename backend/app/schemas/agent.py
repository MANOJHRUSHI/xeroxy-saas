from datetime import datetime
from typing import Any, Literal, Optional
import uuid

from pydantic import BaseModel, Field, field_validator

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
    printers: list[str] = Field(default_factory=list, max_length=20)
    selected_printer: Optional[str] = Field(default=None, max_length=100)

    @field_validator("printers")
    @classmethod
    def validate_printers(cls, value: list[str]) -> list[str]:
        if len(value) > 20:
            raise ValueError("At most 20 printers may be reported.")
        cleaned: list[str] = []
        for item in value:
            name = item.strip()
            if not name:
                raise ValueError("Printer name cannot be empty.")
            if len(name) > 100:
                raise ValueError("Each printer name must be at most 100 characters.")
            cleaned.append(name)
        return cleaned


class AgentHeartbeatResponse(BaseModel):
    status: str = "ok"
    device_id: uuid.UUID
    last_seen_at: datetime


class AgentJobFileResponse(BaseModel):
    id: uuid.UUID
    name: str
    page_count: Optional[int]
    total_pages: Optional[int]
    selected_pages: Optional[int]
    copies: int
    color_mode: ColorMode
    duplex_mode: DuplexMode
    paper_size: PaperSize
    page_range: str
    download_path: str
    download_url: str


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
    files: list[AgentJobFileResponse] = Field(default_factory=list)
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


class AgentVersionResponse(BaseModel):
    latest_version: str
    download_url: Optional[str] = None
    download_sha256: Optional[str] = None
