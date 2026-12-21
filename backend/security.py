"""Authentication, password hashing, JWT tokens, and RBAC dependencies."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import secrets
from typing import Callable

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request, status

from backend.config import ALL_PERMISSION_KEYS, RBAC_PERMISSIONS, STAFF_ROLES, default_permissions_for_role, settings
from backend.db import DatabaseError, DatabaseUnavailableError, db

SESSION_COOKIE_NAME = "shanza_session"


@dataclass
class StaffPrincipal:
    id: str
    email: str
    full_name: str
    phone: str | None
    avatar_url: str | None
    role: str
    is_blocked: bool
    sb_access_token: str | None = None
    custom_permissions: tuple[str, ...] | None = None

    @property
    def is_custom_permissions(self) -> bool:
        return self.custom_permissions is not None

    @property
    def permissions(self) -> list[str]:
        if self.custom_permissions is not None:
            return [p for p in self.custom_permissions if p in ALL_PERMISSION_KEYS]
        return default_permissions_for_role(self.role)

    def can(self, permission: str) -> bool:
        if self.custom_permissions is not None:
            return permission in self.custom_permissions
        return self.role in RBAC_PERMISSIONS.get(permission, ())


def hash_password(plain_password: str) -> str:
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str | None) -> bool:
    if not hashed_password:
        return False
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
    except Exception:
        return False


def create_access_token(principal: StaffPrincipal) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": principal.id,
        "email": principal.email,
        "role": principal.role,
        "full_name": principal.full_name,
        "scope": "staff",
        "token_type": "staff_access",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=settings.auth_token_ttl_hours)).timestamp()),
    }
    return jwt.encode(payload, settings.auth_secret, algorithm="HS256")


def decode_access_token(token: str) -> dict:
    try:
        return jwt.decode(token, settings.auth_secret, algorithms=["HS256"])
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="انتهت صلاحية الجلسة، يرجى تسجيل الدخول مجدداً",
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="رمز المصادقة غير صالح",
        ) from exc


def extract_token(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_token:
        return cookie_token.strip()
    return None


def load_staff_profile(user_id: str, sb_access_token: str | None = None) -> StaffPrincipal:
    """Fetch fresh role, custom per-page permissions, and block status from profiles so updates take effect immediately."""
    if db.mode == "postgres":
        db.ensure_staff_permissions_schema()
        row = db.query_one(
            """
            SELECT id::text, email, COALESCE(full_name, email) AS full_name, phone, avatar_url, role, is_blocked, custom_permissions
            FROM public.profiles
            WHERE id = %s
            """,
            (user_id,),
            actor_id=user_id,
        )
    else:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="قاعدة البيانات غير مهيأة في .env (DATABASE_URL)",
        )

    if not row:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="الحساب غير موجود في جدول الملفات الشخصية",
        )

    if row.get("is_blocked"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="تم تعليق هذا الحساب الإداري، يرجى مراجعة مدير النظام",
        )

    role = row.get("role") or "customer"
    if role not in STAFF_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="حسابات العملاء محظورة من الدخول إلى لوحة التحكم",
        )

    raw_custom = row.get("custom_permissions")
    parsed_custom: tuple[str, ...] | None = None
    if isinstance(raw_custom, list):
        parsed_custom = tuple(str(p).strip() for p in raw_custom if str(p).strip() in ALL_PERMISSION_KEYS)

    return StaffPrincipal(
        id=str(row["id"]),
        email=row.get("email") or "",
        full_name=row.get("full_name") or row.get("email") or "موظف",
        phone=row.get("phone"),
        avatar_url=row.get("avatar_url"),
        role=role,
        is_blocked=bool(row.get("is_blocked", False)),
        sb_access_token=sb_access_token,
        custom_permissions=parsed_custom,
    )


def get_current_staff(request: Request) -> StaffPrincipal:
    token = extract_token(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="يرجى تسجيل الدخول للوصول إلى لوحة التحكم",
        )
    claims = decode_access_token(token)
    if claims.get("scope") in ("mobile", "driver") or claims.get("token_type") in ("access", "driver_access"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="رمز التطبيق غير صالح للوصول إلى لوحة التحكم",
        )
    user_id = claims.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="بيانات الجلسة غير مكتملة",
        )
    try:
        return load_staff_profile(str(user_id), sb_access_token=claims.get("sb_token"))
    except DatabaseUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except DatabaseError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc



def require_permission(permission: str) -> Callable[[StaffPrincipal], StaffPrincipal]:
    def _dependency(staff: StaffPrincipal = Depends(get_current_staff)) -> StaffPrincipal:
        if not staff.can(permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"ليس لديك صلاحية تنفيذ هذا الإجراء ({permission})",
            )
        return staff

    return _dependency


def require_any_permission(*permissions: str) -> Callable[[StaffPrincipal], StaffPrincipal]:
    def _dependency(staff: StaffPrincipal = Depends(get_current_staff)) -> StaffPrincipal:
        if not any(staff.can(p) for p in permissions):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"ليس لديك صلاحية الوصول لهذا القسم ({', '.join(permissions)})",
            )
        return staff

    return _dependency


def require_roles(*roles: str) -> Callable[[StaffPrincipal], StaffPrincipal]:
    def _dependency(staff: StaffPrincipal = Depends(get_current_staff)) -> StaffPrincipal:
        if staff.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="صلاحيات حسابك لا تسمح بهذا الإجراء",
            )
        return staff

    return _dependency


# ==================== CUSTOMER / MOBILE JWT AUTH ====================

CUSTOMER_REFRESH_TTL_DAYS = settings.refresh_token_ttl_days


@dataclass
class CustomerPrincipal:
    id: str
    email: str
    full_name: str | None
    phone: str | None
    avatar_url: str | None
    role: str
    is_blocked: bool
    blocked_reason: str | None = None
    last_seen_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


def create_customer_access_token(
    *,
    user_id: str,
    email: str,
    role: str = "customer",
    ttl_hours: int | None = None,
) -> str:
    now = datetime.now(timezone.utc)
    hours = ttl_hours or settings.mobile_access_token_ttl_hours
    payload = {
        "sub": str(user_id),
        "email": email,
        "role": role,
        "token_type": "access",
        "scope": "mobile",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=hours)).timestamp()),
    }
    return jwt.encode(payload, settings.auth_secret, algorithm="HS256")


def generate_refresh_token() -> tuple[str, str]:
    """Return (raw_token, sha256_hex_hash)."""
    raw = secrets.token_urlsafe(48)
    hashed = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return raw, hashed


def hash_refresh_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.strip().encode("utf-8")).hexdigest()


def load_customer_profile(user_id: str) -> CustomerPrincipal:
    row = db.query_one(
        """
        SELECT id::text, email, full_name, phone, avatar_url, role,
               is_blocked, blocked_reason, last_seen_at, created_at, updated_at
        FROM public.profiles
        WHERE id = %s
        """,
        (user_id,),
        actor_id=user_id,
    )
    if not row:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="الحساب غير موجود",
        )
    if row.get("is_blocked"):
        reason = (row.get("blocked_reason") or "").strip()
        msg = f"تم حظر حسابك: {reason}" if reason else "تم حظر حسابك من قبل الإدارة"
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=msg)

    return CustomerPrincipal(
        id=str(row["id"]),
        email=row.get("email") or "",
        full_name=row.get("full_name"),
        phone=row.get("phone"),
        avatar_url=row.get("avatar_url"),
        role=row.get("role") or "customer",
        is_blocked=bool(row.get("is_blocked", False)),
        blocked_reason=row.get("blocked_reason"),
        last_seen_at=row.get("last_seen_at"),
        created_at=row.get("created_at"),
        updated_at=row.get("updated_at"),
    )


def decode_mobile_access_token(token: str) -> dict:
    claims = decode_access_token(token)
    if claims.get("scope") != "mobile" or claims.get("token_type") != "access":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="نوع رمز المصادقة غير صالح",
        )
    if not claims.get("sub"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="بيانات الجلسة غير مكتملة",
        )
    return claims


def get_current_customer(request: Request) -> CustomerPrincipal:
    token = extract_token(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="يرجى تسجيل الدخول أولاً",
        )
    claims = decode_mobile_access_token(token)
    try:
        return load_customer_profile(str(claims["sub"]))
    except DatabaseUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except DatabaseError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc



def get_optional_customer(request: Request) -> CustomerPrincipal | None:
    token = extract_token(request)
    if not token:
        return None
    claims = decode_mobile_access_token(token)
    try:
        return load_customer_profile(str(claims["sub"]))
    except DatabaseUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except DatabaseError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc


# ==================== DELIVERY CAPTAIN (DRIVER) JWT AUTH ====================


@dataclass
class DriverPrincipal:
    id: str  # profiles.id (auth.users.id)
    driver_id: str  # delivery_drivers.id
    code: str | None
    email: str
    full_name: str
    phone: str
    vehicle_type: str
    vehicle_plate: str | None
    governorate: str | None
    district: str | None
    address: str | None
    avatar_url: str | None
    availability_status: str
    commission_mode: str
    commission_value: float | None
    is_active: bool
    is_blocked: bool
    last_lat: float | None = None
    last_lng: float | None = None
    last_location_at: datetime | None = None
    notes: str | None = None
    must_change_password: bool = False


def create_driver_access_token(
    *,
    user_id: str,
    driver_id: str,
    email: str = "",
    ttl_hours: int | None = None,
) -> str:
    now = datetime.now(timezone.utc)
    hours = ttl_hours or settings.mobile_access_token_ttl_hours
    payload = {
        "sub": str(user_id),
        "driver_id": str(driver_id),
        "email": email or "",
        "role": "driver",
        "token_type": "driver_access",
        "scope": "driver",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=hours)).timestamp()),
    }
    return jwt.encode(payload, settings.auth_secret, algorithm="HS256")


def decode_driver_access_token(token: str) -> dict:
    claims = decode_access_token(token)
    if claims.get("scope") != "driver" or claims.get("token_type") != "driver_access":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="رمز مصادقة الكابتن غير صالح",
        )
    if not claims.get("sub") or not claims.get("driver_id"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="بيانات جلسة الكابتن غير مكتملة",
        )
    return claims


def load_driver_profile(user_id: str) -> DriverPrincipal:
    """Fetch fresh driver & profile status so blocks or deactivations apply immediately."""
    db.ensure_driver_app_schema()
    row = db.query_one(
        """
        SELECT
          p.id::text AS user_id,
          COALESCE(p.email, '') AS email,
          p.avatar_url,
          p.role,
          COALESCE(p.is_blocked, false) AS is_blocked,
          p.blocked_reason,
          d.id::text AS driver_id,
          d.code,
          d.full_name,
          d.phone,
          d.vehicle_type,
          d.vehicle_plate,
          d.governorate,
          d.district,
          d.address,
          d.availability_status,
          d.commission_mode,
          d.commission_value,
          COALESCE(d.is_active, false) AS is_active,
          COALESCE(d.is_blocked, false) AS driver_is_blocked,
          d.blocked_reason AS driver_blocked_reason,
          d.last_lat,
          d.last_lng,
          d.last_location_at,
          d.notes,
          COALESCE((u.raw_app_meta_data->>'must_change_password')::boolean, false) AS must_change_password
        FROM public.profiles p
        JOIN public.delivery_drivers d ON d.user_id = p.id
        LEFT JOIN auth.users u ON u.id = p.id
        WHERE p.id = %s
        LIMIT 1
        """,
        (user_id,),
        actor_id=user_id,
    )
    if not row:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="هذا الحساب غير مرتبط بسجل كابتن توصيل معتمد",
        )
    if row.get("role") != "driver":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="هذا الحساب ليس حساب كابتن توصيل",
        )
    if row.get("is_blocked") or row.get("driver_is_blocked"):
        reason = (row.get("driver_blocked_reason") or row.get("blocked_reason") or "").strip()
        msg = f"تم حظر حسابك من قِبل الإدارة: {reason}" if reason else "تم حظر حسابك من قِبل الإدارة"
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=msg)
    if not row.get("is_active"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="حساب الكابتن غير مفعّل حالياً، يرجى التواصل مع الإدارة",
        )

    return DriverPrincipal(
        id=str(row["user_id"]),
        driver_id=str(row["driver_id"]),
        code=row.get("code"),
        email=row.get("email") or "",
        full_name=row.get("full_name") or "كابتن التوصيل",
        phone=row.get("phone") or "",
        vehicle_type=row.get("vehicle_type") or "motorcycle",
        vehicle_plate=row.get("vehicle_plate"),
        governorate=row.get("governorate"),
        district=row.get("district"),
        address=row.get("address"),
        avatar_url=row.get("avatar_url"),
        availability_status=row.get("availability_status") or "offline",
        commission_mode=row.get("commission_mode") or "inherit",
        commission_value=float(row["commission_value"]) if row.get("commission_value") is not None else None,
        is_active=bool(row.get("is_active", False)),
        is_blocked=bool(row.get("is_blocked", False) or row.get("driver_is_blocked", False)),
        last_lat=float(row["last_lat"]) if row.get("last_lat") is not None else None,
        last_lng=float(row["last_lng"]) if row.get("last_lng") is not None else None,
        last_location_at=row.get("last_location_at"),
        notes=row.get("notes"),
        must_change_password=bool(row.get("must_change_password", False)),
    )


def get_current_driver(request: Request) -> DriverPrincipal:
    token = extract_token(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="يرجى تسجيل الدخول بحساب الكابتن",
        )
    claims = decode_driver_access_token(token)
    try:
        return load_driver_profile(str(claims["sub"]))
    except DatabaseUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except DatabaseError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc
