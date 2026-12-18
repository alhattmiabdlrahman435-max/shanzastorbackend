"""Authentication, profile management, and Super Admin staff RBAC router."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field

from backend.config import (
    ALL_PERMISSION_KEYS,
    PERMISSION_CATALOG,
    ROLE_LABELS,
    STAFF_ROLES,
    default_permissions_for_role,
    settings,
)
from backend.db import DatabaseError, DatabaseUnavailableError, adapt_jsonb, db
from backend.helpers import serialize_row, serialize_rows
from backend.rate_limit import rate_limit
from backend.security import (
    SESSION_COOKIE_NAME,
    StaffPrincipal,
    create_access_token,
    get_current_staff,
    hash_password,
    load_staff_profile,
    require_permission,
    verify_password,
)

router = APIRouter(prefix="/api", tags=["Auth & Staff"])


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3)
    password: str = Field(..., min_length=4)


class ProfileUpdateRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    phone: Optional[str] = None
    avatar_url: Optional[str] = None


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(..., min_length=4)
    new_password: str = Field(..., min_length=8)


class StaffCreateRequest(BaseModel):
    email: str = Field(..., min_length=3)
    password: str = Field(..., min_length=8)
    full_name: str = Field(..., min_length=2, max_length=120)
    phone: Optional[str] = None
    role: str = Field(...)
    custom_permissions: Optional[list[str]] = None


class StaffUpdateRequest(BaseModel):
    role: Optional[str] = None
    is_blocked: Optional[bool] = None
    blocked_reason: Optional[str] = None
    full_name: Optional[str] = None
    phone: Optional[str] = None
    new_password: Optional[str] = None
    custom_permissions: Optional[list[str]] = None
    reset_to_role_defaults: bool = False


def _validate_custom_permissions(raw: Optional[list[str]]) -> list[str] | None:
    if raw is None:
        return None
    cleaned: list[str] = []
    invalid: list[str] = []
    for item in raw:
        key = str(item or "").strip()
        if not key:
            continue
        if key not in ALL_PERMISSION_KEYS:
            invalid.append(key)
        elif key not in cleaned:
            cleaned.append(key)
    if invalid:
        raise HTTPException(
            status_code=400,
            detail=f"صلاحيات غير صالحة: {', '.join(invalid)}",
        )
    return cleaned


def _decorate_staff_row(row: dict | None) -> dict | None:
    if not row:
        return None
    out = serialize_row(row) or {}
    role = str(out.get("role") or "customer")
    raw_custom = out.get("custom_permissions")
    if isinstance(raw_custom, list):
        valid_custom = [str(p) for p in raw_custom if str(p) in ALL_PERMISSION_KEYS]
        out["custom_permissions"] = valid_custom
        out["effective_permissions"] = valid_custom
        out["is_custom_permissions"] = True
    else:
        out["custom_permissions"] = None
        out["effective_permissions"] = default_permissions_for_role(role)
        out["is_custom_permissions"] = False
    out["permissions_count"] = len(out["effective_permissions"])
    out["total_permissions_count"] = len(ALL_PERMISSION_KEYS)
    return out


def _role_defaults_map() -> dict[str, list[str]]:
    return {role: default_permissions_for_role(role) for role in STAFF_ROLES}


def _principal_payload(principal: StaffPrincipal) -> dict:
    return {
        "id": principal.id,
        "email": principal.email,
        "full_name": principal.full_name,
        "phone": principal.phone,
        "avatar_url": principal.avatar_url,
        "role": principal.role,
        "role_label": ROLE_LABELS.get(principal.role, {"ar": principal.role, "en": principal.role}),
        "permissions": principal.permissions,
        "is_custom_permissions": principal.is_custom_permissions,
    }


@router.post("/auth/login", dependencies=[Depends(rate_limit("staff_login", max_requests=15, window_seconds=300))])
def login(payload: LoginRequest, response: Response) -> dict:
    email = payload.email.strip().lower()
    user_id: str | None = None

    try:
        if db.mode == "postgres":
            user_row = db.query_one(
                """
                SELECT u.id::text AS id, u.email, u.encrypted_password
                FROM auth.users u
                WHERE lower(u.email) = %s
                LIMIT 1
                """,
                (email,),
            )
            if not user_row or not verify_password(payload.password, user_row.get("encrypted_password")):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="البريد الإلكتروني أو كلمة المرور غير صحيحة",
                )
            user_id = str(user_row["id"])
        else:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="لم يتم ضبط اتصال قاعدة البيانات PostgreSQL (DATABASE_URL) في ملف .env",
            )

        if not user_id:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="تعذر التحقق من المستخدم")

        principal = load_staff_profile(user_id)

        if db.mode == "postgres":
            db.execute(
                "UPDATE public.profiles SET last_seen_at = NOW() WHERE id = %s",
                (principal.id,),
                actor_id=principal.id,
            )
            db.audit(principal.id, "auth.login", "profile", principal.id, new_data={"role": principal.role})

        token = create_access_token(principal)
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            secure=settings.cookie_secure,
            max_age=settings.auth_token_ttl_hours * 3600,
        )
        return {
            "success": True,
            "token": token,
            "user": _principal_payload(principal),
        }
    except DatabaseUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except DatabaseError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc


@router.post("/auth/logout")
def logout(response: Response) -> dict:
    response.delete_cookie(SESSION_COOKIE_NAME)
    return {"success": True}


@router.get("/auth/me")
def get_me(staff: StaffPrincipal = Depends(get_current_staff)) -> dict:
    return {"success": True, "user": _principal_payload(staff)}


@router.put("/auth/me")
def update_me(
    payload: ProfileUpdateRequest,
    staff: StaffPrincipal = Depends(get_current_staff),
) -> dict:
    row = db.query_one(
        """
        UPDATE public.profiles
        SET full_name = %s, phone = %s, avatar_url = %s, updated_at = NOW()
        WHERE id = %s
        RETURNING id, email, full_name, phone, avatar_url, role
        """,
        (payload.full_name.strip(), payload.phone, payload.avatar_url, staff.id),
        actor_id=staff.id,
    )
    return {"success": True, "data": serialize_row(row)}


@router.put("/auth/me/password")
def change_own_password(
    payload: PasswordChangeRequest,
    staff: StaffPrincipal = Depends(get_current_staff),
) -> dict:
    if db.mode != "postgres":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="تغيير كلمة المرور متاح مباشرة عند الاتصال بقاعدة PostgreSQL",
        )
    row = db.query_one("SELECT encrypted_password FROM auth.users WHERE id = %s", (staff.id,))
    if not row or not verify_password(payload.current_password, row.get("encrypted_password")):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="كلمة المرور الحالية غير صحيحة")

    new_hash = hash_password(payload.new_password)
    db.execute(
        "UPDATE auth.users SET encrypted_password = %s, updated_at = NOW() WHERE id = %s",
        (new_hash, staff.id),
        actor_id=staff.id,
    )
    db.audit(staff.id, "auth.password_changed", "profile", staff.id)
    return {"success": True, "message": "تم تحديث كلمة المرور بنجاح"}


@router.get("/staff/permissions-catalog")
def get_permissions_catalog(staff: StaffPrincipal = Depends(require_permission("staff.read"))) -> dict:
    return {
        "success": True,
        "catalog": PERMISSION_CATALOG,
        "roles": ROLE_LABELS,
        "role_defaults": _role_defaults_map(),
        "total_permissions": len(ALL_PERMISSION_KEYS),
    }


@router.get("/staff")
def list_staff(staff: StaffPrincipal = Depends(require_permission("staff.read"))) -> dict:
    db.ensure_staff_permissions_schema()
    rows = db.query(
        """
        SELECT id, email, full_name, phone, avatar_url, role, is_blocked, blocked_reason,
               custom_permissions, last_seen_at, created_at
        FROM public.profiles
        WHERE role <> 'customer'
        ORDER BY
          CASE role
            WHEN 'super_admin' THEN 1
            WHEN 'store_manager' THEN 2
            WHEN 'order_operator' THEN 3
            WHEN 'warehouse_staff' THEN 4
            WHEN 'support_agent' THEN 5
            ELSE 6
          END,
          created_at ASC
        """,
        actor_id=staff.id,
    )
    return {
        "success": True,
        "data": [_decorate_staff_row(r) for r in rows],
        "roles": ROLE_LABELS,
        "permissions_catalog": PERMISSION_CATALOG,
        "role_defaults": _role_defaults_map(),
        "total_permissions": len(ALL_PERMISSION_KEYS),
    }


@router.post("/staff")
def create_staff(
    payload: StaffCreateRequest,
    staff: StaffPrincipal = Depends(require_permission("staff.manage")),
) -> dict:
    db.ensure_staff_permissions_schema()
    if payload.role not in STAFF_ROLES:
        raise HTTPException(status_code=400, detail=f"الدور غير صالح: {payload.role}")

    custom_perms = _validate_custom_permissions(payload.custom_permissions)
    # If custom_permissions matches the exact default set of the chosen role, store NULL unless explicitly customized
    if custom_perms is not None and set(custom_perms) == set(default_permissions_for_role(payload.role)):
        stored_custom = None
    else:
        stored_custom = custom_perms

    email = payload.email.strip().lower()
    if db.mode != "postgres":
        raise HTTPException(
            status_code=400,
            detail="إنشاء الموظفين يتطلب الاتصال المباشر بـ PostgreSQL أو تفعيل Edge Function admin-manage-staff",
        )

    existing = db.query_one("SELECT id FROM public.profiles WHERE lower(email) = %s", (email,))
    if existing:
        raise HTTPException(status_code=409, detail="البريد الإلكتروني مسجل مسبقاً")

    new_id = str(uuid.uuid4())
    pw_hash = hash_password(payload.password)
    app_meta = {"role": payload.role, "provider": "email", "providers": ["email"]}
    user_meta = {"full_name": payload.full_name.strip(), "phone": payload.phone}

    with db.transaction(actor_id=staff.id) as conn:
        conn.execute(
            """
            INSERT INTO auth.users (id, email, encrypted_password, raw_app_meta_data, raw_user_meta_data)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (new_id, email, pw_hash, adapt_jsonb(app_meta), adapt_jsonb(user_meta)),
        )
        conn.execute(
            """
            INSERT INTO public.profiles (id, email, full_name, phone, role, is_blocked, custom_permissions)
            VALUES (%s, %s, %s, %s, %s, false, %s)
            ON CONFLICT (id) DO UPDATE SET
              role = EXCLUDED.role,
              full_name = EXCLUDED.full_name,
              phone = EXCLUDED.phone,
              custom_permissions = EXCLUDED.custom_permissions,
              is_blocked = false
            """,
            (
                new_id,
                email,
                payload.full_name.strip(),
                payload.phone,
                payload.role,
                adapt_jsonb(stored_custom) if stored_custom is not None else None,
            ),
        )

    db.audit(
        staff.id,
        "staff.created",
        "profile",
        new_id,
        new_data={
            "email": email,
            "role": payload.role,
            "full_name": payload.full_name,
            "custom_permissions": stored_custom,
        },
    )
    created = db.query_one(
        """
        SELECT id, email, full_name, phone, role, is_blocked, custom_permissions, created_at
        FROM public.profiles WHERE id = %s
        """,
        (new_id,),
        actor_id=staff.id,
    )
    return {"success": True, "data": _decorate_staff_row(created)}


