"""Delivery Captain (Driver) mobile app API router — isolated auth, assigned orders, state machine & cashbox."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import math
import secrets
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket, WebSocketDisconnect, status
from pydantic import BaseModel, Field

from backend.config import DRIVER_ORDER_TRANSITIONS, settings
from backend.db import adapt_jsonb, db
from backend.fcm import send_push_to_users
from backend.helpers import (
    build_pagination,
    compute_delivery_fee_split,
    load_default_delivery_split,
    serialize_row,
    serialize_rows,
)
from backend.rate_limit import rate_limit
from backend.realtime import realtime_hub
from backend.routers.drivers import (
    _compute_live_driver_cashbox,
    _create_driver_auth_account_internal,
    _effective_order_cod_sql,
    normalize_national_id,
)
from backend.routers.mobile_auth import _find_user_by_identifier, _normalize_phone, _phone_digits
from backend.routers.orders import _STATUS_LABELS_AR, _resolve_order_zone_split
from backend.security import (
    DriverPrincipal,
    create_driver_access_token,
    decode_driver_access_token,
    generate_refresh_token,
    get_current_driver,
    hash_password,
    hash_refresh_token,
    load_driver_profile,
    verify_password,
)
from backend.uploads import sign_media_url

router = APIRouter(tags=["Driver App API"])

_AVAILABILITY_STATUSES = {"available", "busy", "offline"}
_ACTIVE_STATUSES = ("pending", "confirmed", "processing", "shipped")
_FILTER_STATUSES = ("active", "all", "pending", "confirmed", "processing", "shipped", "delivered", "cancelled", "refunded")


def _driver_payload(d: DriverPrincipal) -> dict[str, Any]:
    return {
        "id": d.id,
        "driver_id": d.driver_id,
        "code": d.code,
        "email": d.email,
        "full_name": d.full_name,
        "phone": d.phone,
        "avatar_url": d.avatar_url,
        "role": "driver",
        "vehicle_type": d.vehicle_type,
        "vehicle_plate": d.vehicle_plate,
        "governorate": d.governorate,
        "district": d.district,
        "address": d.address,
        "availability_status": d.availability_status,
        "commission_mode": d.commission_mode,
        "commission_value": d.commission_value,
        "is_active": d.is_active,
        "last_lat": d.last_lat,
        "last_lng": d.last_lng,
        "last_location_at": d.last_location_at.isoformat() if d.last_location_at else None,
        "notes": d.notes,
        "must_change_password": d.must_change_password,
    }


def _issue_driver_session(d: DriverPrincipal) -> tuple[str, str]:
    access_token = create_driver_access_token(
        user_id=d.id,
        driver_id=d.driver_id,
        email=d.email,
    )
    raw_refresh, refresh_hash = generate_refresh_token()
    expires_at = datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_ttl_days)
    db.execute(
        """
        INSERT INTO public.refresh_tokens (user_id, token_hash, expires_at)
        VALUES (%s, %s, %s)
        """,
        (d.id, refresh_hash, expires_at),
        actor_id=d.id,
    )
    return access_token, raw_refresh


def _quick_stats(driver: DriverPrincipal) -> dict[str, Any]:
    db.ensure_driver_app_schema()
    order_stats = db.query_one(
        """
        SELECT
          COUNT(*) FILTER (WHERE status IN ('pending', 'confirmed', 'processing', 'shipped'))::int AS active_orders_count,
          COUNT(*) FILTER (WHERE status = 'shipped')::int AS out_for_delivery_count,
          COUNT(*) FILTER (
            WHERE status = 'delivered'
              AND (COALESCE(delivered_at, updated_at) AT TIME ZONE 'Asia/Aden')::date
                  = (NOW() AT TIME ZONE 'Asia/Aden')::date
          )::int AS today_delivered_count,
          COALESCE(
            SUM(driver_delivery_fee) FILTER (
              WHERE status = 'delivered'
                AND (COALESCE(delivered_at, updated_at) AT TIME ZONE 'Asia/Aden')::date
                    = (NOW() AT TIME ZONE 'Asia/Aden')::date
            ),
            0
          )::numeric(12,2) AS today_earnings
        FROM public.orders
        WHERE driver_id = %s
        """,
        (driver.driver_id,),
        actor_id=driver.id,
    ) or {}
    notif_row = db.query_one(
        """
        SELECT COUNT(*)::int AS unread
        FROM public.notifications
        WHERE user_id = %s AND is_read = false
        """,
        (driver.id,),
        actor_id=driver.id,
    ) or {}
    cashbox = _compute_live_driver_cashbox(driver.driver_id, actor_id=driver.id)
    return {
        "active_orders_count": int(order_stats.get("active_orders_count") or 0),
        "out_for_delivery_count": int(order_stats.get("out_for_delivery_count") or 0),
        "today_delivered_count": int(order_stats.get("today_delivered_count") or 0),
        "today_earnings": float(order_stats.get("today_earnings") or 0),
        "unread_notifications_count": int(notif_row.get("unread") or 0),
        "cashbox_remaining": cashbox["cashbox_remaining"],
        "owed_to_driver_remaining": cashbox["owed_to_driver_remaining"],
        "net_balance_to_admin": cashbox["net_balance_to_admin"],
        "accounting_status": cashbox["accounting_status"],
    }


def _hydrate_shipping_address(row: dict[str, Any]) -> dict[str, Any]:
    addr = dict(row.get("shipping_address") or {})
    if not addr.get("full_name") and row.get("customer_name"):
        addr["full_name"] = row["customer_name"]
    if not addr.get("phone") and row.get("customer_phone"):
        addr["phone"] = row["customer_phone"]
    if not addr.get("city") and row.get("addr_city"):
        addr["city"] = row["addr_city"]
    if not addr.get("state") and row.get("addr_state"):
        addr["state"] = row["addr_state"]
    if not addr.get("address_line1") and row.get("addr_line1"):
        addr["address_line1"] = row["addr_line1"]
    if not addr.get("address_line2") and row.get("addr_line2"):
        addr["address_line2"] = row["addr_line2"]
    if addr.get("latitude") is None and row.get("addr_latitude") is not None:
        addr["latitude"] = row["addr_latitude"]
    if addr.get("longitude") is None and row.get("addr_longitude") is not None:
        addr["longitude"] = row["addr_longitude"]
    return addr


def _shape_driver_order_summary(row: dict[str, Any]) -> dict[str, Any]:
    out = serialize_row(row) or {}
    addr = _hydrate_shipping_address(out)
    out["shipping_address"] = addr
    for k in ("addr_city", "addr_state", "addr_line1", "addr_line2", "addr_latitude", "addr_longitude"):
        out.pop(k, None)
    payment_method = str(out.get("payment_method") or "cash").strip().lower()
    is_cod = payment_method == "cash"
    total_val = float(out.get("total") or 0)
    cod_recorded = float(out.get("cod_amount") or 0)
    out["is_cod"] = is_cod
    out["cod_amount_due"] = round(cod_recorded if cod_recorded > 0 else total_val, 2) if is_cod else 0.0
    out["allowed_next_statuses"] = list(DRIVER_ORDER_TRANSITIONS.get(str(out.get("status") or ""), ()))
    out["customer_name"] = str(addr.get("full_name") or out.get("customer_name") or "عميل")
    out["customer_phone"] = str(addr.get("phone") or out.get("customer_phone") or "")
    out["governorate"] = str(addr.get("city") or "")
    out["district"] = str(addr.get("state") or "")
    # Never expose platform fee or internal margin breakdown in captain payload
    out.pop("platform_delivery_fee", None)
    out.pop("payment_receipt_url", None)
    return out


# ==================== SCHEMAS ====================


class DriverLoginRequest(BaseModel):
    identifier: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    password: str = Field(..., min_length=1)


class DriverRefreshRequest(BaseModel):
    refresh_token: str = Field(..., min_length=10)


class DriverLogoutRequest(BaseModel):
    refresh_token: Optional[str] = None
    fcm_token: Optional[str] = None


class DriverChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=6)


class DriverAvailabilityRequest(BaseModel):
    availability_status: str


class DriverLocationRequest(BaseModel):
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    speed_kmh: Optional[float] = Field(default=None, ge=0, le=350)
    heading: Optional[float] = Field(default=None, ge=0, le=360)
    accuracy_m: Optional[float] = Field(default=None, ge=0, le=50000)
    battery_pct: Optional[int] = Field(default=None, ge=0, le=100)
    is_mock: bool = Field(default=False)
    order_id: Optional[str] = None


class DriverFcmTokenRequest(BaseModel):
    token: str = Field(..., min_length=10, max_length=4096)
    platform: str = Field(default="android", pattern="^(android|ios|web)$")
    device_name: Optional[str] = Field(default=None, max_length=120)


class DriverFcmTokenDeleteRequest(BaseModel):
    token: str = Field(..., min_length=10, max_length=4096)


class DriverOrderStatusRequest(BaseModel):
    status: str = Field(..., min_length=2)
    note: Optional[str] = Field(default=None, max_length=400)
    collected_cash_confirmed: bool = Field(default=False)


class DriverOrderNoteRequest(BaseModel):
    note: str = Field(..., min_length=2, max_length=400)
    notify_customer: bool = Field(default=False)


# ==================== DRIVER AUTH ====================


def _find_unlinked_driver_by_phone(raw_identifier: str) -> dict[str, Any] | None:
    if "@" in raw_identifier:
        return None
    normalized = _normalize_phone(raw_identifier) or raw_identifier
    digits = _phone_digits(normalized)
    if not digits:
        return None
    digits_suffix = digits[-9:] if len(digits) >= 9 else digits
    return db.query_one(
        """
        SELECT *
        FROM public.delivery_drivers
        WHERE user_id IS NULL
          AND (
            phone = %s
            OR regexp_replace(COALESCE(phone, ''), '[^0-9]', '', 'g') = %s
            OR (%s <> '' AND length(%s) = 9 AND right(regexp_replace(COALESCE(phone, ''), '[^0-9]', '', 'g'), 9) = %s)
          )
        ORDER BY updated_at DESC
        LIMIT 1
        """,
        (normalized, digits, digits_suffix, digits_suffix, digits_suffix),
    )


@router.post(
    "/api/driver/auth/login",
    dependencies=[Depends(rate_limit("driver_login", max_requests=20, window_seconds=300))],
)
def driver_login(payload: DriverLoginRequest) -> dict[str, Any]:
    db.ensure_driver_app_schema()
    raw_identifier = (payload.identifier or payload.phone or payload.email or "").strip()
    if not raw_identifier:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="يرجى إدخال رقم الجوال أو البريد الإلكتروني",
        )

    user_row = _find_user_by_identifier(raw_identifier)
    user_id_to_load: str | None = None

    if user_row and verify_password(payload.password, user_row.get("encrypted_password")):
        user_id_to_load = str(user_row["id"])
    elif user_row:
        # Also allow Arabic-Indic digit normalization if user typed their national ID password
        norm_pw = normalize_national_id(payload.password)
        if norm_pw and norm_pw != payload.password and verify_password(norm_pw, user_row.get("encrypted_password")):
            user_id_to_load = str(user_row["id"])
    else:
        # First-time login support for existing drivers who already have a National ID recorded
        unlinked = _find_unlinked_driver_by_phone(raw_identifier)
        if unlinked:
            if unlinked.get("is_blocked"):
                reason = (unlinked.get("blocked_reason") or "").strip()
                msg = f"تم حظر حسابك من قِبل الإدارة: {reason}" if reason else "تم حظر حسابك من قِبل الإدارة"
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=msg)
            if not unlinked.get("is_active", True):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="حساب الكابتن غير مفعّل حالياً، يرجى التواصل مع الإدارة",
                )
            norm_nid = normalize_national_id(unlinked.get("national_id"))
            norm_pw = normalize_national_id(payload.password)
            if len(norm_nid) >= 4 and secrets.compare_digest(norm_pw, norm_nid):
                acc = _create_driver_auth_account_internal(
                    driver_row=unlinked,
                    phone=unlinked.get("phone"),
                    email=None,
                    password=norm_nid,
                    must_change_password=True,
                )
                user_id_to_load = str(acc["user_id"])

    if not user_id_to_load:
        # Check if phone belongs to an unlinked driver whose password failed or conflicts
        unlinked = _find_unlinked_driver_by_phone(raw_identifier)
        if unlinked and user_row:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="رقم الجوال مرتبط بحساب آخر في المتجر؛ يرجى من الإدارة تعيين بريد إلكتروني مخصص للكابتن",
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="بيانات الدخول أو كلمة المرور غير صحيحة",
        )

    driver = load_driver_profile(user_id_to_load)
    db.execute(
        "UPDATE public.profiles SET last_seen_at = NOW() WHERE id = %s",
        (driver.id,),
        actor_id=driver.id,
    )
    access_token, refresh_token = _issue_driver_session(driver)
    return {
        "success": True,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "driver": _driver_payload(driver),
        "quick_stats": _quick_stats(driver),
    }


@router.post(
    "/api/driver/auth/refresh",
    dependencies=[Depends(rate_limit("driver_refresh", max_requests=30, window_seconds=300))],
)
def driver_refresh(payload: DriverRefreshRequest) -> dict[str, Any]:
    db.ensure_driver_app_schema()
    token_hash = hash_refresh_token(payload.refresh_token)
    row = db.query_one(
        """
        SELECT id::text, user_id::text, expires_at, revoked_at
        FROM public.refresh_tokens
        WHERE token_hash = %s
        LIMIT 1
        """,
        (token_hash,),
    )
    if not row or row.get("revoked_at") is not None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="جلسة الدخول غير صالحة")
    if row["expires_at"] <= datetime.now(timezone.utc):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="انتهت صلاحية الجلسة")

    user_id = str(row["user_id"])
    driver = load_driver_profile(user_id)
    db.execute(
        "UPDATE public.refresh_tokens SET revoked_at = NOW() WHERE id = %s",
        (row["id"],),
        actor_id=user_id,
    )
    access_token, new_refresh = _issue_driver_session(driver)
    return {
        "success": True,
        "access_token": access_token,
        "refresh_token": new_refresh,
        "token_type": "bearer",
        "driver": _driver_payload(driver),
    }


@router.post("/api/driver/auth/logout")
def driver_logout(
    payload: Optional[DriverLogoutRequest] = None,
    driver: DriverPrincipal = Depends(get_current_driver),
) -> dict[str, Any]:
    if payload and payload.refresh_token:
        db.execute(
            "UPDATE public.refresh_tokens SET revoked_at = NOW() WHERE token_hash = %s AND user_id = %s",
            (hash_refresh_token(payload.refresh_token), driver.id),
            actor_id=driver.id,
        )
    if payload and payload.fcm_token:
        db.execute(
            "UPDATE public.device_tokens SET is_active = false WHERE token = %s AND user_id = %s",
            (payload.fcm_token.strip(), driver.id),
            actor_id=driver.id,
        )
    return {"success": True}


@router.get("/api/driver/auth/me")
def driver_me(driver: DriverPrincipal = Depends(get_current_driver)) -> dict[str, Any]:
    return {
        "success": True,
        "driver": _driver_payload(driver),
        "quick_stats": _quick_stats(driver),
    }


@router.put("/api/driver/auth/password")
def driver_change_password(
    payload: DriverChangePasswordRequest,
    driver: DriverPrincipal = Depends(get_current_driver),
) -> dict[str, Any]:
    row = db.query_one("SELECT encrypted_password FROM auth.users WHERE id = %s", (driver.id,))
    enc = row.get("encrypted_password") if row else None
    norm_curr = normalize_national_id(payload.current_password)
    pw_ok = bool(enc) and (
        verify_password(payload.current_password, enc)
        or (driver.must_change_password and norm_curr and verify_password(norm_curr, enc))
    )
    if not pw_ok:
        raise HTTPException(status_code=400, detail="كلمة المرور الحالية غير صحيحة")

    pw_hash = hash_password(payload.new_password)
    with db.transaction(actor_id=driver.id) as conn:
        conn.execute(
            """
            UPDATE auth.users
            SET encrypted_password = %s,
                raw_app_meta_data = COALESCE(raw_app_meta_data, '{}'::jsonb) || '{"must_change_password": false}'::jsonb,
                updated_at = NOW()
            WHERE id = %s
            """,
            (pw_hash, driver.id),
        )
        conn.execute(
            "UPDATE public.refresh_tokens SET revoked_at = NOW() WHERE user_id = %s AND revoked_at IS NULL",
            (driver.id,),
        )
    updated_driver = load_driver_profile(driver.id)
    access_token, refresh_token = _issue_driver_session(updated_driver)
    return {
        "success": True,
        "message": "تم تحديث كلمة المرور بنجاح",
        "access_token": access_token,
        "refresh_token": refresh_token,
        "driver": _driver_payload(updated_driver),
    }


# ==================== PROFILE, AVAILABILITY, LOCATION & FCM ====================


@router.put("/api/driver/profile/availability")
def update_availability(
    payload: DriverAvailabilityRequest,
    driver: DriverPrincipal = Depends(get_current_driver),
) -> dict[str, Any]:
    avail = (payload.availability_status or "").strip().lower()
    if avail not in _AVAILABILITY_STATUSES:
        raise HTTPException(
            status_code=400,
            detail="حالة التوفر غير صالحة (available أو busy أو offline)",
        )
    db.execute(
        """
        UPDATE public.delivery_drivers
        SET availability_status = %s, updated_at = NOW()
        WHERE id = %s
        """,
        (avail, driver.driver_id),
        actor_id=driver.id,
    )
    updated = load_driver_profile(driver.id)
    return {"success": True, "driver": _driver_payload(updated)}


def _haversine_meters(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6_371_000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


@router.put("/api/driver/profile/location")
def update_location(
    payload: DriverLocationRequest,
    driver: DriverPrincipal = Depends(get_current_driver),
) -> dict[str, Any]:
    db.ensure_driver_app_schema()
    speed = round(float(payload.speed_kmh), 2) if payload.speed_kmh is not None else None
    heading = round(float(payload.heading) % 360.0, 2) if payload.heading is not None else None
    accuracy = round(float(payload.accuracy_m), 2) if payload.accuracy_m is not None else None
    battery = int(payload.battery_pct) if payload.battery_pct is not None else None
    is_mock = bool(payload.is_mock)

    valid_order_id: str | None = None
    if payload.order_id and payload.order_id.strip():
        ord_row = db.query_one(
            """
            SELECT id::text FROM public.orders
            WHERE id = %s AND driver_id = %s
            LIMIT 1
            """,
            (payload.order_id.strip(), driver.driver_id),
            actor_id=driver.id,
        )
        if ord_row:
            valid_order_id = str(ord_row["id"])

    logged = False
    with db.transaction(actor_id=driver.id) as conn:
        conn.execute(
            """
            UPDATE public.delivery_drivers
            SET
              last_lat = %s,
              last_lng = %s,
              last_speed_kmh = %s,
              last_heading = %s,
              last_accuracy_m = %s,
              last_battery_pct = COALESCE(%s, last_battery_pct),
              is_mock_location = %s,
              last_location_at = NOW(),
              updated_at = NOW()
            WHERE id = %s
            """,
            (
                payload.latitude,
                payload.longitude,
                speed,
                heading,
                accuracy,
                battery,
                is_mock,
                driver.driver_id,
            ),
        )
        prev = conn.execute(
            """
            SELECT latitude, longitude, recorded_at, is_mock, order_id::text
            FROM public.driver_location_logs
            WHERE driver_id = %s
            ORDER BY recorded_at DESC
            LIMIT 1
            """,
            (driver.driver_id,),
        ).fetchone()
        should_log = True
        if prev:
            elapsed = (datetime.now(timezone.utc) - prev["recorded_at"]).total_seconds()
            dist_m = _haversine_meters(
                float(prev["latitude"]),
                float(prev["longitude"]),
                payload.latitude,
                payload.longitude,
            )
            if (
                dist_m < 12.0
                and elapsed < 25.0
                and bool(prev.get("is_mock")) == is_mock
                and (prev.get("order_id") or None) == valid_order_id
            ):
                should_log = False
        if should_log:
            conn.execute(
                """
                INSERT INTO public.driver_location_logs (
                  driver_id, order_id, latitude, longitude,
                  speed_kmh, heading, accuracy_m, battery_pct,
                  is_mock, availability_status, recorded_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                """,
                (
                    driver.driver_id,
                    valid_order_id,
                    payload.latitude,
                    payload.longitude,
                    speed,
                    heading,
                    accuracy,
                    battery,
                    is_mock,
                    driver.availability_status,
                ),
            )
            logged = True
            # Keep trail lean: prune points older than 14 days for this driver
            conn.execute(
                """
                DELETE FROM public.driver_location_logs
                WHERE driver_id = %s AND recorded_at < NOW() - INTERVAL '14 days'
                """,
                (driver.driver_id,),
            )

    return {
        "success": True,
        "latitude": payload.latitude,
        "longitude": payload.longitude,
        "speed_kmh": speed,
        "heading": heading,
        "accuracy_m": accuracy,
        "is_mock": is_mock,
        "logged": logged,
    }


@router.post("/api/driver/devices/fcm-token")
def register_driver_fcm_token(
    payload: DriverFcmTokenRequest,
    driver: DriverPrincipal = Depends(get_current_driver),
) -> dict[str, Any]:
    clean_token = payload.token.strip()
    with db.transaction(actor_id=driver.id) as conn:
        conn.execute(
            "UPDATE public.device_tokens SET is_active = false WHERE token = %s AND user_id <> %s",
            (clean_token, driver.id),
        )
        row = conn.execute(
            """
            INSERT INTO public.device_tokens (user_id, token, platform, device_name, is_active, last_seen_at)
            VALUES (%s, %s, %s, %s, true, NOW())
            ON CONFLICT (user_id, token) DO UPDATE SET
              platform = EXCLUDED.platform,
              device_name = COALESCE(EXCLUDED.device_name, public.device_tokens.device_name),
              is_active = true,
              last_seen_at = NOW(),
              updated_at = NOW()
            RETURNING id, user_id, platform, is_active
            """,
            (driver.id, clean_token, payload.platform, payload.device_name),
        ).fetchone()
    return {"success": True, "data": serialize_row(row)}


@router.delete("/api/driver/devices/fcm-token")
def unregister_driver_fcm_token(
    payload: DriverFcmTokenDeleteRequest,
    driver: DriverPrincipal = Depends(get_current_driver),
) -> dict[str, Any]:
    db.execute(
        "UPDATE public.device_tokens SET is_active = false WHERE token = %s AND user_id = %s",
        (payload.token.strip(), driver.id),
        actor_id=driver.id,
    )
    return {"success": True}


# ==================== ASSIGNED ORDERS ====================


@router.get("/api/driver/orders")
def list_driver_orders(
    status_filter: Optional[str] = Query(default="active", alias="status"),
    search: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    driver: DriverPrincipal = Depends(get_current_driver),
) -> dict[str, Any]:
    db.ensure_driver_app_schema()
    clean_status = (status_filter or "active").strip().lower()
    if clean_status not in _FILTER_STATUSES:
        raise HTTPException(status_code=400, detail="فلتر حالة الطلب غير صالح")

    conditions = ["o.driver_id = %s"]
    params: list[Any] = [driver.driver_id]

    if clean_status == "active":
        conditions.append("o.status IN ('pending', 'confirmed', 'processing', 'shipped')")
    elif clean_status != "all":
        conditions.append("o.status = %s")
        params.append(clean_status)

    if search and search.strip():
        like = f"%{search.strip()}%"
        conditions.append(
            """(
              o.order_number ILIKE %s
              OR COALESCE(o.tracking_number, '') ILIKE %s
              OR COALESCE(o.shipping_address->>'full_name', p.full_name, '') ILIKE %s
              OR COALESCE(o.shipping_address->>'phone', p.phone, '') ILIKE %s
              OR COALESCE(o.shipping_address->>'city', '') ILIKE %s
              OR COALESCE(o.shipping_address->>'state', '') ILIKE %s
            )"""
        )
        params.extend([like] * 6)

    where_sql = " AND ".join(conditions)
    total_row = db.query_one(
        f"""
        SELECT COUNT(*)::int AS total
        FROM public.orders o
        LEFT JOIN public.profiles p ON p.id = o.user_id
        WHERE {where_sql}
        """,
        tuple(params),
        actor_id=driver.id,
    )
    total = int((total_row or {}).get("total") or 0)
    offset = (page - 1) * page_size

    rows = db.query(
        f"""
        SELECT
          o.id, o.order_number, o.status, o.payment_method, o.payment_status,
          o.subtotal, o.shipping_cost, o.discount, o.total,
          o.driver_delivery_fee, o.driver_fee_percent,
          o.cod_amount, o.cod_collected, o.cod_collected_at,
          COALESCE(o.driver_settled, false) AS driver_settled,
          o.tracking_number, o.notes, o.shipping_address,
          o.delivered_at, o.created_at, o.updated_at,
          p.full_name AS customer_name, p.phone AS customer_phone,
          a.city AS addr_city, a.state AS addr_state,
          a.address_line1 AS addr_line1, a.address_line2 AS addr_line2,
          a.latitude AS addr_latitude, a.longitude AS addr_longitude,
          (SELECT COUNT(*)::int FROM public.order_items oi WHERE oi.order_id = o.id) AS items_count
        FROM public.orders o
        LEFT JOIN public.profiles p ON p.id = o.user_id
        LEFT JOIN public.addresses a ON a.id = o.address_id
        WHERE {where_sql}
        ORDER BY
          CASE o.status
            WHEN 'shipped' THEN 1
            WHEN 'processing' THEN 2
            WHEN 'confirmed' THEN 3
            WHEN 'pending' THEN 4
            WHEN 'delivered' THEN 5
            ELSE 6
          END,
          o.created_at DESC
        LIMIT %s OFFSET %s
        """,
        (*params, page_size, offset),
        actor_id=driver.id,
    )

    counts_row = db.query_one(
        """
        SELECT
          COUNT(*)::int AS all,
          COUNT(*) FILTER (WHERE status IN ('pending', 'confirmed', 'processing', 'shipped'))::int AS active,
          COUNT(*) FILTER (WHERE status = 'pending')::int AS pending,
          COUNT(*) FILTER (WHERE status = 'confirmed')::int AS confirmed,
          COUNT(*) FILTER (WHERE status = 'processing')::int AS processing,
          COUNT(*) FILTER (WHERE status = 'shipped')::int AS shipped,
          COUNT(*) FILTER (WHERE status = 'delivered')::int AS delivered,
          COUNT(*) FILTER (WHERE status = 'cancelled')::int AS cancelled,
          COUNT(*) FILTER (WHERE status = 'refunded')::int AS refunded
        FROM public.orders
        WHERE driver_id = %s
        """,
        (driver.driver_id,),
        actor_id=driver.id,
    ) or {}

    shaped = [_shape_driver_order_summary(r) for r in rows]
    resp = build_pagination(shaped, total, page, page_size)
    resp["counts"] = {k: int(counts_row.get(k) or 0) for k in _FILTER_STATUSES}
    return resp


@router.get("/api/driver/orders/{order_id}")
def get_driver_order_detail(
    order_id: str,
    driver: DriverPrincipal = Depends(get_current_driver),
) -> dict[str, Any]:
    db.ensure_suppliers_schema()
    db.ensure_driver_app_schema()
    order = db.query_one(
        """
        SELECT
          o.id, o.order_number, o.status, o.payment_method, o.payment_status,
          o.subtotal, o.shipping_cost, o.discount, o.total,
          o.driver_delivery_fee, o.driver_fee_percent,
          o.cod_amount, o.cod_collected, o.cod_collected_at,
          COALESCE(o.driver_settled, false) AS driver_settled,
          o.tracking_number, o.notes, o.admin_notes, o.shipping_address,
          o.delivered_at, o.created_at, o.updated_at,
          p.full_name AS customer_name, p.phone AS customer_phone,
          a.city AS addr_city, a.state AS addr_state,
          a.address_line1 AS addr_line1, a.address_line2 AS addr_line2,
          a.latitude AS addr_latitude, a.longitude AS addr_longitude
        FROM public.orders o
        LEFT JOIN public.profiles p ON p.id = o.user_id
        LEFT JOIN public.addresses a ON a.id = o.address_id
        WHERE o.id = %s AND o.driver_id = %s
        LIMIT 1
        """,
        (order_id, driver.driver_id),
        actor_id=driver.id,
    )
    if not order:
        raise HTTPException(status_code=404, detail="الطلب غير موجود أو غير مسند إليك")

    shaped = _shape_driver_order_summary(order)

    # Full non-sensitive product & pickup supplier details (excludes cost_price / profit margins)
    items = db.query(
        """
        SELECT
          oi.id, oi.order_id, oi.product_id, oi.variation_id,
          oi.product_name, oi.product_image, oi.price, oi.quantity, oi.selected_attributes,
          COALESCE(pv.sku, p.sku, '') AS sku,
          p.sku AS product_sku,
          pv.sku AS variation_sku,
          p.name_ar AS product_name_ar,
          p.name_en AS product_name_en,
          p.description AS product_description,
          p.description_ar AS product_description_ar,
          p.description_en AS product_description_en,
          p.thumbnail AS product_thumbnail,
          p.images AS product_images,
          p.price AS catalog_price,
          p.sale_price AS catalog_sale_price,
          p.stock AS product_stock,
          p.rating AS product_rating,
          p.reviews_count AS product_reviews_count,
          COALESCE(p.is_yemeni, false) AS is_yemeni,
          COALESCE(p.is_featured, false) AS is_featured,
          p.attributes AS product_attributes,
          pv.price AS variation_price,
          pv.sale_price AS variation_sale_price,
          pv.stock AS variation_stock,
          pv.image_url AS variation_image_url,
          pv.attributes AS variation_attributes,
          c.name AS category_name,
          c.name_ar AS category_name_ar,
          b.name AS brand_name,
          b.name_ar AS brand_name_ar,
          s.name AS supplier_name,
          s.phone AS supplier_phone,
          s.store_name AS supplier_store_name,
          s.store_address AS supplier_store_address,
          s.notes AS supplier_notes
        FROM public.order_items oi
        LEFT JOIN public.products p ON p.id = oi.product_id
        LEFT JOIN public.product_variations pv ON pv.id = oi.variation_id
        LEFT JOIN public.categories c ON c.id = p.category_id
        LEFT JOIN public.brands b ON b.id = p.brand_id
        LEFT JOIN public.suppliers s ON s.id = p.supplier_id
        WHERE oi.order_id = %s
        ORDER BY oi.created_at ASC
        """,
        (order_id,),
        actor_id=driver.id,
    )
    items_out = []
    for item in serialize_rows(items):
        raw_gallery: list[str] = []
        for candidate in (
            item.get("variation_image_url"),
            item.get("product_image"),
            item.get("product_thumbnail"),
        ):
            if isinstance(candidate, str) and candidate.strip():
                raw_gallery.append(candidate.strip())
        prod_images = item.get("product_images")
        if isinstance(prod_images, list):
            for u in prod_images:
                if isinstance(u, str) and u.strip():
                    raw_gallery.append(u.strip())
        deduped_signed: list[str] = []
        seen_raw: set[str] = set()
        for raw_url in raw_gallery:
            if raw_url in seen_raw:
                continue
            seen_raw.add(raw_url)
            deduped_signed.append(sign_media_url(raw_url, default_bucket="product-images"))
        item["product_images"] = deduped_signed
        if deduped_signed:
            item["product_image"] = deduped_signed[0]
        elif isinstance(item.get("product_image"), str) and item["product_image"].strip():
            item["product_image"] = sign_media_url(
                item["product_image"], default_bucket="product-images"
            )
        qty = int(item.get("quantity") or 1)
        unit_price = float(item.get("price") or 0)
        item["line_total"] = round(unit_price * qty, 2)
        var_stock = item.get("variation_stock")
        item["stock"] = var_stock if var_stock is not None else item.get("product_stock")
        items_out.append(item)

    history = db.query(
        """
        SELECT
          h.id, h.from_status, h.to_status, h.note, h.created_at,
          pr.full_name AS actor_name, pr.role AS actor_role
        FROM public.order_status_history h
        LEFT JOIN public.profiles pr ON pr.id = h.changed_by
        WHERE h.order_id = %s
        ORDER BY h.created_at ASC
        """,
        (order_id,),
        actor_id=driver.id,
    )

    shaped["items"] = items_out
    shaped["status_history"] = serialize_rows(history)
    return {
        "success": True,
        "data": shaped,
        "allowed_next_statuses": shaped["allowed_next_statuses"],
    }


@router.put("/api/driver/orders/{order_id}/status")
def driver_update_order_status(
    order_id: str,
    payload: DriverOrderStatusRequest,
    driver: DriverPrincipal = Depends(get_current_driver),
) -> dict[str, Any]:
    db.ensure_driver_app_schema()
    target_status = (payload.status or "").strip().lower()
    clean_note = payload.note.strip() if payload.note and payload.note.strip() else None

    customer_user_id: str | None = None
    order_number: str = ""
    from_status: str = ""
    notif_row: dict[str, Any] | None = None

    with db.transaction(actor_id=driver.id) as conn:
        order = conn.execute(
            """
            SELECT
              o.*,
              d.commission_mode AS driver_commission_mode,
              d.commission_value AS driver_commission_value
            FROM public.orders o
            LEFT JOIN public.delivery_drivers d ON d.id = o.driver_id
            WHERE o.id = %s AND o.driver_id = %s
            FOR UPDATE OF o
            """,
            (order_id, driver.driver_id),
        ).fetchone()
        if not order:
            raise HTTPException(status_code=404, detail="الطلب غير موجود أو غير مسند إليك")

        from_status = str(order["status"])
        order_number = str(order.get("order_number") or "")
        customer_user_id = str(order["user_id"]) if order.get("user_id") else None

        if from_status == target_status:
            return {
                "success": True,
                "order_id": order_id,
                "status": target_status,
                "message": "حالة الطلب مطابقة للحالة الحالية",
            }

        allowed = DRIVER_ORDER_TRANSITIONS.get(from_status, ())
        if target_status not in allowed:
            from_ar = _STATUS_LABELS_AR.get(from_status, from_status)
            to_ar = _STATUS_LABELS_AR.get(target_status, target_status)
            raise HTTPException(
                status_code=400,
                detail=f"لا يمكن تغيير حالة الطلب من «{from_ar}» إلى «{to_ar}» من تطبيق الكابتن",
            )

        is_cod = str(order.get("payment_method") or "").strip().lower() == "cash"
        if target_status == "delivered" and is_cod and not payload.collected_cash_confirmed:
            cod_due = round(float(order.get("total") or 0), 2)
            raise HTTPException(
                status_code=400,
                detail=f"يرجى تأكيد استلام مبلغ الدفع عند الاستلام ({cod_due:,.0f} ر.ي) من العميل قبل إتمام التسليم",
            )

        conn.execute(
            "UPDATE public.orders SET status = %s, updated_at = NOW() WHERE id = %s",
            (target_status, order_id),
        )

        # Deduct inventory once when entering 'processing' (matches public.update_order_status RPC)
        if target_status == "processing":
            has_deduction = conn.execute(
                "SELECT 1 FROM public.inventory_movements WHERE order_id = %s AND change_qty < 0 LIMIT 1",
                (order_id,),
            ).fetchone()
            if not has_deduction:
                items = conn.execute(
                    "SELECT product_id, variation_id, quantity FROM public.order_items WHERE order_id = %s",
                    (order_id,),
                ).fetchall()
                for oi in items:
                    if oi.get("variation_id"):
                        v_row = conn.execute(
                            """
                            UPDATE public.product_variations
                            SET stock = GREATEST(stock - %s, 0), updated_at = NOW()
                            WHERE id = %s
                            RETURNING stock
                            """,
                            (oi["quantity"], oi["variation_id"]),
                        ).fetchone()
                        new_stock = int(v_row["stock"]) if v_row else 0
                        if oi.get("product_id"):
                            conn.execute(
                                """
                                UPDATE public.products
                                SET stock = (
                                  SELECT COALESCE(SUM(stock), 0)
                                  FROM public.product_variations
                                  WHERE product_id = %s AND is_active = true
                                ), updated_at = NOW()
                                WHERE id = %s
                                """,
                                (oi["product_id"], oi["product_id"]),
                            )
                            conn.execute(
                                """
                                INSERT INTO public.inventory_movements (
                                  product_id, variation_id, order_id, change_qty, balance_after, reason, notes, created_by
                                )
                                VALUES (%s, %s, %s, %s, %s, 'order_placed', %s, %s)
                                """,
                                (
                                    oi["product_id"],
                                    oi["variation_id"],
                                    order_id,
                                    -int(oi["quantity"]),
                                    new_stock,
                                    clean_note or f"خصم المخزون عند استلام الكابتن للطلب {order_number}",
                                    driver.id,
                                ),
                            )
                    elif oi.get("product_id"):
                        p_row = conn.execute(
                            """
                            UPDATE public.products
                            SET stock = GREATEST(stock - %s, 0), updated_at = NOW()
                            WHERE id = %s
                            RETURNING stock
                            """,
                            (oi["quantity"], oi["product_id"]),
                        ).fetchone()
                        new_stock = int(p_row["stock"]) if p_row else 0
                        conn.execute(
                            """
                            INSERT INTO public.inventory_movements (
                              product_id, variation_id, order_id, change_qty, balance_after, reason, notes, created_by
                            )
                            VALUES (%s, NULL, %s, %s, %s, 'order_placed', %s, %s)
                            """,
                            (
                                oi["product_id"],
                                order_id,
                                -int(oi["quantity"]),
                                new_stock,
                                clean_note or f"خصم المخزون عند استلام الكابتن للطلب {order_number}",
                                driver.id,
                            ),
                        )

        # Lock delivery fee split & COD cashbox entry when delivered
        if target_status == "delivered":
            has_locked_split = (
                order.get("driver_fee_percent") is not None
                or float(order.get("driver_delivery_fee") or 0) > 0
                or float(order.get("platform_delivery_fee") or 0) > 0
            )
            if has_locked_split:
                driver_fee = float(order.get("driver_delivery_fee") or 0)
                platform_fee = float(order.get("platform_delivery_fee") or 0)
                driver_pct = order.get("driver_fee_percent")
            else:
                default_split = load_default_delivery_split(db, actor_id=driver.id)
                zone_mode, zone_val = _resolve_order_zone_split(order, actor_id=driver.id)
                split = compute_delivery_fee_split(
                    float(order.get("shipping_cost") or 0),
                    driver_mode=order.get("driver_commission_mode"),
                    driver_value=(
                        float(order["driver_commission_value"])
                        if order.get("driver_commission_value") is not None
                        else None
                    ),
                    zone_mode=zone_mode,
                    zone_value=zone_val,
                    default_driver_percent=default_split["driver_share_percent"],
                )
                driver_fee = split["driver_delivery_fee"]
                platform_fee = split["platform_delivery_fee"]
                driver_pct = split["driver_fee_percent"]

            cod_amt = round(float(order.get("total") or 0), 2) if is_cod else 0.0
            conn.execute(
                """
                UPDATE public.orders
                SET
                  delivered_at = COALESCE(delivered_at, NOW()),
                  driver_delivery_fee = %s,
                  platform_delivery_fee = %s,
                  driver_fee_percent = %s,
                  cod_amount = %s,
                  cod_collected = %s,
                  cod_collected_at = CASE WHEN %s THEN COALESCE(cod_collected_at, NOW()) ELSE NULL END,
                  updated_at = NOW()
                WHERE id = %s
                """,
                (driver_fee, platform_fee, driver_pct, cod_amt, is_cod, is_cod, order_id),
            )

        history_note = clean_note or f"تم التحديث بواسطة الكابتن ({driver.full_name})"
        conn.execute(
            """
            INSERT INTO public.order_status_history (order_id, from_status, to_status, note, changed_by)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (order_id, from_status, target_status, history_note, driver.id),
        )

        status_ar = _STATUS_LABELS_AR.get(target_status, target_status)
        if customer_user_id:
            push_title = f"تحديث حالة الطلب {order_number}".strip()
            push_body = f"{status_ar} — {clean_note}" if clean_note else status_ar
            notif_row = conn.execute(
                """
                INSERT INTO public.notifications (user_id, title, body, type, data)
                VALUES (%s, %s, %s, 'order', %s)
                RETURNING *
                """,
                (
                    customer_user_id,
                    push_title,
                    push_body,
                    adapt_jsonb(
                        {
                            "order_id": order_id,
                            "order_number": order_number,
                            "status": target_status,
                            "note": clean_note,
                            "driver_name": driver.full_name,
                        }
                    ),
                ),
            ).fetchone()

        conn.execute(
            """
            INSERT INTO public.admin_audit_logs (actor_id, action, entity_type, entity_id, old_data, new_data)
            VALUES (%s, 'driver.order_status_updated', 'order', %s, %s, %s)
            """,
            (
                driver.id,
                order_id,
                adapt_jsonb({"status": from_status}),
                adapt_jsonb(
                    {
                        "status": target_status,
                        "driver_id": driver.driver_id,
                        "driver_name": driver.full_name,
                        "note": clean_note,
                        "collected_cash_confirmed": payload.collected_cash_confirmed,
                    }
                ),
            ),
        )

    # Push live updates to customer after commit (best-effort)
    if customer_user_id:
        status_ar = _STATUS_LABELS_AR.get(target_status, target_status)
        push_title = f"تحديث حالة الطلب {order_number}".strip()
        push_body = f"{status_ar} — {clean_note}" if clean_note else status_ar
        try:
            realtime_hub.notify_user_sync(
                customer_user_id,
                "order_updated",
                {
                    "order_id": order_id,
                    "order_number": order_number,
                    "status": target_status,
                    "note": clean_note,
                },
            )
            realtime_hub.notify_user_sync(
                customer_user_id,
                "notification",
                serialize_row(notif_row)
                if notif_row
                else {
                    "id": f"order-{order_id}-{target_status}",
                    "user_id": customer_user_id,
                    "title": push_title,
                    "body": push_body,
                    "type": "order",
                    "data": {"order_id": order_id, "status": target_status},
                    "is_read": False,
                },
            )
            push_data = {
                "type": "order",
                "order_id": order_id,
                "status": target_status,
            }
            if notif_row and notif_row.get("id"):
                push_data["notification_id"] = str(notif_row["id"])
            send_push_to_users([customer_user_id], title=push_title, body=push_body, data=push_data)
        except Exception:
            pass

    return get_driver_order_detail(order_id, driver)


