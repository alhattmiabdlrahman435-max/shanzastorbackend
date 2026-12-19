"""End-to-end tests for the Live System Observability Monitor and Neon VACUUM FULL endpoint."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.db import db
from backend.security import StaffPrincipal, create_access_token
from server import app

client = TestClient(app)


def _super_admin_headers() -> dict[str, str]:
    row = db.query_one("SELECT id, email, full_name FROM public.profiles WHERE role = 'super_admin' LIMIT 1")
    assert row is not None
    principal = StaffPrincipal(
        id=str(row["id"]),
        email=str(row["email"]),
        full_name=str(row["full_name"] or "Admin"),
        phone=None,
        avatar_url=None,
        role="super_admin",
        is_blocked=False,
    )
    return {"Authorization": f"Bearer {create_access_token(principal)}"}


def test_live_monitor_html_and_auth_guards() -> None:
    root = client.get("/")
    assert root.status_code == 200
    html = root.text
    assert "/static/js/app.js?v=20261218_15" in html
    assert 'id="systemMonitorSection"' in html
    assert "setActiveTab('system_monitor')" in html
    assert "vacuumNeonMedia()" in html
    assert "toggleMonitorAutoRefresh()" in html

    # Unauthenticated requests must be rejected
    assert client.get("/api/system/live-monitor").status_code == 401
    assert client.post("/api/system/vacuum-media").status_code == 401


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_live_monitor_telemetry_and_vacuum_media_e2e() -> None:
    hdrs = _super_admin_headers()

    # Generate live storefront + health traffic first so the ring buffer & cache record real entries
    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    r_cats = client.get("/api/mobile/categories")
    assert r_cats.status_code == 200

    res = client.get("/api/system/live-monitor", headers=hdrs)
    assert res.status_code == 200, res.text
    payload = res.json()
    assert payload["success"] is True
    data = payload["data"]

    # 1. Server telemetry
    srv = data["server"]
    assert srv["total_requests"] >= 2
    assert srv["mobile_requests"] >= 1
    assert srv["avg_latency_ms"] >= 0
    assert "python_version" in srv
    assert "uptime_seconds" in srv
    assert "realtime_connected_sockets" in srv

    # 2. App users telemetry
    users = data["app_users"]
    assert users["total_customers"] >= 0
    assert users["staff_count"] >= 1
    assert isinstance(users["recent_customers"], list)

    # 3. Cache breakdown
    cache = data["cache"]
    assert cache["catalog_version"] >= 1
    assert isinstance(cache["namespaces"], list)

    # 4. Database live telemetry
    db_info = data["database"]
    assert db_info["connected"] is True
    assert db_info["db_size_mb"] > 0
    assert db_info["db_ping_ms"] >= 0
    assert db_info["max_connections"] > 0
    assert isinstance(db_info["top_tables"], list) and len(db_info["top_tables"]) >= 1

    # 5. Live activity feed captured our /api/mobile/categories call and excluded /api/system/live-monitor polling
    recent_reqs = data["live_activity"]["recent_requests"]
    assert any(r["path"] == "/api/mobile/categories" and r["source"] == "mobile" for r in recent_reqs)
    assert not any(r["path"].startswith("/api/system/live-monitor") for r in recent_reqs)

    # 6. VACUUM FULL media_files endpoint works cleanly without transaction block error
    vac = client.post("/api/system/vacuum-media", headers=hdrs)
    assert vac.status_code == 200, vac.text
    vb = vac.json()
    assert vb["success"] is True
    assert vb["before_mb"] >= 0
    assert vb["after_mb"] >= 0
    assert vb["reclaimed_mb"] >= 0
