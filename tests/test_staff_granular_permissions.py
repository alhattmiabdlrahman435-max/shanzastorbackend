"""End-to-End tests for Dashboard User Creation & Granular Per-Page RBAC Permissions."""

from __future__ import annotations

from pathlib import Path
import sys
import uuid

from fastapi.testclient import TestClient
import pytest

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from backend.config import ALL_PERMISSION_KEYS, PERMISSION_CATALOG  # noqa: E402
from backend.db import db  # noqa: E402
from backend.security import StaffPrincipal, create_access_token  # noqa: E402
import server  # noqa: E402

client = TestClient(server.app)


def _headers_for_role(role: str = "super_admin") -> dict[str, str]:
    row = db.query_one(
        "SELECT id, email, full_name, role FROM public.profiles WHERE role = %s LIMIT 1",
        (role,),
    )
    if row:
        principal = StaffPrincipal(
            id=str(row["id"]),
            email=row["email"] or f"{role}@shanza.local",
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
            email=admin["email"] or f"{role}@shanza.local",
            full_name=f"Synthetic {role}",
            role=role,
            phone=None,
            avatar_url=None,
            is_blocked=False,
        )
    return {"Authorization": f"Bearer {create_access_token(principal)}"}


def test_permission_catalog_completeness_and_ui_contracts() -> None:
    # Every permission in RBAC_PERMISSIONS must appear in the Per-Page UI Catalog
    catalog_keys = {p["key"] for page in PERMISSION_CATALOG for p in page["permissions"]}
    assert catalog_keys == set(ALL_PERMISSION_KEYS)
    assert len(PERMISSION_CATALOG) == 16

    root = client.get("/")
    assert root.status_code == 200
    html = root.text
    assert "/static/js/app.js?v=20261218_15" in html
    assert 'id="staffPermissionsModal"' in html
    assert 'id="staffPermissionsMatrixGrid"' in html
    assert 'id="openAddStaffBtn"' in html
    assert "openStaffUsersPage()" in html
    assert "openCreateStaffModal()" in html
    assert "toggleStaffPerm(" in html
    assert "toggleStaffPageAll(" in html
    assert "selectAllStaffPerms()" in html
    assert "selectReadOnlyStaffPerms()" in html
    assert "saveStaffForm()" in html


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_granular_per_page_staff_creation_login_enforcement_and_live_update_e2e() -> None:
    db.ensure_staff_permissions_schema()
    admin_headers = _headers_for_role("super_admin")
    suffix = uuid.uuid4().hex[:8]
    test_email = f"rbac.user.{suffix}@shanza.local"
    created_staff_id: str | None = None

    try:
        # 1. Catalog endpoint works for super_admin and blocks non-staff-read roles
        cat_resp = client.get("/api/staff/permissions-catalog", headers=admin_headers)
        assert cat_resp.status_code == 200, cat_resp.text
        assert len(cat_resp.json()["catalog"]) == 16
        assert cat_resp.json()["total_permissions"] == len(ALL_PERMISSION_KEYS)

        # 2. Invalid permission key must be rejected (400)
        bad_perm = client.post(
            "/api/staff",
            headers=admin_headers,
            json={
                "full_name": "مستخدم غير صالح",
                "email": f"bad.{suffix}@shanza.local",
                "password": "Password123!",
                "role": "order_operator",
                "custom_permissions": ["orders.read", "nonexistent.perm"],
            },
        )
        assert bad_perm.status_code == 400

        # 3. Create new dashboard user with strictly custom per-page permissions:
        #    ONLY orders.read + driver_cashboxes.read (no dashboard, no finance, no reports, no products, no orders.create!)
        create_resp = client.post(
            "/api/staff",
            headers=admin_headers,
            json={
                "full_name": f"مراجع مخصص {suffix}",
                "email": test_email,
                "phone": "771234567",
                "password": "InitialPass123!",
                "role": "order_operator",
                "custom_permissions": ["orders.read", "driver_cashboxes.read"],
            },
        )
        assert create_resp.status_code == 200, create_resp.text
        created = create_resp.json()["data"]
        created_staff_id = created["id"]
        assert created["is_custom_permissions"] is True
        assert set(created["effective_permissions"]) == {"orders.read", "driver_cashboxes.read"}
        assert created["permissions_count"] == 2

        # 4. Login as the newly created custom-permission user
        login_resp = client.post(
            "/api/auth/login",
            json={"email": test_email, "password": "InitialPass123!"},
        )
        assert login_resp.status_code == 200, login_resp.text
        login_data = login_resp.json()
        assert set(login_data["user"]["permissions"]) == {"orders.read", "driver_cashboxes.read"}
        assert login_data["user"]["is_custom_permissions"] is True
        user_headers = {"Authorization": f"Bearer {login_data['token']}"}

        # 5. Live API Enforcement: ONLY granted pages work; all others return 403!
        assert client.get("/api/orders", headers=user_headers).status_code == 200
        assert client.get("/api/drivers/settlements/history", headers=user_headers).status_code == 200

        assert client.get("/api/dashboard/metrics", headers=user_headers).status_code == 403
        assert client.get("/api/finance/overview", headers=user_headers).status_code == 403
        assert client.get("/api/reports/comprehensive", headers=user_headers).status_code == 403
        assert client.get("/api/products", headers=user_headers).status_code == 403
        assert client.post(
            "/api/orders",
            headers=user_headers,
            json={"customer_name": "Test", "customer_phone": "770000000", "governorate": "صنعاء", "address_line1": "test", "items": []},
        ).status_code == 403

        # 6. Admin dynamically grants finance.read + reports.read AND resets password
        upd_resp = client.put(
            f"/api/staff/{created_staff_id}",
            headers=admin_headers,
            json={
                "custom_permissions": ["orders.read", "driver_cashboxes.read", "finance.read", "reports.read"],
                "new_password": "UpdatedPass456!",
            },
        )
        assert upd_resp.status_code == 200, upd_resp.text
        assert upd_resp.json()["data"]["permissions_count"] == 4

        # Immediate effect on existing JWT (no relogin required!)
        assert client.get("/api/finance/overview", headers=user_headers).status_code == 200
        assert client.get("/api/reports/comprehensive", headers=user_headers).status_code == 200
        assert client.get("/api/products", headers=user_headers).status_code == 403

        # Password reset verified
        assert client.post("/api/auth/login", json={"email": test_email, "password": "InitialPass123!"}).status_code == 401
        assert client.post("/api/auth/login", json={"email": test_email, "password": "UpdatedPass456!"}).status_code == 200
    finally:
        if created_staff_id:
            db.execute("DELETE FROM public.profiles WHERE id = %s", (created_staff_id,))
            db.execute("DELETE FROM auth.users WHERE id = %s", (created_staff_id,))
