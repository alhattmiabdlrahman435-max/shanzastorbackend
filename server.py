"""SHANZA (TStore) Admin Dashboard FastAPI Entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager
import asyncio
import html
import re
import time

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import os

from backend.cache import invalidate_storefront_cache
from backend.config import settings
from backend.db import DatabaseError, DatabaseUnavailableError, db
from backend.realtime import realtime_hub
from backend.telemetry import runtime_telemetry
from backend.routers import (
    auth,
    catalog,
    customers,
    dashboard,
    driver_app,
    drivers,
    finance,
    in_app_messages,
    marketing,
    mobile_auth,
    mobile_customer,
    mobile_orders,
    mobile_realtime,
    mobile_storefront,
    notifications,
    orders,
    payments,
    reports,
    reviews,
    settings as settings_router,
    shipping,
    support,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    realtime_hub.set_loop(asyncio.get_running_loop())
    db.ensure_suppliers_schema()
    db.ensure_brand_categories_schema()
    db.ensure_payment_accounts_schema()
    db.ensure_drivers_schema()
    db.ensure_driver_app_schema()
    db.ensure_finance_schema()
    db.ensure_staff_permissions_schema()
    yield
    db.close()


app = FastAPI(
    title="SHANZA (TStore) Admin Dashboard API",
    version="3.0.0",
    lifespan=lifespan,
    docs_url=None if settings.is_production else "/docs",
    redoc_url=None if settings.is_production else "/redoc",
    openapi_url=None if settings.is_production else "/openapi.json",
)

if settings.trusted_hosts:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(settings.trusted_hosts))

# Never allow wildcard origins with credentials
_safe_origins = [o for o in settings.cors_origins if o != "*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_safe_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "X-Requested-With"],
)
app.add_middleware(GZipMiddleware, minimum_size=512)

_INVALIDATION_ROUTES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("/api/categories", ("categories", "brands", "products")),
    ("/api/brands", ("brands", "products")),
    ("/api/products", ("products", "flash_sales")),
    ("/api/variations", ("products", "flash_sales")),
    ("/api/inventory", ("products", "flash_sales")),
    ("/api/banners", ("banners",)),
    ("/api/flash-sales", ("flash_sales", "products")),
    ("/api/shipping", ("shipping_zones",)),
    ("/api/payments/accounts", ("payment_accounts",)),
    ("/api/settings", ("settings",)),
    ("/api/in-app-messages", ("in_app_messages",)),
    ("/api/orders", ("products", "flash_sales")),
    ("/api/driver/orders", ("products", "flash_sales")),
    ("/api/mobile/orders", ("products", "flash_sales")),
    ("/api/reviews", ("reviews", "products")),
    ("/api/mobile/reviews", ("reviews", "products")),
    ("/api/mobile/products/", ("reviews", "products")),
)


@app.middleware("http")
async def add_security_and_cache_middleware(request: Request, call_next):
    t0 = time.perf_counter()
    response = await call_next(request)
    latency_ms = (time.perf_counter() - t0) * 1000.0
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if settings.is_production or request.url.scheme == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")

    path = request.url.path
    method = request.method.upper()

    # Invalidate origin + Edge caches immediately on successful write operations
    if method in ("POST", "PUT", "PATCH", "DELETE") and response.status_code < 400:
        if not path.endswith("/impression") and not path.startswith("/api/in-app-messages/active"):
            for prefix, namespaces in _INVALIDATION_ROUTES:
                if path.startswith(prefix):
                    invalidate_storefront_cache(*namespaces)
                    break

    # Explicitly prevent CDN or shared proxies from caching non-public / personalized API responses
    if path.startswith("/api/") and "cache-control" not in response.headers:
        response.headers["Cache-Control"] = "private, no-store"
    elif path.startswith("/static/") and "cache-control" not in response.headers:
        response.headers["Cache-Control"] = "public, max-age=86400, s-maxage=604800"

    client_ip = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip() or (
        request.client.host if request.client else None
    )
    runtime_telemetry.record_request(
        method=method,
        path=path,
        status_code=response.status_code,
        latency_ms=latency_ms,
        cache_status=response.headers.get("x-origin-cache"),
        client_ip=client_ip,
    )

    return response


@app.exception_handler(DatabaseUnavailableError)
async def handle_db_unavailable(_: Request, exc: DatabaseUnavailableError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(DatabaseError)
async def handle_db_error(_: Request, exc: DatabaseError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


_VALIDATION_FIELD_LABELS: dict[str, str] = {
    "image_url": "صورة البانر",
    "title": "العنوان",
    "subtitle": "الوصف المختصر",
    "name": "الاسم",
    "name_ar": "الاسم بالعربية",
    "sku": "رمز المنتج (SKU)",
    "price": "السعر",
    "email": "البريد الإلكتروني",
    "password": "كلمة المرور",
    "phone": "رقم الهاتف",
    "store_name": "اسم المحل (المتجر)",
    "store_address": "عنوان المحل (المتجر)",
    "supplier_id": "المورد",
    "code": "كود الخصم",
    "governorate": "المحافظة",
    "full_name": "الاسم الكامل",
    "driver_share_percent": "نسبة الموصل من التوصيل",
    "driver_share_value": "حصة الموصل من التوصيل",
}


@app.exception_handler(RequestValidationError)
async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    messages: list[str] = []
    for err in exc.errors():
        loc = [str(part) for part in err.get("loc", ()) if part not in ("body", "query", "path")]
        field_key = loc[-1] if loc else ""
        label = _VALIDATION_FIELD_LABELS.get(field_key, field_key)
        err_type = str(err.get("type") or "")
        raw_msg = str(err.get("msg") or "قيمة غير صالحة")
        if err_type == "value_error":
            clean_msg = raw_msg.removeprefix("Value error, ").strip()
            messages.append(clean_msg)
        elif err_type == "missing":
            messages.append(f"حقل «{label}» مطلوب" if label else "يوجد حقل مطلوب غير مكتمل")
        elif err_type == "string_too_short":
            min_len = (err.get("ctx") or {}).get("min_length")
            if min_len == 1 and label:
                messages.append(f"حقل «{label}» مطلوب ولا يمكن تركه فارغاً")
            elif label and min_len:
                messages.append(f"حقل «{label}» يجب ألا يقل عن {min_len} أحرف")
            else:
                messages.append(raw_msg)
        else:
            messages.append(f"{label}: {raw_msg}" if label else raw_msg)
    summary = " | ".join(dict.fromkeys(m for m in messages if m)) or "بيانات الإدخال غير مكتملة أو غير صالحة"
    return JSONResponse(status_code=422, content={"detail": summary, "errors": messages})


app.mount("/static", StaticFiles(directory=str(settings.static_dir)), name="static")

for router in (
    auth.router,
    dashboard.router,
    catalog.router,
    orders.router,
    payments.router,
    shipping.router,
    drivers.router,
    driver_app.router,
    marketing.router,
    in_app_messages.router,
    customers.router,
    reviews.router,
    support.router,
    notifications.router,
    reports.router,
    finance.router,
    settings_router.router,
    mobile_auth.router,
    mobile_storefront.router,
    mobile_customer.router,
    mobile_orders.router,
    mobile_realtime.router,
):
    app.include_router(router)


@app.get("/", include_in_schema=False)
async def serve_dashboard() -> FileResponse:
    return FileResponse(
        str(settings.templates_dir / "index.html"),
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


def _render_legal_page(title_ar: str, body_html: str) -> HTMLResponse:
    page_html = f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{html.escape(title_ar)} — SHANZA Store</title>
  <link rel="icon" type="image/png" href="/static/logos/shanza-splash-logo.png">
  <style>
    body{{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#FAF8F3;color:#1E1915;margin:0;padding:32px 16px;line-height:1.85}}
    .card{{max-width:780px;margin:0 auto;background:#FFF;border:1px solid #EAE5DC;border-radius:20px;padding:28px;box-shadow:0 8px 28px rgba(30,25,21,.05)}}
    .brand-bar{{display:flex;align-items:center;gap:12px;margin-bottom:14px}}
    .brand-logo{{width:44px;height:44px;object-fit:contain;flex-shrink:0}}
    h1{{color:#654321;margin-top:0;font-size:24px}}
    h2{{color:#4E3219;font-size:17px;margin-top:24px}}
    .muted{{color:#77716A;font-size:14px}}
    .meta{{background:#FAF8F3;border:1px solid #EAE5DC;border-radius:12px;padding:12px 16px;margin-top:24px;font-size:14px}}
    a{{color:#654321;font-weight:600}}
  </style>
</head>
<body>
  <div class="card">
    <div class="brand-bar">
      <img src="/static/logos/shanza-splash-logo.png" alt="SHANZA" class="brand-logo">
      <p class="muted" style="margin:0;font-weight:700;color:#4E3219">متجر شانزا — SHANZA Store (Yemen)</p>
    </div>
    <h1>{html.escape(title_ar)}</h1>
    {body_html}
    <div class="meta">
      <strong>التواصل والدعم الفني / Contact &amp; Privacy Inquiries:</strong><br>
      البريد الإلكتروني: <a href="mailto:alhattmiabdlrahman435@gmail.com">alhattmiabdlrahman435@gmail.com</a><br>
      واتساب خدمة العملاء: <a href="https://wa.me/967733271647">+967733271647</a>
    </div>
  </div>
</body>
</html>"""
    return HTMLResponse(
        content=page_html,
        headers={"Cache-Control": "public, max-age=3600, s-maxage=86400"},
    )


