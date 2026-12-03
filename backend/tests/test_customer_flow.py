from datetime import datetime, timedelta, timezone
from decimal import Decimal
import io
from pathlib import Path
import uuid
import zipfile

from fastapi.testclient import TestClient
from pypdf import PdfWriter
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.models.enums import JobStatus
from app.models.job import PrintJob, PrintJobItem
from app.models.shop import Shop, Subscription


def _make_pdf_bytes(num_pages: int = 3) -> bytes:
    writer = PdfWriter()
    for _ in range(num_pages):
        writer.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _make_png_bytes() -> bytes:
    # Minimal valid PNG signature + IHDR chunk header
    return b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"


def _make_jpg_bytes() -> bytes:
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


def _make_doc_bytes() -> bytes:
    return b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64


def _make_docx_bytes(
    *,
    metadata_pages: int | None = None,
    word_count: int = 10,
) -> bytes:
    buf = io.BytesIO()
    words = " ".join(f"word{i}" for i in range(word_count))
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types></Types>")
        zf.writestr(
            "word/document.xml",
            (
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                f"<w:body><w:p><w:r><w:t>{words}</w:t></w:r></w:p></w:body>"
                "</w:document>"
            ),
        )
        if metadata_pages is not None:
            zf.writestr(
                "docProps/app.xml",
                (
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
                    f"<Pages>{metadata_pages}</Pages>"
                    "</Properties>"
                ),
            )
    return buf.getvalue()


def _register_shop(client: TestClient, *, idx: int) -> dict:
    res = client.post(
        "/auth/register-shop",
        json={
            "shop_name": f"Print Shop {idx}",
            "owner_name": f"Owner {idx}",
            "mobile": f"987654100{idx}",
            "email": f"printowner{idx}@example.com",
            "address": f"{idx}0 Station Road, Pune",
            "password": "OwnerPassword123!",
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def _register_customer(client: TestClient, *, idx: int) -> dict:
    res = client.post(
        "/auth/register",
        json={
            "full_name": f"Customer {idx}",
            "email": f"cust{idx}@example.com",
            "mobile": f"980000000{idx}",
            "password": "CustomerPassword123!",
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_public_shop_lookup_hides_private_fields_and_blocks_inactive_or_expired(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop_data = _register_shop(client, idx=1)
    shop_code = shop_data["shop_code"]

    # Public lookup works without login and hides private/internal fields
    res = client.get(f"/shops/{shop_code.lower()}")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["shop_code"] == shop_code
    assert body["name"] == "Print Shop 1"
    assert body["is_active"] is True
    assert "pricing" in body
    assert body["pricing"]["bw_per_page"] == "2.00"
    assert body["pricing"]["color_per_page"] == "10.00"
    assert body["pricing"]["copy_handling_fee"] == "0.00"

    for forbidden_key in ("id", "owner_id", "email", "owner_email", "mobile"):
        assert forbidden_key not in body
        assert forbidden_key not in body["pricing"]

    # Unknown shop code -> 404
    assert client.get("/shops/SHOP9999").status_code == 404

    # Expired trial -> 404
    with db_session_factory() as db:
        sub = db.scalar(
            select(Subscription).where(Subscription.shop_id == uuid.UUID(shop_data["shop_id"]))
        )
        assert sub is not None
        sub.ends_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    assert client.get(f"/shops/{shop_code}").status_code == 404

    # Restore trial, deactivate shop -> 404
    with db_session_factory() as db:
        sub = db.scalar(
            select(Subscription).where(Subscription.shop_id == uuid.UUID(shop_data["shop_id"]))
        )
        sub.ends_at = datetime.now(timezone.utc) + timedelta(days=3)
        shop = db.scalar(select(Shop).where(Shop.id == uuid.UUID(shop_data["shop_id"])))
        shop.is_active = False
        db.commit()
    assert client.get(f"/shops/{shop_code}").status_code == 404


def test_upload_validation_bad_type_fake_extension_and_oversize(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shop = _register_shop(client, idx=2)
    cust = _register_customer(client, idx=1)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}

    # Shop owner cannot call customer job endpoint (403)
    owner_attempt = client.post(
        "/customer/jobs",
        headers=owner_headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("doc.pdf", _make_pdf_bytes(1), "application/pdf")},
    )
    assert owner_attempt.status_code == 403

    # Disallowed extension (.txt / .exe)
    bad_ext = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("notes.txt", b"hello world", "text/plain")},
    )
    assert bad_ext.status_code == 400

    # Fake extension: plain text disguised as .pdf
    fake_pdf = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("fake.pdf", b"not actually a pdf file", "application/pdf")},
    )
    assert fake_pdf.status_code == 400

    # Fake extension: PNG bytes disguised as .pdf
    png_as_pdf = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("image.pdf", _make_png_bytes(), "application/pdf")},
    )
    assert png_as_pdf.status_code == 400

    # Fake extension: random zip disguised as .docx (missing word/document.xml)
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w") as zf:
        zf.writestr("random.txt", "hello")
    fake_docx = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={
            "file": (
                "fake.docx",
                zip_buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert fake_docx.status_code == 400

    # Oversize upload rejected with 413
    monkeypatch.setenv("MAX_UPLOAD_MB", "1")
    get_settings.cache_clear()
    oversized_payload = b"%PDF-" + (b"0" * (1024 * 1024 + 64))
    oversize_res = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("huge.pdf", oversized_payload, "application/pdf")},
    )
    assert oversize_res.status_code == 413


