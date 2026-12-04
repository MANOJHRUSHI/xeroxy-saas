from typing import Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_active_shop, get_current_shop, require_roles
from app.core.rate_limit import get_client_ip, limiter
from app.db.session import get_db
from app.models.enums import JobStatus, UserRole
from app.models.shop import QRCode, Shop, ShopPricing, ShopStaff, Subscription
from app.models.user import User
from app.schemas.agent import DeviceCreateRequest, DeviceCreateResponse, DeviceListItemResponse
from app.schemas.jobs import JobStatusUpdateRequest, PrintJobResponse
from app.schemas.payments import JobQuoteRequest, OwnerPaymentResponse, RefundResponse
from app.schemas.subscriptions import (
    SubscriptionCheckoutRequest,
    SubscriptionCheckoutResponse,
    SubscriptionConfirmResponse,
    SubscriptionDemoConfirmRequest,
    SubscriptionDetailResponse,
    SubscriptionVerifyRequest,
)
from app.schemas.owner import (
    PricingResponse,
    PricingUpdateRequest,
    QRResponse,
    ShopDetailResponse,
    ShopUpdateRequest,
    StaffCreateRequest,
    StaffResponse,
)
from app.services.agent_service import create_shop_device, list_shop_devices, revoke_shop_device
from app.services.audit_service import record_audit
from app.services.auth_service import create_staff_account
from app.services.job_service import (
    _build_job_response,
    get_shop_job,
    list_shop_jobs,
    quote_shop_job,
    resolve_shop_job_file,
    update_shop_job_status,
)
from app.services.payment_service import list_shop_payments, mark_cash_refund_returned, mark_job_cash_paid
from app.services.qr_service import build_shop_customer_url
from app.services.storage_service import build_streaming_file_response
from app.services.subscription_service import (
    cancel_scheduled_downgrade,
    cancel_subscription,
    checkout_subscription,
    confirm_demo_subscription_payment,
    get_owner_subscription_detail,
    verify_subscription_payment,
)

router = APIRouter(prefix="/owner", tags=["Shop Owner & Staff"])


@router.get("/shop", response_model=ShopDetailResponse)
def get_owner_shop(
    shop: Shop = Depends(get_current_shop),
    db: Session = Depends(get_db),
) -> ShopDetailResponse:
    pricing = db.scalar(select(ShopPricing).where(ShopPricing.shop_id == shop.id))
    qr = db.scalar(select(QRCode).where(QRCode.shop_id == shop.id))
    return ShopDetailResponse(
        id=shop.id,
        shop_code=shop.shop_code,
        name=shop.name,
        mobile=shop.mobile,
        email=shop.email,
        address=shop.address,
        is_active=shop.is_active,
        supports_a3=shop.supports_a3,
        supports_color=shop.supports_color,
        supports_duplex=shop.supports_duplex,
        allow_cash=shop.allow_cash,
        qr_target_url=qr.target_url if qr else build_shop_customer_url(shop.shop_code),
        pricing=PricingResponse.model_validate(pricing) if pricing else None,
        created_at=shop.created_at,
    )


@router.put("/shop", response_model=ShopDetailResponse)
def update_owner_shop(
    request: Request,
    payload: ShopUpdateRequest,
    current_user: User = Depends(require_roles(UserRole.SHOP_OWNER)),
    shop: Shop = Depends(get_active_shop),
    db: Session = Depends(get_db),
) -> ShopDetailResponse:
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(shop, field, value)

    record_audit(
        db,
        action="SHOP_UPDATE",
        resource_type="shop",
        resource_id=str(shop.id),
        user_id=current_user.id,
        shop_id=shop.id,
        ip_address=get_client_ip(request),
    )
    db.commit()
    db.refresh(shop)
    return get_owner_shop(shop=shop, db=db)


@router.get("/pricing", response_model=PricingResponse)
def get_shop_pricing(
    shop: Shop = Depends(get_active_shop),
    db: Session = Depends(get_db),
) -> ShopPricing:
    pricing = db.scalar(select(ShopPricing).where(ShopPricing.shop_id == shop.id))
    if not pricing:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pricing not found.")
    return pricing