@router.post("/api/driver/orders/{order_id}/note")
def driver_add_order_note(
    order_id: str,
    payload: DriverOrderNoteRequest,
    driver: DriverPrincipal = Depends(get_current_driver),
) -> dict[str, Any]:
    clean_note = payload.note.strip()
    if len(clean_note) < 2:
        raise HTTPException(status_code=400, detail="يرجى كتابة الملاحظة")

    order = db.query_one(
        "SELECT id, order_number, status, user_id::text AS user_id FROM public.orders WHERE id = %s AND driver_id = %s",
        (order_id, driver.driver_id),
        actor_id=driver.id,
    )
    if not order:
        raise HTTPException(status_code=404, detail="الطلب غير موجود أو غير مسند إليك")

    note_text = f"[ملاحظة الكابتن] {clean_note}"
    with db.transaction(actor_id=driver.id) as conn:
        history_row = conn.execute(
            """
            INSERT INTO public.order_status_history (order_id, from_status, to_status, note, changed_by)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id, from_status, to_status, note, created_at
            """,
            (order_id, order["status"], order["status"], note_text, driver.id),
        ).fetchone()
        conn.execute(
            """
            INSERT INTO public.admin_audit_logs (actor_id, action, entity_type, entity_id, new_data)
            VALUES (%s, 'driver.order_note_added', 'order', %s, %s)
            """,
            (
                driver.id,
                order_id,
                adapt_jsonb({"driver_id": driver.driver_id, "note": clean_note, "notify_customer": payload.notify_customer}),
            ),
        )
        if payload.notify_customer and order.get("user_id"):
            conn.execute(
                """
                INSERT INTO public.notifications (user_id, title, body, type, data)
                VALUES (%s, %s, %s, 'order', %s)
                """,
                (
                    order["user_id"],
                    f"رسالة من كابتن التوصيل — {order.get('order_number') or ''}".strip(),
                    clean_note,
                    adapt_jsonb({"order_id": order_id, "status": order["status"], "note": clean_note}),
                ),
            )

    if payload.notify_customer and order.get("user_id"):
        try:
            send_push_to_users(
                [order["user_id"]],
                title=f"رسالة من كابتن التوصيل — {order.get('order_number') or ''}".strip(),
                body=clean_note,
                data={"type": "order", "order_id": order_id, "status": order["status"]},
            )
        except Exception:
            pass

    return {"success": True, "data": serialize_row(history_row)}


