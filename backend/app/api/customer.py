from typing import Optional
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.rate_limit import get_client_ip, limiter
from app.db.session import get_db
from app.models.enums import ColorMode, DuplexMode, PaperSize, UserRole
from app.models.user import User
from app.schemas.jobs import PrintJobResponse
from app.schemas.payments import (
    DemoPaymentConfirmRequest,
    DemoPaymentFailRequest,
    PayJobResponse,
    PaymentVerifyRequest,
)
from app.services.job_service import (
    cancel_customer_job,
    check_customer_can_create_job,
    create_customer_print_job,
    get_customer_job,
    list_customer_jobs,
)
from app.services.storage_service import get_storage_backend
from app.services.payment_service import (
    confirm_demo_payment,
    create_or_reuse_job_payment,
    fail_demo_payment,
    verify_customer_payment,
)
from app.services.upload_service import validate_and_store_upload

router = APIRouter(prefix="/customer", tags=["Customer Print Jobs"])


def _parse_enum(value: str, enum_cls, field_name: str):
    cleaned = (value or "").strip().upper()
    try:
        return enum_cls(cleaned)
    except ValueError as exc:
        allowed = ", ".join(member.value for member in enum_cls)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid {field_name}. Allowed values: {allowed}.",
        ) from exc


@router.post("/jobs", response_model=PrintJobResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit("10/minute")
async def create_customer_job_endpoint(
    request: Request,
    shop_code: str = Form(...),
    file: UploadFile = File(...),
    copies: int = Form(1),
    color_mode: str = Form(ColorMode.BW.value),
    duplex_mode: str = Form(DuplexMode.SINGLE.value),
    paper_size: str = Form(PaperSize.A4.value),
    page_range: Optional[str] = Form(None),
    notes: Optional[str] = Form(None),
    current_user: User = Depends(require_roles(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> PrintJobResponse:
    parsed_color = _parse_enum(color_mode, ColorMode, "color_mode")
    parsed_duplex = _parse_enum(duplex_mode, DuplexMode, "duplex_mode")
    parsed_paper = _parse_enum(paper_size, PaperSize, "paper_size")

    # 1. Check shop_code, shop active/trial, options, and customer pending limit BEFORE writing any file
    shop, pricing = check_customer_can_create_job(
        db,
        customer=current_user,
        shop_code=shop_code,
        color_mode=parsed_color,
        duplex_mode=parsed_duplex,
        paper_size=parsed_paper,
        copies=copies,
    )

    # 2. Validate and store file
    upload_info = await validate_and_store_upload(file, page_range=page_range)

    # 3. Persist job in DB; remove file if saving or DB write fails
    try:
        return create_customer_print_job(
            db,
            customer=current_user,
            shop=shop,
            pricing=pricing,
            upload_info=upload_info,
            copies=copies,
            color_mode=parsed_color,
            duplex_mode=parsed_duplex,
            paper_size=parsed_paper,
            page_range=page_range,
            notes=notes,
            ip_address=get_client_ip(request),
        )
    except Exception:
        try:
            get_storage_backend().delete(upload_info.storage_path)
        except Exception:
            pass
        raise


@router.get("/jobs", response_model=list[PrintJobResponse])
def list_customer_jobs_endpoint(
    current_user: User = Depends(require_roles(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> list[PrintJobResponse]:
    return list_customer_jobs(db, customer=current_user)


@router.get("/jobs/{job_id}", response_model=PrintJobResponse)
def get_customer_job_endpoint(
    job_id: uuid.UUID,
    current_user: User = Depends(require_roles(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> PrintJobResponse:
    return get_customer_job(db, customer=current_user, job_id=job_id)


@router.post("/jobs/{job_id}/cancel", response_model=PrintJobResponse)
def cancel_customer_job_endpoint(
    request: Request,
    job_id: uuid.UUID,
    current_user: User = Depends(require_roles(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> PrintJobResponse:
    return cancel_customer_job(
        db,
        customer=current_user,
        job_id=job_id,
        ip_address=get_client_ip(request),
    )


@router.post("/jobs/{job_id}/pay", response_model=PayJobResponse)
def pay_customer_job_endpoint(
    request: Request,
    job_id: uuid.UUID,
    current_user: User = Depends(require_roles(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> PayJobResponse:
    return create_or_reuse_job_payment(
        db,
        customer=current_user,
        job_id=job_id,
        ip_address=get_client_ip(request),
    )


@router.post("/payments/demo-confirm", response_model=PayJobResponse)
def demo_confirm_payment_endpoint(
    request: Request,
    payload: DemoPaymentConfirmRequest,
    current_user: User = Depends(require_roles(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> PayJobResponse:
    return confirm_demo_payment(
        db,
        customer=current_user,
        payload=payload,
        ip_address=get_client_ip(request),
    )


@router.post("/payments/demo-fail", response_model=PayJobResponse)
def demo_fail_payment_endpoint(
    request: Request,
    payload: DemoPaymentFailRequest,
    current_user: User = Depends(require_roles(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> PayJobResponse:
    return fail_demo_payment(
        db,
        customer=current_user,
        payload=payload,
        ip_address=get_client_ip(request),
    )


@router.post("/payments/verify", response_model=PayJobResponse)
def verify_customer_payment_endpoint(
    request: Request,
    payload: PaymentVerifyRequest,
    current_user: User = Depends(require_roles(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> PayJobResponse:
    return verify_customer_payment(
        db,
        customer=current_user,
        payload=payload,
        ip_address=get_client_ip(request),
    )
