from datetime import datetime, timedelta, timezone
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.models.shop import Shop, Subscription


def _register_shop(client: TestClient, *, idx: int) -> dict:
    res = client.post(
        "/auth/register-shop",
        json={
            "shop_name": f"Trial Shop {idx}",
            "owner_name": f"Trial Owner {idx}",
            "mobile": f"987654310{idx}",
            "email": f"trialowner{idx}@example.com",
            "address": f"{idx}0 Main Road, Pune",
            "password": "StrongPassword123!",
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_expired_trial_blocks_owner_and_staff_except_allowed_routes(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop_data = _register_shop(client, idx=1)
    owner_headers = {"Authorization": f"Bearer {shop_data['access_token']}"}

    # Add a staff member while shop trial is still active
    staff_res = client.post(
        "/owner/staff",
        headers=owner_headers,
        json={
            "full_name": "Trial Staff",
            "email": "trialstaff1@example.com",
            "mobile": "9111111101",
            "password": "StaffPassword123!",
        },
    )
    assert staff_res.status_code == 201, staff_res.text

    staff_login = client.post(
        "/auth/login",
        json={"email": "trialstaff1@example.com", "password": "StaffPassword123!"},
    )
    assert staff_login.status_code == 200
    staff_headers = {"Authorization": f"Bearer {staff_login.json()['access_token']}"}

    # Expire the trial subscription
    with db_session_factory() as db:
        sub = db.scalar(
            select(Subscription).where(Subscription.shop_id == uuid.UUID(shop_data["shop_id"]))
        )
        assert sub is not None
        sub.ends_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.commit()

    # Allowed routes when expired
    assert client.get("/owner/shop", headers=owner_headers).status_code == 200
    assert client.get("/owner/subscription", headers=owner_headers).status_code == 200
    assert client.get("/auth/me", headers=owner_headers).status_code == 200
    assert client.get("/owner/shop", headers=staff_headers).status_code == 200
    assert client.get("/owner/subscription", headers=staff_headers).status_code == 200

    # Blocked owner endpoints
    blocked_owner_calls = [
        ("PUT", "/owner/shop", {"name": "Updated Name"}),
        ("GET", "/owner/pricing", None),
        ("PUT", "/owner/pricing", {"bw_per_page": "3.00"}),
        ("GET", "/owner/qr", None),
        ("GET", "/owner/staff", None),
        ("POST", "/owner/staff", {"full_name": "X", "email": "x@example.com", "mobile": "9000000011", "password": "Password123!"}),
    ]
    for method, url, body in blocked_owner_calls:
        resp = client.request(method, url, headers=owner_headers, json=body)
        assert resp.status_code == 403, f"Expected 403 on {method} {url}, got {resp.status_code}"
        assert "expired" in resp.json()["detail"].lower()

    # Blocked staff endpoints
    assert client.get("/owner/pricing", headers=staff_headers).status_code == 403
    assert client.get("/owner/qr", headers=staff_headers).status_code == 403


def test_inactive_shop_blocks_owner_endpoints_except_allowed_routes(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    shop_data = _register_shop(client, idx=2)
    owner_headers = {"Authorization": f"Bearer {shop_data['access_token']}"}

    with db_session_factory() as db:
        shop = db.scalar(select(Shop).where(Shop.id == uuid.UUID(shop_data["shop_id"])))
        assert shop is not None
        shop.is_active = False
        db.commit()

    # Allowed routes when inactive
    assert client.get("/owner/shop", headers=owner_headers).status_code == 200
    assert client.get("/owner/subscription", headers=owner_headers).status_code == 200
    assert client.get("/auth/me", headers=owner_headers).status_code == 200

    # Blocked routes when inactive
    for method, url, body in [
        ("PUT", "/owner/shop", {"name": "Updated Name"}),
        ("GET", "/owner/pricing", None),
        ("PUT", "/owner/pricing", {"bw_per_page": "3.00"}),
        ("GET", "/owner/qr", None),
        ("GET", "/owner/staff", None),
    ]:
        resp = client.request(method, url, headers=owner_headers, json=body)
        assert resp.status_code == 403, f"Expected 403 on {method} {url}, got {resp.status_code}"
        assert "inactive" in resp.json()["detail"].lower()


def test_active_shop_with_valid_trial_allows_owner_endpoints(client: TestClient) -> None:
    shop_data = _register_shop(client, idx=3)
    owner_headers = {"Authorization": f"Bearer {shop_data['access_token']}"}

    assert client.get("/owner/shop", headers=owner_headers).status_code == 200
    assert client.get("/owner/subscription", headers=owner_headers).status_code == 200
    assert client.get("/owner/pricing", headers=owner_headers).status_code == 200
    assert client.put("/owner/pricing", headers=owner_headers, json={"bw_per_page": "2.50"}).status_code == 200
    assert client.get("/owner/qr", headers=owner_headers).status_code == 200
    assert client.get("/owner/staff", headers=owner_headers).status_code == 200
    assert client.put("/owner/shop", headers=owner_headers, json={"name": "Active Shop Renamed"}).status_code == 200
