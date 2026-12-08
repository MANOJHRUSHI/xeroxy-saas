from datetime import datetime, timedelta, timezone
from typing import Optional
import uuid

import jwt
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import (
    create_access_token,
    create_email_verification_token,
    create_password_reset_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.models.enums import SubscriptionStatus, UserRole
from app.models.shop import QRCode, Shop, ShopPricing, ShopStaff, Subscription
from app.models.user import RevokedToken, User
from app.schemas.auth import (
    CustomerRegisterRequest,
    ShopRegisterRequest,
    ShopRegistrationResponse,
    TokenResponse,
    UserResponse,
)
from app.services.audit_service import record_audit
from app.services.email_service import send_email
from app.services.qr_service import generate_shop_qr_png

TRIAL_DURATION_DAYS = 3


def resolve_user_shop(db: Session, user: User) -> Optional[Shop]:
    """Return the Shop associated with a SHOP_OWNER or STAFF user."""
    if user.role == UserRole.SHOP_OWNER:
        return db.scalar(select(Shop).where(Shop.owner_id == user.id))
    if user.role == UserRole.STAFF:
        staff_row = db.scalar(
            select(ShopStaff).where(ShopStaff.user_id == user.id, ShopStaff.is_active.is_(True))
        )
        if staff_row:
            return db.scalar(select(Shop).where(Shop.id == staff_row.shop_id))
    return None


def build_user_response(db: Session, user: User) -> UserResponse:
    shop = resolve_user_shop(db, user)
    return UserResponse(
        id=user.id,
        email=user.email,
        mobile=user.mobile,
        full_name=user.full_name,
        role=user.role,
        is_active=user.is_active,
        email_verified=user.email_verified,
        shop_id=shop.id if shop else None,
        shop_code=shop.shop_code if shop else None,
        created_at=user.created_at,
    )


def _generate_next_shop_code(db: Session) -> str:
    existing_codes = db.scalars(select(Shop.shop_code)).all()
    max_num = 1000
    for code in existing_codes:
        if code.startswith("SHOP") and code[4:].isdigit():
            max_num = max(max_num, int(code[4:]))
    return f"SHOP{max_num + 1}"


def _send_verification_email(db: Session, user: User) -> None:
    settings = get_settings()
    token = create_email_verification_token(
        str(user.id),
        user.email,
        token_version=user.token_version,
    )
    verify_link = f"{settings.frontend_base_url}/verify-email?token={token}"
    send_email(
        db,
        to_address=user.email,
        subject="Verify your Xeroxy email",
        template="email_verification",
        link=verify_link,
    )


def _issue_token_pair(db: Session, user: User, shop: Optional[Shop] = None) -> TokenResponse:
    resolved_shop = shop if shop is not None else resolve_user_shop(db, user)
    access = create_access_token(
        str(user.id),
        user.role.value,
        str(resolved_shop.id) if resolved_shop else None,
        token_version=user.token_version,
    )
    refresh = create_refresh_token(str(user.id), token_version=user.token_version)
    return TokenResponse(
        access_token=access,
        refresh_token=refresh,
        user=build_user_response(db, user),
    )


def _revoke_decoded_token(db: Session, decoded: dict) -> None:
    jti = decoded.get("jti")
    sub = decoded.get("sub")
    if not jti or not sub:
        return
    if db.scalar(select(RevokedToken.jti).where(RevokedToken.jti == jti)):
        return
    exp_ts = decoded.get("exp")
    expires_at = (
        datetime.fromtimestamp(exp_ts, tz=timezone.utc)
        if isinstance(exp_ts, (int, float))
        else datetime.now(timezone.utc)
    )
    db.add(
        RevokedToken(
            jti=jti,
            user_id=uuid.UUID(sub),
            expires_at=expires_at,
        )
    )


def register_customer(
    db: Session,
    payload: CustomerRegisterRequest,
    ip_address: Optional[str] = None,
) -> TokenResponse:
    normalized_email = payload.email.lower()
    if db.scalar(select(User).where(User.email == normalized_email)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    user = User(
        email=normalized_email,
        mobile=payload.mobile.strip() if payload.mobile else None,
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        role=UserRole.CUSTOMER,
        is_active=True,
        email_verified=False,
    )
    db.add(user)
    db.flush()

    record_audit(
        db,
        action="USER_REGISTER_CUSTOMER",
        resource_type="user",
        resource_id=str(user.id),
        user_id=user.id,
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(user)

    _send_verification_email(db, user)
    return _issue_token_pair(db, user)


def register_shop_owner(
    db: Session,
    payload: ShopRegisterRequest,
    ip_address: Optional[str] = None,
) -> ShopRegistrationResponse:
    normalized_email = payload.email.lower()
    if db.scalar(select(User).where(User.email == normalized_email)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    user = User(
        email=normalized_email,
        mobile=payload.mobile.strip(),
        full_name=payload.owner_name.strip(),
        password_hash=hash_password(payload.password),
        role=UserRole.SHOP_OWNER,
        is_active=True,
        email_verified=False,
    )
    db.add(user)
    db.flush()

    max_attempts = 5
    tried_codes: set[str] = set()
    shop: Optional[Shop] = None
    shop_code = ""
    for _ in range(max_attempts):
        candidate = _generate_next_shop_code(db)
        while candidate in tried_codes and candidate.startswith("SHOP") and candidate[4:].isdigit():
            candidate = f"SHOP{int(candidate[4:]) + 1}"
        tried_codes.add(candidate)

        candidate_shop = Shop(
            shop_code=candidate,
            owner_id=user.id,
            name=payload.shop_name.strip(),
            mobile=payload.mobile.strip(),
            email=normalized_email,
            address=payload.address.strip(),
            is_active=True,
            supports_a3=payload.supports_a3,
            supports_color=payload.supports_color,
            supports_duplex=payload.supports_duplex,
        )
        try:
            with db.begin_nested():
                db.add(candidate_shop)
                db.flush()
            shop = candidate_shop
            shop_code = candidate
            break
        except IntegrityError:
            continue

    if shop is None:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to allocate a unique shop code right now. Please try again.",
        )

    now = datetime.now(timezone.utc)
    pricing = ShopPricing(shop_id=shop.id)
    subscription = Subscription(
        shop_id=shop.id,
        plan_code="FREE_TRIAL",
        plan_name="FREE_TRIAL",
        status=SubscriptionStatus.TRIAL,
        starts_at=now,
        ends_at=now + timedelta(days=get_settings().trial_duration_days),
    )
    target_url, qr_path = generate_shop_qr_png(shop_code)
    qr_record = QRCode(
        shop_id=shop.id,
        target_url=target_url,
        image_path=str(qr_path),
    )
    db.add_all([pricing, subscription, qr_record])

    record_audit(
        db,
        action="SHOP_REGISTER",
        resource_type="shop",
        resource_id=str(shop.id),
        user_id=user.id,
        shop_id=shop.id,
        ip_address=ip_address,
        metadata={"shop_code": shop_code},
    )
    db.commit()
    db.refresh(user)
    db.refresh(shop)

    _send_verification_email(db, user)
    tokens = _issue_token_pair(db, user, shop=shop)
    return ShopRegistrationResponse(
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        user=tokens.user,
        shop_id=shop.id,
        shop_code=shop.shop_code,
        shop_name=shop.name,
        qr_target_url=target_url,
    )


def authenticate_user(
    db: Session,
    email: str,
    password: str,
    ip_address: Optional[str] = None,
) -> TokenResponse:
    user = db.scalar(select(User).where(User.email == email.lower()))
    if not user or not verify_password(password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is deactivated.",
        )

    shop = resolve_user_shop(db, user)
    if user.role == UserRole.STAFF:
        staff_row = db.scalar(select(ShopStaff).where(ShopStaff.user_id == user.id))
        if not staff_row or not staff_row.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Staff assignment is inactive.",
            )

    record_audit(
        db,
        action="USER_LOGIN",
        resource_type="user",
        resource_id=str(user.id),
        user_id=user.id,
        shop_id=shop.id if shop else None,
        ip_address=ip_address,
    )
    db.commit()
    return _issue_token_pair(db, user, shop=shop)


def refresh_tokens(db: Session, refresh_token: str) -> TokenResponse:
    try:
        decoded = decode_token(refresh_token, expected_type="refresh")
        user_id = uuid.UUID(decoded["sub"])
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token.",
        ) from exc

    jti = decoded.get("jti")
    if not jti:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token.",
        )

    user = db.scalar(
        select(User)
        .where(User.id == user_id, User.is_active.is_(True))
        .with_for_update()
    )
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or inactive.",
        )

    if decoded.get("ver") != user.token_version:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has been invalidated. Please log in again.",
        )

    if db.scalar(select(RevokedToken.jti).where(RevokedToken.jti == jti)):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has been revoked.",
        )

    _revoke_decoded_token(db, decoded)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has been revoked.",
        ) from exc
    return _issue_token_pair(db, user)


