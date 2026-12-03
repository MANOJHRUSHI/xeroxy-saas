from typing import Optional

from fastapi import APIRouter, Body, Depends, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.api.deps import bearer_scheme, get_current_user
from app.core.rate_limit import get_client_ip, limiter
from app.db.session import get_db
from app.models.user import User
from app.schemas.auth import (
    CustomerRegisterRequest,
    ForgotPasswordRequest,
    LoginRequest,
    LogoutRequest,
    MessageResponse,
    RefreshRequest,
    ResendVerificationRequest,
    ResetPasswordRequest,
    ShopRegisterRequest,
    ShopRegistrationResponse,
    TokenResponse,
    UserResponse,
    VerifyEmailRequest,
)
from app.services.auth_service import (
    authenticate_user,
    build_user_response,
    logout_user,
    refresh_tokens,
    register_customer,
    register_shop_owner,
    request_email_verification,
    request_password_reset,
    reset_password,
    verify_email_token,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit("10/minute")
def register_customer_endpoint(
    request: Request,
    payload: CustomerRegisterRequest,
    db: Session = Depends(get_db),
) -> TokenResponse:
    return register_customer(db, payload, ip_address=get_client_ip(request))


@router.post("/register-shop", response_model=ShopRegistrationResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit("10/minute")
def register_shop_endpoint(
    request: Request,
    payload: ShopRegisterRequest,
    db: Session = Depends(get_db),
) -> ShopRegistrationResponse:
    return register_shop_owner(db, payload, ip_address=get_client_ip(request))


@router.post("/login", response_model=TokenResponse)
@limiter.limit("20/minute")
def login_endpoint(
    request: Request,
    payload: LoginRequest,
    db: Session = Depends(get_db),
) -> TokenResponse:
    return authenticate_user(db, payload.email, payload.password, ip_address=get_client_ip(request))


@router.post("/refresh", response_model=TokenResponse)
@limiter.limit("10/minute")
def refresh_endpoint(
    request: Request,
    payload: RefreshRequest,
    db: Session = Depends(get_db),
) -> TokenResponse:
    return refresh_tokens(db, payload.refresh_token)


@router.post("/logout", response_model=MessageResponse, status_code=status.HTTP_200_OK)
def logout_endpoint(
    request: Request,
    payload: Optional[LogoutRequest] = Body(default=None),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> MessageResponse:
    access_token = (
        credentials.credentials
        if credentials and credentials.scheme.lower() == "bearer"
        else None
    )
    refresh_token = payload.refresh_token if payload else None
    logout_user(
        db,
        access_token=access_token,
        refresh_token=refresh_token,
        ip_address=get_client_ip(request),
    )
    return MessageResponse(message="Logged out successfully.")


@router.post("/verify-email", response_model=MessageResponse)
@limiter.limit("10/minute")
def verify_email_post_endpoint(
    request: Request,
    payload: VerifyEmailRequest,
    db: Session = Depends(get_db),
) -> MessageResponse:
    verify_email_token(db, payload.token)
    return MessageResponse(message="Email verified successfully.")


@router.get("/verify-email", response_model=MessageResponse)
@limiter.limit("10/minute")
def verify_email_get_endpoint(
    request: Request,
    token: str = Query(...),
    db: Session = Depends(get_db),
) -> MessageResponse:
    verify_email_token(db, token)
    return MessageResponse(message="Email verified successfully.")


@router.post("/resend-verification", response_model=MessageResponse)
@limiter.limit("5/minute")
def resend_verification_endpoint(
    request: Request,
    payload: ResendVerificationRequest,
    db: Session = Depends(get_db),
) -> MessageResponse:
    request_email_verification(db, payload.email)
    return MessageResponse(message="If the account exists and is unverified, a verification email has been sent.")


@router.post("/forgot-password", response_model=MessageResponse)
@limiter.limit("5/minute")
def forgot_password_endpoint(
    request: Request,
    payload: ForgotPasswordRequest,
    db: Session = Depends(get_db),
) -> MessageResponse:
    request_password_reset(db, payload.email)
    return MessageResponse(message="If an account with that email exists, a password reset link has been sent.")


@router.post("/reset-password", response_model=MessageResponse)
@limiter.limit("10/minute")
def reset_password_endpoint(
    request: Request,
    payload: ResetPasswordRequest,
    db: Session = Depends(get_db),
) -> MessageResponse:
    reset_password(db, payload.token, payload.new_password)
    return MessageResponse(message="Password reset successfully.")


@router.get("/me", response_model=UserResponse)
def me_endpoint(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserResponse:
    return build_user_response(db, current_user)
