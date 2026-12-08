from datetime import datetime, timedelta, timezone
import io
import uuid
import zipfile

from fastapi.testclient import TestClient
from pypdf import PdfWriter
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.main import app, create_app
from app.models.enums import JobStatus
from app.models.job import PrintJob, PrintJobItem
from app.models.shop import Shop
from app.scripts.cleanup_files import cleanup_expired_files


def _make_pdf_bytes(num_pages: int = 2) -> bytes:
    writer = PdfWriter()
    for _ in range(num_pages):
        writer.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _make_docx_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types></Types>")
        zf.writestr("word/document.xml", "<document><body><p>Hello walk in</p></body></document>")
        zf.writestr("docProps/app.xml", "<Properties><Pages>1</Pages></Properties>")
    return buf.getvalue()


def _register_shop(client: TestClient, idx: int = 1) -> dict:
    res = client.post(
        "/auth/register-shop",
        json={
            "shop_name": f"WalkIn Print {idx}",
            "owner_name": f"Owner {idx}",
            "mobile": f"987650010{idx}",
            "email": f"walkin{idx}@example.com",
            "address": f"{idx} Main Street, Pune",
            "password": "StrongPassword123!",
            "supports_color": True,
            "supports_duplex": True,
            "supports_a3": False,
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_public_shop_upload_status_owner_and_agent_print_flow(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop = _register_shop(client, 1)
    slug = shop["shop_code"]
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}

    # 1. Public shop endpoint exposes only public shop info & options (no internal IDs or owner/customer data)
    pub_res = client.get(f"/public/shops/{slug.lower()}")
    assert pub_res.status_code == 200, pub_res.text
    pub_data = pub_res.json()
    assert pub_data["slug"] == slug
    assert pub_data["name"] == "WalkIn Print 1"
    assert pub_data["supports_color"] is True
    assert pub_data["supports_a3"] is False
    assert pub_data["allowed_file_types"] == ["docx", "jpg", "pdf", "png"]
    for forbidden_key in ("id", "shop_id", "owner_id", "email", "mobile", "address"):
        assert forbidden_key not in pub_data

    # 2. Public upload without login (sanitized filename + optional phone + job_number + status_token)
    pdf_bytes = _make_pdf_bytes(3)
    up_res = client.post(
        f"/public/shops/{slug}/jobs",
        data={
            "copies": "2",
            "color_mode": "COLOR",
            "duplex_mode": "DOUBLE",
            "paper_size": "A4",
            "page_range": "1-2",
            "customer_phone": "+91 98765 43210",
            "notes": "Spiral bind",
        },
        files={"file": ("../../evil/notes.pdf", pdf_bytes, "application/pdf")},
    )
    assert up_res.status_code == 201, up_res.text
    created = up_res.json()
    assert created["job_number"] == 1
    assert created["status"] == "PENDING"
    assert created["shop_slug"] == slug
    assert created["original_filename"] == "notes.pdf"
    assert len(created["status_token"]) >= 32
    for forbidden_key in ("id", "shop_id", "customer_id", "customer_phone", "storage_path"):
        assert forbidden_key not in created

    # 3. Status endpoint requires unguessable status_token and never leaks other jobs or phone
    assert client.get(f"/public/shops/{slug}/jobs/1/status").status_code == 401
    assert client.get(f"/public/shops/{slug}/jobs/1/status?token=wrong-guessed-token").status_code == 404
    assert client.get(f"/public/shops/{slug}/jobs/999/status?token={created['status_token']}").status_code == 404

    status_res = client.get(
        f"/public/shops/{slug}/jobs/1/status",
        params={"token": created["status_token"]},
    )
    assert status_res.status_code == 200, status_res.text
    status_data = status_res.json()
    assert status_data["job_number"] == 1
    assert status_data["status"] == "PENDING"
    assert "customer_phone" not in status_data
    assert "id" not in status_data

    # 4. Owner sees the job with job_number, filename, options, upload time, optional phone
    owner_jobs = client.get("/owner/jobs", headers=owner_headers)
    assert owner_jobs.status_code == 200
    jobs_list = owner_jobs.json()
    assert len(jobs_list) == 1
    owner_job = jobs_list[0]
    assert owner_job["job_number"] == 1
    assert owner_job["customer_phone"] == "+919876543210"
    assert owner_job["items"][0]["original_filename"] == "notes.pdf"
    assert owner_job["customer_id"] is None

    # Owner can mark cash paid even when allow_cash=False for walk-in QR jobs, accept, and agent prints it
    cash_res = client.patch(f"/owner/jobs/{owner_job['id']}/mark-cash-paid", headers=owner_headers)
    assert cash_res.status_code == 200, cash_res.text
    assert cash_res.json()["status"] == "PAID"

    acc_res = client.patch(
        f"/owner/jobs/{owner_job['id']}/status",
        headers=owner_headers,
        json={"status": "ACCEPTED"},
    )
    assert acc_res.status_code == 200

    dev = client.post("/owner/devices", headers=owner_headers, json={"name": "Shop PC"}).json()
    pair = client.post("/agent/pair", json={"pairing_code": dev["pairing_code"]}).json()
    agent_headers = {"Authorization": f"Bearer {pair['device_token']}"}

    claimed = client.get("/agent/jobs/next", headers=agent_headers)
    assert claimed.status_code == 200
    assert claimed.json()["job_id"] == owner_job["id"]

    dl = client.get(claimed.json()["download_path"], headers=agent_headers)
    assert dl.status_code == 200
    assert dl.content == pdf_bytes

    done = client.post(
        f"/agent/jobs/{owner_job['id']}/result",
        headers=agent_headers,
        json={"status": "PRINTED"},
    )
    assert done.status_code == 200
    assert done.json()["status"] == "READY"

    status_after = client.get(
        f"/public/shops/{slug}/jobs/1/status",
        headers={"X-Status-Token": created["status_token"]},
    )
    assert status_after.status_code == 200
    assert status_after.json()["status"] == "READY"

    # 5. Cleanup still deletes expired public jobs after retention window
    assert (
        client.patch(
            f"/owner/jobs/{owner_job['id']}/status",
            headers=owner_headers,
            json={"status": "COMPLETED"},
        ).status_code
        == 200
    )
    with db_session_factory() as db:
        job_row = db.scalar(select(PrintJob).where(PrintJob.id == uuid.UUID(owner_job["id"])))
        assert job_row is not None
        job_row.updated_at = datetime.now(timezone.utc) - timedelta(days=2)
        db.commit()
    with db_session_factory() as db:
        assert cleanup_expired_files(db) == 1


def test_public_upload_abuse_guards_size_type_fake_content_and_phone(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shop = _register_shop(client, 2)
    slug = shop["shop_code"]

    # Reject .doc (only pdf, docx, jpg, png allowed publicly)
    doc_res = client.post(
        f"/public/shops/{slug}/jobs",
        files={"file": ("legacy.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1rest", "application/msword")},
    )
    assert doc_res.status_code == 400
    assert "DOCX, JPG, PDF, PNG" in doc_res.json()["detail"]

    # Reject .txt and .exe
    exe_res = client.post(
        f"/public/shops/{slug}/jobs",
        files={"file": ("malware.exe", b"MZpayload", "application/octet-stream")},
    )
    assert exe_res.status_code == 400

    # Reject empty 0-byte PDF
    empty_res = client.post(
        f"/public/shops/{slug}/jobs",
        files={"file": ("empty.pdf", b"", "application/pdf")},
    )
    assert empty_res.status_code == 400

    # Reject fake extension (.pdf extension with text bytes)
    fake_res = client.post(
        f"/public/shops/{slug}/jobs",
        files={"file": ("fake.pdf", b"NOT A REAL PDF FILE", "application/pdf")},
    )
    assert fake_res.status_code == 400

    # Reject unsupported shop capability (A3 on a shop with supports_a3=False)
    a3_res = client.post(
        f"/public/shops/{slug}/jobs",
        data={"paper_size": "A3"},
        files={"file": ("ok.pdf", _make_pdf_bytes(1), "application/pdf")},
    )
    assert a3_res.status_code == 400

    # Reject malformed phone number
    bad_phone = client.post(
        f"/public/shops/{slug}/jobs",
        data={"customer_phone": "abc-not-phone"},
        files={"file": ("ok.pdf", _make_pdf_bytes(1), "application/pdf")},
    )
    assert bad_phone.status_code == 400

    # Reject oversized file (> MAX_UPLOAD_MB)
    monkeypatch.setenv("MAX_UPLOAD_MB", "1")
    get_settings.cache_clear()
    too_big = client.post(
        f"/public/shops/{slug}/jobs",
        files={"file": ("big.png", b"\x89PNG\r\n\x1a\n" + (b"0" * (1024 * 1024 + 50)), "image/png")},
    )
    assert too_big.status_code == 413

    # Accept valid DOCX without phone
    monkeypatch.setenv("MAX_UPLOAD_MB", "20")
    get_settings.cache_clear()
    docx_res = client.post(
        f"/public/shops/{slug}/jobs",
        files={
            "file": (
                "notes.docx",
                _make_docx_bytes(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert docx_res.status_code == 201, docx_res.text


def test_public_job_number_uniqueness_and_no_data_leak_across_shops(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    s1 = _register_shop(client, 3)
    s2 = _register_shop(client, 4)

    r1 = client.post(
        f"/public/shops/{s1['shop_code']}/jobs",
        files={"file": ("a.png", b"\x89PNG\r\n\x1a\npngbytes", "image/png")},
    )
    r2 = client.post(
        f"/public/shops/{s1['shop_code']}/jobs",
        files={"file": ("b.png", b"\x89PNG\r\n\x1a\npngbytes", "image/png")},
    )
    r_other = client.post(
        f"/public/shops/{s2['shop_code']}/jobs",
        files={"file": ("c.png", b"\x89PNG\r\n\x1a\npngbytes", "image/png")},
    )
    assert r1.status_code == 201 and r2.status_code == 201 and r_other.status_code == 201
    assert r1.json()["job_number"] == 1
    assert r2.json()["job_number"] == 2
    assert r_other.json()["job_number"] == 1

    # Cross-shop status token cannot view other shop's job #1
    cross = client.get(
        f"/public/shops/{s2['shop_code']}/jobs/1/status",
        params={"token": r1.json()["status_token"]},
    )
    assert cross.status_code == 404

    # DB unique constraint prevents duplicate (shop_id, job_number_date, job_number)
    with db_session_factory() as db:
        shop_row = db.scalar(select(Shop).where(Shop.shop_code == s1["shop_code"]))
        existing_job = db.scalar(
            select(PrintJob).where(PrintJob.shop_id == shop_row.id, PrintJob.job_number == 1)
        )
        dup = PrintJob(
            job_code="JOB-DUPTEST",
            job_number=1,
            job_number_date=existing_job.job_number_date,
            shop_id=shop_row.id,
            status=JobStatus.PENDING,
            total_amount=existing_job.total_amount,
            currency="INR",
        )
        db.add(dup)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


def test_public_upload_rate_limit_per_ip_and_per_shop_and_cors(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shop = _register_shop(client, 5)
    slug = shop["shop_code"]

    # 1. Public CORS headers allow wildcard on /public/* without touching restricted /health CORS
    prod_app = create_app(
        Settings(
            _env_file=None,
            app_env="production",
            jwt_secret_key="x" * 32,
            bootstrap_admin_password="StrongAdminPass123!",
            payments_provider="razorpay",
            cors_origins="https://xeroxy-saas.vercel.app",
        )
    )
    with TestClient(prod_app) as prod_client:
        preflight_pub = prod_client.options(
            f"/public/shops/{slug}/jobs",
            headers={"Origin": "https://other.origin.example", "Access-Control-Request-Method": "POST"},
        )
        assert preflight_pub.status_code == 204
        assert preflight_pub.headers.get("access-control-allow-origin") == "*"

        health_res = prod_client.get("/health", headers={"Origin": "https://other.origin.example"})
        assert health_res.headers.get("access-control-allow-origin") is None

    # 2. Per-IP rate limit triggers at 16th upload (limit 15/min)
    app.state.limiter._storage.reset()
    png_bytes = b"\x89PNG\r\n\x1a\nimg"
    for idx in range(15):
        res = client.post(
            f"/public/shops/{slug}/jobs",
            files={"file": (f"f{idx}.png", png_bytes, "image/png")},
        )
        assert res.status_code == 201, f"Attempt {idx} failed: {res.text}"

    blocked_ip = client.post(
        f"/public/shops/{slug}/jobs",
        files={"file": ("f16.png", png_bytes, "image/png")},
    )
    assert blocked_ip.status_code == 429

    # 3. Per-shop rate limit triggers at 31st upload even across distinct client IPs
    app.state.limiter._storage.reset()
    monkeypatch.setenv("TRUSTED_PROXY_COUNT", "1")
    get_settings.cache_clear()
    for idx in range(30):
        res = client.post(
            f"/public/shops/{slug}/jobs",
            headers={"X-Forwarded-For": f"203.0.113.{idx + 1}"},
            files={"file": (f"ip{idx}.png", png_bytes, "image/png")},
        )
        assert res.status_code == 201, f"Per-shop attempt {idx} failed: {res.text}"

    blocked_shop = client.post(
        f"/public/shops/{slug}/jobs",
        headers={"X-Forwarded-For": "203.0.113.200"},
        files={"file": ("ip31.png", png_bytes, "image/png")},
    )
    assert blocked_shop.status_code == 429


def test_security_hardening_docx_zip_bomb_public_queue_quota_and_headers(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app.state.limiter._storage.reset()
    shop = _register_shop(client, 6)
    slug = shop["shop_code"]
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}

    # 1. Security response headers present on API responses
    health = client.get("/health")
    assert health.status_code == 200
    assert health.headers.get("x-content-type-options") == "nosniff"
    assert health.headers.get("x-frame-options") == "DENY"
    assert health.headers.get("referrer-policy") == "no-referrer"

    # 2. Compressed DOCX > 10 MB uncompressed XML is rejected before loading unbounded XML into RAM
    bomb_buf = io.BytesIO()
    with zipfile.ZipFile(bomb_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types></Types>")
        zf.writestr("word/document.xml", "<document>" + ("A" * (11 * 1024 * 1024)) + "</document>")
    bomb_bytes = bomb_buf.getvalue()
    assert len(bomb_bytes) < 200 * 1024
    bomb_res = client.post(
        f"/public/shops/{slug}/jobs",
        files={
            "file": (
                "bomb.docx",
                bomb_bytes,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert bomb_res.status_code == 400
    assert "uncompressed size limit" in bomb_res.json()["detail"].lower()

    # 3. Pending public walk-in cap blocks flooding and unpaid PENDING public jobs do not burn monthly quota
    monkeypatch.setenv("MAX_PENDING_PUBLIC_JOBS_PER_SHOP", "2")
    get_settings.cache_clear()
    png_bytes = b"\x89PNG\r\n\x1a\nimg"
    first = client.post(
        f"/public/shops/{slug}/jobs",
        files={"file": ("p1.png", png_bytes, "image/png")},
    )
    assert first.status_code == 201
    second = client.post(
        f"/public/shops/{slug}/jobs",
        files={"file": ("p2.png", png_bytes, "image/png")},
    )
    assert second.status_code == 201
    third = client.post(
        f"/public/shops/{slug}/jobs",
        files={"file": ("p3.png", png_bytes, "image/png")},
    )
    assert third.status_code == 429

    # Unpaid PENDING public uploads must not consume shop's monthly plan quota
    sub_before = client.get("/owner/subscription", headers=owner_headers).json()
    assert sub_before["jobs_used_this_month"] == 0

    # Once owner marks one cash-paid, it counts toward monthly usage
    owner_jobs = client.get("/owner/jobs", headers=owner_headers).json()
    paid = client.patch(f"/owner/jobs/{owner_jobs[0]['id']}/mark-cash-paid", headers=owner_headers)
    assert paid.status_code == 200
    sub_after = client.get("/owner/subscription", headers=owner_headers).json()
    assert sub_after["jobs_used_this_month"] == 1
