from decimal import Decimal
import io
import logging
import uuid

from fastapi.testclient import TestClient
from pydantic import ValidationError
from pypdf import PdfWriter
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.models.audit import AuditLog
from app.models.enums import JobStatus, PaymentStatus, RefundStatus
from app.models.job import Order, PrintJob
from app.models.payment import Payment, PaymentEvent, Refund
from app.models.user import User
from app.services.payment_provider import PaymentProvider, RazorpayProvider
from app.services.payment_service import refund_paid_job_on_reject


def _make_pdf_bytes(num_pages: int = 3) -> bytes:
    writer = PdfWriter()
    for _ in range(num_pages):
        writer.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _make_doc_bytes() -> bytes:
    return b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64


def _register_shop(client: TestClient, *, idx: int) -> dict:
    res = client.post(
        "/auth/register-shop",
        json={
            "shop_name": f"Pay Shop {idx}",
            "owner_name": f"Pay Owner {idx}",
            "mobile": f"987659900{idx}",
            "email": f"payowner{idx}@example.com",
            "address": f"{idx}0 Payment Street, Pune",
            "password": "OwnerPassword123!",
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def _register_customer(client: TestClient, *, idx: int) -> dict:
    res = client.post(
        "/auth/register",
        json={
            "full_name": f"Pay Customer {idx}",
            "email": f"paycust{idx}@example.com",
            "mobile": f"980009900{idx}",
            "password": "CustomerPassword123!",
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_production_refuses_demo_payments_without_explicit_flag() -> None:
    with pytest.raises(ValidationError, match="ALLOW_DEMO_PAYMENTS"):
        Settings(
            _env_file=None,
            app_env="production",
            jwt_secret_key="a" * 32,
            bootstrap_admin_password="StrongAdminPassword123!",
            payments_provider="demo",
            allow_demo_payments=False,
        )

    # Allowed when ALLOW_DEMO_PAYMENTS=true
    ok_demo = Settings(
        _env_file=None,
        app_env="production",
        jwt_secret_key="a" * 32,
        bootstrap_admin_password="StrongAdminPassword123!",
        payments_provider="demo",
        allow_demo_payments=True,
    )
    assert ok_demo.payments_provider == "demo"

    # Allowed when PAYMENTS_PROVIDER=razorpay
    ok_rzp = Settings(
        _env_file=None,
        app_env="production",
        jwt_secret_key="a" * 32,
        bootstrap_admin_password="StrongAdminPassword123!",
        payments_provider="razorpay",
    )
    assert ok_rzp.payments_provider == "razorpay"


def test_razorpay_provider_stub_and_demo_endpoints_404_when_not_demo(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rzp = RazorpayProvider()
    with pytest.raises(NotImplementedError):
        rzp.create_order(amount_paise=500, currency="INR", receipt="JOB-1")
    with pytest.raises(NotImplementedError):
        rzp.verify_payment(provider_order_id="order_1", provider_payment_id="pay_1", signature="sig")
    with pytest.raises(NotImplementedError):
        rzp.refund(provider_payment_id="pay_1", amount_paise=500)

    cust = _register_customer(client, idx=1)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}

    monkeypatch.setenv("PAYMENTS_PROVIDER", "razorpay")
    get_settings.cache_clear()

    assert (
        client.post(
            "/customer/payments/demo-confirm",
            headers=cust_headers,
            json={"provider_order_id": "demo_order_123"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/customer/payments/demo-fail",
            headers=cust_headers,
            json={"provider_order_id": "demo_order_123"},
        ).status_code
        == 404
    )


def test_pay_amount_from_db_reuse_order_idempotent_confirm_and_isolation(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop = _register_shop(client, idx=1)
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}
    assert (
        client.put(
            "/owner/pricing",
            headers=owner_headers,
            json={"bw_per_page": "3.00", "minimum_order_amount": "5.00"},
        ).status_code
        == 200
    )

    cust_a = _register_customer(client, idx=2)
    cust_b = _register_customer(client, idx=3)
    headers_a = {"Authorization": f"Bearer {cust_a['access_token']}"}
    headers_b = {"Authorization": f"Bearer {cust_b['access_token']}"}

    # 3-page PDF, 2 copies, BW = 3 * 2 * 3.00 = 18.00 INR = 1800 paise
    job_res = client.post(
        "/customer/jobs",
        headers=headers_a,
        data={"shop_code": shop["shop_code"], "copies": "2", "color_mode": "BW"},
        files={"file": ("doc.pdf", _make_pdf_bytes(3), "application/pdf")},
    )
    assert job_res.status_code == 201
    job_id = job_res.json()["id"]

    # Calling /pay twice reuses the same Order & Payment (no duplicates)
    pay1 = client.post(f"/customer/jobs/{job_id}/pay", headers=headers_a)
    assert pay1.status_code == 200, pay1.text
    p1 = pay1.json()
    assert p1["provider"] == "demo"
    assert p1["provider_order_id"].startswith("demo_order_")
    assert p1["amount_paise"] == 1800
    assert Decimal(p1["amount"]) == Decimal("18.00")

    pay2 = client.post(f"/customer/jobs/{job_id}/pay", headers=headers_a)
    assert pay2.status_code == 200
    p2 = pay2.json()
    assert p2["payment_id"] == p1["payment_id"]
    assert p2["order_id"] == p1["order_id"]
    assert p2["provider_order_id"] == p1["provider_order_id"]

    with db_session_factory() as db:
        assert len(db.scalars(select(Order).where(Order.shop_id == uuid.UUID(shop["shop_id"]))).all()) == 1
        assert len(db.scalars(select(Payment).where(Payment.print_job_id == uuid.UUID(job_id))).all()) == 1

    # Customer B cannot confirm or fail Customer A's payment
    assert (
        client.post(
            "/customer/payments/demo-confirm",
            headers=headers_b,
            json={"provider_order_id": p1["provider_order_id"]},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/customer/payments/demo-fail",
            headers=headers_b,
            json={"provider_order_id": p1["provider_order_id"]},
        ).status_code
        == 404
    )

    # Simulate demo failure -> payment FAILED, job remains PENDING, can retry /pay
    fail_res = client.post(
        "/customer/payments/demo-fail",
        headers=headers_a,
        json={"provider_order_id": p1["provider_order_id"], "reason": "Insufficient funds"},
    )
    assert fail_res.status_code == 200
    assert fail_res.json()["payment_status"] == PaymentStatus.FAILED.value
    assert fail_res.json()["job_status"] == JobStatus.PENDING.value

    pay_retry = client.post(f"/customer/jobs/{job_id}/pay", headers=headers_a)
    assert pay_retry.status_code == 200
    assert pay_retry.json()["payment_id"] == p1["payment_id"]

    # Confirm payment ignoring any client-supplied amount -> uses DB 18.00 / 1800 paise
    confirm1 = client.post(
        "/customer/payments/demo-confirm",
        headers=headers_a,
        json={"provider_order_id": p1["provider_order_id"], "amount": "0.01"},
    )
    assert confirm1.status_code == 200, confirm1.text
    c1 = confirm1.json()
    assert c1["payment_status"] == PaymentStatus.SUCCESS.value
    assert c1["job_status"] == JobStatus.PAID.value
    assert Decimal(c1["amount"]) == Decimal("18.00")
    assert c1["amount_paise"] == 1800

    # Idempotent second confirm returns same success state
    confirm2 = client.post(
        "/customer/payments/demo-confirm",
        headers=headers_a,
        json={"provider_order_id": p1["provider_order_id"]},
    )
    assert confirm2.status_code == 200
    assert confirm2.json()["payment_status"] == PaymentStatus.SUCCESS.value
    assert confirm2.json()["job_status"] == JobStatus.PAID.value


def test_accept_blocked_when_unpaid_cash_flow_refund_on_reject_and_owner_payments_isolation(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop_a = _register_shop(client, idx=2)
    shop_b = _register_shop(client, idx=3)
    headers_a = {"Authorization": f"Bearer {shop_a['access_token']}"}
    headers_b = {"Authorization": f"Bearer {shop_b['access_token']}"}

    cust = _register_customer(client, idx=4)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}

    # Unpaid job cannot be accepted (400) and cannot be marked cash paid when allow_cash=false
    unpaid_job = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop_a["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("unpaid.pdf", _make_pdf_bytes(3), "application/pdf")},
    ).json()
    assert (
        client.patch(
            f"/owner/jobs/{unpaid_job['id']}/status",
            headers=headers_a,
            json={"status": "ACCEPTED"},
        ).status_code
        == 400
    )
    assert client.patch(f"/owner/jobs/{unpaid_job['id']}/mark-cash-paid", headers=headers_a).status_code == 400

    # Enable allow_cash on Shop A, mark cash paid -> PAID -> ACCEPTED
    assert client.put("/owner/shop", headers=headers_a, json={"allow_cash": True}).status_code == 200
    cash_res = client.patch(f"/owner/jobs/{unpaid_job['id']}/mark-cash-paid", headers=headers_a)
    assert cash_res.status_code == 200, cash_res.text
    assert cash_res.json()["status"] == JobStatus.PAID.value
    assert (
        client.patch(
            f"/owner/jobs/{unpaid_job['id']}/status",
            headers=headers_a,
            json={"status": "ACCEPTED"},
        ).status_code
        == 200
    )

    # Paid online job rejected -> creates Refund (REQUESTED -> DEMO_REFUNDED)
    paid_job = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop_a["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("reject_paid.pdf", _make_pdf_bytes(3), "application/pdf")},
    ).json()
    pay_res = client.post(f"/customer/jobs/{paid_job['id']}/pay", headers=cust_headers).json()
    assert (
        client.post(
            "/customer/payments/demo-confirm",
            headers=cust_headers,
            json={"provider_order_id": pay_res["provider_order_id"]},
        ).status_code
        == 200
    )

    reject_res = client.patch(
        f"/owner/jobs/{paid_job['id']}/status",
        headers=headers_a,
        json={"status": "REJECTED", "message": "Printer out of paper"},
    )
    assert reject_res.status_code == 200
    assert reject_res.json()["status"] == JobStatus.REJECTED.value

    with db_session_factory() as db:
        refund = db.scalar(select(Refund).where(Refund.print_job_id == uuid.UUID(paid_job["id"])))
        assert refund is not None
        assert refund.status == RefundStatus.DEMO_REFUNDED
        assert refund.provider_refund_id is not None
        assert refund.provider_refund_id.startswith("demo_refund_")
        assert refund.amount_paise == 600

    # Shop B also has a payment; Shop A's GET /owner/payments shows ONLY Shop A's payments
    job_b = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop_b["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("b.pdf", _make_pdf_bytes(3), "application/pdf")},
    ).json()
    pay_b = client.post(f"/customer/jobs/{job_b['id']}/pay", headers=cust_headers).json()
    assert (
        client.post(
            "/customer/payments/demo-confirm",
            headers=cust_headers,
            json={"provider_order_id": pay_b["provider_order_id"]},
        ).status_code
        == 200
    )

    payments_a = client.get("/owner/payments", headers=headers_a)
    assert payments_a.status_code == 200
    shop_a_job_ids = {p["print_job_id"] for p in payments_a.json()}
    assert shop_a_job_ids == {unpaid_job["id"], paid_job["id"]}
    assert job_b["id"] not in shop_a_job_ids


def test_unknown_page_doc_blocked_until_owner_sets_pages_or_price(client: TestClient) -> None:
    shop = _register_shop(client, idx=4)
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}
    assert client.put("/owner/shop", headers=owner_headers, json={"allow_cash": True}).status_code == 200

    cust = _register_customer(client, idx=5)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}

    doc_job = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "2", "color_mode": "BW"},
        files={"file": ("unknown.doc", _make_doc_bytes(), "application/msword")},
    ).json()
    job_id = doc_job["id"]

    # Blocked from paying, marking cash paid, or accepting until pages/price are set
    assert client.post(f"/customer/jobs/{job_id}/pay", headers=cust_headers).status_code == 400
    assert client.patch(f"/owner/jobs/{job_id}/mark-cash-paid", headers=owner_headers).status_code == 400
    assert (
        client.patch(
            f"/owner/jobs/{job_id}/status",
            headers=owner_headers,
            json={"status": "ACCEPTED"},
        ).status_code
        == 400
    )

    # Owner sets pages=4 -> total_amount becomes 4 * 2 * 2.00 = 16.00
    quote_res = client.patch(
        f"/owner/jobs/{job_id}/quote",
        headers=owner_headers,
        json={"total_pages": 4},
    )
    assert quote_res.status_code == 200, quote_res.text
    assert Decimal(quote_res.json()["total_amount"]) == Decimal("16.00")
    assert quote_res.json()["page_count_estimated"] is False

    # Now customer can pay, confirm, and owner can accept
    pay_res = client.post(f"/customer/jobs/{job_id}/pay", headers=cust_headers).json()
    assert pay_res["amount_paise"] == 1600
    assert (
        client.post(
            "/customer/payments/demo-confirm",
            headers=cust_headers,
            json={"provider_order_id": pay_res["provider_order_id"]},
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/owner/jobs/{job_id}/status",
            headers=owner_headers,
            json={"status": "ACCEPTED"},
        ).status_code
        == 200
    )


def test_confirm_twice_reject_twice_conflict_and_duplicate_refund_integrity_error(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop = _register_shop(client, idx=5)
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}
    cust = _register_customer(client, idx=6)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}

    job_res = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("race.pdf", _make_pdf_bytes(3), "application/pdf")},
    )
    assert job_res.status_code == 201
    job_id = job_res.json()["id"]

    pay_res = client.post(f"/customer/jobs/{job_id}/pay", headers=cust_headers).json()
    order_id = pay_res["provider_order_id"]

    # Confirm twice in a row -> both 200 idempotent, single confirmation PaymentEvent
    c1 = client.post("/customer/payments/demo-confirm", headers=cust_headers, json={"provider_order_id": order_id})
    c2 = client.post("/customer/payments/demo-confirm", headers=cust_headers, json={"provider_order_id": order_id})
    assert c1.status_code == 200
    assert c2.status_code == 200
    assert c2.json()["payment_status"] == PaymentStatus.SUCCESS.value
    assert c2.json()["job_status"] == JobStatus.PAID.value

    # demo-fail after already paid returns clean 409 Conflict (never 500)
    fail_after_paid = client.post(
        "/customer/payments/demo-fail",
        headers=cust_headers,
        json={"provider_order_id": order_id},
    )
    assert fail_after_paid.status_code == 409

    # Reject twice in a row -> both 200 idempotent, single Refund created
    r1 = client.patch(f"/owner/jobs/{job_id}/status", headers=owner_headers, json={"status": "REJECTED"})
    r2 = client.patch(f"/owner/jobs/{job_id}/status", headers=owner_headers, json={"status": "REJECTED"})
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r2.json()["status"] == JobStatus.REJECTED.value

    with db_session_factory() as db:
        confirm_events = db.scalars(
            select(PaymentEvent).where(
                PaymentEvent.payment_id == uuid.UUID(pay_res["payment_id"]),
                PaymentEvent.event_type == "DEMO_PAYMENT_CONFIRMED",
            )
        ).all()
        assert len(confirm_events) == 1
        refunds = db.scalars(select(Refund).where(Refund.print_job_id == uuid.UUID(job_id))).all()
        assert len(refunds) == 1

    # Confirming an already rejected unpaid job returns clean 409 Conflict
    rejected_job = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("rej.pdf", _make_pdf_bytes(3), "application/pdf")},
    ).json()
    rej_pay = client.post(f"/customer/jobs/{rejected_job['id']}/pay", headers=cust_headers).json()
    assert (
        client.patch(
            f"/owner/jobs/{rejected_job['id']}/status",
            headers=owner_headers,
            json={"status": "REJECTED"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/customer/payments/demo-confirm",
            headers=cust_headers,
            json={"provider_order_id": rej_pay["provider_order_id"]},
        ).status_code
        == 409
    )

    # Unit test: simulate a race where duplicate Refund insert triggers IntegrityError
    with db_session_factory() as db:
        job_row = db.scalar(select(PrintJob).where(PrintJob.id == uuid.UUID(job_id)))
        payment_row = db.scalar(select(Payment).where(Payment.print_job_id == uuid.UUID(job_id)))
        owner_user = db.scalar(select(User).where(User.email == "payowner5@example.com"))
        existing = db.scalar(select(Refund).where(Refund.payment_id == payment_row.payment_id))
        assert job_row is not None and payment_row is not None and owner_user is not None and existing is not None

        # Force SUCCESS status & make the initial pre-check miss the existing Refund so INSERT runs and hits UNIQUE
        payment_row.payment_status = PaymentStatus.SUCCESS
        db.commit()

        orig_scalar = db.scalar
        miss_once = {"done": False}

        def fake_scalar(stmt, *args, **kwargs):
            sql_text = str(stmt)
            if not miss_once["done"] and "FROM refunds" in sql_text:
                miss_once["done"] = True
                return None
            return orig_scalar(stmt, *args, **kwargs)

        db.scalar = fake_scalar  # type: ignore[method-assign]
        returned = refund_paid_job_on_reject(
            db,
            job=job_row,
            reason="Simulated duplicate race",
            user=owner_user,
        )
        assert returned is not None
        assert returned.id == existing.id


def test_cash_refund_due_mark_returned_and_cross_shop_isolation(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop_a = _register_shop(client, idx=6)
    shop_b = _register_shop(client, idx=7)
    headers_a = {"Authorization": f"Bearer {shop_a['access_token']}"}
    headers_b = {"Authorization": f"Bearer {shop_b['access_token']}"}
    assert client.put("/owner/shop", headers=headers_a, json={"allow_cash": True}).status_code == 200

    cust = _register_customer(client, idx=7)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}

    job = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop_a["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("cash_refund.pdf", _make_pdf_bytes(3), "application/pdf")},
    ).json()

    assert client.patch(f"/owner/jobs/{job['id']}/mark-cash-paid", headers=headers_a).status_code == 200
    rej = client.patch(
        f"/owner/jobs/{job['id']}/status",
        headers=headers_a,
        json={"status": "REJECTED", "message": "Power outage"},
    )
    assert rej.status_code == 200

    with db_session_factory() as db:
        refund = db.scalar(select(Refund).where(Refund.print_job_id == uuid.UUID(job["id"])))
        assert refund is not None
        assert refund.status == RefundStatus.CASH_REFUND_DUE
        refund_id = str(refund.id)

    payments_list = client.get("/owner/payments", headers=headers_a).json()
    assert len(payments_list) == 1
    assert payments_list[0]["refund_status"] == RefundStatus.CASH_REFUND_DUE.value
    assert payments_list[0]["refund_id"] == refund_id

    # Shop B gets 404 when attempting to mark Shop A's cash refund returned
    assert (
        client.patch(f"/owner/refunds/{refund_id}/mark-cash-returned", headers=headers_b).status_code
        == 404
    )

    # Shop A marks cash returned -> CASH_RETURNED + AuditLog
    returned_res = client.patch(f"/owner/refunds/{refund_id}/mark-cash-returned", headers=headers_a)
    assert returned_res.status_code == 200, returned_res.text
    assert returned_res.json()["status"] == RefundStatus.CASH_RETURNED.value

    payments_after = client.get("/owner/payments", headers=headers_a).json()
    assert payments_after[0]["refund_status"] == RefundStatus.CASH_RETURNED.value

    with db_session_factory() as db:
        audit = db.scalar(
            select(AuditLog).where(
                AuditLog.resource_id == refund_id,
                AuditLog.action == "REFUND_CASH_RETURNED",
            )
        )
        assert audit is not None


def test_failing_refund_provider_keeps_requested_with_error_message(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    shop = _register_shop(client, idx=8)
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}
    cust = _register_customer(client, idx=8)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}

    job = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("rzp_fail.pdf", _make_pdf_bytes(3), "application/pdf")},
    ).json()
    pay = client.post(f"/customer/jobs/{job['id']}/pay", headers=cust_headers).json()
    assert (
        client.post(
            "/customer/payments/demo-confirm",
            headers=cust_headers,
            json={"provider_order_id": pay["provider_order_id"]},
        ).status_code
        == 200
    )

    # Mark payment provider as razorpay in DB and stub RazorpayProvider.refund raises NotImplementedError
    with db_session_factory() as db:
        p = db.scalar(select(Payment).where(Payment.payment_id == uuid.UUID(pay["payment_id"])))
        assert p is not None
        p.provider = "razorpay"
        db.commit()

    caplog.set_level(logging.ERROR)
    rej = client.patch(
        f"/owner/jobs/{job['id']}/status",
        headers=owner_headers,
        json={"status": "REJECTED", "message": "Cannot fulfill"},
    )
    assert rej.status_code == 200, rej.text
    assert rej.json()["status"] == JobStatus.REJECTED.value

    with db_session_factory() as db:
        refund = db.scalar(select(Refund).where(Refund.print_job_id == uuid.UUID(job["id"])))
        assert refund is not None
        assert refund.status == RefundStatus.REQUESTED
        assert refund.error_message is not None
        assert "not yet implemented" in refund.error_message.lower()

    assert any("refund" in rec.message.lower() for rec in caplog.records if rec.levelno >= logging.ERROR)


