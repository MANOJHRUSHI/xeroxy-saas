from fastapi.testclient import TestClient
import pytest

from app.core.config import get_settings


def test_rate_limit_ignores_x_forwarded_for_when_trusted_proxy_count_is_zero(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TRUSTED_PROXY_COUNT", "0")
    get_settings.cache_clear()

    # Spoofed X-Forwarded-For headers must be ignored; all 20 hit direct client IP
    for i in range(20):
        resp = client.post(
            "/auth/login",
            headers={"X-Forwarded-For": f"198.51.100.{i + 1}"},
            json={"email": "nobody@example.com", "password": "WrongPassword!"},
        )
        assert resp.status_code == 401

    blocked = client.post(
        "/auth/login",
        headers={"X-Forwarded-For": "198.51.100.250"},
        json={"email": "nobody@example.com", "password": "WrongPassword!"},
    )
    assert blocked.status_code == 429


def test_rate_limit_uses_x_forwarded_for_from_right_when_trusted_proxy_count_positive(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TRUSTED_PROXY_COUNT", "2")
    get_settings.cache_clear()

    # With TRUSTED_PROXY_COUNT=2, entry at [-2] is the real client IP (203.0.113.10),
    # even if a client spoofed an entry on the left (9.9.9.9).
    for i in range(20):
        resp = client.post(
            "/auth/login",
            headers={"X-Forwarded-For": f"9.9.9.{i + 1}, 203.0.113.10, 10.0.0.1"},
            json={"email": "nobody@example.com", "password": "WrongPassword!"},
        )
        assert resp.status_code == 401

    blocked = client.post(
        "/auth/login",
        headers={"X-Forwarded-For": "8.8.8.8, 203.0.113.10, 10.0.0.2"},
        json={"email": "nobody@example.com", "password": "WrongPassword!"},
    )
    assert blocked.status_code == 429

    # A different client IP at [-2] is NOT rate limited
    other_client = client.post(
        "/auth/login",
        headers={"X-Forwarded-For": "9.9.9.1, 203.0.113.99, 10.0.0.1"},
        json={"email": "nobody@example.com", "password": "WrongPassword!"},
    )
    assert other_client.status_code == 401