@app.get("/privacy", include_in_schema=False)
async def privacy_policy_page() -> HTMLResponse:
    return _render_legal_page(
        "سياسة الخصوصية — Privacy Policy",
        """
        <p class="muted">آخر تحديث: 14 ديسمبر 2026 • التطبيق: متجر شانزا SHANZA (<code>com.alhattmi.tStore</code>)</p>
        <h2>١. البيانات التي نجمعها والغرض منها</h2>
        <p>يقتصر تطبيق متجر SHANZA على جمع البيانات اللازمة لتشغيل الحساب ومعالجة الطلبات وتوصيلها: الاسم الكامل، رقم الجوال، البريد الإلكتروني (اختيارياً)، عنوان التوصيل والإحداثيات الجغرافية المختارة، صور الملف الشخصي وإيصالات الحوالات البنكية التي يختار المستخدم رفعها، ورمز إشعارات الجهاز (FCM Token) ومعرّف تثبيت Firebase.</p>
        <h2>٢. استخدام أذونات الجهاز</h2>
        <ul>
          <li><strong>الموقع الجغرافي (Location — اختياري):</strong> يُستخدم فقط عند اختيارك تحديد موقع التوصيل على الخريطة بدقة، ويمكن إدخال العنوان يدوياً دون منح الصلاحية.</li>
          <li><strong>الكاميرا ومكتبة الصور (Camera &amp; Photos — اختياري):</strong> تُستخدم فقط لالتقاط أو إرفاق صورة إشعار الحوالة البنكية أو تحديث الصورة الشخصية.</li>
          <li><strong>الإشعارات (Notifications):</strong> لإرسال تحديثات حالة الطلب والعروض المعتمدة.</li>
        </ul>
        <h2>٣. الأمان ومشاركة البيانات والخدمات الخارجية</h2>
        <p>تُنقل جميع البيانات عبر اتصالات مشفرة (HTTPS/TLS)، وتُحفظ إيصالات الدفع في مسارات خاصة بتوقيع رقمي مؤقت. لا نبيع أو نؤجر بيانات العملاء لأي طرف ثالث، ولا نستخدم معرّفات التتبع الإعلاني (AD_ID / IDFA). تقتصر المشاركة على مندوب الشحن لتسليم الطلب، وخدمات Firebase للإشعارات، وخرائط ArcGIS عند استخدام محدد العنوان.</p>
        <h2>٤. خصوصية الأطفال وحذف الحساب</h2>
        <p>التطبيق غير موجه للأطفال دون سن 13 عاماً ولا يجمع بياناتهم عن قصد. تُحفظ بيانات الحساب طوال فترة نشاطه، ويمكنك تعديل بياناتك أو حذف حسابك نهائياً في أي وقت من داخل التطبيق عبر <strong>الملف الشخصي &larr; حذف الحساب</strong>، أو عبر مراسلتنا على <a href="mailto:alhattmiabdlrahman435@gmail.com">alhattmiabdlrahman435@gmail.com</a>.</p>
        <hr style="border:none;border-top:1px solid #EAE5DC;margin:24px 0">
        <div dir="ltr" style="text-align:left">
          <h2>Privacy Policy (English Summary)</h2>
          <p><strong>SHANZA Store</strong> (<code>com.alhattmi.tStore</code>) collects only essential account and order information (name, phone number, optional email, delivery address/GPS coordinates, optional user-uploaded receipt/avatar images, and FCM notification/installation tokens). We do not sell personal data or use advertising tracking IDs (AD_ID/IDFA). Data is shared only as needed with assigned couriers, Firebase for notifications, and ArcGIS for optional map address picking. SHANZA is not directed to children under 13. You can permanently delete your account inside the app (Profile &rarr; Delete Account) or contact <a href="mailto:alhattmiabdlrahman435@gmail.com">alhattmiabdlrahman435@gmail.com</a>.</p>
        </div>
        """,
    )


