"""SHANZA (TStore) Admin Dashboard FastAPI Entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager
import asyncio

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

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