def test_price_calculation_pdf_pages_and_non_pdf_unknown_pages(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop = _register_shop(client, idx=3)
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}
    cust = _register_customer(client, idx=2)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}

    # Configure pricing: B/W=2.50, Color=12.00, copy_handling_fee=1.00, minimum_order_amount=5.00
    pricing_res = client.put(
        "/owner/pricing",
        headers=owner_headers,
        json={
            "bw_per_page": "2.50",
            "color_per_page": "12.00",
            "copy_handling_fee": "1.00",
            "minimum_order_amount": "5.00",
        },
    )
    assert pricing_res.status_code == 200

    # 4-page PDF, page_range="1-3" (3 selected pages), copies=2, COLOR:
    # (12.00 * 3 * 2) + (1.00 * 2) = 72.00 + 2.00 = 74.00
    # Also test path-traversal filename is never used as filesystem path
    pdf_res = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={
            "shop_code": shop["shop_code"],
            "copies": "2",
            "color_mode": "COLOR",
            "page_range": "1-3",
            "notes": "Bind with spiral",
        },
        files={"file": ("../../evil/report.pdf", _make_pdf_bytes(4), "application/pdf")},
    )
    assert pdf_res.status_code == 201, pdf_res.text
    job_data = pdf_res.json()
    assert job_data["status"] == JobStatus.PENDING.value
    assert Decimal(job_data["total_amount"]) == Decimal("74.00")
    assert job_data["notes"] == "Bind with spiral"
    item = job_data["items"][0]
    assert item["total_pages"] == 4
    assert item["selected_pages"] == 3
    assert item["pages_status"] == "known"

    # Verify stored file is inside uploads_dir with random safe filename
    with db_session_factory() as db:
        db_item = db.scalar(select(PrintJobItem).where(PrintJobItem.id == uuid.UUID(item["id"])))
        assert db_item is not None
        assert "evil" not in db_item.stored_filename
        stored_path = Path(db_item.storage_path).resolve()
        assert stored_path.exists()
        assert stored_path.is_relative_to((get_settings().uploads_dir).resolve())

    # DOCX with metadata <Pages>3</Pages>, copies=2, BW (2.50/page, 1.00/copy):
    # (2.50 * 3 * 2) + (1.00 * 2) = 15.00 + 2.00 = 17.00
    docx_meta_res = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "2", "color_mode": "BW"},
        files={
            "file": (
                "meta.docx",
                _make_docx_bytes(metadata_pages=3),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert docx_meta_res.status_code == 201, docx_meta_res.text
    docx_meta_job = docx_meta_res.json()
    assert Decimal(docx_meta_job["total_amount"]) == Decimal("17.00")
    assert docx_meta_job["page_count_estimated"] is False
    assert docx_meta_job["items"][0]["total_pages"] == 3
    assert docx_meta_job["items"][0]["selected_pages"] == 3
    assert docx_meta_job["items"][0]["pages_status"] == "known"

    # DOCX without metadata (~1200 words -> ceil(1200/500) = 3 pages), copies=2, BW -> 17.00
    docx_words_res = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "2", "color_mode": "BW"},
        files={
            "file": (
                "words.docx",
                _make_docx_bytes(metadata_pages=None, word_count=1200),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert docx_words_res.status_code == 201, docx_words_res.text
    docx_words_job = docx_words_res.json()
    assert Decimal(docx_words_job["total_amount"]) == Decimal("17.00")
    assert docx_words_job["page_count_estimated"] is True
    assert docx_words_job["items"][0]["total_pages"] == 3

    # JPG & PNG count as 1 page: copies=2, COLOR (12.00 * 1 * 2 + 1.00 * 2 = 26.00)
    for filename, payload, content_type in [
        ("photo.jpg", _make_jpg_bytes(), "image/jpeg"),
        ("scan.png", _make_png_bytes(), "image/png"),
    ]:
        res = client.post(
            "/customer/jobs",
            headers=cust_headers,
            data={"shop_code": shop["shop_code"], "copies": "2", "color_mode": "COLOR"},
            files={"file": (filename, payload, content_type)},
        )
        assert res.status_code == 201, f"{filename} failed: {res.text}"
        img_job = res.json()
        assert img_job["status"] == JobStatus.PENDING.value
        assert Decimal(img_job["total_amount"]) == Decimal("26.00")
        assert img_job["page_count_estimated"] is False
        assert img_job["items"][0]["total_pages"] == 1
        assert img_job["items"][0]["selected_pages"] == 1
        assert img_job["items"][0]["pages_status"] == "known"

    # Old DOC (pages unreadable): estimated flag visible to owner & customer, priced using page count * copies (not minimum order 5.00)
    cust2 = _register_customer(client, idx=99)
    cust2_headers = {"Authorization": f"Bearer {cust2['access_token']}"}
    doc_res = client.post(
        "/customer/jobs",
        headers=cust2_headers,
        data={"shop_code": shop["shop_code"], "copies": "3", "color_mode": "BW"},
        files={"file": ("legacy.doc", _make_doc_bytes(), "application/msword")},
    )
    assert doc_res.status_code == 201, doc_res.text
    doc_job = doc_res.json()
    assert doc_job["page_count_estimated"] is True
    assert Decimal(doc_job["total_amount"]) == Decimal("10.50")  # (2.50 * 1 * 3) + (1.00 * 3)
    assert doc_job["items"][0]["pages_status"] == "estimated"
    assert doc_job["items"][0]["total_pages"] == 1

    owner_doc_view = client.get(f"/owner/jobs/{doc_job['id']}", headers=owner_headers)
    assert owner_doc_view.status_code == 200
    assert owner_doc_view.json()["page_count_estimated"] is True
    assert owner_doc_view.json()["items"][0]["pages_status"] == "estimated"


def test_customer_isolation_and_cancel_rules(client: TestClient) -> None:
    shop = _register_shop(client, idx=4)
    cust_a = _register_customer(client, idx=3)
    cust_b = _register_customer(client, idx=4)
    headers_a = {"Authorization": f"Bearer {cust_a['access_token']}"}
    headers_b = {"Authorization": f"Bearer {cust_b['access_token']}"}
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}

    job_a = client.post(
        "/customer/jobs",
        headers=headers_a,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("a.pdf", _make_pdf_bytes(2), "application/pdf")},
    ).json()
    job_b = client.post(
        "/customer/jobs",
        headers=headers_b,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("b.pdf", _make_pdf_bytes(2), "application/pdf")},
    ).json()

    # Customer A only sees Customer A's jobs
    list_a = client.get("/customer/jobs", headers=headers_a)
    assert list_a.status_code == 200
    assert [j["id"] for j in list_a.json()] == [job_a["id"]]

    assert client.get(f"/customer/jobs/{job_a['id']}", headers=headers_a).status_code == 200
    assert client.get(f"/customer/jobs/{job_b['id']}", headers=headers_a).status_code == 404
    assert client.post(f"/customer/jobs/{job_b['id']}/cancel", headers=headers_a).status_code == 404

    # Customer A can cancel PENDING job
    cancel_a = client.post(f"/customer/jobs/{job_a['id']}/cancel", headers=headers_a)
    assert cancel_a.status_code == 200
    assert cancel_a.json()["status"] == JobStatus.CANCELLED.value

    # Cannot cancel again once no longer PENDING
    assert client.post(f"/customer/jobs/{job_a['id']}/cancel", headers=headers_a).status_code == 400

    # Once owner accepts job_b, Customer B cannot cancel it
    assert (
        client.patch(
            f"/owner/jobs/{job_b['id']}/status",
            headers=owner_headers,
            json={"status": "ACCEPTED"},
        ).status_code
        == 200
    )
    assert client.post(f"/customer/jobs/{job_b['id']}/cancel", headers=headers_b).status_code == 400


