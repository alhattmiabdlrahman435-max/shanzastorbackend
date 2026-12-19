"""Secure image upload handling, Pillow validation, and HMAC-signed private media URLs."""

from __future__ import annotations

from datetime import datetime, timezone
import base64
import hashlib
import hmac
import io
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from fastapi import HTTPException, UploadFile
from PIL import Image, UnidentifiedImageError

from backend.config import settings

ALLOWED_IMAGE_EXTENSIONS: set[str] = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
ALLOWED_UPLOAD_BUCKETS: set[str] = {
    "product-images",
    "category-images",
    "brand-logos",
    "payment-icons",
    "banner-images",
    "in-app-messages",
    "avatars",
    "review-images",
    "payment-receipts",
    "chat-attachments",
    "general",
}
PRIVATE_BUCKETS: set[str] = {"payment-receipts", "chat-attachments"}
MAX_UPLOAD_BYTES = 4 * 1024 * 1024
MAX_IMAGE_DIMENSION = 1400
READ_CHUNK_BYTES = 64 * 1024
PRIVATE_MEDIA_URL_PREFIX = "/api/media/private/"
PUBLIC_MEDIA_URL_PREFIX = "/api/media/public/"
SUPABASE_PRIVATE_PREFIX = "sb-private://"
S3_PRIVATE_PREFIX = "s3-private://"

_EXT_MIME_TYPES: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}
_ENSURED_BUCKETS: set[str] = set()
_RUNTIME_S3_CACHE: dict[str, object] = {"ts": 0.0, "cfg": None}
_RUNTIME_S3_TTL_SECONDS = 20.0
logger = logging.getLogger("shanza.uploads")


def invalidate_runtime_s3_config() -> None:
    _RUNTIME_S3_CACHE["ts"] = 0.0
    _RUNTIME_S3_CACHE["cfg"] = None


def parse_cloudinary_url(raw_url: str) -> tuple[str, str, str]:
    """Parse `cloudinary://api_key:api_secret@cloud_name` (or `CLOUDINARY_URL=...`) -> (cloud_name, api_key, api_secret)."""
    raw = str(raw_url or "").strip().strip('"').strip("'")
    if raw.upper().startswith("CLOUDINARY_URL="):
        raw = raw.split("=", 1)[1].strip().strip('"').strip("'")
    if not raw.startswith("cloudinary://"):
        return "", "", ""
    parsed = urlparse(raw)
    cloud = (parsed.hostname or "").strip()
    key = unquote(parsed.username or "").strip()
    secret = unquote(parsed.password or "").strip()
    return cloud, key, secret


def infer_s3_region(endpoint_url: str, configured_region: str = "auto") -> str:
    """Resolve exact AWS SigV4 signing region (critical for Backblaze B2 & AWS S3 endpoints)."""
    clean_region = str(configured_region or "").strip()
    if clean_region and clean_region.lower() != "auto":
        return clean_region
    host = (urlparse(str(endpoint_url or "").strip()).hostname or "").lower()
    for pattern in (
        r"^s3\.([a-z0-9-]+)\.backblazeb2\.com$",
        r"^s3\.([a-z0-9-]+)\.amazonaws\.com$",
    ):
        m = re.match(pattern, host)
        if m:
            return m.group(1)
    return clean_region or "auto"


def detect_s3_vendor(endpoint_url: str, provider: str = "r2") -> str:
    if provider == "cloudinary":
        return "cloudinary"
    low = str(endpoint_url or "").lower()
    if "backblazeb2.com" in low:
        return "backblaze_b2"
    if "r2.cloudflarestorage.com" in low:
        return "cloudflare_r2"
    if "supabase.co" in low:
        return "supabase_s3"
    return "s3" if low else "none"


