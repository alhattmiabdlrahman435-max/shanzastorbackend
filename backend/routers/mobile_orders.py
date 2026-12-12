"""Mobile customer orders, atomic checkout, receipt uploads, and self-cancellation."""

from __future__ import annotations

import asyncio
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from backend.db import adapt_jsonb, db
from backend.helpers import serialize_row, serialize_rows
from backend.realtime import realtime_hub
from backend.security import CustomerPrincipal, get_current_customer
from backend.uploads import (
    PRIVATE_MEDIA_URL_PREFIX,
    save_validated_image,
    sign_media_url,
    stream_read_upload,
)

router = APIRouter(prefix="/api/mobile/orders", tags=["Mobile Orders"])

_CUSTOMER_ORDER_COLUMNS = """
  id, order_number, user_id, address_id, status, subtotal, shipping_cost, discount, total,
  payment_method, payment_status, payment_reference, payment_receipt_url, payment_verified_at,
  shipping_address, shipping_zone_id, coupon_id, coupon_code,
  assigned_driver_name, assigned_driver_phone, tracking_number,
  notes, source, created_at, updated_at
"""


def _normalize_receipt_ref(raw_url: str | None) -> str | None:
    if not raw_url or not raw_url.strip():
        return None
    clean = raw_url.strip()
    if clean.startswith(PRIVATE_MEDIA_URL_PREFIX):
        path_only = clean.split("?", 1)[0]
        rel = path_only[len(PRIVATE_MEDIA_URL_PREFIX) :].lstrip("/")
        if rel:
            return f"private://{rel}"
    return clean


class MobileOrderItemRequest(BaseModel):
    product_id: str
    variation_id: Optional[str] = None
    product_name: str
    product_image: Optional[str] = None
    price: float = Field(..., ge=0)
    quantity: int = Field(..., ge=1)
    selected_attributes: Optional[dict[str, Any]] = None


class MobileCreateOrderRequest(BaseModel):
    address_id: str
    items: list[MobileOrderItemRequest] = Field(..., min_length=1)
    payment_method: str = Field(..., min_length=2)
    coupon_code: Optional[str] = None
    payment_reference: Optional[str] = None
    payment_receipt_url: Optional[str] = None
    notes: Optional[str] = None
    shipping_zone_id: Optional[str] = None


def _extract_latest_status_note(history_rows: list[dict[str, Any]]) -> str | None:
    for h in reversed(history_rows):
        note = (h.get("note") or "").strip()
        if not note:
            continue
        if h.get("from_status") is None and note == "تم إنشاء الطلب":
            continue
        return note
    return None


def _hydrate_order(order_row: dict[str, Any]) -> dict[str, Any]:
    out = serialize_row(order_row) or {}
    items = db.query(
        """
        SELECT * FROM public.order_items
        WHERE order_id = %s
        ORDER BY created_at ASC
        """,
        (order_row["id"],),
    )
    history = db.query(
        """
        SELECT id, from_status, to_status, note, created_at
        FROM public.order_status_history
        WHERE order_id = %s
        ORDER BY created_at ASC
        """,
        (order_row["id"],),
    )
    serialized_history = serialize_rows(history)
    if out.get("payment_receipt_url"):
        out["payment_receipt_url"] = sign_media_url(out["payment_receipt_url"], default_bucket="payment-receipts")
    out["order_items"] = serialize_rows(items)
    out["status_history"] = serialized_history
    out["latest_status_note"] = _extract_latest_status_note(serialized_history)
    return out


@router.get("")
def list_my_orders(customer: CustomerPrincipal = Depends(get_current_customer)) -> dict[str, Any]:
    orders = db.query(
        f"""
        SELECT {_CUSTOMER_ORDER_COLUMNS} FROM public.orders
        WHERE user_id = %s
        ORDER BY created_at DESC
        """,
        (customer.id,),
        actor_id=customer.id,
    )
    if not orders:
        return {"success": True, "data": []}

    order_ids = [o["id"] for o in orders]
    all_items = db.query(
        """
        SELECT * FROM public.order_items
        WHERE order_id = ANY(%s::uuid[])
        ORDER BY created_at ASC
        """,
        (order_ids,),
        actor_id=customer.id,
    )
    all_history = db.query(
        """
        SELECT id, order_id, from_status, to_status, note, created_at
        FROM public.order_status_history
        WHERE order_id = ANY(%s::uuid[])
        ORDER BY created_at ASC
        """,
        (order_ids,),
        actor_id=customer.id,
    )
    items_by_order: dict[str, list[dict[str, Any]]] = {}
    for item in all_items:
        oid = str(item["order_id"])
        items_by_order.setdefault(oid, []).append(serialize_row(item) or {})

    history_by_order: dict[str, list[dict[str, Any]]] = {}
    for h in all_history:
        oid = str(h["order_id"])
        history_by_order.setdefault(oid, []).append(serialize_row(h) or {})

    out = []
    for o in orders:
        serialized = serialize_row(o) or {}
        oid = str(o["id"])
        hist = history_by_order.get(oid, [])
        if serialized.get("payment_receipt_url"):
            serialized["payment_receipt_url"] = sign_media_url(
                serialized["payment_receipt_url"], default_bucket="payment-receipts"
            )
        serialized["order_items"] = items_by_order.get(oid, [])
        serialized["status_history"] = hist
        serialized["latest_status_note"] = _extract_latest_status_note(hist)
        out.append(serialized)
    return {"success": True, "data": out}