@app.get("/terms", include_in_schema=False)
async def terms_and_conditions_page() -> HTMLResponse:
    return _render_legal_page(
        "الشروط والأحكام — Terms & Conditions",
        """
        <p class="muted">آخر تحديث: ديسمبر 2026 • متجر شانزا (SHANZA)</p>
        <h2>١. استخدام الحساب والطلبات</h2>
        <p>يلتزم العميل بتقديم بيانات تواصل وعنوان صحيحين لتسهيل تسليم الطلبات. تخضع كافة الطلبات لتوفر المخزون واعتماد السعر النهائي وتكلفة التوصيل في الخادم وقت التأكيد.</p>
        <h2>٢. الأسعار والتحويلات المالية</h2>
        <p>الأسعار معلنة بوضوح بالريال اليمني (ر.ي). تشمل طرق الدفع الدفع عند الاستلام والحوالات عبر البنوك والمحافظ المعتمدة مع إرفاق رقم المرجع أو صورة الإشعار للمراجعة المالية.</p>
        <h2>٣. الشحن والإرجاع والاستبدال</h2>
        <p>تخضع رسوم ومدة التوصيل للمنطقة المختارة، ويحق للعميل طلب الاستبدال أو الاسترجاع وفق سياسة المتجر وبحالة المنتج وتغليفه الأصلي خلال المدة المحددة.</p>
        <hr style="border:none;border-top:1px solid #EAE5DC;margin:24px 0">
        <div dir="ltr" style="text-align:left">
          <h2>Terms &amp; Conditions (English Summary)</h2>
          <p>By using SHANZA Store, customers agree to provide accurate delivery details. Orders are confirmed against live server inventory and shipping zone rates. Cash on delivery and verified local transfers are supported. For order inquiries or returns, contact <a href="mailto:alhattmiabdlrahman435@gmail.com">alhattmiabdlrahman435@gmail.com</a>.</p>
        </div>
        """,
    )