# ==================== DRIVER CASH BOX (READ-ONLY) ====================


@router.get("/api/driver/cashbox")
def get_driver_cashbox(driver: DriverPrincipal = Depends(get_current_driver)) -> dict[str, Any]:
    db.ensure_drivers_schema()
    cashbox = _compute_live_driver_cashbox(driver.driver_id, actor_id=driver.id)
    cod_expr = _effective_order_cod_sql("o")
    recent_orders = db.query(
        f"""
        SELECT
          o.id, o.order_number, o.payment_method, o.total, o.shipping_cost,
          o.driver_delivery_fee, o.driver_fee_percent,
          {cod_expr}::numeric(12,2) AS cod_box_amount,
          COALESCE(o.driver_settled, false) AS driver_settled,
          COALESCE(o.delivered_at, o.updated_at, o.created_at) AS delivered_at,
          COALESCE(o.shipping_address->>'full_name', p.full_name, 'عميل') AS customer_name,
          COALESCE(o.shipping_address->>'city', '') AS governorate
        FROM public.orders o
        LEFT JOIN public.profiles p ON p.id = o.user_id
        WHERE o.driver_id = %s AND o.status = 'delivered'
        ORDER BY COALESCE(o.delivered_at, o.updated_at, o.created_at) DESC
        LIMIT 30
        """,
        (driver.driver_id,),
        actor_id=driver.id,
    )
    transactions = db.query(
        """
        SELECT
          t.id, t.reference_no, t.tx_type, t.cash_from_driver, t.cash_to_driver,
          t.earnings_offset, t.payment_method, t.payment_reference, t.tx_date,
          t.notes, COALESCE(t.is_voided, false) AS is_voided, t.void_reason, t.created_at
        FROM public.driver_cashbox_transactions t
        WHERE t.driver_id = %s
        ORDER BY t.created_at DESC
        LIMIT 50
        """,
        (driver.driver_id,),
        actor_id=driver.id,
    )
    settlements = db.query(
        """
        SELECT
          ds.id, ds.reference_no, ds.settlement_date, ds.settlement_mode,
          ds.orders_count, ds.cod_orders_count, ds.driver_earnings_total,
          ds.cod_collected_total, ds.net_handover_to_admin, ds.actual_cash_received,
          ds.variance_amount, ds.notes, ds.settled_at
        FROM public.driver_settlements ds
        WHERE ds.driver_id = %s
        ORDER BY ds.settled_at DESC
        LIMIT 20
        """,
        (driver.driver_id,),
        actor_id=driver.id,
    )
    return {
        "success": True,
        "cashbox": cashbox,
        "delivered_orders": serialize_rows(recent_orders),
        "transactions": serialize_rows(transactions),
        "settlements": serialize_rows(settlements),
    }


