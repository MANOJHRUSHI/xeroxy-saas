from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
import secrets
import time
from typing import Optional
import uuid

from fastapi import HTTPException, status
from sqlalchemy import exists, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.api.deps import ensure_shop_active
from app.core.config import get_settings
from app.core.security import hash_token
from app.models.device import Device
from app.models.enums import ActorType, DeviceStatus, JobStatus, PaymentStatus
from app.models.job import PrintJob, PrintJobItem, PrintJobLog
from app.models.payment import Payment
from app.models.shop import Shop
from app.models.user import User
from app.schemas.agent import (
    AgentHeartbeatRequest,
    AgentHeartbeatResponse,
    AgentJobFileResponse,
    AgentJobItemResponse,
    AgentJobResultRequest,
    AgentJobResultResponse,
    AgentNextJobResponse,
    AgentPairResponse,
    DeviceCreateResponse,
    DeviceListItemResponse,
)
from app.services.audit_service import record_audit
from app.services.storage_service import (
    StorageBackend,
    StorageError,
    StorageObjectNotFoundError,
    get_storage_backend,
)
from app.services.subscription_service import enforce_device_limit
from app.services.upload_service import TYPE_MEDIA_TYPE


def _utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _generate_device_code(db: Session) -> str:
    for _ in range(10):
        candidate = f"DEV-{secrets.token_hex(4).upper()}"
        if not db.scalar(select(Device.id).where(Device.device_code == candidate)):
            return candidate
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Could not allocate device code.",
    )


def _to_device_list_item(device: Device) -> DeviceListItemResponse:
    caps = device.printer_capabilities_json or {}
    printers = caps.get("printers", []) if isinstance(caps, dict) else []
    return DeviceListItemResponse(
        id=device.id,
        device_code=device.device_code,
        name=device.name,
        status=device.status,
        is_active=device.is_active,
        last_seen_at=device.last_seen_at,
        selected_printer=device.selected_printer,
        printers=printers if isinstance(printers, list) else [],
        created_at=device.created_at,
    )


def create_shop_device(
    db: Session,
    *,
    owner: User,
    shop: Shop,
    name: str,
    ip_address: Optional[str] = None,
) -> DeviceCreateResponse:
    enforce_device_limit(db, shop.id)
    settings = get_settings()
    now = datetime.now(timezone.utc)
    pairing_code = secrets.token_urlsafe(12)
    expires_at = now + timedelta(minutes=settings.pairing_code_expire_minutes)

    device = Device(
        shop_id=shop.id,
        device_code=_generate_device_code(db),
        name=name.strip(),
        token_hash=None,
        pairing_code_hash=hash_token(pairing_code),
        pairing_expires_at=expires_at,
        status=DeviceStatus.OFFLINE,
        is_active=True,
    )
    db.add(device)
    db.flush()

    record_audit(
        db,
        action="DEVICE_CREATED",
        resource_type="device",
        resource_id=str(device.id),
        user_id=owner.id,
        shop_id=shop.id,
        ip_address=ip_address,
        metadata={"device_code": device.device_code, "name": device.name},
    )
    db.commit()
    db.refresh(device)

    return DeviceCreateResponse(
        id=device.id,
        device_code=device.device_code,
        name=device.name,
        status=device.status,
        is_active=device.is_active,
        last_seen_at=device.last_seen_at,
        pairing_code=pairing_code,
        pairing_expires_at=expires_at,
        created_at=device.created_at,
    )


def list_shop_devices(db: Session, *, shop: Shop) -> list[DeviceListItemResponse]:
    devices = db.scalars(
        select(Device).where(Device.shop_id == shop.id).order_by(Device.created_at.desc())
    ).all()
    return [_to_device_list_item(device) for device in devices]


def revoke_shop_device(
    db: Session,
    *,
    owner: User,
    shop: Shop,
    device_id: uuid.UUID,
    ip_address: Optional[str] = None,
) -> DeviceListItemResponse:
    device = db.scalar(
        select(Device).where(Device.id == device_id, Device.shop_id == shop.id).with_for_update()
    )
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found.")

    now = datetime.now(timezone.utc)
    device.is_active = False
    device.revoked_at = device.revoked_at or now
    device.status = DeviceStatus.OFFLINE
    device.pairing_code_hash = None

    record_audit(
        db,
        action="DEVICE_REVOKED",
        resource_type="device",
        resource_id=str(device.id),
        user_id=owner.id,
        shop_id=shop.id,
        ip_address=ip_address,
        metadata={"device_code": device.device_code},
    )
    db.commit()
    db.refresh(device)
    return _to_device_list_item(device)


