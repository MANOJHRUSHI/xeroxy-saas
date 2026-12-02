from fastapi.testclient import TestClient


def _register_shop(client: TestClient, *, idx: int) -> dict:
    res = client.post(
        "/auth/register-shop",
        json={
            "shop_name": f"Xerox Shop {idx}",
            "owner_name": f"Owner {idx}",
            "mobile": f"987654321{idx}",
            "email": f"owner{idx}@example.com",
            "address": f"{idx}00 Market Street, Bengaluru",
            "password": "StrongPassword123!",
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_shop_a_cannot_access_shop_b_data_across_owner_endpoints(client: TestClient) -> None:
    shop_a = _register_shop(client, idx=1)
    shop_b = _register_shop(client, idx=2)

    headers_a = {"Authorization": f"Bearer {shop_a['access_token']}"}
    headers_b = {"Authorization": f"Bearer {shop_b['access_token']}"}

    # Create a staff member inside Shop B
    staff_b_res = client.post(
        "/owner/staff",
        headers=headers_b,
        json={
            "full_name": "Shop B Staff",
            "email": "staffb@example.com",
            "mobile": "9111111112",
            "password": "StaffPassword123!",
        },
    )
    assert staff_b_res.status_code == 201, staff_b_res.text
    staff_b_id = staff_b_res.json()["staff_id"]

    # Update Shop B pricing so it differs from defaults
    pricing_b_update = client.put(
        "/owner/pricing",
        headers=headers_b,
        json={"bw_per_page": "4.50", "color_per_page": "18.00"},
    )
    assert pricing_b_update.status_code == 200

    # Shop A requesting Shop B's staff resource by ID gets 404
    assert client.get(f"/owner/staff/{staff_b_id}", headers=headers_a).status_code == 404
    assert client.patch(f"/owner/staff/{staff_b_id}/toggle", headers=headers_a).status_code == 404

    # Shop A requesting Shop B's shop ID in path gets 404
    assert client.get(f"/owner/shop/{shop_b['shop_id']}", headers=headers_a).status_code == 404

    # Even if Shop A passes Shop B's shop_id in query/body, get_current_shop resolves ONLY Shop A
    owner_shop_a = client.get(
        f"/owner/shop?shop_id={shop_b['shop_id']}",
        headers=headers_a,
    )
    assert owner_shop_a.status_code == 200
    assert owner_shop_a.json()["id"] == shop_a["shop_id"]
    assert owner_shop_a.json()["shop_code"] == shop_a["shop_code"]

    put_shop_a = client.put(
        f"/owner/shop?shop_id={shop_b['shop_id']}",
        headers=headers_a,
        json={"name": "Hijacked Name"},
    )
    assert put_shop_a.status_code == 200
    assert put_shop_a.json()["id"] == shop_a["shop_id"]

    # Verify Shop B's name was NOT modified
    owner_shop_b = client.get("/owner/shop", headers=headers_b)
    assert owner_shop_b.status_code == 200
    assert owner_shop_b.json()["name"] == "Xerox Shop 2"

    # Pricing endpoint only returns/updates Shop A's pricing
    pricing_a = client.get(f"/owner/pricing?shop_id={shop_b['shop_id']}", headers=headers_a)
    assert pricing_a.status_code == 200
    assert pricing_a.json()["bw_per_page"] == "2.00"

    put_pricing_a = client.put(
        f"/owner/pricing?shop_id={shop_b['shop_id']}",
        headers=headers_a,
        json={"bw_per_page": "3.00"},
    )
    assert put_pricing_a.status_code == 200
    assert client.get("/owner/pricing", headers=headers_b).json()["bw_per_page"] == "4.50"

    # QR and subscription endpoints only return Shop A's records
    qr_a = client.get(f"/owner/qr?shop_id={shop_b['shop_id']}", headers=headers_a)
    assert qr_a.status_code == 200
    assert shop_a["shop_code"] in qr_a.json()["target_url"]
    assert shop_b["shop_code"] not in qr_a.json()["target_url"]

    sub_a = client.get(f"/owner/subscription?shop_id={shop_b['shop_id']}", headers=headers_a)
    assert sub_a.status_code == 200
    assert sub_a.json()["shop_id"] == shop_a["shop_id"]

    # Staff list for Shop A does NOT contain Shop B's staff
    staff_list_a = client.get(f"/owner/staff?shop_id={shop_b['shop_id']}", headers=headers_a)
    assert staff_list_a.status_code == 200
    assert staff_list_a.json() == []

    # Customer role receives 403 on EVERY owner endpoint
    cust_res = client.post(
        "/auth/register",
        json={
            "full_name": "Customer One",
            "email": "customer1@example.com",
            "mobile": "9000000001",
            "password": "CustomerPassword123!",
        },
    )
    assert cust_res.status_code == 201, cust_res.text
    cust_headers = {"Authorization": f"Bearer {cust_res.json()['access_token']}"}

    owner_calls = [
        ("GET", "/owner/shop", None),
        ("PUT", "/owner/shop", {"name": "Blocked"}),
        ("GET", "/owner/pricing", None),
        ("PUT", "/owner/pricing", {"bw_per_page": "1.00"}),
        ("GET", "/owner/qr", None),
        ("GET", "/owner/subscription", None),
        ("GET", "/owner/staff", None),
        ("POST", "/owner/staff", {"full_name": "X", "email": "x@example.com", "mobile": "9000000099", "password": "Password123!"}),
        ("GET", f"/owner/staff/{staff_b_id}", None),
        ("PATCH", f"/owner/staff/{staff_b_id}/toggle", None),
    ]
    for method, url, body in owner_calls:
        resp = client.request(method, url, headers=cust_headers, json=body)
        assert resp.status_code == 403, f"Expected 403 for customer on {method} {url}, got {resp.status_code}"

    # Shop B's staff cannot call owner-only endpoints (403)
    staff_login = client.post(
        "/auth/login",
        json={"email": "staffb@example.com", "password": "StaffPassword123!"},
    )
    assert staff_login.status_code == 200
    staff_headers = {"Authorization": f"Bearer {staff_login.json()['access_token']}"}
    assert client.put("/owner/shop", headers=staff_headers, json={"name": "Nope"}).status_code == 403
    assert client.put("/owner/pricing", headers=staff_headers, json={"bw_per_page": "1.00"}).status_code == 403
    assert client.get("/owner/staff", headers=staff_headers).status_code == 403
    assert client.post(
        "/owner/staff",
        headers=staff_headers,
        json={"full_name": "Y", "email": "y@example.com", "mobile": "9000000088", "password": "Password123!"},
    ).status_code == 403
    assert client.get(f"/owner/staff/{staff_b_id}", headers=staff_headers).status_code == 403
    assert client.patch(f"/owner/staff/{staff_b_id}/toggle", headers=staff_headers).status_code == 403
