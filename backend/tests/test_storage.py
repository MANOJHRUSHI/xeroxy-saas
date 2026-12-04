from datetime import datetime, timedelta, timezone
import io
import logging
from pathlib import Path
from unittest.mock import MagicMock
import uuid

from fastapi.testclient import TestClient
import httpx
from pydantic import ValidationError
from pypdf import PdfWriter
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.main import create_app
from app.models.enums import DeviceStatus, JobStatus
from app.models.job import PrintJob, PrintJobItem
from app.models.shop import QRCode, Shop
from app.scripts.cleanup_files import cleanup_expired_files, run_cleanup_with_lock
from app.services.storage_service import (
    LocalStorageBackend,
    StorageError,
    StorageObjectNotFoundError,
    SupabaseStorageBackend,
    normalize_object_key,
)


def _make_pdf_bytes(num_pages: int = 2) -> bytes:
    writer = PdfWriter()
    for _ in range(num_pages):
        writer.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


class InMemorySupabaseTransport(httpx.BaseTransport):
    """Fake Supabase Storage REST API over httpx.MockTransport style handling."""

    def __init__(self, expected_service_key: str, bucket: str = "uploads") -> None:
        self.expected_service_key = expected_service_key
        self.bucket = bucket
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.requests: list[tuple[str, str]] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, request.url.path))
        auth = request.headers.get("Authorization")
        apikey = request.headers.get("apikey")
        if auth != f"Bearer {self.expected_service_key}" or apikey != self.expected_service_key:
            return httpx.Response(403, json={"error": "Unauthorized"})

        path = request.url.path
        auth_prefix = f"/storage/v1/object/authenticated/{self.bucket}/"
        obj_prefix = f"/storage/v1/object/{self.bucket}/"

        if request.method == "POST" and path.startswith(obj_prefix):
            key = path[len(obj_prefix) :]
            ctype = request.headers.get("Content-Type", "application/octet-stream")
            self.objects[key] = (request.read(), ctype)
            return httpx.Response(200, json={"Key": f"{self.bucket}/{key}"})

        if request.method == "GET" and path.startswith(auth_prefix):
            key = path[len(auth_prefix) :]
            found = self.objects.get(key)
            if not found:
                return httpx.Response(400, json={"statusCode": "404", "error": "not_found"})
            data, ctype = found
            return httpx.Response(200, content=data, headers={"Content-Type": ctype})

        if request.method == "HEAD" and path.startswith(auth_prefix):
            key = path[len(auth_prefix) :]
            if key not in self.objects:
                return httpx.Response(404)
            return httpx.Response(200)

        if request.method == "DELETE" and path.startswith(obj_prefix):
            key = path[len(obj_prefix) :]
            if key not in self.objects:
                return httpx.Response(404, json={"error": "not_found"})
            del self.objects[key]
            return httpx.Response(200, json={"message": "Deleted"})

        return httpx.Response(404)


def test_supabase_storage_backend_save_stream_exists_delete_and_legacy_paths(tmp_path: Path) -> None:
    secret_key = "sb-service-role-super-secret-value"
    transport = InMemorySupabaseTransport(secret_key, bucket="uploads")
    backend = SupabaseStorageBackend(
        supabase_url="https://demo.supabase.co",
        service_role_key=secret_key,
        bucket="uploads",
        transport=transport,
    )

    src_file = tmp_path / "doc.pdf"
    pdf_bytes = _make_pdf_bytes(2)
    src_file.write_bytes(pdf_bytes)

    stored_key = backend.save("uploads/abc123.pdf", src_file, content_type="application/pdf")
    assert stored_key == "uploads/abc123.pdf"
    assert backend.exists(stored_key) is True

    # Backward-compatible legacy local paths resolve to the same object key in Supabase
    assert backend.exists("/opt/render/project/src/backend/storage/uploads/abc123.pdf") is True
    assert backend.exists(r"C:\app\storage\uploads\abc123.pdf") is True

    streamed = b"".join(backend.open_stream(stored_key, chunk_size=17))
    assert streamed == pdf_bytes
    assert b"".join(backend.open_stream("/app/storage/uploads/abc123.pdf")) == pdf_bytes

    backend.delete(stored_key)
    assert backend.exists(stored_key) is False
    # Idempotent delete on missing object
    backend.delete(stored_key)

    with pytest.raises(StorageObjectNotFoundError):
        backend.open_stream(stored_key)

    # Bad credentials never leak service_role_key in raised StorageError
    bad_backend = SupabaseStorageBackend(
        supabase_url="https://demo.supabase.co",
        service_role_key="wrong-key-must-never-leak",
        bucket="uploads",
        transport=transport,
    )
    with pytest.raises(StorageError) as exc_info:
        bad_backend.save("uploads/fail.pdf", b"data")
    assert "wrong-key-must-never-leak" not in str(exc_info.value)


