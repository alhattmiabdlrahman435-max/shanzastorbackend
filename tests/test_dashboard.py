"""Automated verification tests for SHANZA Admin Dashboard (API, RBAC, Validation, SQL)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import PropertyMock, patch

import pytest
from fastapi.testclient import TestClient

from backend.config import ORDER_TRANSITIONS, RBAC_PERMISSIONS, STAFF_ROLES
from backend.db import db
from backend.security import StaffPrincipal, create_access_token, hash_password, verify_password
from server import app

BASE_DIR = Path(__file__).resolve().parent.parent
SQL_DIR = BASE_DIR / "sql"

client = TestClient(app)


def _make_principal(role: str, *, is_blocked: bool = False, uid: str = "00000000-0000-0000-0000-000000000099") -> StaffPrincipal:
    return StaffPrincipal(
        id=uid,
        email=f"{role}@shanza.ye",
        full_name=f"Test {role}",
        phone="+967770000000",
        avatar_url=None,
        role=role,
        is_blocked=is_blocked,
    )


def _auth_header(role: str) -> dict[str, str]:
    token = create_access_token(_make_principal(role))
    return {"Authorization": f"Bearer {token}"}


def test_public_health_and_root_html() -> None:
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["ok"] is True

    root = client.get("/")
    assert root.status_code == 200
    assert "SHANZA" in root.text
    assert "/static/js/app.js" in root.text


def test_password_hashing_and_verification() -> None:
    hashed = hash_password("Admin@123456")
    assert hashed.startswith("$2")
    assert verify_password("Admin@123456", hashed) is True
    assert verify_password("wrong-password", hashed) is False
    assert verify_password("Admin@123456", None) is False


@pytest.mark.parametrize(
    "endpoint",
    [
        "/api/auth/me",
        "/api/dashboard/metrics",
        "/api/orders",
        "/api/products",
        "/api/suppliers",
        "/api/payments/transfers",
        "/api/shipping/zones",
        "/api/staff",
        "/api/audit-logs",
        "/api/support/conversations",
    ],
)
def test_protected_endpoints_require_authentication(endpoint: str) -> None:
    resp = client.get(endpoint)
    assert resp.status_code == 401


def test_customer_and_blocked_staff_rejected_by_load_staff_profile() -> None:
    from backend.db import DatabaseManager

    with patch.object(DatabaseManager, "mode", new_callable=PropertyMock, return_value="postgres"):
        with patch(
            "backend.security.db.query_one",
            return_value={
                "id": "u1",
                "email": "c@example.com",
                "full_name": "Customer",
                "phone": None,
                "avatar_url": None,
                "role": "customer",
                "is_blocked": False,
            },
        ):
            token = create_access_token(_make_principal("customer", uid="u1"))
            resp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
            assert resp.status_code == 403

        with patch(
            "backend.security.db.query_one",
            return_value={
                "id": "u2",
                "email": "blocked@shanza.ye",
                "full_name": "Blocked Staff",
                "phone": None,
                "avatar_url": None,
                "role": "store_manager",
                "is_blocked": True,
            },
        ):
            token = create_access_token(_make_principal("store_manager", uid="u2"))
            resp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
            assert resp.status_code == 403


def test_upload_image_extension_validation() -> None:
    def _mock_loader(user_id: str, sb_access_token: str | None = None) -> StaffPrincipal:
        return _make_principal("super_admin", uid=user_id)

    admin_headers = {"Authorization": f"Bearer {create_access_token(_make_principal('super_admin'))}"}
    with patch("backend.security.load_staff_profile", side_effect=_mock_loader):
        bad_resp = client.post(
            "/api/uploads/image",
            files={"file": ("malware.exe", b"MZ...", "application/octet-stream")},
            data={"bucket": "product-images"},
            headers=admin_headers,
        )
        assert bad_resp.status_code == 400


def test_rbac_matrix_enforcement_across_roles() -> None:
    def _mock_loader(user_id: str, sb_access_token: str | None = None) -> StaffPrincipal:
        return _make_principal(user_id.replace("role-", ""), uid=user_id)

    def _token_for(role: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {create_access_token(_make_principal(role, uid=f'role-{role}'))}"}

    with patch("backend.security.load_staff_profile", side_effect=_mock_loader):
        # support_agent cannot manage staff, audit logs, verify payments, or create products
        assert client.get("/api/staff", headers=_token_for("support_agent")).status_code == 403
        assert client.get("/api/audit-logs", headers=_token_for("support_agent")).status_code == 403
        assert (
            client.post(
                "/api/payments/transfers/ord-1/verify",
                json={"payment_status": "paid"},
                headers=_token_for("support_agent"),
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/products",
                json={"name": "Test", "price": 100},
                headers=_token_for("support_agent"),
            ).status_code
            == 403
        )

        # warehouse_staff cannot access customers or verify payments or broadcast campaigns
        assert client.get("/api/customers", headers=_token_for("warehouse_staff")).status_code == 403
        assert (
            client.post(
                "/api/payments/transfers/ord-1/verify",
                json={"payment_status": "paid"},
                headers=_token_for("warehouse_staff"),
            ).status_code
            == 403
        )

        # store_manager cannot create staff or delete orders (super_admin only)
        assert (
            client.post(
                "/api/staff",
                json={"email": "x@shanza.ye", "password": "Password123", "full_name": "X", "role": "support_agent"},
                headers=_token_for("store_manager"),
            ).status_code
            == 403
        )
        assert client.delete("/api/orders/ord-1", headers=_token_for("store_manager")).status_code == 403

        # support_agent cannot broadcast to 'all', only single user
        assert (
            client.post(
                "/api/notifications/campaigns",
                json={"title": "Hi", "body": "Promo", "target_audience": "all"},
                headers=_token_for("support_agent"),
            ).status_code
            == 403
        )


def test_dashboard_metrics_hides_profit_from_non_managers() -> None:
    def _mock_loader(user_id: str, sb_access_token: str | None = None) -> StaffPrincipal:
        return _make_principal(user_id.replace("role-", ""), uid=user_id)

    mock_rpc_result = {
        "ok": True,
        "kpis": {
            "total_revenue": 50000,
            "estimated_profit": 15000,
            "total_orders": 5,
            "pending_orders": 2,
            "awaiting_verification": 1,
            "new_customers": 3,
            "aov": 10000,
            "low_stock_count": 1,
            "unread_chats": 2,
        },
    }

    with (
        patch("backend.security.load_staff_profile", side_effect=_mock_loader),
        patch("backend.routers.dashboard.db.call_rpc", return_value=mock_rpc_result),
        patch("backend.routers.dashboard.db.query", return_value=[]),
    ):
        op_token = {"Authorization": f"Bearer {create_access_token(_make_principal('order_operator', uid='role-order_operator'))}"}
        op_resp = client.get("/api/dashboard/metrics", headers=op_token)
        assert op_resp.status_code == 200
        assert "estimated_profit" not in op_resp.json()["kpis"]

        admin_token = {"Authorization": f"Bearer {create_access_token(_make_principal('super_admin', uid='role-super_admin'))}"}
        admin_resp = client.get("/api/dashboard/metrics", headers=admin_token)
        assert admin_resp.status_code == 200
        assert admin_resp.json()["kpis"]["estimated_profit"] == 15000


def test_domain_validation_rules() -> None:
    def _mock_loader(user_id: str, sb_access_token: str | None = None) -> StaffPrincipal:
        return _make_principal("super_admin", uid=user_id)

    admin_headers = {"Authorization": f"Bearer {create_access_token(_make_principal('super_admin'))}"}

    with patch("backend.security.load_staff_profile", side_effect=_mock_loader):
        # sale_price >= price rejected
        bad_prod = client.post(
            "/api/products",
            json={"name": "Bad Price", "price": 100, "sale_price": 120},
            headers=admin_headers,
        )
        assert bad_prod.status_code == 400

        # percentage coupon > 100% rejected
        bad_coupon = client.post(
            "/api/coupons",
            json={"code": "TOO_MUCH", "discount_type": "percentage", "discount_value": 150},
            headers=admin_headers,
        )
        assert bad_coupon.status_code == 400

        # rejecting payment without reason rejected
        bad_verify = client.post(
            "/api/payments/transfers/00000000-0000-0000-0000-000000000001/verify",
            json={"payment_status": "failed", "note": "   "},
            headers=admin_headers,
        )
        assert bad_verify.status_code == 400


def test_order_state_machine_and_rbac_constants() -> None:
    assert set(STAFF_ROLES) == {
        "super_admin",
        "store_manager",
        "order_operator",
        "warehouse_staff",
        "support_agent",
    }
    assert set(ORDER_TRANSITIONS["pending"]) == {"confirmed", "cancelled"}
    assert set(ORDER_TRANSITIONS["shipped"]) == {"delivered", "refunded"}
    assert ORDER_TRANSITIONS["cancelled"] == ()
    assert "super_admin" in RBAC_PERMISSIONS["staff.manage"]
    assert "store_manager" not in RBAC_PERMISSIONS["staff.manage"]


def test_sql_migration_files_completeness_and_integrity() -> None:
    expected_files = [
        "00_standalone_postgres_init.sql",
        "01_incremental_migration.sql",
        "02_rpcs_and_triggers.sql",
        "03_rls_and_storage.sql",
        "04_seed_yemen_and_admin.sql",
        "README.md",
    ]
    for fname in expected_files:
        path = SQL_DIR / fname
        assert path.exists(), f"Missing SQL file: {fname}"
        assert path.stat().st_size > 200

    combined_sql = "\n".join((SQL_DIR / f).read_text(encoding="utf-8") for f in expected_files[:-1])

    required_tables = [
        "profiles", "addresses", "categories", "brands", "brand_categories", "suppliers", "products",
        "product_variations", "inventory_movements", "wishlist", "cart_items",
        "shipping_zones", "delivery_drivers", "driver_settlements", "driver_cashbox_transactions", "payment_accounts", "coupons", "coupon_usages",
        "orders", "order_items", "order_status_history", "reviews", "banners",
        "flash_sales", "flash_sale_items", "support_conversations",
        "chat_messages", "notification_campaigns", "notifications",
        "store_settings", "admin_audit_logs",
    ]
    for tbl in required_tables:
        assert tbl in combined_sql, f"Table {tbl} missing from SQL files"

    required_rpcs = [
        "is_staff()",
        "has_role(",
        "generate_order_number()",
        "validate_coupon(",
        "create_order_atomic(",
        "update_order_status(",
        "verify_order_payment(",
        "adjust_inventory(",
        "get_dashboard_metrics(",
        "sync_chat_conversation()",
    ]
    for rpc in required_rpcs:
        assert rpc in combined_sql, f"RPC {rpc} missing from SQL files"

    yemen_governorates = [
        "صنعاء", "عدن", "تعز", "إب", "حضرموت", "الحديدة", "مأرب", "ذمار",
        "لحج", "شبوة", "صعدة", "حجة", "أبين", "المهرة", "سقطرى", "عمران",
        "الضالع", "البيضاء", "المحويت", "ريمة", "الجوف",
    ]
    seed_sql = (SQL_DIR / "04_seed_yemen_and_admin.sql").read_text(encoding="utf-8")
    for gov in yemen_governorates:
        assert f"'{gov}'" in seed_sql, f"Governorate {gov} missing from seed SQL"
    assert "admin@tstore.com" in seed_sql
    assert "super_admin" in seed_sql

    # Ensure dollar-quoting blocks ($$ / $p$) are balanced in every SQL file
    for fname in expected_files[:-1]:
        content = (SQL_DIR / fname).read_text(encoding="utf-8")
        assert content.count("$$") % 2 == 0, f"Unbalanced $$ in {fname}"
        assert content.count("$p$") % 2 == 0, f"Unbalanced $p$ in {fname}"


def test_upload_valid_png_and_cleanup() -> None:
    import io
    from PIL import Image

    def _mock_loader(user_id: str, sb_access_token: str | None = None) -> StaffPrincipal:
        return _make_principal("super_admin", uid=user_id)

    admin_headers = {"Authorization": f"Bearer {create_access_token(_make_principal('super_admin'))}"}
    buf = io.BytesIO()
    Image.new("RGBA", (2, 2), (255, 0, 0, 255)).save(buf, format="PNG")
    minimal_png = buf.getvalue()

    uploaded_path: Path | None = None
    try:
        with patch("backend.security.load_staff_profile", side_effect=_mock_loader):
            resp = client.post(
                "/api/uploads/image",
                files={"file": ("sample.png", minimal_png, "image/png")},
                data={"bucket": "product-images"},
                headers=admin_headers,
            )
        assert resp.status_code == 200
        payload = resp.json()
        assert payload["success"] is True
        assert payload["bucket"] == "product-images"
        assert payload["url"].startswith("/static/uploads/product-images/")
        assert payload["url"].endswith(".png")

        uploaded_path = BASE_DIR / payload["url"].lstrip("/")
        assert uploaded_path.exists()

        static_resp = client.get(payload["url"])
        assert static_resp.status_code == 200
        assert static_resp.content.startswith(b"\x89PNG\r\n\x1a\n")
    finally:
        if uploaded_path and uploaded_path.exists():
            uploaded_path.unlink()


def test_ui_multi_image_gallery_and_material_outlined_fields() -> None:
    html = (BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8")
    js = (BASE_DIR / "static" / "js" / "app.js").read_text(encoding="utf-8")

    # Material Outlined Floating-Label CSS and form fields
    for marker in (".md-field {", ".md-input {", ".md-label {", ".md-field--static", 'class="md-field"'):
        assert marker in html, f"Missing Material field marker: {marker}"

    # Multi-image product upload & gallery management
    assert "multiple" in html
    for fn in ("uploadProductImages(", "setMainProductImage(", "removeProductImage(", "addProductImageUrl("):
        assert fn in html and fn in js, f"Missing multi-image handler: {fn}"

    # Ensure previous string-spread bug in uploadImageFile is fixed
    assert "[...(targetObj[targetField]" not in js
    # Ensure saveProduct provides inline & toast error feedback plus loading state
    assert "productFormError" in html and "productFormError" in js
    assert "savingProduct" in html and "savingProduct" in js
    assert "unhandledrejection" in js


def test_tstore_customer_ui_ux_theme_and_assets() -> None:
    html = (BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8")
    js = (BASE_DIR / "static" / "js" / "app.js").read_text(encoding="utf-8")
    i18n = (BASE_DIR / "static" / "js" / "i18n.js").read_text(encoding="utf-8")

    # TStore theme stylesheet & key customer-app UI/UX structures
    assert "/static/css/tstore-theme.css" in html
    for marker in ("ts-primary-header", "ts-heritage-banner", "ts-liquid-tabbar", "ts-yemeni-divider", "orderTimelineSteps()"):
        assert marker in html, f"Missing TStore UI marker: {marker}"

    assert "orderTimelineSteps()" in js
    assert "ts-badge ts-badge-" in i18n

    # Verify static CSS & bundled customer fonts are served by FastAPI
    css_resp = client.get("/static/css/tstore-theme.css")
    assert css_resp.status_code == 200
    for token in ("#654321", "#FAF8F3", "#C39A45", "#A64B35", "GoogleSans", "GretaArabic"):
        assert token in css_resp.text, f"Missing TStore color/font token: {token}"

    for font_file in ("GoogleSans-Regular.ttf", "GretaArabic-SemiBold.ttf"):
        font_resp = client.get(f"/static/fonts/{font_file}")
        assert font_resp.status_code == 200
        assert len(font_resp.content) > 10000


def test_full_tstore_compatibility_contracts() -> None:
    from backend.routers.notifications import CampaignCreateRequest
    from backend.routers.settings import ALLOWED_UPLOAD_BUCKETS

    # 1. Canonical notification type matches TStore NotificationType ('promotion') while tolerating 'promo'
    default_req = CampaignCreateRequest(title="عرض العيد", body="خصم 25%")
    assert default_req.type == "promotion"
    promo_req = CampaignCreateRequest(title="عرض", body="نص", type="promo")
    assert promo_req.type == "promo"

    # 2. All TStore + Dashboard storage buckets must match
    for bucket in (
        "product-images",
        "category-images",
        "brand-logos",
        "banner-images",
        "in-app-messages",
        "avatars",
        "review-images",
        "payment-receipts",
        "chat-attachments",
    ):
        assert bucket in ALLOWED_UPLOAD_BUCKETS

    # 3. Invoice / shipping address fallback in template accepts address_line1 & address
    html = (BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8")
    assert "shipping_address?.address_line1" in html
    assert "shipping_address?.address" in html
    assert '<option value="promotion">' in html


def test_in_app_messaging_validation_rbac_and_ui() -> None:
    def _mock_loader(user_id: str, sb_access_token: str | None = None) -> StaffPrincipal:
        role = user_id.replace("role-", "") if user_id.startswith("role-") else "super_admin"
        return _make_principal(role, uid=user_id)

    admin_headers = {"Authorization": f"Bearer {create_access_token(_make_principal('super_admin'))}"}
    support_headers = {"Authorization": f"Bearer {create_access_token(_make_principal('support_agent', uid='role-support_agent'))}"}

    with patch("backend.security.load_staff_profile", side_effect=_mock_loader):
        # Unauthenticated rejected on admin list
        assert client.get("/api/in-app-messages").status_code == 401

        # support_agent cannot create/modify marketing in-app messages (403)
        assert (
            client.post(
                "/api/in-app-messages",
                json={"campaign_name": "Promo", "layout": "card", "title": "Hi"},
                headers=support_headers,
            ).status_code
            == 403
        )

        # Validation: invalid layout
        assert (
            client.post(
                "/api/in-app-messages",
                json={"campaign_name": "Bad Layout", "layout": "popup_weird", "title": "Hi"},
                headers=admin_headers,
            ).status_code
            == 400
        )

        # Validation: invalid hex color
        assert (
            client.post(
                "/api/in-app-messages",
                json={"campaign_name": "Bad Color", "layout": "card", "title": "Hi", "bg_color": "red"},
                headers=admin_headers,
            ).status_code
            == 400
        )

        # Validation: image_only requires portrait_image_url
        assert (
            client.post(
                "/api/in-app-messages",
                json={"campaign_name": "Image Only No Img", "layout": "image_only"},
                headers=admin_headers,
            ).status_code
            == 400
        )

        # Validation: non-image_only requires title
        assert (
            client.post(
                "/api/in-app-messages",
                json={"campaign_name": "Card No Title", "layout": "card", "title": "  "},
                headers=admin_headers,
            ).status_code
            == 400
        )

        # Validation: ends_at <= starts_at rejected
        assert (
            client.post(
                "/api/in-app-messages",
                json={
                    "campaign_name": "Bad Dates",
                    "layout": "card",
                    "title": "Hi",
                    "starts_at": "2026-12-10T10:00:00Z",
                    "ends_at": "2026-12-09T10:00:00Z",
                },
                headers=admin_headers,
            ).status_code
            == 400
        )

    # UI composer, layouts, and device preview markers in templates & JS
    html = (BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8")
    js = (BASE_DIR / "static" / "js" / "app.js").read_text(encoding="utf-8")
    i18n = (BASE_DIR / "static" / "js" / "i18n.js").read_text(encoding="utf-8")

    for marker in ("in_app_messages", "openInAppComposer(", "uploadInAppImage(", "openInAppDeviceTest(", "inAppPreviewMode"):
        assert marker in html and marker in js, f"Missing In-App Messaging marker: {marker}"
    assert "In-App Messaging" in i18n and "الرسائل داخل التطبيق" in i18n
    assert "options.body instanceof FormData" in js
    assert "Array.isArray(data.detail)" in js

    # SQL migration completeness
    inc_sql = (SQL_DIR / "01_incremental_migration.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS public.in_app_messages" in inc_sql


def test_in_app_messaging_live_postgres_crud_and_tracking() -> None:
    """End-to-end PostgreSQL roundtrip for In-App Messaging create, list, active, track, status, delete."""
    from backend.db import db

    if db.mode != "postgres":
        pytest.skip("Requires local PostgreSQL mode")

    def _mock_loader(user_id: str, sb_access_token: str | None = None) -> StaffPrincipal:
        return _make_principal("super_admin", uid=user_id)

    admin_headers = {"Authorization": f"Bearer {create_access_token(_make_principal('super_admin', uid='d1000000-0000-0000-0000-000000000001'))}"}
    created_id: str | None = None

    with patch("backend.security.load_staff_profile", side_effect=_mock_loader):
        try:
            create_resp = client.post(
                "/api/in-app-messages",
                json={
                    "campaign_name": "Pytest E2E In-App Campaign",
                    "layout": "modal",
                    "bg_color": "#FFFFFF",
                    "text_color": "#1E1915",
                    "title": "عرض خاص للتطبيق",
                    "body": "خصم فوري على الطلب الأول",
                    "portrait_image_url": "/static/placeholders/banner-default.svg",
                    "same_landscape_image": True,
                    "primary_button_text": "اطلب الآن",
                    "primary_button_text_color": "#654321",
                    "primary_button_action": "/offers",
                    "target_audience": "all",
                    "trigger_event": "on_app_open",
                    "frequency_limit": "once_per_device",
                    "status": "active",
                },
                headers=admin_headers,
            )
            assert create_resp.status_code == 200
            created = create_resp.json()["data"]
            created_id = created["id"]
            assert created["layout"] == "modal"
            assert created["status"] == "active"

            # Public active endpoint includes the campaign
            active_resp = client.get("/api/in-app-messages/active?trigger_event=on_app_open")
            assert active_resp.status_code == 200
            active_ids = [item["id"] for item in active_resp.json()["data"]]
            assert created_id in active_ids

            # Telemetry tracking increments counters
            imp_resp = client.post(f"/api/in-app-messages/{created_id}/track", json={"event_type": "impression"})
            assert imp_resp.status_code == 200
            assert imp_resp.json()["data"]["impressions_count"] == 1

            clk_resp = client.post(f"/api/in-app-messages/{created_id}/track", json={"event_type": "click"})
            assert clk_resp.status_code == 200
            assert clk_resp.json()["data"]["clicks_count"] == 1

            # Pause campaign & verify hidden from active endpoint
            pause_resp = client.patch(
                f"/api/in-app-messages/{created_id}/status",
                json={"status": "paused"},
                headers=admin_headers,
            )
            assert pause_resp.status_code == 200
            assert pause_resp.json()["data"]["status"] == "paused"

            active_after_pause = client.get("/api/in-app-messages/active?trigger_event=on_app_open")
            assert created_id not in [item["id"] for item in active_after_pause.json()["data"]]
        finally:
            if created_id:
                client.delete(f"/api/in-app-messages/{created_id}", headers=admin_headers)


def test_yemeni_product_flag_ui_and_live_postgres_filter() -> None:
    """Verify is_yemeni UI controls, SQL schema, and end-to-end Postgres filtering."""
    from backend.db import db

    html = (BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8")
    js = (BASE_DIR / "static" / "js" / "app.js").read_text(encoding="utf-8")
    inc_sql = (SQL_DIR / "01_incremental_migration.sql").read_text(encoding="utf-8")

    assert "productForm.is_yemeni" in html
    assert "منتج يمني" in html
    assert "productsFilter.is_yemeni" in html and "is_yemeni" in js
    assert "is_yemeni" in inc_sql

    if db.mode != "postgres":
        pytest.skip("Requires local PostgreSQL mode")

    def _mock_loader(user_id: str, sb_access_token: str | None = None) -> StaffPrincipal:
        return _make_principal("super_admin", uid=user_id)

    admin_headers = {"Authorization": f"Bearer {create_access_token(_make_principal('super_admin', uid='d1000000-0000-0000-0000-000000000001'))}"}
    yemeni_id: str | None = None
    regular_id: str | None = None

    with patch("backend.security.load_staff_profile", side_effect=_mock_loader):
        try:
            y_resp = client.post(
                "/api/products",
                json={
                    "name": "Yemeni Sidr Honey",
                    "name_ar": "عسل سدر دوعني",
                    "price": 25000,
                    "stock": 10,
                    "is_yemeni": True,
                    "is_active": True,
                },
                headers=admin_headers,
            )
            assert y_resp.status_code == 200
            yemeni_id = y_resp.json()["data"]["id"]
            assert y_resp.json()["data"]["is_yemeni"] is True

            r_resp = client.post(
                "/api/products",
                json={
                    "name": "Regular Product",
                    "price": 5000,
                    "stock": 10,
                    "is_yemeni": False,
                    "is_active": True,
                },
                headers=admin_headers,
            )
            assert r_resp.status_code == 200
            regular_id = r_resp.json()["data"]["id"]
            assert r_resp.json()["data"]["is_yemeni"] is False

            admin_list = client.get("/api/products?is_yemeni=true&page_size=200", headers=admin_headers)
            assert admin_list.status_code == 200
            admin_ids = {p["id"] for p in admin_list.json()["data"]}
            assert yemeni_id in admin_ids
            assert regular_id not in admin_ids

            mobile_list = client.get("/api/mobile/products?is_yemeni=true&limit=100")
            assert mobile_list.status_code == 200
            mobile_ids = {p["id"] for p in mobile_list.json()["data"]}
            assert yemeni_id in mobile_ids
            assert regular_id not in mobile_ids

            upd = client.put(
                f"/api/products/{yemeni_id}",
                json={
                    "name": "Yemeni Sidr Honey",
                    "name_ar": "عسل سدر دوعني",
                    "price": 25000,
                    "stock": 10,
                    "is_yemeni": False,
                    "is_active": True,
                },
                headers=admin_headers,
            )
            assert upd.status_code == 200
            assert upd.json()["data"]["is_yemeni"] is False

            mobile_after = client.get("/api/mobile/products?is_yemeni=true&limit=100")
            assert mobile_after.status_code == 200
            assert yemeni_id not in {p["id"] for p in mobile_after.json()["data"]}
        finally:
            if yemeni_id:
                client.delete(f"/api/products/{yemeni_id}", headers=admin_headers)
            if regular_id:
                client.delete(f"/api/products/{regular_id}", headers=admin_headers)


def test_cloud_postgres_url_normalization_readiness_and_supabase_storage() -> None:
    """Verify cloud DB SSL normalization, readiness endpoint, PaaS hosts, and Supabase Storage upload/signing."""
    from dataclasses import replace
    from backend import config as cfg
    from backend import uploads as up
    from backend.db import normalize_database_url

    # 1. Local hosts do not force sslmode; remote cloud hosts enforce sslmode=require
    assert "sslmode" not in normalize_database_url("postgresql://postgres:pw@127.0.0.1:55432/shanza")
    assert "sslmode" not in normalize_database_url("postgresql://postgres:pw@postgres:5432/shanza")
    remote_norm = normalize_database_url("postgresql://postgres:pw@aws-0-ap-northeast-1.pooler.supabase.com:6543/postgres")
    assert "sslmode=require" in remote_norm

    # 2. Readiness endpoint reports DB status cleanly
    ready_resp = client.get("/api/health/ready")
    assert ready_resp.status_code in (200, 503)
    assert "ok" in ready_resp.json()

    # 3. PaaS hostname auto-detection in load_settings()
    with patch.dict("os.environ", {"RENDER_EXTERNAL_HOSTNAME": "shanza-api.onrender.com", "TRUSTED_HOSTS": "api.shanza.ye"}):
        loaded = cfg.load_settings()
        assert "https://shanza-api.onrender.com" in loaded.cors_origins
        assert "shanza-api.onrender.com" in loaded.trusted_hosts
        assert "127.0.0.1" in loaded.trusted_hosts

    # 4. Supabase Storage public & private upload + signed URL generation (mocked HTTP)
    import io
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (4, 4), color=(101, 67, 33)).save(buf, format="PNG")
    minimal_png = buf.getvalue()
    fake_settings = replace(
        up.settings,
        supabase_url="https://demo.supabase.co",
        supabase_service_role_key="service-role-secret",
        supabase_storage_enabled=True,
        media_storage_backend="supabase",
    )

    def _fake_sb_req(method: str, path: str, **kwargs):
        if path.startswith("/storage/v1/object/sign/"):
            return 200, b'{"signedURL":"/object/sign/payment-receipts/demo.png?token=abc"}'
        return 200, b"{}"

    with (
        patch.object(up, "settings", fake_settings),
        patch.object(up, "_supabase_request", side_effect=_fake_sb_req),
    ):
        pub_saved = up.save_validated_image("product-images", minimal_png, "item.png")
        assert pub_saved["url"].startswith("https://demo.supabase.co/storage/v1/object/public/product-images/")

        priv_saved = up.save_validated_image("payment-receipts", minimal_png, "receipt.png")
        assert priv_saved["storage_ref"].startswith("sb-private://payment-receipts/")
        assert priv_saved["url"].startswith("https://demo.supabase.co/storage/v1/object/sign/payment-receipts/")

        resigned = up.sign_media_url(priv_saved["storage_ref"])
        assert resigned is not None and resigned.startswith("https://demo.supabase.co/storage/v1/object/sign/")

    # 5. Pure PostgreSQL persistent media storage roundtrip (public & private buckets)
    from backend.db import db

    if db.mode == "postgres":
        pg_settings = replace(up.settings, media_storage_backend="postgres", supabase_storage_enabled=False)
        with patch.object(up, "settings", pg_settings):
            pg_pub = up.save_validated_image("product-images", minimal_png, "pg_item.png")
            assert pg_pub["url"].startswith("/api/media/public/product-images/")
            pub_resp = client.get(pg_pub["url"])
            assert pub_resp.status_code == 200
            assert pub_resp.headers["content-type"] == "image/png"
            assert len(pub_resp.content) > 0

            pg_priv = up.save_validated_image("payment-receipts", minimal_png, "pg_receipt.png")
            assert pg_priv["storage_ref"].startswith("private://payment-receipts/")
            assert pg_priv["url"].startswith("/api/media/private/payment-receipts/")
            unauth_priv = client.get(pg_priv["url"].split("?", 1)[0])
            assert unauth_priv.status_code == 403
            auth_priv = client.get(pg_priv["url"])
            assert auth_priv.status_code == 200
            assert auth_priv.headers["content-type"] == "image/png"

            db.execute(
                "DELETE FROM public.media_files WHERE filename IN (%s, %s)",
                (pg_pub["filename"], pg_priv["filename"]),
            )

    # 6. Inline JSON parsing & lightweight FCM HTTP v1 dispatch (mocked OAuth2/FCM)
    import json
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from backend import fcm as fcm_mod

    assert fcm_mod._parse_firebase_cert_source("") is None
    assert fcm_mod._parse_firebase_cert_source("{not-json") is None
    parsed_cert = fcm_mod._parse_firebase_cert_source('{"type":"service_account","private_key":"---KEY---"}')
    assert isinstance(parsed_cert, dict) and parsed_cert["type"] == "service_account"

    priv_pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    sa_json = json.dumps(
        {
            "type": "service_account",
            "project_id": "shanza-test-proj",
            "client_email": "fcm@shanza-test-proj.iam.gserviceaccount.com",
            "private_key": priv_pem,
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    )

    fcm_calls: list[tuple[str, bytes]] = []

    def _fake_fcm_http(url: str, body: bytes, headers: dict[str, str], timeout: int = 10):
        fcm_calls.append((url, body))
        if "oauth2.googleapis.com/token" in url:
            return 200, json.dumps({"access_token": "ya29.mock-token", "expires_in": 3600})
        req_payload = json.loads(body.decode("utf-8"))
        if req_payload["message"]["token"] == "stale-token":
            return 404, json.dumps(
                {"error": {"code": 404, "status": "NOT_FOUND", "details": [{"errorCode": "UNREGISTERED"}]}}
            )
        return 200, json.dumps({"name": "projects/shanza-test-proj/messages/1"})

    fcm_mod._TOKEN_CACHE.update({"cache_key": "", "access_token": "", "expires_at": 0.0})
    with (
        patch.dict("os.environ", {"FIREBASE_SERVICE_ACCOUNT_JSON": sa_json}),
        patch.object(fcm_mod, "_http_post_bytes", side_effect=_fake_fcm_http),
        patch.object(fcm_mod.db, "query", return_value=[{"token": "valid-token"}, {"token": "stale-token"}]),
        patch.object(fcm_mod.db, "execute") as mock_db_exec,
    ):
        sent_count = fcm_mod.send_push_to_users(
            ["00000000-0000-0000-0000-000000000001"],
            title="عرض جديد",
            body="وصلت تشكيلة جديدة",
            data={"route": "/orders", "order_id": 42},
        )
    assert sent_count == 1
    assert any("oauth2.googleapis.com/token" in url for url, _ in fcm_calls)
    msg_reqs = [json.loads(b.decode("utf-8")) for url, b in fcm_calls if "messages:send" in url]
    assert len(msg_reqs) == 2
    assert msg_reqs[0]["message"]["data"] == {"route": "/orders", "order_id": "42"}
    android_notif = msg_reqs[0]["message"]["android"]["notification"]
    assert android_notif["channel_id"] == "shanza_high_importance_v3"
    assert android_notif["default_sound"] is True
    assert android_notif["notification_priority"] == "PRIORITY_MAX"
    assert android_notif["visibility"] == "PUBLIC"
    assert msg_reqs[0]["message"]["apns"]["headers"]["apns-priority"] == "10"
    mock_db_exec.assert_called_once()
    assert mock_db_exec.call_args[0][1] == (["stale-token"],)


def test_banner_upload_feedback_arabic_validation_and_alpine_fixes() -> None:
    """Verify Arabic 422 validation errors, banner upload UI feedback helpers, and Alpine expression fixes."""
    def _mock_loader(user_id: str, sb_access_token: str | None = None) -> StaffPrincipal:
        return _make_principal("super_admin", uid=user_id)

    admin_headers = _auth_header("super_admin")
    with patch("backend.security.load_staff_profile", side_effect=_mock_loader):
        empty_resp = client.post("/api/banners", json={"image_url": "   "}, headers=admin_headers)
        assert empty_resp.status_code == 422
        assert "String should have at least 1 character" not in empty_resp.text
        assert "يرجى رفع صورة البانر" in empty_resp.json()["detail"]

        missing_resp = client.post("/api/banners", json={}, headers=admin_headers)
        assert missing_resp.status_code == 422
        assert "صورة البانر" in missing_resp.json()["detail"]

    html = (BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8")
    js = (BASE_DIR / "static" / "js" / "app.js").read_text(encoding="utf-8")
    assert "bannerModalError" in html and "uploadState" in html
    assert "^https?:\\/\\/" not in html
    assert "storeWebsiteHost()" in html
    assert '<template x-for="(bar, bIdx)' in html
    assert "<rect :x=\"bar.x\"" not in html
    assert "_prepareImageForUpload" in js and "_parseUploadResponse" in js


def test_free_otp_delivery_channels_and_yemen_phone_formatting() -> None:
    """Verify Yemen 967 phone formatting, WhatsApp bridge, Email SMTP, Telegram relay, and forgot-password API."""
    from backend import otp_delivery as otp_mod
    from backend.routers import mobile_auth as ma_mod

    assert otp_mod.format_whatsapp_digits("733271647") == "967733271647"
    assert otp_mod.format_whatsapp_digits("٠٧٣٣٢٧١٦٤٧"[1:]) == "967733271647"
    assert otp_mod.format_whatsapp_digits("+967 770-000-001") == "967770000001"
    assert otp_mod.mask_otp_target("ahmed.ali@example.com") == "ah***@example.com"
    assert otp_mod.mask_otp_target("733271647") == "+733***647"

    wa_calls: list[tuple[str, dict]] = []

    def _fake_post(url: str, payload: dict, *, headers=None, timeout: float = 8.0):
        wa_calls.append((url, payload))
        return 200, '{"ok":true}'

    # 1. Automated WhatsApp bridge delivery
    with (
        patch.dict("os.environ", {"WHATSAPP_GATEWAY_URL": "https://wa-bridge.example.com/send-otp"}),
        patch.object(otp_mod, "_http_post_json", side_effect=_fake_post),
    ):
        wa_res = otp_mod.dispatch_password_reset_otp(
            identifier="733271647",
            user_id="00000000-0000-0000-0000-000000000001",
            email=None,
            phone="733271647",
            full_name="أحمد علي",
            code="654321",
        )
    assert wa_res["delivered"] is True
    assert wa_res["channel"] == "whatsapp"
    assert wa_calls[0][1]["phone"] == "967733271647"
    assert "654321" in wa_calls[0][1]["text"]

    # 2. Free Email OTP via SMTP when customer has email and no WhatsApp bridge is configured
    with (
        patch.dict("os.environ", {"SMTP_HOST": "smtp.gmail.com", "SMTP_PORT": "465", "SMTP_USER": "noreply@shanza.ye", "SMTP_PASS": "app-pw"}),
        patch.object(otp_mod.smtplib, "SMTP_SSL") as mock_smtp_ssl,
    ):
        email_res = otp_mod.dispatch_password_reset_otp(
            identifier="ahmed@example.com",
            user_id="00000000-0000-0000-0000-000000000001",
            email="ahmed@example.com",
            phone=None,
            full_name="أحمد",
            code="112233",
        )
    assert email_res["delivered"] is True
    assert email_res["channel"] == "email"
    assert mock_smtp_ssl.return_value.__enter__.return_value.send_message.called

    # 3. Telegram admin relay + safe /forgot-password contract for phone-only users without gateway
    tg_calls: list[tuple[str, dict]] = []

    def _fake_tg_post(url: str, payload: dict, *, headers=None, timeout: float = 8.0):
        tg_calls.append((url, payload))
        return 200, '{"ok":true}'

    with (
        patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "bot123", "TELEGRAM_ADMIN_CHAT_ID": "999888"}),
        patch.object(otp_mod, "_http_post_json", side_effect=_fake_tg_post),
        patch.object(ma_mod, "_find_user_by_identifier", return_value={"id": "00000000-0000-0000-0000-000000000001", "email": None, "phone": "733271647", "full_name": "أحمد"}),
        patch.object(ma_mod, "create_password_reset_code", return_value=("987654", None)),
    ):
        fp = client.post("/api/mobile/auth/forgot-password", json={"phone": "733271647", "identifier": "733271647"})
    assert fp.status_code == 200
    fp_json = fp.json()
    assert fp_json["success"] is True
    assert fp_json["delivery_channel"] == "support"
    assert fp_json["cooldown_seconds"] == 60
    assert "967733271647" in fp_json["support_whatsapp"]
    assert len(tg_calls) == 1 and "987654" in tg_calls[0][1]["text"]


def test_fast_upload_pipeline_cdn_caching_and_fra1_region() -> None:
    """Verify Vercel fra1 region colocation, Edge CDN cache headers + 304 ETag, and instant UI upload helpers."""
    import json
    from dataclasses import replace
    from backend import uploads as up
    from backend.db import db

    vercel_cfg = json.loads((BASE_DIR / "vercel.json").read_text(encoding="utf-8"))
    assert vercel_cfg.get("regions") == ["fra1"]

    html = (BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8")
    js = (BASE_DIR / "static" / "js" / "app.js").read_text(encoding="utf-8")
    assert "displayMediaUrl" in js and "_uploadFormDataWithProgress" in js and "_uploadSingleMedia" in js
    assert "image/webp" in js
    assert "pendingProductUploads" in html and "inapp-portrait" in html and "inapp-landscape" in html

    if db.mode == "postgres":
        import io
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGBA", (8, 8), (120, 70, 30, 200)).save(buf, format="PNG")
        pg_settings = replace(up.settings, media_storage_backend="postgres", supabase_storage_enabled=False)
        with patch.object(up, "settings", pg_settings):
            saved = up.save_validated_image("in-app-messages", buf.getvalue(), "alpha.png")
            r1 = client.get(saved["url"])
            assert r1.status_code == 200
            assert "immutable" in (r1.headers.get("vercel-cdn-cache-control") or "")
            etag = r1.headers.get("etag")
            assert etag
            r_not_modified = client.get(saved["url"], headers={"If-None-Match": etag})
            assert r_not_modified.status_code == 304
            db.execute("DELETE FROM public.media_files WHERE filename = %s", (saved["filename"],))


def test_notification_campaign_dispatches_synchronously_for_serverless() -> None:
    """Ensure push campaigns dispatch FCM synchronously and report delivery status without background loss."""
    from contextlib import contextmanager

    def _mock_loader(user_id: str, sb_access_token: str | None = None) -> StaffPrincipal:
        return _make_principal("super_admin", uid=user_id)

    class _FakeConn:
        def execute(self, sql: str, params=None):
            class _Res:
                def __init__(self, one=None, many=None):
                    self._one = one
                    self._many = many or []

                def fetchone(self):
                    return self._one

                def fetchall(self):
                    return self._many

            if "INSERT INTO public.notification_campaigns" in sql:
                return _Res(one={"id": "00000000-0000-0000-0000-000000000099", "title": "عرض", "body": "خصم"})
            if "FROM public.profiles" in sql:
                return _Res(many=[{"id": "00000000-0000-0000-0000-000000000011"}])
            if "UPDATE public.notification_campaigns" in sql:
                return _Res(
                    one={
                        "id": "00000000-0000-0000-0000-000000000099",
                        "title": "عرض",
                        "body": "خصم",
                        "sent_count": 1,
                    }
                )
            return _Res()

    @contextmanager
    def _fake_tx(actor_id=None):
        yield _FakeConn()

    admin_headers = _auth_header("super_admin")
    with (
        patch("backend.security.load_staff_profile", side_effect=_mock_loader),
        patch("backend.routers.notifications.db.transaction", side_effect=_fake_tx),
        patch("backend.routers.notifications.db.audit"),
        patch("backend.routers.notifications.realtime_hub.notify_user_sync"),
        patch("backend.routers.notifications.is_fcm_configured", return_value=True),
        patch("backend.routers.notifications.send_push_to_users", return_value=1) as mock_send,
    ):
        resp = client.post(
            "/api/notifications/campaigns",
            json={"title": "عرض حصري", "body": "خصم 25% الآن", "target_audience": "all"},
            headers=admin_headers,
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["push_configured"] is True
    assert body["push_sent_count"] == 1
    mock_send.assert_called_once()


def test_free_tier_scaling_s3_fcm_topic_cache_and_legal_routes() -> None:
    """Verify scale indexes SQL, image downscaling, S3/R2 SigV4, FCM topic broadcast, CDN headers, and legal pages."""
    import io
    import json
    from contextlib import contextmanager
    from dataclasses import replace
    from PIL import Image
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from backend import fcm as fcm_mod
    from backend import uploads as up

    # 1. Scale indexes migration exists and covers all critical hot paths
    scale_sql = (SQL_DIR / "07_scale_indexes_and_free_tier.sql").read_text(encoding="utf-8")
    for idx_name in (
        "idx_orders_user_created",
        "idx_order_items_order_id",
        "idx_notifications_user_created",
        "idx_notifications_user_unread",
        "idx_addresses_user_default",
        "idx_reviews_product_public",
        "idx_products_active_listing",
    ):
        assert idx_name in scale_sql, f"Missing scale index: {idx_name}"

    # 2. Large phone camera photo (2200x2200) is safely downscaled <= 1400px
    large_buf = io.BytesIO()
    Image.new("RGB", (2200, 1800), color=(90, 60, 40)).save(large_buf, format="JPEG")
    sanitized_bytes, safe_ext = up.validate_and_sanitize_image(large_buf.getvalue(), "camera.jpg")
    assert safe_ext == ".jpg"
    with Image.open(io.BytesIO(sanitized_bytes)) as resized_img:
        assert max(resized_img.size) <= up.MAX_IMAGE_DIMENSION

    # 3. Pure stdlib AWS SigV4 S3/R2 storage upload & private presigned URL generation
    r2_settings = replace(
        up.settings,
        s3_endpoint_url="https://demo.r2.cloudflarestorage.com",
        s3_bucket="shanza-media",
        s3_access_key_id="test-access-key",
        s3_secret_access_key="test-secret-key",
        s3_region="auto",
        s3_public_base_url="https://pub-demo.r2.dev",
        s3_storage_enabled=True,
        media_storage_backend="s3",
    )

    class _FakeResp:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): return False

    r2_urls: list[str] = []

    def _fake_urlopen(req, timeout=20.0):
        r2_urls.append(req.full_url)
        return _FakeResp()

    small_buf = io.BytesIO()
    Image.new("RGB", (10, 10), color=(10, 20, 30)).save(small_buf, format="PNG")
    with (
        patch.object(up, "settings", r2_settings),
        patch.object(up.urllib.request, "urlopen", side_effect=_fake_urlopen),
    ):
        pub_r2 = up.save_validated_image("product-images", small_buf.getvalue(), "item.png")
        assert pub_r2["url"].startswith("https://pub-demo.r2.dev/product-images/")
        priv_r2 = up.save_validated_image("payment-receipts", small_buf.getvalue(), "rec.png")
        assert priv_r2["storage_ref"].startswith("s3-private://payment-receipts/")
        assert "X-Amz-Signature=" in priv_r2["url"]
    assert len(r2_urls) == 2

    # 4. FCM Topic broadcast O(1) payload + large >50 broadcast routing
    priv_pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    sa_json = json.dumps(
        {
            "type": "service_account",
            "project_id": "shanza-test-proj",
            "client_email": "fcm@shanza-test-proj.iam.gserviceaccount.com",
            "private_key": priv_pem,
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    )
    topic_calls: list[dict] = []

    def _fake_topic_http(url: str, body: bytes, headers: dict, timeout: int = 10):
        if "oauth2.googleapis.com/token" in url:
            return 200, json.dumps({"access_token": "ya29.mock", "expires_in": 3600})
        topic_calls.append(json.loads(body.decode("utf-8")))
        return 200, json.dumps({"name": "projects/shanza-test-proj/messages/topic1"})

    fcm_mod._TOKEN_CACHE.update({"cache_key": "", "access_token": "", "expires_at": 0.0})
    with (
        patch.dict("os.environ", {"FIREBASE_SERVICE_ACCOUNT_JSON": sa_json}),
        patch.object(fcm_mod, "_http_post_bytes", side_effect=_fake_topic_http),
    ):
        ok_topic = fcm_mod.send_push_to_topic("shanza_all", title="عرض", body="تخفيضات", data={"type": "promotion"})
    assert ok_topic is True
    assert len(topic_calls) == 1
    assert topic_calls[0]["message"]["topic"] == "shanza_all"

    # >50 customers broadcast uses Topic instead of 10k per-token calls
    def _mock_loader(user_id: str, sb_access_token: str | None = None) -> StaffPrincipal:
        return _make_principal("super_admin", uid=user_id)

    many_users = [{"id": f"00000000-0000-0000-0000-{i:012d}"} for i in range(60)]

    class _ManyConn:
        def execute(self, sql: str, params=None):
            class _Res:
                def __init__(self, one=None, many=None):
                    self._one = one
                    self._many = many or []
                def fetchone(self): return self._one
                def fetchall(self): return self._many

            if "INSERT INTO public.notification_campaigns" in sql:
                return _Res(one={"id": "00000000-0000-0000-0000-000000000099", "title": "عرض", "body": "خصم"})
            if "FROM public.profiles" in sql:
                return _Res(many=many_users)
            if "UPDATE public.notification_campaigns" in sql:
                return _Res(one={"id": "00000000-0000-0000-0000-000000000099", "sent_count": 60})
            return _Res()

    @contextmanager
    def _many_tx(actor_id=None):
        yield _ManyConn()

    with (
        patch("backend.security.load_staff_profile", side_effect=_mock_loader),
        patch("backend.routers.notifications.db.transaction", side_effect=_many_tx),
        patch("backend.routers.notifications.db.audit"),
        patch("backend.routers.notifications.is_fcm_configured", return_value=True),
        patch("backend.routers.notifications.send_push_to_topic", return_value=True) as mock_topic,
        patch("backend.routers.notifications.send_push_to_users") as mock_per_user,
    ):
        resp = client.post(
            "/api/notifications/campaigns",
            json={"title": "عرض شامل", "body": "لكل العملاء", "target_audience": "all"},
            headers=_auth_header("super_admin"),
        )
    assert resp.status_code == 200
    assert resp.json()["push_sent_count"] == 60
    mock_topic.assert_called_once()
    mock_per_user.assert_not_called()

    # 5. Legal & Deep Link verification endpoints + public storefront Cache-Control headers
    assert client.get("/privacy").status_code == 200
    assert "SHANZA" in client.get("/privacy").text
    assert client.get("/terms").status_code == 200
    assert isinstance(client.get("/.well-known/assetlinks.json").json(), list)
    assert "applinks" in client.get("/.well-known/apple-app-site-association").json()

    if db.mode == "postgres":
        cat_resp = client.get("/api/mobile/categories")
        assert cat_resp.status_code == 200
        assert "s-maxage=" in (cat_resp.headers.get("cache-control") or "")

        # Anonymous caller to /api/in-app-messages/active does not receive private new_customers segment
        iam_resp = client.get("/api/in-app-messages/active")
        assert iam_resp.status_code == 200
        assert "s-maxage=" in (iam_resp.headers.get("cache-control") or "")


def test_otp_channels_settings_status_and_test_endpoint() -> None:
    def _mock_loader(user_id: str, **kwargs):
        return _make_principal("super_admin", uid=user_id)

    stored_row = {
        "key": "otp_channels",
        "value": {
            "whatsapp_gateway_url": "https://bridge.example.com",
            "whatsapp_gateway_token": "super-secret-token",
            "default_country_code": "967",
        },
        "description": "OTP",
    }

    with (
        patch("backend.security.load_staff_profile", side_effect=_mock_loader),
        patch("backend.routers.settings.db.query", return_value=[stored_row]),
    ):
        resp = client.get("/api/settings", headers=_auth_header("super_admin"))
    assert resp.status_code == 200
    items = resp.json()["data"]
    assert items[0]["value"]["whatsapp_gateway_token"] == "***"

    # Updating otp_channels with '***' preserves existing saved token instead of overwriting with '***'
    captured = {}

    def _fake_query_one(sql: str, params=None, actor_id=None):
        if "SELECT value FROM public.store_settings" in sql:
            return {"value": stored_row["value"]}
        if "INSERT INTO public.store_settings" in sql:
            captured["adapted"] = params[1]
            return {
                "key": "otp_channels",
                "value": {
                    "whatsapp_gateway_url": "https://bridge2.example.com",
                    "whatsapp_gateway_token": "super-secret-token",
                    "default_country_code": "967",
                },
            }
        return None

    with (
        patch("backend.security.load_staff_profile", side_effect=_mock_loader),
        patch("backend.routers.settings.db.query_one", side_effect=_fake_query_one),
        patch("backend.routers.settings.db.audit"),
    ):
        put_resp = client.put(
            "/api/settings/otp_channels",
            json={
                "value": {
                    "whatsapp_gateway_url": "https://bridge2.example.com",
                    "whatsapp_gateway_token": "***",
                    "default_country_code": "967",
                }
            },
            headers=_auth_header("super_admin"),
        )
    assert put_resp.status_code == 200
    assert put_resp.json()["data"]["value"]["whatsapp_gateway_token"] == "***"
    saved_obj = captured["adapted"].obj if hasattr(captured["adapted"], "obj") else captured["adapted"]
    assert saved_obj["whatsapp_gateway_token"] == "super-secret-token"

    html = (BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8")
    assert "otpForm.whatsapp_gateway_url" in html
    assert "testOtpDelivery()" in html
    assert (BASE_DIR / "deploy" / "whatsapp-bridge" / "index.js").is_file()

    # Status endpoint reports gateway health safely without exposing raw token
    with (
        patch("backend.security.load_staff_profile", side_effect=_mock_loader),
        patch(
            "backend.routers.settings._load_otp_config",
            return_value={
                "whatsapp_gateway_url": "https://bridge2.example.com",
                "whatsapp_gateway_token": "super-secret-token",
                "default_country_code": "967",
            },
        ),
        patch(
            "backend.routers.settings._probe_whatsapp_gateway_health",
            return_value={"configured": True, "reachable": True, "whatsapp_ready": False, "qr_url": "https://bridge2.example.com/qr"},
        ),
    ):
        st_resp = client.get("/api/settings/otp-channels/status", headers=_auth_header("super_admin"))
    assert st_resp.status_code == 200
    st_data = st_resp.json()["data"]
    assert st_data["has_whatsapp_gateway_token"] is True
    assert "super-secret-token" not in str(st_data)
    assert st_data["bridge"]["qr_url"] == "https://bridge2.example.com/qr"

    # otp-test returns 503 when QR has not been scanned yet, and 200 when ready + dispatched
    with (
        patch("backend.security.load_staff_profile", side_effect=_mock_loader),
        patch(
            "backend.routers.settings._load_otp_config",
            return_value={
                "whatsapp_gateway_url": "https://bridge2.example.com",
                "whatsapp_gateway_token": "super-secret-token",
                "default_country_code": "967",
            },
        ),
        patch(
            "backend.routers.settings._probe_whatsapp_gateway_health",
            return_value={"configured": True, "reachable": True, "whatsapp_ready": False},
        ),
    ):
        not_ready = client.post("/api/settings/otp-test", json={"phone": "733271647"}, headers=_auth_header("super_admin"))
    assert not_ready.status_code == 503

    with (
        patch("backend.security.load_staff_profile", side_effect=_mock_loader),
        patch(
            "backend.routers.settings._load_otp_config",
            return_value={
                "whatsapp_gateway_url": "https://bridge2.example.com",
                "whatsapp_gateway_token": "super-secret-token",
                "default_country_code": "967",
            },
        ),
        patch(
            "backend.routers.settings._probe_whatsapp_gateway_health",
            return_value={"configured": True, "reachable": True, "whatsapp_ready": True},
        ),
        patch("backend.routers.settings._send_via_whatsapp_gateway", return_value=True) as mock_wa_send,
    ):
        ok_resp = client.post("/api/settings/otp-test", json={"phone": "733271647"}, headers=_auth_header("super_admin"))
    assert ok_resp.status_code == 200
    assert ok_resp.json()["target"] == "967733271647"
    mock_wa_send.assert_called_once()


def test_product_color_media_normalization_and_ui_picker() -> None:
    """Verify Arabic-comma/quoted attribute normalization, color_media hydration, and UI color-image picker."""
    from backend.helpers import (
        hydrate_product_color_and_attributes,
        prepare_attributes_for_storage,
        split_attribute_values,
    )

    assert split_attribute_values('"ألعنابي" ، "الابيض" , سماوي') == ["ألعنابي", "الابيض", "سماوي"]
    assert split_attribute_values(['"أسود", أزرق', "أسود"]) == ["أسود", "أزرق"]

    stored = prepare_attributes_for_storage(
        {"اللون": "عنابي ، أبيض"},
        {
            "عنابي": {"hex": "#722f37", "images": ["https://cdn.example.com/burgundy.jpg"]},
            "أبيض": {"hex": "#ffffff", "images": ["https://cdn.example.com/white.jpg"]},
        },
    )
    assert stored["اللون"] == ["عنابي", "أبيض"]
    assert stored["__color_meta"]["عنابي"]["hex"] == "#722F37"

    hydrated = hydrate_product_color_and_attributes({"id": "p1", "attributes": dict(stored)})
    assert "__color_meta" not in (hydrated["attributes"] or {})
    assert hydrated["color_media"]["أبيض"]["images"] == ["https://cdn.example.com/white.jpg"]

    # Legacy DB row with Arabic-comma string heals automatically without schema change
    legacy_hydrated = hydrate_product_color_and_attributes(
        {"id": "p2", "attributes": {"اللون": '"ألعنابي" ، الابيض ، سماوي'}}
    )
    assert legacy_hydrated["attributes"]["اللون"] == ["ألعنابي", "الابيض", "سماوي"]

    html = (BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8")
    js = (BASE_DIR / "static" / "js" / "app.js").read_text(encoding="utf-8")
    for marker in ("togglePresetColor", "addCustomColor", "toggleColorImage", "colorPresets", "productColors"):
        assert marker in html and marker in js, f"Missing visual color-image marker: {marker}"

    if db.mode == "postgres":
        admin_row = db.query_one("SELECT id::text, email FROM public.profiles WHERE role = 'super_admin' LIMIT 1")
        assert admin_row is not None

        def _mock_loader(user_id: str, sb_access_token: str | None = None) -> StaffPrincipal:
            return _make_principal("super_admin", uid=user_id)

        admin_token = create_access_token(_make_principal("super_admin", uid=admin_row["id"]))
        admin_headers = {"Authorization": f"Bearer {admin_token}"}
        created_id: str | None = None
        try:
            with patch("backend.security.load_staff_profile", side_effect=_mock_loader):
                resp = client.post(
                    "/api/products",
                    json={
                        "name": "Color Test Phone",
                        "name_ar": "هاتف تجريبي بألوان",
                        "price": 100000,
                        "stock": 5,
                        "images": [
                            "https://cdn.example.com/c1.jpg",
                            "https://cdn.example.com/c2.jpg",
                        ],
                        "attributes": {"اللون": "عنابي ، أبيض"},
                        "color_media": {
                            "عنابي": {"hex": "#722F37", "images": ["https://cdn.example.com/c1.jpg"]},
                            "أبيض": {"hex": "#FFFFFF", "images": ["https://cdn.example.com/c2.jpg"]},
                        },
                        "is_active": True,
                    },
                    headers=admin_headers,
                )
                assert resp.status_code == 200, resp.text
                body = resp.json()["data"]
                created_id = body["id"]
                assert body["attributes"]["اللون"] == ["عنابي", "أبيض"]
                assert "__color_meta" not in body["attributes"]
                assert body["color_media"]["أبيض"]["images"] == ["https://cdn.example.com/c2.jpg"]

                mob_resp = client.get(f"/api/mobile/products/{created_id}")
                assert mob_resp.status_code == 200, mob_resp.text
                mob_data = mob_resp.json()["data"]
                assert mob_data["attributes"]["اللون"] == ["عنابي", "أبيض"]
                assert "__color_meta" not in mob_data["attributes"]
                assert mob_data["color_media"]["عنابي"]["hex"] == "#722F37"
                assert mob_data["color_media"]["عنابي"]["images"] == ["https://cdn.example.com/c1.jpg"]
        finally:
            if created_id:
                db.execute("DELETE FROM public.inventory_movements WHERE product_id = %s", (created_id,))
                db.execute("DELETE FROM public.products WHERE id = %s", (created_id,))


def test_suppliers_page_ui_rbac_and_live_product_linking() -> None:
    """Verify Suppliers page UI, product supplier selector, RBAC, and live Postgres CRUD & product linkage."""
    html = (BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8")
    js = (BASE_DIR / "static" / "js" / "app.js").read_text(encoding="utf-8")
    i18n = (BASE_DIR / "static" / "js" / "i18n.js").read_text(encoding="utf-8")
    inc_sql = (SQL_DIR / "01_incremental_migration.sql").read_text(encoding="utf-8")
    rls_sql = (SQL_DIR / "03_rls_and_storage.sql").read_text(encoding="utf-8")

    # 1. SQL schema, FK index, and RLS verification
    assert "CREATE TABLE IF NOT EXISTS public.suppliers" in inc_sql
    assert "supplier_id UUID REFERENCES public.suppliers(id) ON DELETE SET NULL" in inc_sql
    assert "idx_products_supplier_id" in inc_sql
    assert "ALTER TABLE public.suppliers ENABLE ROW LEVEL SECURITY" in rls_sql

    # 2. UI markers: Suppliers page (without linked products col), Suppliers & Items page, product selector & filter
    for marker in (
        "setActiveTab('suppliers')",
        "activeTab === 'suppliers'",
        "setActiveTab('supplier_products')",
        "activeTab === 'supplier_products'",
        "اسم المورد",
        "اسم المحل (المتجر)",
        "عنوان المحل (المتجر)",
        "productForm.supplier_id",
        "productsFilter.supplier_id",
        "showSupplierModal",
        "supplierItemsSearch",
        "supplierItemsProducts",
    ):
        assert marker in html, f"Missing Suppliers UI marker in index.html: {marker}"

    # Verify "المنتجات المرتبطة" column was removed from the Suppliers page
    suppliers_section = html.split("activeTab === 'suppliers'", 1)[1].split("</section>", 1)[0]
    assert "المنتجات المرتبطة" not in suppliers_section

    for fn in (
        "loadSuppliers(",
        "openSupplierModal(",
        "saveSupplier(",
        "deleteSupplier(",
        "loadSupplierProductsTab(",
        "searchSupplierForItems(",
        "selectSupplierForItems(",
    ):
        assert fn in js, f"Missing Suppliers JS method: {fn}"
    assert "suppliers: 'المورد'" in i18n
    assert "supplier_products: 'الموردين والأصناف'" in i18n

    # 3. RBAC & validation enforcement
    def _mock_role_loader(user_id: str, sb_access_token: str | None = None) -> StaffPrincipal:
        role = user_id.replace("role-", "") if user_id.startswith("role-") else "super_admin"
        return _make_principal(role, uid=user_id)

    support_headers = {
        "Authorization": f"Bearer {create_access_token(_make_principal('support_agent', uid='role-support_agent'))}"
    }
    admin_headers = {
        "Authorization": f"Bearer {create_access_token(_make_principal('super_admin', uid='d1000000-0000-0000-0000-000000000001'))}"
    }

    with patch("backend.security.load_staff_profile", side_effect=_mock_role_loader):
        # support_agent cannot create suppliers (403)
        forbidden = client.post(
            "/api/suppliers",
            json={
                "name": "مورد تجريبي",
                "phone": "777123456",
                "store_name": "محل التجربة",
                "store_address": "صنعاء - شارع الزبيري",
            },
            headers=support_headers,
        )
        assert forbidden.status_code == 403

        # Blank fields rejected with Arabic error
        bad_payload = client.post(
            "/api/suppliers",
            json={"name": "  ", "phone": "777000111", "store_name": "محل", "store_address": "عنوان"},
            headers=admin_headers,
        )
        assert bad_payload.status_code == 400
        assert "اسم المورد" in bad_payload.json()["detail"]

    if db.mode != "postgres":
        pytest.skip("Requires local PostgreSQL mode")

    supplier_id: str | None = None
    product_id: str | None = None
    try:
        with patch("backend.security.load_staff_profile", side_effect=_mock_role_loader):
            # Create supplier
            s_resp = client.post(
                "/api/suppliers",
                json={
                    "name": "عبدالله الهمداني",
                    "phone": "+967777112233",
                    "store_name": "معرض الهمداني للإلكترونيات",
                    "store_address": "صنعاء - شارع صخر - جوار مول العرب",
                    "notes": "توريد جملة يومي",
                    "is_active": True,
                },
                headers=admin_headers,
            )
            assert s_resp.status_code == 200, s_resp.text
            sup = s_resp.json()["data"]
            supplier_id = sup["id"]
            assert sup["name"] == "عبدالله الهمداني"
            assert sup["phone"] == "+967777112233"
            assert sup["store_name"] == "معرض الهمداني للإلكترونيات"
            assert sup["store_address"] == "صنعاء - شارع صخر - جوار مول العرب"

            # Create product linked to this supplier
            p_resp = client.post(
                "/api/products",
                json={
                    "name": "Supplier Linked Watch",
                    "name_ar": "ساعة ذكية مرتبطة بمورد",
                    "price": 35000,
                    "cost_price": 24000,
                    "stock": 12,
                    "supplier_id": supplier_id,
                    "is_active": True,
                },
                headers=admin_headers,
            )
            assert p_resp.status_code == 200, p_resp.text
            product_id = p_resp.json()["data"]["id"]
            assert p_resp.json()["data"]["supplier_id"] == supplier_id

            # Verify supplier list counts linked product & search works
            s_list = client.get("/api/suppliers?search=الهمداني", headers=admin_headers)
            assert s_list.status_code == 200
            matched = [row for row in s_list.json()["data"] if row["id"] == supplier_id]
            assert len(matched) == 1
            assert matched[0]["products_count"] == 1

            # Verify supplier detail returns linked products & supports item search
            s_detail = client.get(f"/api/suppliers/{supplier_id}", headers=admin_headers)
            assert s_detail.status_code == 200
            detail_prods = s_detail.json()["products"]
            assert product_id in {p["id"] for p in detail_prods}
            assert detail_prods[0]["supplier_name"] == "عبدالله الهمداني"

            s_detail_search = client.get(f"/api/suppliers/{supplier_id}?search=ساعة", headers=admin_headers)
            assert s_detail_search.status_code == 200
            assert product_id in {p["id"] for p in s_detail_search.json()["products"]}

            s_detail_miss = client.get(f"/api/suppliers/{supplier_id}?search=غير_موجود_اطلاقا", headers=admin_headers)
            assert s_detail_miss.status_code == 200
            assert s_detail_miss.json()["products"] == []

            # Verify product list & detail hydrate supplier fields and filter by supplier_id
            p_filtered = client.get(f"/api/products?supplier_id={supplier_id}", headers=admin_headers)
            assert p_filtered.status_code == 200
            p_rows = p_filtered.json()["data"]
            assert len(p_rows) == 1
            assert p_rows[0]["id"] == product_id
            assert p_rows[0]["supplier_name"] == "عبدالله الهمداني"
            assert p_rows[0]["supplier_store_name"] == "معرض الهمداني للإلكترونيات"
            assert p_rows[0]["supplier_phone"] == "+967777112233"
            assert p_rows[0]["supplier_store_address"] == "صنعاء - شارع صخر - جوار مول العرب"

            p_none = client.get("/api/products?supplier_id=none&page_size=200", headers=admin_headers)
            assert p_none.status_code == 200
            assert product_id not in {r["id"] for r in p_none.json()["data"]}

            # Update supplier store address & verify reflected on product detail
            s_upd = client.put(
                f"/api/suppliers/{supplier_id}",
                json={
                    "name": "عبدالله الهمداني",
                    "phone": "+967777112233",
                    "store_name": "مركز الهمداني التجاري",
                    "store_address": "صنعاء - شارع حدة",
                    "is_active": True,
                },
                headers=admin_headers,
            )
            assert s_upd.status_code == 200
            p_det = client.get(f"/api/products/{product_id}", headers=admin_headers)
            assert p_det.status_code == 200
            assert p_det.json()["data"]["supplier_store_name"] == "مركز الهمداني التجاري"
            assert p_det.json()["data"]["supplier_store_address"] == "صنعاء - شارع حدة"

            # Public mobile storefront must NOT leak supplier information
            mob_det = client.get(f"/api/mobile/products/{product_id}")
            assert mob_det.status_code == 200
            for private_key in ("supplier_id", "supplier_name", "supplier_phone", "supplier_store_name", "supplier_store_address"):
                assert private_key not in mob_det.json()["data"]

            # Deleting supplier sets product.supplier_id = NULL without deleting product
            s_del = client.delete(f"/api/suppliers/{supplier_id}", headers=admin_headers)
            assert s_del.status_code == 200
            supplier_id = None

            p_after = client.get(f"/api/products/{product_id}", headers=admin_headers)
            assert p_after.status_code == 200
            assert p_after.json()["data"]["supplier_id"] is None
            assert p_after.json()["data"]["supplier_name"] is None
    finally:
        if product_id:
            db.execute("DELETE FROM public.inventory_movements WHERE product_id = %s", (product_id,))
            db.execute("DELETE FROM public.products WHERE id = %s", (product_id,))
        if supplier_id:
            db.execute("DELETE FROM public.suppliers WHERE id = %s", (supplier_id,))












