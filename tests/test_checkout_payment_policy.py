"""Unit & PostgreSQL E2E tests for Checkout Payment Policy (Min Order Amount & COD Max Cap)."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from backend.db import db
from backend.helpers import (
    normalize_checkout_payment_policy,
    validate_order_against_payment_policy,
)
from backend.security import StaffPrincipal, create_access_token
from server import app

client = TestClient(app)


def _admin_headers() -> dict[str, str]:
    row = db.query_one(
        "SELECT id, email, full_name, role FROM public.profiles WHERE role = 'super_admin' LIMIT 1"
    )
    assert row is not None
    principal = StaffPrincipal(
        id=str(row["id"]),
        email=row["email"] or "admin@tstore.com",
        full_name=row["full_name"] or "Admin",
        role="super_admin",
        phone=None,
        avatar_url=None,
        is_blocked=False,
    )
    return {"Authorization": f"Bearer {create_access_token(principal)}"}


def test_checkout_payment_policy_validation_rules() -> None:
    policy = normalize_checkout_payment_policy({})
    assert policy == {
        "min_order_amount": 1000.0,
        "cod_max_enabled": True,
        "cod_max_amount": 5000.0,
    }

    # 1. Under 1,000 YER rejected regardless of payment method
    err_low_cash = validate_order_against_payment_policy(
        subtotal=800, total=1300, payment_method="cash", policy=policy
    )
    assert err_low_cash is not None and "1,000" in err_low_cash

    err_low_kuraimi = validate_order_against_payment_policy(
        subtotal=999, total=1499, payment_method="kuraimi", policy=policy
    )
    assert err_low_kuraimi is not None and "1,000" in err_low_kuraimi

    # 2. Exactly 1,000 subtotal and <= 5,000 total allowed with COD
    assert (
        validate_order_against_payment_policy(
            subtotal=1000, total=1500, payment_method="cash", policy=policy
        )
        is None
    )
    assert (
        validate_order_against_payment_policy(
            subtotal=4500, total=5000, payment_method="cash", policy=policy
        )
        is None
    )

    # 3. Over 5,000 total rejected for COD, allowed for Kuraimi / wallets
    err_high_cod = validate_order_against_payment_policy(
        subtotal=6000, total=6500, payment_method="cash", policy=policy
    )
    assert err_high_cod is not None and "5,000" in err_high_cod

    assert (
        validate_order_against_payment_policy(
            subtotal=879800, total=879800, payment_method="kuraimi", policy=policy
        )
        is None
    )

    # 4. Disabling COD cap allows any total >= min_order_amount with cash
    no_cap = {**policy, "cod_max_enabled": False}
    assert (
        validate_order_against_payment_policy(
            subtotal=50000, total=50000, payment_method="cash", policy=no_cap
        )
        is None
    )


def test_payments_tab_checkout_policy_ui_contracts() -> None:
    root = client.get("/")
    assert root.status_code == 200
    html = root.text
    assert "/static/js/app.js?v=20261218_11" in html
    assert "checkoutPaymentPolicy.min_order_amount" in html
    assert "checkoutPaymentPolicy.cod_max_enabled" in html
    assert "checkoutPaymentPolicy.cod_max_amount" in html
    assert "saveCheckoutPaymentPolicy()" in html


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_checkout_payment_policy_admin_api_and_mobile_enforcement_e2e() -> None:
    admin_headers = _admin_headers()
    original_policy = client.get(
        "/api/payments/checkout-policy", headers=admin_headers
    ).json()["data"]

    suffix = uuid.uuid4().hex[:6]
    test_gov = f"محافظة-حدود-{suffix}"
    zone_id: str | None = None
    low_prod_id: str | None = None
    mid_prod_id: str | None = None
    high_prod_id: str | None = None
    user_id: str | None = None

    try:
        # 1. Invalid config: COD max < min order amount -> 400
        bad_put = client.put(
            "/api/payments/checkout-policy",
            headers=admin_headers,
            json={
                "min_order_amount": 3000,
                "cod_max_enabled": True,
                "cod_max_amount": 2000,
            },
        )
        assert bad_put.status_code == 400

        # 2. Set policy: min 1,000 YER, COD max 5,000 YER
        put_resp = client.put(
            "/api/payments/checkout-policy",
            headers=admin_headers,
            json={
                "min_order_amount": 1000,
                "cod_max_enabled": True,
                "cod_max_amount": 5000,
            },
        )
        assert put_resp.status_code == 200, put_resp.text
        assert put_resp.json()["data"] == {
            "min_order_amount": 1000.0,
            "cod_max_enabled": True,
            "cod_max_amount": 5000.0,
        }

        # 3. Mobile storefront settings & payment-accounts expose the live policy
        sf_settings = client.get("/api/mobile/storefront/settings?refresh=1")
        assert sf_settings.status_code == 200
        policy_row = next(
            r for r in sf_settings.json()["data"] if r["key"] == "checkout_payment_policy"
        )
        assert policy_row["value"]["min_order_amount"] == 1000.0
        assert policy_row["value"]["cod_max_enabled"] is True
        assert policy_row["value"]["cod_max_amount"] == 5000.0

        sf_accounts = client.get("/api/mobile/storefront/payment-accounts?refresh=1")
        assert sf_accounts.status_code == 200
        assert sf_accounts.json()["policy"]["cod_max_amount"] == 5000.0

        # 4. Create test zone (500 YER shipping), 3 test products (600, 3000, 12000), and test customer
        z_resp = client.post(
            "/api/shipping/zones",
            headers=admin_headers,
            json={
                "governorate": test_gov,
                "shipping_fee": 500,
                "estimated_days_min": 1,
                "estimated_days_max": 2,
                "is_active": True,
            },
        )
        assert z_resp.status_code == 200, z_resp.text
        zone_id = z_resp.json()["data"]["id"]

        cat = db.query_one("SELECT id FROM public.categories LIMIT 1")
        assert cat is not None

        def make_prod(name: str, price: float) -> str:
            r = client.post(
                "/api/products",
                headers=admin_headers,
                json={
                    "name": f"{name} {suffix}",
                    "name_ar": f"{name} {suffix}",
                    "price": price,
                    "stock": 10,
                    "category_id": str(cat["id"]),
                    "is_active": True,
                },
            )
            assert r.status_code == 200, r.text
            return r.json()["data"]["id"]

        low_prod_id = make_prod("منتج-صغير", 600)
        mid_prod_id = make_prod("منتج-متوسط", 3000)
        high_prod_id = make_prod("منتج-غالي", 12000)

        reg = client.post(
            "/api/mobile/auth/register",
            json={
                "phone": f"+96777{int(suffix, 16) % 9000000 + 1000000}",
                "password": "PolicyPass@123",
                "full_name": f"عميل حدود {suffix}",
                "address": "شارع حدة",
                "city": test_gov,
            },
        )
        assert reg.status_code == 200, reg.text
        user_id = reg.json()["user"]["id"]
        cust_headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        addr_id = client.get("/api/mobile/addresses", headers=cust_headers).json()["data"][0]["id"]

        # 5a. Order under 1,000 YER (600 subtotal) -> REJECTED for both cash and kuraimi
        low_cash = client.post(
            "/api/mobile/orders",
            headers=cust_headers,
            json={
                "address_id": addr_id,
                "payment_method": "cash",
                "shipping_zone_id": zone_id,
                "items": [{"product_id": low_prod_id, "product_name": "منتج-صغير", "price": 600, "quantity": 1}],
            },
        )
        assert low_cash.status_code == 400
        assert "1,000" in low_cash.json()["detail"]

        low_kuraimi = client.post(
            "/api/mobile/orders",
            headers=cust_headers,
            json={
                "address_id": addr_id,
                "payment_method": "kuraimi",
                "payment_reference": "REF-LOW-1",
                "shipping_zone_id": zone_id,
                "items": [{"product_id": low_prod_id, "product_name": "منتج-صغير", "price": 600, "quantity": 1}],
            },
        )
        assert low_kuraimi.status_code == 400
        assert "1,000" in low_kuraimi.json()["detail"]

        # 5b. Order 3,000 + 500 = 3,500 YER (within [1,000..5,000]) -> ALLOWED with cash
        ok_cod = client.post(
            "/api/mobile/orders",
            headers=cust_headers,
            json={
                "address_id": addr_id,
                "payment_method": "cash",
                "shipping_zone_id": zone_id,
                "items": [{"product_id": mid_prod_id, "product_name": "منتج-متوسط", "price": 3000, "quantity": 1}],
            },
        )
        assert ok_cod.status_code == 200, ok_cod.text

        # 5c. Order 12,000 + 500 = 12,500 YER (> 5,000 cap) -> REJECTED with cash, ALLOWED with kuraimi
        high_cod = client.post(
            "/api/mobile/orders",
            headers=cust_headers,
            json={
                "address_id": addr_id,
                "payment_method": "cash",
                "shipping_zone_id": zone_id,
                "items": [{"product_id": high_prod_id, "product_name": "منتج-غالي", "price": 12000, "quantity": 1}],
            },
        )
        assert high_cod.status_code == 400
        assert "5,000" in high_cod.json()["detail"]

        high_kuraimi = client.post(
            "/api/mobile/orders",
            headers=cust_headers,
            json={
                "address_id": addr_id,
                "payment_method": "kuraimi",
                "payment_reference": f"KRM-{suffix}",
                "shipping_zone_id": zone_id,
                "items": [{"product_id": high_prod_id, "product_name": "منتج-غالي", "price": 12000, "quantity": 1}],
            },
        )
        assert high_kuraimi.status_code == 200, high_kuraimi.text

        # 5d. Raising COD cap to 15,000 immediately allows 12,500 COD order
        raise_cap = client.put(
            "/api/payments/checkout-policy",
            headers=admin_headers,
            json={"min_order_amount": 1000, "cod_max_enabled": True, "cod_max_amount": 15000},
        )
        assert raise_cap.status_code == 200
        high_cod_ok = client.post(
            "/api/mobile/orders",
            headers=cust_headers,
            json={
                "address_id": addr_id,
                "payment_method": "cash",
                "shipping_zone_id": zone_id,
                "items": [{"product_id": high_prod_id, "product_name": "منتج-غالي", "price": 12000, "quantity": 1}],
            },
        )
        assert high_cod_ok.status_code == 200, high_cod_ok.text
    finally:
        client.put(
            "/api/payments/checkout-policy",
            headers=admin_headers,
            json=original_policy,
        )
        if user_id:
            db.execute("DELETE FROM public.orders WHERE user_id = %s", (user_id,))
            db.execute("DELETE FROM auth.users WHERE id = %s", (user_id,))
        for pid in (low_prod_id, mid_prod_id, high_prod_id):
            if pid:
                db.execute("DELETE FROM public.inventory_movements WHERE product_id = %s", (pid,))
                db.execute("DELETE FROM public.products WHERE id = %s", (pid,))
        if zone_id:
            db.execute("DELETE FROM public.shipping_zones WHERE id = %s", (zone_id,))
