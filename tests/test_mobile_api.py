"""End-to-end integration tests for Mobile REST & WebSocket APIs on PostgreSQL."""

from __future__ import annotations

import uuid
import pytest
from fastapi.testclient import TestClient

from backend.db import db
from backend.security import StaffPrincipal, create_access_token
from server import app

client = TestClient(app)


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_mobile_storefront_public_endpoints() -> None:
    cats = client.get("/api/mobile/categories")
    assert cats.status_code == 200
    assert cats.json()["success"] is True
    assert len(cats.json()["data"]) >= 1

    brands = client.get("/api/mobile/brands")
    assert brands.status_code == 200
    assert brands.json()["success"] is True

    banners = client.get("/api/mobile/banners")
    assert banners.status_code == 200
    assert banners.json()["success"] is True

    prods = client.get("/api/mobile/products?limit=5")
    assert prods.status_code == 200
    prod_list = prods.json()["data"]
    assert len(prod_list) >= 1
    first_id = prod_list[0]["id"]

    detail = client.get(f"/api/mobile/products/{first_id}")
    assert detail.status_code == 200
    assert detail.json()["data"]["id"] == first_id

    accounts = client.get("/api/mobile/storefront/payment-accounts")
    assert accounts.status_code == 200
    assert any(a["method_code"] == "cash" for a in accounts.json()["data"])

    zones = client.get("/api/mobile/storefront/shipping-zones")
    assert zones.status_code == 200
    assert len(zones.json()["data"]) >= 1

    settings_resp = client.get("/api/mobile/storefront/settings")
    assert settings_resp.status_code == 200
    assert len(settings_resp.json()["data"]) >= 1

    coupon = client.post("/api/mobile/coupons/validate", json={"code": "WELCOME10", "subtotal": 20000})
    assert coupon.status_code == 200
    assert coupon.json()["data"]["valid"] is True


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_mobile_customer_full_lifecycle_postgres() -> None:
    unique_suffix = uuid.uuid4().hex[:8]
    email = f"mobile_{unique_suffix}@example.com"
    phone = f"+96777{int(unique_suffix[:7], 16) % 9000000 + 1000000}"
    password = "Password@123"
    user_id = None

    try:
        zones_resp = client.get("/api/mobile/storefront/shipping-zones").json()["data"]
        active_city = zones_resp[0]["governorate"] if zones_resp else "الحديدة"

        # 1. Register customer with optional initial address
        reg = client.post(
            "/api/mobile/auth/register",
            json={
                "email": email,
                "phone": phone,
                "password": password,
                "full_name": "عميل اختبار موبايل",
                "address": "شارع الميناء",
                "city": active_city,
            },
        )
        assert reg.status_code == 200, reg.text
        reg_json = reg.json()
        assert reg_json["success"] is True
        user_id = reg_json["user"]["id"]
        access_token = reg_json["access_token"]
        refresh_token = reg_json["refresh_token"]
        headers = {"Authorization": f"Bearer {access_token}"}

        # 2. Login via phone number (without +967 prefix too)
        login_phone = client.post(
            "/api/mobile/auth/login",
            json={"identifier": phone.replace("+967", ""), "password": password},
        )
        assert login_phone.status_code == 200
        assert login_phone.json()["user"]["id"] == user_id

        # 3. Refresh token
        ref_resp = client.post("/api/mobile/auth/refresh", json={"refresh_token": refresh_token})
        assert ref_resp.status_code == 200
        headers = {"Authorization": f"Bearer {ref_resp.json()['access_token']}"}

        # 4. Addresses CRUD (initial address from registration exists) + GPS coordinates
        addrs = client.get("/api/mobile/addresses", headers=headers)
        assert addrs.status_code == 200
        assert len(addrs.json()["data"]) == 1
        address_id = addrs.json()["data"][0]["id"]
        upd_addr = client.put(
            f"/api/mobile/addresses/{address_id}",
            json={
                "address_line1": "شارع الميناء",
                "address_line2": "جوار جامع أوسمة",
                "city": active_city,
                "state": "الحوك" if active_city == "الحديدة" else None,
                "country": "",
                "is_default": True,
                "latitude": 14.797812,
                "longitude": 42.954512,
            },
            headers=headers,
        )
        assert upd_addr.status_code == 200, upd_addr.text
        assert upd_addr.json()["data"]["latitude"] == pytest.approx(14.797812)
        assert upd_addr.json()["data"]["longitude"] == pytest.approx(42.954512)

        # 5. Cart & Wishlist using real product
        prods = client.get("/api/mobile/products?in_stock=true&limit=1").json()["data"]
        prod = prods[0]
        prod_id = prod["id"]

        wl_add = client.post("/api/mobile/wishlist", json={"product_id": prod_id}, headers=headers)
        assert wl_add.status_code == 200
        wl_list = client.get("/api/mobile/wishlist", headers=headers)
        assert wl_list.status_code == 200
        assert any(w["product_id"] == prod_id for w in wl_list.json()["data"])

        cart_add = client.post(
            "/api/mobile/cart",
            json={"product_id": prod_id, "quantity": 1},
            headers=headers,
        )
        assert cart_add.status_code == 200
        assert cart_add.json()["data"]["quantity"] == 1

        # 6. Atomic order creation & self-cancellation (restores stock)
        policy_rows = client.get("/api/mobile/storefront/settings?refresh=1").json()["data"]
        checkout_policy = next(
            (r["value"] for r in policy_rows if r.get("key") == "checkout_payment_policy"),
            {"cod_max_enabled": True, "cod_max_amount": 5000},
        )
        prod_price = float(prod.get("sale_price") or prod["price"])
        matched_zone = next((z for z in zones_resp if z["governorate"] == active_city), None)
        est_ship = float(matched_zone["shipping_fee"]) if matched_zone else 0.0
        use_transfer = (
            checkout_policy.get("cod_max_enabled")
            and float(checkout_policy.get("cod_max_amount") or 0) > 0
            and (prod_price + est_ship) > float(checkout_policy["cod_max_amount"])
        )
        order_payload = {
            "address_id": address_id,
            "payment_method": "kuraimi" if use_transfer else "cash",
            "items": [
                {
                    "product_id": prod_id,
                    "product_name": prod.get("name_ar") or prod["name"],
                    "price": prod_price,
                    "quantity": 1,
                }
            ],
            "notes": "اختبار تكامل",
        }
        if use_transfer:
            order_payload["payment_reference"] = f"REF-{unique_suffix}"
        order_resp = client.post(
            "/api/mobile/orders",
            json=order_payload,
            headers=headers,
        )
        assert order_resp.status_code == 200, order_resp.text
        order_data = order_resp.json()["data"]
        order_id = order_data["id"]
        assert order_data["status"] == "pending"
        snap = order_data.get("shipping_address") or {}
        assert snap.get("address_line2") == "جوار جامع أوسمة"
        assert snap.get("latitude") == pytest.approx(14.797812)
        assert snap.get("longitude") == pytest.approx(42.954512)

        cancel_resp = client.post(f"/api/mobile/orders/{order_id}/cancel", headers=headers)
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["data"]["status"] == "cancelled"

        # 7. Notifications generated by create_order_atomic & update_order_status
        notif_resp = client.get("/api/mobile/notifications", headers=headers)
        assert notif_resp.status_code == 200
        assert len(notif_resp.json()["data"]) >= 1

        unread = client.get("/api/mobile/notifications/unread-count", headers=headers)
        assert unread.status_code == 200
        assert unread.json()["count"] >= 1

        # 8. FCM token registration
        fcm = client.post(
            "/api/mobile/devices/fcm-token",
            json={"token": f"fcm-test-{unique_suffix}", "platform": "android"},
            headers=headers,
        )
        assert fcm.status_code == 200

        # 9. Chat message & WebSocket realtime handshake
        with client.websocket_connect(f"/ws/mobile/events?token={ref_resp.json()['access_token']}") as ws:
            ws.send_text("ping")
            assert ws.receive_json() == {"type": "pong"}

        msg_resp = client.post(
            "/api/mobile/chat/messages",
            json={"content": "مرحباً أحتاج مساعدة في الطلب"},
            headers=headers,
        )
        assert msg_resp.status_code == 200
        assert msg_resp.json()["data"]["content"] == "مرحباً أحتاج مساعدة في الطلب"

        # 10. Account deletion
        del_resp = client.delete("/api/mobile/auth/me", headers=headers)
        assert del_resp.status_code == 200
        user_id = None
    finally:
        if user_id:
            db.execute("DELETE FROM public.orders WHERE user_id = %s", (user_id,))
            db.execute("DELETE FROM auth.users WHERE id = %s", (user_id,))


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_shipping_zones_batch_districts_crud_sync_with_mobile() -> None:
    test_gov = f"مدينة_اختبار_{uuid.uuid4().hex[:6]}"
    admin_row = db.query_one(
        "SELECT id::text, email, full_name, role FROM public.profiles WHERE role = 'super_admin' LIMIT 1"
    )
    assert admin_row is not None
    staff_token = create_access_token(
        StaffPrincipal(
            id=admin_row["id"],
            email=admin_row["email"],
            full_name=admin_row["full_name"] or "Admin",
            phone=None,
            avatar_url=None,
            role=admin_row["role"],
            is_blocked=False,
        )
    )
    staff_headers = {"Authorization": f"Bearer {staff_token}"}

    try:
        # 1. Batch create governorate + 3 districts
        batch = client.post(
            "/api/shipping/zones/batch",
            json={
                "governorate": test_gov,
                "districts": ["مديرية أ", "مديرية ب", "مديرية ج"],
                "shipping_fee": 1500,
                "free_shipping_threshold": 30000,
                "estimated_days_min": 1,
                "estimated_days_max": 3,
                "is_active": True,
            },
            headers=staff_headers,
        )
        assert batch.status_code == 200, batch.text
        created = batch.json()["data"]
        assert len(created) == 3

        # Mobile endpoint shows all 3 active districts
        mobile_zones = [
            z for z in client.get("/api/mobile/storefront/shipping-zones").json()["data"]
            if z["governorate"] == test_gov
        ]
        assert {z["district"] for z in mobile_zones} == {"مديرية أ", "مديرية ب", "مديرية ج"}

        # 2. Toggle one district inactive -> disappears from mobile endpoint
        target_b = next(z for z in created if z["district"] == "مديرية ب")
        tog = client.patch(f"/api/shipping/zones/{target_b['id']}/toggle", headers=staff_headers)
        assert tog.status_code == 200
        assert tog.json()["data"]["is_active"] is False

        mobile_zones = [
            z for z in client.get("/api/mobile/storefront/shipping-zones").json()["data"]
            if z["governorate"] == test_gov
        ]
        assert {z["district"] for z in mobile_zones} == {"مديرية أ", "مديرية ج"}

        # 3. Edit one district name -> reflects on mobile endpoint
        target_a = next(z for z in created if z["district"] == "مديرية أ")
        upd = client.put(
            f"/api/shipping/zones/{target_a['id']}",
            json={
                "governorate": test_gov,
                "district": "مديرية أ المعدلة",
                "shipping_fee": 1700,
                "estimated_days_min": 1,
                "estimated_days_max": 2,
                "is_active": True,
            },
            headers=staff_headers,
        )
        assert upd.status_code == 200

        # 4. Delete single district -> disappears
        target_c = next(z for z in created if z["district"] == "مديرية ج")
        d_one = client.delete(f"/api/shipping/zones/{target_c['id']}", headers=staff_headers)
        assert d_one.status_code == 200

        mobile_zones = [
            z for z in client.get("/api/mobile/storefront/shipping-zones").json()["data"]
            if z["governorate"] == test_gov
        ]
        assert {z["district"] for z in mobile_zones} == {"مديرية أ المعدلة"}

        # 5. Delete entire governorate
        d_gov = client.delete(f"/api/shipping/zones/by-governorate/{test_gov}", headers=staff_headers)
        assert d_gov.status_code == 200
        mobile_zones = [
            z for z in client.get("/api/mobile/storefront/shipping-zones").json()["data"]
            if z["governorate"] == test_gov
        ]
        assert mobile_zones == []
    finally:
        db.execute("DELETE FROM public.shipping_zones WHERE governorate = %s", (test_gov,))


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_order_status_note_and_cod_collection_flow() -> None:
    unique_suffix = uuid.uuid4().hex[:8]
    phone = f"+96777{int(unique_suffix, 16) % 10000000:07d}"
    user_id = None
    test_prod_id = None
    test_zone_id = None
    try:
        admin_row = db.query_one(
            "SELECT id::text, email, full_name, role FROM public.profiles WHERE role = 'super_admin' LIMIT 1"
        )
        assert admin_row is not None
        staff_token = create_access_token(
            StaffPrincipal(
                id=admin_row["id"],
                email=admin_row["email"],
                full_name=admin_row["full_name"] or "Admin",
                phone=None,
                avatar_url=None,
                role=admin_row["role"],
                is_blocked=False,
            )
        )
        staff_headers = {"Authorization": f"Bearer {staff_token}"}

        active_city = f"مدينة-كاش-{unique_suffix[:5]}"
        z_resp = client.post(
            "/api/shipping/zones",
            json={
                "governorate": active_city,
                "shipping_fee": 500,
                "estimated_days_min": 1,
                "estimated_days_max": 2,
                "is_active": True,
            },
            headers=staff_headers,
        )
        assert z_resp.status_code == 200, z_resp.text
        test_zone_id = z_resp.json()["data"]["id"]

        cat = db.query_one("SELECT id FROM public.categories LIMIT 1")
        assert cat is not None
        p_resp = client.post(
            "/api/products",
            json={
                "name": f"منتج كاش {unique_suffix}",
                "name_ar": f"منتج كاش {unique_suffix}",
                "price": 2500,
                "stock": 5,
                "category_id": str(cat["id"]),
                "is_active": True,
            },
            headers=staff_headers,
        )
        assert p_resp.status_code == 200, p_resp.text
        prod = p_resp.json()["data"]
        test_prod_id = prod["id"]

        reg = client.post(
            "/api/mobile/auth/register",
            json={
                "phone": phone,
                "password": "TestPass@123!",
                "full_name": "عميل ملاحظة وكاش",
                "address": "شارع الزبيري",
                "city": active_city,
            },
        )
        assert reg.status_code == 200, reg.text
        user_id = reg.json()["user"]["id"]
        cust_headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

        addr_id = client.get("/api/mobile/addresses", headers=cust_headers).json()["data"][0]["id"]

        order_resp = client.post(
            "/api/mobile/orders",
            json={
                "address_id": addr_id,
                "payment_method": "cash",
                "shipping_zone_id": test_zone_id,
                "items": [
                    {
                        "product_id": prod["id"],
                        "product_name": prod.get("name_ar") or prod["name"],
                        "price": 2500,
                        "quantity": 1,
                    }
                ],
            },
            headers=cust_headers,
        )
        assert order_resp.status_code == 200, order_resp.text
        order_id = order_resp.json()["data"]["id"]

        # 1. Update status with note -> note saved in history, notification, and returned on mobile orders
        note_text = "سيصل المندوب خلال ساعة بإذن الله"
        st_resp = client.put(
            f"/api/orders/{order_id}/status",
            json={"status": "confirmed", "note": note_text},
            headers=staff_headers,
        )
        assert st_resp.status_code == 200, st_resp.text

        my_orders = client.get("/api/mobile/orders", headers=cust_headers).json()["data"]
        matched = next(o for o in my_orders if o["id"] == order_id)
        assert matched["latest_status_note"] == note_text
        assert any(h.get("note") == note_text for h in matched.get("status_history", []))

        notifs = client.get("/api/mobile/notifications", headers=cust_headers).json()["data"]
        assert any(note_text in (n.get("body") or "") for n in notifs)

        # 2. COD order appears in /api/payments/transfers?payment_method=cash&payment_status=needs_action
        cod_list = client.get(
            "/api/payments/transfers?payment_method=cash&payment_status=needs_action",
            headers=staff_headers,
        )
        assert cod_list.status_code == 200
        assert any(t["id"] == order_id for t in cod_list.json()["data"])

        # 3. Admin confirms COD payment -> payment_status becomes paid + notification created
        cod_pay = client.post(
            f"/api/payments/transfers/{order_id}/verify",
            json={"payment_status": "paid", "note": "تم الاستلام نقداً"},
            headers=staff_headers,
        )
        assert cod_pay.status_code == 200, cod_pay.text
        updated_order = client.get(f"/api/mobile/orders/{order_id}", headers=cust_headers).json()["data"]
        assert updated_order["payment_status"] == "paid"
    finally:
        if user_id:
            db.execute("DELETE FROM public.orders WHERE user_id = %s", (user_id,))
            db.execute("DELETE FROM auth.users WHERE id = %s", (user_id,))
        if test_prod_id:
            db.execute("DELETE FROM public.inventory_movements WHERE product_id = %s", (test_prod_id,))
            db.execute("DELETE FROM public.products WHERE id = %s", (test_prod_id,))
        if test_zone_id:
            db.execute("DELETE FROM public.shipping_zones WHERE id = %s", (test_zone_id,))