_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


@app.get("/product/{product_id}", include_in_schema=False)
async def share_product_landing(product_id: str, request: Request) -> HTMLResponse:
    row = None
    if _UUID_RE.match(product_id) and db.mode == "postgres":
        row = db.query_one(
            """
            SELECT id::text AS id, name, name_ar, name_en, description_ar, description, price, sale_price, thumbnail, images
            FROM public.products
            WHERE id = %s AND is_active = true
            LIMIT 1
            """,
            (product_id,),
        )
    if not row:
        return HTMLResponse(
            status_code=404,
            content=_render_legal_page(
                "المنتج غير متوفر",
                "<p>عذراً، لم يتم العثور على هذا المنتج أو لم يعد متاحاً حالياً.</p>",
            ).body,
        )

    title = str(row.get("name_ar") or row.get("name") or row.get("name_en") or "منتج في متجر شانزا")
    desc = str(row.get("description_ar") or row.get("description") or "تسوق الآن عبر تطبيق SHANZA")[:180]
    effective_price = row.get("sale_price") if row.get("sale_price") is not None else row.get("price")
    price_text = f"{int(float(effective_price)):,} ر.ي" if effective_price is not None else ""
    raw_img = row.get("thumbnail") or ((row.get("images") or [None])[0] if isinstance(row.get("images"), list) else None)
    base_url = str(request.base_url).rstrip("/")
    og_image = (
        raw_img
        if isinstance(raw_img, str) and raw_img.startswith(("http://", "https://"))
        else (f"{base_url}{raw_img}" if isinstance(raw_img, str) and raw_img.startswith("/") else "")
    )
    deep_link = f"tstore://product/{html.escape(product_id)}"
    img_block = (
        f'<img src="{html.escape(og_image)}" alt="{html.escape(title)}" style="width:100%;max-height:320px;object-fit:cover;border-radius:16px;margin-bottom:16px">'
        if og_image
        else ""
    )
    og_img_meta = f'<meta property="og:image" content="{html.escape(og_image)}">' if og_image else ""
    landing_html = f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{html.escape(title)} — SHANZA</title>
  <link rel="icon" type="image/png" href="/static/logos/shanza-splash-logo.png">
  <meta property="og:title" content="{html.escape(title)}">
  <meta property="og:description" content="{html.escape(price_text + ' — ' + desc)}">
  {og_img_meta}
  <style>
    body{{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#FAF8F3;color:#1E1915;margin:0;padding:28px 16px;line-height:1.7}}
    .card{{max-width:520px;margin:0 auto;background:#FFF;border:1px solid #EAE5DC;border-radius:24px;padding:24px;box-shadow:0 12px 32px rgba(30,25,21,.08);text-align:center}}
    h1{{font-size:22px;color:#1E1915;margin:8px 0}}
    .price{{font-size:20px;font-weight:800;color:#654321;margin:8px 0 14px}}
    .desc{{font-size:14px;color:#5A534C;margin-bottom:22px}}
    .btn{{display:inline-block;background:#654321;color:#FFF;text-decoration:none;padding:14px 28px;border-radius:999px;font-weight:700}}
  </style>
</head>
<body>
  <div class="card">
    <div style="display:flex;align-items:center;justify-content:center;gap:10px;margin-bottom:14px">
      <img src="/static/logos/shanza-splash-logo.png" alt="SHANZA" style="width:36px;height:36px;object-fit:contain">
      <span style="font-weight:800;font-size:15px;color:#4E3219;letter-spacing:.5px">SHANZA</span>
    </div>
    {img_block}
    <h1>{html.escape(title)}</h1>
    <div class="price">{html.escape(price_text)}</div>
    <p class="desc">{html.escape(desc)}</p>
    <a class="btn" href="{deep_link}">فتح المنتج في تطبيق SHANZA</a>
  </div>
</body>
</html>"""
    return HTMLResponse(content=landing_html, headers={"Cache-Control": "public, max-age=120"})


@app.get("/order/{order_id}", include_in_schema=False)
async def share_order_landing(order_id: str) -> HTMLResponse:
    deep_link = f"tstore://order/{html.escape(order_id)}"
    return _render_legal_page(
        "متابعة الطلب في تطبيق SHANZA",
        f'<p>لعرض تفاصيل وحالة طلبك، اضغط الزر التالي لفتح تطبيق SHANZA:</p>'
        f'<p><a href="{deep_link}" style="display:inline-block;background:#654321;color:#fff;padding:12px 24px;border-radius:999px;text-decoration:none">فتح الطلب في التطبيق</a></p>',
    )


_DEFAULT_ANDROID_SHA256 = (
    "B9:C9:90:72:42:E6:48:82:74:C7:67:FE:34:83:FB:D3:D9:E3:21:8E:11:E9:49:B1:7A:01:F3:8B:64:9E:9D:C3"
)


@app.get("/.well-known/assetlinks.json", include_in_schema=False)
async def android_asset_links() -> JSONResponse:
    sha256_csv = os.getenv("ANDROID_APP_SHA256_FINGERPRINTS", "").strip()
    fingerprints = [fp.strip() for fp in sha256_csv.split(",") if fp.strip()] or [_DEFAULT_ANDROID_SHA256]
    payload = [
        {
            "relation": ["delegate_permission/common.handle_all_urls"],
            "target": {
                "namespace": "android_app",
                "package_name": os.getenv("ANDROID_PACKAGE_NAME", "com.alhattmi.tStore").strip(),
                "sha256_cert_fingerprints": fingerprints,
            },
        }
    ]
    return JSONResponse(content=payload, headers={"Cache-Control": "public, max-age=3600"})


@app.get("/.well-known/apple-app-site-association", include_in_schema=False)
async def apple_app_site_association() -> JSONResponse:
    team_id = os.getenv("APPLE_TEAM_ID", "TEAM_ID").strip()
    bundle_id = os.getenv("IOS_BUNDLE_ID", "com.alhattmi.tStore").strip()
    payload = {
        "applinks": {
            "apps": [],
            "details": [
                {
                    "appID": f"{team_id}.{bundle_id}",
                    "paths": ["/product/*", "/order/*"],
                }
            ],
        }
    }
    return JSONResponse(content=payload, headers={"Cache-Control": "public, max-age=3600"})
