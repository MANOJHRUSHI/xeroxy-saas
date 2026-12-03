import sys
from typing import Optional

from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.security import hash_password
from app.db.session import create_db_engine
from app.models.enums import UserRole
from app.models.user import User
from app.services.audit_service import record_audit

_EMAIL_ADAPTER = TypeAdapter(EmailStr)
_DISALLOWED_ADMIN_TLDS = (".local", ".test", ".localhost", ".invalid")


def validate_admin_email(email: str) -> str:
    """Validate admin email matches login EmailStr rules and uses a real domain (no .local/.test)."""
    cleaned = email.strip().lower()
    try:
        validated = str(_EMAIL_ADAPTER.validate_python(cleaned)).lower()
    except ValidationError as exc:
        raise ValueError(
            "ADMIN_EMAIL must be a valid email address accepted by login."
        ) from exc

    domain = validated.rsplit("@", 1)[-1]
    if "." not in domain or any(domain.endswith(tld) or domain == tld.lstrip(".") for tld in _DISALLOWED_ADMIN_TLDS):
        raise ValueError(
            "ADMIN_EMAIL must use a real-looking domain (domains ending in .local or .test are not allowed)."
        )
    return validated


def bootstrap_admin(
    db: Session,
    *,
    email: Optional[str],
    password: Optional[str],
) -> tuple[User, bool]:
    """Create the initial SUPER_ADMIN user if none exists. Safe to run repeatedly."""
    if not email or not email.strip():
        raise ValueError("ADMIN_EMAIL must be set via environment variable.")
    if not password or not password.strip():
        raise ValueError("BOOTSTRAP_ADMIN_PASSWORD must be set via environment variable.")

    normalized_email = validate_admin_email(email)

    existing_admin = db.scalar(select(User).where(User.role == UserRole.SUPER_ADMIN))
    if existing_admin is not None:
        return existing_admin, False

    existing_user = db.scalar(select(User).where(User.email == normalized_email))
    if existing_user is not None:
        return existing_user, False

    admin_user = User(
        email=normalized_email,
        full_name="Super Admin",
        password_hash=hash_password(password),
        role=UserRole.SUPER_ADMIN,
        is_active=True,
        email_verified=True,
    )
    db.add(admin_user)
    db.flush()

    record_audit(
        db,
        action="ADMIN_BOOTSTRAP",
        resource_type="user",
        resource_id=str(admin_user.id),
        user_id=admin_user.id,
    )
    db.commit()
    db.refresh(admin_user)
    return admin_user, True


def main() -> int:
    try:
        settings = Settings()
    except Exception as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    engine = create_db_engine(settings.database_url)
    SessionFactory = sessionmaker(
        bind=engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    try:
        with SessionFactory() as db:
            user, created = bootstrap_admin(
                db,
                email=settings.admin_email,
                password=settings.bootstrap_admin_password,
            )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()

    if created:
        print(f"Created admin user: {user.email}")
    else:
        print(f"Admin user already exists ({user.email}); skipping.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