def test_local_storage_backward_compatibility_and_path_traversal_guard(tmp_path: Path) -> None:
    storage_root = tmp_path / "storage"
    backend = LocalStorageBackend(storage_root)

    # Save using object key; preserves local full path behavior inside STORAGE_DIR
    ref = backend.save("uploads/file1.pdf", b"%PDF-local", content_type="application/pdf")
    assert Path(ref).resolve().is_relative_to(storage_root.resolve())
    assert backend.exists(ref) is True

    # Local backend also resolves relative object key and bare filename
    assert backend.exists("uploads/file1.pdf") is True
    assert backend.exists("file1.pdf") is True
    assert b"".join(backend.open_stream("uploads/file1.pdf")) == b"%PDF-local"

    # Reject path traversal outside storage_root
    assert normalize_object_key("uploads/test.pdf") == "uploads/test.pdf"
    with pytest.raises(StorageObjectNotFoundError):
        backend.open_stream("../../etc/passwd")
    assert backend.exists("../../etc/passwd") is False

    backend.delete("uploads/file1.pdf")
    assert backend.exists(ref) is False


def test_upload_download_agent_qr_and_cleanup_with_mocked_supabase(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret_key = "sb-service-role-integration-secret"
    transport = InMemorySupabaseTransport(secret_key, bucket="uploads")
    fake_supabase = SupabaseStorageBackend(
        supabase_url="https://demo.supabase.co",
        service_role_key=secret_key,
        bucket="uploads",
        transport=transport,
    )

    monkeypatch.setenv("STORAGE_BACKEND", "supabase")
    monkeypatch.setenv("SUPABASE_URL", "https://demo.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", secret_key)
    monkeypatch.setenv("SUPABASE_BUCKET", "uploads")
    monkeypatch.setenv("FILE_RETENTION_DAYS", "1")
    monkeypatch.setenv("PENDING_JOB_EXPIRY_HOURS", "24")
    get_settings.cache_clear()

    # Patch get_storage_backend everywhere imported so Fake transport backs all storage calls
    for module_path in (
        "app.services.storage_service.get_storage_backend",
        "app.services.upload_service.get_storage_backend",
        "app.services.job_service.get_storage_backend",
        "app.services.agent_service.get_storage_backend",
        "app.services.qr_service.get_storage_backend",
        "app.api.customer.get_storage_backend",
        "app.scripts.cleanup_files.get_storage_backend",
    ):
        monkeypatch.setattr(module_path, lambda *args, **kwargs: fake_supabase)

    # 1. Shop owner registers -> QR code stored via Supabase object key
    reg_owner = client.post(
        "/auth/register-shop",
        json={
            "shop_name": "Supabase Print Shop",
            "owner_name": "Supabase Owner",
            "mobile": "9876599001",
            "email": "sbowner@example.com",
            "address": "10 Cloud Street, Pune",
            "password": "StrongPassword123!",
        },
    )
    assert reg_owner.status_code == 201, reg_owner.text
    owner_data = reg_owner.json()
    owner_headers = {"Authorization": f"Bearer {owner_data['access_token']}"}
    shop_code = owner_data["shop_code"]

    with db_session_factory() as db:
        qr = db.scalar(select(QRCode).where(QRCode.shop_id == uuid.UUID(owner_data["shop_id"])))
        assert qr is not None
        assert qr.image_path == f"qr_codes/{shop_code}.png"
        assert fake_supabase.exists(qr.image_path) is True

    # 2. Customer registers and uploads PDF -> stored in Supabase with ONLY object key in storage_path
    reg_cust = client.post(
        "/auth/register",
        json={
            "email": "sbcust@example.com",
            "mobile": "9876599002",
            "password": "StrongPassword123!",
            "full_name": "Supabase Customer",
        },
    )
    assert reg_cust.status_code == 201, reg_cust.text
    cust_headers = {"Authorization": f"Bearer {reg_cust.json()['access_token']}"}

    pdf_bytes = _make_pdf_bytes(3)
    create_res = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={
            "shop_code": shop_code,
            "copies": "1",
            "color_mode": "BW",
            "duplex_mode": "SINGLE",
            "paper_size": "A4",
            "page_range": "ALL",
        },
        files={"file": ("handout.pdf", pdf_bytes, "application/pdf")},
    )
    assert create_res.status_code == 201, create_res.text
    job_id = create_res.json()["id"]
    item_id = create_res.json()["items"][0]["id"]

    with db_session_factory() as db:
        item = db.scalar(select(PrintJobItem).where(PrintJobItem.id == uuid.UUID(item_id)))
        assert item is not None
        assert item.storage_path == f"uploads/{item.stored_filename}"
        assert "/" not in item.stored_filename
        assert fake_supabase.exists(item.storage_path) is True

    # 3. Private streaming download through backend after auth checks (customer blocked, owner streamed)
    assert client.get(f"/owner/jobs/{job_id}/file", headers=cust_headers).status_code == 403
    owner_dl = client.get(f"/owner/jobs/{job_id}/file", headers=owner_headers)
    assert owner_dl.status_code == 200
    assert owner_dl.content == pdf_bytes

    # 4. Pair agent, pay + claim job, stream file via agent endpoint
    dev_res = client.post("/owner/devices", headers=owner_headers, json={"name": "Front PC"})
    assert dev_res.status_code == 201
    pair_res = client.post("/agent/pair", json={"pairing_code": dev_res.json()["pairing_code"]})
    assert pair_res.status_code == 200
    agent_headers = {"Authorization": f"Bearer {pair_res.json()['device_token']}"}

    pay_init = client.post(
        f"/customer/jobs/{job_id}/pay",
        headers=cust_headers,
    )
    assert pay_init.status_code == 200, pay_init.text
    pay_confirm = client.post(
        "/customer/payments/demo-confirm",
        headers=cust_headers,
        json={"provider_order_id": pay_init.json()["provider_order_id"]},
    )
    assert pay_confirm.status_code == 200, pay_confirm.text

    acc = client.patch(
        f"/owner/jobs/{job_id}/status",
        headers=owner_headers,
        json={"status": "ACCEPTED"},
    )
    assert acc.status_code == 200

    next_res = client.get("/agent/jobs/next", headers=agent_headers)
    assert next_res.status_code == 200
    assert next_res.json()["job_id"] == job_id

    agent_dl = client.get(f"/agent/jobs/{job_id}/files/{item_id}", headers=agent_headers)
    assert agent_dl.status_code == 200
    assert agent_dl.content == pdf_bytes

    # Finish printing and complete job, then age beyond 1 day retention -> cleanup deletes from Supabase
    assert (
        client.post(f"/agent/jobs/{job_id}/result", headers=agent_headers, json={"status": "PRINTED"}).status_code
        == 200
    )
    assert (
        client.patch(
            f"/owner/jobs/{job_id}/status",
            headers=owner_headers,
            json={"status": "COMPLETED"},
        ).status_code
        == 200
    )

    with db_session_factory() as db:
        job_row = db.scalar(select(PrintJob).where(PrintJob.id == uuid.UUID(job_id)))
        item_row = db.scalar(select(PrintJobItem).where(PrintJobItem.id == uuid.UUID(item_id)))
        assert job_row is not None and item_row is not None
        object_key = item_row.storage_path
        job_row.updated_at = datetime.now(timezone.utc) - timedelta(days=2)
        db.commit()

    with db_session_factory() as db:
        cleaned = cleanup_expired_files(db, storage=fake_supabase)
        assert cleaned == 1

    assert fake_supabase.exists(object_key) is False
    assert client.get(f"/owner/jobs/{job_id}/file", headers=owner_headers).status_code == 410