def test_owner_and_staff_job_isolation_transitions_file_download_and_active_guard(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop_a = _register_shop(client, idx=5)
    shop_b = _register_shop(client, idx=6)
    headers_a = {"Authorization": f"Bearer {shop_a['access_token']}"}
    headers_b = {"Authorization": f"Bearer {shop_b['access_token']}"}

    # Add staff to Shop A
    staff_a_res = client.post(
        "/owner/staff",
        headers=headers_a,
        json={
            "full_name": "Staff A",
            "email": "staffa_jobs@example.com",
            "mobile": "9111111200",
            "password": "StaffPassword123!",
        },
    )
    assert staff_a_res.status_code == 201
    staff_a_headers = {
        "Authorization": "Bearer "
        + client.post(
            "/auth/login",
            json={"email": "staffa_jobs@example.com", "password": "StaffPassword123!"},
        ).json()["access_token"]
    }

    cust = _register_customer(client, idx=5)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}

    pdf_bytes = _make_pdf_bytes(2)
    job_a = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop_a["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("shop_a_doc.pdf", pdf_bytes, "application/pdf")},
    ).json()
    job_b = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop_b["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("shop_b_doc.pdf", _make_pdf_bytes(1), "application/pdf")},
    ).json()

    # Shop A sees only Shop A's jobs; Shop B's job ID gives 404 everywhere
    assert [j["id"] for j in client.get("/owner/jobs", headers=headers_a).json()] == [job_a["id"]]
    assert [j["id"] for j in client.get("/owner/jobs", headers=staff_a_headers).json()] == [job_a["id"]]
    assert client.get(f"/owner/jobs/{job_b['id']}", headers=headers_a).status_code == 404
    assert client.patch(f"/owner/jobs/{job_b['id']}/status", headers=headers_a, json={"status": "ACCEPTED"}).status_code == 404
    assert client.get(f"/owner/jobs/{job_b['id']}/file", headers=headers_a).status_code == 404
    assert client.get(f"/owner/jobs/{job_b['id']}/file", headers=staff_a_headers).status_code == 404

    # Customer cannot download owner file endpoint (403)
    assert client.get(f"/owner/jobs/{job_a['id']}/file", headers=cust_headers).status_code == 403

    # Owner and staff of Shop A can download Shop A's file safely
    dl_owner = client.get(f"/owner/jobs/{job_a['id']}/file", headers=headers_a)
    assert dl_owner.status_code == 200
    assert dl_owner.content == pdf_bytes
    dl_staff = client.get(f"/owner/jobs/{job_a['id']}/file", headers=staff_a_headers)
    assert dl_staff.status_code == 200
    assert dl_staff.content == pdf_bytes

    # Invalid transitions return 400
    assert client.patch(f"/owner/jobs/{job_a['id']}/status", headers=headers_a, json={"status": "PRINTING"}).status_code == 400
    assert client.patch(f"/owner/jobs/{job_a['id']}/status", headers=headers_a, json={"status": "COMPLETED"}).status_code == 400

    # Valid transition path: PENDING -> ACCEPTED -> PRINTING -> READY -> COMPLETED
    for next_status in ("ACCEPTED", "PRINTING", "READY", "COMPLETED"):
        step = client.patch(
            f"/owner/jobs/{job_a['id']}/status",
            headers=staff_a_headers if next_status == "PRINTING" else headers_a,
            json={"status": next_status},
        )
        assert step.status_code == 200, step.text
        assert step.json()["status"] == next_status

    # Status filter works
    completed_list = client.get("/owner/jobs?status=COMPLETED", headers=headers_a).json()
    assert [j["id"] for j in completed_list] == [job_a["id"]]
    assert client.get("/owner/jobs?status=PENDING", headers=headers_a).json() == []

    # Further transition from COMPLETED gives 400
    assert client.patch(f"/owner/jobs/{job_a['id']}/status", headers=headers_a, json={"status": "REJECTED"}).status_code == 400

    # PENDING -> REJECTED also works, then no further transition
    job_b_rej = client.patch(f"/owner/jobs/{job_b['id']}/status", headers=headers_b, json={"status": "REJECTED"})
    assert job_b_rej.status_code == 200
    assert job_b_rej.json()["status"] == "REJECTED"
    assert client.patch(f"/owner/jobs/{job_b['id']}/status", headers=headers_b, json={"status": "ACCEPTED"}).status_code == 400

    # Expired trial blocks /owner/jobs* with 403
    with db_session_factory() as db:
        sub = db.scalar(
            select(Subscription).where(Subscription.shop_id == uuid.UUID(shop_a["shop_id"]))
        )
        sub.ends_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()

    assert client.get("/owner/jobs", headers=headers_a).status_code == 403
    assert client.get(f"/owner/jobs/{job_a['id']}", headers=headers_a).status_code == 403
    assert client.get(f"/owner/jobs/{job_a['id']}/file", headers=headers_a).status_code == 403
    assert client.patch(f"/owner/jobs/{job_a['id']}/status", headers=headers_a, json={"status": "ACCEPTED"}).status_code == 403