def pair_agent_device(
    db: Session,
    *,
    pairing_code: str,
    ip_address: Optional[str] = None,
) -> AgentPairResponse:
    cleaned = pairing_code.strip()
    if not cleaned:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid pairing code.")

    code_hash = hash_token(cleaned)
    device = db.scalar(
        select(Device).where(Device.pairing_code_hash == code_hash).with_for_update()
    )
    now = datetime.now(timezone.utc)
    if (
        not device
        or not device.is_active
        or device.revoked_at is not None
        or device.pairing_used_at is not None
        or device.pairing_expires_at is None
        or _utc(device.pairing_expires_at) <= now
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid, expired, or already used pairing code.",
        )

    shop = db.scalar(select(Shop).where(Shop.id == device.shop_id))
    if not shop:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Associated shop not found.")
    ensure_shop_active(db, shop)
    enforce_device_limit(db, shop.id, exclude_device_id=device.id)

    raw_token = f"xry_dev_{secrets.token_urlsafe(32)}"
    device.token_hash = hash_token(raw_token)
    device.pairing_code_hash = None
    device.pairing_used_at = now
    device.status = DeviceStatus.ONLINE
    device.last_seen_at = now

    record_audit(
        db,
        action="DEVICE_PAIRED",
        resource_type="device",
        resource_id=str(device.id),
        shop_id=shop.id,
        ip_address=ip_address,
        metadata={"device_code": device.device_code},
    )
    db.commit()
    db.refresh(device)

    return AgentPairResponse(
        device_id=device.id,
        device_code=device.device_code,
        name=device.name,
        shop_id=shop.id,
        device_token=raw_token,
    )


def record_agent_heartbeat(
    db: Session,
    *,
    device: Device,
    payload: AgentHeartbeatRequest,
) -> AgentHeartbeatResponse:
    now = datetime.now(timezone.utc)
    device.last_seen_at = now
    device.status = DeviceStatus.ONLINE
    device.printer_capabilities_json = {"printers": list(payload.printers)}
    if payload.selected_printer is not None:
        device.selected_printer = payload.selected_printer.strip() or None

    db.commit()
    db.refresh(device)
    return AgentHeartbeatResponse(
        status="ok",
        device_id=device.id,
        last_seen_at=device.last_seen_at or now,
    )


def _release_expired_claims(db: Session, *, shop: Shop, now: datetime) -> None:
    """Lazily count expired PRINTING claims toward retry_count and fail or re-queue them."""
    stale_jobs = db.scalars(
        select(PrintJob)
        .where(
            PrintJob.shop_id == shop.id,
            PrintJob.status == JobStatus.PRINTING,
            PrintJob.lock_expires_at.is_not(None),
            PrintJob.lock_expires_at <= now,
        )
        .with_for_update()
    ).all()
    if not stale_jobs:
        return

    max_retries = get_settings().max_print_retries
    for job in stale_jobs:
        job.retry_count += 1
        job.locked_at = None
        job.lock_expires_at = None
        if job.retry_count >= max_retries:
            job.status = JobStatus.FAILED
            job.failure_reason = "agent did not finish"
            new_status = JobStatus.FAILED.value
            log_msg = f"Print claim timed out (attempt {job.retry_count}/{max_retries}); marked FAILED: agent did not finish."
            record_audit(
                db,
                action="AGENT_JOB_CLAIM_TIMEOUT_FAILED",
                resource_type="print_job",
                resource_id=str(job.id),
                shop_id=shop.id,
                metadata={"retry_count": job.retry_count, "failure_reason": job.failure_reason},
            )
        else:
            job.status = JobStatus.ACCEPTED
            job.claimed_by_device_id = None
            new_status = JobStatus.ACCEPTED.value
            log_msg = f"Print claim timed out (attempt {job.retry_count}/{max_retries}); returned to ACCEPTED queue."

        db.add(
            PrintJobLog(
                print_job_id=job.id,
                actor_type=ActorType.SYSTEM,
                actor_id="claim_timeout",
                previous_status=JobStatus.PRINTING.value,
                new_status=new_status,
                message=log_msg,
            )
        )
    db.commit()


