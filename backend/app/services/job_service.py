from collections.abc import Iterator
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Optional
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.enums import (
    ActorType,
    ColorMode,
    DuplexMode,
    JobStatus,
    PaperSize,
    SubscriptionStatus,
    UserRole,
)
from app.models.job import PrintJob, PrintJobItem, PrintJobLog
from app.models.shop import Shop, ShopPricing, Subscription
from app.models.user import User
from app.schemas.jobs import PrintJobItemResponse, PrintJobResponse
from app.services.audit_service import record_audit
from app.services.payment_service import ensure_job_has_known_price_or_pages, refund_paid_job_on_reject
from app.services.storage_service import (
    StorageBackend,
    StorageError,
    StorageObjectNotFoundError,
    get_storage_backend,
)
from app.services.subscription_service import enforce_monthly_job_limit, evaluate_subscription_state
from app.services.upload_service import (
    TYPE_MEDIA_TYPE,
    SavedUploadInfo,
    parse_page_range,
)

OWNER_UNKNOWN_PAGES_NOTE = "pages not detected, check before accepting"

ALLOWED_JOB_TRANSITIONS: dict[JobStatus, set[JobStatus]] = {
    JobStatus.PENDING: {JobStatus.REJECTED},
    JobStatus.PAID: {JobStatus.ACCEPTED, JobStatus.REJECTED},
    JobStatus.ACCEPTED: {JobStatus.READY, JobStatus.FAILED},
    JobStatus.PRINTING: {JobStatus.READY, JobStatus.FAILED},
    JobStatus.READY: {JobStatus.COMPLETED},
}


def _q(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def is_shop_active_and_subscribed(db: Session, shop: Shop) -> bool:
    """Return True only if shop is active and its trial/subscription (or grace window) has not expired."""
    if not shop.is_active:
        return False

    sub = db.scalar(select(Subscription).where(Subscription.shop_id == shop.id))
    if not sub:
        return False
    eff_status, in_grace, _, _, _ = evaluate_subscription_state(db, sub, commit_if_changed=True)
    if eff_status in (
        SubscriptionStatus.SUSPENDED,
        SubscriptionStatus.CANCELLED,
        SubscriptionStatus.EXPIRED,
    ):
        return False
    if eff_status == SubscriptionStatus.PAST_DUE and not in_grace:
        return False
    return True


def resolve_public_shop(db: Session, shop_code: str) -> tuple[Shop, ShopPricing]:
    normalized = shop_code.strip().upper()
    shop = db.scalar(select(Shop).where(Shop.shop_code == normalized))
    if not shop or not is_shop_active_and_subscribed(db, shop):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Shop not found.",
        )

    pricing = db.scalar(select(ShopPricing).where(ShopPricing.shop_id == shop.id))
    if not pricing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Shop not found.",
        )
    return shop, pricing


def validate_shop_capabilities_and_copies(
    *,
    shop: Shop,
    color_mode: ColorMode,
    duplex_mode: DuplexMode,
    paper_size: PaperSize,
    copies: int,
) -> None:
    if color_mode == ColorMode.COLOR and not shop.supports_color:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This shop does not support color printing.",
        )
    if duplex_mode == DuplexMode.DOUBLE and not shop.supports_duplex:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This shop does not support double-sided printing.",
        )
    if paper_size == PaperSize.A3 and not shop.supports_a3:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This shop does not support A3 paper size.",
        )
    if copies < 1 or copies > 100:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Copies must be between 1 and 100.",
        )


def check_customer_can_create_job(
    db: Session,
    *,
    customer: User,
    shop_code: str,
    color_mode: ColorMode,
    duplex_mode: DuplexMode,
    paper_size: PaperSize,
    copies: int,
) -> tuple[Shop, ShopPricing]:
    """Run pre-upload checks: shop existence/active/trial, options, then pending job limit."""
    shop, pricing = resolve_public_shop(db, shop_code)
    enforce_monthly_job_limit(db, shop.id)
    validate_shop_capabilities_and_copies(
        shop=shop,
        color_mode=color_mode,
        duplex_mode=duplex_mode,
        paper_size=paper_size,
        copies=copies,
    )

    max_pending = get_settings().max_pending_jobs_per_customer
    pending_count = (
        db.scalar(
            select(func.count(PrintJob.id)).where(
                PrintJob.customer_id == customer.id,
                PrintJob.status == JobStatus.PENDING,
            )
        )
        or 0
    )
    if pending_count >= max_pending:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Pending job limit reached (maximum {max_pending} pending jobs per customer).",
        )

    return shop, pricing


