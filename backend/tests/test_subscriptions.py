from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import subprocess
import sys
import uuid
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
import io
from pypdf import PdfWriter
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.models.audit import AuditLog
from app.models.billing import Plan, SubscriptionPayment
from app.models.enums import JobStatus, SubscriptionPaymentStatus, SubscriptionStatus
from app.models.job import PrintJob
from app.models.shop import Shop, Subscription
from app.models.user import User
from app.scripts.create_admin import bootstrap_admin
from app.scripts.expire_subscriptions import expire_due_subscriptions
from app.services.subscription_service import (
    _activate_or_extend_subscription,
    enforce_device_limit,
    enforce_monthly_job_limit,
    get_shop_usage,
)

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

    # /admin/shops honors ?status= query param including GRACE
    trial_shops = client.get("/admin/shops?status=TRIAL", headers=admin_headers)
    assert trial_shops.status_code == 200
    assert any(item["shop_code"] == shop["shop_code"] for item in trial_shops.json())

    active_shops = client.get("/admin/shops?status=ACTIVE", headers=admin_headers)
    assert active_shops.status_code == 200
    assert all(item["subscription_status"] == "ACTIVE" for item in active_shops.json())

    # Put shop in grace window and verify ?status=GRACE returns it
    with db_session_factory() as db:
        sub_row = db.scalar(select(Subscription).where(Subscription.shop_id == uuid.UUID(shop["shop_id"])))
        assert sub_row is not None
        sub_row.plan_code = "BASIC"
        sub_row.plan_name = "BASIC"
        sub_row.status = SubscriptionStatus.ACTIVE
        sub_row.ends_at = datetime.now(timezone.utc) - timedelta(days=1)
        db.commit()

    grace_shops = client.get("/admin/shops?status=GRACE", headers=admin_headers)
    assert grace_shops.status_code == 200
    assert [item["shop_code"] for item in grace_shops.json()] == [shop["shop_code"]]


def test_checkout_price_change_cancels_old_order_and_creates_new(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop = _register_shop(client, idx=6)
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}
    admin_headers = _login_admin(client, db_session_factory)

    co1 = client.post("/owner/subscription/checkout", headers=owner_headers, json={"plan_code": "BASIC"}).json()
    assert co1["amount_paise"] == 29900

    # Admin updates BASIC plan price -> old unpaid CREATED order must be CANCELLED on next checkout
    assert (
        client.patch(
            "/admin/plans/BASIC",
            headers=admin_headers,
            json={"price_paise": 34900},
        ).status_code
        == 200
    )

    co2 = client.post("/owner/subscription/checkout", headers=owner_headers, json={"plan_code": "BASIC"})
    assert co2.status_code == 200, co2.text
    c2 = co2.json()
    assert c2["payment_id"] != co1["payment_id"]
    assert c2["provider_order_id"] != co1["provider_order_id"]
    assert c2["amount_paise"] == 34900
    assert c2["status"] == SubscriptionPaymentStatus.CREATED.value

    with db_session_factory() as db:
        old_row = db.scalar(select(SubscriptionPayment).where(SubscriptionPayment.id == uuid.UUID(co1["payment_id"])))
        assert old_row is not None
        assert old_row.status == SubscriptionPaymentStatus.CANCELLED

    # Same price again -> reuses order #2
    co3 = client.post("/owner/subscription/checkout", headers=owner_headers, json={"plan_code": "BASIC"}).json()
    assert co3["payment_id"] == c2["payment_id"]


