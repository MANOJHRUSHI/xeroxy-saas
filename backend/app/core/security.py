from datetime import datetime, timedelta, timezone
import hashlib
from typing import Any, Optional
import uuid

import bcrypt
import jwt

from app.core.config import get_settings

MAX_BCRYPT_PASSWORD_BYTES = 72


def validate_password_byte_length(password: str) -> str:
    """Enforce bcrypt's 72-byte UTF-8 input ceiling without silently truncating."""
    if len(password.encode("utf-8")) > MAX_BCRYPT_PASSWORD_BYTES:
        raise ValueError("Password must be at most 72 bytes in UTF-8 encoding.")
    return password


def hash_password(password: str) -> str:
    """Hash a plaintext password using bcrypt."""
    validate_password_byte_length(password)
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    encoded = plain_password.encode("utf-8")
    if len(encoded) > MAX_BCRYPT_PASSWORD_BYTES:
        return False
    try:
        return bcrypt.checkpw(encoded, password_hash.encode("utf-8"))
    except ValueError:
        return False


def _create_token(payload: dict[str, Any], expires_delta: timedelta) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    to_encode = {
        **payload,
        "iat": int(now.timestamp()),
        "exp": int((now + expires_delta).timestamp()),
    }
    return jwt.encode(
        to_encode,
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )


def create_access_token(
    user_id: str,
    role: str,
    shop_id: Optional[str] = None,
    token_version: int = 1,
) -> str:
    settings = get_settings()
    payload: dict[str, Any] = {
        "sub": user_id,
        "role": role,
        "type": "access",
        "ver": token_version,
        "jti": uuid.uuid4().hex,
    }
    if shop_id:
        payload["shop_id"] = shop_id
    return _create_token(payload, timedelta(minutes=settings.access_token_expire_minutes))


def create_refresh_token(user_id: str, token_version: int = 1) -> str:
    settings = get_settings()
    return _create_token(
        {
            "sub": user_id,
            "type": "refresh",
            "ver": token_version,
            "jti": uuid.uuid4().hex,
        },
        timedelta(days=settings.refresh_token_expire_days),
    )


def create_email_verification_token(
    user_id: str,
    email: str,
    token_version: int = 1,
) -> str:
    settings = get_settings()
    return _create_token(
        {
            "sub": user_id,
            "email": email,
            "type": "email_verify",
            "ver": token_version,
            "jti": uuid.uuid4().hex,
        },
        timedelta(hours=settings.email_verify_token_expire_hours),
    )


def create_password_reset_token(user_id: str, token_version: int = 1) -> str:
    settings = get_settings()
    return _create_token(
        {
            "sub": user_id,
            "type": "password_reset",
            "ver": token_version,
            "jti": uuid.uuid4().hex,
        },
        timedelta(minutes=settings.password_reset_token_expire_minutes),
    )


def hash_token(raw_value: str) -> str:
    """Return deterministic SHA-256 hex digest for storing pairing codes and device tokens."""
    return hashlib.sha256(raw_value.encode("utf-8")).hexdigest()


def decode_token(token: str, expected_type: Optional[str] = None) -> dict[str, Any]:
    settings = get_settings()
    payload = jwt.decode(
        token,
        settings.jwt_secret_key,
        algorithms=[settings.jwt_algorithm],
    )
    if expected_type and payload.get("type") != expected_type:
        raise jwt.InvalidTokenError(f"Unexpected token type: expected {expected_type}")
    return payload