def calculate_job_price(
    *,
    shop: Shop,
    pricing: ShopPricing,
    file_type: str,
    total_pages: Optional[int],
    page_count_estimated: bool,
    page_range_spec: str,
    color_mode: ColorMode,
    duplex_mode: DuplexMode,
    paper_size: PaperSize,
    copies: int,
) -> tuple[Decimal, Optional[int]]:
    """Validate options against shop capabilities and calculate authoritative total amount."""
    validate_shop_capabilities_and_copies(
        shop=shop,
        color_mode=color_mode,
        duplex_mode=duplex_mode,
        paper_size=paper_size,
        copies=copies,
    )

    if total_pages is None:
        # Unknown page count (e.g. legacy DOC): never silently bill as 1 page or minimum order
        return Decimal("0.00"), None

    if file_type == "pdf":
        selected_pages = parse_page_range(page_range_spec, total_pages)
        selected_count = len(selected_pages)
    else:
        if page_range_spec.strip().upper() != "ALL":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Page range selection needs a PDF file.",
            )
        selected_count = total_pages

    base_rate = pricing.color_per_page if color_mode == ColorMode.COLOR else pricing.bw_per_page
    paper_surcharge = (
        pricing.a3_surcharge_per_page if paper_size == PaperSize.A3 else pricing.a4_surcharge_per_page
    )
    effective_page_rate = _q(base_rate + paper_surcharge)
    pages_subtotal = _q(effective_page_rate * Decimal(selected_count * copies))

    duplex_or_sided_fee = _q(
        pricing.double_sided_fee if duplex_mode == DuplexMode.DOUBLE else pricing.single_sided_fee
    )
    copy_handling_fee = _q(pricing.copy_handling_fee * Decimal(copies))

    raw_total = _q(pages_subtotal + duplex_or_sided_fee + copy_handling_fee)
    final_amount = _q(max(raw_total, _q(pricing.minimum_order_amount)))
    return final_amount, selected_count


def _delete_job_files(
    db: Session,
    job: PrintJob,
    *,
    storage: Optional[StorageBackend] = None,
) -> None:
    backend = storage or get_storage_backend()
    now = datetime.now(timezone.utc)
    items = db.scalars(
        select(PrintJobItem).where(PrintJobItem.print_job_id == job.id)
    ).all()
    for item in items:
        backend.delete(item.storage_path)
        if item.file_deleted_at is None:
            item.file_deleted_at = now
    job.file_deleted = True


def _build_job_response(db: Session, job: PrintJob, shop_code: Optional[str] = None) -> PrintJobResponse:
    resolved_shop_code = shop_code
    if resolved_shop_code is None:
        resolved_shop_code = db.scalar(select(Shop.shop_code).where(Shop.id == job.shop_id)) or ""

    items = db.scalars(
        select(PrintJobItem).where(PrintJobItem.print_job_id == job.id)
    ).all()
    pages_status = "estimated" if job.page_count_estimated else "known"
    has_unknown_pages = any(item.total_pdf_pages is None for item in items)
    owner_note = OWNER_UNKNOWN_PAGES_NOTE if (job.page_count_estimated and has_unknown_pages) else None
    return PrintJobResponse(
        id=job.id,
        job_code=job.job_code,
        shop_id=job.shop_id,
        shop_code=resolved_shop_code,
        customer_id=job.customer_id,
        status=job.status,
        total_amount=job.total_amount,
        currency=job.currency,
        notes=job.notes,
        owner_note=owner_note,
        page_count_estimated=job.page_count_estimated,
        file_deleted=job.file_deleted,
        retry_count=job.retry_count,
        failure_reason=job.failure_reason,
        claimed_by_device_id=job.claimed_by_device_id,
        locked_at=job.locked_at,
        created_at=job.created_at,
        updated_at=job.updated_at,
        items=[
            PrintJobItemResponse(
                id=item.id,
                original_filename=item.original_filename,
                file_size_bytes=item.file_size_bytes,
                total_pages=item.total_pdf_pages,
                selected_pages=item.selected_page_count,
                pages_status=pages_status,
                page_range_spec=item.page_range_spec,
                color_mode=item.color_mode,
                duplex_mode=item.duplex_mode,
                paper_size=item.paper_size,
                copies=item.copies,
                calculated_price=item.calculated_price,
            )
            for item in items
        ],
    )