def claim_next_agent_job(
    db: Session,
    *,
    device: Device,
    shop: Shop,
) -> Optional[AgentNextJobResponse]:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    lock_expires_at = now + timedelta(minutes=settings.claim_timeout_minutes)

    for _ in range(3):
        try:
            _release_expired_claims(db, shop=shop, now=now)

            candidate_id = db.scalar(
                select(PrintJob.id)
                .where(
                    PrintJob.shop_id == shop.id,
                    PrintJob.status == JobStatus.ACCEPTED,
                    PrintJob.file_deleted.is_(False),
                    exists(
                        select(Payment.payment_id).where(
                            Payment.print_job_id == PrintJob.id,
                            Payment.payment_status == PaymentStatus.SUCCESS,
                        )
                    ),
                )
                .order_by(PrintJob.created_at.asc(), PrintJob.id.asc())
                .with_for_update(skip_locked=True)
                .limit(1)
            )
            if not candidate_id:
                return None

            res = db.execute(
                update(PrintJob)
                .where(
                    PrintJob.id == candidate_id,
                    PrintJob.shop_id == shop.id,
                    PrintJob.status == JobStatus.ACCEPTED,
                )
                .values(
                    status=JobStatus.PRINTING,
                    claimed_by_device_id=device.id,
                    locked_at=now,
                    lock_expires_at=lock_expires_at,
                )
            )
            if res.rowcount != 1:
                db.rollback()
                continue

            db.add(
                PrintJobLog(
                    print_job_id=candidate_id,
                    actor_type=ActorType.AGENT,
                    actor_id=str(device.id),
                    previous_status=JobStatus.ACCEPTED.value,
                    new_status=JobStatus.PRINTING.value,
                    message=f"Claimed by device {device.device_code}.",
                )
            )
            db.commit()

            job = db.scalar(select(PrintJob).where(PrintJob.id == candidate_id))
            items = db.scalars(
                select(PrintJobItem)
                .where(PrintJobItem.print_job_id == candidate_id)
                .order_by(PrintJobItem.created_at.asc(), PrintJobItem.id.asc())
            ).all()
            if not job or not items:
                return None

            first = items[0]
            download_path = f"/agent/jobs/{job.id}/files/{first.id}"
            files = [
                AgentJobFileResponse(
                    id=item.id,
                    name=item.original_filename,
                    page_count=item.selected_page_count if item.selected_page_count is not None else item.total_pdf_pages,
                    total_pages=item.total_pdf_pages,
                    selected_pages=item.selected_page_count,
                    copies=item.copies,
                    color_mode=item.color_mode,
                    duplex_mode=item.duplex_mode,
                    paper_size=item.paper_size,
                    page_range=item.page_range_spec,
                    download_path=f"/agent/jobs/{job.id}/files/{item.id}",
                    download_url=f"/agent/jobs/{job.id}/files/{item.id}",
                )
                for item in items
            ]
            return AgentNextJobResponse(
                job_id=job.id,
                job_code=job.job_code,
                status=job.status,
                download_path=download_path,
                download_url=download_path,
                copies=first.copies,
                color_mode=first.color_mode,
                duplex_mode=first.duplex_mode,
                paper_size=first.paper_size,
                page_range=first.page_range_spec,
                retry_count=job.retry_count,
                locked_at=job.locked_at or now,
                lock_expires_at=job.lock_expires_at or lock_expires_at,
                files=files,
                items=[
                    AgentJobItemResponse(
                        id=item.id,
                        original_filename=item.original_filename,
                        copies=item.copies,
                        color_mode=item.color_mode,
                        duplex_mode=item.duplex_mode,
                        paper_size=item.paper_size,
                        page_range_spec=item.page_range_spec,
                        total_pages=item.total_pdf_pages,
                        selected_pages=item.selected_page_count,
                    )
                    for item in items
                ],
            )
        except OperationalError:
            db.rollback()
            time.sleep(0.02)

    return None