def test_rate_limiting_on_customer_job_upload(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MAX_PENDING_JOBS_PER_CUSTOMER", "20")
    get_settings.cache_clear()

    shop = _register_shop(client, idx=7)
    cust = _register_customer(client, idx=6)
    headers = {"Authorization": f"Bearer {cust['access_token']}"}
    pdf_bytes = _make_pdf_bytes(1)

    for _ in range(10):
        resp = client.post(
            "/customer/jobs",
            headers=headers,
            data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
            files={"file": ("rate.pdf", pdf_bytes, "application/pdf")},
        )
        assert resp.status_code == 201, resp.text

    blocked = client.post(
        "/customer/jobs",
        headers=headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("rate.pdf", pdf_bytes, "application/pdf")},
    )
    assert blocked.status_code == 429


def test_file_cleanup_on_cancel_and_reject_and_410_on_download(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop = _register_shop(client, idx=8)
    cust = _register_customer(client, idx=7)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}

    # Job 1: cancelled by customer -> file deleted, marked file_deleted, download returns 410
    j1 = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("cancel_me.pdf", _make_pdf_bytes(1), "application/pdf")},
    ).json()
    with db_session_factory() as db:
        j1_path = Path(
            db.scalar(select(PrintJobItem.storage_path).where(PrintJobItem.print_job_id == uuid.UUID(j1["id"])))
        )
        assert j1_path.exists()

    cancel_res = client.post(f"/customer/jobs/{j1['id']}/cancel", headers=cust_headers)
    assert cancel_res.status_code == 200
    assert cancel_res.json()["file_deleted"] is True
    assert not j1_path.exists()
    assert client.get(f"/owner/jobs/{j1['id']}/file", headers=owner_headers).status_code == 410

    # Job 2: rejected by owner -> file deleted, marked file_deleted, download returns 410
    j2 = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("reject_me.pdf", _make_pdf_bytes(1), "application/pdf")},
    ).json()
    with db_session_factory() as db:
        j2_path = Path(
            db.scalar(select(PrintJobItem.storage_path).where(PrintJobItem.print_job_id == uuid.UUID(j2["id"])))
        )
        assert j2_path.exists()

    rej_res = client.patch(
        f"/owner/jobs/{j2['id']}/status",
        headers=owner_headers,
        json={"status": "REJECTED"},
    )
    assert rej_res.status_code == 200
    assert rej_res.json()["file_deleted"] is True
    assert not j2_path.exists()
    assert client.get(f"/owner/jobs/{j2['id']}/file", headers=owner_headers).status_code == 410


