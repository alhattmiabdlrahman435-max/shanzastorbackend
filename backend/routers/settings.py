"""Store settings, admin audit logs, system diagnostics, and safe media uploads router."""

from __future__ import annotations

import json
import secrets
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response

from backend.cache import catalog_cache, invalidate_storefront_cache
from backend.config import settings
from backend.db import adapt_jsonb, db
from backend.helpers import build_pagination, serialize_row, serialize_rows
from backend.otp_delivery import (
    _load_otp_config,
    _send_via_email,
    _send_via_whatsapp_gateway,
    format_whatsapp_digits,
)
from backend.security import StaffPrincipal, extract_token, get_current_staff, decode_access_token, load_staff_profile, require_permission
from backend.uploads import (
    ALLOWED_UPLOAD_BUCKETS,
    PRIVATE_BUCKETS,
    check_r2_storage_health,
    load_media_from_postgres,
    resolve_private_media_path,
    resolve_public_media_path,
    s3_get_object,
    save_validated_image,
    stream_read_upload,
    verify_private_media_signature,
)

router = APIRouter(prefix="/api", tags=["Settings & System"])

_BUCKET_UPLOAD_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "product-images": ("catalog.write",),
    "category-images": ("catalog.write",),
    "brand-logos": ("catalog.write",),
    "banner-images": ("marketing.write",),
    "in-app-messages": ("marketing.write",),
    "payment-receipts": ("payments.verify", "orders.create"),
    "chat-attachments": ("support.write",),
    "avatars": ("settings.read",),
    "review-images": ("catalog.write",),
    "general": ("catalog.write", "marketing.write", "settings.write"),
}


@router.get("/health")
def public_health() -> dict:
    return {
        "ok": True,
        "service": "shanza-admin",
        "db_mode": db.mode,
        "storage": settings.media_storage_backend,
    }


@router.get("/health/ready")
def readiness_health() -> JSONResponse:
    health = db.check_health()
    ready = bool(health.get("connected") and health.get("schema_ready"))
    return JSONResponse(
        status_code=200 if ready else 503,
        content={"ok": ready, **health},
    )


def _collect_storage_and_cache_telemetry(*, probe_r2: bool = False) -> dict[str, Any]:
    """Summarize Neon DB footprint, Cloudflare R2 status, and Edge/Origin cache metrics."""
    neon_quota_mb = float(settings.neon_free_quota_mb)
    db_size_bytes = 0
    media_bytes = 0
    media_count = 0
    customers_count = 0
    active_products_count = 0

    if db.mode == "postgres":
        try:
            row = db.query_one(
                """
                SELECT
                  pg_database_size(current_database())::bigint AS db_size_bytes,
                  (SELECT COALESCE(SUM(size_bytes), 0)::bigint FROM public.media_files) AS media_bytes,
                  (SELECT COUNT(*)::int FROM public.media_files) AS media_count,
                  (SELECT COUNT(*)::int FROM public.profiles WHERE role = 'customer') AS customers_count,
                  (SELECT COUNT(*)::int FROM public.products WHERE is_active = true) AS active_products_count
                """
            )
            if row:
                db_size_bytes = int(row.get("db_size_bytes") or 0)
                media_bytes = int(row.get("media_bytes") or 0)
                media_count = int(row.get("media_count") or 0)
                customers_count = int(row.get("customers_count") or 0)
                active_products_count = int(row.get("active_products_count") or 0)
        except Exception:
            pass

    db_size_mb = round(db_size_bytes / (1024 * 1024), 2)
    media_mb = round(media_bytes / (1024 * 1024), 2)
    neon_usage_pct = round(min(100.0, (db_size_mb / neon_quota_mb) * 100), 1) if neon_quota_mb > 0 else 0.0

    storage_info: dict[str, Any] = {
        "backend": settings.media_storage_backend,
        "r2_configured": settings.s3_storage_enabled,
        "r2_bucket": settings.s3_bucket or None,
        "r2_public_cdn_url": settings.s3_public_base_url or None,
        "r2_free_quota_gb": settings.r2_free_quota_gb,
        "webp_optimization": settings.media_webp_optimize,
        "cdn_base_url": settings.cdn_base_url or None,
        "cloudflare_purge_enabled": settings.cloudflare_purge_enabled,
        "db_size_bytes": db_size_bytes,
        "db_size_mb": db_size_mb,
        "neon_free_quota_mb": neon_quota_mb,
        "neon_usage_percent": neon_usage_pct,
        "pg_media_files_count": media_count,
        "pg_media_files_mb": media_mb,
        "customers_count": customers_count,
        "active_products_count": active_products_count,
        "migration_recommended": bool(media_count > 0 and settings.s3_storage_enabled),
    }
    if probe_r2:
        storage_info["r2_probe"] = check_r2_storage_health()

    return {
        "storage": storage_info,
        "cache": catalog_cache.stats(),
    }