def resolve_runtime_cloud_storage_config(*, bypass_cache: bool = False) -> dict[str, object]:
    """Return active external cloud media storage config (Backblaze B2 / Cloudflare R2 / S3 OR Cloudinary)."""
    if settings.s3_storage_enabled:
        ep = settings.s3_endpoint_url.rstrip("/")
        return {
            "enabled": True,
            "provider": "r2",
            "vendor": detect_s3_vendor(ep, "r2"),
            "source": "env",
            "endpoint_url": ep,
            "bucket": settings.s3_bucket,
            "access_key_id": settings.s3_access_key_id,
            "secret_access_key": settings.s3_secret_access_key,
            "region": infer_s3_region(ep, settings.s3_region or "auto"),
            "public_base_url": settings.s3_public_base_url.rstrip("/"),
            "r2_account_id": "",
            "cloud_name": "",
            "api_key": "",
            "api_secret": "",
        }
    if getattr(settings, "cloudinary_storage_enabled", False):
        return {
            "enabled": True,
            "provider": "cloudinary",
            "vendor": "cloudinary",
            "source": "env",
            "endpoint_url": "",
            "bucket": "",
            "access_key_id": "",
            "secret_access_key": "",
            "region": "auto",
            "public_base_url": f"https://res.cloudinary.com/{settings.cloudinary_cloud_name}",
            "r2_account_id": "",
            "cloud_name": settings.cloudinary_cloud_name,
            "api_key": settings.cloudinary_api_key,
            "api_secret": settings.cloudinary_api_secret,
        }

    now = time.monotonic()
    cached = _RUNTIME_S3_CACHE.get("cfg")
    if not bypass_cache and cached is not None and (now - float(_RUNTIME_S3_CACHE.get("ts") or 0.0)) < _RUNTIME_S3_TTL_SECONDS:
        return dict(cached)  # type: ignore[arg-type]

    cfg: dict[str, object] = {
        "enabled": False,
        "provider": "none",
        "vendor": "none",
        "source": "none",
        "endpoint_url": "",
        "bucket": "",
        "access_key_id": "",
        "secret_access_key": "",
        "region": "auto",
        "public_base_url": "",
        "r2_account_id": "",
        "cloud_name": "",
        "api_key": "",
        "api_secret": "",
    }
    try:
        from backend.db import db

        if db.mode == "postgres":
            row = db.query_one("SELECT value FROM public.store_settings WHERE key = 'r2_storage'")
            val = (row or {}).get("value")
            if isinstance(val, dict):
                provider = str(val.get("provider") or "r2").strip().lower()
                if provider not in ("cloudinary", "r2", "s3"):
                    provider = "r2"
                is_on = val.get("enabled", True) is not False

                if provider == "cloudinary":
                    cloud_name = str(val.get("cloudinary_cloud_name") or "").strip()
                    api_key = str(val.get("cloudinary_api_key") or "").strip()
                    api_secret = str(val.get("cloudinary_api_secret") or "").strip()
                    ready = bool(is_on and cloud_name and api_key and api_secret)
                    cfg = {
                        "enabled": ready,
                        "provider": "cloudinary" if ready else "none",
                        "vendor": "cloudinary" if ready else "none",
                        "source": "dashboard" if ready else "none",
                        "endpoint_url": "",
                        "bucket": f"cloudinary:{cloud_name}" if cloud_name else "",
                        "access_key_id": "",
                        "secret_access_key": "",
                        "region": "auto",
                        "public_base_url": f"https://res.cloudinary.com/{cloud_name}" if cloud_name else "",
                        "r2_account_id": "",
                        "cloud_name": cloud_name,
                        "api_key": api_key,
                        "api_secret": api_secret,
                    }
                else:
                    r2_acc = str(val.get("r2_account_id") or "").strip()
                    endpoint = (
                        str(val.get("s3_endpoint_url") or "").strip()
                        or (f"https://{r2_acc}.r2.cloudflarestorage.com" if r2_acc else "")
                    ).rstrip("/")
                    bucket = str(val.get("s3_bucket") or "").strip()
                    ak = str(val.get("s3_access_key_id") or "").strip()
                    sk = str(val.get("s3_secret_access_key") or "").strip()
                    pub = str(val.get("s3_public_base_url") or "").strip().rstrip("/")
                    region = infer_s3_region(endpoint, str(val.get("s3_region") or "auto").strip() or "auto")
                    ready = bool(is_on and endpoint and bucket and ak and sk)
                    cfg = {
                        "enabled": ready,
                        "provider": "r2" if ready else "none",
                        "vendor": detect_s3_vendor(endpoint, "r2") if ready else "none",
                        "source": "dashboard" if ready else "none",
                        "endpoint_url": endpoint,
                        "bucket": bucket,
                        "access_key_id": ak,
                        "secret_access_key": sk,
                        "region": region,
                        "public_base_url": pub,
                        "r2_account_id": r2_acc,
                        "cloud_name": "",
                        "api_key": "",
                        "api_secret": "",
                    }
    except Exception:
        logger.debug("Runtime cloud storage lookup skipped")

    _RUNTIME_S3_CACHE["ts"] = now
    _RUNTIME_S3_CACHE["cfg"] = dict(cfg)
    return cfg


def resolve_runtime_s3_config(*, bypass_cache: bool = False) -> dict[str, object]:
    """Return active S3/R2 config only (returns enabled=False when active provider is Cloudinary)."""
    cfg = resolve_runtime_cloud_storage_config(bypass_cache=bypass_cache)
    if cfg.get("provider") not in ("r2", "s3"):
        return {**cfg, "enabled": False}
    return cfg


def _cloudinary_sign_params(params: dict[str, str], api_secret: str) -> str:
    """Compute official Cloudinary SHA-1 upload signature over sorted non-empty parameters."""
    to_sign = "&".join(f"{k}={v}" for k, v in sorted(params.items()) if v != "")
    return hashlib.sha1(f"{to_sign}{api_secret}".encode("utf-8")).hexdigest()


def _build_multipart_form_data(fields: dict[str, str], file_field: str, filename: str, content: bytes, mime: str) -> tuple[bytes, str]:
    boundary = f"----ShanzaBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for key, val in fields.items():
        chunks.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{val}\r\n".encode("utf-8")
        )
    chunks.append(
        (
            f"--{boundary}\r\n"
            f"Content-Disposition: form-data; name=\"{file_field}\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {mime}\r\n\r\n"
        ).encode("utf-8")
    )
    chunks.append(content)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _cloudinary_upload_object(
    bucket: str,
    filename: str,
    content: bytes,
    ext: str,
    *,
    cl_cfg: dict[str, object] | None = None,
) -> str:
    """Upload validated image directly to Cloudinary (25 GB Free, zero card) and return HTTPS CDN secure_url."""
    cfg = cl_cfg or resolve_runtime_cloud_storage_config()
    cloud_name = str(cfg.get("cloud_name") or "").strip()
    api_key = str(cfg.get("api_key") or "").strip()
    api_secret = str(cfg.get("api_secret") or "").strip()
    if not (cloud_name and api_key and api_secret):
        raise HTTPException(status_code=502, detail="إعدادات Cloudinary غير مكتملة")

    mime = _EXT_MIME_TYPES.get(ext.lower(), "application/octet-stream")
    folder = f"shanza/{bucket}"
    public_id = Path(filename).stem
    timestamp = str(int(time.time()))
    signable = {
        "folder": folder,
        "overwrite": "true",
        "public_id": public_id,
        "timestamp": timestamp,
    }
    signature = _cloudinary_sign_params(signable, api_secret)
    fields = {**signable, "api_key": api_key, "signature": signature}
    body, content_type = _build_multipart_form_data(fields, "file", filename, content, mime)

    url = f"https://api.cloudinary.com/v1_1/{quote(cloud_name, safe='')}/image/upload"
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": content_type, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=25.0) as resp:
            payload = json.loads((resp.read() or b"{}").decode("utf-8", errors="ignore"))
            secure_url = str(payload.get("secure_url") or "").strip()
            if not secure_url:
                raise HTTPException(status_code=502, detail="لم يُعد Cloudinary رابط الصورة بعد الرفع")
            return secure_url
    except urllib.error.HTTPError as exc:
        err_body = exc.read()[:300].decode("utf-8", errors="ignore")
        logger.error("Cloudinary upload failed (%s/%s): HTTP %s %s", bucket, filename, exc.code, err_body)
        raise HTTPException(status_code=502, detail=f"تعذر رفع الصورة إلى Cloudinary (HTTP {exc.code})") from exc


