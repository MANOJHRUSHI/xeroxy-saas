from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Annotated, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

DEFAULT_JWT_SECRET_KEY = "dev-only-insecure-jwt-secret-key-change-me"
MIN_PRODUCTION_JWT_SECRET_LENGTH = 32


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        populate_by_name=True,
    )

    app_name: str = "Xeroxy SaaS API"
    app_env: str = "development"
    database_url: str = "sqlite:///./xeroxy.db"
    frontend_base_url: str = "http://localhost:5173"
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://localhost:5173"]
    )
    jwt_secret_key: str = Field(
        default=DEFAULT_JWT_SECRET_KEY,
        validation_alias=AliasChoices("SECRET_KEY", "JWT_SECRET_KEY"),
    )
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    email_verify_token_expire_hours: int = 24
    password_reset_token_expire_minutes: int = 30
    admin_email: str | None = None
    bootstrap_admin_password: str | None = None

    storage_backend: str = "local"
    storage_dir: str = "./storage"
    supabase_url: str = ""
    supabase_service_role_key: str = ""
    supabase_bucket: str = "uploads"
    max_upload_mb: int = Field(default=20, ge=1)
    file_retention_hours: int = Field(default=24, ge=1)
    file_retention_days: int = Field(default=1, ge=1)
    cleanup_enabled: bool | None = None
    cleanup_interval_minutes: int = Field(default=60, ge=1)
    pending_job_expiry_hours: int = Field(default=24, ge=1)
    max_pending_jobs_per_customer: int = Field(default=5, ge=1)
    max_pending_public_jobs_per_shop: int = Field(default=50, ge=1)
    max_pages_per_job: int = Field(default=500, ge=1)
    rate_limit_enabled: bool = True
    trusted_proxy_count: int = Field(default=0, ge=0)
    payments_provider: str = Field(
        default="demo",
        validation_alias=AliasChoices("PAYMENT_PROVIDER", "PAYMENTS_PROVIDER"),
    )
    allow_demo_payments: bool = False
    pairing_code_expire_minutes: int = Field(default=10, ge=1)
    max_print_retries: int = Field(default=3, ge=1)
    claim_timeout_minutes: int = Field(default=10, ge=1)
    grace_days: int = Field(default=3, ge=0)
    trial_duration_days: int = Field(default=3, ge=1)
    trial_max_devices: int = Field(default=5, ge=1)
    trial_max_jobs_per_month: int | None = Field(default=None, ge=1)
    shop_timezone: str = "Asia/Kolkata"
    agent_latest_version: str = "0.1.0"
    agent_download_url: str = ""
    agent_download_sha256: str = ""

    # Email service settings (SMTP or HTTP API)
    email_from: str = "no-reply@xeroxy.local"
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_use_tls: bool = True
    email_api_url: str | None = None
    email_api_key: str | None = None

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            return "sqlite:///./xeroxy.db"
        cleaned = value.strip()
        if cleaned.startswith("postgres://"):
            return "postgresql://" + cleaned[len("postgres://") :]
        return cleaned

    @field_validator("storage_backend", mode="before")
    @classmethod
    def normalize_storage_backend(cls, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            return "local"
        cleaned = value.strip().lower()
        if cleaned not in {"local", "supabase"}:
            raise ValueError("STORAGE_BACKEND must be 'local' or 'supabase'.")
        return cleaned

    @field_validator("supabase_url", mode="before")
    @classmethod
    def normalize_supabase_url(cls, value: Any) -> str:
        if not isinstance(value, str):
            return ""
        return value.strip().rstrip("/")

    @field_validator("supabase_service_role_key", mode="before")
    @classmethod
    def normalize_supabase_key(cls, value: Any) -> str:
        if not isinstance(value, str):
            return ""
        return value.strip()

    @field_validator("supabase_bucket", mode="before")
    @classmethod
    def normalize_supabase_bucket(cls, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            return "uploads"
        return value.strip()

    @field_validator("app_env", mode="before")
    @classmethod
    def normalize_app_env(cls, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            return "development"
        return value.strip().lower()

    @field_validator("payments_provider", mode="before")
    @classmethod
    def normalize_payments_provider(cls, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            return "demo"
        normalized = value.strip().lower()
        if normalized not in {"demo", "razorpay"}:
            raise ValueError("PAYMENTS_PROVIDER must be 'demo' or 'razorpay'.")
        return normalized

    @field_validator("shop_timezone", mode="before")
    @classmethod
    def validate_shop_timezone(cls, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            return "Asia/Kolkata"
        cleaned = value.strip()
        try:
            ZoneInfo(cleaned)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Invalid SHOP_TIMEZONE: '{cleaned}'.") from exc
        return cleaned

    @field_validator("frontend_base_url", mode="before")
    @classmethod
    def strip_trailing_slash(cls, value: Any) -> str:
        if not isinstance(value, str):
            return "http://localhost:5173"
        return value.strip().rstrip("/")

    @field_validator("agent_latest_version", mode="before")
    @classmethod
    def normalize_agent_latest_version(cls, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            return "0.1.0"
        return value.strip()

    @field_validator("agent_download_url", mode="before")
    @classmethod
    def normalize_agent_download_url(cls, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            return ""
        return value.strip()

    @field_validator("agent_download_sha256", mode="before")
    @classmethod
    def normalize_agent_download_sha256(cls, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            return ""
        cleaned = value.strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", cleaned):
            raise ValueError("AGENT_DOWNLOAD_SHA256 must be a 64-character hexadecimal SHA256 checksum.")
        return cleaned

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: Any) -> list[str]:
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                if not isinstance(parsed, list):
                    raise ValueError("CORS_ORIGINS JSON value must be a list of strings.")
                return [str(item).strip() for item in parsed if str(item).strip()]
            return [origin.strip() for origin in raw.split(",") if origin.strip()]
        if isinstance(value, (list, tuple)):
            return [str(item).strip() for item in value if str(item).strip()]
        raise ValueError("CORS_ORIGINS must be a list or comma-separated string.")

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def is_cleanup_enabled(self) -> bool:
        if self.cleanup_enabled is not None:
            return self.cleanup_enabled
        return self.is_production

    @property
    def storage_root(self) -> Path:
        raw = Path(self.storage_dir)
        if raw.is_absolute():
            return raw.resolve()
        backend_dir = Path(__file__).resolve().parents[2]
        return (backend_dir / raw).resolve()

    @property
    def qr_dir(self) -> Path:
        return self.storage_root / "qr_codes"

    @property
    def uploads_dir(self) -> Path:
        return self.storage_root / "uploads"

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Settings":
        is_postgres = self.database_url.startswith("postgresql") or self.database_url.startswith(
            "postgres://"
        )
        if is_postgres and (
            not self.jwt_secret_key or self.jwt_secret_key == DEFAULT_JWT_SECRET_KEY
        ):
            raise ValueError(
                "Refusing to start with a PostgreSQL DATABASE_URL and default/empty "
                "SECRET_KEY / JWT_SECRET_KEY."
            )

        if (
            self.storage_backend == "supabase"
            and (not self.supabase_url or not self.supabase_service_role_key or not self.supabase_bucket)
        ):
            raise ValueError(
                "STORAGE_BACKEND=supabase requires SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY, and SUPABASE_BUCKET."
            )

        if not self.is_production:
            return self

        if (
            not self.jwt_secret_key
            or self.jwt_secret_key == DEFAULT_JWT_SECRET_KEY
            or len(self.jwt_secret_key) < MIN_PRODUCTION_JWT_SECRET_LENGTH
        ):
            raise ValueError(
                "Refusing to start in production: SECRET_KEY / JWT_SECRET_KEY must not be the "
                "default placeholder and must be at least 32 characters long."
            )

        if not self.bootstrap_admin_password or not self.bootstrap_admin_password.strip():
            raise ValueError(
                "Refusing to start in production: BOOTSTRAP_ADMIN_PASSWORD must be "
                "explicitly configured via environment variable (no default exists)."
            )

        if self.payments_provider == "demo" and not self.allow_demo_payments:
            raise ValueError(
                "Refusing to start in production: PAYMENTS_PROVIDER=demo is forbidden "
                "unless ALLOW_DEMO_PAYMENTS=true is set explicitly."
            )

        return self


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
