from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import io
import uuid

from fastapi.testclient import TestClient
from pypdf import PdfWriter
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.models.device import Device
from app.models.enums import ColorMode, DuplexMode, JobStatus, PaperSize, SubscriptionStatus
from app.models.job import PrintJob, PrintJobItem
from app.models.shop import Subscription


def _make_pdf_bytes(num_pages: int = 2) -> bytes:
    writer = PdfWriter()
    for _ in range(num_pages):
        writer.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _register_shop(client: TestClient, *, idx: int) -> dict:
    res = client.post(
        "/auth/register-shop",
        json={
            "shop_name": f"Agent Shop {idx}",
            "owner_name": f"Agent Owner {idx}",
            "mobile": f"987658800{idx}",
            "email": f"agentowner{idx}@example.com",
            "address": f"{idx}0 Agent Street, Pune",
            "password": "OwnerPassword123!",
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def _register_customer(client: TestClient, *, idx: int) -> dict:
    res = client.post(
        "/auth/register",
        json={
            "full_name": f"Agent Customer {idx}",
            "email": f"agentcust{idx}@example.com",
            "mobile": f"980008800{idx}",
            "password": "CustomerPassword123!",
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def _create_paid_job(
    client: TestClient,
    *,
    shop_code: str,
    cust_headers: dict[str, str],
    owner_headers: dict[str, str],
    accept: bool = True,
    pdf_bytes: bytes | None = None,
) -> dict:
    raw_pdf = pdf_bytes if pdf_bytes is not None else _make_pdf_bytes(2)
    job = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop_code, "copies": "2", "color_mode": "BW", "page_range": "1-2"},
        files={"file": ("job.pdf", raw_pdf, "application/pdf")},
    )
    assert job.status_code == 201, job.text
    job_data = job.json()

    pay = client.post(f"/customer/jobs/{job_data['id']}/pay", headers=cust_headers)
    assert pay.status_code == 200, pay.text
    confirm = client.post(
        "/customer/payments/demo-confirm",
        headers=cust_headers,
        json={"provider_order_id": pay.json()["provider_order_id"]},
    )
    assert confirm.status_code == 200, confirm.text

    if accept:
        acc = client.patch(
            f"/owner/jobs/{job_data['id']}/status",
            headers=owner_headers,
            json={"status": "ACCEPTED"},
        )
        assert acc.status_code == 200, acc.text
        return acc.json()
    return client.get(f"/customer/jobs/{job_data['id']}", headers=cust_headers).json()


def _pair_device(client: TestClient, *, owner_headers: dict[str, str], name: str = "Front Counter PC") -> tuple[str, str]:
    create_res = client.post("/owner/devices", headers=owner_headers, json={"name": name})
    assert create_res.status_code == 201, create_res.text
    created = create_res.json()
    pair_res = client.post("/agent/pair", json={"pairing_code": created["pairing_code"]})
    assert pair_res.status_code == 200, pair_res.text
    return created["id"], pair_res.json()["device_token"]


def test_device_pairing_single_use_expiry_hashed_token_list_revoke_and_rate_limit(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop = _register_shop(client, idx=1)
    other_shop = _register_shop(client, idx=2)
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}
    other_headers = {"Authorization": f"Bearer {other_shop['access_token']}"}

    # Staff cannot create or revoke devices (403)
    staff_res = client.post(
        "/owner/staff",
        headers=owner_headers,
        json={
            "full_name": "Device Staff",
            "email": "devstaff1@example.com",
            "mobile": "9111118801",
            "password": "StaffPassword123!",
        },
    )
    assert staff_res.status_code == 201
    staff_token = client.post(
        "/auth/login",
        json={"email": "devstaff1@example.com", "password": "StaffPassword123!"},
    ).json()["access_token"]
    staff_headers = {"Authorization": f"Bearer {staff_token}"}
    assert client.post("/owner/devices", headers=staff_headers, json={"name": "Nope"}).status_code == 403

    # Owner creates a device -> receives pairing_code once
    created = client.post("/owner/devices", headers=owner_headers, json={"name": "Printer PC 1"})
    assert created.status_code == 201, created.text
    dev_data = created.json()
    pairing_code = dev_data["pairing_code"]
    assert pairing_code
    device_id = dev_data["id"]

    # Token and pairing_code are never stored in plaintext in DB
    with db_session_factory() as db:
        dev = db.scalar(select(Device).where(Device.id == uuid.UUID(device_id)))
        assert dev is not None
        assert dev.pairing_code_hash is not None
        assert dev.pairing_code_hash != pairing_code
        assert dev.token_hash is None

    # Pair succeeds once and returns device_token ONCE
    pair_res = client.post("/agent/pair", json={"pairing_code": pairing_code})
    assert pair_res.status_code == 200, pair_res.text
    raw_token = pair_res.json()["device_token"]
    assert len(raw_token) >= 24

    with db_session_factory() as db:
        dev = db.scalar(select(Device).where(Device.id == uuid.UUID(device_id)))
        assert dev is not None
        assert dev.token_hash is not None
        assert dev.token_hash != raw_token
        assert dev.pairing_code_hash is None

    # Pairing code is single-use
    reuse_res = client.post("/agent/pair", json={"pairing_code": pairing_code})
    assert reuse_res.status_code in (400, 401)

    # Expired pairing code is rejected
    created_exp = client.post("/owner/devices", headers=owner_headers, json={"name": "Expired PC"})
    assert created_exp.status_code == 201
    exp_id = created_exp.json()["id"]
    exp_code = created_exp.json()["pairing_code"]
    with db_session_factory() as db:
        exp_dev = db.scalar(select(Device).where(Device.id == uuid.UUID(exp_id)))
        assert exp_dev is not None
        exp_dev.pairing_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    assert client.post("/agent/pair", json={"pairing_code": exp_code}).status_code in (400, 401)

    # Owner lists devices (never exposes token or hashes); other shop gets 404 on revoke
    listed = client.get("/owner/devices", headers=owner_headers)
    assert listed.status_code == 200
    assert len(listed.json()) == 2
    assert "token" not in str(listed.json()).lower() or "token_hash" not in str(listed.json()).lower()
    for row in listed.json():
        assert "token_hash" not in row
        assert "device_token" not in row
        assert "pairing_code" not in row

    assert client.patch(f"/owner/devices/{device_id}/revoke", headers=other_headers).status_code == 404
    assert client.patch(f"/owner/devices/{device_id}/revoke", headers=staff_headers).status_code == 403

    # Heartbeat works before revoke, blocked immediately after revoke
    dev_headers = {"Authorization": f"Bearer {raw_token}"}
    hb_ok = client.post(
        "/agent/heartbeat",
        headers=dev_headers,
        json={"printers": ["HP LaserJet 1020"], "selected_printer": "HP LaserJet 1020"},
    )
    assert hb_ok.status_code == 200

    assert client.patch(f"/owner/devices/{device_id}/revoke", headers=owner_headers).status_code == 200
    assert client.post("/agent/heartbeat", headers=dev_headers, json={"printers": []}).status_code in (401, 403)
    assert client.get("/agent/jobs/next", headers=dev_headers).status_code in (401, 403)

    # Hard rate limit on POST /agent/pair (5/minute)
    pair_statuses = [client.post("/agent/pair", json={"pairing_code": "invalid-code"}).status_code for _ in range(8)]
    assert 429 in pair_statuses


def test_agent_auth_blocks_inactive_shop_or_expired_trial_and_isolates_shops(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop_a = _register_shop(client, idx=3)
    shop_b = _register_shop(client, idx=4)
    owner_a = {"Authorization": f"Bearer {shop_a['access_token']}"}
    owner_b = {"Authorization": f"Bearer {shop_b['access_token']}"}

    cust = _register_customer(client, idx=1)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}

    _, token_a = _pair_device(client, owner_headers=owner_a, name="Shop A Device")
    _, token_b = _pair_device(client, owner_headers=owner_b, name="Shop B Device")
    headers_dev_a = {"Authorization": f"Bearer {token_a}"}
    headers_dev_b = {"Authorization": f"Bearer {token_b}"}

    # Unpaid job & paid-but-unaccepted job in Shop A must NEVER be returned by jobs/next
    unpaid_res = client.post(
        "/customer/jobs",
        headers=cust_headers,
        data={"shop_code": shop_a["shop_code"], "copies": "1", "color_mode": "BW"},
        files={"file": ("unpaid.pdf", _make_pdf_bytes(1), "application/pdf")},
    ).json()
    paid_unaccepted = _create_paid_job(
        client, shop_code=shop_a["shop_code"], cust_headers=cust_headers, owner_headers=owner_a, accept=False
    )

    assert client.get("/agent/jobs/next", headers=headers_dev_a).json() is None
    # Unclaimed job file blocked even for same-shop device
    assert client.get(f"/agent/jobs/{paid_unaccepted['id']}/file", headers=headers_dev_a).status_code in (403, 409)
    assert client.get(f"/agent/jobs/{unpaid_res['id']}/file", headers=headers_dev_a).status_code in (403, 409)

    # Now accept the paid job in Shop A
    assert (
        client.patch(
            f"/owner/jobs/{paid_unaccepted['id']}/status",
            headers=owner_a,
            json={"status": "ACCEPTED"},
        ).status_code
        == 200
    )

    # Shop B device cannot see or download Shop A's job
    assert client.get("/agent/jobs/next", headers=headers_dev_b).json() is None
    assert client.get(f"/agent/jobs/{paid_unaccepted['id']}/file", headers=headers_dev_b).status_code == 404

    # Expired trial blocks Shop A's device (even if client tries sending fake shop headers)
    with db_session_factory() as db:
        sub = db.scalar(select(Subscription).where(Subscription.shop_id == uuid.UUID(shop_a["shop_id"])))
        assert sub is not None
        sub.ends_at = datetime.now(timezone.utc) - timedelta(hours=1)
        sub.status = SubscriptionStatus.PAST_DUE
        db.commit()

    assert client.get("/agent/jobs/next", headers={**headers_dev_a, "X-Shop-Id": shop_b["shop_id"]}).status_code in (
        401,
        403,
    )


def test_two_devices_claim_race_file_stream_and_idempotent_printed_result(
    client: TestClient,
) -> None:
    shop = _register_shop(client, idx=5)
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}
    cust = _register_customer(client, idx=2)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}

    pdf_bytes = _make_pdf_bytes(2)
    job = _create_paid_job(
        client,
        shop_code=shop["shop_code"],
        cust_headers=cust_headers,
        owner_headers=owner_headers,
        accept=True,
        pdf_bytes=pdf_bytes,
    )

    dev1_id, token1 = _pair_device(client, owner_headers=owner_headers, name="Device 1")
    dev2_id, token2 = _pair_device(client, owner_headers=owner_headers, name="Device 2")
    h1 = {"Authorization": f"Bearer {token1}"}
    h2 = {"Authorization": f"Bearer {token2}"}

    # Concurrent claim race between Device 1 and Device 2: ONLY ONE wins
    with ThreadPoolExecutor(max_workers=2) as pool:
        fut1 = pool.submit(client.get, "/agent/jobs/next", headers=h1)
        fut2 = pool.submit(client.get, "/agent/jobs/next", headers=h2)
        res1, res2 = fut1.result(), fut2.result()

    assert res1.status_code == 200 and res2.status_code == 200
    payloads = [res1.json(), res2.json()]
    winners = [p for p in payloads if p is not None]
    assert len(winners) == 1
    claimed = winners[0]
    assert claimed["job_id"] == job["id"]
    assert claimed["copies"] == 2
    assert claimed["color_mode"] == "BW"
    assert claimed["page_range"] == "1-2"

    winner_headers = h1 if res1.json() is not None else h2
    loser_headers = h2 if res1.json() is not None else h1

    # Loser device cannot download file claimed by winner; winner can stream it
    assert client.get(f"/agent/jobs/{job['id']}/file", headers=loser_headers).status_code in (403, 409)
    dl = client.get(f"/agent/jobs/{job['id']}/file", headers=winner_headers)
    assert dl.status_code == 200
    assert dl.content == pdf_bytes

    # Result PRINTED transitions job to READY and is idempotent
    p1 = client.post(f"/agent/jobs/{job['id']}/result", headers=winner_headers, json={"status": "PRINTED"})
    p2 = client.post(f"/agent/jobs/{job['id']}/result", headers=winner_headers, json={"status": "PRINTED"})
    assert p1.status_code == 200
    assert p2.status_code == 200
    assert p2.json()["status"] == JobStatus.READY.value