@router.get("/{order_id}")
def get_my_order(order_id: str, customer: CustomerPrincipal = Depends(get_current_customer)) -> dict[str, Any]:
    order = db.query_one(
        f"SELECT {_CUSTOMER_ORDER_COLUMNS} FROM public.orders WHERE id = %s AND user_id = %s",
        (order_id, customer.id),
        actor_id=customer.id,
    )
    if not order:
        raise HTTPException(status_code=404, detail="الطلب غير موجود")
    return {"success": True, "data": _hydrate_order(order)}


@router.post("/receipt")
async def upload_payment_receipt(
    file: UploadFile = File(...),
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    content = await stream_read_upload(file)
    saved = await asyncio.to_thread(save_validated_image, "payment-receipts", content, file.filename)
    return {"success": True, "url": saved["url"]}


@router.post("")
def create_order(
    payload: MobileCreateOrderRequest,
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    addr_row = db.query_one(
        "SELECT id, city, state FROM public.addresses WHERE id = %s AND user_id = %s",
        (payload.address_id, customer.id),
        actor_id=customer.id,
    )
    if not addr_row:
        raise HTTPException(status_code=400, detail="عنوان التوصيل المحدد غير موجود")

    has_zones_row = db.query_one("SELECT EXISTS(SELECT 1 FROM public.shipping_zones) AS has_zones")
    if has_zones_row and has_zones_row.get("has_zones"):
        addr_state = (addr_row.get("state") or "").strip()
        if addr_state:
            active_zone = db.query_one(
                """
                SELECT id
                FROM public.shipping_zones
                WHERE is_active = true
                  AND governorate = %s
                  AND (district IS NULL OR district = '' OR district = %s)
                ORDER BY (district = %s) DESC, (district IS NULL OR district = '') DESC
                LIMIT 1
                """,
                (addr_row["city"], addr_state, addr_state),
            )
        else:
            active_zone = db.query_one(
                """
                SELECT id
                FROM public.shipping_zones
                WHERE is_active = true AND governorate = %s
                ORDER BY (district IS NULL OR district = '') DESC
                LIMIT 1
                """,
                (addr_row["city"],),
            )
        if not active_zone:
            raise HTTPException(
                status_code=400,
                detail=f"عذراً، خدمة التوصيل غير متاحة حالياً لمدينة {addr_row['city']}",
            )

    items_json = [item.model_dump(exclude_none=True) for item in payload.items]
    rpc_row = db.query_one(
        """
        SELECT public.create_order_atomic(
          %s::uuid, %s::uuid, %s::jsonb, %s::text,
          %s::text, %s::text, %s::text, %s::text,
          %s::uuid, %s::jsonb, %s::text
        ) AS result
        """,
        (
            customer.id,
            payload.address_id,
            adapt_jsonb(items_json),
            payload.payment_method.strip(),
            payload.coupon_code.strip() if payload.coupon_code and payload.coupon_code.strip() else None,
            payload.payment_reference.strip() if payload.payment_reference and payload.payment_reference.strip() else None,
            _normalize_receipt_ref(payload.payment_receipt_url),
            payload.notes,
            payload.shipping_zone_id,
            None,
            "app",
        ),
        actor_id=customer.id,
    )
    res = rpc_row["result"] if rpc_row else None
    if not res or not res.get("ok"):
        raise HTTPException(status_code=400, detail=(res or {}).get("message", "تعذر إنشاء الطلب"))

    order_id = res["order_id"]
    order = db.query_one(
        f"SELECT {_CUSTOMER_ORDER_COLUMNS} FROM public.orders WHERE id = %s AND user_id = %s",
        (order_id, customer.id),
        actor_id=customer.id,
    )
    hydrated = _hydrate_order(order) if order else res
    realtime_hub.notify_user_sync(customer.id, "order_updated", hydrated)
    return {"success": True, "data": hydrated}


@router.post("/{order_id}/cancel")
def cancel_my_order(
    order_id: str,
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    rpc_row = db.query_one(
        "SELECT public.update_order_status(%s::uuid, %s::text, %s::text) AS result",
        (order_id, "cancelled", "تم إلغاء الطلب بواسطة العميل"),
        actor_id=customer.id,
    )
    res = rpc_row["result"] if rpc_row else None
    if not res or not res.get("ok"):
        raise HTTPException(status_code=400, detail=(res or {}).get("message", "تعذر إلغاء الطلب"))

    order = db.query_one(
        f"SELECT {_CUSTOMER_ORDER_COLUMNS} FROM public.orders WHERE id = %s AND user_id = %s",
        (order_id, customer.id),
        actor_id=customer.id,
    )
    hydrated = _hydrate_order(order) if order else res
    realtime_hub.notify_user_sync(customer.id, "order_updated", hydrated)
    return {"success": True, "data": hydrated}