def logout_user(
    db: Session,
    *,
    access_token: Optional[str] = None,
    refresh_token: Optional[str] = None,
    ip_address: Optional[str] = None,
) -> None:
    user_id: Optional[uuid.UUID] = None
    for token, expected_type in ((access_token, "access"), (refresh_token, "refresh")):
        if not token:
            continue
        try:
            decoded = decode_token(token, expected_type=expected_type)
            _revoke_decoded_token(db, decoded)
            user_id = user_id or uuid.UUID(decoded["sub"])
        except (jwt.PyJWTError, KeyError, ValueError, TypeError):
            continue

    if user_id is not None:
        record_audit(
            db,
            action="USER_LOGOUT",
            resource_type="user",
            resource_id=str(user_id),
            user_id=user_id,
            ip_address=ip_address,
        )
    db.commit()


def verify_email_token(db: Session, token: str) -> User:
    try:
        decoded = decode_token(token, expected_type="email_verify")
        user_id = uuid.UUID(decoded["sub"])
        jti = decoded.get("jti")
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired email verification token.",
        ) from exc

    if not jti or db.scalar(select(RevokedToken.jti).where(RevokedToken.jti == jti)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email verification token has already been used.",
        )

    user = db.scalar(select(User).where(User.id == user_id, User.is_active.is_(True)))
    if not user or decoded.get("ver") != user.token_version:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid email verification token.",
        )

    user.email_verified = True
    _revoke_decoded_token(db, decoded)
    record_audit(
        db,
        action="USER_EMAIL_VERIFIED",
        resource_type="user",
        resource_id=str(user.id),
        user_id=user.id,
    )
    db.commit()
    db.refresh(user)
    return user


