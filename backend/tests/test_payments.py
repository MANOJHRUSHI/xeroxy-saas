from decimal import Decimal
import io
import uuid

from fastapi.testclient import TestClient
from pydantic import ValidationError
from pypdf import PdfWriter
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.models.enums import JobStatus, PaymentStatus, RefundStatus
from app.models.job import Order, PrintJob
from app.models.payment import Payment, Refund
from app.services.payment_provider import RazorpayProvider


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