@router.put("/staff/{staff_id}")
def update_staff(
    staff_id: str,
    payload: StaffUpdateRequest,
    staff: StaffPrincipal = Depends(require_permission("staff.manage")),
) -> dict:
    db.ensure_staff_permissions_schema()
    current = db.query_one(
        """
        SELECT id::text, email, full_name, phone, role, is_blocked, blocked_reason, custom_permissions
        FROM public.profiles WHERE id = %s
        """,
        (staff_id,),
        actor_id=staff.id,
    )
    if not current:
        raise HTTPException(status_code=404, detail="الموظف غير موجود")

    if staff_id == staff.id:
        if payload.is_blocked:
            raise HTTPException(status_code=400, detail="لا يمكنك حظر حسابك الشخصي")
        if payload.role and payload.role != staff.role:
            raise HTTPException(status_code=400, detail="لا يمكنك تغيير صلاحية حسابك الشخصي")
        if payload.custom_permissions is not None and "staff.manage" not in payload.custom_permissions:
            raise HTTPException(status_code=400, detail="لا يمكنك سحب صلاحية إدارة المستخدمين من حسابك الشخصي")

    if payload.role is not None and payload.role not in (*STAFF_ROLES, "customer"):
        raise HTTPException(status_code=400, detail="الدور الوظيفي غير صالح")

    if payload.new_password is not None and payload.new_password.strip():
        if len(payload.new_password.strip()) < 8:
            raise HTTPException(status_code=400, detail="كلمة المرور الجديدة يجب أن تكون 8 أحرف على الأقل")

    new_role = payload.role if payload.role is not None else current["role"]
    new_blocked = payload.is_blocked if payload.is_blocked is not None else current["is_blocked"]
    new_reason = payload.blocked_reason if payload.blocked_reason is not None else current.get("blocked_reason")
    new_name = payload.full_name.strip() if payload.full_name else current["full_name"]
    new_phone = payload.phone if payload.phone is not None else current.get("phone")

    if new_role == "customer" or payload.reset_to_role_defaults:
        new_custom = None
    elif payload.custom_permissions is not None:
        validated = _validate_custom_permissions(payload.custom_permissions)
        if validated is not None and set(validated) == set(default_permissions_for_role(new_role)):
            new_custom = None
        else:
            new_custom = validated
    else:
        new_custom = current.get("custom_permissions")

    updated = db.query_one(
        """
        UPDATE public.profiles
        SET role = %s,
            is_blocked = %s,
            blocked_reason = %s,
            full_name = %s,
            phone = %s,
            custom_permissions = %s,
            updated_at = NOW()
        WHERE id = %s
        RETURNING id, email, full_name, phone, role, is_blocked, blocked_reason, custom_permissions, updated_at
        """,
        (
            new_role,
            new_blocked,
            new_reason,
            new_name,
            new_phone,
            adapt_jsonb(new_custom) if new_custom is not None else None,
            staff_id,
        ),
        actor_id=staff.id,
    )

    db.execute(
        """
        UPDATE auth.users
        SET raw_app_meta_data = COALESCE(raw_app_meta_data, '{}'::jsonb) || jsonb_build_object('role', %s::text)
        WHERE id = %s
        """,
        (new_role, staff_id),
        actor_id=staff.id,
    )

    password_changed = False
    if payload.new_password is not None and payload.new_password.strip():
        db.execute(
            "UPDATE auth.users SET encrypted_password = %s, updated_at = NOW() WHERE id = %s",
            (hash_password(payload.new_password.strip()), staff_id),
            actor_id=staff.id,
        )
        password_changed = True

    db.audit(
        staff.id,
        "staff.updated",
        "profile",
        staff_id,
        old_data={
            "role": current["role"],
            "is_blocked": current["is_blocked"],
            "custom_permissions": current.get("custom_permissions"),
        },
        new_data={
            "role": new_role,
            "is_blocked": new_blocked,
            "blocked_reason": new_reason,
            "custom_permissions": new_custom,
            "password_reset": password_changed,
        },
    )
    return {"success": True, "data": _decorate_staff_row(updated)}