def test_monthly_job_limit_ist_timezone_and_excludes_rejected_cancelled_expired(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SHOP_TIMEZONE", "Asia/Kolkata")
    get_settings.cache_clear()

    shop = _register_shop(client, idx=7)
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}
    admin_headers = _login_admin(client, db_session_factory)
    cust = _register_customer(client, idx=2)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}

    # Subscribe to BASIC and set monthly cap = 1
    co = client.post("/owner/subscription/checkout", headers=owner_headers, json={"plan_code": "BASIC"}).json()
    assert (
        client.post(
            "/owner/subscription/demo-confirm",
            headers=owner_headers,
            json={"payment_id": co["payment_id"]},
        ).status_code
        == 200
    )
    assert (
        client.patch(
            "/admin/plans/BASIC",
            headers=admin_headers,
            json={"max_jobs_per_month": 1},
        ).status_code
        == 200
    )

    # Job 1 created -> hits cap=1. Cancel Job 1 -> cancelled job MUST NOT count, so Job 2 succeeds!
    j1 = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("cancel_me.pdf", _make_pdf_bytes(1), "application/pdf")},
    )
    assert j1.status_code == 201
    assert client.post(f"/customer/jobs/{j1.json()['id']}/cancel", headers=cust_headers).status_code == 200

    j2 = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("reject_me.pdf", _make_pdf_bytes(1), "application/pdf")},
    )
    assert j2.status_code == 201
    assert (
        client.patch(
            f"/owner/jobs/{j2.json()['id']}/status",
            headers=owner_headers,
            json={"status": "REJECTED"},
        ).status_code
        == 200
    )

    # IST timezone month boundary check:
    # Job created at 2026-12-31 23:30 IST (18:00 UTC) and 2026-12-01 00:30 IST (2026-11-30 19:00 UTC)
    # both belong to December 2026 in Asia/Kolkata; REJECTED/CANCELLED/EXPIRED are excluded.
    ist = ZoneInfo("Asia/Kolkata")
    dec_last_night_ist = datetime(2026, 12, 31, 23, 30, 0, tzinfo=ist)
    dec_first_early_ist = datetime(2026, 12, 1, 0, 30, 0, tzinfo=ist)
    jan_next_early_ist = datetime(2027, 1, 1, 0, 15, 0, tzinfo=ist)

    with db_session_factory() as db:
        # Clear any existing jobs or test directly with explicit month rows in Dec 2026 IST
        job_a = db.scalar(select(PrintJob).where(PrintJob.id == uuid.UUID(j1.json()["id"])))
        job_b = db.scalar(select(PrintJob).where(PrintJob.id == uuid.UUID(j2.json()["id"])))
        assert job_a is not None and job_b is not None
        job_a.created_at = dec_first_early_ist.astimezone(timezone.utc)  # CANCELLED in Dec IST
        job_b.created_at = dec_last_night_ist.astimezone(timezone.utc)  # REJECTED in Dec IST

        # Add an active job at Dec 31 11:30 PM IST -> counts in Dec IST, does NOT count in Jan IST
        active_ist_job = PrintJob(
            job_code="JOB-ISTDEC",
            shop_id=uuid.UUID(shop["shop_id"]),
            customer_id=job_a.customer_id,
            status=JobStatus.PENDING,
            total_amount=job_a.total_amount,
            currency="INR",
            created_at=dec_last_night_ist.astimezone(timezone.utc),
        )
        early_ist_job = PrintJob(
            job_code="JOB-ISTEARLY",
            shop_id=uuid.UUID(shop["shop_id"]),
            customer_id=job_a.customer_id,
            status=JobStatus.PENDING,
            total_amount=job_a.total_amount,
            currency="INR",
            created_at=dec_first_early_ist.astimezone(timezone.utc),
        )
        expired_ist_job = PrintJob(
            job_code="JOB-ISTEXP",
            shop_id=uuid.UUID(shop["shop_id"]),
            customer_id=job_a.customer_id,
            status=JobStatus.EXPIRED,
            total_amount=job_a.total_amount,
            currency="INR",
            created_at=dec_last_night_ist.astimezone(timezone.utc),
        )
        db.add_all([active_ist_job, early_ist_job, expired_ist_job])
        db.commit()

        _, dec_count = get_shop_usage(db, uuid.UUID(shop["shop_id"]), now=dec_last_night_ist)
        _, jan_count = get_shop_usage(db, uuid.UUID(shop["shop_id"]), now=jan_next_early_ist)
        assert dec_count == 2  # active_ist_job + early_ist_job; CANCELLED/REJECTED/EXPIRED excluded
        assert jan_count == 0