@router.put("/pricing", response_model=PricingResponse)
def update_shop_pricing(
    request: Request,
    payload: PricingUpdateRequest,
    current_user: User = Depends(require_roles(UserRole.SHOP_OWNER)),
    shop: Shop = Depends(get_active_shop),
    db: Session = Depends(get_db),
) -> ShopPricing:
    pricing = db.scalar(select(ShopPricing).where(ShopPricing.shop_id == shop.id))
    if not pricing:
        pricing = ShopPricing(shop_id=shop.id)
        db.add(pricing)

    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(pricing, field, value)

    record_audit(
        db,
        action="SHOP_PRICING_UPDATE",
        resource_type="shop_pricing",
        resource_id=str(pricing.id),
        user_id=current_user.id,
        shop_id=shop.id,
        ip_address=get_client_ip(request),
    )
    db.commit()
    db.refresh(pricing)
    return pricing


@router.get("/qr", response_model=QRResponse)
def get_shop_qr(
    shop: Shop = Depends(get_active_shop),
    db: Session = Depends(get_db),
) -> QRCode:
    qr = db.scalar(select(QRCode).where(QRCode.shop_id == shop.id))
    if not qr:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="QR code not found.")
    return qr


@router.get("/subscription", response_model=SubscriptionDetailResponse)
def get_shop_subscription(
    shop: Shop = Depends(get_current_shop),
    db: Session = Depends(get_db),
) -> SubscriptionDetailResponse:
    return get_owner_subscription_detail(db, shop)


@router.post("/subscription/checkout", response_model=SubscriptionCheckoutResponse)
def post_subscription_checkout(
    request: Request,
    payload: SubscriptionCheckoutRequest,
    current_user: User = Depends(require_roles(UserRole.SHOP_OWNER)),
    shop: Shop = Depends(get_current_shop),
    db: Session = Depends(get_db),
) -> SubscriptionCheckoutResponse:
    return checkout_subscription(
        db,
        owner=current_user,
        shop=shop,
        plan_code=payload.plan_code,
        ip_address=get_client_ip(request),
    )


@router.post("/subscription/demo-confirm", response_model=SubscriptionConfirmResponse)
def post_subscription_demo_confirm(
    request: Request,
    payload: SubscriptionDemoConfirmRequest,
    current_user: User = Depends(require_roles(UserRole.SHOP_OWNER)),
    shop: Shop = Depends(get_current_shop),
    db: Session = Depends(get_db),
) -> SubscriptionConfirmResponse:
    return confirm_demo_subscription_payment(
        db,
        owner=current_user,
        shop=shop,
        payload=payload,
        ip_address=get_client_ip(request),
    )


@router.post("/subscription/verify", response_model=SubscriptionConfirmResponse)
def post_subscription_verify(
    request: Request,
    payload: SubscriptionVerifyRequest,
    current_user: User = Depends(require_roles(UserRole.SHOP_OWNER)),
    shop: Shop = Depends(get_current_shop),
    db: Session = Depends(get_db),
) -> SubscriptionConfirmResponse:
    return verify_subscription_payment(
        db,
        owner=current_user,
        shop=shop,
        payload=payload,
        ip_address=get_client_ip(request),
    )


@router.post("/subscription/cancel", response_model=SubscriptionDetailResponse)
def post_subscription_cancel(
    request: Request,
    current_user: User = Depends(require_roles(UserRole.SHOP_OWNER)),
    shop: Shop = Depends(get_current_shop),
    db: Session = Depends(get_db),
) -> SubscriptionDetailResponse:
    return cancel_subscription(
        db,
        owner=current_user,
        shop=shop,
        ip_address=get_client_ip(request),
    )


@router.post("/subscription/cancel-downgrade", response_model=SubscriptionDetailResponse)
def post_subscription_cancel_downgrade(
    request: Request,
    current_user: User = Depends(require_roles(UserRole.SHOP_OWNER)),
    shop: Shop = Depends(get_current_shop),
    db: Session = Depends(get_db),
) -> SubscriptionDetailResponse:
    return cancel_scheduled_downgrade(
        db,
        owner=current_user,
        shop=shop,
        ip_address=get_client_ip(request),
    )


@router.get("/staff", response_model=list[StaffResponse])
def list_shop_staff(
    _: User = Depends(require_roles(UserRole.SHOP_OWNER)),
    shop: Shop = Depends(get_active_shop),
    db: Session = Depends(get_db),
) -> list[StaffResponse]:
    rows = db.execute(
        select(ShopStaff, User)
        .join(User, ShopStaff.user_id == User.id)
        .where(ShopStaff.shop_id == shop.id)
        .order_by(ShopStaff.created_at.desc())
    ).all()
    return [
        StaffResponse(
            staff_id=staff.id,
            user_id=user.id,
            full_name=user.full_name,
            email=user.email,
            mobile=user.mobile,
            is_active=staff.is_active and user.is_active,
            created_at=staff.created_at,
        )
        for staff, user in rows
    ]