def resolve_agent_job_file(
    db: Session,
    *,
    device: Device,
    shop: Shop,
    job_id: uuid.UUID,
    item_id: Optional[uuid.UUID] = None,
    storage: Optional[StorageBackend] = None,
) -> tuple[Iterator[bytes], str, str]:
    job = db.scalar(select(PrintJob).where(PrintJob.id == job_id, PrintJob.shop_id == shop.id))
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Print job not found.")

    if job.status != JobStatus.PRINTING or job.claimed_by_device_id != device.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Job file can only be downloaded by the device that currently claimed it.",
        )

    if job.file_deleted:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Job file has been deleted.")

    stmt = select(PrintJobItem).where(PrintJobItem.print_job_id == job.id, PrintJobItem.shop_id == shop.id)
    if item_id is not None:
        stmt = stmt.where(PrintJobItem.id == item_id)
    else:
        stmt = stmt.order_by(PrintJobItem.created_at.asc(), PrintJobItem.id.asc())

    item = db.scalar(stmt)
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job file item not found.")
    if item.file_deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Job file has been deleted.")

    backend = storage or get_storage_backend()
    try:
        stream = backend.open_stream(item.storage_path)
    except StorageObjectNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job file not found.") from exc
    except StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unable to stream job file from storage.",
        ) from exc

    suffix = Path(item.stored_filename or item.storage_path).suffix.lower()
    media_type = TYPE_MEDIA_TYPE.get(suffix, "application/octet-stream")
    return stream, media_type, item.original_filename


def report_agent_job_result(
    db: Session,
    *,
    device: Device,
    shop: Shop,
    job_id: uuid.UUID,
    payload: AgentJobResultRequest,
    ip_address: Optional[str] = None,
) -> AgentJobResultResponse:
    job = db.scalar(
        select(PrintJob).where(PrintJob.id == job_id, PrintJob.shop_id == shop.id).with_for_update()
    )
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Print job not found.")

    # Idempotent replay guards after locking
    if (
        payload.status == "PRINTED"
        and job.status in (JobStatus.READY, JobStatus.COMPLETED)
        and job.claimed_by_device_id == device.id
    ):
        return AgentJobResultResponse(
            job_id=job.id,
            job_code=job.job_code,
            status=job.status,
            retry_count=job.retry_count,
            failure_reason=job.failure_reason,
        )

    if (
        payload.status == "FAILED"
        and job.status == JobStatus.FAILED
        and job.claimed_by_device_id == device.id
    ):
        return AgentJobResultResponse(
            job_id=job.id,
            job_code=job.job_code,
            status=job.status,
            retry_count=job.retry_count,
            failure_reason=job.failure_reason,
        )

    if job.status != JobStatus.PRINTING or job.claimed_by_device_id != device.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Job is not currently claimed by this device.",
        )

    prev_status = job.status.value
    if payload.status == "PRINTED":
        job.status = JobStatus.READY
        job.locked_at = None
        job.lock_expires_at = None
        job.failure_reason = None
        log_msg = f"Printed successfully by device {device.device_code}."
        audit_action = "AGENT_JOB_PRINTED"
    else:
        max_retries = get_settings().max_print_retries
        reason = (payload.error_message or "Print failed on device.").strip()
        job.retry_count += 1
        job.failure_reason = reason
        job.locked_at = None
        job.lock_expires_at = None

        if job.retry_count >= max_retries:
            job.status = JobStatus.FAILED
            log_msg = f"Print failed permanently after {job.retry_count} attempts: {reason}"
            audit_action = "AGENT_JOB_FAILED_PERMANENT"
        else:
            job.status = JobStatus.ACCEPTED
            job.claimed_by_device_id = None
            log_msg = f"Print attempt {job.retry_count} failed ({reason}); re-queued to ACCEPTED."
            audit_action = "AGENT_JOB_RETRY_QUEUED"

    db.add(
        PrintJobLog(
            print_job_id=job.id,
            actor_type=ActorType.AGENT,
            actor_id=str(device.id),
            previous_status=prev_status,
            new_status=job.status.value,
            message=log_msg,
        )
    )
    record_audit(
        db,
        action=audit_action,
        resource_type="print_job",
        resource_id=str(job.id),
        shop_id=shop.id,
        ip_address=ip_address,
        metadata={
            "device_id": str(device.id),
            "retry_count": job.retry_count,
            "new_status": job.status.value,
            "failure_reason": job.failure_reason,
        },
    )
    db.commit()
    db.refresh(job)

    return AgentJobResultResponse(
        job_id=job.id,
        job_code=job.job_code,
        status=job.status,
        retry_count=job.retry_count,
        failure_reason=job.failure_reason,
    )
