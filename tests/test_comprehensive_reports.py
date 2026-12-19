"""Comprehensive tests for Unified Executive Reports API, RBAC filtering, Print CSS & UI."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from backend.db import db
from backend.security import StaffPrincipal, create_access_token
from server import app

BASE_DIR = Path(__file__).resolve().parent.parent
client = TestClient(app)


def _make_principal(role: str, uid: str = "00000000-0000-0000-0000-000000000088") -> StaffPrincipal:
    return StaffPrincipal(
        id=uid,
        email=f"{role}@shanza.ye",
        full_name=f"Test {role}",
        phone="770000000",
        avatar_url=None,
        role=role,
        is_blocked=False,
    )


def _auth_header(role: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(_make_principal(role))}"}


def test_reports_requires_authentication() -> None:
    resp = client.get("/api/reports/comprehensive")
    assert resp.status_code == 401


def test_reports_invalid_dates_rejected() -> None:
    with patch("backend.security.load_staff_profile", side_effect=lambda uid, **_: _make_principal("super_admin", uid)):
        bad_fmt = client.get("/api/reports/comprehensive?from_date=not-a-date", headers=_auth_header("super_admin"))
        assert bad_fmt.status_code == 400

        reversed_range = client.get(
            "/api/reports/comprehensive?from_date=2026-12-20&to_date=2026-12-10",
            headers=_auth_header("super_admin"),
        )
        assert reversed_range.status_code == 400


def test_reports_rbac_enforced_across_staff_roles() -> None:
    seen_sql: list[str] = []

    def _fake_query(sql: str, params=None, actor_id=None):
        seen_sql.append(sql)
        if "FROM public.store_settings" in sql:
            return [
                {"key": "store_identity", "value": {"name_ar": "متجر شانزا", "name_en": "SHANZA", "tagline": "متجر شامل", "address": "صنعاء", "website": "https://shanza.ye"}},
                {"key": "whatsapp_support", "value": {"phone": "967733271647"}},
            ]
        return []

    def _fake_query_one(sql: str, params=None, actor_id=None):
        seen_sql.append(sql)
        if "FROM public.orders" in sql:
            return {
                "total_orders": 12,
                "valid_orders": 10,
                "delivered_orders": 8,
                "cancelled_orders": 1,
                "refunded_orders": 1,
                "pending_orders": 2,
                "awaiting_verification": 1,
                "gross_revenue": 150000,
                "subtotal_revenue": 140000,
                "shipping_collected": 15000,
                "discounts_granted": 5000,
                "lost_revenue": 12000,
                "avg_order_value": 15000,
            }
        if "FROM public.order_items oi" in sql:
            return {"total_cogs": 90000, "estimated_profit": 60000}
        return {}

    with (
        patch("backend.security.load_staff_profile", side_effect=lambda uid, **_: _make_principal("super_admin", uid)),
        patch("backend.routers.reports.db.query", side_effect=_fake_query),
        patch("backend.routers.reports.db.query_one", side_effect=_fake_query_one),
    ):
        admin_resp = client.get("/api/reports/comprehensive?days=30", headers=_auth_header("super_admin"))

    assert admin_resp.status_code == 200
    assert "no-store" in (admin_resp.headers.get("cache-control") or "")
    admin_json = admin_resp.json()
    assert admin_json["success"] is True
    assert admin_json["letterhead"]["logo_url"] == "/static/logos/shanza-splash-logo.png"
    assert admin_json["letterhead"]["name_ar"] == "متجر شانزا"
    expected_sections = {
        "executive",
        "orders",
        "payments",
        "shipping",
        "catalog",
        "inventory",
        "marketing",
        "customers",
        "reviews",
        "support",
        "notifications",
        "governance",
    }
    assert expected_sections.issubset(set(admin_json["sections"].keys()))
    exec_sec = admin_json["sections"]["executive"]
    assert exec_sec["profit_visible"] is True
    assert exec_sec["estimated_profit"] == 60000.0
    assert exec_sec["total_cogs"] == 90000.0
    assert exec_sec["profit_margin_pct"] == 40.0

    # Warehouse staff MUST NOT receive sensitive profit/COGS, CRM customers, marketing, or staff/audit logs
    with (
        patch("backend.security.load_staff_profile", side_effect=lambda uid, **_: _make_principal("warehouse_staff", uid)),
        patch("backend.routers.reports.db.query", side_effect=_fake_query),
        patch("backend.routers.reports.db.query_one", side_effect=_fake_query_one),
    ):
        wh_resp = client.get("/api/reports/comprehensive?days=7", headers=_auth_header("warehouse_staff"))

    assert wh_resp.status_code == 200
    wh_sections = wh_resp.json()["sections"]
    assert wh_sections["executive"]["profit_visible"] is False
    assert "estimated_profit" not in wh_sections["executive"]
    assert "total_cogs" not in wh_sections["executive"]
    assert "inventory" in wh_sections
    assert "orders" in wh_sections
    assert "customers" not in wh_sections
    assert "marketing" not in wh_sections
    assert "staff_by_role" not in wh_sections.get("governance", {})
    assert "audit_summary" not in wh_sections.get("governance", {})


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_comprehensive_report_live_postgres_execution() -> None:
    admin_row = db.query_one(
        "SELECT id::text, email, full_name, role FROM public.profiles WHERE role = 'super_admin' AND is_blocked = false LIMIT 1"
    )
    assert admin_row is not None
    principal = StaffPrincipal(
        id=admin_row["id"],
        email=admin_row["email"],
        full_name=admin_row["full_name"] or "Super Admin",
        phone=None,
        avatar_url=None,
        role=admin_row["role"],
        is_blocked=False,
    )
    headers = {"Authorization": f"Bearer {create_access_token(principal)}"}

    resp = client.get("/api/reports/comprehensive?days=90", headers=headers)
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["success"] is True
    assert payload["report_meta"]["report_id"].startswith("REP-SHZ-")
    assert payload["letterhead"]["logo_url"] == "/static/logos/shanza-splash-logo.png"

    sec = payload["sections"]
    for key in (
        "executive",
        "orders",
        "payments",
        "shipping",
        "catalog",
        "inventory",
        "marketing",
        "customers",
        "reviews",
        "support",
        "notifications",
        "governance",
    ):
        assert key in sec, f"Missing report section: {key}"

    assert isinstance(sec["executive"]["gross_revenue"], (int, float))
    assert isinstance(sec["catalog"]["top_products"], list)
    assert isinstance(sec["catalog"]["suppliers"], list)
    assert isinstance(sec["shipping"]["by_governorate"], list)
    assert sec["governance"]["infrastructure"]["storage"]["neon_free_quota_mb"] == 512.0


def test_reports_ui_letterhead_print_css_and_csv_export_contracts() -> None:
    html = (BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8")
    js = (BASE_DIR / "static" / "js" / "app.js").read_text(encoding="utf-8")
    css = (BASE_DIR / "static" / "css" / "tstore-theme.css").read_text(encoding="utf-8")
    i18n = (BASE_DIR / "static" / "js" / "i18n.js").read_text(encoding="utf-8")

    assert "setActiveTab('reports')" in html
    assert 'id="reportsSection"' in html
    assert 'id="printableReportArea"' in html
    assert 'id="reportTrendChart"' in html
    assert "shanza-splash-logo.png" in html
    assert "20261218_14" in html
    assert 'x-show="reportShowSuppliers" class="px-3 py-2 text-start">بيانات المورد</th>' in html
    assert 'id="rep-custom"' in html
    assert 'id="reportUniversalSearchInput"' in html
    assert 'id="toggleReportSuppliersBtn"' in html
    assert 'id="toggleInvoiceSuppliersBtn"' in html
    assert 'id="reportOrdersDatalist"' in html
    assert "filteredReportProductsOptions()" in html
    assert "onReportSearchInput()" in html
    assert "selectReportSearchEntity(" in html
    assert "submitReportSearch()" in html
    assert "toggleReportSuppliers()" in html
    assert "toggleInvoiceSuppliers()" in html
    assert "summarizeOrderSuppliers(" in html
    assert "formatSupplierLine(" in html
    assert "hasActiveReportFilters()" in html
    assert "resetReportFilters()" in html
    assert "toggleAllReportSections(" in html
    assert "xl:col-span-2" in html
    assert "loadComprehensiveReport" in js
    assert "loadReportFilterOptions" in js
    assert "onReportSearchInput" in js
    assert "selectReportSearchEntity" in js
    assert "submitReportSearch" in js
    assert "clearReportSearch" in js
    assert "toggleReportSuppliers" in js
    assert "toggleInvoiceSuppliers" in js
    assert "summarizeOrderSuppliers" in js
    assert "formatSupplierLine" in js
    assert "hasItemSupplier" in js
    assert "hasActiveReportFilters" in js
    assert "filteredReportProductsOptions" in js
    assert "resetReportFilters" in js
    assert "toggleAllReportSections" in js
    assert "filtered_detail" in js
    assert "printExecutiveReport" in js
    assert "exportReportCsv" in js
    assert "printing-a4-report" in css
    assert "printing-a4-report" in js
    assert "reports:" in i18n


def test_report_filters_endpoint_rbac_and_auth() -> None:
    unauth = client.get("/api/reports/filters")
    assert unauth.status_code == 401

    def _fake_query(sql: str, params=None, actor_id=None):
        if "FROM public.categories" in sql:
            return [{"id": "11111111-1111-1111-1111-111111111111", "name": "ملابس"}]
        if "FROM public.suppliers" in sql:
            return [{"id": "22222222-2222-2222-2222-222222222222", "name": "مورد النور", "store_name": "النور", "phone": "777000111"}]
        if "FROM public.products" in sql:
            return [{"id": "33333333-3333-3333-3333-333333333333", "name": "فستان", "sku": "SKU-1", "category_id": "11111111-1111-1111-1111-111111111111", "supplier_id": "22222222-2222-2222-2222-222222222222"}]
        if "FROM public.profiles" in sql:
            return [{"id": "44444444-4444-4444-4444-444444444444", "full_name": "أحمد علي", "phone": "770123456"}]
        if "FROM public.orders" in sql:
            return [{"id": "55555555-5555-5555-5555-555555555555", "order_number": "SHZ-2026-0001", "status": "delivered", "total": 12000}]
        return []

    with (
        patch("backend.security.load_staff_profile", side_effect=lambda uid, **_: _make_principal("super_admin", uid)),
        patch("backend.routers.reports.db.query", side_effect=_fake_query),
    ):
        admin_resp = client.get("/api/reports/filters?q=SHZ", headers=_auth_header("super_admin"))

    assert admin_resp.status_code == 200
    assert "no-store" in (admin_resp.headers.get("cache-control") or "")
    admin_data = admin_resp.json()["data"]
    assert "categories" in admin_data
    assert "suppliers" in admin_data
    assert "products" in admin_data
    assert "customers" in admin_data
    assert "recent_orders" in admin_data
    assert "delivered" in admin_data["order_statuses"]

    with (
        patch("backend.security.load_staff_profile", side_effect=lambda uid, **_: _make_principal("warehouse_staff", uid)),
        patch("backend.routers.reports.db.query", side_effect=_fake_query),
    ):
        wh_resp = client.get("/api/reports/filters", headers=_auth_header("warehouse_staff"))

    assert wh_resp.status_code == 200
    wh_data = wh_resp.json()["data"]
    assert "customers" not in wh_data
    assert "orders" not in wh_data or "recent_orders" in wh_data  # warehouse_staff has orders.read & catalog.read


def test_report_filter_validation_and_rbac() -> None:
    for param in ("category_id", "product_id", "supplier_id", "customer_id"):
        with patch("backend.security.load_staff_profile", side_effect=lambda uid, **_: _make_principal("super_admin", uid)):
            bad = client.get(f"/api/reports/comprehensive?{param}=not-a-uuid", headers=_auth_header("super_admin"))
        assert bad.status_code == 400, f"{param} accepted invalid UUID"

    with patch("backend.security.load_staff_profile", side_effect=lambda uid, **_: _make_principal("super_admin", uid)):
        bad_status = client.get("/api/reports/comprehensive?order_status=hacked_status", headers=_auth_header("super_admin"))
    assert bad_status.status_code == 400

    with patch("backend.security.load_staff_profile", side_effect=lambda uid, **_: _make_principal("warehouse_staff", uid)):
        forbidden = client.get(
            "/api/reports/comprehensive?customer_id=44444444-4444-4444-4444-444444444444",
            headers=_auth_header("warehouse_staff"),
        )
    assert forbidden.status_code == 403


def test_comprehensive_report_multidimension_filters_mocked_and_profit_rbac() -> None:
    cat_id = "11111111-1111-1111-1111-111111111111"
    sup_id = "22222222-2222-2222-2222-222222222222"
    prod_id = "33333333-3333-3333-3333-333333333333"
    cust_id = "44444444-4444-4444-4444-444444444444"
    ord_id = "55555555-5555-5555-5555-555555555555"

    def _fake_query(sql: str, params=None, actor_id=None):
        if "FROM public.store_settings" in sql:
            return []
        if "AS line_total" in sql and "FROM public.order_items oi" in sql and "JOIN public.orders o" in sql:
            return [
                {
                    "order_id": ord_id,
                    "order_number": "SHZ-2026-0099",
                    "order_status": "delivered",
                    "payment_status": "paid",
                    "payment_method": "cod",
                    "created_at": "2026-12-17T10:00:00+00:00",
                    "governorate": "صنعاء",
                    "customer_name": "أحمد علي",
                    "product_id": prod_id,
                    "product_name": "عباية فاخرة",
                    "sku": "ABY-01",
                    "category_name": "ملابس",
                    "supplier_name": "مورد النور",
                    "quantity": 2,
                    "unit_price": 15000,
                    "line_total": 30000,
                    "unit_cost": 10000,
                    "line_profit": 10000,
                }
            ]
        if "WHERE oi.order_id = %s" in sql:
            return [
                {
                    "product_name": "عباية فاخرة",
                    "sku": "ABY-01",
                    "supplier_name": "مورد النور",
                    "quantity": 2,
                    "unit_price": 15000,
                    "line_total": 30000,
                    "selected_attributes": {"اللون": "أسود"},
                }
            ]
        return []

    def _fake_query_one(sql: str, params=None, actor_id=None):
        if "AS matched_orders_count" in sql:
            return {
                "matched_orders_count": 1,
                "matched_units_sold": 2,
                "matched_items_revenue": 30000,
                "total_cogs": 20000,
                "total_profit": 10000,
            }
        if "FROM public.categories c" in sql:
            return {"id": cat_id, "name": "ملابس", "products_count": 4, "total_stock": 40}
        if "FROM public.products p" in sql:
            return {
                "id": prod_id,
                "name": "عباية فاخرة",
                "sku": "ABY-01",
                "price": 15000,
                "sale_price": None,
                "stock": 12,
                "rating": 4.9,
                "category_name": "ملابس",
                "supplier_name": "مورد النور",
                "cost_price": 10000,
            }
        if "FROM public.suppliers s" in sql:
            return {
                "id": sup_id,
                "name": "مورد النور",
                "store_name": "النور",
                "phone": "777000111",
                "store_address": "صنعاء",
                "is_active": True,
                "products_count": 6,
                "total_stock": 50,
            }
        if "FROM public.profiles p" in sql:
            return {
                "id": cust_id,
                "full_name": "أحمد علي",
                "phone": "770123456",
                "email": "a@example.com",
                "is_blocked": False,
                "created_at": "2026-10-01T00:00:00+00:00",
                "lifetime_orders": 3,
                "lifetime_spent": 45000,
            }
        if "o.order_number, o.status, o.payment_status" in sql:
            return {
                "id": ord_id,
                "order_number": "SHZ-2026-0099",
                "status": "delivered",
                "payment_status": "paid",
                "payment_method": "cod",
                "source": "app",
                "subtotal": 30000,
                "shipping_cost": 1000,
                "discount": 0,
                "total": 31000,
                "coupon_code": None,
                "tracking_number": "TRK-99",
                "assigned_driver_name": "سائق 1",
                "created_at": "2026-12-17T10:00:00+00:00",
                "governorate": "صنعاء",
                "customer_name": "أحمد علي",
                "customer_phone": "770123456",
            }
        if "FROM public.categories WHERE id = %s" in sql:
            return {"name": "ملابس"}
        if "FROM public.products WHERE id = %s" in sql:
            return {"name": "عباية فاخرة"}
        if "FROM public.suppliers WHERE id = %s" in sql:
            return {"name": "مورد النور"}
        if "FROM public.profiles WHERE id = %s" in sql:
            return {"full_name": "أحمد علي"}
        if "AS total_cogs" in sql and "FROM public.order_items oi" in sql:
            return {"gross_revenue": 30000, "total_cogs": 20000, "estimated_profit": 10000}
        if "FROM public.orders" in sql:
            return {
                "total_orders": 1,
                "valid_orders": 1,
                "delivered_orders": 1,
                "cancelled_orders": 0,
                "refunded_orders": 0,
                "pending_orders": 0,
                "awaiting_verification": 0,
                "gross_revenue": 30000,
                "subtotal_revenue": 30000,
                "shipping_collected": 1000,
                "discounts_granted": 0,
                "lost_revenue": 0,
                "avg_order_value": 30000,
            }
        return {}

    qs = (
        f"days=30&category_id={cat_id}&product_id={prod_id}&supplier_id={sup_id}"
        f"&customer_id={cust_id}&order_status=delivered&order_query=SHZ-2026-0099"
    )
    with (
        patch("backend.security.load_staff_profile", side_effect=lambda uid, **_: _make_principal("super_admin", uid)),
        patch("backend.routers.reports.db.query", side_effect=_fake_query),
        patch("backend.routers.reports.db.query_one", side_effect=_fake_query_one),
    ):
        resp = client.get(f"/api/reports/comprehensive?{qs}", headers=_auth_header("super_admin"))

    assert resp.status_code == 200
    body = resp.json()
    af = body["report_meta"]["active_filters"]
    assert af["category_name"] == "ملابس"
    assert af["product_name"] == "عباية فاخرة"
    assert af["supplier_name"] == "مورد النور"
    assert af["customer_name"] == "أحمد علي"
    assert af["order_status"] == "delivered"
    assert af["order_query"] == "SHZ-2026-0099"

    fd = body["sections"]["filtered_detail"]
    assert fd["totals"]["matched_orders_count"] == 1
    assert fd["totals"]["total_profit"] == 10000
    assert fd["spotlights"]["order"]["items"][0]["sku"] == "ABY-01"
    assert fd["spotlights"]["customer"]["lifetime_orders"] == 3
    assert fd["items_ledger"][0]["line_profit"] == 10000

    # Non-profit/non-customer role must never receive cost_price or customer spotlight in mock too
    def _fake_query_wh(sql: str, params=None, actor_id=None):
        rows = _fake_query(sql, params=params, actor_id=actor_id)
        if "AS line_total" in sql:
            for r in rows:
                r.pop("unit_cost", None)
                r.pop("line_profit", None)
        return rows

    def _fake_query_one_wh(sql: str, params=None, actor_id=None):
        row = dict(_fake_query_one(sql, params=params, actor_id=actor_id) or {})
        if "FROM public.products p" in sql:
            row.pop("cost_price", None)
        if "AS matched_orders_count" in sql:
            row.pop("total_cogs", None)
            row.pop("total_profit", None)
        return row

    wh_qs = f"days=30&category_id={cat_id}&product_id={prod_id}&supplier_id={sup_id}&order_status=delivered"
    with (
        patch("backend.security.load_staff_profile", side_effect=lambda uid, **_: _make_principal("warehouse_staff", uid)),
        patch("backend.routers.reports.db.query", side_effect=_fake_query_wh),
        patch("backend.routers.reports.db.query_one", side_effect=_fake_query_one_wh),
    ):
        wh_resp = client.get(f"/api/reports/comprehensive?{wh_qs}", headers=_auth_header("warehouse_staff"))

    assert wh_resp.status_code == 200
    wh_fd = wh_resp.json()["sections"]["filtered_detail"]
    assert "total_profit" not in wh_fd["totals"]
    assert "customer" not in wh_fd["spotlights"]


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_comprehensive_report_filters_live_postgres_execution() -> None:
    admin_row = db.query_one(
        "SELECT id::text, email, full_name, role FROM public.profiles WHERE role = 'super_admin' AND is_blocked = false LIMIT 1"
    )
    assert admin_row is not None
    principal = StaffPrincipal(
        id=admin_row["id"],
        email=admin_row["email"],
        full_name=admin_row["full_name"] or "Super Admin",
        phone=None,
        avatar_url=None,
        role=admin_row["role"],
        is_blocked=False,
    )
    headers = {"Authorization": f"Bearer {create_access_token(principal)}"}

    filters_resp = client.get("/api/reports/filters", headers=headers)
    assert filters_resp.status_code == 200, filters_resp.text
    opts = filters_resp.json()["data"]
    assert isinstance(opts["order_statuses"], list)
    assert len(opts["order_statuses"]) >= 5

    # Exercise live queries for whichever real records exist in PostgreSQL
    if opts.get("categories"):
        cid = opts["categories"][0]["id"]
        r = client.get(f"/api/reports/comprehensive?days=365&category_id={cid}", headers=headers)
        assert r.status_code == 200, r.text
        assert r.json()["sections"]["filtered_detail"]["spotlights"]["category"]["id"] == cid

    if opts.get("products"):
        pid = opts["products"][0]["id"]
        r = client.get(f"/api/reports/comprehensive?days=365&product_id={pid}", headers=headers)
        assert r.status_code == 200, r.text
        assert r.json()["sections"]["filtered_detail"]["spotlights"]["product"]["id"] == pid

    if opts.get("suppliers"):
        sid = opts["suppliers"][0]["id"]
        r = client.get(f"/api/reports/comprehensive?days=365&supplier_id={sid}", headers=headers)
        assert r.status_code == 200, r.text
        assert r.json()["sections"]["filtered_detail"]["spotlights"]["supplier"]["id"] == sid

    if opts.get("customers"):
        cuid = opts["customers"][0]["id"]
        r = client.get(f"/api/reports/comprehensive?days=365&customer_id={cuid}", headers=headers)
        assert r.status_code == 200, r.text
        assert r.json()["sections"]["filtered_detail"]["spotlights"]["customer"]["id"] == cuid

    if opts.get("recent_orders"):
        ord_no = opts["recent_orders"][0]["order_number"]
        st = opts["recent_orders"][0]["status"]
        r = client.get(f"/api/reports/comprehensive?days=365&order_status={st}&order_query={ord_no}", headers=headers)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["report_meta"]["active_filters"]["order_query"] == ord_no
        assert d["sections"]["filtered_detail"]["spotlights"]["order"]["order_number"] == ord_no
        assert isinstance(d["sections"]["filtered_detail"]["items_ledger"], list)

        # Universal search box (?q=) on both /filters and /comprehensive
        fq = client.get(f"/api/reports/filters?q={ord_no}", headers=headers)
        assert fq.status_code == 200, fq.text
        assert any(o["order_number"] == ord_no for o in fq.json()["data"].get("recent_orders", []))

        rq = client.get(f"/api/reports/comprehensive?days=365&q={ord_no}", headers=headers)
        assert rq.status_code == 200, rq.text
        dq = rq.json()
        assert dq["report_meta"]["active_filters"]["q"] == ord_no
        assert dq["report_meta"]["active_filters"]["has_filters"] is True
        assert dq["sections"]["executive"]["total_orders"] >= 1
        top_orders = dq["sections"]["orders"]["top_orders"]
        assert any(o["order_number"] == ord_no for o in top_orders)
        matched_ord = next(o for o in top_orders if o["order_number"] == ord_no)
        assert isinstance(matched_ord.get("items"), list)
        for it in matched_ord["items"]:
            for key in ("product_name", "supplier_id", "supplier_name", "supplier_store_name", "supplier_phone", "supplier_store_address"):
                assert key in it

        # Verify order spotlight items and ledger rows expose full supplier metadata
        for it in d["sections"]["filtered_detail"]["spotlights"]["order"]["items"]:
            for key in ("supplier_id", "supplier_name", "supplier_store_name", "supplier_phone", "supplier_store_address"):
                assert key in it
        for it in d["sections"]["filtered_detail"]["items_ledger"]:
            for key in ("supplier_id", "supplier_name", "supplier_store_name", "supplier_phone", "supplier_store_address"):
                assert key in it


def test_top_orders_hydrates_single_and_multi_supplier_items() -> None:
    ord_single = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    ord_multi = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"

    def _fake_query(sql: str, params=None, actor_id=None):
        if "FROM public.store_settings" in sql:
            return []
        if "ORDER BY o.total DESC, o.created_at DESC" in sql:
            return [
                {
                    "id": ord_single,
                    "order_number": "SHZ-2026-S1",
                    "status": "delivered",
                    "payment_status": "paid",
                    "payment_method": "cod",
                    "source": "app",
                    "subtotal": 20000,
                    "shipping_cost": 1000,
                    "discount": 0,
                    "total": 21000,
                    "tracking_number": None,
                    "created_at": "2026-12-17T10:00:00+00:00",
                    "governorate": "صنعاء",
                    "customer_name": "عميل 1",
                    "customer_phone": "771111111",
                },
                {
                    "id": ord_multi,
                    "order_number": "SHZ-2026-M2",
                    "status": "processing",
                    "payment_status": "pending",
                    "payment_method": "cod",
                    "source": "app",
                    "subtotal": 35000,
                    "shipping_cost": 1000,
                    "discount": 0,
                    "total": 36000,
                    "tracking_number": None,
                    "created_at": "2026-12-17T11:00:00+00:00",
                    "governorate": "عدن",
                    "customer_name": "عميل 2",
                    "customer_phone": "772222222",
                },
            ]
        if "WHERE oi.order_id = ANY(%s::uuid[])" in sql:
            return [
                {
                    "order_id": ord_single,
                    "product_id": "p1",
                    "product_name": "قميص قطني",
                    "sku": "SH-1",
                    "quantity": 1,
                    "unit_price": 10000,
                    "line_total": 10000,
                    "selected_attributes": {},
                    "supplier_id": "sup-1",
                    "supplier_name": "مورد النور",
                    "supplier_store_name": "متجر النور",
                    "supplier_phone": "777000111",
                    "supplier_store_address": "صنعاء - التحرير",
                },
                {
                    "order_id": ord_single,
                    "product_id": "p2",
                    "product_name": "بنطال جينز",
                    "sku": "JN-1",
                    "quantity": 1,
                    "unit_price": 10000,
                    "line_total": 10000,
                    "selected_attributes": {},
                    "supplier_id": "sup-1",
                    "supplier_name": "مورد النور",
                    "supplier_store_name": "متجر النور",
                    "supplier_phone": "777000111",
                    "supplier_store_address": "صنعاء - التحرير",
                },
                {
                    "order_id": ord_multi,
                    "product_id": "p3",
                    "product_name": "ساعة ذكية",
                    "sku": "WT-1",
                    "quantity": 1,
                    "unit_price": 20000,
                    "line_total": 20000,
                    "selected_attributes": {},
                    "supplier_id": "sup-1",
                    "supplier_name": "مورد النور",
                    "supplier_store_name": "متجر النور",
                    "supplier_phone": "777000111",
                    "supplier_store_address": "صنعاء - التحرير",
                },
                {
                    "order_id": ord_multi,
                    "product_id": "p4",
                    "product_name": "سماعة بلوتوث",
                    "sku": "HP-2",
                    "quantity": 1,
                    "unit_price": 15000,
                    "line_total": 15000,
                    "selected_attributes": {},
                    "supplier_id": "sup-2",
                    "supplier_name": "مورد الأفق",
                    "supplier_store_name": "مركز الأفق",
                    "supplier_phone": "777999888",
                    "supplier_store_address": "عدن - كريتر",
                },
            ]
        return []

    with (
        patch("backend.security.load_staff_profile", side_effect=lambda uid, **_: _make_principal("super_admin", uid)),
        patch("backend.routers.reports.db.query", side_effect=_fake_query),
        patch("backend.routers.reports.db.query_one", return_value={}),
    ):
        resp = client.get("/api/reports/comprehensive?days=30", headers=_auth_header("super_admin"))

    assert resp.status_code == 200
    orders_list = resp.json()["sections"]["orders"]["top_orders"]
    by_num = {o["order_number"]: o for o in orders_list}
    assert len(by_num["SHZ-2026-S1"]["items"]) == 2
    assert {i["supplier_name"] for i in by_num["SHZ-2026-S1"]["items"]} == {"مورد النور"}
    assert len(by_num["SHZ-2026-M2"]["items"]) == 2
    assert {i["supplier_name"] for i in by_num["SHZ-2026-M2"]["items"]} == {"مورد النور", "مورد الأفق"}
    assert by_num["SHZ-2026-M2"]["items"][1]["supplier_store_address"] == "عدن - كريتر"