@router.get("/system/status")
def system_status(
    probe_r2: bool = Query(default=False),
    staff: StaffPrincipal = Depends(require_permission("settings.read")),
) -> dict:
    health = db.check_health()
    telemetry = _collect_storage_and_cache_telemetry(probe_r2=probe_r2)
    return {"success": True, "data": {**health, **telemetry}}


@router.get("/storage/status")
def storage_status(
    probe_r2: bool = Query(default=False),
    staff: StaffPrincipal = Depends(require_permission("settings.read")),
) -> dict:
    return {"success": True, "data": _collect_storage_and_cache_telemetry(probe_r2=probe_r2)}


@router.post("/cache/purge")
def purge_storefront_cache_endpoint(
    staff: StaffPrincipal = Depends(require_permission("settings.write")),
) -> dict:
    cleared = invalidate_storefront_cache()
    db.audit(staff.id, "purge", "storefront_cache", None, None, {"cleared_entries": cleared})
    return {
        "success": True,
        "cleared_entries": cleared,
        "cache": catalog_cache.stats(),
        "cloudflare_purge_dispatched": settings.cloudflare_purge_enabled,
    }


@router.get("/settings")
def list_settings(staff: StaffPrincipal = Depends(require_permission("settings.read"))) -> dict:
    rows = db.query("SELECT * FROM public.store_settings ORDER BY key ASC", actor_id=staff.id)
    cleaned = [
        {**row, "value": _scrub_audit_setting(row.get("key", ""), row.get("value"))}
        for row in serialize_rows(rows)
    ]
    return {"success": True, "data": cleaned}


_OTP_SECRET_KEYS = {"smtp_pass", "telegram_bot_token", "whatsapp_gateway_token", "resend_api_key"}


def _scrub_audit_setting(key: str, data: Any) -> Any:
    if key != "otp_channels" or not isinstance(data, dict):
        return data
    return {k: ("***" if k in _OTP_SECRET_KEYS and v else v) for k, v in data.items()}


