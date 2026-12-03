from datetime import datetime, timezone
from typing import Callable, Optional
import uuid

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import decode_token, hash_token
from app.db.session import get_db
from app.models.device import Device
from app.models.enums import SubscriptionStatus, UserRole
from app.models.shop import Shop, ShopStaff, Subscription
from app.models.user import RevokedToken, User
from app.services.subscription_service import evaluate_subscription_state

bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if not credentials or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials were not provided.",
        )

    try:
        payload = decode_token(credentials.credentials, expected_type="access")
        user_id = uuid.UUID(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token.",
        ) from exc

    user = db.scalar(select(User).where(User.id == user_id))
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account not found or inactive.",
        )

    if payload.get("ver") != user.token_version:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has been invalidated. Please log in again.",
        )

    jti = payload.get("jti")
    if jti and db.scalar(select(RevokedToken.jti).where(RevokedToken.jti == jti)):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has been revoked.",
        )

    if user.role == UserRole.STAFF:
        staff_link = db.scalar(
            select(ShopStaff).where(ShopStaff.user_id == user.id, ShopStaff.is_active.is_(True))
        )
        if not staff_link:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Staff assignment is inactive.",
            )

    return user


def require_roles(*allowed_roles: UserRole) -> Callable[[User], User]:
    def dependency(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions for this resource.",
            )
        return current_user

    return dependency


def get_current_shop(
    current_user: User = Depends(require_roles(UserRole.SHOP_OWNER, UserRole.STAFF)),
    db: Session = Depends(get_db),
) -> Shop:
    """Resolve the tenant shop solely from the authenticated user."""
    if current_user.role == UserRole.SHOP_OWNER:
        shop = db.scalar(select(Shop).where(Shop.owner_id == current_user.id))
    else:
        staff_link = db.scalar(
            select(ShopStaff).where(
                ShopStaff.user_id == current_user.id,
                ShopStaff.is_active.is_(True),
            )
        )
        shop = db.scalar(select(Shop).where(Shop.id == staff_link.shop_id)) if staff_link else None

    if not shop:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Associated shop not found.",
        )
    return shop


def ensure_shop_active(db: Session, shop: Shop) -> Shop:
    """Enforce that a shop is active and its subscription/trial (including grace) has not expired."""
    if not shop.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Shop is inactive. Please contact support.",
        )

    subscription = db.scalar(select(Subscription).where(Subscription.shop_id == shop.id))
    if not subscription:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Shop subscription not found.",
        )

    eff_status, in_grace, _, _, _ = evaluate_subscription_state(db, subscription, commit_if_changed=True)

    if eff_status in (SubscriptionStatus.SUSPENDED, SubscriptionStatus.CANCELLED):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Shop subscription is {eff_status.value.lower()}. Please renew your plan.",
        )

    if eff_status == SubscriptionStatus.EXPIRED or (
        eff_status == SubscriptionStatus.PAST_DUE and not in_grace
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your shop subscription or trial has expired. Please renew your plan.",
        )

    return shop


def get_active_shop(
    shop: Shop = Depends(get_current_shop),
    db: Session = Depends(get_db),
) -> Shop:
    """Enforce that the resolved shop is active and its subscription/trial has not expired."""
    return ensure_shop_active(db, shop)


def get_active_agent_device(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> tuple[Device, Shop]:
    """Authenticate an agent device via bearer token and resolve its active shop solely from DB."""
    if not credentials or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Device authentication credentials were not provided.",
        )

    token_hash = hash_token(credentials.credentials.strip())
    device = db.scalar(select(Device).where(Device.token_hash == token_hash))
    if not device:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid device token.",
        )

    if not device.is_active or device.revoked_at is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Device token has been revoked.",
        )

    shop = db.scalar(select(Shop).where(Shop.id == device.shop_id))
    if not shop:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Associated shop not found.",
        )

    ensure_shop_active(db, shop)
    return device, shop
