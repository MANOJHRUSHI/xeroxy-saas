import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_active_shop, get_current_shop, require_roles
from app.core.rate_limit import get_client_ip, limiter
from app.db.session import get_db
from app.models.enums import UserRole
from app.models.shop import QRCode, Shop, ShopPricing, ShopStaff, Subscription
from app.models.user import User
from app.schemas.owner import (
    PricingResponse,
    PricingUpdateRequest,
    QRResponse,
    ShopDetailResponse,
    ShopUpdateRequest,
    StaffCreateRequest,
    StaffResponse,
    SubscriptionResponse,
)
from app.services.audit_service import record_audit
from app.services.auth_service import create_staff_account
from app.services.qr_service import build_shop_customer_url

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


@router.get("/subscription", response_model=SubscriptionResponse)
def get_shop_subscription(
    shop: Shop = Depends(get_current_shop),
    db: Session = Depends(get_db),
) -> Subscription:
    sub = db.scalar(select(Subscription).where(Subscription.shop_id == shop.id))
    if not sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subscription not found.")
    return sub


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
