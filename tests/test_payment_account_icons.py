"""Tests for payment account icon_url upload bucket, CRUD API, mobile storefront, and dashboard UI."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.routers import mobile_storefront, payments as payments_router, settings as settings_router
from backend.security import StaffPrincipal, get_current_staff
from backend.uploads import ALLOWED_UPLOAD_BUCKETS
from server import app


def _mock_staff() -> StaffPrincipal:
    return StaffPrincipal(
        id="00000000-0000-0000-0000-000000000001",
        email="admin@shanza.local",
        full_name="Test Admin",
        role="super_admin",
        phone=None,
        avatar_url=None,
        is_blocked=False,
        custom_permissions=("payments.read", "payments.accounts_write"),
    )


def test_payment_icons_bucket_registered_and_authorized():
    assert "payment-icons" in ALLOWED_UPLOAD_BUCKETS
    assert "payments.accounts_write" in settings_router._BUCKET_UPLOAD_PERMISSIONS["payment-icons"]


def test_create_and_update_payment_account_persists_icon_url():
    captured_params: list[tuple] = []

    def _fake_query_one(sql, params=None, actor_id=None):
        captured_params.append(params)
        return {
            "id": "acc-1",
            "method_code": params[0],
            "name_ar": params[1],
            "name_en": params[2],
            "account_name": params[3],
            "account_number": params[4],
            "icon_url": params[5],
            "instructions_ar": params[6],
            "instructions_en": params[7],
            "requires_receipt": params[8],
            "sort_order": params[9],
            "is_active": params[10],
        }

    app.dependency_overrides[get_current_staff] = _mock_staff
    try:
        with (
            patch.object(payments_router.db, "ensure_payment_accounts_schema") as ensure_mock,
            patch.object(payments_router.db, "query_one", side_effect=_fake_query_one),
            patch.object(payments_router.db, "audit"),
            patch.object(payments_router, "invalidate_storefront_cache"),
        ):
            client = TestClient(app)

            create_resp = client.post(
                "/api/payments/accounts",
                json={
                    "method_code": "kuraimi",
                    "name_ar": "بنك الكريمي",
                    "name_en": "Kuraimi Bank",
                    "account_name": "SHANZA Store",
                    "account_number": "987654321",
                    "icon_url": "/api/media/public/payment-icons/kuraimi.webp",
                    "is_active": True,
                },
            )
            assert create_resp.status_code == 200, create_resp.text
            assert create_resp.json()["data"]["icon_url"] == "/api/media/public/payment-icons/kuraimi.webp"

            update_resp = client.put(
                "/api/payments/accounts/acc-1",
                json={
                    "method_code": "kuraimi",
                    "name_ar": "بنك الكريمي",
                    "name_en": "Kuraimi Bank",
                    "account_name": "SHANZA Store",
                    "account_number": "987654321",
                    "icon_url": "  ",
                    "is_active": True,
                },
            )
            assert update_resp.status_code == 200, update_resp.text
            # Blank icon_url is normalized to None (clean removal)
            assert update_resp.json()["data"]["icon_url"] is None
            assert ensure_mock.call_count == 2
    finally:
        app.dependency_overrides.clear()


def test_mobile_storefront_returns_payment_account_icon_url():
    sample = [
        {
            "id": "acc-1",
            "method_code": "one_cash",
            "name_ar": "محفظة ون كاش",
            "name_en": "OneCash",
            "account_number": "733271647",
            "icon_url": "/api/media/public/payment-icons/onecash.webp",
            "requires_receipt": True,
            "sort_order": 3,
            "is_active": True,
        }
    ]
    with (
        patch.object(mobile_storefront.db, "ensure_payment_accounts_schema") as ensure_mock,
        patch.object(mobile_storefront.db, "query", return_value=sample),
        patch.object(mobile_storefront, "load_checkout_payment_policy", return_value={"min_order_amount": 1000.0}),
    ):
        client = TestClient(app)
        resp = client.get("/api/mobile/storefront/payment-accounts?refresh=1")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["data"][0]["icon_url"] == "/api/media/public/payment-icons/onecash.webp"
        assert ensure_mock.called


def test_dashboard_payment_modal_and_cards_render_icon_uploader():
    root = Path(__file__).resolve().parents[1]
    html = (root / "templates" / "index.html").read_text(encoding="utf-8")
    js = (root / "static" / "js" / "app.js").read_text(encoding="utf-8")

    assert "uploadImageFile($event, paymentAccountForm, 'icon_url', 'payment-icons')" in html
    assert "displayMediaUrl(acc.icon_url, 'payment-icons')" in html
    assert "showPaymentAccountUrlInput" in html
    assert "showPaymentAccountUrlInput: false" in js