def _generate_job_code() -> str:
    return f"JOB-{uuid.uuid4().hex[:8].upper()}"


def create_customer_print_job(
    db: Session,
    *,
    customer: User,
    shop: Shop,
    pricing: ShopPricing,
    upload_info: SavedUploadInfo,
    copies: int,
    color_mode: ColorMode,
    duplex_mode: DuplexMode,
    paper_size: PaperSize,
    page_range: Optional[str],
    notes: Optional[str],
    ip_address: Optional[str] = None,
) -> PrintJobResponse:
    enforce_monthly_job_limit(db, shop.id)
    normalized_range = (page_range or "ALL").strip() or "ALL"

    total_amount, selected_pages = calculate_job_price(
        shop=shop,
        pricing=pricing,
        file_type=upload_info.file_type,
        total_pages=upload_info.total_pages,
        page_count_estimated=upload_info.page_count_estimated,
        page_range_spec=normalized_range,
        color_mode=color_mode,
        duplex_mode=duplex_mode,
        paper_size=paper_size,
        copies=copies,
    )

    cleaned_notes = notes.strip() if notes and notes.strip() else None
    job = PrintJob(
        job_code=_generate_job_code(),
        shop_id=shop.id,
        customer_id=customer.id,
        status=JobStatus.PENDING,
        total_amount=total_amount,
        currency=pricing.currency,
        notes=cleaned_notes,
        page_count_estimated=upload_info.page_count_estimated,
        file_deleted=False,
    )
    try:
        db.add(job)
        db.flush()

        item = PrintJobItem(
            print_job_id=job.id,
            shop_id=shop.id,
            original_filename=upload_info.original_filename,
            stored_filename=upload_info.stored_filename,
            storage_path=str(upload_info.storage_path),
            file_size_bytes=upload_info.file_size_bytes,
            sha256_hash=upload_info.sha256_hash,
            total_pdf_pages=upload_info.total_pages,
            page_range_spec=normalized_range,
            selected_page_count=selected_pages,
            color_mode=color_mode,
            duplex_mode=duplex_mode,
            paper_size=paper_size,
            copies=copies,
            calculated_price=total_amount,
            expires_at=upload_info.expires_at,
        )
        db.add(item)

        log_msg = (
            f"Customer submitted print job ({OWNER_UNKNOWN_PAGES_NOTE})."
            if upload_info.total_pages is None
            else "Customer submitted print job."
        )
        db.add(
            PrintJobLog(
                print_job_id=job.id,
                actor_type=ActorType.CUSTOMER,
                actor_id=str(customer.id),
                previous_status=None,
                new_status=JobStatus.PENDING.value,
                message=log_msg,
            )
        )
        record_audit(
            db,
            action="CUSTOMER_JOB_CREATE",
            resource_type="print_job",
            resource_id=str(job.id),
            user_id=customer.id,
            shop_id=shop.id,
            ip_address=ip_address,
            metadata={"job_code": job.job_code, "amount": str(total_amount)},
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(job)
    return _build_job_response(db, job, shop_code=shop.shop_code)


def list_customer_jobs(db: Session, *, customer: User) -> list[PrintJobResponse]:
    jobs = db.scalars(
        select(PrintJob)
        .where(PrintJob.customer_id == customer.id)
        .order_by(PrintJob.created_at.desc())
    ).all()
    return [_build_job_response(db, job) for job in jobs]


def get_customer_job(db: Session, *, customer: User, job_id: uuid.UUID) -> PrintJobResponse:
    job = db.scalar(
        select(PrintJob).where(PrintJob.id == job_id, PrintJob.customer_id == customer.id)
    )
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Print job not found.")
    return _build_job_response(db, job)


def cancel_customer_job(
    db: Session,
    *,
    customer: User,
    job_id: uuid.UUID,
    ip_address: Optional[str] = None,
) -> PrintJobResponse:
    job = db.scalar(
        select(PrintJob).where(PrintJob.id == job_id, PrintJob.customer_id == customer.id)
    )
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Print job not found.")

    if job.status != JobStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only pending print jobs can be cancelled.",
        )

    prev = job.status.value
    job.status = JobStatus.CANCELLED
    _delete_job_files(db, job)
    db.add(
        PrintJobLog(
            print_job_id=job.id,
            actor_type=ActorType.CUSTOMER,
            actor_id=str(customer.id),
            previous_status=prev,
            new_status=JobStatus.CANCELLED.value,
            message="Cancelled by customer.",
        )
    )
    record_audit(
        db,
        action="CUSTOMER_JOB_CANCEL",
        resource_type="print_job",
        resource_id=str(job.id),
        user_id=customer.id,
        shop_id=job.shop_id,
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(job)
    return _build_job_response(db, job)


def list_shop_jobs(
    db: Session,
    *,
    shop: Shop,
    status_filter: Optional[JobStatus] = None,
) -> list[PrintJobResponse]:
    stmt = select(PrintJob).where(PrintJob.shop_id == shop.id)
    if status_filter is not None:
        stmt = stmt.where(PrintJob.status == status_filter)
    jobs = db.scalars(stmt.order_by(PrintJob.created_at.desc())).all()
    return [_build_job_response(db, job, shop_code=shop.shop_code) for job in jobs]


def get_shop_job(db: Session, *, shop: Shop, job_id: uuid.UUID) -> PrintJobResponse:
    job = db.scalar(select(PrintJob).where(PrintJob.id == job_id, PrintJob.shop_id == shop.id))
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Print job not found.")
    return _build_job_response(db, job, shop_code=shop.shop_code)


def update_shop_job_status(
    db: Session,
    *,
    user: User,
    shop: Shop,
    job_id: uuid.UUID,
    new_status: JobStatus,
    message: Optional[str] = None,
    ip_address: Optional[str] = None,
) -> PrintJobResponse:
    job = db.scalar(
        select(PrintJob).where(PrintJob.id == job_id, PrintJob.shop_id == shop.id).with_for_update()
    )
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Print job not found.")

    # Idempotent reject after locking
    if job.status == JobStatus.REJECTED and new_status == JobStatus.REJECTED:
        return _build_job_response(db, job, shop_code=shop.shop_code)

    allowed_next = ALLOWED_JOB_TRANSITIONS.get(job.status, set())
    if new_status not in allowed_next:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid job status transition from {job.status.value} to {new_status.value}.",
        )

    if new_status == JobStatus.ACCEPTED:
        ensure_job_has_known_price_or_pages(db, job)

    prev = job.status.value
    job.status = new_status
    if new_status == JobStatus.READY:
        job.locked_at = None
        job.lock_expires_at = None
    elif new_status == JobStatus.FAILED:
        job.locked_at = None
        job.lock_expires_at = None
        job.failure_reason = message or "Marked failed manually by shop."
    elif new_status == JobStatus.REJECTED:
        if prev == JobStatus.PAID.value:
            refund_paid_job_on_reject(
                db,
                job=job,
                reason=message,
                user=user,
                ip_address=ip_address,
            )
        _delete_job_files(db, job)

    actor_type = ActorType.SHOP_OWNER if user.role == UserRole.SHOP_OWNER else ActorType.STAFF
    db.add(
        PrintJobLog(
            print_job_id=job.id,
            actor_type=actor_type,
            actor_id=str(user.id),
            previous_status=prev,
            new_status=new_status.value,
            message=message or f"Status updated from {prev} to {new_status.value}.",
        )
    )
    record_audit(
        db,
        action="SHOP_JOB_STATUS_UPDATE",
        resource_type="print_job",
        resource_id=str(job.id),
        user_id=user.id,
        shop_id=shop.id,
        ip_address=ip_address,
        metadata={"from": prev, "to": new_status.value},
    )
    db.commit()
    db.refresh(job)
    return _build_job_response(db, job, shop_code=shop.shop_code)


