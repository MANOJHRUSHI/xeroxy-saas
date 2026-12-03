import logging
import smtplib

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.models.billing import EmailLog


def test_production_email_failure_logs_failed_row_and_does_not_leak_error(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("JWT_SECRET_KEY", "prod-secret-key-at-least-32-chars-long")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", "ProdBootstrapAdmin123!")
    monkeypatch.setenv("PAYMENTS_PROVIDER", "razorpay")
    monkeypatch.setenv("SMTP_HOST", "smtp.internal.test")
    get_settings.cache_clear()

    def failing_smtp(*args, **kwargs):
        raise RuntimeError("SMTP auth failed: secret-internal-host-detail")

    monkeypatch.setattr(smtplib, "SMTP", failing_smtp)

    with caplog.at_level(logging.ERROR):
        # 1. register-shop succeeds even when email sending fails
        reg_res = client.post(
            "/auth/register-shop",
            json={
                "shop_name": "Prod Fail Email Shop",
                "owner_name": "Prod Owner",
                "mobile": "9876543210",
                "email": "prodowner@example.com",
                "address": "1 Prod Street, Mumbai",
                "password": "ProdOwnerPassword123!",
            },
        )
        assert reg_res.status_code == 201, reg_res.text
        assert "secret-internal-host-detail" not in reg_res.text

        # 2. resend-verification succeeds without leaking error
        resend_res = client.post(
            "/auth/resend-verification",
            json={"email": "prodowner@example.com"},
        )
        assert resend_res.status_code == 200
        assert "secret-internal-host-detail" not in resend_res.text

        # 3. forgot-password returns identical generic response for existing & non-existing emails
        forgot_existing = client.post(
            "/auth/forgot-password",
            json={"email": "prodowner@example.com"},
        )
        forgot_missing = client.post(
            "/auth/forgot-password",
            json={"email": "doesnotexist@example.com"},
        )
        assert forgot_existing.status_code == 200
        assert forgot_missing.status_code == 200
        assert forgot_existing.json() == forgot_missing.json()
        assert "secret-internal-host-detail" not in forgot_existing.text

    with db_session_factory() as db:
        logs = db.scalars(
            select(EmailLog).where(EmailLog.to_address == "prodowner@example.com")
        ).all()
        assert len(logs) == 3
        assert all(log.status == "FAILED" for log in logs)
        assert all(
            log.error_message is not None and "secret-internal-host-detail" in log.error_message
            for log in logs
        )

    assert any("secret-internal-host-detail" in rec.getMessage() for rec in caplog.records)