def test_claim_timeout_reset_and_retry_limit_to_failed_with_owner_reason(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop = _register_shop(client, idx=6)
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}
    cust = _register_customer(client, idx=3)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}

    job = _create_paid_job(
        client, shop_code=shop["shop_code"], cust_headers=cust_headers, owner_headers=owner_headers, accept=True
    )
    _, token1 = _pair_device(client, owner_headers=owner_headers, name="Printer A")
    _, token2 = _pair_device(client, owner_headers=owner_headers, name="Printer B")
    h1 = {"Authorization": f"Bearer {token1}"}
    h2 = {"Authorization": f"Bearer {token2}"}

    # Device 1 claims job -> PRINTING
    c1 = client.get("/agent/jobs/next", headers=h1)
    assert c1.status_code == 200 and c1.json()["job_id"] == job["id"]

    # Simulate stale lock past CLAIM_TIMEOUT_MINUTES -> lazily reset to ACCEPTED when jobs/next is called
    with db_session_factory() as db:
        row = db.scalar(select(PrintJob).where(PrintJob.id == uuid.UUID(job["id"])))
        assert row is not None
        row.locked_at = datetime.now(timezone.utc) - timedelta(minutes=get_settings().claim_timeout_minutes + 5)
        row.lock_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()

    # Device 2 calls jobs/next -> stale lock resets lazily (counts as retry #1) and Device 2 claims the job
    c2 = client.get("/agent/jobs/next", headers=h2)
    assert c2.status_code == 200
    assert c2.json() is not None and c2.json()["job_id"] == job["id"]
    assert c2.json()["retry_count"] == 1

    # Fail remaining attempts up to MAX_PRINT_RETRIES (3): retry #2 returns ACCEPTED, retry #3 marks FAILED
    max_retries = get_settings().max_print_retries
    assert max_retries == 3
    for attempt in range(2, max_retries):
        fail_res = client.post(
            f"/agent/jobs/{job['id']}/result",
            headers=h2,
            json={"status": "FAILED", "error_message": f"Paper jam attempt {attempt}"},
        )
        assert fail_res.status_code == 200, fail_res.text
        assert fail_res.json()["status"] == JobStatus.ACCEPTED.value
        assert fail_res.json()["retry_count"] == attempt

        reclaimed = client.get("/agent/jobs/next", headers=h1)
        assert reclaimed.status_code == 200 and reclaimed.json()["job_id"] == job["id"]
        h2, h1 = h1, h2  # h2 now holds the active claim

    final_fail = client.post(
        f"/agent/jobs/{job['id']}/result",
        headers=h2,
        json={"status": "FAILED", "error_message": "Fuser overheating"},
    )
    assert final_fail.status_code == 200
    assert final_fail.json()["status"] == JobStatus.FAILED.value
    assert final_fail.json()["retry_count"] == max_retries

    # Idempotent repeat call on terminal FAILED job
    repeat_fail = client.post(
        f"/agent/jobs/{job['id']}/result",
        headers=h2,
        json={"status": "FAILED", "error_message": "Fuser overheating"},
    )
    assert repeat_fail.status_code == 200
    assert repeat_fail.json()["status"] == JobStatus.FAILED.value

    # Owner sees failure_reason and job is never returned again by jobs/next
    owner_job = client.get(f"/owner/jobs/{job['id']}", headers=owner_headers)
    assert owner_job.status_code == 200
    assert owner_job.json()["status"] == JobStatus.FAILED.value
    assert owner_job.json()["failure_reason"] == "Fuser overheating"
    assert client.get("/agent/jobs/next", headers=h1).json() is None