def test_cleanup_files_script_is_idempotent_and_marks_410(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.scripts.cleanup_files import cleanup_expired_files

    monkeypatch.setenv("FILE_RETENTION_DAYS", "7")
    get_settings.cache_clear()

    shop = _register_shop(client, idx=9)
    cust = _register_customer(client, idx=8)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}

    # Completed job older than 7 days -> should be cleaned up
    j_old = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("old_done.pdf", _make_pdf_bytes(1), "application/pdf")},
    ).json()
    for next_status in ("ACCEPTED", "PRINTING", "READY", "COMPLETED"):
        assert (
            client.patch(
                f"/owner/jobs/{j_old['id']}/status",
                headers=owner_headers,
                json={"status": next_status},
            ).status_code
            == 200
        )

    # Pending job past expires_at -> should be cleaned up
    j_exp = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("expired.pdf", _make_pdf_bytes(1), "application/pdf")},
    ).json()

    # Recent completed job -> should NOT be cleaned up
    j_fresh = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("fresh_done.pdf", _make_pdf_bytes(1), "application/pdf")},
    ).json()
    for next_status in ("ACCEPTED", "PRINTING", "READY", "COMPLETED"):
        assert (
            client.patch(
                f"/owner/jobs/{j_fresh['id']}/status",
                headers=owner_headers,
                json={"status": next_status},
            ).status_code
            == 200
        )

    with db_session_factory() as db:
        old_job = db.scalar(select(PrintJob).where(PrintJob.id == uuid.UUID(j_old["id"])))
        old_job.updated_at = datetime.now(timezone.utc) - timedelta(days=8)
        exp_item = db.scalar(select(PrintJobItem).where(PrintJobItem.print_job_id == uuid.UUID(j_exp["id"])))
        exp_item.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
        old_path = Path(
            db.scalar(select(PrintJobItem.storage_path).where(PrintJobItem.print_job_id == uuid.UUID(j_old["id"])))
        )
        exp_path = Path(exp_item.storage_path)
        fresh_path = Path(
            db.scalar(select(PrintJobItem.storage_path).where(PrintJobItem.print_job_id == uuid.UUID(j_fresh["id"])))
        )
        db.commit()

    # First run cleans up j_old and j_exp, keeps j_fresh
    with db_session_factory() as db:
        deleted_count = cleanup_expired_files(db)
        assert deleted_count == 2

    assert not old_path.exists()
    assert not exp_path.exists()
    assert fresh_path.exists()
    assert client.get(f"/owner/jobs/{j_old['id']}/file", headers=owner_headers).status_code == 410
    assert client.get(f"/owner/jobs/{j_exp['id']}/file", headers=owner_headers).status_code == 410
    assert client.get(f"/owner/jobs/{j_fresh['id']}/file", headers=owner_headers).status_code == 200

    # Second run is idempotent (deletes 0)
    with db_session_factory() as db:
        assert cleanup_expired_files(db) == 0