def test_production_local_storage_warning_config_and_cleanup_lock(
    db_session_factory: sessionmaker[Session],
    caplog: pytest.LogCaptureFixture,
) -> None:
    # 1. Production + STORAGE_BACKEND=supabase missing required env fails fast
    with pytest.raises(ValidationError, match="SUPABASE_URL"):
        Settings(
            _env_file=None,
            app_env="production",
            jwt_secret_key="x" * 32,
            bootstrap_admin_password="StrongAdminPassword123!",
            payments_provider="razorpay",
            storage_backend="supabase",
            supabase_url="",
            supabase_service_role_key="",
        )

    # 2. CLEANUP_ENABLED defaults to True in production and False in development
    dev_cfg = Settings(_env_file=None, app_env="development")
    assert dev_cfg.is_cleanup_enabled is False
    assert dev_cfg.cleanup_interval_minutes == 60
    assert dev_cfg.file_retention_days == 1

    prod_local_cfg = Settings(
        _env_file=None,
        app_env="production",
        jwt_secret_key="x" * 32,
        bootstrap_admin_password="StrongAdminPassword123!",
        payments_provider="razorpay",
        storage_backend="local",
        cleanup_enabled=False,
    )
    assert prod_local_cfg.is_cleanup_enabled is False

    prod_default_cleanup = Settings(
        _env_file=None,
        app_env="production",
        jwt_secret_key="x" * 32,
        bootstrap_admin_password="StrongAdminPassword123!",
        payments_provider="razorpay",
        storage_backend="local",
    )
    assert prod_default_cleanup.is_cleanup_enabled is True

    # 3. APP_ENV=production + STORAGE_BACKEND=local logs clear warning at startup (does not fail)
    caplog.set_level(logging.WARNING)
    prod_app = create_app(prod_local_cfg)
    with TestClient(prod_app) as prod_client:
        assert prod_client.get("/health").status_code == 200
    assert any("STORAGE_BACKEND=local" in rec.message for rec in caplog.records)

    # 4. PostgreSQL advisory lock path skips cleanup if another instance holds lock
    fake_pg_db = MagicMock()
    fake_pg_db.get_bind.return_value = MagicMock(dialect=MagicMock(name="postgresql"))
    fake_pg_db.get_bind.return_value.dialect.name = "postgresql"
    fake_pg_db.scalar.return_value = False  # Lock held by another instance
    fake_ctx = MagicMock()
    fake_ctx.__enter__.return_value = fake_pg_db
    fake_ctx.__exit__.return_value = False
    assert run_cleanup_with_lock(lambda: fake_ctx) is None

    # 5. Cleanup lock succeeds against SQLite session factory
    assert run_cleanup_with_lock(db_session_factory) == 0


def test_background_cleanup_asyncio_loop_runs_and_cancels_cleanly(
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    from app.main import _background_cleanup_loop

    calls: list[int] = []

    def fake_run(session_factory, *, storage=None):
        calls.append(1)
        if len(calls) >= 2:
            raise asyncio.CancelledError()
        return 0

    async def fast_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr("app.main.run_cleanup_with_lock", fake_run)
    monkeypatch.setattr("app.main.asyncio.sleep", fast_sleep)

    settings = Settings(_env_file=None, app_env="development")
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            _background_cleanup_loop(
                interval_seconds=60,
                session_factory=db_session_factory,
                settings=settings,
            )
        )
    assert len(calls) == 2