def _probe_whatsapp_gateway_health(gateway_url: str, timeout: float = 5.0) -> dict[str, Any]:
    raw = str(gateway_url or "").strip().rstrip("/")
    if not raw:
        return {"reachable": False, "whatsapp_ready": False, "configured": False}
    base = raw
    for suffix in ("/send-otp", "/api/sendText"):
        if base.endswith(suffix):
            base = base[: -len(suffix)].rstrip("/")
            break
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return {"reachable": False, "whatsapp_ready": False, "configured": True, "error": "Invalid gateway URL"}
    health_url = f"{base}/health"
    req = urllib.request.Request(health_url, headers={"Accept": "application/json"}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads((resp.read() or b"{}").decode("utf-8", errors="ignore"))
            return {
                "configured": True,
                "reachable": True,
                "whatsapp_ready": bool(payload.get("whatsapp_ready")),
                "needs_qr": bool(payload.get("needs_qr")),
                "connected_jid": payload.get("connected_jid"),
                "qr_url": f"{base}/qr",
                "last_error": payload.get("last_error"),
            }
    except urllib.error.HTTPError as exc:
        return {
            "configured": True,
            "reachable": True,
            "whatsapp_ready": False,
            "qr_url": f"{base}/qr",
            "error": f"HTTP {exc.code}",
        }
    except Exception as exc:
        return {
            "configured": True,
            "reachable": False,
            "whatsapp_ready": False,
            "qr_url": f"{base}/qr",
            "error": str(exc),
        }


@router.get("/settings/otp-channels/status")
def otp_channels_status(staff: StaffPrincipal = Depends(require_permission("settings.read"))) -> dict:
    cfg = _load_otp_config()
    gateway_url = str(cfg.get("whatsapp_gateway_url") or "").strip()
    bridge = _probe_whatsapp_gateway_health(gateway_url) if gateway_url else {
        "configured": False,
        "reachable": False,
        "whatsapp_ready": False,
    }
    return {
        "success": True,
        "data": {
            "whatsapp_gateway_url": gateway_url,
            "has_whatsapp_gateway_token": bool(cfg.get("whatsapp_gateway_token")),
            "default_country_code": str(cfg.get("default_country_code") or "967"),
            "email_configured": bool(cfg.get("resend_api_key") or cfg.get("smtp_host")),
            "telegram_configured": bool(cfg.get("telegram_bot_token") and cfg.get("telegram_chat_id")),
            "bridge": bridge,
        },
    }


@router.post("/settings/otp-test")
def test_otp_delivery(
    payload: dict[str, Any] = Body(default={}),
    staff: StaffPrincipal = Depends(require_permission("settings.write")),
) -> dict:
    cfg = _load_otp_config()
    raw_phone = str(payload.get("phone") or staff.phone or "").strip()
    recipient_email = str(payload.get("email") or staff.email or "").strip()
    code = f"{secrets.randbelow(900000) + 100000}"
    country_code = str(cfg.get("default_country_code") or "967")
    gateway_url = str(cfg.get("whatsapp_gateway_url") or "").strip()

    if gateway_url:
        digits = format_whatsapp_digits(raw_phone, country_code)
        if not digits:
            raise HTTPException(status_code=400, detail="أدخل رقم جوال صالحاً لإرسال رمز التحقق التجريبي عبر واتساب")
        bridge = _probe_whatsapp_gateway_health(gateway_url)
        if not bridge.get("reachable"):
            raise HTTPException(
                status_code=502,
                detail="تعذر الاتصال بجسر واتساب على الرابط المحفوظ — تأكد من تشغيل الجسر ومن استخدام رابط عام (HTTPS) إذا كان الخادم على Vercel.",
            )
        if "whatsapp_ready" in bridge and not bridge.get("whatsapp_ready"):
            raise HTTPException(
                status_code=503,
                detail="جسر واتساب يعمل لكنه بانتظار مسح رمز QR من تطبيق واتساب عبر صفحة /qr.",
            )
        sent = _send_via_whatsapp_gateway(
            digits,
            code=code,
            ttl_minutes=10,
            full_name=staff.full_name or "Admin",
            cfg=cfg,
        )
        if not sent:
            raise HTTPException(
                status_code=502,
                detail="فشل إرسال الرسالة من جسر واتساب — تحقق من Token ومن أن رقم الجوال مسجل في واتساب.",
            )
        return {
            "success": True,
            "channel": "whatsapp_gateway",
            "target": digits,
            "message": f"تم إرسال رمز اختبار مجاني عبر واتساب إلى {digits} بنجاح",
        }

    if recipient_email and (cfg.get("resend_api_key") or cfg.get("smtp_host")):
        sent = _send_via_email(
            recipient_email,
            code=code,
            ttl_minutes=10,
            full_name=staff.full_name or "Admin",
            cfg=cfg,
        )
        if not sent:
            raise HTTPException(status_code=502, detail="فشل إرسال البريد التجريبي — راجع إعدادات SMTP أو Resend.")
        return {
            "success": True,
            "channel": "email",
            "target": recipient_email,
            "message": f"تم إرسال رمز اختبار عبر البريد إلى {recipient_email} بنجاح",
        }

    raise HTTPException(
        status_code=400,
        detail="أدخل رابط جسر واتساب (WhatsApp Gateway URL) واحفظ الإعدادات أولاً قبل الاختبار.",
    )


@router.put("/settings/{key}")
def update_setting(
    key: str,
    payload: dict[str, Any] = Body(...),
    staff: StaffPrincipal = Depends(require_permission("settings.write")),
) -> dict:
    value = payload.get("value", payload)
    description = payload.get("description")
    old = db.query_one("SELECT value FROM public.store_settings WHERE key = %s", (key,), actor_id=staff.id)
    if key == "otp_channels" and isinstance(value, dict):
        old_val = old.get("value") if old and isinstance(old.get("value"), dict) else {}
        merged = dict(value)
        for sk in _OTP_SECRET_KEYS:
            if merged.get(sk) == "***" and old_val.get(sk):
                merged[sk] = old_val[sk]
        value = merged
    row = db.query_one(
        """
        INSERT INTO public.store_settings (key, value, description, updated_by, updated_at)
        VALUES (%s, %s, %s, %s, NOW())
        ON CONFLICT (key) DO UPDATE SET
          value = EXCLUDED.value,
          description = COALESCE(EXCLUDED.description, public.store_settings.description),
          updated_by = EXCLUDED.updated_by,
          updated_at = NOW()
        RETURNING *
        """,
        (key, adapt_jsonb(value), description, staff.id),
        actor_id=staff.id,
    )
    db.audit(
        staff.id,
        "setting.updated",
        "store_setting",
        key,
        old_data=_scrub_audit_setting(key, old["value"] if old else None),
        new_data=_scrub_audit_setting(key, value),
    )
    serialized = serialize_row(row)
    if serialized:
        serialized["value"] = _scrub_audit_setting(key, serialized.get("value"))
    return {"success": True, "data": serialized}


@router.get("/audit-logs")
def list_audit_logs(
    entity_type: Optional[str] = None,
    action: Optional[str] = None,
    actor_id: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=200),
    staff: StaffPrincipal = Depends(require_permission("audit.read")),
) -> dict:
    conditions = ["1=1"]
    params: list[Any] = []
    if entity_type:
        conditions.append("al.entity_type = %s")
        params.append(entity_type)
    if action:
        conditions.append("al.action ILIKE %s")
        params.append(f"%{action.strip()}%")
    if actor_id:
        conditions.append("al.actor_id = %s")
        params.append(actor_id)

    where_sql = " AND ".join(conditions)
    total_row = db.query_one(
        f"SELECT COUNT(*)::int AS total FROM public.admin_audit_logs al WHERE {where_sql}",
        tuple(params),
        actor_id=staff.id,
    )
    total = total_row["total"] if total_row else 0
    offset = (page - 1) * page_size

    rows = db.query(
        f"""
        SELECT al.*, p.full_name AS actor_name, p.email AS actor_email, p.role AS actor_role
        FROM public.admin_audit_logs al
        LEFT JOIN public.profiles p ON p.id = al.actor_id
        WHERE {where_sql}
        ORDER BY al.created_at DESC
        LIMIT %s OFFSET %s
        """,
        (*params, page_size, offset),
        actor_id=staff.id,
    )
    return build_pagination(rows, total, page, page_size)