@router.post("/staff", response_model=StaffResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit("10/minute")
def add_shop_staff(
    request: Request,
    payload: StaffCreateRequest,
    current_user: User = Depends(require_roles(UserRole.SHOP_OWNER)),
    shop: Shop = Depends(get_active_shop),
    db: Session = Depends(get_db),
) -> StaffResponse:
    staff_link, staff_user = create_staff_account(
        db,
        owner=current_user,
        shop=shop,
        full_name=payload.full_name,
        email=payload.email,
        mobile=payload.mobile,
        password=payload.password,
        ip_address=get_client_ip(request),
    )
    return StaffResponse(
        staff_id=staff_link.id,
        user_id=staff_user.id,
        full_name=staff_user.full_name,
        email=staff_user.email,
        mobile=staff_user.mobile,
        is_active=staff_link.is_active,
        created_at=staff_link.created_at,
    )


@router.get("/staff/{staff_id}", response_model=StaffResponse)
def get_shop_staff_member(
    staff_id: uuid.UUID,
    _: User = Depends(require_roles(UserRole.SHOP_OWNER)),
    shop: Shop = Depends(get_active_shop),
    db: Session = Depends(get_db),
) -> StaffResponse:
    row = db.execute(
        select(ShopStaff, User)
        .join(User, ShopStaff.user_id == User.id)
        .where(ShopStaff.id == staff_id, ShopStaff.shop_id == shop.id)
    ).first()
    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Staff member not found in your shop.",
        )
    staff_link, user = row
    return StaffResponse(
        staff_id=staff_link.id,
        user_id=user.id,
        full_name=user.full_name,
        email=user.email,
        mobile=user.mobile,
        is_active=staff_link.is_active and user.is_active,
        created_at=staff_link.created_at,
    )


@router.patch("/staff/{staff_id}/toggle", response_model=StaffResponse)
def toggle_shop_staff(
    staff_id: uuid.UUID,
    current_user: User = Depends(require_roles(UserRole.SHOP_OWNER)),
    shop: Shop = Depends(get_active_shop),
    db: Session = Depends(get_db),
) -> StaffResponse:
    staff_link = db.scalar(
        select(ShopStaff).where(ShopStaff.id == staff_id, ShopStaff.shop_id == shop.id)
    )
    if not staff_link:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Staff member not found in your shop.",
        )
    user = db.scalar(select(User).where(User.id == staff_link.user_id))
    staff_link.is_active = not staff_link.is_active
    if user:
        user.is_active = staff_link.is_active
    record_audit(
        db,
        action="STAFF_TOGGLE",
        resource_type="shop_staff",
        resource_id=str(staff_link.id),
        user_id=current_user.id,
        shop_id=shop.id,
        metadata={"is_active": staff_link.is_active},
    )
    db.commit()
    return StaffResponse(
        staff_id=staff_link.id,
        user_id=user.id,
        full_name=user.full_name,
        email=user.email,
        mobile=user.mobile,
        is_active=staff_link.is_active,
        created_at=staff_link.created_at,
    )


@router.get("/jobs", response_model=list[PrintJobResponse])
def list_owner_jobs(
    status_filter: Optional[JobStatus] = Query(default=None, alias="status"),
    shop: Shop = Depends(get_active_shop),
    db: Session = Depends(get_db),
) -> list[PrintJobResponse]:
    return list_shop_jobs(db, shop=shop, status_filter=status_filter)


@router.get("/jobs/{job_id}", response_model=PrintJobResponse)
def get_owner_job(
    job_id: uuid.UUID,
    shop: Shop = Depends(get_active_shop),
    db: Session = Depends(get_db),
) -> PrintJobResponse:
    return get_shop_job(db, shop=shop, job_id=job_id)


@router.patch("/jobs/{job_id}/status", response_model=PrintJobResponse)
def patch_owner_job_status(
    request: Request,
    job_id: uuid.UUID,
    payload: JobStatusUpdateRequest,
    current_user: User = Depends(require_roles(UserRole.SHOP_OWNER, UserRole.STAFF)),
    shop: Shop = Depends(get_active_shop),
    db: Session = Depends(get_db),
) -> PrintJobResponse:
    return update_shop_job_status(
        db,
        user=current_user,
        shop=shop,
        job_id=job_id,
        new_status=payload.status,
        message=payload.message,
        ip_address=get_client_ip(request),
    )


