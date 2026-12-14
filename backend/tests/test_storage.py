from datetime import datetime, timedelta, timezone
from decimal import Decimal
import io
import logging
from pathlib import Path
import sys
from unittest.mock import MagicMock
import uuid

from fastapi.testclient import TestClient
import httpx
from pydantic import ValidationError
from pypdf import PdfWriter
import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.main import create_app
from app.models.enums import ActorType, DeviceStatus, JobStatus
from app.models.job import PrintJob, PrintJobItem, PrintJobLog
from app.models.shop import QRCode, Shop
from app.models.user import User
from app.scripts.cleanup_files import cleanup_expired_files, main as cleanup_main, run_cleanup_with_lock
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


def _seed_cleanup_shop(db: Session, suffix: str) -> Shop:
    owner = User(
        email=f"cleanup_{suffix}@example.com",
        full_name="Cleanup Owner",
        mobile="9876500000",
        password_hash="hash",
        role="SHOP_OWNER",
        is_active=True,
        email_verified=True,
    )
    db.add(owner)
    db.flush()
    shop = Shop(
        shop_code=f"CLN{suffix.upper()}",
        owner_id=owner.id,
        name="Cleanup Print",
        mobile="9876500000",
        email=owner.email,
        address="1 Test Road",
        is_active=True,
    )
    db.add(shop)
    db.flush()
    return shop


def _seed_job_with_item(
    db: Session,
    shop: Shop,
    *,
    code: str,
    status: JobStatus,
    created_at: datetime,
    updated_at: datetime,
    expires_at: datetime,
) -> tuple[PrintJob, PrintJobItem]:
    job = PrintJob(
        job_code=code,
        shop_id=shop.id,
        status=status,
        total_amount=Decimal("10.00"),
        currency="INR",
        file_deleted=False,
        created_at=created_at,
        updated_at=updated_at,
    )
    db.add(job)
    db.flush()
    item = PrintJobItem(
        print_job_id=job.id,
        shop_id=shop.id,
        original_filename=f"{code}.pdf",
        stored_filename=f"{code}.pdf",
        storage_path=f"uploads/{code}.pdf",
        file_size_bytes=123,
        sha256_hash="0" * 64,
        expires_at=expires_at,
    )
    db.add(item)
    db.flush()
    return job, item


def test_background_cleanup_runs_before_first_sleep_and_survives_error(
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import asyncio
    from app.main import _background_cleanup_loop

    events: list[str] = []

    def fake_run(session_factory, *, storage=None):
        events.append("cleanup")
        if len(events) == 1:
            raise RuntimeError("transient db error")
        return 0

    async def fake_sleep(seconds: float) -> None:
        events.append(f"sleep:{int(seconds)}")
        if len([e for e in events if e.startswith("sleep:")]) >= 2:
            raise asyncio.CancelledError()

    monkeypatch.setattr("app.main.run_cleanup_with_lock", fake_run)
    monkeypatch.setattr("app.main.asyncio.sleep", fake_sleep)

    caplog.set_level(logging.WARNING)
    settings = Settings(_env_file=None, app_env="development")
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            _background_cleanup_loop(
                interval_seconds=60,
                session_factory=db_session_factory,
                settings=settings,
            )
        )

    assert events == ["cleanup", "sleep:60", "cleanup", "sleep:60"]
    assert any("Scheduled file cleanup failed" in rec.message for rec in caplog.records)