@router.post("/uploads/image")
async def upload_image(
    file: UploadFile = File(...),
    bucket: str = Form(default="general"),
    staff: StaffPrincipal = Depends(get_current_staff),
) -> dict:
    clean_bucket = bucket if bucket in ALLOWED_UPLOAD_BUCKETS else "general"
    required_perms = _BUCKET_UPLOAD_PERMISSIONS.get(clean_bucket, ("catalog.write",))
    if not any(staff.can(p) for p in required_perms):
        raise HTTPException(
            status_code=403,
            detail=f"ليس لديك صلاحية رفع ملفات في المجلد ({clean_bucket})",
        )

    content = await stream_read_upload(file)
    saved = save_validated_image(clean_bucket, content, file.filename)

    return {
        "success": True,
        "bucket": saved["bucket"],
        "filename": saved["filename"],
        "url": saved["url"],
    }


@router.get("/media/public/{bucket}/{filename}")
def serve_public_media(bucket: str, filename: str, request: Request) -> Response:
    if bucket not in ALLOWED_UPLOAD_BUCKETS or bucket in PRIVATE_BUCKETS:
        raise HTTPException(status_code=404, detail="الملف غير موجود")

    cache_headers = {
        "Cache-Control": "public, max-age=31536000, immutable",
        "CDN-Cache-Control": "public, max-age=31536000, immutable",
        "Cloudflare-CDN-Cache-Control": "public, max-age=31536000, immutable",
        "Vercel-CDN-Cache-Control": "public, max-age=31536000, immutable",
        "X-Content-Type-Options": "nosniff",
    }

    filepath = resolve_public_media_path(bucket, filename)
    if filepath:
        return FileResponse(path=str(filepath), headers=cache_headers)

    media_obj = None
    if settings.s3_storage_enabled and settings.media_storage_backend == "s3":
        media_obj = s3_get_object(bucket, filename)
    if media_obj is None:
        media_obj = load_media_from_postgres(bucket, filename)
    if media_obj is None and settings.s3_storage_enabled and settings.media_storage_backend != "s3":
        media_obj = s3_get_object(bucket, filename)

    if media_obj and not media_obj.get("is_private"):
        headers = dict(cache_headers)
        if media_obj.get("sha256"):
            etag = f'"{media_obj["sha256"]}"'
            headers["ETag"] = etag
            if request.headers.get("if-none-match", "").strip() == etag:
                return Response(status_code=304, headers=headers)
        return Response(
            content=media_obj["data"],
            media_type=str(media_obj["content_type"]),
            headers=headers,
        )

    raise HTTPException(status_code=404, detail="الملف غير موجود")


