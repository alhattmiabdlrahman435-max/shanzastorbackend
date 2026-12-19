"""Yemeni transfer receipt verification and payment accounts router."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.cache import invalidate_storefront_cache
from backend.db import adapt_jsonb, db
from backend.fcm import send_push_to_users
from backend.helpers import (
    build_pagination,
    load_checkout_payment_policy,
    normalize_checkout_payment_policy,
    serialize_row,
    serialize_rows,
)
from backend.realtime import realtime_hub
from backend.security import StaffPrincipal, require_permission
from backend.uploads import sign_media_url

router = APIRouter(prefix="/api/payments", tags=["Payments"])


class VerifyPaymentRequest(BaseModel):
    payment_status: str = Field(..., pattern="^(paid|failed|refunded|awaiting_verification)$")
    note: Optional[str] = None


class PaymentAccountPayload(BaseModel):
    method_code: str = Field(..., min_length=2)
    name_ar: str = Field(..., min_length=2)
    name_en: str = Field(..., min_length=2)
    account_name: Optional[str] = None
    account_number: Optional[str] = None
    icon_url: Optional[str] = None
    instructions_ar: Optional[str] = None
    instructions_en: Optional[str] = None
    requires_receipt: bool = True
    sort_order: int = 0
    is_active: bool = True


class CheckoutPaymentPolicyPayload(BaseModel):
    min_order_amount: float = Field(default=1000.0, ge=0, le=100000000)
    cod_max_enabled: bool = Field(default=True)
    cod_max_amount: float = Field(default=5000.0, ge=0, le=100000000)


def _resolve_receipt_signed_url(raw_url: str | None) -> str | None:
    return sign_media_url(raw_url, default_bucket="payment-receipts")


@router.get("/transfers")
def list_transfers(
    search: Optional[str] = None,
    payment_status: Optional[str] = None,
    payment_method: Optional[str] = None,
    driver_id: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    staff: StaffPrincipal = Depends(require_permission("payments.read")),
) -> dict:
    db.ensure_drivers_schema()
    conditions = ["1=1"]
    params: list[Any] = []

    if search and search.strip():
        like = f"%{search.strip()}%"
        conditions.append(
            """(
              o.order_number ILIKE %s
              OR o.id::text ILIKE %s
              OR COALESCE(o.payment_reference, '') ILIKE %s
              OR COALESCE(p.full_name, '') ILIKE %s
              OR COALESCE(p.phone, '') ILIKE %s
              OR COALESCE(o.shipping_address->>'full_name', '') ILIKE %s
              OR COALESCE(o.shipping_address->>'phone', '') ILIKE %s
              OR COALESCE(o.assigned_driver_name, '') ILIKE %s
              OR COALESCE(d.full_name, '') ILIKE %s
              OR COALESCE(d.code, '') ILIKE %s
            )"""
        )
        params.extend([like] * 10)

    if payment_status == "needs_action":
        conditions.append(
            "(o.payment_status = 'awaiting_verification' OR (o.payment_method = 'cash' AND o.payment_status = 'pending' AND o.status <> 'cancelled'))"
        )
    elif payment_status:
        conditions.append("o.payment_status = %s")
        params.append(payment_status)

    if payment_method == "transfers":
        conditions.append("o.payment_method <> 'cash'")
    elif payment_method:
        conditions.append("o.payment_method = %s")
        params.append(payment_method)

    if driver_id == "none":
        conditions.append("o.driver_id IS NULL")
    elif driver_id and driver_id.strip():
        conditions.append("o.driver_id = %s")
        params.append(driver_id.strip())

    where_sql = " AND ".join(conditions)
    total_row = db.query_one(
        f"""
        SELECT COUNT(*)::int AS total
        FROM public.orders o
        LEFT JOIN public.profiles p ON p.id = o.user_id
        LEFT JOIN public.delivery_drivers d ON d.id = o.driver_id
        WHERE {where_sql}
        """,
        tuple(params),
        actor_id=staff.id,
    )
    total = total_row["total"] if total_row else 0
    offset = (page - 1) * page_size

    rows = db.query(
        f"""
        SELECT
          o.id, o.order_number, o.total, o.shipping_cost, o.status, o.payment_method, o.payment_status,
          o.payment_reference, o.payment_receipt_url, o.payment_verified_at,
          o.driver_id, o.assigned_driver_name, o.driver_delivery_fee, o.platform_delivery_fee,
          COALESCE(o.driver_settled, false) AS driver_settled,
          o.created_at, o.shipping_address,
          p.full_name AS customer_name, p.phone AS customer_phone,
          vp.full_name AS verified_by_name,
          d.code AS driver_code, d.full_name AS driver_full_name, d.phone AS driver_phone
        FROM public.orders o
        LEFT JOIN public.profiles p ON p.id = o.user_id
        LEFT JOIN public.profiles vp ON vp.id = o.payment_verified_by
        LEFT JOIN public.delivery_drivers d ON d.id = o.driver_id
        WHERE {where_sql}
        ORDER BY
          CASE
            WHEN o.payment_status = 'awaiting_verification' THEN 1
            WHEN o.payment_method = 'cash' AND o.payment_status = 'pending' AND o.status = 'delivered' THEN 2
            WHEN o.payment_status = 'pending' AND o.status <> 'cancelled' THEN 3
            ELSE 4
          END,
          o.created_at DESC
        LIMIT %s OFFSET %s
        """,
        (*params, page_size, offset),
        actor_id=staff.id,
    )
    for row in rows:
        row["receipt_signed_url"] = _resolve_receipt_signed_url(row.get("payment_receipt_url"))
    return build_pagination(rows, total, page, page_size)


@router.post("/transfers/{order_id}/verify")
def verify_transfer(
    order_id: str,
    payload: VerifyPaymentRequest,
    staff: StaffPrincipal = Depends(require_permission("payments.verify")),
) -> dict:
    if payload.payment_status == "failed" and not (payload.note and payload.note.strip()):
        raise HTTPException(status_code=400, detail="يجب ذكر سبب الرفض عند رفض الحوالة")
    res = db.call_rpc(
        "verify_order_payment",
        [order_id, payload.payment_status, payload.note],
        actor_id=staff.id,
    )
    if not res or not res.get("ok"):
        raise HTTPException(
            status_code=400,
            detail=(res or {}).get("message", "تعذر التحقق من الحوالة"),
        )
    order_row = db.query_one(
        "SELECT user_id::text, order_number, payment_method FROM public.orders WHERE id = %s",
        (order_id,),
    )
    if order_row and order_row.get("user_id"):
        uid = order_row["user_id"]
        notif_row = db.query_one(
            """
            SELECT * FROM public.notifications
            WHERE user_id = %s AND data->>'order_id' = %s
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (uid, order_id),
        )
        default_title = (
            f"تم استلام الدفع عند الاستلام للطلب {order_row.get('order_number') or ''}".strip()
            if order_row.get("payment_method") == "cash" and payload.payment_status == "paid"
            else f"تحديث حالة الدفع للطلب {order_row.get('order_number') or ''}".strip()
        )
        default_body = (
            payload.note.strip()
            if payload.note and payload.note.strip()
            else (notif_row.get("body") if notif_row else "تم تحديث حالة الدفع لطلبك.")
        )
        realtime_hub.notify_user_sync(
            uid,
            "order_updated",
            {"order_id": order_id, "payment_status": payload.payment_status},
        )
        realtime_hub.notify_user_sync(
            uid,
            "notification",
            serialize_row(notif_row)
            if notif_row
            else {
                "id": f"pay-{order_id}-{payload.payment_status}",
                "user_id": uid,
                "title": default_title,
                "body": default_body,
                "type": "order",
                "data": {"order_id": order_id, "payment_status": payload.payment_status},
                "is_read": False,
            },
        )
        push_data = {"type": "order", "order_id": order_id, "payment_status": payload.payment_status}
        if notif_row and notif_row.get("id"):
            push_data["notification_id"] = str(notif_row["id"])
        send_push_to_users(
            [uid],
            title=(notif_row.get("title") if notif_row else default_title),
            body=default_body,
            data=push_data,
        )
    return {"success": True, "data": res}