def test_cleanup_per_file_error_isolation_logs_warning_and_commits_others(
    db_session_factory: sessionmaker[Session],
    caplog: pytest.LogCaptureFixture,
) -> None:
    now = datetime.now(timezone.utc)
    old_time = now - timedelta(days=3)

    with db_session_factory() as db:
        shop = _seed_cleanup_shop(db, "err1")
        j_fail, i_fail = _seed_job_with_item(
            db,
            shop,
            code="JOB-FAIL1",
            status=JobStatus.COMPLETED,
            created_at=old_time,
            updated_at=old_time,
            expires_at=old_time,
        )
        j_ok, i_ok = _seed_job_with_item(
            db,
            shop,
            code="JOB-OK1",
            status=JobStatus.COMPLETED,
            created_at=old_time,
            updated_at=old_time,
            expires_at=old_time,
        )
        fail_id, ok_id = j_fail.id, j_ok.id
        fail_item_id, ok_item_id = i_fail.id, i_ok.id
        db.commit()

    deleted_paths: list[str] = []

    class PartialFailBackend:
        def save(self, object_key, data, *, content_type="application/octet-stream"):
            return object_key

        def open_stream(self, stored_ref, *, chunk_size=65536):
            return iter(())

        def exists(self, stored_ref):
            return True

        def delete(self, stored_ref: str) -> None:
            if "JOB-FAIL1" in stored_ref:
                raise StorageError("Supabase delete rejected with HTTP 500.")
            deleted_paths.append(stored_ref)

    caplog.set_level(logging.INFO)
    with db_session_factory() as db:
        cleaned = cleanup_expired_files(db, now=now, storage=PartialFailBackend())
        assert cleaned == 1

    assert deleted_paths == ["uploads/JOB-OK1.pdf"]

    with db_session_factory() as db:
        refreshed_fail = db.scalar(select(PrintJob).where(PrintJob.id == fail_id))
        refreshed_fail_item = db.scalar(select(PrintJobItem).where(PrintJobItem.id == fail_item_id))
        refreshed_ok = db.scalar(select(PrintJob).where(PrintJob.id == ok_id))
        refreshed_ok_item = db.scalar(select(PrintJobItem).where(PrintJobItem.id == ok_item_id))
        assert refreshed_fail is not None and refreshed_fail.file_deleted is False
        assert refreshed_fail_item is not None and refreshed_fail_item.file_deleted_at is None
        assert refreshed_ok is not None and refreshed_ok.file_deleted is True
        assert refreshed_ok_item is not None and refreshed_ok_item.file_deleted_at is not None

    warning_msgs = [rec.getMessage() for rec in caplog.records if rec.levelno == logging.WARNING]
    assert any(
        "JOB-FAIL1" in msg and "JOB-FAIL1.pdf" in msg and "StorageError" in msg
        for msg in warning_msgs
    )
    info_msgs = [rec.getMessage() for rec in caplog.records if rec.levelno == logging.INFO]
    assert any(
        "jobs_examined=2" in msg
        and "files_deleted=1" in msg
        and "files_failed=1" in msg
        and "duration=" in msg
        for msg in info_msgs
    )