def test_staff_forbidden_on_mark_cash_paid_and_quote_amount(client: TestClient) -> None:
    shop = _register_shop(client, idx=9)
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}
    assert client.put("/owner/shop", headers=owner_headers, json={"allow_cash": True}).status_code == 200

    staff_res = client.post(
        "/owner/staff",
        headers=owner_headers,
        json={
            "full_name": "Pay Staff",
            "email": "paystaff9@example.com",
            "mobile": "9111119909",
            "password": "StaffPassword123!",
        },
    )
    assert staff_res.status_code == 201
    staff_token = client.post(
        "/auth/login",
        json={"email": "paystaff9@example.com", "password": "StaffPassword123!"},
    ).json()["access_token"]
    staff_headers = {"Authorization": f"Bearer {staff_token}"}

    cust = _register_customer(client, idx=9)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}

    doc_job = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("staff_block.doc", _make_doc_bytes(), "application/msword")},
    ).json()

    # Staff gets 403 on setting quote and marking cash paid
    assert (
        client.patch(
            f"/owner/jobs/{doc_job['id']}/quote",
            headers=staff_headers,
            json={"total_pages": 5, "total_amount": "15.00"},
        ).status_code
        == 403
    )
    assert client.patch(f"/owner/jobs/{doc_job['id']}/mark-cash-paid", headers=staff_headers).status_code == 403

    # Owner succeeds on both quote and mark-cash-paid
    assert (
        client.patch(
            f"/owner/jobs/{doc_job['id']}/quote",
            headers=owner_headers,
            json={"total_amount": "15.00"},
        ).status_code
        == 200
    )
    assert client.patch(f"/owner/jobs/{doc_job['id']}/mark-cash-paid", headers=owner_headers).status_code == 200

    # Staff also gets 403 on marking cash refund returned
    assert (
        client.patch(
            f"/owner/jobs/{doc_job['id']}/status",
            headers=owner_headers,
            json={"status": "REJECTED"},
        ).status_code
        == 200
    )
    refund_id = client.get("/owner/payments", headers=owner_headers).json()[0]["refund_id"]
    assert client.patch(f"/owner/refunds/{refund_id}/mark-cash-returned", headers=staff_headers).status_code == 403
    assert client.patch(f"/owner/refunds/{refund_id}/mark-cash-returned", headers=owner_headers).status_code == 200
