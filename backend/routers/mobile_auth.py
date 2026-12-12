"""Mobile customer authentication, registration, token refresh, and account management."""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from backend.config import settings
from backend.db import adapt_jsonb, db
from backend.helpers import serialize_row
from backend.otp_delivery import build_manual_support_response, dispatch_password_reset_otp
from backend.rate_limit import rate_limit
from backend.security import (
    CustomerPrincipal,
    create_customer_access_token,
    generate_refresh_token,
    get_current_customer,
    hash_password,
    hash_refresh_token,
    load_customer_profile,
    verify_password,
)

router = APIRouter(prefix="/api/mobile/auth", tags=["Mobile Auth"])

_ARABIC_INDIC = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
logger = logging.getLogger("shanza.mobile_auth")


def _normalize_phone(raw: str | None) -> str | None:
    if not raw or not raw.strip():
        return None
    translated = raw.strip().translate(_ARABIC_INDIC)
    cleaned = re.sub(r"[\s\-()]", "", translated)
    return cleaned or None


def _phone_digits(phone: str) -> str:
    return re.sub(r"[^0-9]", "", phone)


def _user_payload(p: CustomerPrincipal) -> dict[str, Any]:
    return {
        "id": p.id,
        "email": p.email,
        "full_name": p.full_name,
        "phone": p.phone,
        "avatar_url": p.avatar_url,
        "role": p.role,
        "is_blocked": p.is_blocked,
        "blocked_reason": p.blocked_reason,
        "last_seen_at": p.last_seen_at.isoformat() if p.last_seen_at else None,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
    }


def _issue_session(user_id: str, email: str, role: str) -> tuple[str, str]:
    access_token = create_customer_access_token(user_id=user_id, email=email, role=role)
    raw_refresh, refresh_hash = generate_refresh_token()
    expires_at = datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_ttl_days)
    db.execute(
        """
        INSERT INTO public.refresh_tokens (user_id, token_hash, expires_at)
        VALUES (%s, %s, %s)
        """,
        (user_id, refresh_hash, expires_at),
        actor_id=user_id,
    )
    return access_token, raw_refresh


def _hash_reset_code(user_id: str, code: str) -> str:
    payload = f"{user_id}:{code.strip()}:{settings.auth_secret}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _find_user_by_identifier(raw_identifier: str) -> dict[str, Any] | None:
    ident = raw_identifier.strip()
    if not ident:
        return None
    if "@" in ident:
        return db.query_one(
            """
            SELECT u.id::text AS id,
                   u.email,
                   u.encrypted_password,
                   COALESCE(NULLIF(p.phone, ''), u.phone) AS phone,
                   COALESCE(p.full_name, '') AS full_name
            FROM auth.users u
            LEFT JOIN public.profiles p ON p.id = u.id
            WHERE lower(u.email) = %s
            LIMIT 1
            """,
            (ident.lower(),),
        )
    normalized = _normalize_phone(ident) or ident
    digits = _phone_digits(normalized)
    digits_suffix = digits[-9:] if len(digits) >= 9 else digits
    return db.query_one(
        """
        SELECT u.id::text AS id,
               u.email,
               u.encrypted_password,
               COALESCE(NULLIF(p.phone, ''), u.phone) AS phone,
               COALESCE(p.full_name, '') AS full_name
        FROM auth.users u
        LEFT JOIN public.profiles p ON p.id = u.id
        WHERE u.phone = %s
           OR p.phone = %s
           OR regexp_replace(COALESCE(u.phone, ''), '[^0-9]', '', 'g') = %s
           OR regexp_replace(COALESCE(p.phone, ''), '[^0-9]', '', 'g') = %s
           OR (%s <> '' AND length(%s) = 9 AND right(regexp_replace(COALESCE(p.phone, u.phone, ''), '[^0-9]', '', 'g'), 9) = %s)
        ORDER BY
          CASE
            WHEN p.phone = %s OR u.phone = %s THEN 1
            WHEN regexp_replace(COALESCE(p.phone, u.phone, ''), '[^0-9]', '', 'g') = %s THEN 2
            ELSE 3
          END,
          u.created_at ASC
        LIMIT 1
        """,
        (
            normalized,
            normalized,
            digits,
            digits,
            digits_suffix,
            digits_suffix,
            digits_suffix,
            normalized,
            normalized,
            digits,
        ),
    )


