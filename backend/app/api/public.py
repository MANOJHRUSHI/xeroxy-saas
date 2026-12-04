from typing import Optional

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.rate_limit import get_client_ip, limiter
from app.db.session import get_db
from app.models.enums import ColorMode, DuplexMode, PaperSize
from app.schemas.jobs import (
    PublicJobCreateResponse,
    PublicJobStatusResponse,
    PublicPricingResponse,
    PublicUploadShopResponse,
)
from app.services.job_service import (
    check_public_shop_can_accept_job,
    create_public_print_job,
    get_public_job_status,
    normalize_optional_phone,
    resolve_public_shop,
)
from app.services.storage_service import get_storage_backend
from app.services.upload_service import PUBLIC_ALLOWED_UPLOAD_TYPES, validate_and_store_upload

router = APIRouter(prefix="/public", tags=["Public Upload"])


def _get_public_shop_rate_key(request: Request) -> str:
    slug = str(request.path_params.get("slug", "")).strip().upper()
    return f"public_shop:{slug or 'unknown'}"


def _parse_enum(value: str, enum_cls, field_name: str):
    cleaned = (value or "").strip().upper()
    try:
        return enum_cls(cleaned)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in enum_cls)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid {field_name}. Allowed values: {allowed}.",
        ) from exc


@router.get("/shops/{slug}", response_model=PublicUploadShopResponse)
def get_public_upload_shop_endpoint(
    slug: str,
    db: Session = Depends(get_db),
) -> PublicUploadShopResponse:
    """Return public shop name, supported options, limits, and pricing (never internal IDs or customer data)."""
    shop, pricing = resolve_public_shop(db, slug)
    settings = get_settings()
    return PublicUploadShopResponse(
        slug=shop.shop_code,
        name=shop.name,
        is_active=shop.is_active,
        supports_a3=shop.supports_a3,
        supports_color=shop.supports_color,
        supports_duplex=shop.supports_duplex,
        allow_cash=shop.allow_cash,
        max_upload_mb=settings.max_upload_mb,
        allowed_file_types=sorted(PUBLIC_ALLOWED_UPLOAD_TYPES),
        pricing=PublicPricingResponse.model_validate(pricing),
    )


@router.post(
    "/shops/{slug}/jobs",
    response_model=PublicJobCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit("15/minute")
@limiter.limit("30/minute", key_func=_get_public_shop_rate_key)
async def create_public_job_endpoint(
    request: Request,
    slug: str,
    file: UploadFile = File(...),
    copies: int = Form(default=1),
    color_mode: str = Form(default=ColorMode.BW.value),
    duplex_mode: str = Form(default=DuplexMode.SINGLE.value),
    paper_size: str = Form(default=PaperSize.A4.value),
    page_range: str = Form(default="ALL"),
    notes: Optional[str] = Form(default=None),
    customer_phone: Optional[str] = Form(default=None),
    db: Session = Depends(get_db),
) -> PublicJobCreateResponse:
    """Allow anonymous customers to upload a print file via shop QR code without logging in."""
    parsed_color = _parse_enum(color_mode, ColorMode, "color_mode")
    parsed_duplex = _parse_enum(duplex_mode, DuplexMode, "duplex_mode")
    parsed_paper = _parse_enum(paper_size, PaperSize, "paper_size")
    normalize_optional_phone(customer_phone)

    shop, pricing = check_public_shop_can_accept_job(
        db,
        shop_slug=slug,
        color_mode=parsed_color,
        duplex_mode=parsed_duplex,
        paper_size=parsed_paper,
        copies=copies,
    )

    upload_info = await validate_and_store_upload(
        file,
        page_range=page_range,
        allowed_types=PUBLIC_ALLOWED_UPLOAD_TYPES,
    )

    try:
        return create_public_print_job(
            db,
            shop=shop,
            pricing=pricing,
            upload_info=upload_info,
            copies=copies,
            color_mode=parsed_color,
            duplex_mode=parsed_duplex,
            paper_size=parsed_paper,
            page_range=page_range,
            notes=notes,
            customer_phone=customer_phone,
            ip_address=get_client_ip(request),
        )
    except Exception:
        try:
            get_storage_backend().delete(upload_info.storage_path)
        except Exception:
            pass
        raise


@router.get("/shops/{slug}/jobs/{job_number}/status", response_model=PublicJobStatusResponse)
@limiter.limit("60/minute")
def get_public_job_status_endpoint(
    request: Request,
    slug: str,
    job_number: int,
    token: Optional[str] = Query(default=None, max_length=128),
    x_status_token: Optional[str] = Header(default=None, max_length=128),
    db: Session = Depends(get_db),
) -> PublicJobStatusResponse:
    """Return job status only when the unguessable status token issued at upload matches."""
    resolved_token = (token or x_status_token or "").strip()
    return get_public_job_status(
        db,
        shop_slug=slug,
        job_number=job_number,
        status_token=resolved_token,
    )