def resolve_shop_job_file(
    db: Session,
    *,
    shop: Shop,
    job_id: uuid.UUID,
    storage: Optional[StorageBackend] = None,
) -> tuple[Iterator[bytes], str, str]:
    job = db.scalar(select(PrintJob).where(PrintJob.id == job_id, PrintJob.shop_id == shop.id))
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Print job not found.")

    if job.file_deleted:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Job file has been deleted.")

    item = db.scalar(
        select(PrintJobItem).where(PrintJobItem.print_job_id == job.id, PrintJobItem.shop_id == shop.id)
    )
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job file not found.")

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


def quote_shop_job(
    db: Session,
    *,
    user: User,
    shop: Shop,
    job_id: uuid.UUID,
    total_pages: Optional[int] = None,
    total_amount: Optional[Decimal] = None,
    ip_address: Optional[str] = None,
) -> PrintJobResponse:
    """Set authoritative page count and/or price on an unquoted PENDING job."""
    if total_pages is None and total_amount is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide total_pages or total_amount.",
        )

    job = db.scalar(select(PrintJob).where(PrintJob.id == job_id, PrintJob.shop_id == shop.id))
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Print job not found.")

    if job.status != JobStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Only PENDING jobs can be quoted (current status: {job.status.value}).",
        )

    max_pages = get_settings().max_pages_per_job
    if total_pages is not None and total_pages > max_pages:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Page count exceeds maximum allowed ({max_pages} pages per job).",
        )

    items = db.scalars(select(PrintJobItem).where(PrintJobItem.print_job_id == job.id)).all()
    if total_pages is not None:
        pricing = db.scalar(select(ShopPricing).where(ShopPricing.shop_id == shop.id))
        if not pricing:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shop pricing not found.")

        computed_total = Decimal("0.00")
        for item in items:
            item.total_pdf_pages = total_pages
            file_type = Path(item.storage_path).suffix.lstrip(".").lower()
            item_amount, selected_count = calculate_job_price(
                shop=shop,
                pricing=pricing,
                file_type=file_type,
                total_pages=total_pages,
                page_count_estimated=False,
                page_range_spec=item.page_range_spec,
                color_mode=item.color_mode,
                duplex_mode=item.duplex_mode,
                paper_size=item.paper_size,
                copies=item.copies,
            )
            item.selected_page_count = selected_count
            item.calculated_price = item_amount
            computed_total = _q(computed_total + item_amount)

        job.page_count_estimated = False
        if total_amount is None:
            job.total_amount = computed_total

    if total_amount is not None:
        final_amount = _q(total_amount)
        job.total_amount = final_amount
        if len(items) == 1:
            items[0].calculated_price = final_amount

    actor_type = ActorType.SHOP_OWNER if user.role == UserRole.SHOP_OWNER else ActorType.STAFF
    db.add(
        PrintJobLog(
            print_job_id=job.id,
            actor_type=actor_type,
            actor_id=str(user.id),
            previous_status=job.status.value,
            new_status=job.status.value,
            message=f"Owner set job quote (pages={total_pages}, amount={job.total_amount}).",
        )
    )
    record_audit(
        db,
        action="SHOP_JOB_QUOTED",
        resource_type="print_job",
        resource_id=str(job.id),
        user_id=user.id,
        shop_id=shop.id,
        ip_address=ip_address,
        metadata={"total_pages": total_pages, "total_amount": str(job.total_amount)},
    )
    db.commit()
    db.refresh(job)
    return _build_job_response(db, job, shop_code=shop.shop_code)