@router.get("/accounts")
def list_payment_accounts(staff: StaffPrincipal = Depends(require_permission("payments.read"))) -> dict:
    db.ensure_payment_accounts_schema()
    rows = db.query(
        "SELECT * FROM public.payment_accounts ORDER BY sort_order ASC, method_code ASC",
        actor_id=staff.id,
    )
    return {"success": True, "data": serialize_rows(rows)}


@router.post("/accounts")
def create_payment_account(
    payload: PaymentAccountPayload,
    staff: StaffPrincipal = Depends(require_permission("payments.accounts_write")),
) -> dict:
    db.ensure_payment_accounts_schema()
    clean_icon_url = (payload.icon_url or "").strip() or None
    row = db.query_one(
        """
        INSERT INTO public.payment_accounts (
          method_code, name_ar, name_en, account_name, account_number, icon_url,
          instructions_ar, instructions_en, requires_receipt, sort_order, is_active
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (
            payload.method_code.strip().lower(),
            payload.name_ar.strip(),
            payload.name_en.strip(),
            payload.account_name,
            payload.account_number,
            clean_icon_url,
            payload.instructions_ar,
            payload.instructions_en,
            payload.requires_receipt,
            payload.sort_order,
            payload.is_active,
        ),
        actor_id=staff.id,
    )
    db.audit(staff.id, "payment_account.created", "payment_account", row["id"], new_data=row)
    invalidate_storefront_cache("payment_accounts")
    return {"success": True, "data": serialize_row(row)}


@router.put("/accounts/{account_id}")
def update_payment_account(
    account_id: str,
    payload: PaymentAccountPayload,
    staff: StaffPrincipal = Depends(require_permission("payments.accounts_write")),
) -> dict:
    db.ensure_payment_accounts_schema()
    clean_icon_url = (payload.icon_url or "").strip() or None
    row = db.query_one(
        """
        UPDATE public.payment_accounts
        SET method_code = %s, name_ar = %s, name_en = %s, account_name = %s, account_number = %s,
            icon_url = %s, instructions_ar = %s, instructions_en = %s, requires_receipt = %s,
            sort_order = %s, is_active = %s, updated_at = NOW()
        WHERE id = %s
        RETURNING *
        """,
        (
            payload.method_code.strip().lower(),
            payload.name_ar.strip(),
            payload.name_en.strip(),
            payload.account_name,
            payload.account_number,
            clean_icon_url,
            payload.instructions_ar,
            payload.instructions_en,
            payload.requires_receipt,
            payload.sort_order,
            payload.is_active,
            account_id,
        ),
        actor_id=staff.id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="حساب الدفع غير موجود")
    db.audit(staff.id, "payment_account.updated", "payment_account", account_id, new_data=row)
    invalidate_storefront_cache("payment_accounts")
    return {"success": True, "data": serialize_row(row)}


@router.delete("/accounts/{account_id}")
def delete_payment_account(
    account_id: str,
    staff: StaffPrincipal = Depends(require_permission("payments.accounts_write")),
) -> dict:
    deleted = db.query_one(
        "DELETE FROM public.payment_accounts WHERE id = %s RETURNING id, method_code",
        (account_id,),
        actor_id=staff.id,
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="حساب الدفع غير موجود")
    db.audit(staff.id, "payment_account.deleted", "payment_account", account_id, old_data=deleted)
    invalidate_storefront_cache("payment_accounts")
    return {"success": True, "id": account_id}


@router.get("/checkout-policy")
def get_checkout_payment_policy(
    staff: StaffPrincipal = Depends(require_permission("payments.read")),
) -> dict:
    policy = load_checkout_payment_policy(db, actor_id=staff.id)
    return {"success": True, "data": policy}


@router.put("/checkout-policy")
def update_checkout_payment_policy(
    payload: CheckoutPaymentPolicyPayload,
    staff: StaffPrincipal = Depends(require_permission("payments.accounts_write")),
) -> dict:
    normalized = normalize_checkout_payment_policy(payload.model_dump())
    if normalized["cod_max_enabled"]:
        if normalized["cod_max_amount"] <= 0:
            raise HTTPException(
                status_code=400,
                detail="يجب إدخال حد أعلى للدفع عند الاستلام أكبر من صفر عند تفعيل السقف",
            )
        if normalized["cod_max_amount"] < normalized["min_order_amount"]:
            raise HTTPException(
                status_code=400,
                detail="الحد الأعلى للدفع عند الاستلام يجب أن يكون أكبر من أو يساوي الحد الأدنى للطلب",
            )

    db.execute(
        """
        INSERT INTO public.store_settings (key, value, description, updated_by, updated_at)
        VALUES ('checkout_payment_policy', %s, %s, %s, NOW())
        ON CONFLICT (key) DO UPDATE
        SET value = EXCLUDED.value,
            description = EXCLUDED.description,
            updated_by = EXCLUDED.updated_by,
            updated_at = NOW()
        """,
        (
            adapt_jsonb(normalized),
            "ضوابط الحد الأدنى للطلب والحد الأعلى للدفع عند الاستلام (كاش)",
            staff.id,
        ),
        actor_id=staff.id,
    )
    db.audit(
        staff.id,
        "checkout_payment_policy.updated",
        "store_settings",
        "checkout_payment_policy",
        new_data=normalized,
    )
    invalidate_storefront_cache("settings", "payment_accounts")
    return {"success": True, "data": normalized}