def test_claim_timeout_exhausts_retries_and_fails_with_agent_did_not_finish(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop = _register_shop(client, idx=7)
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}
    cust = _register_customer(client, idx=4)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}

    job = _create_paid_job(
        client, shop_code=shop["shop_code"], cust_headers=cust_headers, owner_headers=owner_headers, accept=True
    )
    _, token = _pair_device(client, owner_headers=owner_headers, name="Timeout PC")
    headers = {"Authorization": f"Bearer {token}"}

    max_retries = get_settings().max_print_retries
    assert max_retries == 3

    # Claim and time out MAX_PRINT_RETRIES times
    for expected_retry in range(1, max_retries + 1):
        claimed = client.get("/agent/jobs/next", headers=headers)
        assert claimed.status_code == 200
        assert claimed.json() is not None
        assert claimed.json()["job_id"] == job["id"]

        with db_session_factory() as db:
            row = db.scalar(select(PrintJob).where(PrintJob.id == uuid.UUID(job["id"])))
            assert row is not None
            row.locked_at = datetime.now(timezone.utc) - timedelta(minutes=get_settings().claim_timeout_minutes + 5)
            row.lock_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
            db.commit()

        # On retries 1..max_retries-1 next call re-claims; on max_retries lazy timeout marks FAILED -> returns None
        if expected_retry == max_retries:
            after = client.get("/agent/jobs/next", headers=headers)
            assert after.status_code == 200
            assert after.json() is None

    owner_job = client.get(f"/owner/jobs/{job['id']}", headers=owner_headers)
    assert owner_job.status_code == 200
    assert owner_job.json()["status"] == JobStatus.FAILED.value
    assert owner_job.json()["retry_count"] == max_retries
    assert owner_job.json()["failure_reason"] == "agent did not finish"


