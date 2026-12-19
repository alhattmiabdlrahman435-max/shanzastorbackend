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
    PUBLIC_MEDIA_URL_PREFIX,
    S3_PRIVATE_PREFIX,
    _cloudinary_upload_object,
    _s3_upload_object,
    check_r2_storage_health,
    detect_s3_vendor,
    infer_s3_region,
    invalidate_runtime_s3_config,
    load_media_from_postgres,
    parse_cloudinary_url,
    resolve_private_media_path,
    resolve_public_media_path,
    resolve_runtime_cloud_storage_config,
    resolve_runtime_s3_config,
    s3_get_object,
    s3_head_object,
    save_validated_image,
    stream_read_upload,
    validate_and_sanitize_image,
    verify_private_media_signature,
    verify_public_cdn_url,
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
    """Summarize Neon DB footprint, Cloud Media Storage (Cloudinary 25GB / R2 10GB), and Edge/Origin cache metrics."""
    neon_quota_mb = float(settings.neon_free_quota_mb)
    db_size_bytes = 0
    media_bytes = 0
    media_count = 0
    public_media_count = 0
    public_media_bytes = 0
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
                  (SELECT COUNT(*)::int FROM public.media_files WHERE NOT COALESCE(is_private, false)) AS public_media_count,
                  (SELECT COALESCE(SUM(size_bytes), 0)::bigint FROM public.media_files WHERE NOT COALESCE(is_private, false)) AS public_media_bytes,
                  (SELECT COUNT(*)::int FROM public.profiles WHERE role = 'customer') AS customers_count,
                  (SELECT COUNT(*)::int FROM public.products WHERE is_active = true) AS active_products_count
                """
            )
            if row:
                db_size_bytes = int(row.get("db_size_bytes") or 0)
                media_bytes = int(row.get("media_bytes") or 0)
                media_count = int(row.get("media_count") or 0)
                public_media_count = int(row.get("public_media_count") or 0)
                public_media_bytes = int(row.get("public_media_bytes") or 0)
                customers_count = int(row.get("customers_count") or 0)
                active_products_count = int(row.get("active_products_count") or 0)
        except Exception:
            pass

    db_size_mb = round(db_size_bytes / (1024 * 1024), 2)
    media_mb = round(media_bytes / (1024 * 1024), 2)
    public_media_mb = round(public_media_bytes / (1024 * 1024), 2)
    neon_usage_pct = round(min(100.0, (db_size_mb / neon_quota_mb) * 100), 1) if neon_quota_mb > 0 else 0.0

    cloud_cfg = resolve_runtime_cloud_storage_config(bypass_cache=probe_r2)
    cloud_ready = bool(cloud_cfg.get("enabled"))
    cloud_provider = str(cloud_cfg.get("provider") or "none")
    if cloud_ready and cloud_provider == "cloudinary":
        effective_backend = "cloudinary"
        free_quota_gb = 25.0
        migratable_count = public_media_count
        migratable_mb = public_media_mb
    elif cloud_ready:
        effective_backend = "s3"
        free_quota_gb = float(settings.r2_free_quota_gb)
        migratable_count = media_count
        migratable_mb = media_mb
    else:
        effective_backend = settings.media_storage_backend
        free_quota_gb = float(settings.r2_free_quota_gb)
        migratable_count = public_media_count
        migratable_mb = public_media_mb

    storage_info: dict[str, Any] = {
        "backend": effective_backend,
        "cloud_provider": cloud_provider,
        "storage_vendor": str(cloud_cfg.get("vendor") or "none"),
        "r2_configured": cloud_ready,
        "r2_source": str(cloud_cfg.get("source") or "none"),
        "r2_bucket": str(cloud_cfg.get("bucket") or "") or None,
        "r2_region": str(cloud_cfg.get("region") or "") or None,
        "r2_public_cdn_url": str(cloud_cfg.get("public_base_url") or "") or None,
        "r2_free_quota_gb": free_quota_gb,
        "webp_optimization": settings.media_webp_optimize,
        "cdn_base_url": settings.cdn_base_url or None,
        "cloudflare_purge_enabled": settings.cloudflare_purge_enabled,
        "db_size_bytes": db_size_bytes,
        "db_size_mb": db_size_mb,
        "neon_free_quota_mb": neon_quota_mb,
        "neon_usage_percent": neon_usage_pct,
        "pg_media_files_count": media_count,
        "pg_media_files_mb": media_mb,
        "pg_public_media_count": public_media_count,
        "pg_public_media_mb": public_media_mb,
        "migratable_media_count": migratable_count,
        "migratable_media_mb": migratable_mb,
        "customers_count": customers_count,
        "active_products_count": active_products_count,
        "migration_recommended": bool(migratable_count > 0 and cloud_ready),
    }
    if probe_r2:
        storage_info["r2_probe"] = check_r2_storage_health(bypass_cache=True)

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
_R2_SECRET_KEYS = {"s3_secret_access_key", "secret_access_key", "cloudinary_api_secret", "cloudinary_url"}


def _scrub_audit_setting(key: str, data: Any) -> Any:
    if key == "otp_channels" and isinstance(data, dict):
        return {k: ("***" if k in _OTP_SECRET_KEYS and v else v) for k, v in data.items()}
    if key == "r2_storage" and isinstance(data, dict):
        return {k: ("***" if k in _R2_SECRET_KEYS and v else v) for k, v in data.items()}
    return data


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


@router.get("/settings/r2-storage")
def get_r2_storage_settings(
    probe: bool = Query(default=False),
    staff: StaffPrincipal = Depends(require_permission("settings.read")),
) -> dict:
    """Return masked Cloud Storage config (Cloudinary 25GB Free or Cloudflare R2/S3) plus DB media migration stats."""
    row = db.query_one("SELECT value FROM public.store_settings WHERE key = 'r2_storage'", actor_id=staff.id)
    stored = row.get("value") if row and isinstance(row.get("value"), dict) else {}
    cloud_cfg = resolve_runtime_cloud_storage_config(bypass_cache=True)
    telemetry = _collect_storage_and_cache_telemetry(probe_r2=probe)

    cl_env_on = bool(getattr(settings, "cloudinary_storage_enabled", False))
    env_locked = bool(settings.s3_storage_enabled or cl_env_on)
    if settings.s3_storage_enabled:
        selected_provider = "r2"
    elif cl_env_on:
        selected_provider = "cloudinary"
    elif str(stored.get("provider") or "").strip().lower() in ("cloudinary", "r2"):
        selected_provider = str(stored.get("provider")).strip().lower()
    elif stored.get("s3_bucket") or stored.get("r2_account_id"):
        selected_provider = "r2"
    else:
        selected_provider = "cloudinary"

    return {
        "success": True,
        "data": {
            "source": str(cloud_cfg.get("source") or "none"),
            "configured": bool(cloud_cfg.get("enabled")),
            "provider": selected_provider,
            "active_provider": str(cloud_cfg.get("provider") or "none"),
            "storage_vendor": str(cloud_cfg.get("vendor") or "none"),
            "env_locked": env_locked,
            "enabled": stored.get("enabled", True) is not False,
            # Cloudinary (25 GB Free — Zero Credit Card)
            "cloudinary_cloud_name": str(
                stored.get("cloudinary_cloud_name") or (settings.cloudinary_cloud_name if cl_env_on else "")
            ),
            "cloudinary_api_key": str(
                stored.get("cloudinary_api_key") or (settings.cloudinary_api_key if cl_env_on else "")
            ),
            "has_cloudinary_secret": bool(
                stored.get("cloudinary_api_secret") or getattr(settings, "cloudinary_api_secret", "")
            ),
            # Cloudflare R2 / S3 (10 GB Free)
            "r2_account_id": str(stored.get("r2_account_id") or ""),
            "s3_endpoint_url": str(
                stored.get("s3_endpoint_url") or (cloud_cfg.get("endpoint_url") if settings.s3_storage_enabled else "")
            ),
            "s3_bucket": str(
                stored.get("s3_bucket") or (cloud_cfg.get("bucket") if cloud_cfg.get("provider") == "r2" else "")
            ),
            "s3_access_key_id": str(
                stored.get("s3_access_key_id") or (cloud_cfg.get("access_key_id") if settings.s3_storage_enabled else "")
            ),
            "has_secret_key": bool(stored.get("s3_secret_access_key") or settings.s3_secret_access_key),
            "s3_public_base_url": str(
                stored.get("s3_public_base_url") or (cloud_cfg.get("public_base_url") if cloud_cfg.get("provider") == "r2" else "")
            ),
            "s3_region": str(stored.get("s3_region") or cloud_cfg.get("region") or "auto"),
            # Migration Telemetry
            "pg_media_files_count": telemetry["storage"]["pg_media_files_count"],
            "pg_media_files_mb": telemetry["storage"]["pg_media_files_mb"],
            "pg_public_media_count": telemetry["storage"]["pg_public_media_count"],
            "pg_public_media_mb": telemetry["storage"]["pg_public_media_mb"],
            "migratable_media_count": telemetry["storage"]["migratable_media_count"],
            "migratable_media_mb": telemetry["storage"]["migratable_media_mb"],
            "db_size_mb": telemetry["storage"]["db_size_mb"],
            "r2_probe": telemetry["storage"].get("r2_probe"),
        },
    }


@router.put("/settings/r2-storage")
def save_r2_storage_settings(
    payload: dict[str, Any] = Body(...),
    staff: StaffPrincipal = Depends(require_permission("settings.write")),
) -> dict:
    """Save Cloud Media Storage credentials (Cloudinary 25GB Free OR Cloudflare R2/S3) safely, activate instantly, and probe."""
    old_row = db.query_one("SELECT value FROM public.store_settings WHERE key = 'r2_storage'", actor_id=staff.id)
    old_val = old_row.get("value") if old_row and isinstance(old_row.get("value"), dict) else {}

    raw_provider = str(payload.get("provider") or "").strip().lower()
    if not raw_provider:
        has_cl_payload = any(
            str(payload.get(k) or "").strip()
            for k in ("cloudinary_url", "cloudinary_cloud_name", "cloudinary_api_key", "cloudinary_api_secret")
        )
        provider = "cloudinary" if has_cl_payload else "r2"
    elif raw_provider in ("cloudinary", "r2", "s3"):
        provider = "r2" if raw_provider == "s3" else raw_provider
    else:
        raise HTTPException(status_code=400, detail="مزود التخزين السحابي غير مدعوم (المتاح: cloudinary أو r2)")

    enabled = payload.get("enabled", True) is not False
    clear_secret = bool(payload.get("clear_secret"))

    if provider == "cloudinary":
        raw_cl_url = str(payload.get("cloudinary_url") or "").strip()
        url_cloud = url_key = url_secret = ""
        if raw_cl_url and raw_cl_url != "***":
            url_cloud, url_key, url_secret = parse_cloudinary_url(raw_cl_url)
            if not (url_cloud and url_key and url_secret):
                raise HTTPException(
                    status_code=400,
                    detail="صيغة رابط CLOUDINARY_URL غير صحيحة — يجب أن تكون بالشكل: cloudinary://API_KEY:API_SECRET@CLOUD_NAME",
                )

        cloud_name = url_cloud or str(payload.get("cloudinary_cloud_name") or "").strip()
        api_key = url_key or str(payload.get("cloudinary_api_key") or "").strip()
        raw_cl_secret = url_secret or str(payload.get("cloudinary_api_secret") or "").strip()
        if clear_secret:
            api_secret = ""
        elif raw_cl_secret and raw_cl_secret != "***":
            api_secret = raw_cl_secret
        else:
            api_secret = str(old_val.get("cloudinary_api_secret") or "").strip()

        if enabled and (not cloud_name or not api_key or not api_secret):
            raise HTTPException(
                status_code=400,
                detail="يرجى لصق رابط CLOUDINARY_URL أو تعبئة Cloud Name و API Key و API Secret لتفعيل التخزين المجاني (25 GB).",
            )

        new_val = {
            **old_val,
            "provider": "cloudinary",
            "enabled": enabled,
            "cloudinary_cloud_name": cloud_name,
            "cloudinary_api_key": api_key,
            "cloudinary_api_secret": api_secret,
        }
        new_val.pop("cloudinary_url", None)
    else:
        r2_acc = str(payload.get("r2_account_id") or "").strip()
        custom_endpoint = str(payload.get("s3_endpoint_url") or "").strip().rstrip("/")
        if not custom_endpoint and r2_acc:
            custom_endpoint = f"https://{r2_acc}.r2.cloudflarestorage.com"
        if custom_endpoint and not custom_endpoint.startswith(("https://", "http://")):
            raise HTTPException(status_code=400, detail="رابط Endpoint يجب أن يبدأ بـ https://")

        bucket = str(payload.get("s3_bucket") or "").strip()
        ak = str(payload.get("s3_access_key_id") or "").strip()
        raw_sk = str(payload.get("s3_secret_access_key") or "").strip()
        if clear_secret:
            sk = ""
        elif raw_sk and raw_sk != "***":
            sk = raw_sk
        else:
            sk = str(old_val.get("s3_secret_access_key") or "").strip()

        pub = str(payload.get("s3_public_base_url") or "").strip().rstrip("/")
        if pub and not pub.startswith(("https://", "http://")):
            raise HTTPException(status_code=400, detail="رابط النطاق العام يجب أن يبدأ بـ https://")
        region = infer_s3_region(custom_endpoint, str(payload.get("s3_region") or "auto").strip() or "auto")

        if enabled and (not custom_endpoint or not bucket or not ak or not sk):
            raise HTTPException(
                status_code=400,
                detail="يرجى تعبئة S3 Endpoint (أو R2 Account ID) واسم الحاوية (Bucket) و Access Key ID و Secret Access Key لتفعيل التخزين السحابي.",
            )

        new_val = {
            **old_val,
            "provider": "r2",
            "enabled": enabled,
            "r2_account_id": r2_acc,
            "s3_endpoint_url": custom_endpoint,
            "s3_bucket": bucket,
            "s3_access_key_id": ak,
            "s3_secret_access_key": sk,
            "s3_public_base_url": pub,
            "s3_region": region,
        }
        new_val.pop("cloudinary_url", None)

    db.execute(
        """
        INSERT INTO public.store_settings (key, value, description, updated_by, updated_at)
        VALUES ('r2_storage', %s, 'Cloud Media Storage (Cloudinary 25GB Free / Cloudflare R2) runtime configuration', %s, NOW())
        ON CONFLICT (key) DO UPDATE SET
          value = EXCLUDED.value,
          updated_by = EXCLUDED.updated_by,
          updated_at = NOW()
        """,
        (adapt_jsonb(new_val), staff.id),
        actor_id=staff.id,
    )
    invalidate_runtime_s3_config()
    db.audit(
        staff.id,
        "setting.r2_storage_updated",
        "store_setting",
        "r2_storage",
        old_data=_scrub_audit_setting("r2_storage", old_val),
        new_data=_scrub_audit_setting("r2_storage", new_val),
    )

    probe_result = check_r2_storage_health(bypass_cache=True)
    vendor = detect_s3_vendor(str(new_val.get("s3_endpoint_url") or ""), provider)
    if provider == "cloudinary":
        provider_label = "Cloudinary (25 GB مجاني بدون بطاقة)"
    elif vendor == "backblaze_b2":
        provider_label = "Backblaze B2 (10 GB مجاني بدون بطاقة)"
    elif vendor == "cloudflare_r2":
        provider_label = "Cloudflare R2"
    else:
        provider_label = "التخزين السحابي S3"
    if probe_result.get("reachable"):
        msg = f"تم حفظ إعدادات {provider_label} والتحقق من الاتصال بنجاح!"
    elif enabled:
        msg = (
            "تم حفظ إعدادات Cloudinary ولكن تعذر الاتصال حالياً — تحقق من Cloud Name و API Key و API Secret."
            if provider == "cloudinary"
            else f"تم حفظ إعدادات {provider_label} ولكن تعذر الوصول إلى الحاوية حالياً ({probe_result.get('error') or 'تحقق من المفاتيح والمنطقة وصلاحية Read & Write'})."
        )
    else:
        msg = "تم إيقاف التخزين السحابي والعودة إلى التخزين الاحتياطي."

    return {
        "success": True,
        "provider": provider,
        "vendor": vendor,
        "probe": probe_result,
        "message": msg,
    }


@router.post("/settings/r2-storage/migrate")
def migrate_pg_media_batch_to_r2(
    payload: dict[str, Any] = Body(default={}),
    staff: StaffPrincipal = Depends(require_permission("settings.write")),
) -> dict:
    """Safely migrate a batch of images from public.media_files into Cloudinary (25GB Free) or Cloudflare R2/S3 with HEAD verification."""
    from pathlib import Path
    from deploy.migrate_media_to_r2 import (
        build_r2_target_reference,
        collect_media_url_aliases,
        rewrite_database_media_references,
    )

    cloud_cfg = resolve_runtime_cloud_storage_config(bypass_cache=True)
    if not cloud_cfg.get("enabled"):
        raise HTTPException(
            status_code=400,
            detail="يرجى ضبط وتفعيل إعدادات التخزين السحابي (Cloudinary أو Cloudflare R2) أولاً قبل بدء ترحيل الصور.",
        )

    provider = str(cloud_cfg.get("provider") or "r2")
    probe = check_r2_storage_health(bypass_cache=True)
    if not probe.get("reachable"):
        provider_name = "Cloudinary" if provider == "cloudinary" else "حاوية R2"
        raise HTTPException(
            status_code=502,
            detail=f"تعذر الاتصال بـ {provider_name} ({probe.get('error') or 'غير متاح'}) — لن يتم حذف أي صورة من قاعدة البيانات.",
        )

    batch_size = max(1, min(30, int(payload.get("batch_size") or 12)))
    optimize_webp = payload.get("optimize_webp", True) is not False
    prune_migrated = payload.get("prune_migrated", True) is not False
    public_base = str(cloud_cfg.get("public_base_url") or "").strip().rstrip("/")

    if provider == "cloudinary":
        # Keep private receipts & chat attachments protected inside PostgreSQL (HMAC-signed); migrate public catalog media to Cloudinary CDN
        rows = db.query(
            """
            SELECT bucket, filename, content_type, is_private, size_bytes, data
            FROM public.media_files
            WHERE NOT COALESCE(is_private, false)
            ORDER BY size_bytes DESC, created_at ASC
            LIMIT %s
            """,
            (batch_size,),
            actor_id=staff.id,
        )
    else:
        rows = db.query(
            """
            SELECT bucket, filename, content_type, is_private, size_bytes, data
            FROM public.media_files
            ORDER BY size_bytes DESC, created_at ASC
            LIMIT %s
            """,
            (batch_size,),
            actor_id=staff.id,
        )

    migrated = 0
    failed = 0
    reclaimed_bytes = 0
    errors: list[str] = []
    url_map: dict[str, str] = {}
    migrated_keys: list[tuple[str, str]] = []

    for row in rows:
        bucket = str(row["bucket"])
        orig_filename = str(row["filename"])
        raw_bytes = bytes(row["data"])
        orig_size = int(row.get("size_bytes") or len(raw_bytes))
        orig_ext = Path(orig_filename).suffix.lower() or ".webp"
        out_filename = orig_filename
        upload_bytes = raw_bytes
        upload_ext = orig_ext

        try:
            if optimize_webp and orig_ext in {".jpg", ".jpeg", ".png"}:
                try:
                    opt_bytes, opt_ext = validate_and_sanitize_image(raw_bytes, orig_filename, force_webp=True)
                    if opt_bytes and len(opt_bytes) < len(raw_bytes):
                        upload_bytes = opt_bytes
                        upload_ext = opt_ext
                        out_filename = f"{Path(orig_filename).stem}{opt_ext}"
                except Exception:
                    upload_bytes = raw_bytes
                    upload_ext = orig_ext
                    out_filename = orig_filename

            if provider == "cloudinary":
                secure_url = _cloudinary_upload_object(bucket, out_filename, upload_bytes, upload_ext, cl_cfg=cloud_cfg)
                if not verify_public_cdn_url(secure_url):
                    failed += 1
                    errors.append(f"{bucket}/{orig_filename}: فشل التحقق من رابط Cloudinary بعد الرفع")
                    continue
                target_ref = secure_url
            else:
                _s3_upload_object(bucket, out_filename, upload_bytes, upload_ext, s3_cfg=cloud_cfg)
                if not s3_head_object(bucket, out_filename, s3_cfg=cloud_cfg):
                    failed += 1
                    errors.append(f"{bucket}/{orig_filename}: فشل التحقق بعد الرفع")
                    continue
                target_ref, _ = build_r2_target_reference(bucket, out_filename, public_base_url=public_base)

            url_map.update(collect_media_url_aliases(bucket, orig_filename, target_ref))
            if out_filename != orig_filename:
                url_map.update(collect_media_url_aliases(bucket, out_filename, target_ref))

            migrated += 1
            reclaimed_bytes += orig_size
            migrated_keys.append((bucket, orig_filename))
        except Exception as exc:
            failed += 1
            errors.append(f"{bucket}/{orig_filename}: {exc}")

    url_updates = 0
    if migrated_keys:
        with db.transaction(actor_id=staff.id) as conn:
            if url_map:
                url_updates = rewrite_database_media_references(conn, url_map)
            if prune_migrated:
                for bkt, fname in migrated_keys:
                    conn.execute(
                        "DELETE FROM public.media_files WHERE bucket = %s AND filename = %s",
                        (bkt, fname),
                    )
        invalidate_storefront_cache()
        db.audit(
            staff.id,
            "storage.r2_batch_migrated",
            "media_files",
            None,
            new_data={
                "provider": provider,
                "migrated": migrated,
                "failed": failed,
                "pruned": prune_migrated,
                "reclaimed_mb": round(reclaimed_bytes / (1024 * 1024), 2),
                "url_updates": url_updates,
            },
        )

    rem_row = db.query_one(
        """
        SELECT
          COUNT(*) FILTER (WHERE NOT COALESCE(is_private, false))::int AS public_cnt,
          COALESCE(SUM(size_bytes) FILTER (WHERE NOT COALESCE(is_private, false)), 0)::bigint AS public_bytes,
          COUNT(*)::int AS total_cnt,
          COALESCE(SUM(size_bytes), 0)::bigint AS total_bytes,
          COUNT(*) FILTER (WHERE COALESCE(is_private, false))::int AS private_cnt
        FROM public.media_files
        """,
        actor_id=staff.id,
    ) or {}
    if provider == "cloudinary":
        remaining_count = int(rem_row.get("public_cnt") or 0)
        remaining_mb = round(int(rem_row.get("public_bytes") or 0) / (1024 * 1024), 2)
    else:
        remaining_count = int(rem_row.get("total_cnt") or 0)
        remaining_mb = round(int(rem_row.get("total_bytes") or 0) / (1024 * 1024), 2)

    return {
        "success": True,
        "provider": provider,
        "migrated": migrated,
        "failed": failed,
        "url_updates": url_updates,
        "reclaimed_mb": round(reclaimed_bytes / (1024 * 1024), 2),
        "remaining_in_db": remaining_count,
        "remaining_mb": remaining_mb,
        "remaining_total_in_db": int(rem_row.get("total_cnt") or 0),
        "remaining_private_in_db": int(rem_row.get("private_cnt") or 0),
        "done": remaining_count == 0 or (migrated == 0 and failed > 0),
        "errors": errors[:10],
    }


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
    elif key == "r2_storage" and isinstance(value, dict):
        old_val = old.get("value") if old and isinstance(old.get("value"), dict) else {}
        merged = dict(value)
        for sk in _R2_SECRET_KEYS:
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
    if key == "r2_storage":
        invalidate_runtime_s3_config()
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

    s3_cfg = resolve_runtime_s3_config()
    media_obj = None
    if settings.s3_storage_enabled:
        media_obj = s3_get_object(bucket, filename)
    elif s3_cfg.get("enabled"):
        media_obj = s3_get_object(bucket, filename, s3_cfg=s3_cfg)
    if media_obj is None and (settings.s3_storage_enabled or s3_cfg.get("enabled")):
        from pathlib import Path
        ext_low = Path(filename).suffix.lower()
        if ext_low in {".png", ".jpg", ".jpeg"}:
            webp_alt = f"{Path(filename).stem}.webp"
            if settings.s3_storage_enabled:
                media_obj = s3_get_object(bucket, webp_alt)
            else:
                media_obj = s3_get_object(bucket, webp_alt, s3_cfg=s3_cfg)
    if media_obj is None:
        media_obj = load_media_from_postgres(bucket, filename)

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

    s3_cfg = resolve_runtime_s3_config()
    media_obj = None
    if settings.s3_storage_enabled:
        media_obj = s3_get_object(bucket, filename)
    elif s3_cfg.get("enabled"):
        media_obj = s3_get_object(bucket, filename, s3_cfg=s3_cfg)
    if media_obj is None and (settings.s3_storage_enabled or s3_cfg.get("enabled")):
        from pathlib import Path
        ext_low = Path(filename).suffix.lower()
        if ext_low in {".png", ".jpg", ".jpeg"}:
            webp_alt = f"{Path(filename).stem}.webp"
            if settings.s3_storage_enabled:
                media_obj = s3_get_object(bucket, webp_alt)
            else:
                media_obj = s3_get_object(bucket, webp_alt, s3_cfg=s3_cfg)
    if media_obj is None:
        media_obj = load_media_from_postgres(bucket, filename)

    if media_obj:
        return Response(
            content=media_obj["data"],
            media_type=str(media_obj["content_type"]),
            headers=private_headers,
        )

    raise HTTPException(status_code=404, detail="الملف غير موجود")