# ==================== NOTIFICATIONS ====================


@router.get("/api/driver/notifications")
def list_driver_notifications(
    limit: int = Query(default=50, ge=1, le=100),
    driver: DriverPrincipal = Depends(get_current_driver),
) -> dict[str, Any]:
    rows = db.query(
        """
        SELECT id, title, body, type, data, is_read, created_at
        FROM public.notifications
        WHERE user_id = %s
        ORDER BY created_at DESC
        LIMIT %s
        """,
        (driver.id, limit),
        actor_id=driver.id,
    )
    unread_row = db.query_one(
        "SELECT COUNT(*)::int AS unread FROM public.notifications WHERE user_id = %s AND is_read = false",
        (driver.id,),
        actor_id=driver.id,
    )
    return {
        "success": True,
        "data": serialize_rows(rows),
        "unread_count": int((unread_row or {}).get("unread") or 0),
    }


@router.put("/api/driver/notifications/read-all")
def mark_all_driver_notifications_read(driver: DriverPrincipal = Depends(get_current_driver)) -> dict[str, Any]:
    db.execute(
        "UPDATE public.notifications SET is_read = true WHERE user_id = %s AND is_read = false",
        (driver.id,),
        actor_id=driver.id,
    )
    return {"success": True}


@router.put("/api/driver/notifications/{notif_id}/read")
def mark_driver_notification_read(
    notif_id: str,
    driver: DriverPrincipal = Depends(get_current_driver),
) -> dict[str, Any]:
    db.execute(
        "UPDATE public.notifications SET is_read = true WHERE id = %s AND user_id = %s",
        (notif_id, driver.id),
        actor_id=driver.id,
    )
    return {"success": True}


# ==================== WEBSOCKET (NON-SERVERLESS REALTIME) ====================


@router.websocket("/ws/driver/events")
async def driver_events_socket(websocket: WebSocket) -> None:
    token = ""
    auth_header = websocket.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
    if not token:
        token = websocket.query_params.get("token", "").strip()
    if not token:
        await websocket.close(code=4401)
        return

    try:
        claims = decode_driver_access_token(token)
        driver = await asyncio.to_thread(load_driver_profile, str(claims["sub"]))
    except Exception:
        await websocket.close(code=4401)
        return

    await realtime_hub.connect(driver.id, websocket)
    try:
        while True:
            text = await websocket.receive_text()
            if text == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        realtime_hub.disconnect(driver.id, websocket)
    except Exception:
        realtime_hub.disconnect(driver.id, websocket)
