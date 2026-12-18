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
    assert "/static/js/app.js?v=20261218_2" in html
    assert "setActiveTab('drivers')" in html
    assert "saveDeliverySplitPolicy()" in html
    assert "openDriverModal(" in html
    assert "openDriverReport(" in html
    assert "openSettlementModal(" in html
    assert "submitDriverSettlement()" in html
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
            db.execute("DELETE FROM public.driver_settlements WHERE driver_id = %s", (driver_id,))
            db.execute("DELETE FROM public.delivery_drivers WHERE id = %s", (driver_id,))
        if zone_id:
            db.execute("DELETE FROM public.shipping_zones WHERE id = %s", (zone_id,))
