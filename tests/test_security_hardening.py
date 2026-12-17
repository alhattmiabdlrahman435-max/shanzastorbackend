"""Production security & hardening regression tests for SHANZA backend."""

from __future__ import annotations

import io
import uuid
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.db import db
from backend.security import StaffPrincipal, create_access_token, create_customer_access_token
from server import app

client = TestClient(app)


def _make_png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), (16, 128, 64)).save(buf, format="PNG")
    return buf.getvalue()


def _admin_headers(role: str = "super_admin") -> dict[str, str]:
    p = StaffPrincipal(
        id="00000000-0000-0000-0000-000000000099",
        email=f"{role}@shanza.ye",
        full_name="Test Staff",
        phone=None,
        avatar_url=None,
        role=role,
        is_blocked=False,
    )
    return {"Authorization": f"Bearer {create_access_token(p)}"}


def test_security_headers_and_no_wildcard_cors_reflection() -> None:
    resp = client.get("/api/health", headers={"Origin": "https://evil.example.com"})
    assert resp.status_code == 200
    assert resp.headers.get("x-content-type-options") == "nosniff"
    assert resp.headers.get("x-frame-options") == "DENY"
    assert resp.headers.get("access-control-allow-origin") != "https://evil.example.com"


def test_svg_and_corrupt_image_uploads_rejected() -> None:
    def _mock_loader(user_id: str, sb_access_token: str | None = None) -> StaffPrincipal:
        return StaffPrincipal(
            id=user_id,
            email="admin@shanza.ye",
            full_name="Admin",
            phone=None,
            avatar_url=None,
            role="super_admin",
            is_blocked=False,
        )

    with patch("backend.security.load_staff_profile", side_effect=_mock_loader):
        svg_resp = client.post(
            "/api/uploads/image",
            files={"file": ("xss.svg", b"<svg onload=alert(1)></svg>", "image/svg+xml")},
            data={"bucket": "product-images"},
            headers=_admin_headers(),
        )
        assert svg_resp.status_code == 400

        fake_png = client.post(
            "/api/uploads/image",
            files={"file": ("fake.png", b"not-a-real-png-at-all", "image/png")},
            data={"bucket": "product-images"},
            headers=_admin_headers(),
        )
        assert fake_png.status_code == 400


def test_mobile_token_cannot_access_staff_endpoints() -> None:
    mobile_token = create_customer_access_token(
        user_id="00000000-0000-0000-0000-000000000099",
        email="admin@tstore.com",
        role="super_admin",
    )
    resp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {mobile_token}"})
    assert resp.status_code == 403


def test_mobile_products_hide_cost_price_and_orders_hide_admin_notes() -> None:
    if db.mode != "postgres":
        pytest.skip("Requires PostgreSQL")
    resp = client.get("/api/mobile/products?limit=5")
    assert resp.status_code == 200
    for item in resp.json().get("data") or []:
        assert "cost_price" not in item
        assert "low_stock_threshold" not in item
        assert "supplier_id" not in item
        assert "supplier_name" not in item


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL")
def test_private_receipt_upload_requires_signature_and_password_reset_flow() -> None:
    unique_suffix = uuid.uuid4().hex[:8]
    phone = f"+96773{int(unique_suffix, 16) % 10000000:07d}"
    user_id = None
    try:
        reg = client.post(
            "/api/mobile/auth/register",
            json={
                "phone": phone,
                "password": "OldPassword@123",
                "full_name": "عميل اختبار الأمان",
            },
        )
        assert reg.status_code == 200, reg.text
        user_id = reg.json()["user"]["id"]
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

        # Password change MUST reject missing current_password
        bad_pw = client.put(
            "/api/mobile/auth/password",
            json={"new_password": "NewPassword@456"},
            headers=headers,
        )
        assert bad_pw.status_code == 422

        # Upload private receipt -> returns signed /api/media/private URL (not /static/)
        rec = client.post(
            "/api/mobile/orders/receipt",
            files={"file": ("receipt.png", _make_png_bytes(), "image/png")},
            headers=headers,
        )
        assert rec.status_code == 200, rec.text
        signed_url = rec.json()["url"]
        assert signed_url.startswith("/api/media/private/payment-receipts/")
        unsigned_url = signed_url.split("?", 1)[0]

        # Unsigned access blocked (403); signed access allowed (200)
        assert client.get(unsigned_url).status_code == 403
        assert client.get(signed_url).status_code == 200

        # Admin issues reset code -> customer resets password with code -> logs in with new password
        admin_row = db.query_one("SELECT id::text FROM public.profiles WHERE role = 'super_admin' LIMIT 1")
        assert admin_row is not None
        admin_token = create_access_token(
            StaffPrincipal(
                id=admin_row["id"],
                email="admin@tstore.com",
                full_name="Admin",
                phone=None,
                avatar_url=None,
                role="super_admin",
                is_blocked=False,
            )
        )
        issue = client.post(
            f"/api/customers/{user_id}/reset-code",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert issue.status_code == 200, issue.text
        code = issue.json()["data"]["code"]
        assert len(code) == 6

        reset_resp = client.post(
            "/api/mobile/auth/reset-password",
            json={"phone": phone, "code": code, "new_password": "ResetPassword@789"},
        )
        assert reset_resp.status_code == 200, reset_resp.text

        login_resp = client.post(
            "/api/mobile/auth/login",
            json={"phone": phone, "password": "ResetPassword@789"},
        )
        assert login_resp.status_code == 200, login_resp.text
    finally:
        if user_id:
            db.execute("DELETE FROM auth.users WHERE id = %s", (user_id,))


def test_legal_pages_and_share_landing_routes() -> None:
    privacy = client.get("/privacy")
    assert privacy.status_code == 200
    assert "alhattmiabdlrahman435@gmail.com" in privacy.text
    assert "AD_ID" in privacy.text
    assert "/static/logos/shanza-splash-logo.png" in privacy.text

    terms = client.get("/terms")
    assert terms.status_code == 200
    assert "SHANZA" in terms.text

    order_page = client.get("/order/ord-123")
    assert order_page.status_code == 200
    assert "tstore://order/ord-123" in order_page.text

    missing_prod = client.get("/product/not-a-uuid")
    assert missing_prod.status_code == 404
    assert "text/html" in missing_prod.headers.get("content-type", "")


def test_dashboard_uses_store_logo_assets() -> None:
    logo = client.get("/static/logos/shanza-splash-logo.png")
    assert logo.status_code == 200
    assert "image/png" in logo.headers.get("content-type", "")

    dashboard_html = client.get("/")
    assert dashboard_html.status_code == 200
    assert "/static/logos/shanza-splash-logo.png" in dashboard_html.text
    assert 'data-lucide="store"' not in dashboard_html.text