def test_suspended_shop_payment_stays_suspended_unsuspend_and_cancel_extend(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop_a = _register_shop(client, idx=8)
    shop_b = _register_shop(client, idx=9)
    headers_a = {"Authorization": f"Bearer {shop_a['access_token']}"}
    headers_b = {"Authorization": f"Bearer {shop_b['access_token']}"}
    admin_headers = _login_admin(client, db_session_factory)

    # Owner cannot suspend (403); reason required (422)
    assert (
        client.patch(
            f"/admin/shops/{shop_a['shop_id']}/suspend",
            headers=headers_a,
            json={"reason": "abuse"},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/admin/shops/{shop_a['shop_id']}/suspend",
            headers=admin_headers,
            json={},
        ).status_code
        == 422
    )

    # Admin suspends Shop A
    susp = client.patch(
        f"/admin/shops/{shop_a['shop_id']}/suspend",
        headers=admin_headers,
        json={"reason": "Chargeback investigation"},
    )
    assert susp.status_code == 200, susp.text
    assert susp.json()["is_active"] is False
    assert susp.json()["subscription_status"] == SubscriptionStatus.SUSPENDED.value

    # Active endpoints blocked; owner subscription shows SUSPENDED + "contact support"
    assert client.get("/owner/pricing", headers=headers_a).status_code == 403
    sub_view = client.get("/owner/subscription", headers=headers_a)
    assert sub_view.status_code == 200
    assert sub_view.json()["status"] == SubscriptionStatus.SUSPENDED.value
    assert "contact support" in (sub_view.json()["warning"] or "").lower()

    # Checkout and demo-confirm are BOTH blocked with 403 "Your shop is suspended, contact support"
    # and NO SubscriptionPayment row is created.
    co_blocked = client.post("/owner/subscription/checkout", headers=headers_a, json={"plan_code": "BASIC"})
    assert co_blocked.status_code == 403
    assert "suspended, contact support" in co_blocked.json()["detail"].lower()
    with db_session_factory() as db:
        assert (
            db.scalars(
                select(SubscriptionPayment).where(
                    SubscriptionPayment.shop_id == uuid.UUID(shop_a["shop_id"])
                )
            ).all()
            == []
        )

    dc_blocked = client.post(
        "/owner/subscription/demo-confirm",
        headers=headers_a,
        json={"provider_order_id": "demo_order_nonexistent"},
    )
    assert dc_blocked.status_code == 403
    assert "suspended, contact support" in dc_blocked.json()["detail"].lower()

    # Race path: if a SubscriptionPayment existed before suspension and is confirmed via internal race,
    # payment is marked PAID with needs_refund=True, subscription stays SUSPENDED, and GET /admin/subscriptions flags it.
    with db_session_factory() as db:
        basic_plan = db.scalar(select(Plan).where(Plan.code == "BASIC"))
        sub_a = db.scalar(select(Subscription).where(Subscription.shop_id == uuid.UUID(shop_a["shop_id"])))
        owner_a = db.scalar(select(User).where(User.email == "subowner8@example.com"))
        assert basic_plan is not None and sub_a is not None and owner_a is not None
        race_pay = SubscriptionPayment(
            shop_id=uuid.UUID(shop_a["shop_id"]),
            plan_id=basic_plan.id,
            plan_code="BASIC",
            amount_paise=basic_plan.price_paise,
            currency="INR",
            provider="demo",
            provider_order_id="demo_order_race_suspend",
            status=SubscriptionPaymentStatus.CREATED,
            billing_period_days=basic_plan.billing_period_days,
        )
        db.add(race_pay)
        db.commit()
        res_race = _activate_or_extend_subscription(
            db,
            sub_payment=race_pay,
            sub=sub_a,
            plan=basic_plan,
            provider_payment_id="demo_pay_race_suspend",
            owner=owner_a,
            ip_address=None,
            audit_action="SUBSCRIPTION_RACE_CONFIRM",
        )
        assert res_race.payment_status == SubscriptionPaymentStatus.PAID
        assert res_race.subscription_status == SubscriptionStatus.SUSPENDED
        db.refresh(race_pay)
        assert race_pay.needs_refund is True

    admin_subs = client.get("/admin/subscriptions", headers=admin_headers).json()
    shop_a_sub = next(s for s in admin_subs if s["shop_id"] == shop_a["shop_id"])
    assert shop_a_sub["needs_refund"] is True
    assert client.get("/owner/pricing", headers=headers_a).status_code == 403

    # Admin extend is blocked for SUSPENDED shops (400)
    assert (
        client.patch(
            f"/admin/subscriptions/{shop_a['shop_id']}/extend",
            headers=admin_headers,
            json={"days": 5, "reason": "Cannot extend suspended"},
        ).status_code
        == 400
    )

    # Admin unsuspends Shop A -> shop works again + audit logged
    unsusp = client.patch(
        f"/admin/shops/{shop_a['shop_id']}/unsuspend",
        headers=admin_headers,
        json={"reason": "Verification cleared"},
    )
    assert unsusp.status_code == 200
    assert unsusp.json()["is_active"] is True
    assert client.get("/owner/pricing", headers=headers_a).status_code == 200

    # Admin extend handles CANCELLED subscription sensibly -> sets ACTIVE for extra days
    with db_session_factory() as db:
        sub_b = db.scalar(select(Subscription).where(Subscription.shop_id == uuid.UUID(shop_b["shop_id"])))
        assert sub_b is not None
        sub_b.status = SubscriptionStatus.CANCELLED
        sub_b.cancel_at_period_end = True
        sub_b.ends_at = datetime.now(timezone.utc) - timedelta(days=1)
        db.commit()

    ext_cancelled = client.patch(
        f"/admin/subscriptions/{shop_b['shop_id']}/extend",
        headers=admin_headers,
        json={"days": 7, "reason": "Reactivating cancelled shop"},
    )
    assert ext_cancelled.status_code == 200
    assert ext_cancelled.json()["status"] == SubscriptionStatus.ACTIVE.value
    assert ext_cancelled.json()["cancel_at_period_end"] is False
    assert client.get("/owner/pricing", headers=headers_b).status_code == 200


def test_limit_races_lock_shop_row_with_for_update(
    db_session_factory: sessionmaker[Session],
    client: TestClient,
) -> None:
    """
    Verify device and monthly-job limit checks acquire a Shop row lock via .with_for_update().
    Note: SQLite does not support real row locks; this verifies the SQLAlchemy lock query path used for Postgres.
    """
    shop = _register_shop(client, idx=10)
    shop_id = uuid.UUID(shop["shop_id"])

    with db_session_factory() as db:
        executed_sql: list[str] = []
        orig_scalar = db.scalar

        def spy_scalar(stmt, *args, **kwargs):
            executed_sql.append(str(stmt.compile(dialect=db.bind.dialect)))
            return orig_scalar(stmt, *args, **kwargs)

        # Verify FOR UPDATE compilation path cleanly using a Postgres dialect spy while executing SQLite
        from sqlalchemy.dialects import postgresql

        pg_statements: list[str] = []

        def spy_pg_scalar(stmt, *args, **kwargs):
            pg_statements.append(str(stmt.compile(dialect=postgresql.dialect())))
            return orig_scalar(stmt, *args, **kwargs)

        db.scalar = spy_pg_scalar  # type: ignore[method-assign]
        enforce_device_limit(db, shop_id)
        enforce_monthly_job_limit(db, shop_id)

        assert sum("FROM shops" in s and "FOR UPDATE" in s for s in pg_statements) >= 2


def test_downgrade_schedules_next_plan_and_activates_at_period_end_while_upgrade_starts_now(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop = _register_shop(client, idx=11)
    headers = {"Authorization": f"Bearer {shop['access_token']}"}

    # Subscribe to PRO (99900 paise, 5 devices)
    co_pro = client.post("/owner/subscription/checkout", headers=headers, json={"plan_code": "PRO"}).json()
    conf_pro = client.post(
        "/owner/subscription/demo-confirm",
        headers=headers,
        json={"payment_id": co_pro["payment_id"]},
    )
    assert conf_pro.status_code == 200
    pro_ends_at = conf_pro.json()["ends_at"]

    # Downgrade mid-period to BASIC (29900 < 99900):
    # Keeps PRO active until pro_ends_at AND schedules next_plan_code="BASIC" (NO remaining days added!)
    co_basic = client.post("/owner/subscription/checkout", headers=headers, json={"plan_code": "BASIC"}).json()
    conf_down = client.post(
        "/owner/subscription/demo-confirm",
        headers=headers,
        json={"payment_id": co_basic["payment_id"]},
    )
    assert conf_down.status_code == 200
    assert conf_down.json()["plan_code"] == "PRO"
    assert conf_down.json()["ends_at"] == pro_ends_at

    sub_view = client.get("/owner/subscription", headers=headers).json()
    assert sub_view["plan_code"] == "PRO"
    assert sub_view["next_plan_code"] == "BASIC"
    assert sub_view["max_devices"] == 5

    # Advance past PRO ends_at -> lazy transition activates scheduled BASIC plan for 30 days
    with db_session_factory() as db:
        sub = db.scalar(select(Subscription).where(Subscription.shop_id == uuid.UUID(shop["shop_id"])))
        assert sub is not None
        sub.ends_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.commit()

    sub_after = client.get("/owner/subscription", headers=headers).json()
    assert sub_after["plan_code"] == "BASIC"
    assert sub_after["next_plan_code"] is None
    assert sub_after["status"] == SubscriptionStatus.ACTIVE.value
    assert sub_after["max_devices"] == 1

    # Upgrade mid-period from BASIC (~15 days left) to PRO -> starts PRO now with ~45 days left
    with db_session_factory() as db:
        sub = db.scalar(select(Subscription).where(Subscription.shop_id == uuid.UUID(shop["shop_id"])))
        assert sub is not None
        sub.ends_at = datetime.now(timezone.utc) + timedelta(days=15)
        db.commit()

    co_up = client.post("/owner/subscription/checkout", headers=headers, json={"plan_code": "PRO"}).json()
    conf_up = client.post(
        "/owner/subscription/demo-confirm",
        headers=headers,
        json={"payment_id": co_up["payment_id"]},
    )
    assert conf_up.status_code == 200
    assert conf_up.json()["plan_code"] == "PRO"
    assert 44 <= conf_up.json()["days_left"] <= 46


def test_staff_forbidden_on_subscription_billing_endpoints(client: TestClient) -> None:
    shop = _register_shop(client, idx=12)
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}
    staff_res = client.post(
        "/owner/staff",
        headers=owner_headers,
        json={
            "full_name": "Sub Staff",
            "email": "substaff12@example.com",
            "mobile": "9111117712",
            "password": "StaffPassword123!",
        },
    )
    assert staff_res.status_code == 201
    staff_token = client.post(
        "/auth/login",
        json={"email": "substaff12@example.com", "password": "StaffPassword123!"},
    ).json()["access_token"]
    staff_headers = {"Authorization": f"Bearer {staff_token}"}

    assert (
        client.post(
            "/owner/subscription/checkout",
            headers=staff_headers,
            json={"plan_code": "BASIC"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/owner/subscription/demo-confirm",
            headers=staff_headers,
            json={"provider_order_id": "demo_order_x"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/owner/subscription/verify",
            headers=staff_headers,
            json={"provider_order_id": "demo_order_x"},
        ).status_code
        == 403
    )
    assert client.post("/owner/subscription/cancel", headers=staff_headers).status_code == 403
    assert client.post("/owner/subscription/cancel-downgrade", headers=staff_headers).status_code == 403


def test_unsuspend_restores_previous_is_active_and_notes_other_inactivity(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop = _register_shop(client, idx=13)
    admin_headers = _login_admin(client, db_session_factory)

    # Shop was already inactive before suspension
    with db_session_factory() as db:
        row = db.scalar(select(Shop).where(Shop.id == uuid.UUID(shop["shop_id"])))
        assert row is not None
        row.is_active = False
        db.commit()

    susp = client.patch(
        f"/admin/shops/{shop['shop_id']}/suspend",
        headers=admin_headers,
        json={"reason": "Fraud alert"},
    )
    assert susp.status_code == 200
    with db_session_factory() as db:
        row = db.scalar(select(Shop).where(Shop.id == uuid.UUID(shop["shop_id"])))
        assert row is not None
        assert row.previous_is_active is False
        assert row.suspended_reason == "Fraud alert"

    unsusp = client.patch(
        f"/admin/shops/{shop['shop_id']}/unsuspend",
        headers=admin_headers,
        json={"reason": "Cleared"},
    )
    assert unsusp.status_code == 200, unsusp.text
    data = unsusp.json()
    assert data["is_active"] is False
    assert "inactive" in (data.get("message") or "").lower()


def test_scheduled_downgrade_on_time_late_40_days_and_expire_script_idempotent(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop = _register_shop(client, idx=14)
    headers = {"Authorization": f"Bearer {shop['access_token']}"}

    # Subscribe to PRO, schedule downgrade to BASIC
    co_pro = client.post("/owner/subscription/checkout", headers=headers, json={"plan_code": "PRO"}).json()
    assert (
        client.post(
            "/owner/subscription/demo-confirm",
            headers=headers,
            json={"payment_id": co_pro["payment_id"]},
        ).status_code
        == 200
    )
    co_basic = client.post("/owner/subscription/checkout", headers=headers, json={"plan_code": "BASIC"}).json()
    assert (
        client.post(
            "/owner/subscription/demo-confirm",
            headers=headers,
            json={"payment_id": co_basic["payment_id"]},
        ).status_code
        == 200
    )

    # Case A: Applied on time (2 hours after PRO ended) -> starts from old ends_at
    with db_session_factory() as db:
        sub = db.scalar(select(Subscription).where(Subscription.shop_id == uuid.UUID(shop["shop_id"])))
        assert sub is not None
        old_end = datetime.now(timezone.utc) - timedelta(hours=2)
        sub.ends_at = old_end
        db.commit()

    sub_ontime = client.get("/owner/subscription", headers=headers).json()
    assert sub_ontime["plan_code"] == "BASIC"
    assert sub_ontime["status"] == SubscriptionStatus.ACTIVE.value
    assert 29 <= sub_ontime["days_left"] <= 30

    # Case B: Applied 40 days late via expire_subscriptions script -> starts from NOW instead of old_end (never in grace/EXPIRED!)
    with db_session_factory() as db:
        sub = db.scalar(select(Subscription).where(Subscription.shop_id == uuid.UUID(shop["shop_id"])))
        assert sub is not None
        sub.plan_code = "PRO"
        sub.plan_name = "PRO"
        sub.next_plan_code = "BASIC"
        sub.status = SubscriptionStatus.ACTIVE
        sub.ends_at = datetime.now(timezone.utc) - timedelta(days=40)
        db.commit()

        expire_due_subscriptions(db)
        expire_due_subscriptions(db)  # safe to run twice

        db.refresh(sub)
        assert sub.plan_code == "BASIC"
        assert sub.next_plan_code is None
        assert sub.status == SubscriptionStatus.ACTIVE
        ends_dt = sub.ends_at if sub.ends_at.tzinfo else sub.ends_at.replace(tzinfo=timezone.utc)
        assert (ends_dt - datetime.now(timezone.utc)).days >= 28


def test_same_plan_renew_keeps_downgrade_cancel_downgrade_unpaid_jobs_and_devices_over_limit(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop = _register_shop(client, idx=15)
    headers = {"Authorization": f"Bearer {shop['access_token']}"}
    cust = _register_customer(client, idx=3)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}

    # Subscribe to PRO (max_devices=5)
    co_pro = client.post("/owner/subscription/checkout", headers=headers, json={"plan_code": "PRO"}).json()
    assert (
        client.post(
            "/owner/subscription/demo-confirm",
            headers=headers,
            json={"payment_id": co_pro["payment_id"]},
        ).status_code
        == 200
    )

    # Create 2 devices on PRO
    assert client.post("/owner/devices", headers=headers, json={"name": "PC A"}).status_code == 201
    assert client.post("/owner/devices", headers=headers, json={"name": "PC B"}).status_code == 201

    # Schedule downgrade to BASIC (max_devices=1)
    co_basic = client.post("/owner/subscription/checkout", headers=headers, json={"plan_code": "BASIC"}).json()
    assert (
        client.post(
            "/owner/subscription/demo-confirm",
            headers=headers,
            json={"payment_id": co_basic["payment_id"]},
        ).status_code
        == 200
    )

    # Early same-plan renew on PRO MUST keep pending downgrade to BASIC
    co_renew = client.post("/owner/subscription/checkout", headers=headers, json={"plan_code": "PRO"}).json()
    conf_renew = client.post(
        "/owner/subscription/demo-confirm",
        headers=headers,
        json={"payment_id": co_renew["payment_id"]},
    )
    assert conf_renew.status_code == 200
    assert conf_renew.json()["next_plan_code"] == "BASIC"

    # Owner cancels the pending downgrade via POST /owner/subscription/cancel-downgrade
    cd_res = client.post("/owner/subscription/cancel-downgrade", headers=headers)
    assert cd_res.status_code == 200
    assert cd_res.json()["next_plan_code"] is None

    # Re-schedule downgrade and let period expire -> BASIC active (max_devices=1) while 2 devices still exist!
    co_basic2 = client.post("/owner/subscription/checkout", headers=headers, json={"plan_code": "BASIC"}).json()
    assert (
        client.post(
            "/owner/subscription/demo-confirm",
            headers=headers,
            json={"payment_id": co_basic2["payment_id"]},
        ).status_code
        == 200
    )
    with db_session_factory() as db:
        sub = db.scalar(select(Subscription).where(Subscription.shop_id == uuid.UUID(shop["shop_id"])))
        assert sub is not None
        sub.ends_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.commit()

    sub_over = client.get("/owner/subscription", headers=headers).json()
    assert sub_over["plan_code"] == "BASIC"
    assert sub_over["devices_used"] == 2
    assert sub_over["max_devices"] == 1
    assert sub_over["devices_over_limit"] is True
    assert client.post("/owner/devices", headers=headers, json={"name": "PC C"}).status_code == 403

    # Unpaid PAYMENT_PENDING jobs do NOT count in monthly quota
    with db_session_factory() as db:
        unpaid_pp = PrintJob(
            job_code="JOB-PAYPEND",
            shop_id=uuid.UUID(shop["shop_id"]),
            customer_id=uuid.UUID(cust["user"]["id"]) if "user" in cust else None,
            status=JobStatus.PAYMENT_PENDING,
            total_amount=0,
            currency="INR",
        )
        db.add(unpaid_pp)
        db.commit()
        _, monthly_count = get_shop_usage(db, uuid.UUID(shop["shop_id"]))
        assert monthly_count == 0
