from typing import Optional
import uuid

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.rate_limit import get_client_ip
from app.db.session import get_db
from app.models.enums import SubscriptionStatus, UserRole
from app.models.user import User
from app.schemas.subscriptions import (
    AdminExtendSubscriptionRequest,
    AdminPlanUpdateRequest,
    AdminShopActionRequest,
    AdminShopResponse,
    AdminSubscriptionResponse,
    PublicPlanResponse,
)
from app.services.subscription_service import (
    admin_extend_subscription,
    admin_list_shops,
    admin_list_subscriptions,
    admin_suspend_shop,
    admin_unsuspend_shop,
    admin_update_plan,
)

router = APIRouter(prefix="/admin", tags=["Platform Admin"])


@router.get("/shops", response_model=list[AdminShopResponse])
def admin_get_shops(
    status_filter: Optional[SubscriptionStatus] = Query(default=None, alias="status"),
    _: User = Depends(require_roles(UserRole.SUPER_ADMIN)),
    db: Session = Depends(get_db),
) -> list[AdminShopResponse]:
    return admin_list_shops(db, status_filter=status_filter)


@router.patch("/shops/{shop_id}/suspend", response_model=AdminShopResponse)
def admin_patch_suspend_shop(
    request: Request,
    shop_id: uuid.UUID,
    payload: AdminShopActionRequest,
    admin: User = Depends(require_roles(UserRole.SUPER_ADMIN)),
    db: Session = Depends(get_db),
) -> AdminShopResponse:
    return admin_suspend_shop(
        db,
        admin=admin,
        shop_id=shop_id,
        reason=payload.reason,
        ip_address=get_client_ip(request),
    )


@router.patch("/shops/{shop_id}/unsuspend", response_model=AdminShopResponse)
def admin_patch_unsuspend_shop(
    request: Request,
    shop_id: uuid.UUID,
    payload: AdminShopActionRequest,
    admin: User = Depends(require_roles(UserRole.SUPER_ADMIN)),
    db: Session = Depends(get_db),
) -> AdminShopResponse:
    return admin_unsuspend_shop(
        db,
        admin=admin,
        shop_id=shop_id,
        reason=payload.reason,
        ip_address=get_client_ip(request),
    )


@router.get("/subscriptions", response_model=list[AdminSubscriptionResponse])
def admin_get_subscriptions(
    _: User = Depends(require_roles(UserRole.SUPER_ADMIN)),
    db: Session = Depends(get_db),
) -> list[AdminSubscriptionResponse]:
    return admin_list_subscriptions(db)


@router.patch("/subscriptions/{shop_id}/extend", response_model=AdminSubscriptionResponse)
def admin_patch_extend_subscription(
    request: Request,
    shop_id: uuid.UUID,
    payload: AdminExtendSubscriptionRequest,
    admin: User = Depends(require_roles(UserRole.SUPER_ADMIN)),
    db: Session = Depends(get_db),
) -> AdminSubscriptionResponse:
    return admin_extend_subscription(
        db,
        admin=admin,
        shop_id=shop_id,
        days=payload.days,
        reason=payload.reason,
        ip_address=get_client_ip(request),
    )


@router.patch("/plans/{code}", response_model=PublicPlanResponse)
def admin_patch_plan(
    request: Request,
    code: str,
    payload: AdminPlanUpdateRequest,
    admin: User = Depends(require_roles(UserRole.SUPER_ADMIN)),
    db: Session = Depends(get_db),
) -> PublicPlanResponse:
    return admin_update_plan(
        db,
        admin=admin,
        code=code,
        payload=payload,
        ip_address=get_client_ip(request),
    )
