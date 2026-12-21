"""Comprehensive unit & PostgreSQL E2E tests for the Delivery Captain (Driver) App API."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from backend.db import db
from backend.security import (
    StaffPrincipal,
    create_access_token,
    create_customer_access_token,
    create_driver_access_token,
)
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


def test_token_scope_isolation_and_dashboard_ui_contracts() -> None:
    # Driver token must be rejected from staff endpoints (403)
    drv_tok = create_driver_access_token(
        user_id="00000000-0000-0000-0000-000000000101",
        driver_id="00000000-0000-0000-0000-000000000202",
        email="captain@shanza.ye",
    )
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {drv_tok}"}).status_code == 403
    assert client.get("/api/orders", headers={"Authorization": f"Bearer {drv_tok}"}).status_code == 403
    assert client.get("/api/drivers", headers={"Authorization": f"Bearer {drv_tok}"}).status_code == 403

    # Customer mobile token must be rejected from driver endpoints (401)
    mob_tok = create_customer_access_token(
        user_id="00000000-0000-0000-0000-000000000103",
        email="customer@shanza.ye",
    )
    assert client.get("/api/driver/auth/me", headers={"Authorization": f"Bearer {mob_tok}"}).status_code == 401
    assert client.get("/api/driver/orders", headers={"Authorization": f"Bearer {mob_tok}"}).status_code == 401

    # Dashboard UI exposes captain account management modal & inline password activation
    root = client.get("/")
    assert root.status_code == 200
    assert "/static/js/app.js?v=20261221_21" in root.text
    assert 'id="driverAccountModal"' in root.text
    assert 'id="driverBlockModal"' in root.text
    assert 'id="driverTrackingSection"' in root.text
    assert 'id="driverTrackingMap"' in root.text
    assert "loadDriverTracking(" in root.text
    assert "openDriverTrackingFor(" in root.text
    assert "toggleTrailReplay()" in root.text
    assert "openDriverBlockModal(" in root.text
    assert "submitDriverBlock()" in root.text
    assert "openDriverAccountModal(" in root.text
    assert "saveDriverAccount()" in root.text
    assert "resetDriverPasswordToNationalId()" in root.text
    assert "driverForm.enable_app_account" in root.text
    assert "driverForm.app_password" in root.text


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_driver_app_full_lifecycle_e2e() -> None:
    db.ensure_driver_app_schema()
    admin_headers = _admin_headers()
    suffix = uuid.uuid4().hex[:6]
    digits7 = f"{int(suffix, 16) % 9000000 + 1000000}"
    phone_a = f"77{digits7}"
    phone_b = f"73{digits7}"
    test_gov = f"محافظة-كابتن-{suffix}"

    zone_id: str | None = None
    driver_a_id: str | None = None
    driver_b_id: str | None = None
    user_a_id: str | None = None
    user_b_id: str | None = None
    created_order_ids: list[str] = []

    try:
        # 1. Shipping zone (500 YER -> 400 driver / 100 admin)
        z_resp = client.post(
            "/api/shipping/zones",
            headers=admin_headers,
            json={
                "governorate": test_gov,
                "district": "المركز",
                "shipping_fee": 500,
                "driver_share_type": "fixed",
                "driver_share_value": 400,
                "is_active": True,
            },
        )
        assert z_resp.status_code == 200, z_resp.text
        zone_id = z_resp.json()["data"]["id"]

        # 2. Create two captains and provision login accounts
        d_a = client.post(
            "/api/drivers",
            headers=admin_headers,
            json={
                "full_name": f"كابتن أول {suffix}",
                "phone": phone_a,
                "vehicle_type": "motorcycle",
                "governorate": test_gov,
                "is_active": True,
            },
        )
        assert d_a.status_code == 200, d_a.text
        driver_a_id = d_a.json()["data"]["id"]

        d_b = client.post(
            "/api/drivers",
            headers=admin_headers,
            json={
                "full_name": f"كابتن ثاني {suffix}",
                "phone": phone_b,
                "vehicle_type": "car",
                "governorate": test_gov,
                "is_active": True,
            },
        )
        assert d_b.status_code == 200, d_b.text
        driver_b_id = d_b.json()["data"]["id"]

        acc_a = client.post(
            f"/api/drivers/{driver_a_id}/account",
            headers=admin_headers,
            json={"phone": phone_a, "email": f"cap.a.{suffix}@shanza.local", "password": "CaptainPass@123"},
        )
        assert acc_a.status_code == 200, acc_a.text
        user_a_id = acc_a.json()["data"]["user_id"]
        assert acc_a.json()["data"]["has_app_account"] is True

        acc_b = client.post(
            f"/api/drivers/{driver_b_id}/account",
            headers=admin_headers,
            json={"phone": phone_b, "password": "CaptainPass@456"},
        )
        assert acc_b.status_code == 200, acc_b.text
        user_b_id = acc_b.json()["data"]["user_id"]

        # 3. Captain A logs in using +967 phone format with spaces
        login_a = client.post(
            "/api/driver/auth/login",
            json={"identifier": f"+967 {phone_a[:3]} {phone_a[3:]}", "password": "CaptainPass@123"},
        )
        assert login_a.status_code == 200, login_a.text
        data_a = login_a.json()
        assert data_a["driver"]["driver_id"] == driver_a_id
        assert data_a["driver"]["role"] == "driver"
        headers_a = {"Authorization": f"Bearer {data_a['access_token']}"}
        refresh_a = data_a["refresh_token"]

        # Captain A token CANNOT access staff dashboard even against real DB
        assert client.get("/api/auth/me", headers=headers_a).status_code == 403
        assert client.get("/api/orders", headers=headers_a).status_code == 403
        assert client.get("/api/drivers", headers=headers_a).status_code == 403

        # Refresh token rotation
        ref_resp = client.post("/api/driver/auth/refresh", json={"refresh_token": refresh_a})
        assert ref_resp.status_code == 200, ref_resp.text
        headers_a = {"Authorization": f"Bearer {ref_resp.json()['access_token']}"}
        # Old refresh token must be rejected
        assert client.post("/api/driver/auth/refresh", json={"refresh_token": refresh_a}).status_code == 401

        # 4. Captain B logs in
        login_b = client.post(
            "/api/driver/auth/login",
            json={"phone": phone_b, "password": "CaptainPass@456"},
        )
        assert login_b.status_code == 200, login_b.text
        headers_b = {"Authorization": f"Bearer {login_b.json()['access_token']}"}

        # 5. Update availability & GPS location
        avail = client.put(
            "/api/driver/profile/availability",
            headers=headers_a,
            json={"availability_status": "available"},
        )
        assert avail.status_code == 200
        assert avail.json()["driver"]["availability_status"] == "available"

        loc = client.put(
            "/api/driver/profile/location",
            headers=headers_a,
            json={"latitude": 15.3694, "longitude": 44.1910},
        )
        assert loc.status_code == 200

        # 6. Admin creates COD order and assigns to Captain A
        o_resp = client.post(
            "/api/orders",
            headers=admin_headers,
            json={
                "customer_name": f"عميل {suffix}",
                "customer_phone": "770111222",
                "governorate": test_gov,
                "district": "المركز",
                "address_line1": "شارع تعز جوار الجولة",
                "latitude": 15.35,
                "longitude": 44.21,
                "payment_method": "cash",
                "source": "whatsapp",
                "items": [{"product_name": "سماعة لاسلكية", "price": 10000, "quantity": 1}],
            },
        )
        assert o_resp.status_code == 200, o_resp.text
        order_id = o_resp.json()["data"]["order_id"]
        created_order_ids.append(order_id)

        assign = client.put(
            f"/api/orders/{order_id}/delivery",
            headers=admin_headers,
            json={"driver_id": driver_a_id, "admin_notes": "التوصيل بعد العصر"},
        )
        assert assign.status_code == 200, assign.text

        # Captain A received assignment notification
        notifs = client.get("/api/driver/notifications", headers=headers_a)
        assert notifs.status_code == 200
        assert notifs.json()["unread_count"] >= 1
        assert any((n.get("data") or {}).get("order_id") == order_id for n in notifs.json()["data"])

        # 7. IDOR Protection: Captain B CANNOT see or mutate Captain A's order
        list_b = client.get("/api/driver/orders?status=all", headers=headers_b)
        assert list_b.status_code == 200
        assert all(o["id"] != order_id for o in list_b.json()["data"])
        assert client.get(f"/api/driver/orders/{order_id}", headers=headers_b).status_code == 404
        assert (
            client.put(
                f"/api/driver/orders/{order_id}/status",
                headers=headers_b,
                json={"status": "confirmed"},
            ).status_code
            == 404
        )

        # 8. Captain A sees assigned order & counts, platform_delivery_fee hidden
        list_a = client.get("/api/driver/orders?status=active", headers=headers_a)
        assert list_a.status_code == 200
        assert list_a.json()["counts"]["active"] == 1
        assert list_a.json()["counts"]["pending"] == 1
        order_summary = list_a.json()["data"][0]
        assert order_summary["id"] == order_id
        assert order_summary["is_cod"] is True
        assert order_summary["cod_amount_due"] == 10500.0
        assert order_summary["driver_delivery_fee"] == 400.0
        assert "platform_delivery_fee" not in order_summary

        # 9. Invalid transitions rejected (skipping & cancelling)
        assert (
            client.put(
                f"/api/driver/orders/{order_id}/status",
                headers=headers_a,
                json={"status": "delivered"},
            ).status_code
            == 400
        )
        assert (
            client.put(
                f"/api/driver/orders/{order_id}/status",
                headers=headers_a,
                json={"status": "cancelled"},
            ).status_code
            == 400
        )

        # 10. Advance pending -> confirmed -> processing -> shipped
        for st in ("confirmed", "processing", "shipped"):
            tr = client.put(
                f"/api/driver/orders/{order_id}/status",
                headers=headers_a,
                json={"status": st, "note": f"تحديث تجريبي {st}"},
            )
            assert tr.status_code == 200, tr.text
            assert tr.json()["data"]["status"] == st

        # Add delivery note
        note_resp = client.post(
            f"/api/driver/orders/{order_id}/note",
            headers=headers_a,
            json={"note": "أنا قريب من العنوان"},
        )
        assert note_resp.status_code == 200, note_resp.text

        # 11. COD delivery requires explicit collected_cash_confirmed
        no_cash_confirm = client.put(
            f"/api/driver/orders/{order_id}/status",
            headers=headers_a,
            json={"status": "delivered", "collected_cash_confirmed": False},
        )
        assert no_cash_confirm.status_code == 400

        delivered = client.put(
            f"/api/driver/orders/{order_id}/status",
            headers=headers_a,
            json={"status": "delivered", "collected_cash_confirmed": True, "note": "تم التسليم واستلام المبلغ"},
        )
        assert delivered.status_code == 200, delivered.text
        d_order = delivered.json()["data"]
        assert d_order["status"] == "delivered"
        assert d_order["cod_collected"] is True
        assert float(d_order["cod_amount"]) == 10500.0
        assert float(d_order["driver_delivery_fee"]) == 400.0
        assert d_order["allowed_next_statuses"] == []

        # 12. Cashbox reflects delivered COD order accurately
        cb_resp = client.get("/api/driver/cashbox", headers=headers_a)
        assert cb_resp.status_code == 200, cb_resp.text
        cb = cb_resp.json()["cashbox"]
        assert cb["total_delivered_count"] == 1
        assert cb["cashbox_remaining"] == 10500.0
        assert cb["owed_to_driver_remaining"] == 400.0
        assert cb["net_balance_to_admin"] == 10100.0

        # 13. Admin blocks Captain A -> existing JWT immediately rejected (403)
        blk = client.post(
            f"/api/drivers/{driver_a_id}/account",
            headers=admin_headers,
            json={"is_blocked": True},
        )
        assert blk.status_code == 200, blk.text
        assert client.get("/api/driver/auth/me", headers=headers_a).status_code == 403
        assert client.get("/api/driver/orders", headers=headers_a).status_code == 403

    finally:
        for oid in created_order_ids:
            db.execute("DELETE FROM public.notifications WHERE data->>'order_id' = %s", (oid,))
            db.execute("DELETE FROM public.order_status_history WHERE order_id = %s", (oid,))
            db.execute("DELETE FROM public.inventory_movements WHERE order_id = %s", (oid,))
            db.execute("DELETE FROM public.order_items WHERE order_id = %s", (oid,))
            db.execute("DELETE FROM public.orders WHERE id = %s", (oid,))
        for did in (driver_a_id, driver_b_id):
            if did:
                db.execute("DELETE FROM public.delivery_drivers WHERE id = %s", (did,))
        for uid in (user_a_id, user_b_id):
            if uid:
                db.execute("DELETE FROM public.notifications WHERE user_id = %s", (uid,))
                db.execute("DELETE FROM public.refresh_tokens WHERE user_id = %s", (uid,))
                db.execute("DELETE FROM public.profiles WHERE id = %s", (uid,))
                db.execute("DELETE FROM auth.users WHERE id = %s", (uid,))
        if zone_id:
            db.execute("DELETE FROM public.shipping_zones WHERE id = %s", (zone_id,))


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_national_id_default_password_and_change_flow_e2e() -> None:
    db.ensure_driver_app_schema()
    admin_headers = _admin_headers()
    suffix = uuid.uuid4().hex[:6]
    digits7 = f"{int(suffix, 16) % 9000000 + 1000000}"
    phone_auto = f"71{digits7}"
    nid_auto = f"0504{digits7}"
    phone_legacy = f"70{digits7}"
    nid_legacy = f"0607{digits7}"

    drv_auto_id: str | None = None
    drv_legacy_id: str | None = None
    uid_auto: str | None = None
    uid_legacy: str | None = None

    try:
        # 1. Admin creates driver WITH national_id -> app account auto-created!
        d_resp = client.post(
            "/api/drivers",
            headers=admin_headers,
            json={
                "full_name": f"كابتن هوية {suffix}",
                "phone": phone_auto,
                "national_id": nid_auto,
                "vehicle_type": "motorcycle",
                "is_active": True,
            },
        )
        assert d_resp.status_code == 200, d_resp.text
        d_data = d_resp.json()["data"]
        drv_auto_id = d_data["id"]
        assert d_data["has_app_account"] is True
        assert d_data["must_change_password"] is True
        uid_auto = d_data["user_id"]

        # 2. Captain logs in with phone + national ID (including Arabic-Indic digits)
        login_res = client.post(
            "/api/driver/auth/login",
            json={"identifier": phone_auto, "password": nid_auto},
        )
        assert login_res.status_code == 200, login_res.text
        assert login_res.json()["driver"]["must_change_password"] is True
        hdrs = {"Authorization": f"Bearer {login_res.json()['access_token']}"}

        # 3. Captain changes password from national ID to a custom password
        chg = client.put(
            "/api/driver/auth/password",
            headers=hdrs,
            json={"current_password": nid_auto, "new_password": "CaptainCustom@2026"},
        )
        assert chg.status_code == 200, chg.text
        assert chg.json()["driver"]["must_change_password"] is False
        assert chg.json()["access_token"]
        assert chg.json()["refresh_token"]

        # Old national ID password fails; new password succeeds
        assert client.post("/api/driver/auth/login", json={"identifier": phone_auto, "password": nid_auto}).status_code == 401
        ok_new = client.post("/api/driver/auth/login", json={"identifier": phone_auto, "password": "CaptainCustom@2026"})
        assert ok_new.status_code == 200
        assert ok_new.json()["driver"]["must_change_password"] is False

        # 4. Admin resets password back to National ID
        rst = client.post(
            f"/api/drivers/{drv_auto_id}/account",
            headers=admin_headers,
            json={"use_national_id_as_password": True},
        )
        assert rst.status_code == 200, rst.text
        assert rst.json()["data"]["must_change_password"] is True
        ok_rst = client.post("/api/driver/auth/login", json={"identifier": phone_auto, "password": nid_auto})
        assert ok_rst.status_code == 200
        assert ok_rst.json()["driver"]["must_change_password"] is True

        # 5. Pre-existing unlinked driver row logs in with phone + National ID -> lazy auto-provision!
        raw_drv = db.query_one(
            """
            INSERT INTO public.delivery_drivers (code, full_name, phone, national_id, vehicle_type, is_active)
            VALUES (%s, %s, %s, %s, 'motorcycle', true)
            RETURNING id::text AS id
            """,
            (f"DRV-LEG-{suffix}", f"كابتن قديم {suffix}", phone_legacy, nid_legacy),
        )
        assert raw_drv is not None
        drv_legacy_id = raw_drv["id"]

        # 5a. Block unlinked driver BEFORE first login -> lazy login must be denied (403)
        blk_leg = client.post(
            f"/api/drivers/{drv_legacy_id}/block",
            headers=admin_headers,
            json={"is_blocked": True, "reason": "مخالفة سياسة التوصيل"},
        )
        assert blk_leg.status_code == 200, blk_leg.text
        assert blk_leg.json()["data"]["is_blocked"] is True
        assert blk_leg.json()["data"]["is_active"] is False

        denied_leg = client.post(
            "/api/driver/auth/login",
            json={"identifier": phone_legacy, "password": nid_legacy},
        )
        assert denied_leg.status_code == 403
        assert "مخالفة سياسة التوصيل" in denied_leg.json()["detail"]

        # 5b. Unblock unlinked driver -> lazy login succeeds!
        unblk_leg = client.post(
            f"/api/drivers/{drv_legacy_id}/block",
            headers=admin_headers,
            json={"is_blocked": False},
        )
        assert unblk_leg.status_code == 200, unblk_leg.text
        assert unblk_leg.json()["data"]["is_blocked"] is False
        assert unblk_leg.json()["data"]["is_active"] is True

        lazy_login = client.post(
            "/api/driver/auth/login",
            json={"identifier": phone_legacy, "password": nid_legacy},
        )
        assert lazy_login.status_code == 200, lazy_login.text
        assert lazy_login.json()["driver"]["driver_id"] == drv_legacy_id
        assert lazy_login.json()["driver"]["must_change_password"] is True
        uid_legacy = lazy_login.json()["driver"]["id"]
        leg_hdrs = {"Authorization": f"Bearer {lazy_login.json()['access_token']}"}
        leg_refresh = lazy_login.json()["refresh_token"]

        # 5c. Block linked driver -> revokes JWT, refresh token, and blocks order assignment!
        blk_linked = client.post(
            f"/api/drivers/{drv_legacy_id}/block",
            headers=admin_headers,
            json={"is_blocked": True, "reason": "تأخير متكرر"},
        )
        assert blk_linked.status_code == 200, blk_linked.text
        assert client.get("/api/driver/auth/me", headers=leg_hdrs).status_code == 403
        assert client.post("/api/driver/auth/refresh", json={"refresh_token": leg_refresh}).status_code == 401
        login_after_blk = client.post(
            "/api/driver/auth/login",
            json={"identifier": phone_legacy, "password": nid_legacy},
        )
        assert login_after_blk.status_code == 403
        assert "تأخير متكرر" in login_after_blk.json()["detail"]

        # Cannot reactivate blocked driver via PUT /api/drivers/{id}
        bad_react = client.put(
            f"/api/drivers/{drv_legacy_id}",
            headers=admin_headers,
            json={
                "full_name": f"كابتن قديم {suffix}",
                "phone": phone_legacy,
                "national_id": nid_legacy,
                "is_active": True,
            },
        )
        assert bad_react.status_code == 400

        # Cannot assign order to blocked driver
        ord_res = client.post(
            "/api/orders",
            headers=admin_headers,
            json={
                "customer_name": "عميل حظر",
                "customer_phone": "770999888",
                "governorate": "صنعاء",
                "address_line1": "شارع الستين",
                "payment_method": "cash",
                "items": [{"product_name": "اختبار", "price": 1000, "quantity": 1}],
            },
        )
        assert ord_res.status_code == 200, ord_res.text
        temp_oid = ord_res.json()["data"]["order_id"]
        try:
            bad_assign = client.put(
                f"/api/orders/{temp_oid}/delivery",
                headers=admin_headers,
                json={"driver_id": drv_legacy_id},
            )
            assert bad_assign.status_code == 400
            assert "محظور" in bad_assign.json()["detail"]
        finally:
            db.execute("DELETE FROM public.order_status_history WHERE order_id = %s", (temp_oid,))
            db.execute("DELETE FROM public.order_items WHERE order_id = %s", (temp_oid,))
            db.execute("DELETE FROM public.orders WHERE id = %s", (temp_oid,))
    finally:
        for did in (drv_auto_id, drv_legacy_id):
            if did:
                db.execute("DELETE FROM public.delivery_drivers WHERE id = %s", (did,))
        for uid in (uid_auto, uid_legacy):
            if uid:
                db.execute("DELETE FROM public.refresh_tokens WHERE user_id = %s", (uid,))
                db.execute("DELETE FROM public.profiles WHERE id = %s", (uid,))
                db.execute("DELETE FROM auth.users WHERE id = %s", (uid,))


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_driver_live_tracking_and_trail_e2e() -> None:
    db.ensure_driver_app_schema()
    admin_headers = _admin_headers()
    suffix = uuid.uuid4().hex[:6]
    digits7 = f"{int(suffix, 16) % 9000000 + 1000000}"
    phone = f"73{digits7}"
    nid = f"0708{digits7}"
    driver_id: str | None = None
    user_id: str | None = None
    order_id: str | None = None

    try:
        d_resp = client.post(
            "/api/drivers",
            headers=admin_headers,
            json={
                "full_name": f"كابتن تتبع {suffix}",
                "phone": phone,
                "national_id": nid,
                "vehicle_type": "car",
                "vehicle_plate": f"T-{suffix[:4]}",
                "governorate": "الحديدة",
                "availability_status": "available",
                "is_active": True,
            },
        )
        assert d_resp.status_code == 200, d_resp.text
        driver_id = d_resp.json()["data"]["id"]
        user_id = d_resp.json()["data"]["user_id"]

        login = client.post("/api/driver/auth/login", json={"identifier": phone, "password": nid})
        assert login.status_code == 200, login.text
        drv_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        # Create order with exact destination coords and assign driver
        ord_res = client.post(
            "/api/orders",
            headers=admin_headers,
            json={
                "customer_name": "عميل تتبع",
                "customer_phone": "770123456",
                "governorate": "الحديدة",
                "district": "الحوك",
                "address_line1": "شارع صنعاء",
                "latitude": 14.8020,
                "longitude": 42.9610,
                "payment_method": "cash",
                "items": [{"product_name": "طلب تتبع", "price": 5000, "quantity": 1}],
            },
        )
        assert ord_res.status_code == 200, ord_res.text
        order_id = ord_res.json()["data"]["order_id"]
        assert client.put(
            f"/api/orders/{order_id}/delivery",
            headers=admin_headers,
            json={"driver_id": driver_id},
        ).status_code == 200
        assert client.put(
            f"/api/orders/{order_id}/status",
            headers=admin_headers,
            json={"status": "confirmed"},
        ).status_code == 200
        assert client.put(
            f"/api/orders/{order_id}/status",
            headers=admin_headers,
            json={"status": "processing"},
        ).status_code == 200
        assert client.put(
            f"/api/orders/{order_id}/status",
            headers=admin_headers,
            json={"status": "shipped"},
        ).status_code == 200

        # Push initial real telemetry + mock alert ping from driver app
        loc1 = client.put(
            "/api/driver/profile/location",
            headers=drv_headers,
            json={
                "latitude": 14.7978,
                "longitude": 42.9545,
                "speed_kmh": 32.5,
                "heading": 120.0,
                "accuracy_m": 8.0,
                "battery_pct": 84,
                "is_mock": False,
                "order_id": order_id,
            },
        )
        assert loc1.status_code == 200, loc1.text
        assert loc1.json()["logged"] is True

        # Stationary duplicate within 25s & 12m must be throttled
        loc_dup = client.put(
            "/api/driver/profile/location",
            headers=drv_headers,
            json={
                "latitude": 14.79781,
                "longitude": 42.95451,
                "speed_kmh": 0.0,
                "is_mock": False,
                "order_id": order_id,
            },
        )
        assert loc_dup.status_code == 200
        assert loc_dup.json()["logged"] is False

        # Significant move + mock GPS flag should log and trigger alert
        loc2 = client.put(
            "/api/driver/profile/location",
            headers=drv_headers,
            json={
                "latitude": 14.8005,
                "longitude": 42.9585,
                "speed_kmh": 41.0,
                "heading": 48.0,
                "accuracy_m": 6.0,
                "battery_pct": 82,
                "is_mock": True,
                "order_id": order_id,
            },
        )
        assert loc2.status_code == 200
        assert loc2.json()["logged"] is True

        # Seed an earlier stop cluster (2 points, 5 min apart within 10m) to verify stop detection
        db.execute(
            """
            INSERT INTO public.driver_location_logs (driver_id, latitude, longitude, speed_kmh, recorded_at)
            VALUES
              (%s, 14.7900, 42.9500, 0, NOW() - INTERVAL '40 minutes'),
              (%s, 14.79005, 42.95005, 0, NOW() - INTERVAL '35 minutes')
            """,
            (driver_id, driver_id),
        )

        # Driver token must be rejected from admin tracking endpoints
        assert client.get("/api/drivers/tracking/live", headers=drv_headers).status_code == 403
        assert client.get(f"/api/drivers/tracking/{driver_id}/trail", headers=drv_headers).status_code == 403

        # Admin live tracking endpoint returns distance, ETA, live state, and mock alert
        live = client.get(
            f"/api/drivers/tracking/live?search={suffix}",
            headers=admin_headers,
        )
        assert live.status_code == 200, live.text
        live_body = live.json()
        assert live_body["summary"]["mock_location_alerts"] >= 1
        assert len(live_body["data"]) == 1
        item = live_body["data"][0]
        assert item["tracking_state"] == "live"
        assert item["has_gps"] is True
        assert item["is_mock_location"] is True
        assert item["last_battery_pct"] == 82
        assert item["out_for_delivery_count"] == 1
        assert item["next_order"]["order_number"] is not None
        assert item["next_order"]["distance_km"] is not None
        assert item["next_order"]["eta_minutes"] >= 1

        # Trail endpoint computes distance, speed stats, and detects the 5-min stop
        trail = client.get(
            f"/api/drivers/tracking/{driver_id}/trail?hours=2",
            headers=admin_headers,
        )
        assert trail.status_code == 200, trail.text
        t_body = trail.json()
        assert t_body["stats"]["total_points"] == 4
        assert t_body["stats"]["total_distance_km"] > 0.5
        assert t_body["stats"]["max_speed_kmh"] == 41.0
        assert t_body["stats"]["mock_points_count"] == 1
        assert t_body["stats"]["stops_count"] >= 1
        assert t_body["stops"][0]["duration_minutes"] >= 4.9
    finally:
        if order_id:
            db.execute("DELETE FROM public.order_status_history WHERE order_id = %s", (order_id,))
            db.execute("DELETE FROM public.order_items WHERE order_id = %s", (order_id,))
            db.execute("DELETE FROM public.orders WHERE id = %s", (order_id,))
        if driver_id:
            db.execute("DELETE FROM public.driver_location_logs WHERE driver_id = %s", (driver_id,))
            db.execute("DELETE FROM public.delivery_drivers WHERE id = %s", (driver_id,))
        if user_id:
            db.execute("DELETE FROM public.refresh_tokens WHERE user_id = %s", (user_id,))
            db.execute("DELETE FROM public.profiles WHERE id = %s", (user_id,))
            db.execute("DELETE FROM auth.users WHERE id = %s", (user_id,))