def verify_public_cdn_url(url: str) -> bool:
    """Verify an uploaded public CDN URL (e.g. Cloudinary secure_url) responds HTTP 200 on HEAD."""
    clean = str(url or "").strip()
    if not clean.startswith(("https://", "http://")):
        return False
    req = urllib.request.Request(clean, method="HEAD")
    try:
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            return resp.status in (200, 204)
    except Exception:
        return False


def check_cloudinary_storage_health(*, cl_cfg: dict[str, object] | None = None) -> dict[str, object]:
    """Verify Cloudinary credentials via official authenticated Admin API /ping endpoint."""
    cfg = cl_cfg or resolve_runtime_cloud_storage_config(bypass_cache=True)
    cloud_name = str(cfg.get("cloud_name") or "").strip()
    api_key = str(cfg.get("api_key") or "").strip()
    api_secret = str(cfg.get("api_secret") or "").strip()
    enabled = bool(cfg.get("enabled") and cfg.get("provider") == "cloudinary" and cloud_name and api_key and api_secret)
    info: dict[str, object] = {
        "configured": enabled,
        "provider": "cloudinary",
        "source": str(cfg.get("source") or "none"),
        "backend": "cloudinary" if enabled else settings.media_storage_backend,
        "bucket": f"cloudinary:{cloud_name}" if cloud_name else None,
        "public_cdn_configured": bool(cloud_name),
        "webp_optimization": getattr(settings, "media_webp_optimize", True),
        "reachable": False,
    }
    if not enabled:
        return info
    auth_raw = base64.b64encode(f"{api_key}:{api_secret}".encode("utf-8")).decode("ascii")
    ping_url = f"https://api.cloudinary.com/v1_1/{quote(cloud_name, safe='')}/ping"
    req = urllib.request.Request(
        ping_url,
        method="GET",
        headers={"Authorization": f"Basic {auth_raw}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            info["reachable"] = resp.status == 200
            info["status_code"] = resp.status
    except urllib.error.HTTPError as exc:
        info["status_code"] = exc.code
        info["error"] = f"HTTP {exc.code}"
    except Exception as exc:
        info["error"] = str(exc)
    return info


async def stream_read_upload(file: UploadFile, max_bytes: int = MAX_UPLOAD_BYTES) -> bytes:
    """Read UploadFile in bounded chunks so oversized payloads cannot exhaust RAM."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(READ_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=400,
                detail=f"حجم الصورة يتجاوز الحد المسموح ({max_bytes // (1024 * 1024)}MB)",
            )
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise HTTPException(status_code=400, detail="الملف المرفوع فارغ")
    return data


def validate_and_sanitize_image(
    content: bytes,
    filename: str | None,
    *,
    force_webp: bool = False,
) -> tuple[bytes, str]:
    """Validate extension + actual image binary via Pillow and strip EXIF/unsafe payloads."""
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="صيغة الصورة غير مدعومة (المسموح: JPG, PNG, WEBP, GIF)",
        )
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=400,
            detail=f"حجم الصورة يتجاوز الحد المسموح ({MAX_UPLOAD_BYTES // (1024 * 1024)}MB)",
        )
    if not content:
        raise HTTPException(status_code=400, detail="الملف المرفوع فارغ")

    try:
        with Image.open(io.BytesIO(content)) as verify_img:
            verify_img.verify()

        with Image.open(io.BytesIO(content)) as img:
            fmt = (img.format or "").upper()
            if fmt not in {"JPEG", "PNG", "WEBP", "GIF"}:
                raise HTTPException(status_code=400, detail="محتوى الملف ليس صورة صالحة")

            # Preserve animated GIFs after verification; re-encode & downscale static images
            # so large phone photos shrink to ~100-200 KB on free-tier DB/Object storage.
            if fmt == "GIF" and getattr(img, "is_animated", False):
                return content, ".gif"

            if max(img.size) > MAX_IMAGE_DIMENSION:
                img.thumbnail((MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION), Image.Resampling.LANCZOS)

            out = io.BytesIO()
            if fmt == "JPEG":
                rgb = img.convert("RGB")
                rgb.save(out, format="JPEG", quality=82, optimize=True)
                primary_bytes, primary_ext = out.getvalue(), ".jpg"
            elif fmt == "PNG":
                rgba = img.convert("RGBA") if img.mode in ("RGBA", "LA", "P") else img.convert("RGB")
                rgba.save(out, format="PNG", compress_level=6, optimize=True)
                primary_bytes, primary_ext = out.getvalue(), ".png"
            elif fmt == "WEBP":
                rgba = img.convert("RGBA") if img.mode in ("RGBA", "LA", "P") else img.convert("RGB")
                rgba.save(out, format="WEBP", quality=82, method=4)
                primary_bytes, primary_ext = out.getvalue(), ".webp"
            else:
                img.convert("RGBA").save(out, format="GIF")
                primary_bytes, primary_ext = out.getvalue(), ".gif"

            return _maybe_optimize_to_webp(img, primary_bytes, primary_ext, force_webp=force_webp)
    except HTTPException:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="محتوى الملف ليس صورة صالحة") from exc


def _compute_signature(bucket: str, filename: str, exp: int) -> str:
    msg = f"{bucket}/{filename}:{exp}".encode("utf-8")
    return hmac.new(settings.auth_secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def verify_private_media_signature(bucket: str, filename: str, exp: int, sig: str) -> bool:
    if not sig or exp < int(time.time()):
        return False
    expected = _compute_signature(bucket, filename, exp)
    return hmac.compare_digest(expected, sig.strip())


def build_signed_private_url(bucket: str, filename: str, ttl_seconds: int = 86400) -> str:
    clean_name = Path(filename).name
    exp = int(time.time()) + max(60, ttl_seconds)
    sig = _compute_signature(bucket, clean_name, exp)
    return f"{PRIVATE_MEDIA_URL_PREFIX}{bucket}/{clean_name}?exp={exp}&sig={sig}"


def _is_safe_media_segment(bucket: str, filename: str) -> str | None:
    if bucket not in ALLOWED_UPLOAD_BUCKETS:
        return None
    clean_name = Path(filename).name
    if not clean_name or clean_name != filename or ".." in filename or "/" in filename or "\\" in filename:
        return None
    return clean_name


def save_media_to_postgres(
    bucket: str,
    filename: str,
    content: bytes,
    ext: str,
    *,
    is_private: bool,
) -> None:
    from backend.db import db

    content_type = _EXT_MIME_TYPES.get(ext.lower(), "application/octet-stream")
    digest = hashlib.sha256(content).hexdigest()
    db.execute(
        """
        INSERT INTO public.media_files (bucket, filename, content_type, is_private, size_bytes, sha256, data)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (bucket, filename) DO UPDATE SET
          content_type = EXCLUDED.content_type,
          is_private = EXCLUDED.is_private,
          size_bytes = EXCLUDED.size_bytes,
          sha256 = EXCLUDED.sha256,
          data = EXCLUDED.data
        """,
        (bucket, filename, content_type, is_private, len(content), digest, content),
    )


def load_media_from_postgres(bucket: str, filename: str) -> dict[str, object] | None:
    clean_name = _is_safe_media_segment(bucket, filename)
    if not clean_name:
        return None
    from backend.db import db

    if db.mode != "postgres":
        return None
    try:
        row = db.query_one(
            """
            SELECT content_type, is_private, sha256, data
            FROM public.media_files
            WHERE bucket = %s AND filename = %s
            LIMIT 1
            """,
            (bucket, clean_name),
        )
        if row and row.get("data") is not None:
            raw_data = row["data"]
            return {
                "content_type": str(row.get("content_type") or "application/octet-stream"),
                "is_private": bool(row.get("is_private")),
                "sha256": str(row.get("sha256") or ""),
                "data": bytes(raw_data),
            }
    except Exception:
        logger.debug("Media lookup in PostgreSQL skipped for %s/%s", bucket, clean_name)
    return None


def resolve_public_media_path(bucket: str, filename: str) -> Path | None:
    if bucket in PRIVATE_BUCKETS:
        return None
    clean_name = _is_safe_media_segment(bucket, filename)
    if not clean_name:
        return None
    candidate = settings.uploads_dir / bucket / clean_name
    return candidate if candidate.is_file() else None


def resolve_private_media_path(bucket: str, filename: str) -> Path | None:
    """Safely locate a private media file without allowing path traversal."""
    if bucket not in PRIVATE_BUCKETS:
        return None
    clean_name = Path(filename).name
    if not clean_name or clean_name != filename or ".." in filename or "/" in filename or "\\" in filename:
        return None
    private_candidate = settings.private_uploads_dir / bucket / clean_name
    if private_candidate.is_file():
        return private_candidate
    # Backward compatibility for legacy files saved before private storage migration
    legacy_candidate = settings.uploads_dir / bucket / clean_name
    if legacy_candidate.is_file():
        return legacy_candidate
    return None


def _supabase_request(
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    json_payload: dict[str, object] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 15.0,
) -> tuple[int, bytes]:
    base = settings.supabase_url.rstrip("/")
    key = settings.supabase_service_role_key
    req_headers: dict[str, str] = {
        "Authorization": f"Bearer {key}",
        "apikey": key,
    }
    if json_payload is not None:
        body = json.dumps(json_payload).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    if headers:
        req_headers.update(headers)

    req = urllib.request.Request(
        f"{base}{path}",
        data=body,
        headers=req_headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _ensure_supabase_bucket(bucket: str) -> None:
    if bucket in _ENSURED_BUCKETS:
        return
    is_public = bucket not in PRIVATE_BUCKETS
    status, raw = _supabase_request(
        "POST",
        "/storage/v1/bucket",
        json_payload={"id": bucket, "name": bucket, "public": is_public},
        timeout=10.0,
    )
    if status in (200, 201, 409):
        _ENSURED_BUCKETS.add(bucket)
        return
    # Bucket may already exist with a slightly different status payload
    if b"already exists" in raw.lower() or b"duplicate" in raw.lower():
        _ENSURED_BUCKETS.add(bucket)
        return
    logger.warning("Supabase bucket ensure (%s) returned HTTP %s: %s", bucket, status, raw[:200])


def _upload_to_supabase_storage(bucket: str, filename: str, content: bytes, ext: str) -> None:
    _ensure_supabase_bucket(bucket)
    mime = _EXT_MIME_TYPES.get(ext.lower(), "application/octet-stream")
    status, raw = _supabase_request(
        "POST",
        f"/storage/v1/object/{bucket}/{filename}",
        body=content,
        headers={"Content-Type": mime, "x-upsert": "true"},
        timeout=20.0,
    )
    if status not in (200, 201):
        logger.error("Supabase Storage upload failed (%s/%s): HTTP %s %s", bucket, filename, status, raw[:300])
        raise HTTPException(status_code=502, detail="تعذر حفظ الصورة في التخزين السحابي")


def create_supabase_signed_url(bucket: str, filename: str, ttl_seconds: int = 86400) -> str | None:
    if not settings.supabase_storage_enabled:
        return None
    clean_name = Path(filename).name
    try:
        status, raw = _supabase_request(
            "POST",
            f"/storage/v1/object/sign/{bucket}/{clean_name}",
            json_payload={"expiresIn": max(60, ttl_seconds)},
            timeout=10.0,
        )
        if status == 200:
            data = json.loads(raw.decode("utf-8"))
            signed_path = data.get("signedURL") or data.get("signedUrl")
            if isinstance(signed_path, str) and signed_path:
                if signed_path.startswith("http://") or signed_path.startswith("https://"):
                    return signed_path
                prefix = "/storage/v1" if not signed_path.startswith("/storage/v1") else ""
                return f"{settings.supabase_url.rstrip('/')}{prefix}{signed_path}"
    except Exception:
        logger.exception("Failed to create Supabase signed URL for %s/%s", bucket, clean_name)
    return None


def _maybe_optimize_to_webp(
    img: Image.Image,
    primary_bytes: bytes,
    primary_ext: str,
    *,
    force_webp: bool = False,
) -> tuple[bytes, str]:
    """Shrink large (>= 64 KB) static raster photos to WebP while preserving tiny fixtures and animations."""
    if not force_webp and not getattr(settings, "media_webp_optimize", True):
        return primary_bytes, primary_ext
    if primary_ext not in {".png", ".jpg"}:
        return primary_bytes, primary_ext
    if not force_webp and len(primary_bytes) < 65536:
        return primary_bytes, primary_ext
    try:
        webp_buf = io.BytesIO()
        mode = "RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB"
        converted = img.convert(mode)
        converted.save(webp_buf, format="WEBP", quality=80, method=5)
        webp_bytes = webp_buf.getvalue()
        if webp_bytes and len(webp_bytes) <= int(len(primary_bytes) * 0.85):
            return webp_bytes, ".webp"
    except Exception:
        logger.debug("Adaptive WebP conversion skipped; keeping original format %s", primary_ext)
    return primary_bytes, primary_ext


def _s3_signing_key(secret_key: str, date_stamp: str, region: str, service: str = "s3") -> bytes:
    def _sign(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    k_date = _sign(f"AWS4{secret_key}".encode("utf-8"), date_stamp)
    k_region = _sign(k_date, region)
    k_service = _sign(k_region, service)
    return _sign(k_service, "aws4_request")


def _s3_build_signed_headers(
    method: str,
    canonical_uri: str,
    *,
    payload: bytes = b"",
    extra_headers: dict[str, str] | None = None,
    query_params: dict[str, str] | None = None,
    s3_cfg: dict[str, object] | None = None,
) -> tuple[str, dict[str, str]]:
    cfg = s3_cfg or resolve_runtime_s3_config()
    endpoint = str(cfg.get("endpoint_url") or "").rstrip("/")
    parsed = urlparse(endpoint)
    host = parsed.netloc
    now = datetime.now(timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")
    region = infer_s3_region(endpoint, str(cfg.get("region") or "auto"))
    payload_hash = hashlib.sha256(payload).hexdigest()

    headers_lower: dict[str, str] = {
        "host": host,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
    }
    if extra_headers:
        for k, v in extra_headers.items():
            headers_lower[k.lower().strip()] = str(v).strip()

    sorted_items = sorted(headers_lower.items(), key=lambda kv: kv[0])
    canonical_headers = "".join(f"{k}:{v}\n" for k, v in sorted_items)
    signed_headers = ";".join(k for k, _ in sorted_items)

    canonical_qs = ""
    if query_params:
        canonical_qs = "&".join(
            f"{quote(str(k), safe='')}={quote(str(v), safe='')}"
            for k, v in sorted(query_params.items())
        )

    canonical_request = f"{method.upper()}\n{canonical_uri}\n{canonical_qs}\n{canonical_headers}\n{signed_headers}\n{payload_hash}"
    credential_scope = f"{date_stamp}/{region}/s3/aws4_request"
    string_to_sign = (
        f"AWS4-HMAC-SHA256\n{amz_date}\n{credential_scope}\n"
        f"{hashlib.sha256(canonical_request.encode('utf-8')).hexdigest()}"
    )
    signing_key = _s3_signing_key(str(cfg.get("secret_access_key") or ""), date_stamp, region)
    signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    auth_header = (
        f"AWS4-HMAC-SHA256 Credential={cfg.get('access_key_id')}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )

    out_headers: dict[str, str] = {
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
        "Authorization": auth_header,
    }
    if extra_headers:
        for k, v in extra_headers.items():
            out_headers[k] = str(v).strip()

    qs_part = f"?{canonical_qs}" if canonical_qs else ""
    url = f"{parsed.scheme}://{host}{canonical_uri}{qs_part}"
    return url, out_headers


def _s3_object_uri(object_key: str = "", *, s3_cfg: dict[str, object] | None = None) -> str:
    cfg = s3_cfg or resolve_runtime_s3_config()
    parsed = urlparse(str(cfg.get("endpoint_url") or "").rstrip("/"))
    base_path = parsed.path.rstrip("/")
    bucket_seg = quote(str(cfg.get("bucket") or ""), safe="")
    clean_key = object_key.lstrip("/")
    if clean_key:
        return f"{base_path}/{bucket_seg}/{quote(clean_key, safe='/')}"
    return f"{base_path}/{bucket_seg}"


def _s3_upload_object(
    bucket: str,
    filename: str,
    content: bytes,
    ext: str,
    *,
    s3_cfg: dict[str, object] | None = None,
) -> None:
    """Upload object to Cloudflare R2 / S3 with Edge CDN Cache-Control via pure stdlib SigV4."""
    cfg = s3_cfg or resolve_runtime_s3_config()
    mime = _EXT_MIME_TYPES.get(ext.lower(), "application/octet-stream")
    is_private = bucket in PRIVATE_BUCKETS
    cache_control = "private, no-store" if is_private else "public, max-age=31536000, immutable"
    uri = _s3_object_uri(f"{bucket}/{filename}", s3_cfg=cfg)
    url, req_headers = _s3_build_signed_headers(
        "PUT",
        uri,
        payload=content,
        extra_headers={
            "Content-Type": mime,
            "Cache-Control": cache_control,
        },
        s3_cfg=cfg,
    )
    req = urllib.request.Request(url, data=content, method="PUT", headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=20.0) as resp:
            if resp.status not in (200, 201, 204):
                raise HTTPException(status_code=502, detail="تعذر حفظ الصورة في تخزين S3/R2")
    except urllib.error.HTTPError as exc:
        err_body = exc.read()[:200]
        logger.error("S3/R2 upload failed (%s/%s): HTTP %s %s", bucket, filename, exc.code, err_body)
        raise HTTPException(status_code=502, detail="تعذر حفظ الصورة في تخزين S3/R2") from exc


def s3_head_object(bucket: str, filename: str, *, s3_cfg: dict[str, object] | None = None) -> bool:
    """Check whether an object already exists in R2/S3."""
    cfg = s3_cfg or resolve_runtime_s3_config()
    if not cfg.get("enabled"):
        return False
    clean_name = _is_safe_media_segment(bucket, filename)
    if not clean_name:
        return False
    uri = _s3_object_uri(f"{bucket}/{clean_name}", s3_cfg=cfg)
    url, req_headers = _s3_build_signed_headers("HEAD", uri, payload=b"", s3_cfg=cfg)
    req = urllib.request.Request(url, method="HEAD", headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            return resp.status in (200, 204)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return False
        logger.debug("S3/R2 HEAD failed (%s/%s): HTTP %s", bucket, clean_name, exc.code)
        return False
    except Exception:
        return False


def s3_get_object(bucket: str, filename: str, *, s3_cfg: dict[str, object] | None = None) -> dict[str, object] | None:
    """Fetch an object from Cloudflare R2 / S3 for proxied delivery or fallback."""
    cfg = s3_cfg or resolve_runtime_s3_config()
    if not cfg.get("enabled"):
        return None
    clean_name = _is_safe_media_segment(bucket, filename)
    if not clean_name:
        return None
    uri = _s3_object_uri(f"{bucket}/{clean_name}", s3_cfg=cfg)
    url, req_headers = _s3_build_signed_headers("GET", uri, payload=b"", s3_cfg=cfg)
    req = urllib.request.Request(url, method="GET", headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=15.0) as resp:
            if resp.status != 200:
                return None
            data = resp.read()
            ctype = resp.headers.get("Content-Type") or _EXT_MIME_TYPES.get(
                Path(clean_name).suffix.lower(), "application/octet-stream"
            )
            etag = (resp.headers.get("ETag") or "").strip('"') or hashlib.sha256(data).hexdigest()
            return {
                "content_type": ctype,
                "is_private": bucket in PRIVATE_BUCKETS,
                "sha256": etag,
                "data": data,
            }
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            logger.debug("S3/R2 GET failed (%s/%s): HTTP %s", bucket, clean_name, exc.code)
        return None
    except Exception:
        logger.debug("S3/R2 GET error for %s/%s", bucket, clean_name)
        return None


def s3_delete_object(bucket: str, filename: str, *, s3_cfg: dict[str, object] | None = None) -> bool:
    """Best-effort delete object from R2/S3."""
    cfg = s3_cfg or resolve_runtime_s3_config()
    if not cfg.get("enabled"):
        return False
    clean_name = _is_safe_media_segment(bucket, filename)
    if not clean_name:
        return False
    uri = _s3_object_uri(f"{bucket}/{clean_name}", s3_cfg=cfg)
    url, req_headers = _s3_build_signed_headers("DELETE", uri, payload=b"", s3_cfg=cfg)
    req = urllib.request.Request(url, method="DELETE", headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            return resp.status in (200, 202, 204)
    except Exception:
        return False


def check_r2_storage_health(*, bypass_cache: bool = True) -> dict[str, object]:
    """Verify active cloud media storage (Cloudinary 25GB Free OR Cloudflare R2/S3) live reachability."""
    cloud_cfg = resolve_runtime_cloud_storage_config(bypass_cache=bypass_cache)
    if cloud_cfg.get("enabled") and cloud_cfg.get("provider") == "cloudinary":
        return check_cloudinary_storage_health(cl_cfg=cloud_cfg)

    cfg = resolve_runtime_s3_config(bypass_cache=bypass_cache)
    enabled = bool(cfg.get("enabled"))
    info: dict[str, object] = {
        "configured": enabled,
        "provider": "r2" if enabled else "none",
        "vendor": str(cfg.get("vendor") or detect_s3_vendor(str(cfg.get("endpoint_url") or ""), "r2")) if enabled else "none",
        "source": str(cfg.get("source") or "none"),
        "backend": "s3" if enabled else settings.media_storage_backend,
        "bucket": str(cfg.get("bucket") or "") or None,
        "region": str(cfg.get("region") or "auto") if enabled else None,
        "public_cdn_configured": bool(cfg.get("public_base_url")),
        "webp_optimization": getattr(settings, "media_webp_optimize", True),
        "reachable": False,
    }
    if not enabled:
        return info
    uri = _s3_object_uri("", s3_cfg=cfg)
    url, req_headers = _s3_build_signed_headers(
        "GET",
        uri,
        payload=b"",
        query_params={"list-type": "2", "max-keys": "1"},
        s3_cfg=cfg,
    )
    req = urllib.request.Request(url, method="GET", headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            info["reachable"] = resp.status == 200
            info["status_code"] = resp.status
    except urllib.error.HTTPError as exc:
        info["status_code"] = exc.code
        info["error"] = f"HTTP {exc.code}"
    except Exception as exc:
        info["error"] = str(exc)
    return info


def create_s3_presigned_url(bucket: str, filename: str, ttl_seconds: int = 86400) -> str | None:
    cfg = resolve_runtime_s3_config()
    if not cfg.get("enabled"):
        return None
    clean_name = Path(filename).name
    parsed = urlparse(str(cfg.get("endpoint_url") or "").rstrip("/"))
    host = parsed.netloc
    base_path = parsed.path.rstrip("/")
    object_key = f"{bucket}/{clean_name}"
    canonical_uri = f"{base_path}/{quote(str(cfg.get('bucket') or ''), safe='')}/{quote(object_key, safe='/')}"
    now = datetime.now(timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")
    region = infer_s3_region(str(cfg.get("endpoint_url") or ""), str(cfg.get("region") or "auto"))
    expires = max(60, min(604800, ttl_seconds))
    credential_scope = f"{date_stamp}/{region}/s3/aws4_request"

    query_params = {
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
        "X-Amz-Credential": f"{cfg.get('access_key_id')}/{credential_scope}",
        "X-Amz-Date": amz_date,
        "X-Amz-Expires": str(expires),
        "X-Amz-SignedHeaders": "host",
    }
    canonical_qs = "&".join(f"{quote(k, safe='')}={quote(v, safe='')}" for k, v in sorted(query_params.items()))
    canonical_request = f"GET\n{canonical_uri}\n{canonical_qs}\nhost:{host}\n\nhost\nUNSIGNED-PAYLOAD"
    string_to_sign = (
        f"AWS4-HMAC-SHA256\n{amz_date}\n{credential_scope}\n"
        f"{hashlib.sha256(canonical_request.encode('utf-8')).hexdigest()}"
    )
    signing_key = _s3_signing_key(str(cfg.get("secret_access_key") or ""), date_stamp, region)
    signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{parsed.scheme}://{host}{canonical_uri}?{canonical_qs}&X-Amz-Signature={signature}"


def sign_media_url(raw_url: str | None, default_bucket: str = "payment-receipts", ttl_seconds: int = 86400) -> str | None:
    """Convert stored private references or legacy private static URLs into fresh signed URLs."""
    if not raw_url:
        return None
    clean = raw_url.strip()
    if not clean:
        return None

    # s3-private://bucket/filename (Cloudflare R2 / S3 private bucket reference)
    if clean.startswith(S3_PRIVATE_PREFIX):
        rest = clean[len(S3_PRIVATE_PREFIX) :].lstrip("/")
        parts = rest.split("/", 1)
        if len(parts) == 2 and parts[0] in PRIVATE_BUCKETS:
            signed = create_s3_presigned_url(parts[0], parts[1], ttl_seconds=ttl_seconds)
            if signed:
                return signed
            return build_signed_private_url(parts[0], parts[1], ttl_seconds=ttl_seconds)
        return None

    # sb-private://bucket/filename (Supabase private bucket reference)
    if clean.startswith(SUPABASE_PRIVATE_PREFIX):
        rest = clean[len(SUPABASE_PRIVATE_PREFIX) :].lstrip("/")
        parts = rest.split("/", 1)
        if len(parts) == 2 and parts[0] in PRIVATE_BUCKETS:
            signed = create_supabase_signed_url(parts[0], parts[1], ttl_seconds=ttl_seconds)
            if signed:
                return signed
            return build_signed_private_url(parts[0], parts[1], ttl_seconds=ttl_seconds)
        return None

    # Already an external URL
    if clean.startswith(("http://", "https://")):
        parsed = urlparse(clean)
        # Re-sign if it points to our own private media path
        if parsed.path.startswith(PRIVATE_MEDIA_URL_PREFIX):
            parts = parsed.path[len(PRIVATE_MEDIA_URL_PREFIX) :].split("/", 1)
            if len(parts) == 2 and parts[0] in PRIVATE_BUCKETS:
                return build_signed_private_url(parts[0], parts[1], ttl_seconds=ttl_seconds)
        return clean

    # private://bucket/filename
    if clean.startswith("private://"):
        rest = clean[len("private://") :].lstrip("/")
        parts = rest.split("/", 1)
        if len(parts) == 2 and parts[0] in PRIVATE_BUCKETS:
            return build_signed_private_url(parts[0], parts[1], ttl_seconds=ttl_seconds)
        return None

    # /api/media/private/bucket/filename?exp=...
    if clean.startswith(PRIVATE_MEDIA_URL_PREFIX):
        path_only = clean.split("?", 1)[0]
        parts = path_only[len(PRIVATE_MEDIA_URL_PREFIX) :].split("/", 1)
        if len(parts) == 2 and parts[0] in PRIVATE_BUCKETS:
            return build_signed_private_url(parts[0], parts[1], ttl_seconds=ttl_seconds)
        return clean

    # Legacy /static/uploads/<private-bucket>/<filename>
    for bucket in PRIVATE_BUCKETS:
        legacy_prefix = f"/static/uploads/{bucket}/"
        if clean.startswith(legacy_prefix):
            fname = clean[len(legacy_prefix) :].split("?", 1)[0]
            return build_signed_private_url(bucket, fname, ttl_seconds=ttl_seconds)
        legacy_rel = f"static/uploads/{bucket}/"
        if clean.startswith(legacy_rel):
            fname = clean[len(legacy_rel) :].split("?", 1)[0]
            return build_signed_private_url(bucket, fname, ttl_seconds=ttl_seconds)

    if clean.startswith("/static/"):
        return clean
    if clean.startswith("static/"):
        return f"/{clean}"

    # Plain filename stored for default private bucket
    if default_bucket in PRIVATE_BUCKETS and (
        resolve_private_media_path(default_bucket, clean) or load_media_from_postgres(default_bucket, clean)
    ):
        return build_signed_private_url(default_bucket, clean, ttl_seconds=ttl_seconds)
    return clean


def save_validated_image(bucket: str, content: bytes, filename: str | None) -> dict[str, str]:
    """Validate and save image to Cloudinary (25GB Free), Cloudflare R2/S3, PostgreSQL, Supabase, or local."""
    clean_bucket = bucket if bucket in ALLOWED_UPLOAD_BUCKETS else "general"
    sanitized_bytes, safe_ext = validate_and_sanitize_image(content, filename)
    out_filename = f"{uuid.uuid4().hex}{safe_ext}"

    cloud_cfg = resolve_runtime_cloud_storage_config()
    if cloud_cfg.get("enabled") and cloud_cfg.get("provider") == "cloudinary" and clean_bucket not in PRIVATE_BUCKETS:
        secure_url = _cloudinary_upload_object(clean_bucket, out_filename, sanitized_bytes, safe_ext, cl_cfg=cloud_cfg)
        return {
            "bucket": clean_bucket,
            "filename": out_filename,
            "storage_ref": secure_url,
            "url": secure_url,
            "path": f"cloudinary://shanza/{clean_bucket}/{out_filename}",
        }

    s3_cfg = resolve_runtime_s3_config()
    if s3_cfg.get("enabled"):
        _s3_upload_object(clean_bucket, out_filename, sanitized_bytes, safe_ext, s3_cfg=s3_cfg)
        if clean_bucket in PRIVATE_BUCKETS:
            storage_ref = f"{S3_PRIVATE_PREFIX}{clean_bucket}/{out_filename}"
            signed_url = create_s3_presigned_url(clean_bucket, out_filename) or build_signed_private_url(
                clean_bucket, out_filename
            )
            return {
                "bucket": clean_bucket,
                "filename": out_filename,
                "storage_ref": storage_ref,
                "url": signed_url,
                "path": storage_ref,
            }
        pub_base = str(s3_cfg.get("public_base_url") or "").rstrip("/")
        if pub_base:
            public_url = f"{pub_base}/{clean_bucket}/{out_filename}"
        else:
            public_url = f"{PUBLIC_MEDIA_URL_PREFIX}{clean_bucket}/{out_filename}"
        return {
            "bucket": clean_bucket,
            "filename": out_filename,
            "storage_ref": public_url,
            "url": public_url,
            "path": f"s3://{clean_bucket}/{out_filename}",
        }

    if settings.media_storage_backend == "postgres":
        is_private = clean_bucket in PRIVATE_BUCKETS
        save_media_to_postgres(clean_bucket, out_filename, sanitized_bytes, safe_ext, is_private=is_private)
        if is_private:
            signed_url = build_signed_private_url(clean_bucket, out_filename)
            return {
                "bucket": clean_bucket,
                "filename": out_filename,
                "storage_ref": f"private://{clean_bucket}/{out_filename}",
                "url": signed_url,
                "path": f"pg://{clean_bucket}/{out_filename}",
            }
        public_url = f"{PUBLIC_MEDIA_URL_PREFIX}{clean_bucket}/{out_filename}"
        return {
            "bucket": clean_bucket,
            "filename": out_filename,
            "storage_ref": public_url,
            "url": public_url,
            "path": f"pg://{clean_bucket}/{out_filename}",
        }

    if settings.media_storage_backend == "supabase" and settings.supabase_storage_enabled:
        _upload_to_supabase_storage(clean_bucket, out_filename, sanitized_bytes, safe_ext)
        if clean_bucket in PRIVATE_BUCKETS:
            storage_ref = f"{SUPABASE_PRIVATE_PREFIX}{clean_bucket}/{out_filename}"
            signed_url = create_supabase_signed_url(clean_bucket, out_filename) or build_signed_private_url(
                clean_bucket, out_filename
            )
            return {
                "bucket": clean_bucket,
                "filename": out_filename,
                "storage_ref": storage_ref,
                "url": signed_url,
                "path": storage_ref,
            }
        public_url = f"{settings.supabase_url.rstrip('/')}/storage/v1/object/public/{clean_bucket}/{out_filename}"
        return {
            "bucket": clean_bucket,
            "filename": out_filename,
            "storage_ref": public_url,
            "url": public_url,
            "path": public_url,
        }

    if clean_bucket in PRIVATE_BUCKETS:
        target_dir = settings.private_uploads_dir / clean_bucket
        target_dir.mkdir(parents=True, exist_ok=True)
        filepath = target_dir / out_filename
        filepath.write_bytes(sanitized_bytes)
        signed_url = build_signed_private_url(clean_bucket, out_filename)
        return {
            "bucket": clean_bucket,
            "filename": out_filename,
            "storage_ref": f"private://{clean_bucket}/{out_filename}",
            "url": signed_url,
            "path": str(filepath),
        }

    target_dir = settings.uploads_dir / clean_bucket
    target_dir.mkdir(parents=True, exist_ok=True)
    filepath = target_dir / out_filename
    filepath.write_bytes(sanitized_bytes)
    return {
        "bucket": clean_bucket,
        "filename": out_filename,
        "storage_ref": f"/static/uploads/{clean_bucket}/{out_filename}",
        "url": f"/static/uploads/{clean_bucket}/{out_filename}",
        "path": str(filepath),
    }


def extract_private_query_params(url: str) -> tuple[int, str]:
    qs = parse_qs(urlparse(url).query)
    exp = int((qs.get("exp") or ["0"])[0])
    sig = (qs.get("sig") or [""])[0]
    return exp, sig