def test_cleanup_dry_run_makes_no_deletes_and_no_db_commits(
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    now = datetime.now(timezone.utc)
    old_time = now - timedelta(days=3)

    with db_session_factory() as db:
        shop = _seed_cleanup_shop(db, "dry1")
        j_pending, i_pending = _seed_job_with_item(
            db,
            shop,
            code="JOB-DRY-P",
            status=JobStatus.PENDING,
            created_at=old_time,
            updated_at=old_time,
            expires_at=old_time,
        )
        j_done, i_done = _seed_job_with_item(
            db,
            shop,
            code="JOB-DRY-C",
            status=JobStatus.COMPLETED,
            created_at=old_time,
            updated_at=old_time,
            expires_at=old_time,
        )
        p_id, d_id = j_pending.id, j_done.id
        pi_id, di_id = i_pending.id, i_done.id
        db.commit()

    delete_calls: list[str] = []

    class SpyStorageBackend:
        def save(self, object_key, data, *, content_type="application/octet-stream"):
            return object_key

        def open_stream(self, stored_ref, *, chunk_size=65536):
            return iter(())

        def exists(self, stored_ref):
            return True

        def delete(self, stored_ref: str) -> None:
            delete_calls.append(stored_ref)

    with db_session_factory() as db:
        count = cleanup_expired_files(db, now=now, storage=SpyStorageBackend(), dry_run=True)
        assert count == 2

    assert delete_calls == []
    assert run_cleanup_with_lock(db_session_factory, now=now, storage=SpyStorageBackend(), dry_run=True) == 2
    assert delete_calls == []

    # Verify DB state was never mutated or committed
    with db_session_factory() as db:
        rp = db.scalar(select(PrintJob).where(PrintJob.id == p_id))
        rpi = db.scalar(select(PrintJobItem).where(PrintJobItem.id == pi_id))
        rd = db.scalar(select(PrintJob).where(PrintJob.id == d_id))
        rdi = db.scalar(select(PrintJobItem).where(PrintJobItem.id == di_id))
        assert rp is not None and rp.status == JobStatus.PENDING and rp.file_deleted is False
        assert rpi is not None and rpi.file_deleted_at is None
        assert rd is not None and rd.status == JobStatus.COMPLETED and rd.file_deleted is False
        assert rdi is not None and rdi.file_deleted_at is None

    # Verify CLI --dry-run prints expected summary
    monkeypatch.setattr(sys, "argv", ["cleanup_files.py", "--dry-run"])
    monkeypatch.setattr("app.scripts.cleanup_files.get_storage_backend", lambda *_args, **_kw: SpyStorageBackend())
    assert cleanup_main() == 0
    captured = capsys.readouterr().out
    assert "Dry run: would clean up 2 job(s)" in captured
    assert delete_calls == []


def test_cleanup_avoids_n_plus_1_item_queries_and_skips_fresh_pending_in_sql(
    db_session_factory: sessionmaker[Session],
) -> None:
    now = datetime.now(timezone.utc)
    old_time = now - timedelta(days=3)
    fresh_time = now - timedelta(minutes=10)

    class NoopStorage:
        def save(self, object_key, data, *, content_type="application/octet-stream"):
            return object_key

        def open_stream(self, stored_ref, *, chunk_size=65536):
            return iter(())

        def exists(self, stored_ref):
            return True

        def delete(self, stored_ref: str) -> None:
            return None

    with db_session_factory() as db:
        shop = _seed_cleanup_shop(db, "n1q")
        for idx in range(2):
            _seed_job_with_item(
                db,
                shop,
                code=f"JOB-BATCH1-{idx}",
                status=JobStatus.COMPLETED,
                created_at=old_time,
                updated_at=old_time,
                expires_at=old_time,
            )
        # Fresh PENDING job should be filtered out in SQL (not loaded at all)
        fresh_job, _ = _seed_job_with_item(
            db,
            shop,
            code="JOB-FRESH-P",
            status=JobStatus.PENDING,
            created_at=fresh_time,
            updated_at=fresh_time,
            expires_at=now + timedelta(hours=23),
        )
        fresh_id = fresh_job.id
        db.commit()

    def _run_and_count_queries() -> tuple[int, int, int]:
        select_statements: list[str] = []
        engine = db_session_factory.kw["bind"]

        def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
            if statement.lstrip().upper().startswith("SELECT"):
                select_statements.append(statement)

        event.listen(engine, "before_cursor_execute", _before_cursor_execute)
        try:
            with db_session_factory() as db:
                cleaned = cleanup_expired_files(db, now=now, storage=NoopStorage())
        finally:
            event.remove(engine, "before_cursor_execute", _before_cursor_execute)

        item_queries = sum(
            1 for sql in select_statements if sql.lstrip().startswith("SELECT print_job_items.")
        )
        return cleaned, len(select_statements), item_queries

    cleaned_2, total_selects_2, item_queries_2 = _run_and_count_queries()
    assert cleaned_2 == 2
    assert item_queries_2 == 1
    assert total_selects_2 == 2

    # Add 10 more cleanable jobs -> item query count and total SELECT count must remain constant
    with db_session_factory() as db:
        shop = db.scalar(select(Shop).where(Shop.shop_code == "CLNN1Q"))
        assert shop is not None
        for idx in range(10):
            _seed_job_with_item(
                db,
                shop,
                code=f"JOB-BATCH2-{idx}",
                status=JobStatus.COMPLETED,
                created_at=old_time,
                updated_at=old_time,
                expires_at=old_time,
            )
        db.commit()

    cleaned_10, total_selects_10, item_queries_10 = _run_and_count_queries()
    assert cleaned_10 == 10
    assert item_queries_10 == 1
    assert total_selects_10 == 2

    # Fresh PENDING job must remain untouched
    with db_session_factory() as db:
        still_fresh = db.scalar(select(PrintJob).where(PrintJob.id == fresh_id))
        assert still_fresh is not None
        assert still_fresh.status == JobStatus.PENDING
        assert still_fresh.file_deleted is False


def test_cleanup_permanent_failure_reaches_cap_logs_error_and_stops_retrying(
    db_session_factory: sessionmaker[Session],
    caplog: pytest.LogCaptureFixture,
) -> None:
    from app.scripts.cleanup_files import MAX_FILE_DELETE_ATTEMPTS

    now = datetime.now(timezone.utc)
    old_time = now - timedelta(days=3)

    with db_session_factory() as db:
        shop = _seed_cleanup_shop(db, "cap1")
        job, item = _seed_job_with_item(
            db,
            shop,
            code="JOB-CAP1",
            status=JobStatus.COMPLETED,
            created_at=old_time,
            updated_at=old_time,
            expires_at=old_time,
        )
        job_id = job.id
        item_id = item.id
        db.commit()

    delete_calls: list[str] = []

    class AlwaysFailBackend:
        def save(self, object_key, data, *, content_type="application/octet-stream"):
            return object_key

        def open_stream(self, stored_ref, *, chunk_size=65536):
            return iter(())

        def exists(self, stored_ref):
            return True

        def delete(self, stored_ref: str) -> None:
            delete_calls.append(stored_ref)
            raise StorageError("persistent storage outage")

    caplog.set_level(logging.INFO)
    for attempt in range(1, MAX_FILE_DELETE_ATTEMPTS + 1):
        with db_session_factory() as db:
            cleaned = cleanup_expired_files(db, now=now, storage=AlwaysFailBackend())
            assert cleaned == 0

        with db_session_factory() as db:
            refreshed = db.scalar(select(PrintJob).where(PrintJob.id == job_id))
            refreshed_item = db.scalar(select(PrintJobItem).where(PrintJobItem.id == item_id))
            logs = db.scalars(select(PrintJobLog).where(PrintJobLog.print_job_id == job_id)).all()
            assert refreshed is not None
            assert refreshed.file_deleted is False
            assert refreshed.file_delete_attempts == attempt
            assert refreshed_item is not None and refreshed_item.file_deleted_at is None
            if attempt < MAX_FILE_DELETE_ATTEMPTS:
                assert len(logs) == 0
            else:
                assert len(logs) == 1
                assert logs[0].actor_type == ActorType.SYSTEM
                assert logs[0].previous_status == JobStatus.COMPLETED.value
                assert logs[0].new_status == JobStatus.COMPLETED.value
                assert "JOB-CAP1" in logs[0].message
                assert "JOB-CAP1.pdf" in logs[0].message
                assert "StorageError" in logs[0].message
                assert str(MAX_FILE_DELETE_ATTEMPTS) in logs[0].message

    error_msgs = [rec.getMessage() for rec in caplog.records if rec.levelno == logging.ERROR]
    assert len(error_msgs) == 1
    assert "JOB-CAP1" in error_msgs[0]
    assert "JOB-CAP1.pdf" in error_msgs[0]
    assert "StorageError" in error_msgs[0]
    assert any("jobs_failed=1" in rec.getMessage() for rec in caplog.records)

    # Next run skips the capped job completely in SQL
    calls_before_skip = len(delete_calls)
    caplog.clear()
    with db_session_factory() as db:
        assert cleanup_expired_files(db, now=now, storage=AlwaysFailBackend()) == 0
    assert len(delete_calls) == calls_before_skip
    assert any("jobs_examined=0" in rec.getMessage() for rec in caplog.records)


def test_cleanup_naive_now_matches_aware_now_in_sql(
    db_session_factory: sessionmaker[Session],
) -> None:
    aware_now = datetime(2026, 12, 13, 18, 0, 0, tzinfo=timezone.utc)
    naive_now = aware_now.replace(tzinfo=None)
    stale_created = aware_now - timedelta(hours=25)
    fresh_created = aware_now - timedelta(hours=23)

    with db_session_factory() as db:
        shop = _seed_cleanup_shop(db, "tz1")
        j_stale, _ = _seed_job_with_item(
            db,
            shop,
            code="JOB-TZ-STALE",
            status=JobStatus.PENDING,
            created_at=stale_created,
            updated_at=stale_created,
            expires_at=stale_created,
        )
        j_fresh, _ = _seed_job_with_item(
            db,
            shop,
            code="JOB-TZ-FRESH",
            status=JobStatus.PENDING,
            created_at=fresh_created,
            updated_at=fresh_created,
            expires_at=fresh_created + timedelta(hours=24),
        )
        stale_id, fresh_id = j_stale.id, j_fresh.id
        db.commit()

    class NoopStorage:
        def save(self, object_key, data, *, content_type="application/octet-stream"):
            return object_key

        def open_stream(self, stored_ref, *, chunk_size=65536):
            return iter(())

        def exists(self, stored_ref):
            return True

        def delete(self, stored_ref: str) -> None:
            return None

    with db_session_factory() as db:
        dry_aware = cleanup_expired_files(db, now=aware_now, storage=NoopStorage(), dry_run=True)
    with db_session_factory() as db:
        dry_naive = cleanup_expired_files(db, now=naive_now, storage=NoopStorage(), dry_run=True)
    assert dry_naive == dry_aware == 1

    with db_session_factory() as db:
        assert cleanup_expired_files(db, now=naive_now, storage=NoopStorage()) == 1

    with db_session_factory() as db:
        r_stale = db.scalar(select(PrintJob).where(PrintJob.id == stale_id))
        r_fresh = db.scalar(select(PrintJob).where(PrintJob.id == fresh_id))
        assert r_stale is not None and r_stale.status == JobStatus.EXPIRED and r_stale.file_deleted is True
        assert r_fresh is not None and r_fresh.status == JobStatus.PENDING and r_fresh.file_deleted is False


def test_cleanup_limit_caps_jobs_per_run_and_dry_run_counts_match_without_recounting(
    db_session_factory: sessionmaker[Session],
    caplog: pytest.LogCaptureFixture,
) -> None:
    now = datetime.now(timezone.utc)
    old_time = now - timedelta(days=3)

    with db_session_factory() as db:
        shop = _seed_cleanup_shop(db, "lim1")
        for idx in range(4):
            ts = old_time + timedelta(minutes=idx)
            _seed_job_with_item(
                db,
                shop,
                code=f"JOB-LIM-{idx}",
                status=JobStatus.COMPLETED,
                created_at=ts,
                updated_at=ts,
                expires_at=ts,
            )
        # Job with 2 items where item 1 was already deleted previously -> only item 2 should be counted
        j_multi, i_multi_1 = _seed_job_with_item(
            db,
            shop,
            code="JOB-MULTI-1",
            status=JobStatus.COMPLETED,
            created_at=old_time + timedelta(minutes=10),
            updated_at=old_time + timedelta(minutes=10),
            expires_at=old_time + timedelta(minutes=10),
        )
        i_multi_1.file_deleted_at = old_time + timedelta(hours=1)
        db.add(
            PrintJobItem(
                print_job_id=j_multi.id,
                shop_id=shop.id,
                original_filename="JOB-MULTI-2.pdf",
                stored_filename="JOB-MULTI-2.pdf",
                storage_path="uploads/JOB-MULTI-2.pdf",
                file_size_bytes=123,
                sha256_hash="1" * 64,
                expires_at=old_time + timedelta(minutes=10),
            )
        )
        db.commit()

    class NoopStorage:
        def save(self, object_key, data, *, content_type="application/octet-stream"):
            return object_key

        def open_stream(self, stored_ref, *, chunk_size=65536):
            return iter(())

        def exists(self, stored_ref):
            return True

        def delete(self, stored_ref: str) -> None:
            return None

    caplog.set_level(logging.INFO)

    # Dry-run across all 5 jobs: should report 5 jobs and 5 un-deleted files (not 6)
    with db_session_factory() as db:
        dry_count = cleanup_expired_files(db, now=now, storage=NoopStorage(), dry_run=True)
        assert dry_count == 5
    assert any(
        "(dry-run)" in rec.getMessage() and "jobs_cleaned=5" in rec.getMessage() and "files_deleted=5" in rec.getMessage()
        for rec in caplog.records
    )

    # Batch limit=2 processes oldest 2 first, then next 2, then last 1 (total 5)
    caplog.clear()
    with db_session_factory() as db:
        assert cleanup_expired_files(db, now=now, storage=NoopStorage(), limit=2) == 2
    with db_session_factory() as db:
        assert cleanup_expired_files(db, now=now, storage=NoopStorage(), limit=2) == 2
    with db_session_factory() as db:
        assert cleanup_expired_files(db, now=now, storage=NoopStorage(), limit=2) == 1

    real_summaries = [rec.getMessage() for rec in caplog.records if "Cleanup summary:" in rec.getMessage()]
    assert len(real_summaries) == 3
    assert "files_deleted=1" in real_summaries[2]

    # Re-run does not re-count any previously cleaned jobs or items
    caplog.clear()
    with db_session_factory() as db:
        assert cleanup_expired_files(db, now=now, storage=NoopStorage()) == 0
    assert any(
        "jobs_cleaned=0" in rec.getMessage() and "files_deleted=0" in rec.getMessage()
        for rec in caplog.records
    )


def test_cleanup_window_not_starved_by_500_plus_uncleanable_jobs(
    db_session_factory: sessionmaker[Session],
    caplog: pytest.LogCaptureFixture,
) -> None:
    now = datetime.now(timezone.utc)
    older_time = now - timedelta(days=3)
    fresh_time = now - timedelta(minutes=30)
    future_expiry = now + timedelta(hours=20)
    cleanable_time = now - timedelta(days=2)

    with db_session_factory() as db:
        shop = _seed_cleanup_shop(db, "starv1")
        # 520 older uncleanable jobs in front of the cleanable job:
        # 200 ACCEPTED (active-protected), 200 fresh COMPLETED (within retention), 120 zero-item COMPLETED
        for idx in range(200):
            ts = older_time + timedelta(seconds=idx)
            _seed_job_with_item(
                db,
                shop,
                code=f"JOB-ACT-{idx}",
                status=JobStatus.ACCEPTED,
                created_at=ts,
                updated_at=ts,
                expires_at=ts,
            )
            _seed_job_with_item(
                db,
                shop,
                code=f"JOB-FTERM-{idx}",
                status=JobStatus.COMPLETED,
                created_at=ts,
                updated_at=fresh_time,
                expires_at=future_expiry,
            )
        for idx in range(120):
            ts = older_time + timedelta(seconds=idx)
            db.add(
                PrintJob(
                    job_code=f"JOB-NOITEM-{idx}",
                    shop_id=shop.id,
                    status=JobStatus.COMPLETED,
                    total_amount=Decimal("10.00"),
                    currency="INR",
                    file_deleted=False,
                    created_at=ts,
                    updated_at=ts,
                )
            )
        # Cleanable job created AFTER the 520 uncleanable rows
        j_target, _ = _seed_job_with_item(
            db,
            shop,
            code="JOB-TARGET-CLEAN",
            status=JobStatus.COMPLETED,
            created_at=cleanable_time,
            updated_at=cleanable_time,
            expires_at=cleanable_time,
        )
        target_id = j_target.id
        db.commit()

    deleted_paths: list[str] = []

    class SpyNoopStorage:
        def save(self, object_key, data, *, content_type="application/octet-stream"):
            return object_key

        def open_stream(self, stored_ref, *, chunk_size=65536):
            return iter(())

        def exists(self, stored_ref):
            return True

        def delete(self, stored_ref: str) -> None:
            deleted_paths.append(stored_ref)

    select_statements: list[str] = []
    engine = db_session_factory.kw["bind"]

    def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            select_statements.append(statement)

    caplog.set_level(logging.INFO)
    event.listen(engine, "before_cursor_execute", _before_cursor_execute)
    try:
        with db_session_factory() as db:
            cleaned = cleanup_expired_files(db, now=now, storage=SpyNoopStorage())
            assert cleaned == 1
    finally:
        event.remove(engine, "before_cursor_execute", _before_cursor_execute)

    assert deleted_paths == ["uploads/JOB-TARGET-CLEAN.pdf"]
    assert len(select_statements) == 2
    assert (
        sum(1 for sql in select_statements if sql.lstrip().startswith("SELECT print_job_items."))
        == 1
    )
    assert any(
        "jobs_examined=1" in rec.getMessage() and "zero_item_jobs=excluded_in_sql" in rec.getMessage()
        for rec in caplog.records
    )

    with db_session_factory() as db:
        refreshed = db.scalar(select(PrintJob).where(PrintJob.id == target_id))
        assert refreshed is not None and refreshed.file_deleted is True


def test_cleanup_multi_file_failure_counts_one_attempt_per_run_and_lists_all_failed_files(
    db_session_factory: sessionmaker[Session],
) -> None:
    from app.scripts.cleanup_files import MAX_FILE_DELETE_ATTEMPTS

    now = datetime.now(timezone.utc)
    old_time = now - timedelta(days=3)

    with db_session_factory() as db:
        shop = _seed_cleanup_shop(db, "mfail1")
        job = PrintJob(
            job_code="JOB-MFAIL",
            shop_id=shop.id,
            status=JobStatus.COMPLETED,
            total_amount=Decimal("30.00"),
            currency="INR",
            file_deleted=False,
            created_at=old_time,
            updated_at=old_time,
        )
        db.add(job)
        db.flush()
        for fname in ("fail-a.pdf", "fail-b.pdf", "fail-c.pdf"):
            db.add(
                PrintJobItem(
                    print_job_id=job.id,
                    shop_id=shop.id,
                    original_filename=fname,
                    stored_filename=fname,
                    storage_path=f"uploads/{fname}",
                    file_size_bytes=123,
                    sha256_hash="2" * 64,
                    expires_at=old_time,
                )
            )
        job_id = job.id
        db.commit()

    delete_calls: list[str] = []

    class AlwaysFailStorage:
        def save(self, object_key, data, *, content_type="application/octet-stream"):
            return object_key

        def open_stream(self, stored_ref, *, chunk_size=65536):
            return iter(())

        def exists(self, stored_ref):
            return True

        def delete(self, stored_ref: str) -> None:
            delete_calls.append(stored_ref)
            if stored_ref.endswith("fail-b.pdf"):
                raise RuntimeError("transient error on b")
            raise StorageError("persistent storage failure")

    # Runs 1..4 increment by 1 each run (not by 3!)
    for run in range(1, MAX_FILE_DELETE_ATTEMPTS):
        with db_session_factory() as db:
            assert cleanup_expired_files(db, now=now, storage=AlwaysFailStorage()) == 0
        with db_session_factory() as db:
            refreshed = db.scalar(select(PrintJob).where(PrintJob.id == job_id))
            logs = db.scalars(select(PrintJobLog).where(PrintJobLog.print_job_id == job_id)).all()
            assert refreshed is not None
            assert refreshed.file_delete_attempts == run
            assert refreshed.file_deleted is False
            assert len(logs) == 0

    # Run 5 hits the cap and writes one cap log listing all three failing files and error classes
    with db_session_factory() as db:
        assert cleanup_expired_files(db, now=now, storage=AlwaysFailStorage()) == 0

    with db_session_factory() as db:
        refreshed = db.scalar(select(PrintJob).where(PrintJob.id == job_id))
        logs = db.scalars(select(PrintJobLog).where(PrintJobLog.print_job_id == job_id)).all()
        assert refreshed is not None
        assert refreshed.file_delete_attempts == MAX_FILE_DELETE_ATTEMPTS
        assert refreshed.file_deleted is False
        assert len(logs) == 1
        msg = logs[0].message
        assert "fail-a.pdf (StorageError)" in msg
        assert "fail-b.pdf (RuntimeError)" in msg
        assert "fail-c.pdf (StorageError)" in msg

    # Run 6 skips the retired job
    calls_before = len(delete_calls)
    with db_session_factory() as db:
        assert cleanup_expired_files(db, now=now, storage=AlwaysFailStorage()) == 0
    assert len(delete_calls) == calls_before


def test_cleanup_pending_job_hitting_cap_logs_original_pending_status(
    db_session_factory: sessionmaker[Session],
) -> None:
    from app.scripts.cleanup_files import MAX_FILE_DELETE_ATTEMPTS

    now = datetime.now(timezone.utc)
    stale_time = now - timedelta(hours=30)

    with db_session_factory() as db:
        shop = _seed_cleanup_shop(db, "pendcap")
        job, _ = _seed_job_with_item(
            db,
            shop,
            code="JOB-PEND-CAP",
            status=JobStatus.PENDING,
            created_at=stale_time,
            updated_at=stale_time,
            expires_at=stale_time,
        )
        job.file_delete_attempts = MAX_FILE_DELETE_ATTEMPTS - 1
        job_id = job.id
        db.commit()

    class AlwaysFailStorage:
        def save(self, object_key, data, *, content_type="application/octet-stream"):
            return object_key

        def open_stream(self, stored_ref, *, chunk_size=65536):
            return iter(())

        def exists(self, stored_ref):
            return True

        def delete(self, stored_ref: str) -> None:
            raise StorageError("delete failed on pending job")

    with db_session_factory() as db:
        assert cleanup_expired_files(db, now=now, storage=AlwaysFailStorage()) == 0

    with db_session_factory() as db:
        refreshed = db.scalar(select(PrintJob).where(PrintJob.id == job_id))
        logs = db.scalars(
            select(PrintJobLog)
            .where(PrintJobLog.print_job_id == job_id)
            .order_by(PrintJobLog.created_at.asc())
        ).all()
        assert refreshed is not None
        assert refreshed.status == JobStatus.EXPIRED
        assert refreshed.file_delete_attempts == MAX_FILE_DELETE_ATTEMPTS
        assert refreshed.file_deleted is False
        assert len(logs) == 2
        cap_log = [log for log in logs if "Permanent file deletion failure" in log.message][0]
        assert cap_log.previous_status == JobStatus.PENDING.value
        assert cap_log.new_status == JobStatus.EXPIRED.value
