"""Comprehensive unit & PostgreSQL E2E tests for Delivery Drivers, Variable Split Pricing & COD Cash Box."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from backend.db import db
from backend.helpers import compute_delivery_fee_split
from backend.security import StaffPrincipal, create_access_token
from server import app

client = TestClient(app)


def _headers_for_role(role: str = "super_admin") -> dict[str, str]:
    row = db.query_one(
        "SELECT id, email, full_name, role FROM public.profiles WHERE role = %s LIMIT 1",
        (role,),
    )
    if row:
        principal = StaffPrincipal(
            id=str(row["id"]),
            email=row["email"] or f"{role}@tstore.com",
            full_name=row["full_name"] or role,
            role=role,
            phone=None,
            avatar_url=None,
            is_blocked=False,
        )
    else:
        admin = db.query_one(
            "SELECT id, email, full_name FROM public.profiles WHERE role = 'super_admin' LIMIT 1"
        )
        assert admin is not None
        principal = StaffPrincipal(
            id=str(admin["id"]),
            email=admin["email"] or f"{role}@tstore.com",
            full_name=f"Synthetic {role}",
            role=role,
            phone=None,
            avatar_url=None,
            is_blocked=False,
        )
    return {"Authorization": f"Bearer {create_access_token(principal)}"}


def test_compute_delivery_fee_split_rules() -> None:
    # 1. Exact user example: 500 YER at default 80% -> 400 driver / 100 admin
    s1 = compute_delivery_fee_split(500, default_driver_percent=80)
    assert s1["driver_delivery_fee"] == 400.0
    assert s1["platform_delivery_fee"] == 100.0
    assert s1["driver_fee_percent"] == 80.0
    assert s1["platform_fee_percent"] == 20.0
    assert s1["split_source"] == "global_default"

    # 2. Variable global percentage: 500 YER at 70% -> 350 driver / 150 admin
    s2 = compute_delivery_fee_split(500, default_driver_percent=70)
    assert s2["driver_delivery_fee"] == 350.0
    assert s2["platform_delivery_fee"] == 150.0

    # 3. Zone fixed override beats global default
    s3 = compute_delivery_fee_split(
        500,
        zone_mode="fixed",
        zone_value=420,
        default_driver_percent=80,
    )
    assert s3["driver_delivery_fee"] == 420.0
    assert s3["platform_delivery_fee"] == 80.0
    assert s3["split_source"] == "shipping_zone"

    # 4. Driver custom override beats zone split
    s4 = compute_delivery_fee_split(
        500,
        driver_mode="fixed",
        driver_value=350,
        zone_mode="fixed",
        zone_value=420,
        default_driver_percent=80,
    )
    assert s4["driver_delivery_fee"] == 350.0
    assert s4["platform_delivery_fee"] == 150.0
    assert s4["split_source"] == "driver_override"

    # 5. Per-order explicit override beats everything (even on free shipping)
    s5 = compute_delivery_fee_split(0, explicit_driver_fee=400)
    assert s5["driver_delivery_fee"] == 400.0
    assert s5["platform_delivery_fee"] == 0.0
    assert s5["split_source"] == "order_override"


def test_drivers_ui_and_assets_contracts() -> None:
    root = client.get("/")
    assert root.status_code == 200
    html = root.text
    assert "/static/js/app.js?v=20261218_11" in html
    assert 'id="cashboxDriverLookupInput"' in html
    assert 'id="singleDriverCashboxWorkspace"' in html
    assert "selectCashboxDriver(" in html
    assert "openDriverCashboxPage(" in html
    assert "availableGovernorates(driverForm.governorate)" in html
    assert "availableDistrictsFor(driverForm.governorate, driverForm.district)" in html
    assert "setActiveTab('drivers')" in html
    assert "setActiveTab('driver_cashboxes')" in html
    assert 'id="driversDirectorySection"' in html
    assert 'id="driverCashboxesSection"' in html
    assert "saveDeliverySplitPolicy()" in html
    assert "openDriverModal(" in html
    assert "openDriverReport(" in html
    assert "openSettlementModal(" in html
    assert "submitDriverSettlement()" in html
    assert "transfersFilter.search" in html
    assert "transfersFilter.driver_id" in html
    assert "paymentsDriversSearch" in html
    assert "openCashboxTxModal(" in html
    assert "submitCashboxTx()" in html
    assert "rep-drivers" in html


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_drivers_split_cod_cashbox_and_eod_settlement_e2e() -> None:
    admin_headers = _headers_for_role("super_admin")
    suffix = uuid.uuid4().hex[:6]
    test_gov = f"محافظة-اختبار-{suffix}"
    zone_id: str | None = None
    driver_id: str | None = None
    created_order_ids: list[str] = []
    original_split = client.get("/api/drivers/pricing-split", headers=admin_headers).json()["data"]["driver_share_percent"]

    try:
        # 1. Variable global delivery pricing split
        upd_split = client.put(
            "/api/drivers/pricing-split",
            headers=admin_headers,
            json={"driver_share_percent": 75},
        )
        assert upd_split.status_code == 200, upd_split.text
        assert upd_split.json()["data"]["driver_share_percent"] == 75.0
        assert upd_split.json()["data"]["platform_share_percent"] == 25.0
        assert upd_split.json()["data"]["sample_500"]["driver_delivery_fee"] == 375.0
        assert upd_split.json()["data"]["sample_500"]["platform_delivery_fee"] == 125.0

        # Restore to 80/20 for testing
        assert client.put(
            "/api/drivers/pricing-split",
            headers=admin_headers,
            json={"driver_share_percent": 80},
        ).status_code == 200

        # 2. Shipping zone with variable split: 500 YER -> 400 driver / 100 admin
        bad_zone = client.post(
            "/api/shipping/zones",
            headers=admin_headers,
            json={
                "governorate": test_gov,
                "shipping_fee": 500,
                "driver_share_type": "fixed",
                "driver_share_value": 600,  # exceeds shipping_fee
            },
        )
        assert bad_zone.status_code == 400

        z_resp = client.post(
            "/api/shipping/zones",
            headers=admin_headers,
            json={
                "governorate": test_gov,
                "district": "المركز",
                "shipping_fee": 500,
                "driver_share_type": "fixed",
                "driver_share_value": 400,
                "estimated_days_min": 1,
                "estimated_days_max": 2,
                "is_active": True,
            },
        )
        assert z_resp.status_code == 200, z_resp.text
        z_data = z_resp.json()["data"]
        zone_id = z_data["id"]
        assert z_data["driver_fee_preview"] == 400.0
        assert z_data["platform_fee_preview"] == 100.0
        assert z_data["effective_driver_percent"] == 80.0

        # 3. Create Delivery Driver
        d_resp = client.post(
            "/api/drivers",
            headers=admin_headers,
            json={
                "full_name": f"كابتن أحمد {suffix}",
                "phone": "771234567",
                "vehicle_type": "motorcycle",
                "vehicle_plate": "صنعاء-1234",
                "governorate": test_gov,
                "commission_mode": "inherit",
                "is_active": True,
            },
        )
        assert d_resp.status_code == 200, d_resp.text
        drv = d_resp.json()["data"]
        driver_id = drv["id"]
        assert drv["code"].startswith("DRV-")

        # 4. Create 2 orders: Order 1 = Cash (COD) 10,000 + 500 = 10,500; Order 2 = Kuraimi (Prepaid) 6,000 + 500 = 6,500
        def make_order(method: str, price: float) -> str:
            resp = client.post(
                "/api/orders",
                headers=admin_headers,
                json={
                    "customer_name": f"عميل {suffix}",
                    "customer_phone": "770000111",
                    "governorate": test_gov,
                    "district": "المركز",
                    "address_line1": "شارع الستين",
                    "payment_method": method,
                    "source": "whatsapp",
                    "items": [{"product_name": "منتج اختبار", "price": price, "quantity": 1}],
                },
            )
            assert resp.status_code == 200, resp.text
            oid = resp.json()["data"]["order_id"]
            created_order_ids.append(oid)
            return oid

        cod_order_id = make_order("cash", 10000)
        prepaid_order_id = make_order("kuraimi", 6000)

        # 5. Assign driver to both orders and verify automatic 400 / 100 split
        for oid in (cod_order_id, prepaid_order_id):
            assign = client.put(
                f"/api/orders/{oid}/delivery",
                headers=admin_headers,
                json={"driver_id": driver_id},
            )
            assert assign.status_code == 200, assign.text
            odata = assign.json()["data"]
            assert odata["driver_id"] == driver_id
            assert odata["assigned_driver_name"] == f"كابتن أحمد {suffix}"
            assert float(odata["driver_delivery_fee"]) == 400.0
            assert float(odata["platform_delivery_fee"]) == 100.0

            # Deliver through state machine
            for st in ("confirmed", "processing", "shipped", "delivered"):
                tr = client.put(
                    f"/api/orders/{oid}/status",
                    headers=admin_headers,
                    json={"status": st},
                )
                assert tr.status_code == 200, tr.text

        # 6. Check Driver Detailed Report & COD Cash Box math
        rep = client.get(f"/api/drivers/{driver_id}/report", headers=admin_headers)
        assert rep.status_code == 200, rep.text
        rj = rep.json()
        cb = rj["cashbox"]
        assert cb["unsettled_orders_count"] == 2
        assert cb["unsettled_cod_orders_count"] == 1
        assert cb["unsettled_prepaid_orders_count"] == 1
        assert cb["unsettled_shipping_fees"] == 1000.0
        assert cb["unsettled_driver_earnings"] == 800.0
        assert cb["unsettled_platform_share"] == 200.0
        assert cb["unsettled_cod_cashbox"] == 10500.0
        assert cb["net_handover_to_admin"] == 9700.0  # 10,500 COD - 800 driver earnings
        assert cb["gross_handover_to_admin"] == 10500.0

        # Cannot delete driver while unsettled orders sit in Cash Box
        del_blocked = client.delete(f"/api/drivers/{driver_id}", headers=admin_headers)
        assert del_blocked.status_code == 400

        # Executive Report includes drivers section
        exec_rep = client.get("/api/reports/comprehensive?days=7", headers=admin_headers)
        assert exec_rep.status_code == 200
        drivers_sec = exec_rep.json()["sections"]["drivers"]
        drv_row = next(r for r in drivers_sec["by_driver"] if r["id"] == driver_id)
        assert drv_row["delivered_orders"] == 2
        assert float(drv_row["driver_earnings"]) == 800.0
        assert float(drv_row["platform_share"]) == 200.0
        assert float(drv_row["unsettled_cod_cashbox"]) == 10500.0

        # 7. End-of-Day Cash Box Settlement (net_deduct: 10,500 - 800 = 9,700)
        stl = client.post(
            f"/api/drivers/{driver_id}/settlements",
            headers=admin_headers,
            json={
                "settlement_mode": "net_deduct",
                "actual_cash_received": 9700,
                "notes": "تسليم عهدة آخر اليوم",
            },
        )
        assert stl.status_code == 200, stl.text
        stl_data = stl.json()["data"]
        assert stl_data["reference_no"].startswith("STL-")
        assert stl_data["orders_count"] == 2
        assert stl_data["cod_orders_count"] == 1
        assert float(stl_data["cod_collected_total"]) == 10500.0
        assert float(stl_data["driver_earnings_total"]) == 800.0
        assert float(stl_data["platform_share_total"]) == 200.0
        assert float(stl_data["net_handover_to_admin"]) == 9700.0
        assert float(stl_data["actual_cash_received"]) == 9700.0
        assert float(stl_data["variance_amount"]) == 0.0

        # COD order automatically marked paid & settled
        cod_detail = client.get(f"/api/orders/{cod_order_id}", headers=admin_headers).json()["data"]
        assert cod_detail["driver_settled"] is True
        assert cod_detail["payment_status"] == "paid"

        # Cannot alter driver fee after settlement
        locked_edit = client.put(
            f"/api/orders/{cod_order_id}/delivery",
            headers=admin_headers,
            json={"driver_delivery_fee": 450},
        )
        assert locked_edit.status_code == 400

        # Cash box is now cleanly 0; second settlement attempt returns 400
        rep_after = client.get(f"/api/drivers/{driver_id}/report", headers=admin_headers).json()
        assert rep_after["cashbox"]["unsettled_orders_count"] == 0
        assert rep_after["cashbox"]["unsettled_cod_cashbox"] == 0.0
        assert len(rep_after["settlements"]) == 1

        double_stl = client.post(
            f"/api/drivers/{driver_id}/settlements",
            headers=admin_headers,
            json={"settlement_mode": "net_deduct"},
        )
        assert double_stl.status_code == 400

    finally:
        # Clean up in FK-safe order & restore original default split
        client.put(
            "/api/drivers/pricing-split",
            headers=admin_headers,
            json={"driver_share_percent": original_split},
        )
        for oid in created_order_ids:
            db.execute("UPDATE public.orders SET driver_settlement_id = NULL, driver_id = NULL WHERE id = %s", (oid,))
            db.execute("DELETE FROM public.orders WHERE id = %s", (oid,))
        if driver_id:
            db.execute("DELETE FROM public.driver_cashbox_transactions WHERE driver_id = %s", (driver_id,))
            db.execute("DELETE FROM public.driver_settlements WHERE driver_id = %s", (driver_id,))
            db.execute("DELETE FROM public.delivery_drivers WHERE id = %s", (driver_id,))
        if zone_id:
            db.execute("DELETE FROM public.shipping_zones WHERE id = %s", (zone_id,))


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_payments_search_and_driver_filter_e2e() -> None:
    admin_headers = _headers_for_role("super_admin")
    suffix = uuid.uuid4().hex[:6]
    test_gov = f"محافظة-بحث-{suffix}"
    zone_id: str | None = None
    driver_id: str | None = None
    created_order_ids: list[str] = []

    try:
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

        driver_name = f"كابتن بحث {suffix}"
        d_resp = client.post(
            "/api/drivers",
            headers=admin_headers,
            json={
                "full_name": driver_name,
                "phone": f"772{suffix[:6]}",
                "vehicle_type": "motorcycle",
                "governorate": test_gov,
                "commission_mode": "inherit",
                "is_active": True,
            },
        )
        assert d_resp.status_code == 200, d_resp.text
        driver_id = d_resp.json()["data"]["id"]

        unique_ref = f"KRM-REF-{suffix.upper()}"
        unique_phone = f"7799{suffix[:5]}"
        o1 = client.post(
            "/api/orders",
            headers=admin_headers,
            json={
                "customer_name": f"عميل كاش {suffix}",
                "customer_phone": unique_phone,
                "governorate": test_gov,
                "district": "المركز",
                "address_line1": "شارع الزبيري",
                "payment_method": "cash",
                "source": "whatsapp",
                "items": [{"product_name": "منتج بحث 1", "price": 8000, "quantity": 1}],
            },
        )
        assert o1.status_code == 200, o1.text
        o1_id = o1.json()["data"]["order_id"]
        o1_num = o1.json()["data"]["order_number"]
        created_order_ids.append(o1_id)

        o2 = client.post(
            "/api/orders",
            headers=admin_headers,
            json={
                "customer_name": f"عميل كريمي {suffix}",
                "customer_phone": "771112233",
                "governorate": test_gov,
                "district": "المركز",
                "address_line1": "شارع حدة",
                "payment_method": "kuraimi",
                "payment_reference": unique_ref,
                "source": "whatsapp",
                "items": [{"product_name": "منتج بحث 2", "price": 5000, "quantity": 1}],
            },
        )
        assert o2.status_code == 200, o2.text
        o2_id = o2.json()["data"]["order_id"]
        created_order_ids.append(o2_id)

        for oid in created_order_ids:
            assert client.put(
                f"/api/orders/{oid}/delivery",
                headers=admin_headers,
                json={"driver_id": driver_id},
            ).status_code == 200

        # Search by order number
        r_num = client.get(f"/api/payments/transfers?search={o1_num}", headers=admin_headers)
        assert r_num.status_code == 200, r_num.text
        rows_num = r_num.json()["data"]
        assert len(rows_num) == 1
        assert rows_num[0]["id"] == o1_id
        assert rows_num[0]["driver_id"] == driver_id
        assert rows_num[0]["driver_full_name"] == driver_name
        assert float(rows_num[0]["driver_delivery_fee"]) == 400.0

        # Search by Kuraimi payment reference
        r_ref = client.get(f"/api/payments/transfers?search={unique_ref}", headers=admin_headers)
        assert r_ref.status_code == 200, r_ref.text
        rows_ref = r_ref.json()["data"]
        assert len(rows_ref) == 1
        assert rows_ref[0]["id"] == o2_id

        # Search by driver name
        r_drv = client.get(f"/api/payments/transfers?search={driver_name}", headers=admin_headers)
        assert r_drv.status_code == 200, r_drv.text
        assert {row["id"] for row in r_drv.json()["data"]} == {o1_id, o2_id}

        # Filter by driver_id
        r_filter = client.get(f"/api/payments/transfers?driver_id={driver_id}", headers=admin_headers)
        assert r_filter.status_code == 200, r_filter.text
        assert {row["id"] for row in r_filter.json()["data"]} == {o1_id, o2_id}
    finally:
        for oid in created_order_ids:
            db.execute("UPDATE public.orders SET driver_settlement_id = NULL, driver_id = NULL WHERE id = %s", (oid,))
            db.execute("DELETE FROM public.orders WHERE id = %s", (oid,))
        if driver_id:
            db.execute("DELETE FROM public.driver_cashbox_transactions WHERE driver_id = %s", (driver_id,))
            db.execute("DELETE FROM public.driver_settlements WHERE driver_id = %s", (driver_id,))
            db.execute("DELETE FROM public.delivery_drivers WHERE id = %s", (driver_id,))
        if zone_id:
            db.execute("DELETE FROM public.shipping_zones WHERE id = %s", (zone_id,))


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_driver_cashbox_partial_remittance_kuraimi_owed_and_payouts_e2e() -> None:
    admin_headers = _headers_for_role("super_admin")
    suffix = uuid.uuid4().hex[:6]
    test_gov = f"محافظة-صندوق-{suffix}"
    zone_id: str | None = None
    driver_ids: list[str] = []
    created_order_ids: list[str] = []

    def make_delivered_order(drv_id: str, method: str, price: float) -> str:
        resp = client.post(
            "/api/orders",
            headers=admin_headers,
            json={
                "customer_name": f"عميل صندوق {suffix}",
                "customer_phone": "770123456",
                "governorate": test_gov,
                "district": "المركز",
                "address_line1": "شارع تعز",
                "payment_method": method,
                "source": "whatsapp",
                "items": [{"product_name": "منتج صندوق", "price": price, "quantity": 1}],
            },
        )
        assert resp.status_code == 200, resp.text
        oid = resp.json()["data"]["order_id"]
        created_order_ids.append(oid)
        assert client.put(
            f"/api/orders/{oid}/delivery",
            headers=admin_headers,
            json={"driver_id": drv_id},
        ).status_code == 200
        for st in ("confirmed", "processing", "shipped", "delivered"):
            assert client.put(
                f"/api/orders/{oid}/status",
                headers=admin_headers,
                json={"status": st},
            ).status_code == 200
        return oid

    try:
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

        def create_driver(label: str) -> str:
            r = client.post(
                "/api/drivers",
                headers=admin_headers,
                json={
                    "full_name": f"{label} {suffix}",
                    "phone": f"773{uuid.uuid4().hex[:6]}",
                    "vehicle_type": "motorcycle",
                    "governorate": test_gov,
                    "commission_mode": "inherit",
                    "is_active": True,
                },
            )
            assert r.status_code == 200, r.text
            did = r.json()["data"]["id"]
            driver_ids.append(did)
            return did

        # --- Scenario A: Mixed Cash + Kuraimi with partial remittance before EOD ---
        drv_a = create_driver("كابتن أ")
        make_delivered_order(drv_a, "cash", 10000)     # Total 10,500 COD, earn 400
        make_delivered_order(drv_a, "kuraimi", 6000)   # Total 6,500 Kuraimi (0 COD), earn 400

        rep_a1 = client.get(f"/api/drivers/{drv_a}/report", headers=admin_headers).json()
        cb_a1 = rep_a1["cashbox"]
        assert cb_a1["lifetime_cod_in"] == 10500.0
        assert cb_a1["lifetime_cod_earnings"] == 400.0
        assert cb_a1["lifetime_prepaid_earnings"] == 400.0
        assert cb_a1["lifetime_total_earnings"] == 800.0
        assert cb_a1["total_cash_paid_by_driver"] == 0.0
        assert cb_a1["cashbox_remaining"] == 10500.0
        assert cb_a1["owed_to_driver_remaining"] == 800.0
        assert cb_a1["net_balance_to_admin"] == 9700.0

        # Captain remits 5,000 partial cash mid-day
        rem_a = client.post(
            f"/api/drivers/{drv_a}/cashbox/transactions",
            headers=admin_headers,
            json={
                "tx_type": "driver_remittance",
                "amount": 5000,
                "payment_method": "cash",
                "notes": "تسديد دفعة أولى من الكاش",
            },
        )
        assert rem_a.status_code == 200, rem_a.text
        assert rem_a.json()["data"]["reference_no"].startswith("REM-")
        cb_a2 = rem_a.json()["cashbox"]
        assert cb_a2["total_cash_paid_by_driver"] == 5000.0
        assert cb_a2["cashbox_remaining"] == 5500.0
        assert cb_a2["owed_to_driver_remaining"] == 800.0
        assert cb_a2["net_balance_to_admin"] == 4700.0

        # Drivers list matches live cashbox balances
        list_a = client.get(f"/api/drivers?search={suffix}", headers=admin_headers).json()["data"]
        row_a = next(r for r in list_a if r["id"] == drv_a)
        assert float(row_a["lifetime_cod_in"]) == 10500.0
        assert float(row_a["total_cash_paid_by_driver"]) == 5000.0
        assert float(row_a["cashbox_remaining"]) == 5500.0
        assert float(row_a["owed_to_driver_remaining"]) == 800.0
        assert float(row_a["net_balance_to_admin"]) == 4700.0

        # EOD net_deduct settlement respects the 5,000 already paid (expects 4,700 not 9,700!)
        stl_a = client.post(
            f"/api/drivers/{drv_a}/settlements",
            headers=admin_headers,
            json={"settlement_mode": "net_deduct", "actual_cash_received": 4700},
        )
        assert stl_a.status_code == 200, stl_a.text
        stl_a_data = stl_a.json()["data"]
        assert float(stl_a_data["net_handover_to_admin"]) == 4700.0
        assert float(stl_a_data["variance_amount"]) == 0.0
        cb_a3 = stl_a_data["cashbox_after"]
        assert cb_a3["cashbox_remaining"] == 0.0
        assert cb_a3["owed_to_driver_remaining"] == 0.0
        assert cb_a3["net_balance_to_admin"] == 0.0
        assert cb_a3["total_cash_paid_by_driver"] == 9700.0
        assert cb_a3["total_earnings_offset"] == 800.0

        # --- Scenario B: Kuraimi/Wallet-only captain owed by Management ---
        drv_b = create_driver("كابتن ب")
        make_delivered_order(drv_b, "kuraimi", 7000)   # 0 COD, earn 400
        make_delivered_order(drv_b, "one_cash", 9000)  # 0 COD, earn 400

        cb_b1 = client.get(f"/api/drivers/{drv_b}/report", headers=admin_headers).json()["cashbox"]
        assert cb_b1["lifetime_cod_in"] == 0.0
        assert cb_b1["cashbox_remaining"] == 0.0
        assert cb_b1["lifetime_prepaid_earnings"] == 800.0
        assert cb_b1["owed_to_driver_remaining"] == 800.0
        assert cb_b1["net_balance_to_admin"] == -800.0

        # Admin pays 500 via Kuraimi transfer
        pay_b1 = client.post(
            f"/api/drivers/{drv_b}/cashbox/transactions",
            headers=admin_headers,
            json={
                "tx_type": "admin_payout",
                "amount": 500,
                "payment_method": "kuraimi",
                "payment_reference": "KRM-PAY-001",
                "notes": "صرف جزء من مستحقات الكريمي",
            },
        )
        assert pay_b1.status_code == 200, pay_b1.text
        assert pay_b1.json()["data"]["reference_no"].startswith("PAY-")
        assert pay_b1.json()["cashbox"]["total_cash_paid_to_driver"] == 500.0
        assert pay_b1.json()["cashbox"]["owed_to_driver_remaining"] == 300.0
        assert pay_b1.json()["cashbox"]["net_balance_to_admin"] == -300.0

        # Admin pays remaining 300 cash
        pay_b2 = client.post(
            f"/api/drivers/{drv_b}/cashbox/transactions",
            headers=admin_headers,
            json={"tx_type": "admin_payout", "amount": 300, "payment_method": "cash"},
        )
        assert pay_b2.status_code == 200, pay_b2.text
        assert pay_b2.json()["cashbox"]["total_cash_paid_to_driver"] == 800.0
        assert pay_b2.json()["cashbox"]["owed_to_driver_remaining"] == 0.0
        assert pay_b2.json()["cashbox"]["net_balance_to_admin"] == 0.0

        tx_list_b = client.get(f"/api/drivers/{drv_b}/cashbox/transactions", headers=admin_headers)
        assert tx_list_b.status_code == 200
        assert len(tx_list_b.json()["data"]) == 2
        assert any(t["payment_reference"] == "KRM-PAY-001" for t in tx_list_b.json()["data"])

        # --- Scenario C: Gross handover with deferred driver earnings ---
        drv_c = create_driver("كابتن ج")
        make_delivered_order(drv_c, "cash", 10000)  # 10,500 COD, earn 400

        stl_c = client.post(
            f"/api/drivers/{drv_c}/settlements",
            headers=admin_headers,
            json={
                "settlement_mode": "gross_handover",
                "pay_driver_earnings_now": False,
                "actual_cash_received": 10500,
            },
        )
        assert stl_c.status_code == 200, stl_c.text
        cb_c1 = stl_c.json()["data"]["cashbox_after"]
        assert cb_c1["cashbox_remaining"] == 0.0
        assert cb_c1["total_cash_paid_by_driver"] == 10500.0
        assert cb_c1["owed_to_driver_remaining"] == 400.0
        assert cb_c1["net_balance_to_admin"] == -400.0

        pay_c = client.post(
            f"/api/drivers/{drv_c}/cashbox/transactions",
            headers=admin_headers,
            json={"tx_type": "admin_payout", "amount": 400, "payment_method": "cash"},
        )
        assert pay_c.status_code == 200, pay_c.text
        assert pay_c.json()["cashbox"]["cashbox_remaining"] == 0.0
        assert pay_c.json()["cashbox"]["owed_to_driver_remaining"] == 0.0
        assert pay_c.json()["cashbox"]["net_balance_to_admin"] == 0.0
    finally:
        for oid in created_order_ids:
            db.execute("UPDATE public.orders SET driver_settlement_id = NULL, driver_id = NULL WHERE id = %s", (oid,))
            db.execute("DELETE FROM public.orders WHERE id = %s", (oid,))
        for did in driver_ids:
            db.execute("DELETE FROM public.driver_cashbox_transactions WHERE driver_id = %s", (did,))
            db.execute("DELETE FROM public.driver_settlements WHERE driver_id = %s", (did,))
            db.execute("DELETE FROM public.delivery_drivers WHERE id = %s", (did,))
        if zone_id:
            db.execute("DELETE FROM public.shipping_zones WHERE id = %s", (zone_id,))