def request_email_verification(db: Session, email: str) -> None:
    user = db.scalar(select(User).where(User.email == email.lower(), User.is_active.is_(True)))
    if user and not user.email_verified:
        _send_verification_email(db, user)


def request_password_reset(db: Session, email: str) -> None:
    user = db.scalar(select(User).where(User.email == email.lower(), User.is_active.is_(True)))
    if not user:
        return
    settings = get_settings()
    token = create_password_reset_token(str(user.id), token_version=user.token_version)
    reset_link = f"{settings.frontend_base_url}/reset-password?token={token}"
    send_email(
        db,
        to_address=user.email,
        subject="Reset your Xeroxy password",
        template="password_reset",
        link=reset_link,
    )


def reset_password(db: Session, token: str, new_password: str) -> None:
    try:
        decoded = decode_token(token, expected_type="password_reset")
        user_id = uuid.UUID(decoded["sub"])
        jti = decoded.get("jti")
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired password reset token.",
        ) from exc

    if not jti or db.scalar(select(RevokedToken.jti).where(RevokedToken.jti == jti)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password reset token has already been used.",
        )

    user = db.scalar(select(User).where(User.id == user_id, User.is_active.is_(True)))
    if not user or decoded.get("ver") != user.token_version:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid password reset token.",
        )

    user.password_hash = hash_password(new_password)
    user.token_version += 1
    _revoke_decoded_token(db, decoded)
    record_audit(
        db,
        action="USER_PASSWORD_RESET",
        resource_type="user",
        resource_id=str(user.id),
        user_id=user.id,
    )
    db.commit()


def create_staff_account(
    db: Session,
    *,
    owner: User,
    shop: Shop,
    full_name: str,
    email: str,
    mobile: str,
    password: str,
    ip_address: Optional[str] = None,
) -> tuple[ShopStaff, User]:
    normalized_email = email.lower()
    if db.scalar(select(User).where(User.email == normalized_email)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    staff_user = User(
        email=normalized_email,
        mobile=mobile.strip(),
        full_name=full_name.strip(),
        password_hash=hash_password(password),
        role=UserRole.STAFF,
        is_active=True,
        email_verified=False,
    )
    db.add(staff_user)
    db.flush()

    staff_link = ShopStaff(shop_id=shop.id, user_id=staff_user.id, is_active=True)
    db.add(staff_link)
    db.flush()

    record_audit(
        db,
        action="STAFF_CREATE",
        resource_type="shop_staff",
        resource_id=str(staff_link.id),
        user_id=owner.id,
        shop_id=shop.id,
        ip_address=ip_address,
        metadata={"staff_user_id": str(staff_user.id)},
    )
    db.commit()
    db.refresh(staff_user)
    db.refresh(staff_link)
    return staff_link, staff_user
