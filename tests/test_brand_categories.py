"""Unit and integration tests for many-to-many brand <-> category linking."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from backend.db import db
from backend.helpers import brand_matches_category
from backend.security import StaffPrincipal, create_access_token
from server import app

client = TestClient(app)


def _admin_headers() -> dict[str, str]:
    admin = db.query_one(
        "SELECT id, email, full_name, role FROM public.profiles WHERE role = 'super_admin' LIMIT 1"
    )
    assert admin is not None, "Super admin profile must exist in test DB"
    principal = StaffPrincipal(
        id=str(admin["id"]),
        email=admin["email"] or "admin@tstore.com",
        full_name=admin["full_name"] or "Admin",
        role="super_admin",
        phone=None,
        avatar_url=None,
        is_blocked=False,
    )
    return {"Authorization": f"Bearer {create_access_token(principal)}"}


def test_brand_matches_category_hierarchy_rules() -> None:
    categories = [
        {"id": "tech", "parent_id": None},
        {"id": "phones", "parent_id": "tech"},
        {"id": "cases", "parent_id": "tech"},
        {"id": "furniture", "parent_id": None},
        {"id": "accessories", "parent_id": None},
        {"id": "watches", "parent_id": "accessories"},
    ]

    # 1. Unlinked brand never matches any category
    assert brand_matches_category([], "tech", categories) is False
    assert brand_matches_category([], "furniture", categories) is False

    # 2. Brand linked broadly to parent category matches parent and its children, not unrelated
    assert brand_matches_category(["tech"], "tech", categories) is True
    assert brand_matches_category(["tech"], "phones", categories) is True
    assert brand_matches_category(["tech"], "cases", categories) is True
    assert brand_matches_category(["tech"], "furniture", categories) is False

    # 3. Brand linked only to subcategory matches parent + that subcategory, not sibling or unrelated
    assert brand_matches_category(["phones"], "tech", categories) is True
    assert brand_matches_category(["phones"], "phones", categories) is True
    assert brand_matches_category(["phones"], "cases", categories) is False
    assert brand_matches_category(["phones"], "furniture", categories) is False

    # 4. Brand linked to parent + specific subcategory is narrowed to that subcategory (not sibling)
    assert brand_matches_category(["tech", "phones"], "tech", categories) is True
    assert brand_matches_category(["tech", "phones"], "phones", categories) is True
    assert brand_matches_category(["tech", "phones"], "cases", categories) is False

    # 5. Multi-category brand spanning two branches appears in both branches and nowhere else
    assert brand_matches_category(["phones", "watches"], "tech", categories) is True
    assert brand_matches_category(["phones", "watches"], "phones", categories) is True
    assert brand_matches_category(["phones", "watches"], "accessories", categories) is True
    assert brand_matches_category(["phones", "watches"], "watches", categories) is True
    assert brand_matches_category(["phones", "watches"], "cases", categories) is False
    assert brand_matches_category(["phones", "watches"], "furniture", categories) is False


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_brand_categories_crud_and_mobile_filtering_e2e() -> None:
    headers = _admin_headers()
    suffix = uuid.uuid4().hex[:8]
    created_cat_ids: list[str] = []
    created_brand_ids: list[str] = []

    try:
        # 1. Create parent & child categories: Tech -> (Phones, Cases), Furniture (empty), Accessories
        def make_cat(name_ar: str, name_en: str, parent_id: str | None = None) -> str:
            resp = client.post(
                "/api/categories",
                headers=headers,
                json={
                    "name": name_en,
                    "name_ar": name_ar,
                    "name_en": name_en,
                    "slug": f"{name_en.lower().replace(' ', '-')}-{suffix}",
                    "parent_id": parent_id,
                    "is_active": True,
                },
            )
            assert resp.status_code == 200, resp.text
            cid = resp.json()["data"]["id"]
            created_cat_ids.append(cid)
            return cid

        cat_tech = make_cat(f"تقنية {suffix}", f"Tech {suffix}")
        cat_phones = make_cat(f"جوالات {suffix}", f"Phones {suffix}", parent_id=cat_tech)
        cat_cases = make_cat(f"غلافات {suffix}", f"Cases {suffix}", parent_id=cat_tech)
        cat_furniture = make_cat(f"أثاث اختبار {suffix}", f"FurnitureTest {suffix}")
        cat_accessories = make_cat(f"إكسسوارات اختبار {suffix}", f"AccessoriesTest {suffix}")

        # 2. Create multi-category brand (linked to Phones + Accessories)
        resp_apple = client.post(
            "/api/brands",
            headers=headers,
            json={
                "name": f"AppleTest {suffix}",
                "name_ar": f"آبل {suffix}",
                "name_en": f"AppleTest {suffix}",
                "is_featured": True,
                "is_active": True,
                "category_ids": [cat_phones, cat_accessories],
            },
        )
        assert resp_apple.status_code == 200, resp_apple.text
        apple_data = resp_apple.json()["data"]
        brand_apple = apple_data["id"]
        created_brand_ids.append(brand_apple)
        assert set(apple_data["category_ids"]) == {cat_phones, cat_accessories}
        assert len(apple_data["categories"]) == 2

        # 3. Create brand linked broadly to Tech parent only
        resp_samsung = client.post(
            "/api/brands",
            headers=headers,
            json={
                "name": f"SamsungTest {suffix}",
                "name_ar": f"سامسونج {suffix}",
                "name_en": f"SamsungTest {suffix}",
                "is_featured": True,
                "is_active": True,
                "category_ids": [cat_tech],
            },
        )
        assert resp_samsung.status_code == 200, resp_samsung.text
        brand_samsung = resp_samsung.json()["data"]["id"]
        created_brand_ids.append(brand_samsung)

        # 4. Create unlinked brand (no categories)
        resp_unlinked = client.post(
            "/api/brands",
            headers=headers,
            json={
                "name": f"UnlinkedBrand {suffix}",
                "name_ar": f"ماركة غير مرتبطة {suffix}",
                "is_active": True,
                "category_ids": [],
            },
        )
        assert resp_unlinked.status_code == 200, resp_unlinked.text
        brand_unlinked = resp_unlinked.json()["data"]["id"]
        created_brand_ids.append(brand_unlinked)
        assert resp_unlinked.json()["data"]["category_ids"] == []

        # 5. Reject invalid / unknown category_ids
        bad_uuid = client.post(
            "/api/brands",
            headers=headers,
            json={"name": f"Bad {suffix}", "category_ids": ["not-a-uuid"]},
        )
        assert bad_uuid.status_code == 400

        missing_cat = client.post(
            "/api/brands",
            headers=headers,
            json={"name": f"Missing {suffix}", "category_ids": [str(uuid.uuid4())]},
        )
        assert missing_cat.status_code == 400

        # 6. Verify admin /api/categories exposes brands_count
        cats_list = client.get("/api/categories", headers=headers).json()["data"]
        phones_row = next(c for c in cats_list if c["id"] == cat_phones)
        furniture_row = next(c for c in cats_list if c["id"] == cat_furniture)
        assert phones_row["brands_count"] == 1
        assert furniture_row["brands_count"] == 0

        # 7. Verify admin /api/brands filtering (by category_id and unlinked)
        unlinked_admin = client.get("/api/brands?category_id=unlinked", headers=headers).json()["data"]
        assert any(b["id"] == brand_unlinked for b in unlinked_admin)
        assert not any(b["id"] == brand_apple for b in unlinked_admin)

        tech_admin = client.get(f"/api/brands?category_id={cat_tech}", headers=headers).json()["data"]
        tech_admin_ids = {b["id"] for b in tech_admin}
        assert brand_apple in tech_admin_ids
        assert brand_samsung in tech_admin_ids
        assert brand_unlinked not in tech_admin_ids

        # 8. Verify mobile /api/mobile/brands returns category_ids and filters accurately
        all_mobile = client.get("/api/mobile/brands?refresh=1").json()["data"]
        apple_mobile = next(b for b in all_mobile if b["id"] == brand_apple)
        assert set(apple_mobile["category_ids"]) == {cat_phones, cat_accessories}

        tech_mobile = {
            b["id"] for b in client.get(f"/api/mobile/brands?category_id={cat_tech}&refresh=1").json()["data"]
        }
        assert {brand_apple, brand_samsung}.issubset(tech_mobile)
        assert brand_unlinked not in tech_mobile

        phones_mobile = {
            b["id"] for b in client.get(f"/api/mobile/brands?category_id={cat_phones}&refresh=1").json()["data"]
        }
        assert brand_apple in phones_mobile
        assert brand_samsung in phones_mobile  # linked broadly to parent Tech

        cases_mobile = {
            b["id"] for b in client.get(f"/api/mobile/brands?category_id={cat_cases}&refresh=1").json()["data"]
        }
        assert brand_apple not in cases_mobile  # Apple linked to Phones, not Cases
        assert brand_samsung in cases_mobile  # Samsung linked broadly to parent Tech

        accessories_mobile = {
            b["id"] for b in client.get(f"/api/mobile/brands?category_id={cat_accessories}&refresh=1").json()["data"]
        }
        assert brand_apple in accessories_mobile  # Multi-category link!
        assert brand_samsung not in accessories_mobile

        furniture_mobile = {
            b["id"] for b in client.get(f"/api/mobile/brands?category_id={cat_furniture}&refresh=1").json()["data"]
        }
        assert brand_apple not in furniture_mobile
        assert brand_samsung not in furniture_mobile
        assert brand_unlinked not in furniture_mobile

        # 9. PUT without category_ids preserves existing links
        keep_resp = client.put(
            f"/api/brands/{brand_apple}",
            headers=headers,
            json={"name": f"AppleTest {suffix}", "name_ar": f"آبل محدثة {suffix}", "is_featured": True},
        )
        assert keep_resp.status_code == 200
        assert set(keep_resp.json()["data"]["category_ids"]) == {cat_phones, cat_accessories}

        # 10. PUT with explicit category_ids=[] clears all links
        clear_resp = client.put(
            f"/api/brands/{brand_apple}",
            headers=headers,
            json={
                "name": f"AppleTest {suffix}",
                "name_ar": f"آبل محدثة {suffix}",
                "is_featured": True,
                "category_ids": [],
            },
        )
        assert clear_resp.status_code == 200
        assert clear_resp.json()["data"]["category_ids"] == []

        after_clear = {
            b["id"] for b in client.get(f"/api/mobile/brands?category_id={cat_accessories}&refresh=1").json()["data"]
        }
        assert brand_apple not in after_clear

    finally:
        for bid in created_brand_ids:
            db.execute("DELETE FROM public.brands WHERE id = %s", (bid,))
        for cid in reversed(created_cat_ids):
            db.execute("DELETE FROM public.categories WHERE id = %s", (cid,))


def test_dashboard_html_cache_busts_app_js_for_brand_categories() -> None:
    root = client.get("/")
    assert root.status_code == 200
    assert "no-cache" in (root.headers.get("cache-control") or "").lower()
    html = root.text
    assert "/static/js/app.js?v=20261218_11" in html
    assert "filteredBrands()" in html
    assert "toggleBrandCategory(" in html