def test_owner_cannot_mark_printing_manually_but_can_mark_ready_or_failed(client: TestClient) -> None:
    shop = _register_shop(client, idx=8)
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}
    cust = _register_customer(client, idx=5)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}

    job1 = _create_paid_job(
        client, shop_code=shop["shop_code"], cust_headers=cust_headers, owner_headers=owner_headers, accept=True
    )
    # Manual ACCEPTED -> PRINTING must be blocked (400)
    block_res = client.patch(
        f"/owner/jobs/{job1['id']}/status",
        headers=owner_headers,
        json={"status": "PRINTING"},
    )
    assert block_res.status_code == 400

    # Manual ACCEPTED -> READY succeeds
    ready_res = client.patch(
        f"/owner/jobs/{job1['id']}/status",
        headers=owner_headers,
        json={"status": "READY"},
    )
    assert ready_res.status_code == 200
    assert ready_res.json()["status"] == JobStatus.READY.value

    # Manual ACCEPTED -> FAILED succeeds with message
    job2 = _create_paid_job(
        client, shop_code=shop["shop_code"], cust_headers=cust_headers, owner_headers=owner_headers, accept=True
    )
    fail_res = client.patch(
        f"/owner/jobs/{job2['id']}/status",
        headers=owner_headers,
        json={"status": "FAILED", "message": "Corrupted layout reported by operator"},
    )
    assert fail_res.status_code == 200
    assert fail_res.json()["status"] == JobStatus.FAILED.value
    assert fail_res.json()["failure_reason"] == "Corrupted layout reported by operator"


