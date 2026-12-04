from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from app.core.config import DEFAULT_JWT_SECRET_KEY, Settings
from app.db.session import create_db_engine, normalize_database_url
from app.main import app, create_app


def test_app_boots_health_and_production_secret_check() -> None:
    # 1. Default app boots and /health returns {"status": "ok"}
    with TestClient(app) as client:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        assert client.get("/docs").status_code == 200
        assert client.get("/redoc").status_code == 200

    # 2. Production mode rejects default JWT secret placeholder
    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(
            _env_file=None,
            app_env="production",
            jwt_secret_key=DEFAULT_JWT_SECRET_KEY,
            bootstrap_admin_password="strong-admin-password-value",
        )

    # 3. Production mode rejects JWT secret under 32 characters
    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(
            _env_file=None,
            app_env="production",
            jwt_secret_key="too-short-secret",
            bootstrap_admin_password="strong-admin-password-value",
        )

    # 4. Production mode rejects missing BOOTSTRAP_ADMIN_PASSWORD
    with pytest.raises(ValidationError, match="BOOTSTRAP_ADMIN_PASSWORD"):
        Settings(
            _env_file=None,
            app_env="production",
            jwt_secret_key="a" * 32,
            bootstrap_admin_password=None,
        )

    # 5. Production mode boots when secrets are valid and disables /docs and /redoc
    prod_settings = Settings(
        _env_file=None,
        app_env="production",
        jwt_secret_key="a" * 32,
        bootstrap_admin_password="strong-admin-password-value",
        payments_provider="razorpay",
        cors_origins="https://app.xeroxy.example,https://admin.xeroxy.example",
    )
    prod_app = create_app(prod_settings)
    with TestClient(prod_app) as prod_client:
        health_response = prod_client.get(
            "/health",
            headers={"Origin": "https://app.xeroxy.example"},
        )
        assert health_response.status_code == 200
        assert health_response.json() == {"status": "ok"}
        assert (
            health_response.headers.get("access-control-allow-origin")
            == "https://app.xeroxy.example"
        )
        assert prod_client.get("/docs").status_code == 404
        assert prod_client.get("/redoc").status_code == 404


def test_env_aliases_and_postgres_url_normalization(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "postgres://user:pass@db.example.com:5432/xeroxy")
    monkeypatch.setenv("SECRET_KEY", "x" * 32)
    monkeypatch.setenv("PAYMENT_PROVIDER", "razorpay")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", "StrongAdminPass123!")

    env_settings = Settings(_env_file=None)
    assert env_settings.database_url == "postgresql://user:pass@db.example.com:5432/xeroxy"
    assert env_settings.jwt_secret_key == "x" * 32
    assert env_settings.payments_provider == "razorpay"

    # Missing SECRET_KEY in production must fail cleanly
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings(_env_file=None)

    # Postgres DATABASE_URL with placeholder SECRET_KEY must fail even when APP_ENV != production
    with pytest.raises(ValidationError, match="PostgreSQL"):
        Settings(
            _env_file=None,
            app_env="development",
            database_url="postgresql://user:pass@host:5432/xeroxy",
            jwt_secret_key=DEFAULT_JWT_SECRET_KEY,
        )

    ok_dev_pg = Settings(
        _env_file=None,
        app_env="development",
        database_url="postgresql://user:pass@host:5432/xeroxy",
        jwt_secret_key="a" * 32,
    )
    assert ok_dev_pg.database_url.startswith("postgresql://")


def test_session_and_alembic_normalize_postgres_to_psycopg() -> None:
    from pathlib import Path

    assert (
        normalize_database_url("postgres://user:pass@host:5432/xeroxy")
        == "postgresql+psycopg://user:pass@host:5432/xeroxy"
    )
    assert (
        normalize_database_url("postgresql://user:pass@host:5432/xeroxy")
        == "postgresql+psycopg://user:pass@host:5432/xeroxy"
    )
    assert (
        normalize_database_url("postgresql+psycopg://user:pass@host:5432/xeroxy")
        == "postgresql+psycopg://user:pass@host:5432/xeroxy"
    )
    assert normalize_database_url("sqlite:///./xeroxy.db") == "sqlite:///./xeroxy.db"

    pg_engine = create_db_engine("postgres://user:pass@localhost:5432/xeroxy")
    try:
        assert pg_engine.url.drivername == "postgresql+psycopg"
    finally:
        pg_engine.dispose()

    pg_engine_2 = create_db_engine("postgresql://user:pass@localhost:5432/xeroxy")
    try:
        assert pg_engine_2.url.drivername == "postgresql+psycopg"
    finally:
        pg_engine_2.dispose()

    env_py = Path(__file__).resolve().parents[1] / "alembic" / "env.py"
    assert "normalize_database_url" in env_py.read_text(encoding="utf-8")


def test_agent_version_endpoint_returns_env_values_and_is_public(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.config import get_settings

    # Default response when env vars are unset (no auth needed)
    monkeypatch.delenv("AGENT_LATEST_VERSION", raising=False)
    monkeypatch.delenv("AGENT_DOWNLOAD_URL", raising=False)
    monkeypatch.delenv("AGENT_DOWNLOAD_SHA256", raising=False)
    get_settings.cache_clear()
    try:
        with TestClient(app) as client:
            res = client.get("/agent/version")
            assert res.status_code == 200
            assert res.json() == {
                "latest_version": "0.1.0",
                "download_url": None,
                "download_sha256": None,
            }

        sample_sha256 = "A" * 64
        # Configured env values returned cleanly (SHA256 normalized to lowercase)
        custom_settings = Settings(
            _env_file=None,
            agent_latest_version="0.2.5",
            agent_download_url="https://example.supabase.co/storage/v1/object/public/agent-releases/Xeroxy-Agent-Setup.exe",
            agent_download_sha256=sample_sha256,
        )
        custom_app = create_app(custom_settings)
        with TestClient(custom_app) as custom_client:
            res_custom = custom_client.get("/agent/version")
            assert res_custom.status_code == 200
            assert res_custom.json() == {
                "latest_version": "0.2.5",
                "download_url": "https://example.supabase.co/storage/v1/object/public/agent-releases/Xeroxy-Agent-Setup.exe",
                "download_sha256": sample_sha256.lower(),
            }

        with pytest.raises(ValidationError, match="AGENT_DOWNLOAD_SHA256"):
            Settings(_env_file=None, agent_download_sha256="not-a-valid-sha256")
    finally:
        get_settings.cache_clear()
