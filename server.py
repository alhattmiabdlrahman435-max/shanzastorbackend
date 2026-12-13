"""SHANZA (TStore) Admin Dashboard FastAPI Entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager
import asyncio

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import os

from backend.config import settings
from backend.db import DatabaseError, DatabaseUnavailableError, db
from backend.realtime import realtime_hub
from backend.routers import (
    auth,
    catalog,
    customers,
    dashboard,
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
    reviews,
    settings as settings_router,
    shipping,
    support,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    realtime_hub.set_loop(asyncio.get_running_loop())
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


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if settings.is_production or request.url.scheme == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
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
    "code": "كود الخصم",
    "governorate": "المحافظة",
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
    marketing.router,
    in_app_messages.router,
    customers.router,
    reviews.router,
    support.router,
    notifications.router,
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
    return FileResponse(str(settings.templates_dir / "index.html"))


def _render_legal_page(title_ar: str, body_html: str) -> HTMLResponse:
    html = f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{title_ar} — SHANZA Store</title>
  <style>
    body{{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#FAF8F3;color:#1E1915;margin:0;padding:32px 16px;line-height:1.8}}
    .card{{max-width:760px;margin:0 auto;background:#FFF;border:1px solid #EAE5DC;border-radius:20px;padding:28px;box-shadow:0 8px 28px rgba(30,25,21,.05)}}
    h1{{color:#654321;margin-top:0;font-size:24px}}
    h2{{color:#4E3219;font-size:17px;margin-top:24px}}
    .muted{{color:#77716A;font-size:14px}}
  </style>
</head>
<body>
  <div class="card">
    <p class="muted">متجر شانزا — SHANZA Store</p>
    <h1>{title_ar}</h1>
    {body_html}
  </div>
</body>
</html>"""
    return HTMLResponse(
        content=html,
        headers={"Cache-Control": "public, max-age=3600, s-maxage=86400"},
    )


@app.get("/privacy", include_in_schema=False)
async def privacy_policy_page() -> HTMLResponse:
    return _render_legal_page(
        "سياسة الخصوصية",
        """
        <h2>١. جمع واستخدام البيانات الضرورية</h2>
        <p>يقتصر تطبيق متجر SHANZA على جمع البيانات اللازمة لتنفيذ وتوصيل طلباتك (الاسم، رقم الهاتف، العنوان أو الإحداثيات المختارة عند الطلب).</p>
        <h2>٢. حماية البيانات والمدفوعات</h2>
        <p>تُحفظ البيانات عبر اتصالات مشفرة HTTPS، كما تُحفظ صور إيصالات الحوالات في مسارات خاصة محمية بصلاحيات وتوقيع رقمي مؤقت.</p>
        <h2>٣. عدم مشاركة البيانات</h2>
        <p>لا نبيع أو نؤجر بيانات العملاء لأي طرف ثالث، وتقتصر المشاركة على منسق الشحن لتسليم الطلب فقط.</p>
        <h2>٤. حذف الحساب</h2>
        <p>يمكن للعميل تعديل بياناته أو حذف حسابه نهائياً مباشرة من داخل صفحة الملف الشخصي في التطبيق.</p>
        """,
    )


@app.get("/terms", include_in_schema=False)
async def terms_and_conditions_page() -> HTMLResponse:
    return _render_legal_page(
        "الشروط والأحكام",
        """
        <h2>١. الطلبات والأسعار</h2>
        <p>جميع الأسعار بالريال اليمني (ر.ي)، ويتم اعتماد السعر النهائي وتكلفة التوصيل وحالة المخزون وقت تأكيد الطلب في الخادم.</p>
        <h2>٢. التحويلات المالية والدفع</h2>
        <p>طلبات المحافظ والتحويلات البنكية في اليمن تُراجع عبر فريق المالية بعد إرفاق رقم المرجع أو صورة الإشعار.</p>
        <h2>٣. التوصيل والاسترجاع</h2>
        <p>تخضع سياسة التوصيل والاستبدال أو الاسترجاع للإعدادات المعتمدة في المتجر والموضحة داخل التطبيق.</p>
        """,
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
