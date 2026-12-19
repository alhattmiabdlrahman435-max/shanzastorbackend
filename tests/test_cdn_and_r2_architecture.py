"""Comprehensive tests for Cloudflare R2 storage, WebP compression, Edge CDN s-maxage, Singleflight, and Migration."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
import io
import os
import random
import threading
import time
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend.cache import CatalogEdgeCache, catalog_cache
from backend.config import load_settings
from backend.db import db
from backend.security import StaffPrincipal, create_access_token
from backend import uploads as up
from deploy import migrate_media_to_r2 as migrator
from server import app

client = TestClient(app)


def _admin_headers(uid: str = "00000000-0000-0000-0000-000000000099") -> dict[str, str]:
    p = StaffPrincipal(
        id=uid,
        email="super_admin@shanza.ye",
        full_name="Super Admin",
        phone=None,
        avatar_url=None,
        role="super_admin",
        is_blocked=False,
    )
    return {"Authorization": f"Bearer {create_access_token(p)}"}


def _mock_admin_loader(user_id: str, sb_access_token: str | None = None) -> StaffPrincipal:
    return StaffPrincipal(
        id=user_id,
        email="super_admin@shanza.ye",
        full_name="Super Admin",
        phone=None,
        avatar_url=None,
        role="super_admin",
        is_blocked=False,
    )


def _make_noisy_rgba_png(size: int = 512) -> bytes:
    """Create a large (> 64 KB) noisy RGBA image simulating real product graphics with alpha."""
    rng = random.Random(42)
    raw = bytes(rng.randrange(0, 256) for _ in range(size * size * 4))
    img = Image.frombytes("RGBA", (size, size), raw)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_r2_native_env_resolution_and_sigv4_immutable_headers() -> None:
    with patch.dict(
        os.environ,
        {
            "R2_ACCOUNT_ID": "cf-acc-12345",
            "R2_BUCKET": "shanza-media-free",
            "R2_ACCESS_KEY_ID": "r2-ak",
            "R2_SECRET_ACCESS_KEY": "r2-sk",
            "R2_PUBLIC_BASE_URL": "https://pub-r2demo.r2.dev/",
            "MEDIA_STORAGE_BACKEND": "r2",
            "MEDIA_WEBP_OPTIMIZE": "true",
        },
        clear=False,
    ):
        cfg = load_settings()
    assert cfg.s3_storage_enabled is True
    assert cfg.media_storage_backend == "s3"
    assert cfg.s3_endpoint_url == "https://cf-acc-12345.r2.cloudflarestorage.com"
    assert cfg.s3_bucket == "shanza-media-free"
    assert cfg.s3_public_base_url == "https://pub-r2demo.r2.dev"
    assert cfg.media_webp_optimize is True

    # Verify SigV4 PUT signs sorted canonical headers including Cache-Control immutable
    captured: list[dict[str, object]] = []

    class _FakeResp:
        def __init__(self, status: int = 200, data: bytes = b"", headers: dict | None = None):
            self.status = status
            self._data = data
            self.headers = headers or {}

        def read(self):
            return self._data

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _fake_urlopen(req, timeout=20.0):
        captured.append(
            {
                "method": req.get_method(),
                "url": req.full_url,
                "headers": {k.lower(): v for k, v in req.header_items()},
                "data": req.data,
            }
        )
        return _FakeResp(200)

    png_small = io.BytesIO()
    Image.new("RGB", (8, 8), (120, 40, 20)).save(png_small, format="PNG")
    r2_settings = replace(
        up.settings,
        s3_endpoint_url="https://cf-acc-12345.r2.cloudflarestorage.com",
        s3_bucket="shanza-media-free",
        s3_access_key_id="r2-ak",
        s3_secret_access_key="r2-sk",
        s3_region="auto",
        s3_public_base_url="",
        s3_storage_enabled=True,
        media_storage_backend="s3",
    )

    with (
        patch.object(up, "settings", r2_settings),
        patch.object(up.urllib.request, "urlopen", side_effect=_fake_urlopen),
    ):
        saved_pub = up.save_validated_image("product-images", png_small.getvalue(), "item.png")
        saved_priv = up.save_validated_image("payment-receipts", png_small.getvalue(), "rec.png")

    # Without S3_PUBLIC_BASE_URL, public URL stays safely routed through /api/media/public/ (never raw 403 R2 endpoint)
    assert saved_pub["url"].startswith("/api/media/public/product-images/")
    assert saved_priv["storage_ref"].startswith("s3-private://payment-receipts/")

    assert len(captured) == 2
    pub_headers = captured[0]["headers"]
    assert pub_headers["cache-control"] == "public, max-age=31536000, immutable"
    assert "SignedHeaders=cache-control;content-type;host;x-amz-content-sha256;x-amz-date" in pub_headers["authorization"]
    assert captured[1]["headers"]["cache-control"] == "private, no-store"


def test_adaptive_webp_compression_shrinks_large_images_while_preserving_alpha() -> None:
    noisy_png = _make_noisy_rgba_png(384)
    assert len(noisy_png) > 300_000

    compressed, safe_ext = up.validate_and_sanitize_image(noisy_png, "hero_banner.png")
    assert safe_ext == ".webp"
    assert len(compressed) < len(noisy_png) * 0.65

    with Image.open(io.BytesIO(compressed)) as out_img:
        assert out_img.format == "WEBP"
        assert "A" in out_img.getbands()


def test_r2_proxied_media_delivery_etag_304_and_health_probe() -> None:
    r2_settings = replace(
        up.settings,
        s3_endpoint_url="https://demo.r2.cloudflarestorage.com",
        s3_bucket="shanza-media",
        s3_access_key_id="ak",
        s3_secret_access_key="sk",
        s3_region="auto",
        s3_public_base_url="",
        s3_storage_enabled=True,
        media_storage_backend="s3",
    )
    sample_bytes = _make_noisy_rgba_png(32)
    fake_obj = {
        "content_type": "image/png",
        "is_private": False,
        "sha256": "deadbeef1234",
        "data": sample_bytes,
    }
    fake_priv_obj = {
        "content_type": "image/png",
        "is_private": True,
        "sha256": "priv5678",
        "data": sample_bytes,
    }

    with (
        patch("backend.routers.settings.settings", r2_settings),
        patch("backend.routers.settings.resolve_public_media_path", return_value=None),
        patch("backend.routers.settings.resolve_private_media_path", return_value=None),
        patch("backend.routers.settings.load_media_from_postgres", return_value=None),
        patch("backend.routers.settings.s3_get_object", return_value=fake_obj),
    ):
        resp = client.get("/api/media/public/product-images/demo_r2.png")
        assert resp.status_code == 200
        assert "s-maxage" not in (resp.headers.get("cache-control") or "")
        assert "immutable" in (resp.headers.get("cache-control") or "")
        assert "immutable" in (resp.headers.get("cloudflare-cdn-cache-control") or "")
        assert "immutable" in (resp.headers.get("cdn-cache-control") or "")
        assert resp.headers.get("etag") == '"deadbeef1234"'

        not_mod = client.get(
            "/api/media/public/product-images/demo_r2.png",
            headers={"If-None-Match": '"deadbeef1234"'},
        )
        assert not_mod.status_code == 304

    with (
        patch("backend.routers.settings.settings", r2_settings),
        patch("backend.routers.settings.resolve_private_media_path", return_value=None),
        patch("backend.routers.settings.load_media_from_postgres", return_value=None),
        patch("backend.routers.settings.s3_get_object", return_value=fake_priv_obj),
    ):
        unauth = client.get("/api/media/private/payment-receipts/rec_r2.png")
        assert unauth.status_code == 403
        signed_url = up.build_signed_private_url("payment-receipts", "rec_r2.png")
        auth = client.get(signed_url)
        assert auth.status_code == 200
        assert "no-store" in (auth.headers.get("cache-control") or "")


def test_singleflight_cache_coalesces_50_concurrent_requests_and_bounds_ram() -> None:
    cache = CatalogEdgeCache(max_entries=3, max_total_bytes=600 * 1024)
    compute_calls = 0
    calls_lock = threading.Lock()

    def _slow_query():
        nonlocal compute_calls
        with calls_lock:
            compute_calls += 1
        time.sleep(0.05)
        return {"success": True, "data": [{"id": "p-1", "name": "تجربة"}]}

    with ThreadPoolExecutor(max_workers=25) as pool:
        results = list(
            pool.map(
                lambda _: cache.get_or_compute("products", "home", _slow_query, ttl_seconds=30.0),
                range(50),
            )
        )

    assert compute_calls == 1
    assert len(results) == 50
    etags = {r[2] for r in results}
    assert len(etags) == 1
    stats = cache.stats()
    assert stats["misses"] == 1
    assert stats["hits"] + stats["coalesced_waits"] == 49

    # Errors must NOT be cached
    fail_calls = 0

    def _failing_query():
        nonlocal fail_calls
        fail_calls += 1
        raise RuntimeError("transient db error")

    with pytest.raises(RuntimeError):
        cache.get_or_compute("products", "broken", _failing_query)
    with pytest.raises(RuntimeError):
        cache.get_or_compute("products", "broken", _failing_query)
    assert fail_calls == 2

    # Bounded max_entries LRU eviction
    for idx in range(5):
        cache.get_or_compute("products", f"k-{idx}", lambda i=idx: {"idx": i})
    assert cache.stats()["entries"] <= 3


def test_storefront_edge_headers_etag_gzip_and_admin_cache_invalidation() -> None:
    catalog_cache.invalidate()
    sample_products = [
        {"id": f"prod-{i}", "name": f"منتج شانزا رقم {i} " + ("وصف طويل " * 8), "price": 1000 + i}
        for i in range(15)
    ]

    db_query_count = 0

    def _fake_db_query(sql: str, params=None, actor_id=None):
        nonlocal db_query_count
        if "FROM public.product_variations" in sql:
            return []
        db_query_count += 1
        return sample_products

    with (
        patch("backend.routers.mobile_storefront.db.query", side_effect=_fake_db_query),
        patch("backend.routers.mobile_storefront.db.query_one", return_value=sample_products[0]),
    ):
        r1 = client.get("/api/mobile/products?limit=15", headers={"Accept-Encoding": "gzip"})
        assert r1.status_code == 200
        assert db_query_count == 1
        assert r1.headers.get("x-origin-cache") == "MISS"
        cc = r1.headers.get("cache-control") or ""
        assert "s-maxage=60" in cc
        assert "stale-while-revalidate=120" in cc
        assert "max-age=60" in (r1.headers.get("cloudflare-cdn-cache-control") or "")
        assert "max-age=60" in (r1.headers.get("cdn-cache-control") or "")
        assert "max-age=60" in (r1.headers.get("vercel-cdn-cache-control") or "")
        etag1 = r1.headers.get("etag")
        assert etag1 and etag1.startswith('W/"v')

        # Second identical request must be an origin HIT (0 additional SQL queries!)
        r2 = client.get("/api/mobile/products?limit=15")
        assert r2.status_code == 200
        assert db_query_count == 1
        assert r2.headers.get("x-origin-cache") in ("HIT", "COALESCED")
        assert r2.headers.get("etag") == etag1

        # Conditional GET with If-None-Match -> 304 Not Modified with empty body
        r304 = client.get("/api/mobile/products?limit=15", headers={"If-None-Match": etag1})
        assert r304.status_code == 304
        assert r304.content == b""
        assert db_query_count == 1

        # Trigger product write invalidation -> cache invalidates -> next GET recomputes with new ETag & higher catalog_version
        with (
            patch("backend.security.load_staff_profile", side_effect=_mock_admin_loader),
            patch("backend.routers.catalog.db.query_one", return_value=sample_products[0]),
            patch("backend.routers.catalog.db.execute"),
            patch("backend.routers.catalog.db.audit"),
        ):
            client.delete("/api/products/prod-0", headers=_admin_headers())

        r3 = client.get("/api/mobile/products?limit=15")
        assert r3.status_code == 200
        assert db_query_count == 2
        assert r3.headers.get("x-origin-cache") == "MISS"
        assert r3.headers.get("etag") != etag1

    # Authenticated/personal endpoints must never be publicly cached
    with patch("backend.security.load_staff_profile", side_effect=_mock_admin_loader):
        me_resp = client.get("/api/auth/me", headers=_admin_headers())
        assert me_resp.status_code == 200
        assert "private" in (me_resp.headers.get("cache-control") or "")
        assert "no-store" in (me_resp.headers.get("cache-control") or "")

        # System & storage telemetry endpoint reports cache + Neon + R2 stats
        with patch("backend.routers.settings.check_r2_storage_health", return_value={"configured": False, "reachable": False}):
            sys_resp = client.get("/api/system/status?probe_r2=true", headers=_admin_headers())
        assert sys_resp.status_code == 200
        sys_data = sys_resp.json()["data"]
        assert "storage" in sys_data and "cache" in sys_data
        assert sys_data["storage"]["neon_free_quota_mb"] == 512.0
        assert sys_data["cache"]["catalog_version"] >= 1

        # Admin manual cache purge bumps version
        v_before = catalog_cache.version
        with patch("backend.routers.settings.db.audit"):
            purge_resp = client.post("/api/cache/purge", headers=_admin_headers())
        assert purge_resp.status_code == 200
        assert purge_resp.json()["success"] is True
        assert catalog_cache.version > v_before


def test_r2_migration_url_rewriter_and_color_meta_support() -> None:
    url_map = {
        "/api/media/public/product-images/a.png": "https://pub-demo.r2.dev/product-images/a.webp",
        "/static/uploads/product-images/b.jpg": "https://pub-demo.r2.dev/product-images/b.webp",
        "private://payment-receipts/rec1.png": "s3-private://payment-receipts/rec1.png",
    }
    assert (
        migrator.rewrite_url_value("/api/media/public/product-images/a.png?v=1", url_map)
        == "https://pub-demo.r2.dev/product-images/a.webp"
    )
    assert (
        migrator.rewrite_url_value("private://payment-receipts/rec1.png", url_map)
        == "s3-private://payment-receipts/rec1.png"
    )
    assert migrator.rewrite_url_value("https://unchanged.example.com/x.png", url_map) == "https://unchanged.example.com/x.png"

    attrs = {
        "اللون": ["أحمر", "أسود"],
        "__color_meta": {
            "أحمر": {"hex": "#EF4444", "images": ["/api/media/public/product-images/a.png"]},
            "أسود": {"hex": "#111827", "images": ["/static/uploads/product-images/b.jpg"]},
        },
    }
    rewritten, changed = migrator.rewrite_color_meta_images(attrs, url_map)
    assert changed is True
    assert rewritten["__color_meta"]["أحمر"]["images"] == ["https://pub-demo.r2.dev/product-images/a.webp"]
    assert rewritten["__color_meta"]["أسود"]["images"] == ["https://pub-demo.r2.dev/product-images/b.webp"]


def test_categories_short_edge_ttl_and_force_refresh_bypass() -> None:
    catalog_cache.invalidate()
    db_rows = [
        {"id": "cat-1", "name": "ملابس نسائي", "name_ar": "ملابس نسائي", "is_active": True},
        {"id": "cat-2", "name": "نقالق", "name_ar": "نقالق", "is_active": True},
    ]

    with patch("backend.routers.mobile_storefront.db.query", side_effect=lambda *a, **k: list(db_rows)):
        r1 = client.get("/api/mobile/categories")
        assert r1.status_code == 200
        assert r1.headers.get("x-origin-cache") == "MISS"
        cc = r1.headers.get("cache-control") or ""
        assert "s-maxage=30" in cc
        assert "stale-while-revalidate=30" in cc
        assert len(r1.json()["data"]) == 2

        # Second passive request hits in-memory origin cache
        r2 = client.get("/api/mobile/categories")
        assert r2.status_code == 200
        assert r2.headers.get("x-origin-cache") == "HIT"

        # Simulate category deleted on another serverless instance without local RAM invalidation
        db_rows.pop()

        # Pull-to-refresh with ?_r=<nonce> MUST bypass both Edge CDN and origin RAM cache
        r_fresh = client.get("/api/mobile/categories?_r=1797555000000")
        assert r_fresh.status_code == 200
        assert r_fresh.headers.get("x-origin-cache") == "BYPASS"
        assert "no-store" in (r_fresh.headers.get("cache-control") or "")
        assert "no-store" in (r_fresh.headers.get("cdn-cache-control") or "")
        assert [c["name"] for c in r_fresh.json()["data"]] == ["ملابس نسائي"]

        # Subsequent normal request also receives the refreshed origin RAM cache entry
        r3 = client.get("/api/mobile/categories")
        assert r3.status_code == 200
        assert [c["name"] for c in r3.json()["data"]] == ["ملابس نسائي"]


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_r2_dashboard_control_center_and_batch_migrator_e2e() -> None:
    import uuid

    # Verify UI Control Center contracts
    root = client.get("/")
    assert root.status_code == 200
    assert 'id="r2ControlCenterCard"' in root.text
    assert "saveR2Settings()" in root.text
    assert "startR2Migration()" in root.text

    # Unauthenticated blocked
    assert client.get("/api/settings/r2-storage").status_code == 401
    assert client.put("/api/settings/r2-storage", json={}).status_code == 401
    assert client.post("/api/settings/r2-storage/migrate", json={}).status_code == 401

    admin_row = db.query_one("SELECT id, email, full_name FROM public.profiles WHERE role = 'super_admin' LIMIT 1")
    assert admin_row is not None
    admin_hdrs = _admin_headers(str(admin_row["id"]))

    old_setting = db.query_one("SELECT value FROM public.store_settings WHERE key = 'r2_storage'")
    test_fname = f"r2mig_{uuid.uuid4().hex[:8]}.png"
    test_prod_id: str | None = None

    class _FakeResp:
        def __init__(self, status: int = 200):
            self.status = status
            self.headers = {"ETag": '"etag-test"'}

        def read(self):
            return b""

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    uploaded_urls: list[tuple[str, str]] = []

    def _fake_urlopen(req, timeout=20.0):
        uploaded_urls.append((req.get_method(), req.full_url))
        return _FakeResp(200)

    try:
        # 1. Save R2 settings dynamically from Dashboard (without Vercel Env Vars!)
        with patch.object(up.urllib.request, "urlopen", side_effect=_fake_urlopen):
            save_r = client.put(
                "/api/settings/r2-storage",
                headers=admin_hdrs,
                json={
                    "enabled": True,
                    "r2_account_id": "48a63eb20a68b31cb839eefc21066f4f",
                    "s3_bucket": "shanza-media",
                    "s3_access_key_id": "test-r2-ak",
                    "s3_secret_access_key": "super-secret-r2-key",
                    "s3_public_base_url": "https://pub-shanza-test.r2.dev",
                },
            )
            assert save_r.status_code == 200, save_r.text
            assert save_r.json()["probe"]["reachable"] is True
            assert save_r.json()["probe"]["source"] == "dashboard"

        # 2. Secrets MUST NEVER leak from GET /api/settings/r2-storage or GET /api/settings
        get_r = client.get("/api/settings/r2-storage", headers=admin_hdrs)
        assert get_r.status_code == 200
        d = get_r.json()["data"]
        assert d["configured"] is True
        assert d["source"] == "dashboard"
        assert d["has_secret_key"] is True
        assert "super-secret-r2-key" not in get_r.text

        all_set = client.get("/api/settings", headers=admin_hdrs)
        assert all_set.status_code == 200
        assert "super-secret-r2-key" not in all_set.text

        # 3. Seed a test image inside public.media_files + product referencing it
        img_buf = io.BytesIO()
        Image.new("RGB", (64, 64), (101, 67, 33)).save(img_buf, format="PNG")
        up.save_media_to_postgres("product-images", test_fname, img_buf.getvalue(), ".png", is_private=False)

        p_resp = client.post(
            "/api/products",
            headers=admin_hdrs,
            json={
                "name": f"منتج ترحيل R2 {test_fname}",
                "price": 1500,
                "stock": 5,
                "thumbnail": f"/api/media/public/product-images/{test_fname}",
                "images": [f"/api/media/public/product-images/{test_fname}"],
                "is_active": True,
            },
        )
        assert p_resp.status_code == 200, p_resp.text
        test_prod_id = p_resp.json()["data"]["id"]

        # 4. Run 1-Click Safe Batch Migration -> uploads to R2, verifies HEAD, rewrites product URL, prunes media_files row!
        with patch.object(up.urllib.request, "urlopen", side_effect=_fake_urlopen):
            mig_r = client.post(
                "/api/settings/r2-storage/migrate",
                headers=admin_hdrs,
                json={"batch_size": 10, "optimize_webp": True, "prune_migrated": True},
            )
            assert mig_r.status_code == 200, mig_r.text
            mb = mig_r.json()
            assert mb["migrated"] >= 1
            assert mb["failed"] == 0

        # Confirm media_files row was pruned and product thumbnail rewritten to r2.dev!
        still_in_pg = db.query_one(
            "SELECT 1 FROM public.media_files WHERE bucket = 'product-images' AND filename = %s",
            (test_fname,),
        )
        assert still_in_pg is None
        prod_after = db.query_one("SELECT thumbnail FROM public.products WHERE id = %s", (test_prod_id,))
        assert prod_after is not None
        assert str(prod_after["thumbnail"]).startswith("https://pub-shanza-test.r2.dev/product-images/")
    finally:
        if test_prod_id:
            db.execute("DELETE FROM public.products WHERE id = %s", (test_prod_id,))
        db.execute("DELETE FROM public.media_files WHERE bucket = 'product-images' AND filename = %s", (test_fname,))
        if old_setting is None:
            db.execute("DELETE FROM public.store_settings WHERE key = 'r2_storage'")
        else:
            from backend.db import adapt_jsonb
            db.execute(
                "UPDATE public.store_settings SET value = %s WHERE key = 'r2_storage'",
                (adapt_jsonb(old_setting["value"]),),
            )
        up.invalidate_runtime_s3_config()


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_cloudinary_zero_card_control_center_and_batch_migrator_e2e() -> None:
    import json
    import uuid

    # 1. Verify CLOUDINARY_URL parser (both bare and `CLOUDINARY_URL=` prefixed copy-paste)
    assert up.parse_cloudinary_url("cloudinary://12345:sec_abc@demo-cloud") == ("demo-cloud", "12345", "sec_abc")
    assert up.parse_cloudinary_url('CLOUDINARY_URL="cloudinary://12345:sec_abc@demo-cloud"') == (
        "demo-cloud",
        "12345",
        "sec_abc",
    )

    # 2. Verify UI renders zero-card Cloudinary 25 GB setup & 1-click URL parser
    root = client.get("/")
    assert root.status_code == 200
    assert "r2Form.cloudinary_url" in root.text
    assert "onCloudinaryUrlInput()" in root.text
    assert "https://cloudinary.com/users/register_free" in root.text

    admin_row = db.query_one("SELECT id, email, full_name FROM public.profiles WHERE role = 'super_admin' LIMIT 1")
    assert admin_row is not None
    admin_hdrs = _admin_headers(str(admin_row["id"]))

    old_setting = db.query_one("SELECT value FROM public.store_settings WHERE key = 'r2_storage'")
    pub_fname = f"clmig_pub_{uuid.uuid4().hex[:8]}.png"
    priv_fname = f"clmig_priv_{uuid.uuid4().hex[:8]}.png"
    test_prod_id: str | None = None
    extra_priv_fname: str | None = None

    class _FakeCloudResp:
        def __init__(self, status: int = 200, body: bytes = b"{}"):
            self.status = status
            self._body = body

        def read(self):
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    calls: list[tuple[str, str]] = []

    def _fake_cloudinary_urlopen(req, timeout=20.0):
        method = req.get_method()
        url = req.full_url
        calls.append((method, url))
        if url.endswith("/ping"):
            assert "Authorization" in req.headers and req.headers["Authorization"].startswith("Basic ")
            return _FakeCloudResp(200, b'{"status":"ok"}')
        if url.endswith("/image/upload"):
            secure = f"https://res.cloudinary.com/shanza-free/image/upload/v1700000000/shanza/product-images/{uuid.uuid4().hex[:8]}.webp"
            return _FakeCloudResp(200, json.dumps({"secure_url": secure}).encode("utf-8"))
        if method == "HEAD" and url.startswith("https://res.cloudinary.com/shanza-free/"):
            return _FakeCloudResp(200, b"")
        return _FakeCloudResp(404, b"{}")

    try:
        # 3. Save Cloudinary via 1-line CLOUDINARY_URL paste -> instant live /ping check
        with patch.object(up.urllib.request, "urlopen", side_effect=_fake_cloudinary_urlopen):
            save_r = client.put(
                "/api/settings/r2-storage",
                headers=admin_hdrs,
                json={
                    "provider": "cloudinary",
                    "enabled": True,
                    "cloudinary_url": "CLOUDINARY_URL=cloudinary://cl_key_99:cl_ultra_secret_77@shanza-free",
                },
            )
            assert save_r.status_code == 200, save_r.text
            sb = save_r.json()
            assert sb["provider"] == "cloudinary"
            assert sb["probe"]["reachable"] is True
            assert sb["probe"]["provider"] == "cloudinary"
            assert sb["probe"]["source"] == "dashboard"

        # 4. Secrets MUST NEVER leak from GET /api/settings/r2-storage or GET /api/settings
        get_r = client.get("/api/settings/r2-storage", headers=admin_hdrs)
        assert get_r.status_code == 200
        d = get_r.json()["data"]
        assert d["configured"] is True
        assert d["provider"] == "cloudinary"
        assert d["active_provider"] == "cloudinary"
        assert d["cloudinary_cloud_name"] == "shanza-free"
        assert d["cloudinary_api_key"] == "cl_key_99"
        assert d["has_cloudinary_secret"] is True
        assert "cl_ultra_secret_77" not in get_r.text

        all_set = client.get("/api/settings", headers=admin_hdrs)
        assert all_set.status_code == 200
        assert "cl_ultra_secret_77" not in all_set.text

        # 5. Telemetry reports 25 GB Cloudinary Free active
        sys_r = client.get("/api/system/status", headers=admin_hdrs)
        assert sys_r.status_code == 200
        st = sys_r.json()["data"]["storage"]
        assert st["cloud_provider"] == "cloudinary"
        assert st["backend"] == "cloudinary"
        assert st["r2_configured"] is True
        assert st["r2_free_quota_gb"] == 25.0

        # 6. Direct new uploads: public -> Cloudinary CDN; private receipts -> stay private (NOT Cloudinary!)
        img_buf = io.BytesIO()
        Image.new("RGB", (64, 64), (101, 67, 33)).save(img_buf, format="PNG")
        png_bytes = img_buf.getvalue()

        with patch.object(up.urllib.request, "urlopen", side_effect=_fake_cloudinary_urlopen):
            pub_saved = up.save_validated_image("product-images", png_bytes, "fresh.png")
            assert pub_saved["url"].startswith("https://res.cloudinary.com/shanza-free/")
            priv_saved = up.save_validated_image("payment-receipts", png_bytes, "receipt.png")
            extra_priv_fname = priv_saved["filename"]
            assert not priv_saved["url"].startswith("https://res.cloudinary.com/")
            assert priv_saved["storage_ref"].startswith("private://payment-receipts/")

        # 7. Seed 1 public image + 1 private receipt in media_files & verify batch migrator migrates public only
        up.save_media_to_postgres("product-images", pub_fname, png_bytes, ".png", is_private=False)
        up.save_media_to_postgres("payment-receipts", priv_fname, png_bytes, ".png", is_private=True)

        p_resp = client.post(
            "/api/products",
            headers=admin_hdrs,
            json={
                "name": f"منتج ترحيل Cloudinary {pub_fname}",
                "price": 2200,
                "stock": 4,
                "thumbnail": f"/api/media/public/product-images/{pub_fname}",
                "images": [f"/api/media/public/product-images/{pub_fname}"],
                "is_active": True,
            },
        )
        assert p_resp.status_code == 200, p_resp.text
        test_prod_id = p_resp.json()["data"]["id"]

        with patch.object(up.urllib.request, "urlopen", side_effect=_fake_cloudinary_urlopen):
            mig_r = client.post(
                "/api/settings/r2-storage/migrate",
                headers=admin_hdrs,
                json={"batch_size": 10, "optimize_webp": True, "prune_migrated": True},
            )
            assert mig_r.status_code == 200, mig_r.text
            mb = mig_r.json()
            assert mb["provider"] == "cloudinary"
            assert mb["migrated"] >= 1
            assert mb["failed"] == 0
            assert mb["remaining_private_in_db"] >= 1

        # Public image pruned & product URL rewritten to res.cloudinary.com; private receipt untouched in DB!
        assert (
            db.query_one(
                "SELECT 1 FROM public.media_files WHERE bucket = 'product-images' AND filename = %s",
                (pub_fname,),
            )
            is None
        )
        assert (
            db.query_one(
                "SELECT 1 FROM public.media_files WHERE bucket = 'payment-receipts' AND filename = %s",
                (priv_fname,),
            )
            is not None
        )
        prod_after = db.query_one("SELECT thumbnail, images FROM public.products WHERE id = %s", (test_prod_id,))
        assert prod_after is not None
        assert str(prod_after["thumbnail"]).startswith("https://res.cloudinary.com/shanza-free/")
        assert any(str(u).startswith("https://res.cloudinary.com/shanza-free/") for u in (prod_after["images"] or []))
    finally:
        if test_prod_id:
            db.execute("DELETE FROM public.products WHERE id = %s", (test_prod_id,))
        db.execute("DELETE FROM public.media_files WHERE bucket = 'product-images' AND filename = %s", (pub_fname,))
        db.execute("DELETE FROM public.media_files WHERE bucket = 'payment-receipts' AND filename = %s", (priv_fname,))
        if extra_priv_fname:
            db.execute(
                "DELETE FROM public.media_files WHERE bucket = 'payment-receipts' AND filename = %s",
                (extra_priv_fname,),
            )
            try:
                (up.settings.private_uploads_dir / "payment-receipts" / extra_priv_fname).unlink(missing_ok=True)
            except Exception:
                pass
        if old_setting is None:
            db.execute("DELETE FROM public.store_settings WHERE key = 'r2_storage'")
        else:
            from backend.db import adapt_jsonb
            db.execute(
                "UPDATE public.store_settings SET value = %s WHERE key = 'r2_storage'",
                (adapt_jsonb(old_setting["value"]),),
            )
        up.invalidate_runtime_s3_config()


def test_backblaze_b2_region_auto_inference_and_vendor_detection() -> None:
    assert up.infer_s3_region("https://s3.us-east-005.backblazeb2.com", "auto") == "us-east-005"
    assert up.infer_s3_region("https://s3.eu-central-003.backblazeb2.com/", "") == "eu-central-003"
    assert up.infer_s3_region("https://s3.us-west-2.amazonaws.com", "auto") == "us-west-2"
    assert up.infer_s3_region("https://acc123.r2.cloudflarestorage.com", "auto") == "auto"
    assert up.infer_s3_region("https://s3.us-east-005.backblazeb2.com", "eu-central-003") == "eu-central-003"

    assert up.detect_s3_vendor("https://s3.us-east-005.backblazeb2.com", "r2") == "backblaze_b2"
    assert up.detect_s3_vendor("https://acc123.r2.cloudflarestorage.com", "r2") == "cloudflare_r2"
    assert up.detect_s3_vendor("https://xyz.storage.supabase.co/storage/v1/s3", "r2") == "supabase_s3"
    assert up.detect_s3_vendor("", "cloudinary") == "cloudinary"




