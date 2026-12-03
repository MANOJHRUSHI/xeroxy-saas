from datetime import timedelta
import re

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.models.billing import EmailLog
from app.models.enums import SubscriptionStatus, UserRole
from app.models.shop import QRCode, Shop, ShopPricing, Subscription
from app.models.user import RevokedToken, User


def test_register_login_refresh_logout_and_revocation(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    reg_res = client.post(
        "/auth/register",
        json={
            "full_name": "Alice Customer",
            "email": "alice@example.com",
            "mobile": "9876500001",
            "password": "AlicePassword123!",
        },
    )
    assert reg_res.status_code == 201, reg_res.text
    reg_data = reg_res.json()
    assert reg_data["user"]["role"] == UserRole.CUSTOMER.value
    assert reg_data["user"]["email_verified"] is False

    # Verify bcrypt hash in DB
    with db_session_factory() as db:
        user = db.scalar(select(User).where(User.email == "alice@example.com"))
        assert user is not None
        assert user.password_hash.startswith("$2")

    # Access token works on /auth/me
    me_res = client.get(
        "/auth/me",
        headers={"Authorization": f"Bearer {reg_data['access_token']}"},
    )
    assert me_res.status_code == 200
    assert me_res.json()["email"] == "alice@example.com"

    # Login issues valid tokens
    login_res = client.post(
        "/auth/login",
        json={"email": "alice@example.com", "password": "AlicePassword123!"},
    )
    assert login_res.status_code == 200
    login_data = login_res.json()

    # Refresh issues a new token pair and revokes the old refresh token
    refresh_res = client.post(
        "/auth/refresh",
        json={"refresh_token": login_data["refresh_token"]},
    )
    assert refresh_res.status_code == 200
    refreshed = refresh_res.json()
    assert refreshed["access_token"] != login_data["access_token"]

    # Replaying the rotated refresh token must fail
    replay_res = client.post(
        "/auth/refresh",
        json={"refresh_token": login_data["refresh_token"]},
    )
    assert replay_res.status_code == 401

    # Logout revokes both access and refresh tokens
    logout_res = client.post(
        "/auth/logout",
        headers={"Authorization": f"Bearer {refreshed['access_token']}"},
        json={"refresh_token": refreshed["refresh_token"]},
    )
    assert logout_res.status_code == 200

    assert (
        client.get(
            "/auth/me",
            headers={"Authorization": f"Bearer {refreshed['access_token']}"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/auth/refresh",
            json={"refresh_token": refreshed["refresh_token"]},
        ).status_code
        == 401
    )

    with db_session_factory() as db:
        revoked_count = len(db.scalars(select(RevokedToken)).all())
        assert revoked_count >= 3


def test_register_shop_creates_atomic_entities_and_trial(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
) -> None:
    res1 = client.post(
        "/auth/register-shop",
        json={
            "shop_name": "Campus Xerox",
            "owner_name": "Ravi Kumar",
            "mobile": "9876543210",
            "email": "ravi@campusxerox.com",
            "address": "12 MG Road, Pune",
            "password": "OwnerPassword123!",
        },
    )
    assert res1.status_code == 201, res1.text
    data1 = res1.json()
    assert data1["shop_code"] == "SHOP1001"
    assert data1["qr_target_url"] == "https://app.xeroxy.test/shop/SHOP1001"

    res2 = client.post(
        "/auth/register-shop",
        json={
            "shop_name": "Metro Print",
            "owner_name": "Meera Nair",
            "mobile": "9876543219",
            "email": "meera@metroprint.com",
            "address": "44 Park Street, Kolkata",
            "password": "OwnerPassword123!",
        },
    )
    assert res2.status_code == 201, res2.text
    assert res2.json()["shop_code"] == "SHOP1002"

    with db_session_factory() as db:
        shop = db.scalar(select(Shop).where(Shop.shop_code == "SHOP1001"))
        assert shop is not None
        pricing = db.scalar(select(ShopPricing).where(ShopPricing.shop_id == shop.id))
        assert pricing is not None
        qr = db.scalar(select(QRCode).where(QRCode.shop_id == shop.id))
        assert qr is not None
        assert qr.target_url == "https://app.xeroxy.test/shop/SHOP1001"
        sub = db.scalar(select(Subscription).where(Subscription.shop_id == shop.id))
        assert sub is not None
        assert sub.status == SubscriptionStatus.TRIAL
        assert sub.plan_name == "FREE_TRIAL"
        assert sub.ends_at is not None
        assert sub.ends_at - sub.starts_at == timedelta(days=3)


def test_email_verification_and_password_reset_flow(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
    capsys: pytest.CaptureFixture[str],
) -> None:
    reg_res = client.post(
        "/auth/register",
        json={
            "full_name": "Verify User",
            "email": "verify@example.com",
            "password": "InitialPassword123!",
        },
    )
    assert reg_res.status_code == 201
    old_access = reg_res.json()["access_token"]
    old_refresh = reg_res.json()["refresh_token"]

    captured = capsys.readouterr().out
    verify_match = re.search(r"verify-email\?token=([^\s]+)", captured)
    assert verify_match is not None
    verify_token = verify_match.group(1)

    verify_res = client.post("/auth/verify-email", json={"token": verify_token})
    assert verify_res.status_code == 200
    assert (
        client.get("/auth/me", headers={"Authorization": f"Bearer {old_access}"})
        .json()["email_verified"]
        is True
    )
    # Single-use token check
    assert client.post("/auth/verify-email", json={"token": verify_token}).status_code == 400

    # Password reset
    forgot_res = client.post("/auth/forgot-password", json={"email": "verify@example.com"})
    assert forgot_res.status_code == 200
    reset_out = capsys.readouterr().out
    reset_match = re.search(r"reset-password\?token=([^\s]+)", reset_out)
    assert reset_match is not None
    reset_token = reset_match.group(1)

    reset_res = client.post(
        "/auth/reset-password",
        json={"token": reset_token, "new_password": "UpdatedPassword456!"},
    )
    assert reset_res.status_code == 200

    # Old access & refresh tokens are invalidated via token_version increment
    assert (
        client.get("/auth/me", headers={"Authorization": f"Bearer {old_access}"}).status_code
        == 401
    )
    assert client.post("/auth/refresh", json={"refresh_token": old_refresh}).status_code == 401

    # Old password fails, new password succeeds
    assert (
        client.post(
            "/auth/login",
            json={"email": "verify@example.com", "password": "InitialPassword123!"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/auth/login",
            json={"email": "verify@example.com", "password": "UpdatedPassword456!"},
        ).status_code
        == 200
    )

    with db_session_factory() as db:
        logs = db.scalars(
            select(EmailLog).where(EmailLog.to_address == "verify@example.com")
        ).all()
        assert {log.template for log in logs} == {"email_verification", "password_reset"}
        assert all(log.status == "DEV_PRINTED" for log in logs)


def test_rate_limiting_on_register_and_login(client: TestClient) -> None:
    # Seed one user first; subsequent duplicate attempts hit DB uniqueness before bcrypt
    seed_res = client.post(
        "/auth/register",
        json={
            "full_name": "Rate Limit User",
            "email": "ratelimit@example.com",
            "password": "RateLimitPassword123!",
        },
    )
    assert seed_res.status_code == 201

    # /auth/register allows 10/minute -> 11th request must return 429
    for _ in range(9):
        r = client.post(
            "/auth/register",
            json={
                "full_name": "Rate Limit User",
                "email": "ratelimit@example.com",
                "password": "RateLimitPassword123!",
            },
        )
        assert r.status_code == 409
    blocked_reg = client.post(
        "/auth/register",
        json={
            "full_name": "Rate Limit User",
            "email": "ratelimit@example.com",
            "password": "RateLimitPassword123!",
        },
    )
    assert blocked_reg.status_code == 429

    # /auth/login allows 20/minute -> 21st request must return 429
    for _ in range(20):
        r = client.post(
            "/auth/login",
            json={"email": "missing@example.com", "password": "WrongPassword!"},
        )
        assert r.status_code == 401
    blocked_login = client.post(
        "/auth/login",
        json={"email": "missing@example.com", "password": "WrongPassword!"},
    )
    assert blocked_login.status_code == 429


def test_rate_limiting_on_refresh_reset_verify_and_staff(client: TestClient) -> None:
    # /auth/refresh allows 10/minute -> 11th request returns 429
    for _ in range(10):
        resp = client.post("/auth/refresh", json={"refresh_token": "invalid.token.value"})
        assert resp.status_code == 401
    assert client.post("/auth/refresh", json={"refresh_token": "invalid.token.value"}).status_code == 429

    # /auth/reset-password allows 10/minute -> 11th request returns 429
    for _ in range(10):
        resp = client.post(
            "/auth/reset-password",
            json={"token": "invalid.token.value", "new_password": "NewPassword123!"},
        )
        assert resp.status_code == 400
    assert (
        client.post(
            "/auth/reset-password",
            json={"token": "invalid.token.value", "new_password": "NewPassword123!"},
        ).status_code
        == 429
    )

    # /auth/verify-email (POST & GET) allow 10/minute -> 11th request returns 429
    for _ in range(10):
        assert client.post("/auth/verify-email", json={"token": "bad.token"}).status_code == 400
    assert client.post("/auth/verify-email", json={"token": "bad.token"}).status_code == 429

    client.app.state.limiter._storage.reset()
    for _ in range(10):
        assert client.get("/auth/verify-email?token=bad.token").status_code == 400
    assert client.get("/auth/verify-email?token=bad.token").status_code == 429

    # /owner/staff allows 10/minute -> 11th request returns 429
    shop_res = client.post(
        "/auth/register-shop",
        json={
            "shop_name": "Staff Limit Shop",
            "owner_name": "Staff Limit Owner",
            "mobile": "9876500099",
            "email": "stafflimitowner@example.com",
            "address": "99 Limit Street, Pune",
            "password": "OwnerPassword123!",
        },
    )
    assert shop_res.status_code == 201
    owner_headers = {"Authorization": f"Bearer {shop_res.json()['access_token']}"}
    staff_payload = {
        "full_name": "Staff Member",
        "email": "dupstaff@example.com",
        "mobile": "9876500100",
        "password": "StaffPassword123!",
    }
    assert client.post("/owner/staff", headers=owner_headers, json=staff_payload).status_code == 201
    for _ in range(9):
        assert client.post("/owner/staff", headers=owner_headers, json=staff_payload).status_code == 409
    assert client.post("/owner/staff", headers=owner_headers, json=staff_payload).status_code == 429
