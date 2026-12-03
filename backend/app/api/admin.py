import uuid

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.rate_limit import get_client_ip
from app.db.session import get_db
from app.models.enums import UserRole
from app.models.user import User
from app.schemas.subscriptions import (
    AdminExtendSubscriptionRequest,
    AdminPlanUpdateRequest,
    AdminShopResponse,
    AdminSubscriptionResponse,
    PublicPlanResponse,
)
from app.services.subscription_service import (
    admin_extend_subscription,
    admin_list_shops,
    admin_list_subscriptions,
    admin_update_plan,
)

router = APIRouter(prefix="/admin", tags=["Platform Admin"])


@router.get("/shops", response_model=list[AdminShopResponse])
def admin_get_shops(
    _: User = Depends(require_roles(UserRole.SUPER_ADMIN)),
    db: Session = Depends(get_db),
) -> list[AdminShopResponse]:
    return admin_list_shops(db)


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