@router.get("/jobs/{job_id}/file")
def download_owner_job_file(
    job_id: uuid.UUID,
    shop: Shop = Depends(get_active_shop),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    stream, media_type, original_filename = resolve_shop_job_file(
        db,
        shop=shop,
        job_id=job_id,
    )
    return build_streaming_file_response(
        stream,
        media_type=media_type,
        filename=original_filename,
    )


@router.patch("/jobs/{job_id}/quote", response_model=PrintJobResponse)
def patch_owner_job_quote(
    request: Request,
    job_id: uuid.UUID,
    payload: JobQuoteRequest,
    current_user: User = Depends(require_roles(UserRole.SHOP_OWNER)),
    shop: Shop = Depends(get_active_shop),
    db: Session = Depends(get_db),
) -> PrintJobResponse:
    return quote_shop_job(
        db,
        user=current_user,
        shop=shop,
        job_id=job_id,
        total_pages=payload.total_pages,
        total_amount=payload.total_amount,
        ip_address=get_client_ip(request),
    )


@router.patch("/jobs/{job_id}/mark-cash-paid", response_model=PrintJobResponse)
def patch_owner_job_mark_cash_paid(
    request: Request,
    job_id: uuid.UUID,
    current_user: User = Depends(require_roles(UserRole.SHOP_OWNER)),
    shop: Shop = Depends(get_active_shop),
    db: Session = Depends(get_db),
) -> PrintJobResponse:
    job = mark_job_cash_paid(
        db,
        user=current_user,
        shop=shop,
        job_id=job_id,
        ip_address=get_client_ip(request),
    )
    return _build_job_response(db, job, shop_code=shop.shop_code)


@router.patch("/refunds/{refund_id}/mark-cash-returned", response_model=RefundResponse)
def patch_owner_refund_mark_cash_returned(
    request: Request,
    refund_id: uuid.UUID,
    current_user: User = Depends(require_roles(UserRole.SHOP_OWNER)),
    shop: Shop = Depends(get_active_shop),
    db: Session = Depends(get_db),
) -> RefundResponse:
    return mark_cash_refund_returned(
        db,
        user=current_user,
        shop=shop,
        refund_id=refund_id,
        ip_address=get_client_ip(request),
    )


@router.get("/payments", response_model=list[OwnerPaymentResponse])
def get_owner_payments(
    _: User = Depends(require_roles(UserRole.SHOP_OWNER, UserRole.STAFF)),
    shop: Shop = Depends(get_active_shop),
    db: Session = Depends(get_db),
) -> list[OwnerPaymentResponse]:
    return list_shop_payments(db, shop=shop)


@router.post("/devices", response_model=DeviceCreateResponse, status_code=status.HTTP_201_CREATED)
def post_owner_device(
    request: Request,
    payload: DeviceCreateRequest,
    current_user: User = Depends(require_roles(UserRole.SHOP_OWNER)),
    shop: Shop = Depends(get_active_shop),
    db: Session = Depends(get_db),
) -> DeviceCreateResponse:
    return create_shop_device(
        db,
        owner=current_user,
        shop=shop,
        name=payload.name,
        ip_address=get_client_ip(request),
    )


@router.get("/devices", response_model=list[DeviceListItemResponse])
def get_owner_devices(
    _: User = Depends(require_roles(UserRole.SHOP_OWNER, UserRole.STAFF)),
    shop: Shop = Depends(get_active_shop),
    db: Session = Depends(get_db),
) -> list[DeviceListItemResponse]:
    return list_shop_devices(db, shop=shop)


@router.patch("/devices/{device_id}/revoke", response_model=DeviceListItemResponse)
def patch_owner_device_revoke(
    request: Request,
    device_id: uuid.UUID,
    current_user: User = Depends(require_roles(UserRole.SHOP_OWNER)),
    shop: Shop = Depends(get_active_shop),
    db: Session = Depends(get_db),
) -> DeviceListItemResponse:
    return revoke_shop_device(
        db,
        owner=current_user,
        shop=shop,
        device_id=device_id,
        ip_address=get_client_ip(request),
    )