def create_password_reset_code(user_id: str, *, issued_by: str | None = None, ttl_minutes: int = 15) -> tuple[str, datetime]:
    """Generate and persist a hashed 6-digit password reset code."""
    code = f"{secrets.randbelow(900000) + 100000}"
    code_hash = _hash_reset_code(user_id, code)
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=ttl_minutes)
    with db.transaction(actor_id=issued_by or user_id) as conn:
        conn.execute(
            """
            UPDATE public.password_reset_tokens
            SET used_at = NOW()
            WHERE user_id = %s AND used_at IS NULL
            """,
            (user_id,),
        )
        conn.execute(
            """
            INSERT INTO public.password_reset_tokens (user_id, code_hash, expires_at, issued_by)
            VALUES (%s, %s, %s, %s)
            """,
            (user_id, code_hash, expires_at, issued_by),
        )
    return code, expires_at


class MobileRegisterRequest(BaseModel):
    email: Optional[str] = None
    phone: Optional[str] = None
    password: str = Field(..., min_length=6)
    full_name: str = Field(..., min_length=2, max_length=120)
    address: Optional[str] = None
    city: Optional[str] = None


class MobileLoginRequest(BaseModel):
    identifier: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    password: str = Field(..., min_length=1)


class MobileRefreshRequest(BaseModel):
    refresh_token: str = Field(..., min_length=10)


class MobileLogoutRequest(BaseModel):
    refresh_token: Optional[str] = None
    fcm_token: Optional[str] = None


class MobileChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=6)


class MobileForgotPasswordRequest(BaseModel):
    identifier: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    channel: Optional[str] = "auto"


class MobileResetPasswordRequest(BaseModel):
    identifier: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    code: str = Field(..., min_length=6, max_length=12)
    new_password: str = Field(..., min_length=6)