@router.get("/media/private/{bucket}/{filename}")
def serve_private_media(
    bucket: str,
    filename: str,
    request: Request,
    exp: Optional[int] = Query(default=None),
    sig: Optional[str] = Query(default=None),
) -> Response:
    if bucket not in PRIVATE_BUCKETS:
        raise HTTPException(status_code=404, detail="الملف غير موجود")

    authorized = False
    if exp is not None and sig:
        authorized = verify_private_media_signature(bucket, filename, exp, sig)

    if not authorized:
        token = extract_token(request)
        if token:
            try:
                claims = decode_access_token(token)
                if claims.get("scope") != "mobile" and claims.get("sub"):
                    staff = load_staff_profile(str(claims["sub"]))
                    needed = "payments.read" if bucket == "payment-receipts" else "support.read"
                    if staff.can(needed):
                        authorized = True
            except Exception:
                authorized = False

    if not authorized:
        raise HTTPException(status_code=403, detail="غير مصرح بالوصول إلى هذا الملف")

    private_headers = {
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    }

    filepath = resolve_private_media_path(bucket, filename)
    if filepath:
        return FileResponse(path=str(filepath), headers=private_headers)

    media_obj = None
    if settings.s3_storage_enabled and settings.media_storage_backend == "s3":
        media_obj = s3_get_object(bucket, filename)
    if media_obj is None:
        media_obj = load_media_from_postgres(bucket, filename)
    if media_obj is None and settings.s3_storage_enabled and settings.media_storage_backend != "s3":
        media_obj = s3_get_object(bucket, filename)

    if media_obj:
        return Response(
            content=media_obj["data"],
            media_type=str(media_obj["content_type"]),
            headers=private_headers,
        )

    raise HTTPException(status_code=404, detail="الملف غير موجود")