def test_upload_order_leaves_no_orphan_file_and_enforces_limits(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shop = _register_shop(client, idx=10)
    cust = _register_customer(client, idx=9)
    headers = {"Authorization": f"Bearer {cust['access_token']}"}
    uploads_dir = get_settings().uploads_dir

    # 1. Invalid shop_code: no file written to disk
    bad_shop = client.post(
        "/customer/jobs",
        headers=headers,
        data={"shop_code": "SHOP9999", "copies": "1", "color_mode": "BW"},
        files={"file": ("orphan.pdf", _make_pdf_bytes(1), "application/pdf")},
    )
    assert bad_shop.status_code == 404
    assert not uploads_dir.exists() or list(uploads_dir.iterdir()) == []

    # 2. Expired trial shop: no file written to disk
    with db_session_factory() as db:
        sub = db.scalar(select(Subscription).where(Subscription.shop_id == uuid.UUID(shop["shop_id"])))
        sub.ends_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()

    exp_shop = client.post(
        "/customer/jobs",
        headers=headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("orphan2.pdf", _make_pdf_bytes(1), "application/pdf")},
    )
    assert exp_shop.status_code == 404
    assert not uploads_dir.exists() or list(uploads_dir.iterdir()) == []

    # Restore trial
    with db_session_factory() as db:
        sub = db.scalar(select(Subscription).where(Subscription.shop_id == uuid.UUID(shop["shop_id"])))
        sub.ends_at = datetime.now(timezone.utc) + timedelta(days=3)
        db.commit()

    # 3. MAX_PAGES_PER_JOB limit enforced (set to 3 via env, upload 4 pages -> 400 and no file left)
    monkeypatch.setenv("MAX_PAGES_PER_JOB", "3")
    get_settings.cache_clear()
    too_many_pages = client.post(
        "/customer/jobs",
        headers=headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("big.pdf", _make_pdf_bytes(4), "application/pdf")},
    )
    assert too_many_pages.status_code == 400
    assert "page" in too_many_pages.json()["detail"].lower()
    assert not uploads_dir.exists() or list(uploads_dir.iterdir()) == []

    monkeypatch.setenv("MAX_PAGES_PER_JOB", "500")
    get_settings.cache_clear()

    # 4. MAX_PENDING_JOBS_PER_CUSTOMER (default 5): 5 succeed, 6th gives 400 and leaves no extra file
    for i in range(5):
        ok = client.post(
            "/customer/jobs",
            headers=headers,
            data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
            files={"file": (f"ok{i}.pdf", _make_pdf_bytes(1), "application/pdf")},
        )
        assert ok.status_code == 201

    assert len(list(uploads_dir.iterdir())) == 5
    sixth = client.post(
        "/customer/jobs",
        headers=headers,
        data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("sixth.pdf", _make_pdf_bytes(1), "application/pdf")},
    )
    assert sixth.status_code == 400
    assert "pending" in sixth.json()["detail"].lower()
    assert len(list(uploads_dir.iterdir())) == 5

    # 5. If DB write fails after file save, orphan file is removed
    monkeypatch.setenv("MAX_PENDING_JOBS_PER_CUSTOMER", "10")
    get_settings.cache_clear()

    def failing_commit(self):
        raise RuntimeError("Simulated DB commit failure")

    monkeypatch.setattr(Session, "commit", failing_commit)
    with pytest.raises(RuntimeError, match="Simulated DB commit failure"):
        client.post(
            "/customer/jobs",
            headers=headers,
            data={"shop_code": shop["shop_code"], "copies": "1", "color_mode": "BW"},
            files={"file": ("dbfail.pdf", _make_pdf_bytes(1), "application/pdf")},
        )
    assert len(list(uploads_dir.iterdir())) == 5
