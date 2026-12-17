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
    assert "loadComprehensiveReport" in js
    assert "printExecutiveReport" in js
    assert "exportReportCsv" in js
    assert "printing-a4-report" in css
    assert "printing-a4-report" in js
    assert "reports:" in i18n
