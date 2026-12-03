from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import subprocess
import sys
import uuid

from fastapi.testclient import TestClient
import io
from pypdf import PdfWriter
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.models.audit import AuditLog
from app.models.billing import Plan, SubscriptionPayment
from app.models.enums import SubscriptionPaymentStatus, SubscriptionStatus
from app.models.job import PrintJob
from app.models.shop import Subscription
from app.scripts.create_admin import bootstrap_admin
from app.scripts.expire_subscriptions import expire_due_subscriptions

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _make_pdf_bytes(pages: int = 1) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _register_shop(client: TestClient, *, idx: int) -> dict:
    res = client.post(
        "/auth/register-shop",
        json={
            "shop_name": f"Sub Shop {idx}",
            "owner_name": f"Sub Owner {idx}",
            "mobile": f"987657700{idx}",
            "email": f"subowner{idx}@example.com",
            "address": f"{idx}0 Billing Road, Pune",
            "password": "OwnerPassword123!",
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def _register_customer(client: TestClient, *, idx: int) -> dict:
    res = client.post(
        "/auth/register",
        json={
            "full_name": f"Sub Customer {idx}",
            "email": f"subcust{idx}@example.com",
            "mobile": f"980007700{idx}",
            "password": "CustomerPassword123!",
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def _login_admin(client: TestClient, db_session_factory: sessionmaker[Session]) -> dict[str, str]:
    with db_session_factory() as db:
        bootstrap_admin(db, email="platformadmin@example.com", password="SuperAdminPassword123!")
    res = client.post(
        "/auth/login",
        json={"email": "platformadmin@example.com", "password": "SuperAdminPassword123!"},
    )
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def test_public_plans_returns_only_active_seeded_plans(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    res = client.get("/plans")
    assert res.status_code == 200, res.text
    plans = {p["code"]: p for p in res.json()}
    assert set(plans.keys()) == {"BASIC", "STANDARD", "PRO"}
    assert plans["BASIC"]["price_paise"] == 29900
    assert plans["BASIC"]["billing_period_days"] == 30
    assert plans["BASIC"]["max_devices"] == 1
    assert plans["BASIC"]["max_jobs_per_month"] == 300
    assert plans["STANDARD"]["price_paise"] == 59900
    assert plans["STANDARD"]["max_devices"] == 2
    assert plans["STANDARD"]["max_jobs_per_month"] == 1500
    assert plans["PRO"]["price_paise"] == 99900
    assert plans["PRO"]["max_devices"] == 5
    assert plans["PRO"]["max_jobs_per_month"] is None

    # Inactive plan must not appear in public GET /plans
    with db_session_factory() as db:
        std = db.scalar(select(Plan).where(Plan.code == "STANDARD"))
        assert std is not None
        std.is_active = False
        db.commit()

    res2 = client.get("/plans")
    assert res2.status_code == 200
    assert {p["code"] for p in res2.json()} == {"BASIC", "PRO"}


def test_checkout_uses_db_amount_reuses_order_idempotent_confirm_and_provider_verify_guard(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shop_a = _register_shop(client, idx=1)
    shop_b = _register_shop(client, idx=2)
    headers_a = {"Authorization": f"Bearer {shop_a['access_token']}"}
    headers_b = {"Authorization": f"Bearer {shop_b['access_token']}"}

    # Client-supplied amount is ignored; amount_paise strictly comes from BASIC Plan row (29900)
    co1 = client.post(
        "/owner/subscription/checkout",
        headers=headers_a,
        json={"plan_code": "BASIC", "amount_paise": 1},
    )
    assert co1.status_code == 200, co1.text
    c1 = co1.json()
    assert c1["plan_code"] == "BASIC"
    assert c1["amount_paise"] == 29900
    assert c1["status"] == SubscriptionPaymentStatus.CREATED.value
    assert c1["provider"] == "demo"
    assert c1["provider_order_id"].startswith("demo_order_")

    # Calling checkout again for the same plan reuses the unpaid order (no duplicate row)
    co2 = client.post("/owner/subscription/checkout", headers=headers_a, json={"plan_code": "BASIC"})
    assert co2.status_code == 200
    assert co2.json()["payment_id"] == c1["payment_id"]
    assert co2.json()["provider_order_id"] == c1["provider_order_id"]

    with db_session_factory() as db:
        rows = db.scalars(
            select(SubscriptionPayment).where(SubscriptionPayment.shop_id == uuid.UUID(shop_a["shop_id"]))
        ).all()
        assert len(rows) == 1

    # Other shop gets 404 trying to confirm Shop A's payment
    assert (
        client.post(
            "/owner/subscription/demo-confirm",
            headers=headers_b,
            json={"payment_id": c1["payment_id"]},
        ).status_code
        == 404
    )

    # Switch to razorpay briefly: leftover demo payment CANNOT be verified or demo-confirmed!
    monkeypatch.setenv("PAYMENTS_PROVIDER", "razorpay")
    get_settings.cache_clear()
    assert (
        client.post(
            "/owner/subscription/demo-confirm",
            headers=headers_a,
            json={"payment_id": c1["payment_id"]},
        ).status_code
        == 404
    )
    verify_mismatch = client.post(
        "/owner/subscription/verify",
        headers=headers_a,
        json={"payment_id": c1["payment_id"]},
    )
    assert verify_mismatch.status_code == 400
    assert "provider" in verify_mismatch.json()["detail"].lower()

    # Switch back to demo & confirm twice -> idempotent, NO double extension!
    monkeypatch.setenv("PAYMENTS_PROVIDER", "demo")
    get_settings.cache_clear()

    conf1 = client.post(
        "/owner/subscription/demo-confirm",
        headers=headers_a,
        json={"payment_id": c1["payment_id"]},
    )
    assert conf1.status_code == 200, conf1.text
    first_ends_at = conf1.json()["ends_at"]
    assert conf1.json()["subscription_status"] == SubscriptionStatus.ACTIVE.value

    conf2 = client.post(
        "/owner/subscription/demo-confirm",
        headers=headers_a,
        json={"payment_id": c1["payment_id"]},
    )
    assert conf2.status_code == 200
    assert conf2.json()["ends_at"] == first_ends_at

    # Early renewal on same plan extends from existing ends_at (not from today)
    co_renew = client.post("/owner/subscription/checkout", headers=headers_a, json={"plan_code": "BASIC"}).json()
    conf_renew = client.post(
        "/owner/subscription/demo-confirm",
        headers=headers_a,
        json={"payment_id": co_renew["payment_id"]},
    )
    assert conf_renew.status_code == 200
    t_first = datetime.fromisoformat(first_ends_at)
    t_renewed = datetime.fromisoformat(conf_renew.json()["ends_at"])
    delta_seconds = (t_renewed - t_first).total_seconds()
    assert 29 * 86400 <= delta_seconds <= 31 * 86400

    # Mid-period upgrade (BASIC -> STANDARD) with ~15 days remaining adds remaining days on top of new plan
    with db_session_factory() as db:
        sub = db.scalar(select(Subscription).where(Subscription.shop_id == uuid.UUID(shop_a["shop_id"])))
        assert sub is not None
        sub.ends_at = datetime.now(timezone.utc) + timedelta(days=15)
        db.commit()

    co_up = client.post("/owner/subscription/checkout", headers=headers_a, json={"plan_code": "STANDARD"}).json()
    conf_up = client.post(
        "/owner/subscription/demo-confirm",
        headers=headers_a,
        json={"payment_id": co_up["payment_id"]},
    )
    assert conf_up.status_code == 200
    assert conf_up.json()["plan_code"] == "STANDARD"
    assert 44 <= conf_up.json()["days_left"] <= 46


def test_grace_period_expiry_script_idempotent_and_expired_shop_can_still_bill(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop = _register_shop(client, idx=3)
    headers = {"Authorization": f"Bearer {shop['access_token']}"}

    # Buy BASIC plan -> ACTIVE
    co = client.post("/owner/subscription/checkout", headers=headers, json={"plan_code": "BASIC"}).json()
    assert (
        client.post(
            "/owner/subscription/demo-confirm",
            headers=headers,
            json={"payment_id": co["payment_id"]},
        ).status_code
        == 200
    )

    # Set ends_at to 1 day ago (inside GRACE_DAYS=3) -> shop STILL works with in_grace=True & warning
    with db_session_factory() as db:
        sub = db.scalar(select(Subscription).where(Subscription.shop_id == uuid.UUID(shop["shop_id"])))
        assert sub is not None
        sub.ends_at = datetime.now(timezone.utc) - timedelta(days=1)
        db.commit()

    sub_grace = client.get("/owner/subscription", headers=headers)
    assert sub_grace.status_code == 200
    g = sub_grace.json()
    assert g["in_grace"] is True
    assert g["days_left"] == 0
    assert g["warning"]
    assert client.get("/owner/pricing", headers=headers).status_code == 200

    # Move ends_at past grace (5 days ago); run expire_subscriptions script twice (idempotent)
    with db_session_factory() as db:
        sub = db.scalar(select(Subscription).where(Subscription.shop_id == uuid.UUID(shop["shop_id"])))
        assert sub is not None
        sub.ends_at = datetime.now(timezone.utc) - timedelta(days=5)
        db.commit()

        count1 = expire_due_subscriptions(db)
        count2 = expire_due_subscriptions(db)
        assert count1 == 1
        assert count2 == 0

    # Active endpoints blocked with 403, BUT billing endpoints & GET /owner/shop remain allowed!
    assert client.get("/owner/pricing", headers=headers).status_code == 403
    assert client.get("/owner/shop", headers=headers).status_code == 200
    sub_exp = client.get("/owner/subscription", headers=headers)
    assert sub_exp.status_code == 200
    assert sub_exp.json()["status"] == SubscriptionStatus.EXPIRED.value
    assert sub_exp.json()["in_grace"] is False

    # Expired shop can renew via checkout + demo-confirm and become ACTIVE again!
    co_back = client.post("/owner/subscription/checkout", headers=headers, json={"plan_code": "STANDARD"})
    assert co_back.status_code == 200
    assert (
        client.post(
            "/owner/subscription/demo-confirm",
            headers=headers,
            json={"payment_id": co_back.json()["payment_id"]},
        ).status_code
        == 200
    )
    assert client.get("/owner/pricing", headers=headers).status_code == 200


def test_plan_limits_devices_monthly_jobs_and_cancel_at_period_end(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop = _register_shop(client, idx=4)
    headers = {"Authorization": f"Bearer {shop['access_token']}"}

    # Subscribe to BASIC (max_devices=1, max_jobs_per_month=300)
    co = client.post("/owner/subscription/checkout", headers=headers, json={"plan_code": "BASIC"}).json()
    assert (
        client.post(
            "/owner/subscription/demo-confirm",
            headers=headers,
            json={"payment_id": co["payment_id"]},
        ).status_code
        == 200
    )

    # First device allowed, second device blocked (403)
    d1 = client.post("/owner/devices", headers=headers, json={"name": "PC 1"})
    assert d1.status_code == 201
    d2 = client.post("/owner/devices", headers=headers, json={"name": "PC 2"})
    assert d2.status_code == 403
    assert "device limit" in d2.json()["detail"].lower()

    # Check GET /owner/subscription usage summary
    sub_info = client.get("/owner/subscription", headers=headers).json()
    assert sub_info["plan_code"] == "BASIC"
    assert sub_info["devices_used"] == 1
    assert sub_info["max_devices"] == 1
    assert sub_info["jobs_used_this_month"] == 0
    assert sub_info["max_jobs_per_month"] == 300

    # Reduce BASIC plan max_jobs_per_month to 1 via admin and test monthly job limit
    admin_headers = _login_admin(client, db_session_factory)
    assert (
        client.patch(
            "/admin/plans/BASIC",
            headers=admin_headers,
            json={"max_jobs_per_month": 1},
        ).status_code
        == 200
    )

    cust = _register_customer(client, idx=1)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}
    ok_job = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("one.pdf", _make_pdf_bytes(1), "application/pdf")},
    )
    assert ok_job.status_code == 201

    blocked_job = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("two.pdf", _make_pdf_bytes(1), "application/pdf")},
    )
    assert blocked_job.status_code == 403
    assert "monthly" in blocked_job.json()["detail"].lower()

    # Cancel at period end: shop works until ends_at, then EXPIRED (no grace extension)
    cancel_res = client.post("/owner/subscription/cancel", headers=headers)
    assert cancel_res.status_code == 200
    assert cancel_res.json()["cancel_at_period_end"] is True
    assert client.get("/owner/pricing", headers=headers).status_code == 200

    with db_session_factory() as db:
        sub = db.scalar(select(Subscription).where(Subscription.shop_id == uuid.UUID(shop["shop_id"])))
        assert sub is not None
        sub.ends_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        db.commit()

    assert client.get("/owner/pricing", headers=headers).status_code == 403
    sub_after = client.get("/owner/subscription", headers=headers).json()
    assert sub_after["status"] == SubscriptionStatus.EXPIRED.value


def test_admin_endpoints_rbac_extend_plan_update_and_audit_logs(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop = _register_shop(client, idx=5)
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}
    admin_headers = _login_admin(client, db_session_factory)

    # Owners receive 403 on all admin endpoints
    assert client.get("/admin/shops", headers=owner_headers).status_code == 403
    assert client.get("/admin/subscriptions", headers=owner_headers).status_code == 403
    assert (
        client.patch(
            f"/admin/subscriptions/{shop['shop_id']}/extend",
            headers=owner_headers,
            json={"days": 5, "reason": "goodwill"},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            "/admin/plans/BASIC",
            headers=owner_headers,
            json={"price_paise": 19900},
        ).status_code
        == 403
    )

    # Admin can list shops and subscriptions
    assert len(client.get("/admin/shops", headers=admin_headers).json()) >= 1
    assert len(client.get("/admin/subscriptions", headers=admin_headers).json()) >= 1

    # Reason is required on extend
    assert (
        client.patch(
            f"/admin/subscriptions/{shop['shop_id']}/extend",
            headers=admin_headers,
            json={"days": 10},
        ).status_code
        == 422
    )

    before_sub = client.get("/owner/subscription", headers=owner_headers).json()
    ext_res = client.patch(
        f"/admin/subscriptions/{shop['shop_id']}/extend",
        headers=admin_headers,
        json={"days": 10, "reason": "Onboarding goodwill extension"},
    )
    assert ext_res.status_code == 200, ext_res.text
    t_before = datetime.fromisoformat(before_sub["ends_at"])
    t_after = datetime.fromisoformat(ext_res.json()["ends_at"])
    assert 9 * 86400 <= (t_after - t_before).total_seconds() <= 11 * 86400

    # Admin plan update changes price/limits dynamically and creates AuditLog
    upd_plan = client.patch(
        "/admin/plans/PRO",
        headers=admin_headers,
        json={"price_paise": 89900, "max_devices": 8},
    )
    assert upd_plan.status_code == 200
    assert upd_plan.json()["price_paise"] == 89900
    assert upd_plan.json()["max_devices"] == 8

    with db_session_factory() as db:
        ext_audit = db.scalar(
            select(AuditLog).where(
                AuditLog.action == "ADMIN_SUBSCRIPTION_EXTEND",
                AuditLog.shop_id == uuid.UUID(shop["shop_id"]),
            )
        )
        plan_audit = db.scalar(select(AuditLog).where(AuditLog.action == "ADMIN_PLAN_UPDATE"))
        assert ext_audit is not None
        assert plan_audit is not None
