from typing import Optional
import uuid

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.deps import get_active_agent_device
from app.core.config import get_settings
from app.core.rate_limit import get_client_ip, limiter
from app.db.session import get_db
from app.models.device import Device
from app.models.shop import Shop
from app.schemas.agent import (
    AgentHeartbeatRequest,
    AgentHeartbeatResponse,
    AgentJobResultRequest,
    AgentJobResultResponse,
    AgentNextJobResponse,
    AgentPairRequest,
    AgentPairResponse,
    AgentVersionResponse,
)
from app.services.agent_service import (
    claim_next_agent_job,
    pair_agent_device,
    record_agent_heartbeat,
    report_agent_job_result,
    resolve_agent_job_file,
)
from app.services.storage_service import build_streaming_file_response

router = APIRouter(prefix="/agent", tags=["Agent Devices"])


@router.get("/version", response_model=AgentVersionResponse)
def agent_version_endpoint(request: Request) -> AgentVersionResponse:
    """Return latest agent installer version and public download URL for desktop auto-update checks."""
    explicit = getattr(request.app.state, "explicit_settings", None)
    resolved = explicit if explicit is not None else get_settings()
    return AgentVersionResponse(
        latest_version=resolved.agent_latest_version,
        download_url=resolved.agent_download_url or None,
        download_sha256=resolved.agent_download_sha256 or None,
    )


@router.post("/pair", response_model=AgentPairResponse)
@limiter.limit("5/minute")
def pair_agent_endpoint(
    request: Request,
    payload: AgentPairRequest,
    db: Session = Depends(get_db),
) -> AgentPairResponse:
    return pair_agent_device(
        db,
        pairing_code=payload.pairing_code,
        ip_address=get_client_ip(request),
    )


@router.post("/heartbeat", response_model=AgentHeartbeatResponse)
def agent_heartbeat_endpoint(
    payload: AgentHeartbeatRequest,
    auth: tuple[Device, Shop] = Depends(get_active_agent_device),
    db: Session = Depends(get_db),
) -> AgentHeartbeatResponse:
    device, _ = auth
    return record_agent_heartbeat(db, device=device, payload=payload)


@router.get("/jobs/next", response_model=Optional[AgentNextJobResponse])
def agent_next_job_endpoint(
    auth: tuple[Device, Shop] = Depends(get_active_agent_device),
    db: Session = Depends(get_db),
) -> Optional[AgentNextJobResponse]:
    device, shop = auth
    return claim_next_agent_job(db, device=device, shop=shop)


@router.get("/jobs/{job_id}/file")
def agent_download_job_file_endpoint(
    job_id: uuid.UUID,
    item_id: Optional[uuid.UUID] = Query(default=None),
    auth: tuple[Device, Shop] = Depends(get_active_agent_device),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    device, shop = auth
    stream, media_type, original_filename = resolve_agent_job_file(
        db,
        device=device,
        shop=shop,
        job_id=job_id,
        item_id=item_id,
    )
    return build_streaming_file_response(
        stream,
        media_type=media_type,
        filename=original_filename,
    )


@router.get("/jobs/{job_id}/files/{item_id}")
def agent_download_job_item_file_endpoint(
    job_id: uuid.UUID,
    item_id: uuid.UUID,
    auth: tuple[Device, Shop] = Depends(get_active_agent_device),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    device, shop = auth
    stream, media_type, original_filename = resolve_agent_job_file(
        db,
        device=device,
        shop=shop,
        job_id=job_id,
        item_id=item_id,
    )
    return build_streaming_file_response(
        stream,
        media_type=media_type,
        filename=original_filename,
    )


@router.post("/jobs/{job_id}/result", response_model=AgentJobResultResponse)
def agent_job_result_endpoint(
    request: Request,
    job_id: uuid.UUID,
    payload: AgentJobResultRequest,
    auth: tuple[Device, Shop] = Depends(get_active_agent_device),
    db: Session = Depends(get_db),
) -> AgentJobResultResponse:
    device, shop = auth
    return report_agent_job_result(
        db,
        device=device,
        shop=shop,
        job_id=job_id,
        payload=payload,
        ip_address=get_client_ip(request),
    )