@router.post("/register", dependencies=[Depends(rate_limit("mobile_register", max_requests=10, window_seconds=300))])
def register_customer(payload: MobileRegisterRequest) -> dict[str, Any]:
    clean_email = payload.email.strip().lower() if payload.email and payload.email.strip() else None
    clean_phone = _normalize_phone(payload.phone)
    full_name = payload.full_name.strip()

    if not clean_email and not clean_phone:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="يرجى إدخال البريد الإلكتروني أو رقم الجوال",
        )

    if clean_email:
        existing_email = db.query_one(
            "SELECT id FROM auth.users WHERE lower(email) = %s LIMIT 1",
            (clean_email,),
        )
        if existing_email:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="البريد الإلكتروني مسجل مسبقاً")

    if clean_phone:
        digits = _phone_digits(clean_phone)
        existing_phone = db.query_one(
            """
            SELECT id FROM public.profiles
            WHERE phone = %s OR regexp_replace(COALESCE(phone, ''), '[^0-9]', '', 'g') = %s
            LIMIT 1
            """,
            (clean_phone, digits),
        )
        if existing_phone:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="رقم الجوال مسجل مسبقاً")

    user_id = str(uuid.uuid4())
    pw_hash = hash_password(payload.password)
    app_meta = {"role": "customer", "provider": "email" if clean_email else "phone", "providers": ["email" if clean_email else "phone"]}
    user_meta = {"full_name": full_name, "phone": clean_phone}

    with db.transaction(actor_id=user_id) as conn:
        conn.execute(
            """
            INSERT INTO auth.users (id, email, phone, encrypted_password, raw_app_meta_data, raw_user_meta_data)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (user_id, clean_email, clean_phone, pw_hash, adapt_jsonb(app_meta), adapt_jsonb(user_meta)),
        )
        conn.execute(
            """
            INSERT INTO public.profiles (id, email, full_name, phone, role, last_seen_at)
            VALUES (%s, %s, %s, %s, 'customer', NOW())
            ON CONFLICT (id) DO UPDATE SET
              email = COALESCE(EXCLUDED.email, public.profiles.email),
              full_name = COALESCE(EXCLUDED.full_name, public.profiles.full_name),
              phone = COALESCE(EXCLUDED.phone, public.profiles.phone),
              last_seen_at = NOW(),
              updated_at = NOW()
            """,
            (user_id, clean_email, full_name, clean_phone),
        )
        if payload.address and payload.address.strip():
            conn.execute(
                """
                INSERT INTO public.addresses (
                  user_id, full_name, phone, address_line1, city, country, is_default
                )
                VALUES (%s, %s, %s, %s, %s, 'اليمن', true)
                """,
                (
                    user_id,
                    full_name,
                    clean_phone or "",
                    payload.address.strip(),
                    (payload.city or "صنعاء").strip(),
                ),
            )

    principal = load_customer_profile(user_id)
    access_token, refresh_token = _issue_session(principal.id, principal.email, principal.role)
    return {
        "success": True,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "user": _user_payload(principal),
    }


@router.post("/login", dependencies=[Depends(rate_limit("mobile_login", max_requests=20, window_seconds=300))])
def login_customer(payload: MobileLoginRequest) -> dict[str, Any]:
    raw_identifier = (payload.identifier or payload.email or payload.phone or "").strip()
    if not raw_identifier:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="يرجى إدخال البريد الإلكتروني أو رقم الجوال",
        )

    user_row = _find_user_by_identifier(raw_identifier)

    if not user_row or not verify_password(payload.password, user_row.get("encrypted_password")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="البريد الإلكتروني/رقم الجوال أو كلمة المرور غير صحيحة",
        )

    principal = load_customer_profile(str(user_row["id"]))
    db.execute(
        "UPDATE public.profiles SET last_seen_at = NOW() WHERE id = %s",
        (principal.id,),
        actor_id=principal.id,
    )
    access_token, refresh_token = _issue_session(principal.id, principal.email, principal.role)
    return {
        "success": True,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "user": _user_payload(principal),
    }


@router.post("/refresh", dependencies=[Depends(rate_limit("mobile_refresh", max_requests=30, window_seconds=300))])
def refresh_customer_token(payload: MobileRefreshRequest) -> dict[str, Any]:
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
    expires_at = row["expires_at"]
    if expires_at <= datetime.now(timezone.utc):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="انتهت صلاحية الجلسة")

    user_id = str(row["user_id"])
    principal = load_customer_profile(user_id)
    db.execute(
        "UPDATE public.refresh_tokens SET revoked_at = NOW() WHERE id = %s",
        (row["id"],),
        actor_id=user_id,
    )
    access_token, new_refresh = _issue_session(principal.id, principal.email, principal.role)
    return {
        "success": True,
        "access_token": access_token,
        "refresh_token": new_refresh,
        "token_type": "bearer",
        "user": _user_payload(principal),
    }


@router.post("/logout")
def logout_customer(
    payload: Optional[MobileLogoutRequest] = None,
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    if payload and payload.refresh_token:
        db.execute(
            "UPDATE public.refresh_tokens SET revoked_at = NOW() WHERE token_hash = %s AND user_id = %s",
            (hash_refresh_token(payload.refresh_token), customer.id),
            actor_id=customer.id,
        )
    if payload and payload.fcm_token:
        db.execute(
            "UPDATE public.device_tokens SET is_active = false WHERE token = %s AND user_id = %s",
            (payload.fcm_token.strip(), customer.id),
            actor_id=customer.id,
        )
    return {"success": True}


@router.get("/me")
def get_me(customer: CustomerPrincipal = Depends(get_current_customer)) -> dict[str, Any]:
    return {"success": True, "user": _user_payload(customer)}


@router.put("/password")
def change_password(
    payload: MobileChangePasswordRequest,
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    row = db.query_one("SELECT encrypted_password FROM auth.users WHERE id = %s", (customer.id,))
    if not row or not verify_password(payload.current_password, row.get("encrypted_password")):
        raise HTTPException(status_code=400, detail="كلمة المرور الحالية غير صحيحة")

    pw_hash = hash_password(payload.new_password)
    with db.transaction(actor_id=customer.id) as conn:
        conn.execute(
            "UPDATE auth.users SET encrypted_password = %s, updated_at = NOW() WHERE id = %s",
            (pw_hash, customer.id),
        )
        conn.execute(
            "UPDATE public.refresh_tokens SET revoked_at = NOW() WHERE user_id = %s AND revoked_at IS NULL",
            (customer.id,),
        )
    return {"success": True, "message": "تم تحديث كلمة المرور بنجاح"}


@router.post(
    "/forgot-password",
    dependencies=[Depends(rate_limit("mobile_forgot_password", max_requests=8, window_seconds=300))],
)
def forgot_password(payload: MobileForgotPasswordRequest) -> dict[str, Any]:
    raw_identifier = (payload.identifier or payload.phone or payload.email or "").strip()
    if not raw_identifier:
        raise HTTPException(status_code=400, detail="يرجى إدخال رقم الجوال أو البريد الإلكتروني")

    delivery = build_manual_support_response(identifier=raw_identifier)
    user_row = _find_user_by_identifier(raw_identifier)
    if user_row:
        try:
            code, _ = create_password_reset_code(str(user_row["id"]), ttl_minutes=15)
            preferred = str(payload.channel or "auto").strip().lower()
            if preferred not in ("auto", "whatsapp", "email"):
                preferred = "auto"
            delivery = dispatch_password_reset_otp(
                identifier=raw_identifier,
                user_id=str(user_row["id"]),
                email=user_row.get("email"),
                phone=user_row.get("phone"),
                full_name=str(user_row.get("full_name") or ""),
                code=code,
                ttl_minutes=15,
                preferred_channel=preferred,
            )
        except Exception as exc:
            logger.warning("Password reset OTP flow failed cleanly without leaking account state: %s", exc)

    # Return generic/channel-safe response so account existence is never leaked
    return {
        "success": True,
        "delivery_channel": delivery["channel"],
        "masked_target": delivery["masked_target"],
        "cooldown_seconds": 60,
        "support_whatsapp": delivery["support_whatsapp"],
        "message": delivery["message"],
    }


@router.post(
    "/reset-password",
    dependencies=[Depends(rate_limit("mobile_reset_password", max_requests=10, window_seconds=300))],
)
def reset_password_with_code(payload: MobileResetPasswordRequest) -> dict[str, Any]:
    raw_identifier = (payload.identifier or payload.phone or payload.email or "").strip()
    if not raw_identifier:
        raise HTTPException(status_code=400, detail="يرجى إدخال رقم الجوال أو البريد الإلكتروني")

    user_row = _find_user_by_identifier(raw_identifier)
    if not user_row:
        raise HTTPException(status_code=400, detail="رمز التحقق غير صالح أو منتهي الصلاحية")

    user_id = str(user_row["id"])
    token_row = db.query_one(
        """
        SELECT id::text, code_hash, expires_at, attempts
        FROM public.password_reset_tokens
        WHERE user_id = %s AND used_at IS NULL
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (user_id,),
    )
    if not token_row or token_row["expires_at"] <= datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="رمز التحقق غير صالح أو منتهي الصلاحية")

    if int(token_row.get("attempts") or 0) >= 5:
        db.execute("UPDATE public.password_reset_tokens SET used_at = NOW() WHERE id = %s", (token_row["id"],))
        raise HTTPException(status_code=400, detail="تم استنفاد محاولات إدخال الرمز، يرجى طلب رمز جديد")

    expected_hash = _hash_reset_code(user_id, payload.code.translate(_ARABIC_INDIC).strip())
    if not secrets.compare_digest(expected_hash, str(token_row["code_hash"])):
        db.execute(
            "UPDATE public.password_reset_tokens SET attempts = attempts + 1 WHERE id = %s",
            (token_row["id"],),
        )
        raise HTTPException(status_code=400, detail="رمز التحقق غير صحيح")

    pw_hash = hash_password(payload.new_password)
    with db.transaction(actor_id=user_id) as conn:
        conn.execute(
            "UPDATE auth.users SET encrypted_password = %s, updated_at = NOW() WHERE id = %s",
            (pw_hash, user_id),
        )
        conn.execute(
            "UPDATE public.password_reset_tokens SET used_at = NOW() WHERE id = %s",
            (token_row["id"],),
        )
        conn.execute(
            "UPDATE public.refresh_tokens SET revoked_at = NOW() WHERE user_id = %s AND revoked_at IS NULL",
            (user_id,),
        )
    return {"success": True, "message": "تم إعادة تعيين كلمة المرور بنجاح، يمكنك تسجيل الدخول الآن"}


@router.delete("/me")
def delete_my_account(customer: CustomerPrincipal = Depends(get_current_customer)) -> dict[str, Any]:
    if customer.role != "customer":
        raise HTTPException(status_code=403, detail="لا يمكن حذف حسابات الطاقم الإداري من التطبيق")
    active_order = db.query_one(
        """
        SELECT order_number FROM public.orders
        WHERE user_id = %s AND status IN ('processing', 'shipped')
        LIMIT 1
        """,
        (customer.id,),
        actor_id=customer.id,
    )
    if active_order:
        raise HTTPException(
            status_code=400,
            detail=f"لا يمكن حذف الحساب أثناء وجود طلب قيد التجهيز أو الشحن ({active_order['order_number']})",
        )
    with db.transaction(actor_id=customer.id) as conn:
        # Preserve orders history (orders.user_id ON DELETE SET NULL) while removing auth account & profile cascade
        conn.execute("DELETE FROM auth.users WHERE id = %s", (customer.id,))
    return {"success": True, "message": "تم حذف الحساب بنجاح"}