def test_multi_file_job_returns_files_list_and_downloads_by_item_id(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop = _register_shop(client, idx=9)
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}
    cust = _register_customer(client, idx=6)
    cust_headers = {"Authorization": f"Bearer {cust['access_token']}"}

    pdf_1 = _make_pdf_bytes(2)
    pdf_2 = _make_pdf_bytes(4)
    base_job = _create_paid_job(
        client,
        shop_code=shop["shop_code"],
        cust_headers=cust_headers,
        owner_headers=owner_headers,
        accept=True,
        pdf_bytes=pdf_1,
    )

    # Attach a second PrintJobItem to the same job inside storage/uploads
    with db_session_factory() as db:
        job_row = db.scalar(select(PrintJob).where(PrintJob.id == uuid.UUID(base_job["id"])))
        assert job_row is not None
        uploads_dir = get_settings().uploads_dir
        uploads_dir.mkdir(parents=True, exist_ok=True)
        stored_name = f"second_{uuid.uuid4().hex}.pdf"
        second_path = uploads_dir / stored_name
        second_path.write_bytes(pdf_2)
        item2 = PrintJobItem(
            print_job_id=job_row.id,
            shop_id=job_row.shop_id,
            original_filename="appendix.pdf",
            stored_filename=stored_name,
            storage_path=str(second_path.resolve()),
            file_size_bytes=len(pdf_2),
            sha256_hash=hashlib.sha256(pdf_2).hexdigest(),
            total_pdf_pages=4,
            page_range_spec="1-4",
            selected_page_count=4,
            color_mode=ColorMode.BW,
            duplex_mode=DuplexMode.SINGLE,
            paper_size=PaperSize.A4,
            copies=1,
            calculated_price=Decimal("8.00"),
            expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
        )
        db.add(item2)
        db.commit()
        item2_id = str(item2.id)

    _, token = _pair_device(client, owner_headers=owner_headers, name="Multi-file PC")
    dev_headers = {"Authorization": f"Bearer {token}"}

    # Before claiming, item file download is blocked
    assert client.get(f"/agent/jobs/{base_job['id']}/files/{item2_id}", headers=dev_headers).status_code == 403

    next_res = client.get("/agent/jobs/next", headers=dev_headers)
    assert next_res.status_code == 200
    payload = next_res.json()
    assert payload is not None
    assert "files" in payload
    assert len(payload["files"]) == 2
    by_name = {f["name"]: f for f in payload["files"]}
    assert by_name["job.pdf"]["page_count"] == 2
    assert by_name["appendix.pdf"]["page_count"] == 4
    assert by_name["appendix.pdf"]["id"] == item2_id

    dl_1 = client.get(f"/agent/jobs/{base_job['id']}/files/{by_name['job.pdf']['id']}", headers=dev_headers)
    dl_2 = client.get(f"/agent/jobs/{base_job['id']}/files/{by_name['appendix.pdf']['id']}", headers=dev_headers)
    assert dl_1.status_code == 200 and dl_1.content == pdf_1
    assert dl_2.status_code == 200 and dl_2.content == pdf_2

    # Non-existent item id gives 404
    assert client.get(f"/agent/jobs/{base_job['id']}/files/{uuid.uuid4()}", headers=dev_headers).status_code == 404


def test_heartbeat_printers_list_validation(client: TestClient) -> None:
    shop = _register_shop(client, idx=10)
    owner_headers = {"Authorization": f"Bearer {shop['access_token']}"}
    _, token = _pair_device(client, owner_headers=owner_headers, name="Validation PC")
    dev_headers = {"Authorization": f"Bearer {token}"}

    # > 20 printers rejected with 422
    too_many = [f"Printer {i}" for i in range(21)]
    assert client.post("/agent/heartbeat", headers=dev_headers, json={"printers": too_many}).status_code == 422

    # Name > 100 chars rejected with 422
    too_long = ["P" * 101]
    assert client.post("/agent/heartbeat", headers=dev_headers, json={"printers": too_long}).status_code == 422

    # Blank printer name rejected with 422
    assert client.post("/agent/heartbeat", headers=dev_headers, json={"printers": ["   "]}).status_code == 422

    # Exactly 20 valid names <= 100 chars succeeds
    valid_20 = [f"Printer_{i:02d}" for i in range(20)]
    ok = client.post(
        "/agent/heartbeat",
        headers=dev_headers,
        json={"printers": valid_20, "selected_printer": "Printer_00"},
    )
    assert ok.status_code == 200
