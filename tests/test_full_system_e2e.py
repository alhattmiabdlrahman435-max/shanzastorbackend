"""Comprehensive live PostgreSQL end-to-end verification across every SHANZA system feature."""

from __future__ import annotations

import io
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.db import db
from backend.security import (
    StaffPrincipal,
    create_access_token,
    hash_password,
    verify_password,
)
from server import app

client = TestClient(app)


def _png_bytes(width: int = 24, height: int = 24, color: tuple[int, int, int] = (101, 67, 33)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=color).save(buf, format="PNG")
    return buf.getvalue()


def _make_admin_headers() -> tuple[dict[str, str], str]:
    row = db.query_one(
        "SELECT id::text, email, full_name, role FROM public.profiles WHERE role = 'super_admin' AND is_blocked = false LIMIT 1"
    )
    assert row is not None, "Expected active super_admin profile in live DB"
    principal = StaffPrincipal(
        id=row["id"],
        email=row["email"],
        full_name=row["full_name"] or "Super Admin",
        phone=None,
        avatar_url=None,
        role=row["role"],
        is_blocked=False,
    )
    return {"Authorization": f"Bearer {create_access_token(principal)}"}, row["id"]


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_end_to_end_admin_catalog_marketing_orders_support_and_mobile_journey() -> None:
    """Exercises every dashboard & mobile feature end-to-end against live PostgreSQL and WebSockets."""
    suffix = uuid.uuid4().hex[:8]
    admin_headers, admin_id = _make_admin_headers()

    created_staff_id: str | None = None
    created_customer_id: str | None = None
    cat_id: str | None = None
    brand_id: str | None = None
    prod_id: str | None = None
    var_id: str | None = None
    banner_id: str | None = None
    coupon_id: str | None = None
    sale_id: str | None = None
    zone_id: str | None = None
    pay_account_id: str | None = None
    iam_id: str | None = None
    review_id: str | None = None
    manual_order_id: str | None = None
    mobile_cod_order_id: str | None = None
    mobile_transfer_order_id: str | None = None
    original_maintenance_setting: dict | None = None
    uploaded_media_keys: list[str] = []
    campaign_id: str | None = None

    try:
        # ------------------------------------------------------------------
        # 1. System Health, Legal Pages, Metrics, Audit Logs & Store Settings
        # ------------------------------------------------------------------
        assert client.get("/").status_code == 200
        assert client.get("/api/health").json()["ok"] is True
        ready_resp = client.get("/api/health/ready")
        assert ready_resp.status_code == 200 and ready_resp.json()["ok"] is True
        sys_resp = client.get("/api/system/status", headers=admin_headers)
        assert sys_resp.status_code == 200
        assert client.get("/privacy").status_code == 200
        assert client.get("/terms").status_code == 200
        assert isinstance(client.get("/.well-known/assetlinks.json").json(), list)
        assert "applinks" in client.get("/.well-known/apple-app-site-association").json()

        metrics_resp = client.get("/api/dashboard/metrics", headers=admin_headers)
        assert metrics_resp.status_code == 200
        assert "kpis" in metrics_resp.json() and "charts" in metrics_resp.json()

        audit_resp = client.get("/api/audit-logs?limit=5", headers=admin_headers)
        assert audit_resp.status_code == 200

        settings_resp = client.get("/api/settings", headers=admin_headers)
        assert settings_resp.status_code == 200
        settings_rows = settings_resp.json().get("data", [])
        maint_row = next((s for s in settings_rows if s["key"] == "maintenance_mode"), None)
        if maint_row:
            original_maintenance_setting = maint_row["value"]

        # Toggle maintenance mode ON -> verify mobile storefront/settings reflects it -> restore OFF
        put_maint = client.put(
            "/api/settings/maintenance_mode",
            json={"enabled": True, "message_ar": f"صيانة تجريبية {suffix}"},
            headers=admin_headers,
        )
        assert put_maint.status_code == 200, put_maint.text
        mob_settings = client.get("/api/mobile/storefront/settings").json()["data"]
        mob_maint = next((r for r in mob_settings if r["key"] == "maintenance_mode"), None)
        assert mob_maint is not None and mob_maint["value"]["enabled"] is True

        client.put(
            "/api/settings/maintenance_mode",
            json=original_maintenance_setting or {"enabled": False, "message_ar": "المتجر يعمل بشكل طبيعي"},
            headers=admin_headers,
        )

        # ------------------------------------------------------------------
        # 2. Staff Auth (/api/auth/*) & Staff Management (/api/staff*)
        # ------------------------------------------------------------------
        staff_email = f"staff_{suffix}@shanza.ye"
        staff_pass_1 = f"Staff@{suffix}1!"
        staff_pass_2 = f"Staff@{suffix}2!"
        create_staff = client.post(
            "/api/staff",
            json={
                "email": staff_email,
                "password": staff_pass_1,
                "full_name": f"موظف اختبار {suffix}",
                "phone": "+967771112233",
                "role": "support_agent",
            },
            headers=admin_headers,
        )
        assert create_staff.status_code == 200, create_staff.text
        created_staff_id = create_staff.json()["data"]["id"]
        assert client.get("/api/staff", headers=admin_headers).status_code == 200

        login_resp = client.post(
            "/api/auth/login",
            json={"email": staff_email, "password": staff_pass_1},
        )
        assert login_resp.status_code == 200, login_resp.text
        staff_token = login_resp.json()["token"]
        staff_headers = {"Authorization": f"Bearer {staff_token}"}

        me_resp = client.get("/api/auth/me", headers=staff_headers)
        assert me_resp.status_code == 200, me_resp.text
        assert me_resp.json()["user"]["email"] == staff_email

        upd_me = client.put(
            "/api/auth/me",
            json={"full_name": f"موظف محدث {suffix}", "phone": "+967771112244"},
            headers=staff_headers,
        )
        assert upd_me.status_code == 200, upd_me.text

        chg_pw = client.put(
            "/api/auth/me/password",
            json={"current_password": staff_pass_1, "new_password": staff_pass_2},
            headers=staff_headers,
        )
        assert chg_pw.status_code == 200, chg_pw.text
        assert client.post("/api/auth/login", json={"email": staff_email, "password": staff_pass_2}).status_code == 200
        assert client.post("/api/auth/logout", headers=staff_headers).status_code == 200

        upd_staff = client.put(
            f"/api/staff/{created_staff_id}",
            json={"role": "order_operator", "is_blocked": False},
            headers=admin_headers,
        )
        assert upd_staff.status_code == 200, upd_staff.text

        # ------------------------------------------------------------------
        # 3. Upload, Categories, Brands, Products, Variations & Inventory
        # ------------------------------------------------------------------
        up_img = client.post(
            "/api/uploads/image",
            data={"bucket": "product-images"},
            files={"file": ("e2e_prod.png", _png_bytes(40, 40), "image/png")},
            headers=admin_headers,
        )
        assert up_img.status_code == 200, up_img.text
        uploaded_img_url = up_img.json()["url"]
        if "/api/media/" in uploaded_img_url:
            assert client.get(uploaded_img_url).status_code == 200
            uploaded_media_keys.append(uploaded_img_url.split("/api/media/public/")[-1])

        cat_resp = client.post(
            "/api/categories",
            json={
                "name": f"Cat {suffix}",
                "name_ar": f"تصنيف {suffix}",
                "name_en": f"Category {suffix}",
                "image_url": uploaded_img_url,
                "sort_order": 1,
                "is_active": True,
            },
            headers=admin_headers,
        )
        assert cat_resp.status_code == 200, cat_resp.text
        cat_id = cat_resp.json()["data"]["id"]
        assert client.put(
            f"/api/categories/{cat_id}",
            json={
                "name": f"Cat {suffix}",
                "name_ar": f"تصنيف معدل {suffix}",
                "name_en": f"Category Edited {suffix}",
                "is_active": True,
            },
            headers=admin_headers,
        ).status_code == 200
        assert any(c["id"] == cat_id for c in client.get("/api/categories", headers=admin_headers).json()["data"])

        brand_resp = client.post(
            "/api/brands",
            json={
                "name": f"Brand {suffix}",
                "name_ar": f"ماركة {suffix}",
                "name_en": f"Brand {suffix}",
                "logo_url": uploaded_img_url,
                "is_featured": True,
                "is_active": True,
            },
            headers=admin_headers,
        )
        assert brand_resp.status_code == 200, brand_resp.text
        brand_id = brand_resp.json()["data"]["id"]
        assert client.put(
            f"/api/brands/{brand_id}",
            json={"name": f"Brand {suffix}", "name_ar": f"ماركة معدلة {suffix}", "is_active": True},
            headers=admin_headers,
        ).status_code == 200
        assert any(b["id"] == brand_id for b in client.get("/api/brands", headers=admin_headers).json()["data"])

        prod_resp = client.post(
            "/api/products",
            json={
                "sku": f"E2E-{suffix}",
                "name": f"Product {suffix}",
                "name_ar": f"منتج اختباري {suffix}",
                "name_en": f"E2E Product {suffix}",
                "description_ar": "وصف تفصيلي للمنتج",
                "description_en": "Detailed product description",
                "price": 5000,
                "sale_price": 4000,
                "cost_price": 2500,
                "category_id": cat_id,
                "brand_id": brand_id,
                "stock": 12,
                "low_stock_threshold": 3,
                "has_variations": True,
                "thumbnail": uploaded_img_url,
                "images": [uploaded_img_url],
                "is_featured": True,
                "is_yemeni": True,
                "is_active": True,
                "attributes": {"اللون": ["أحمر", "أسود"]},
            },
            headers=admin_headers,
        )
        assert prod_resp.status_code == 200, prod_resp.text
        prod_id = prod_resp.json()["data"]["id"]
        assert client.get(f"/api/products/{prod_id}", headers=admin_headers).status_code == 200
        assert client.put(
            f"/api/products/{prod_id}",
            json={
                "sku": f"E2E-{suffix}",
                "name": f"Product {suffix}",
                "name_ar": f"منتج اختباري محدث {suffix}",
                "name_en": f"E2E Product {suffix}",
                "price": 5000,
                "sale_price": 4000,
                "cost_price": 2500,
                "category_id": cat_id,
                "brand_id": brand_id,
                "stock": 12,
                "is_yemeni": True,
                "is_active": True,
                "has_variations": True,
                "thumbnail": uploaded_img_url,
                "images": [uploaded_img_url],
            },
            headers=admin_headers,
        ).status_code == 200

        var_resp = client.post(
            f"/api/products/{prod_id}/variations",
            json={
                "sku": f"E2E-{suffix}-RED",
                "attributes": {"اللون": "أحمر"},
                "price": 5000,
                "sale_price": 4000,
                "stock": 8,
                "is_active": True,
            },
            headers=admin_headers,
        )
        assert var_resp.status_code == 200, var_resp.text
        var_id = var_resp.json()["data"]["id"]
        assert len(client.get(f"/api/products/{prod_id}/variations", headers=admin_headers).json()["data"]) == 1
        assert client.put(
            f"/api/variations/{var_id}",
            json={"sku": f"E2E-{suffix}-RED", "attributes": {"اللون": "أحمر"}, "price": 5000, "sale_price": 4000, "stock": 10, "is_active": True},
            headers=admin_headers,
        ).status_code == 200

        inv_adj = client.post(
            "/api/inventory/adjust",
            json={
                "product_id": prod_id,
                "change_qty": 3,
                "reason": "restock",
                "notes": "إضافة مخزون اختبارية",
            },
            headers=admin_headers,
        )
        assert inv_adj.status_code == 200, inv_adj.text
        assert client.get(f"/api/inventory/movements?product_id={prod_id}", headers=admin_headers).status_code == 200

        # ------------------------------------------------------------------
        # 4. Banners, Coupons, Flash Sales, In-App Messages, Shipping, Payments
        # ------------------------------------------------------------------
        ban_resp = client.post(
            "/api/banners",
            json={
                "image_url": uploaded_img_url,
                "title": f"بانر {suffix}",
                "subtitle": "عرض حصري",
                "action_type": "none",
                "sort_order": 1,
                "is_active": True,
            },
            headers=admin_headers,
        )
        assert ban_resp.status_code == 200, ban_resp.text
        banner_id = ban_resp.json()["data"]["id"]
        assert client.put(
            f"/api/banners/{banner_id}",
            json={"image_url": uploaded_img_url, "title": f"بانر معدل {suffix}", "is_active": True},
            headers=admin_headers,
        ).status_code == 200
        assert client.get("/api/banners", headers=admin_headers).status_code == 200

        coupon_code = f"E2E{suffix[:4].upper()}"
        now_utc = datetime.now(timezone.utc)
        coup_resp = client.post(
            "/api/coupons",
            json={
                "code": coupon_code,
                "description": "كوبون اختباري 20%",
                "discount_type": "percentage",
                "discount_value": 20,
                "min_order_amount": 1000,
                "max_discount": 500,
                "usage_limit": 50,
                "per_user_limit": 5,
                "is_active": True,
                "starts_at": (now_utc - timedelta(hours=1)).isoformat(),
                "expires_at": (now_utc + timedelta(days=2)).isoformat(),
            },
            headers=admin_headers,
        )
        assert coup_resp.status_code == 200, coup_resp.text
        coupon_id = coup_resp.json()["data"]["id"]
        assert client.get("/api/coupons", headers=admin_headers).status_code == 200
        assert client.put(
            f"/api/coupons/{coupon_id}",
            json={
                "code": coupon_code,
                "discount_type": "percentage",
                "discount_value": 20,
                "max_discount": 500,
                "is_active": True,
            },
            headers=admin_headers,
        ).status_code == 200
        val_coup = client.post(
            "/api/coupons/validate",
            json={"code": coupon_code, "subtotal": 4000},
            headers=admin_headers,
        )
        assert val_coup.status_code == 200 and val_coup.json()["data"]["valid"] is True
        assert float(val_coup.json()["data"]["discount_amount"]) == 500.0

        fs_resp = client.post(
            "/api/flash-sales",
            json={
                "title": f"فلاش {suffix}",
                "description": "تخفيضات سريعة",
                "starts_at": (now_utc - timedelta(minutes=10)).isoformat(),
                "ends_at": (now_utc + timedelta(hours=6)).isoformat(),
                "is_active": True,
            },
            headers=admin_headers,
        )
        assert fs_resp.status_code == 200, fs_resp.text
        sale_id = fs_resp.json()["data"]["id"]
        fs_item = client.post(
            f"/api/flash-sales/{sale_id}/items",
            json={"product_id": prod_id, "flash_price": 3200, "stock_limit": 10, "sort_order": 1},
            headers=admin_headers,
        )
        assert fs_item.status_code == 200, fs_item.text
        fs_item_id = fs_item.json()["data"]["id"]
        assert client.put(
            f"/api/flash-sales/{sale_id}",
            json={
                "title": f"فلاش محدث {suffix}",
                "starts_at": (now_utc - timedelta(minutes=10)).isoformat(),
                "ends_at": (now_utc + timedelta(hours=6)).isoformat(),
                "is_active": True,
            },
            headers=admin_headers,
        ).status_code == 200
        assert client.get("/api/flash-sales", headers=admin_headers).status_code == 200
        mob_fs = client.get("/api/mobile/storefront/flash-sales/active")
        assert mob_fs.status_code == 200

        iam_resp = client.post(
            "/api/in-app-messages",
            json={
                "campaign_name": f"IAM {suffix}",
                "layout": "modal",
                "title": f"ترحيب {suffix}",
                "body": "عرض خاص",
                "target_audience": "all",
                "trigger_event": "on_app_open",
                "status": "active",
            },
            headers=admin_headers,
        )
        assert iam_resp.status_code == 200, iam_resp.text
        iam_id = iam_resp.json()["data"]["id"]
        assert client.patch(
            f"/api/in-app-messages/{iam_id}/status",
            json={"status": "paused"},
            headers=admin_headers,
        ).status_code == 200
        assert client.patch(
            f"/api/in-app-messages/{iam_id}/status",
            json={"status": "active"},
            headers=admin_headers,
        ).status_code == 200

        test_gov = f"محافظة_شاملة_{suffix}"
        zone_resp = client.post(
            "/api/shipping/zones",
            json={
                "governorate": test_gov,
                "district": "المركز",
                "shipping_fee": 1200,
                "free_shipping_threshold": 50000,
                "estimated_days_min": 1,
                "estimated_days_max": 2,
                "is_active": True,
            },
            headers=admin_headers,
        )
        assert zone_resp.status_code == 200, zone_resp.text
        zone_id = zone_resp.json()["data"]["id"]
        assert client.get("/api/shipping/zones", headers=admin_headers).status_code == 200

        pay_code = f"e2ebank_{suffix[:4]}"
        pay_acc_resp = client.post(
            "/api/payments/accounts",
            json={
                "method_code": pay_code,
                "name_ar": f"بنك اختبار {suffix}",
                "name_en": f"Test Bank {suffix}",
                "account_name": "SHANZA Store",
                "account_number": "123456789",
                "requires_receipt": True,
                "sort_order": 5,
                "is_active": True,
            },
            headers=admin_headers,
        )
        assert pay_acc_resp.status_code == 200, pay_acc_resp.text
        pay_account_id = pay_acc_resp.json()["data"]["id"]
        assert client.put(
            f"/api/payments/accounts/{pay_account_id}",
            json={
                "method_code": pay_code,
                "name_ar": f"بنك اختبار محدث {suffix}",
                "name_en": f"Test Bank {suffix}",
                "requires_receipt": True,
                "is_active": True,
            },
            headers=admin_headers,
        ).status_code == 200
        assert client.get("/api/payments/accounts", headers=admin_headers).status_code == 200

        # ------------------------------------------------------------------
        # 5. Customer Full Mobile Lifecycle + Realtime WebSocket + Support + Reviews
        # ------------------------------------------------------------------
        cust_phone = f"+96777{int(suffix, 16) % 10000000:07d}"
        cust_email = f"cust_{suffix}@shanza.ye"
        cust_pass_1 = f"Cust@{suffix}1!"
        cust_pass_2 = f"Cust@{suffix}2!"

        reg = client.post(
            "/api/mobile/auth/register",
            json={
                "email": cust_email,
                "phone": cust_phone,
                "password": cust_pass_1,
                "full_name": f"عميل شامل {suffix}",
                "address": "الشارع العام",
                "city": test_gov,
            },
        )
        assert reg.status_code == 200, reg.text
        created_customer_id = reg.json()["user"]["id"]
        cust_token = reg.json()["access_token"]
        cust_refresh = reg.json()["refresh_token"]
        cust_headers = {"Authorization": f"Bearer {cust_token}"}

        # Refresh & Logout & Re-login & Password reset code flow
        ref_resp = client.post("/api/mobile/auth/refresh", json={"refresh_token": cust_refresh})
        assert ref_resp.status_code == 200, ref_resp.text
        cust_headers = {"Authorization": f"Bearer {ref_resp.json()['access_token']}"}
        assert client.get("/api/mobile/auth/me", headers=cust_headers).status_code == 200

        # Customer profile + avatar
        assert client.get("/api/mobile/profile", headers=cust_headers).status_code == 200
        assert client.put(
            "/api/mobile/profile",
            json={"full_name": f"عميل محدث {suffix}", "phone": cust_phone},
            headers=cust_headers,
        ).status_code == 200
        av_up = client.post(
            "/api/mobile/profile/avatar",
            files={"file": ("avatar.png", _png_bytes(32, 32), "image/png")},
            headers=cust_headers,
        )
        assert av_up.status_code == 200, av_up.text
        assert client.delete("/api/mobile/profile/avatar", headers=cust_headers).status_code == 200

        # Admin customers list, detail, reset-code, block/unblock
        assert client.get(f"/api/customers?search={cust_phone}", headers=admin_headers).status_code == 200
        assert client.get(f"/api/customers/{created_customer_id}", headers=admin_headers).status_code == 200
        rc_resp = client.post(f"/api/customers/{created_customer_id}/reset-code", headers=admin_headers)
        assert rc_resp.status_code == 200, rc_resp.text
        assert client.put(
            f"/api/customers/{created_customer_id}/block",
            json={"is_blocked": True, "blocked_reason": "اختبار حظر"},
            headers=admin_headers,
        ).status_code == 200
        assert client.get("/api/mobile/auth/me", headers=cust_headers).status_code == 403
        assert client.put(
            f"/api/customers/{created_customer_id}/block",
            json={"is_blocked": False},
            headers=admin_headers,
        ).status_code == 200

        # Change password -> logout -> login
        assert client.put(
            "/api/mobile/auth/password",
            json={"current_password": cust_pass_1, "new_password": cust_pass_2},
            headers=cust_headers,
        ).status_code == 200
        assert client.post(
            "/api/mobile/auth/logout",
            json={"refresh_token": ref_resp.json()["refresh_token"]},
            headers=cust_headers,
        ).status_code == 200
        relogin = client.post(
            "/api/mobile/auth/login",
            json={"identifier": cust_phone, "password": cust_pass_2},
        )
        assert relogin.status_code == 200, relogin.text
        cust_headers = {"Authorization": f"Bearer {relogin.json()['access_token']}"}
        cust_token = relogin.json()["access_token"]

        # Public Storefront Mobile APIs + coupon validation + IAM tracking
        for ep in (
            "/api/mobile/banners",
            "/api/mobile/brands",
            "/api/mobile/categories",
            "/api/mobile/products",
            f"/api/mobile/products/{prod_id}",
            "/api/mobile/storefront/payment-accounts",
            "/api/mobile/storefront/shipping-zones",
            "/api/mobile/storefront/settings",
        ):
            assert client.get(ep).status_code == 200, ep

        assert client.post(
            "/api/mobile/coupons/validate",
            json={"code": coupon_code, "subtotal": 4000},
            headers=cust_headers,
        ).json()["data"]["valid"] is True
        assert client.post(
            f"/api/in-app-messages/{iam_id}/track",
            json={"event_type": "impression"},
            headers=cust_headers,
        ).status_code == 200

        # Addresses CRUD
        addrs = client.get("/api/mobile/addresses", headers=cust_headers).json()["data"]
        addr_id = addrs[0]["id"]
        addr_detail = client.get(f"/api/mobile/addresses/{addr_id}", headers=cust_headers)
        assert addr_detail.status_code == 200
        new_addr = client.post(
            "/api/mobile/addresses",
            json={"address_line1": "حي السلام", "city": test_gov, "is_default": False},
            headers=cust_headers,
        )
        assert new_addr.status_code == 200, new_addr.text
        new_addr_id = new_addr.json()["data"]["id"]
        assert client.put(
            f"/api/mobile/addresses/{new_addr_id}",
            json={"address_line1": "حي السلام المعدل", "city": test_gov, "is_default": False},
            headers=cust_headers,
        ).status_code == 200
        assert client.delete(f"/api/mobile/addresses/{new_addr_id}", headers=cust_headers).status_code == 200

        # Wishlist & Cart & Cart Sync
        assert client.post("/api/mobile/wishlist", json={"product_id": prod_id}, headers=cust_headers).status_code == 200
        assert any(w["product_id"] == prod_id for w in client.get("/api/mobile/wishlist", headers=cust_headers).json()["data"])
        assert client.delete(f"/api/mobile/wishlist/{prod_id}", headers=cust_headers).status_code == 200

        add_cart = client.post(
            "/api/mobile/cart",
            json={"product_id": prod_id, "variation_id": var_id, "quantity": 2},
            headers=cust_headers,
        )
        assert add_cart.status_code == 200, add_cart.text
        cart_item_id = add_cart.json()["data"]["id"]
        assert client.patch(f"/api/mobile/cart/{cart_item_id}", json={"quantity": 3}, headers=cust_headers).status_code == 200
        assert client.post(
            "/api/mobile/cart/sync",
            json={"items": [{"product_id": prod_id, "variation_id": var_id, "quantity": 1}]},
            headers=cust_headers,
        ).status_code == 200
        assert client.delete("/api/mobile/cart", headers=cust_headers).status_code == 200

        # Mobile Order 1: COD with coupon -> Cancel -> Stock & Coupon verified
        var_before = next(
            v for v in client.get(f"/api/products/{prod_id}/variations", headers=admin_headers).json()["data"]
            if v["id"] == var_id
        )["stock"]
        cod_order = client.post(
            "/api/mobile/orders",
            json={
                "address_id": addr_id,
                "payment_method": "cash",
                "coupon_code": coupon_code,
                "shipping_zone_id": zone_id,
                "notes": "طلب كاش مع كوبون",
                "items": [{"product_id": prod_id, "variation_id": var_id, "product_name": f"منتج اختباري {suffix}", "price": 4000, "quantity": 2}],
            },
            headers=cust_headers,
        )
        assert cod_order.status_code == 200, cod_order.text
        mobile_cod_order_id = cod_order.json()["data"]["id"]
        assert float(cod_order.json()["data"]["discount"]) == 500.0
        assert client.get(f"/api/coupons/{coupon_id}/usages", headers=admin_headers).status_code == 200

        var_after_order = next(
            v for v in client.get(f"/api/products/{prod_id}/variations", headers=admin_headers).json()["data"]
            if v["id"] == var_id
        )["stock"]
        assert var_after_order == var_before - 2

        assert client.get(f"/api/mobile/orders/{mobile_cod_order_id}", headers=cust_headers).status_code == 200
        cancel_resp = client.post(f"/api/mobile/orders/{mobile_cod_order_id}/cancel", headers=cust_headers)
        assert cancel_resp.status_code == 200, cancel_resp.text
        var_after_cancel = next(
            v for v in client.get(f"/api/products/{prod_id}/variations", headers=admin_headers).json()["data"]
            if v["id"] == var_id
        )["stock"]
        assert var_after_cancel == var_before

        # Mobile Order 2: Bank Transfer Receipt + Staff Transfer Verification + Lifecycle + Delivery + WS Live Events
        rcpt_up = client.post(
            "/api/mobile/orders/receipt",
            files={"file": ("receipt.png", _png_bytes(50, 50), "image/png")},
            headers=cust_headers,
        )
        assert rcpt_up.status_code == 200, rcpt_up.text
        receipt_signed_url = rcpt_up.json()["url"]
        receipt_raw_url = rcpt_up.json().get("raw_url") or receipt_signed_url
        if "/api/media/private/" in receipt_signed_url:
            assert client.get(receipt_signed_url).status_code == 200
            unsigned_url = receipt_signed_url.split("?", 1)[0]
            assert client.get(unsigned_url).status_code in (401, 403)

        # Out-of-stock mobile order must fail cleanly with 400
        oos_order = client.post(
            "/api/mobile/orders",
            json={
                "address_id": addr_id,
                "payment_method": "cash",
                "shipping_zone_id": zone_id,
                "items": [{"product_id": prod_id, "product_name": f"منتج اختباري {suffix}", "price": 4000, "quantity": 9999}],
            },
            headers=cust_headers,
        )
        assert oos_order.status_code == 400

        tr_order = client.post(
            "/api/mobile/orders",
            json={
                "address_id": addr_id,
                "payment_method": pay_code,
                "payment_reference": f"REF-{suffix}",
                "payment_receipt_url": receipt_raw_url,
                "shipping_zone_id": zone_id,
                "items": [{"product_id": prod_id, "product_name": f"منتج اختباري {suffix}", "price": 4000, "quantity": 1}],
            },
            headers=cust_headers,
        )
        assert tr_order.status_code == 200, tr_order.text
        mobile_transfer_order_id = tr_order.json()["data"]["id"]

        transfers = client.get("/api/payments/transfers", headers=admin_headers)
        assert transfers.status_code == 200
        assert client.post(
            f"/api/payments/transfers/{mobile_transfer_order_id}/verify",
            json={"payment_status": "paid", "note": "تم التحقق من الحوالة"},
            headers=admin_headers,
        ).status_code == 200

        # Update order delivery + transitions + Realtime WebSocket check
        assert client.put(
            f"/api/orders/{mobile_transfer_order_id}/delivery",
            json={"assigned_driver_name": "مندوب اختبار", "assigned_driver_phone": "770000111", "tracking_number": f"TRK-{suffix}"},
            headers=admin_headers,
        ).status_code == 200

        with client.websocket_connect(f"/ws/mobile/events?token={cust_token}") as ws:
            ws.send_text("ping")
            assert ws.receive_json() == {"type": "pong"}

            # Confirm order -> customer should receive live WS notification/order event
            for st in ("confirmed", "processing", "shipped", "delivered"):
                st_resp = client.put(
                    f"/api/orders/{mobile_transfer_order_id}/status",
                    json={"status": st, "note": f"تحديث إلى {st}"},
                    headers=admin_headers,
                )
                assert st_resp.status_code == 200, st_resp.text
            ws_event = ws.receive_json()
            assert ws_event["type"] in {"order_updated", "notification_created"}

        # Admin manual order create + detail
        man_order = client.post(
            "/api/orders",
            json={
                "user_id": created_customer_id,
                "customer_name": f"عميل يدوي {suffix}",
                "customer_phone": cust_phone,
                "governorate": test_gov,
                "address_line1": "طلب مباشر من اللوحة",
                "payment_method": "cash",
                "items": [{"product_id": prod_id, "product_name": f"منتج اختباري {suffix}", "price": 4000, "quantity": 1}],
            },
            headers=admin_headers,
        )
        assert man_order.status_code == 200, man_order.text
        manual_order_id = man_order.json()["data"]["order_id"]
        assert client.get(f"/api/orders/{manual_order_id}", headers=admin_headers).status_code == 200

        # Reviews: Customer submit -> update -> Mobile list -> Admin reply -> Admin hide/unhide -> delete
        rev_create = client.post(
            "/api/mobile/reviews",
            json={"product_id": prod_id, "rating": 5, "title": "ممتاز", "comment": "جودة عالية جداً"},
            headers=cust_headers,
        )
        assert rev_create.status_code == 200, rev_create.text
        review_id = rev_create.json()["data"]["id"]
        assert client.put(
            f"/api/mobile/reviews/{review_id}",
            json={"rating": 4, "title": "جيد جداً", "comment": "تم التعديل"},
            headers=cust_headers,
        ).status_code == 200
        assert len(client.get(f"/api/mobile/products/{prod_id}/reviews").json()["data"]) == 1
        assert client.get("/api/reviews", headers=admin_headers).status_code == 200
        assert client.put(
            f"/api/reviews/{review_id}/reply",
            json={"admin_reply": "شكراً لتقييمك!"},
            headers=admin_headers,
        ).status_code == 200
        assert client.put(
            f"/api/reviews/{review_id}/visibility",
            json={"is_hidden": True, "is_approved": False},
            headers=admin_headers,
        ).status_code == 200
        assert client.delete(f"/api/mobile/reviews/{review_id}", headers=cust_headers).status_code == 200
        review_id = None

        # Notification campaigns (Admin POST targeted campaign -> GET campaigns list -> Customer sees it)
        camp_resp = client.post(
            "/api/notifications/campaigns",
            json={
                "title": f"حملة E2E {suffix}",
                "body": "إشعار مستهدف تجريبي",
                "type": "promotion",
                "target_audience": "user",
                "target_value": created_customer_id,
            },
            headers=admin_headers,
        )
        assert camp_resp.status_code == 200, camp_resp.text
        campaign_id = (camp_resp.json().get("campaign") or camp_resp.json().get("data") or {}).get("id")
        assert client.get("/api/notifications/campaigns", headers=admin_headers).status_code == 200

        # Notifications & FCM device token registration & cleanup
        assert client.post(
            "/api/mobile/devices/fcm-token",
            json={"token": f"fcm-tok-{suffix}", "platform": "android", "device_name": "Pixel"},
            headers=cust_headers,
        ).status_code == 200
        unread = client.get("/api/mobile/notifications/unread-count", headers=cust_headers)
        assert unread.status_code == 200 and unread.json()["count"] >= 1
        notif_list = client.get("/api/mobile/notifications", headers=cust_headers).json()["data"]
        assert len(notif_list) >= 1
        first_notif_id = notif_list[0]["id"]
        assert client.post(f"/api/mobile/notifications/{first_notif_id}/read", headers=cust_headers).status_code == 200
        assert client.post("/api/mobile/notifications/read-all", headers=cust_headers).status_code == 200
        assert client.delete(f"/api/mobile/notifications/{first_notif_id}", headers=cust_headers).status_code == 200
        assert client.delete("/api/mobile/notifications", headers=cust_headers).status_code == 200
        assert client.request(
            "DELETE",
            "/api/mobile/devices/fcm-token",
            json={"token": f"fcm-tok-{suffix}"},
            headers=cust_headers,
        ).status_code == 200

        # Support Chat: Customer attachment + message -> Admin canned-replies + conversation + reply -> Customer mark read
        att_up = client.post(
            "/api/mobile/chat/attachments",
            files={"file": ("chat.png", _png_bytes(20, 20), "image/png")},
            headers=cust_headers,
        )
        assert att_up.status_code == 200, att_up.text
        c_msg = client.post(
            "/api/mobile/chat/messages",
            json={"content": f"رسالة دعم {suffix}", "message_type": "text", "attachment_url": att_up.json().get("url")},
            headers=cust_headers,
        )
        assert c_msg.status_code == 200, c_msg.text
        assert client.get("/api/support/canned-replies", headers=admin_headers).status_code == 200
        convs = client.get("/api/support/conversations", headers=admin_headers).json()["data"]
        conv = next((c for c in convs if c.get("customer_id") == created_customer_id), None)
        assert conv is not None
        conv_id = conv["id"]
        assert client.put(
            f"/api/support/conversations/{conv_id}",
            json={"status": "open", "priority": "high"},
            headers=admin_headers,
        ).status_code == 200
        assert len(client.get(f"/api/support/conversations/{conv_id}/messages", headers=admin_headers).json()["messages"]) >= 1
        assert client.post(
            f"/api/support/conversations/{conv_id}/messages",
            json={"content": "أهلاً بك، تم استلام رسالتك"},
            headers=admin_headers,
        ).status_code == 200
        assert len(client.get("/api/mobile/chat/messages", headers=cust_headers).json()["data"]) >= 2
        assert client.post("/api/mobile/chat/read", headers=cust_headers).status_code == 200

        # Admin delete review & delete coupon / catalog / manual order endpoints
        rev2 = client.post(
            "/api/mobile/reviews",
            json={"product_id": prod_id, "rating": 3, "comment": "مراجعة لحذف المشرف"},
            headers=cust_headers,
        )
        assert rev2.status_code == 200, rev2.text
        rev2_id = rev2.json()["data"]["id"]
        assert client.delete(f"/api/reviews/{rev2_id}", headers=admin_headers).status_code == 200

        # Delete flash sale item + variation + product + brand + category + banner + coupon + iam + zone + pay account + manual order + customer
        assert client.delete(f"/api/flash-sales/{sale_id}/items/{fs_item_id}", headers=admin_headers).status_code == 200
        assert client.delete(f"/api/flash-sales/{sale_id}", headers=admin_headers).status_code == 200
        sale_id = None
        assert client.delete(f"/api/variations/{var_id}", headers=admin_headers).status_code == 200
        var_id = None
        assert client.delete(f"/api/in-app-messages/{iam_id}", headers=admin_headers).status_code == 200
        iam_id = None
        assert client.delete(f"/api/banners/{banner_id}", headers=admin_headers).status_code == 200
        banner_id = None
        assert client.delete(f"/api/shipping/zones/{zone_id}", headers=admin_headers).status_code == 200
        zone_id = None
        assert client.delete(f"/api/payments/accounts/{pay_account_id}", headers=admin_headers).status_code == 200
        pay_account_id = None
        assert client.delete(f"/api/orders/{manual_order_id}", headers=admin_headers).status_code == 200
        manual_order_id = None
        assert client.delete(f"/api/coupons/{coupon_id}", headers=admin_headers).status_code == 200
        coupon_id = None

        # Delete customer orders + test full DELETE endpoints on spare product / brand / category
        for oid in (mobile_cod_order_id, mobile_transfer_order_id):
            if oid:
                db.execute("DELETE FROM public.orders WHERE id = %s", (oid,))
        mobile_cod_order_id = None
        mobile_transfer_order_id = None
        assert client.delete(f"/api/products/{prod_id}", headers=admin_headers).status_code == 200
        prod_id = None
        assert client.delete(f"/api/brands/{brand_id}", headers=admin_headers).status_code == 200
        brand_id = None
        assert client.delete(f"/api/categories/{cat_id}", headers=admin_headers).status_code == 200
        cat_id = None

        # Delete mobile customer account via API
        assert client.delete("/api/mobile/auth/me", headers=cust_headers).status_code == 200
        created_customer_id = None
    finally:
        # Clean up any test rows deterministically so live DB stays spotless
        if review_id:
            db.execute("DELETE FROM public.reviews WHERE id = %s", (review_id,))
        for oid in (manual_order_id, mobile_cod_order_id, mobile_transfer_order_id):
            if oid:
                db.execute("DELETE FROM public.orders WHERE id = %s", (oid,))
        if var_id:
            db.execute("DELETE FROM public.product_variations WHERE id = %s", (var_id,))
        if prod_id:
            db.execute("DELETE FROM public.inventory_movements WHERE product_id = %s", (prod_id,))
            db.execute("DELETE FROM public.products WHERE id = %s", (prod_id,))
        if brand_id:
            db.execute("DELETE FROM public.brands WHERE id = %s", (brand_id,))
        if cat_id:
            db.execute("DELETE FROM public.categories WHERE id = %s", (cat_id,))
        if banner_id:
            db.execute("DELETE FROM public.banners WHERE id = %s", (banner_id,))
        if sale_id:
            db.execute("DELETE FROM public.flash_sales WHERE id = %s", (sale_id,))
        if coupon_id:
            db.execute("DELETE FROM public.coupons WHERE id = %s", (coupon_id,))
        if iam_id:
            db.execute("DELETE FROM public.in_app_messages WHERE id = %s", (iam_id,))
        if zone_id:
            db.execute("DELETE FROM public.shipping_zones WHERE id = %s", (zone_id,))
        if pay_account_id:
            db.execute("DELETE FROM public.payment_accounts WHERE id = %s", (pay_account_id,))
        if created_customer_id:
            db.execute("DELETE FROM auth.users WHERE id = %s", (created_customer_id,))
        if created_staff_id:
            db.execute("DELETE FROM public.admin_audit_logs WHERE actor_id = %s", (created_staff_id,))
            db.execute("DELETE FROM auth.users WHERE id = %s", (created_staff_id,))
        if campaign_id:
            db.execute("DELETE FROM public.notification_campaigns WHERE id = %s", (campaign_id,))
        for mk in uploaded_media_keys:
            if "/" in mk:
                b, fn = mk.split("/", 1)
                db.execute("DELETE FROM public.media_files WHERE bucket = %s AND filename = %s", (b, fn))
        if original_maintenance_setting is not None:
            client.put("/api/settings/maintenance_mode", json=original_maintenance_setting, headers=admin_headers)
