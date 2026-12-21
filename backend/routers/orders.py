"""Orders management, State Machine transitions, manual/WhatsApp orders, and delivery router."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.config import ORDER_SOURCES, ORDER_TRANSITIONS
from backend.db import adapt_jsonb, db
from backend.fcm import send_push_to_users
from backend.helpers import (
    build_pagination,
    compute_delivery_fee_split,
    load_default_delivery_split,
    serialize_row,
    serialize_rows,
)
from backend.realtime import realtime_hub
from backend.security import StaffPrincipal, require_permission
from backend.uploads import sign_media_url

router = APIRouter(prefix="/api/orders", tags=["Orders"])


class OrderStatusUpdateRequest(BaseModel):
    status: str
    note: Optional[str] = None


class OrderDeliveryUpdateRequest(BaseModel):
    driver_id: Optional[str] = None
    assigned_driver_name: Optional[str] = None
    assigned_driver_phone: Optional[str] = None
    driver_delivery_fee: Optional[float] = Field(default=None, ge=0)
    tracking_number: Optional[str] = None
    admin_notes: Optional[str] = None


def _resolve_order_zone_split(order_row: dict[str, Any], *, actor_id: str | None = None) -> tuple[str | None, float | None]:
    zone_id = order_row.get("shipping_zone_id")
    if zone_id:
        z = db.query_one(
            "SELECT driver_share_type, driver_share_value FROM public.shipping_zones WHERE id = %s",
            (zone_id,),
            actor_id=actor_id,
        )
        if z and z.get("driver_share_value") is not None:
            return z.get("driver_share_type"), float(z["driver_share_value"])
    addr = order_row.get("shipping_address") or {}
    if isinstance(addr, dict):
        city = str(addr.get("city") or "").strip()
        state = str(addr.get("state") or "").strip()
        if city:
            z = db.query_one(
                """
                SELECT driver_share_type, driver_share_value
                FROM public.shipping_zones
                WHERE governorate = %s
                  AND (district = %s OR district IS NULL)
                ORDER BY (district IS NOT NULL) DESC
                LIMIT 1
                """,
                (city, state or None),
                actor_id=actor_id,
            )
            if z and z.get("driver_share_value") is not None:
                return z.get("driver_share_type"), float(z["driver_share_value"])
    return None, None


class ManualOrderItem(BaseModel):
    product_id: Optional[str] = None
    variation_id: Optional[str] = None
    product_name: str
    price: float = Field(..., ge=0)
    quantity: int = Field(default=1, ge=1)
    selected_attributes: Optional[dict[str, Any]] = None


class ManualOrderCreateRequest(BaseModel):
    user_id: Optional[str] = None
    customer_name: str = Field(..., min_length=2)
    customer_phone: str = Field(..., min_length=6)
    governorate: str = Field(..., min_length=2)
    district: Optional[str] = None
    address_line1: str = Field(..., min_length=2)
    address_line2: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    payment_method: str = "cash"
    payment_reference: Optional[str] = None
    coupon_code: Optional[str] = None
    source: str = "whatsapp"
    notes: Optional[str] = None
    items: list[ManualOrderItem] = Field(..., min_length=1)


@router.get("")
def list_orders(
    search: Optional[str] = None,
    status: Optional[str] = None,
    payment_status: Optional[str] = None,
    payment_method: Optional[str] = None,
    governorate: Optional[str] = None,
    source: Optional[str] = None,
    driver_id: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    staff: StaffPrincipal = Depends(require_permission("orders.read")),
) -> dict:
    db.ensure_drivers_schema()
    conditions = ["1=1"]
    params: list[Any] = []

    if search:
        like = f"%{search.strip()}%"
        conditions.append(
            """(
              o.order_number ILIKE %s
              OR o.id::text ILIKE %s
              OR o.shipping_address->>'full_name' ILIKE %s
              OR o.shipping_address->>'phone' ILIKE %s
              OR p.full_name ILIKE %s
              OR p.phone ILIKE %s
              OR COALESCE(o.assigned_driver_name, '') ILIKE %s
            )"""
        )
        params.extend([like, like, like, like, like, like, like])
    if status:
        conditions.append("o.status = %s")
        params.append(status)
    if payment_status:
        conditions.append("o.payment_status = %s")
        params.append(payment_status)
    if payment_method:
        conditions.append("o.payment_method = %s")
        params.append(payment_method)
    if governorate:
        conditions.append("o.shipping_address->>'city' = %s")
        params.append(governorate)
    if source:
        conditions.append("o.source = %s")
        params.append(source)
    if driver_id == "none":
        conditions.append("o.driver_id IS NULL")
    elif driver_id:
        conditions.append("o.driver_id = %s")
        params.append(driver_id)

    where_sql = " AND ".join(conditions)
    total_row = db.query_one(
        f"""
        SELECT COUNT(*)::int AS total
        FROM public.orders o
        LEFT JOIN public.profiles p ON p.id = o.user_id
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
          o.*,
          p.full_name AS customer_name, p.email AS customer_email, p.phone AS customer_phone,
          d.code AS driver_code, d.full_name AS driver_full_name, d.phone AS driver_phone,
          (SELECT COUNT(*)::int FROM public.order_items oi WHERE oi.order_id = o.id) AS items_count
        FROM public.orders o
        LEFT JOIN public.profiles p ON p.id = o.user_id
        LEFT JOIN public.delivery_drivers d ON d.id = o.driver_id
        WHERE {where_sql}
        ORDER BY o.created_at DESC
        LIMIT %s OFFSET %s
        """,
        (*params, page_size, offset),
        actor_id=staff.id,
    )
    return build_pagination(rows, total, page, page_size)


@router.get("/{order_id}")
def get_order_detail(
    order_id: str,
    staff: StaffPrincipal = Depends(require_permission("orders.read")),
) -> dict:
    db.ensure_suppliers_schema()
    db.ensure_drivers_schema()
    order = db.query_one(
        """
        SELECT
          o.*,
          p.full_name AS customer_name, p.email AS customer_email, p.phone AS customer_phone,
          vp.full_name AS verified_by_name,
          d.code AS driver_code,
          d.full_name AS driver_full_name,
          d.phone AS driver_phone,
          d.vehicle_type AS driver_vehicle_type,
          d.commission_mode AS driver_commission_mode,
          d.commission_value AS driver_commission_value,
          ds.reference_no AS settlement_reference_no,
          a.city AS addr_city,
          a.state AS addr_state,
          a.address_line1 AS addr_line1,
          a.address_line2 AS addr_line2,
          a.latitude AS addr_latitude,
          a.longitude AS addr_longitude
        FROM public.orders o
        LEFT JOIN public.profiles p ON p.id = o.user_id
        LEFT JOIN public.profiles vp ON vp.id = o.payment_verified_by
        LEFT JOIN public.delivery_drivers d ON d.id = o.driver_id
        LEFT JOIN public.driver_settlements ds ON ds.id = o.driver_settlement_id
        LEFT JOIN public.addresses a ON a.id = o.address_id
        WHERE o.id = %s
        """,
        (order_id,),
        actor_id=staff.id,
    )
    if not order:
        raise HTTPException(status_code=404, detail="الطلب غير موجود")

    # Hydrate shipping_address snapshot with address table coordinates / district / landmark if missing
    addr = dict(order.get("shipping_address") or {})
    if not addr.get("city") and order.get("addr_city"):
        addr["city"] = order["addr_city"]
    if not addr.get("state") and order.get("addr_state"):
        addr["state"] = order["addr_state"]
    if not addr.get("address_line1") and order.get("addr_line1"):
        addr["address_line1"] = order["addr_line1"]
    if not addr.get("address_line2") and order.get("addr_line2"):
        addr["address_line2"] = order["addr_line2"]
    if addr.get("latitude") is None and order.get("addr_latitude") is not None:
        addr["latitude"] = order["addr_latitude"]
    if addr.get("longitude") is None and order.get("addr_longitude") is not None:
        addr["longitude"] = order["addr_longitude"]
    order["shipping_address"] = addr
    for transient_key in ("addr_city", "addr_state", "addr_line1", "addr_line2", "addr_latitude", "addr_longitude"):
        order.pop(transient_key, None)

    items = db.query(
        """
        SELECT
          oi.*,
          COALESCE(pv.sku, p.sku, '—') AS sku,
          p.thumbnail AS product_thumbnail,
          p.images AS product_images,
          p.price AS current_product_price,
          p.sale_price AS current_sale_price,
          p.stock AS current_product_stock,
          p.description_ar,
          p.description_en,
          p.supplier_id,
          c.name_ar AS category_name_ar,
          b.name_ar AS brand_name_ar,
          s.name AS supplier_name,
          s.phone AS supplier_phone,
          s.store_name AS supplier_store_name,
          s.store_address AS supplier_store_address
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
        actor_id=staff.id,
    )
    history = db.query(
        """
        SELECT h.*, pr.full_name AS actor_name, pr.role AS actor_role
        FROM public.order_status_history h
        LEFT JOIN public.profiles pr ON pr.id = h.changed_by
        WHERE h.order_id = %s
        ORDER BY h.created_at ASC
        """,
        (order_id,),
        actor_id=staff.id,
    )
    if order.get("payment_receipt_url"):
        order["payment_receipt_url"] = sign_media_url(
            order["payment_receipt_url"], default_bucket="payment-receipts"
        )
    default_split = load_default_delivery_split(db, actor_id=staff.id)
    zone_mode, zone_val = _resolve_order_zone_split(order, actor_id=staff.id)
    suggested_split = compute_delivery_fee_split(
        float(order.get("shipping_cost") or 0),
        driver_mode=order.get("driver_commission_mode"),
        driver_value=float(order["driver_commission_value"]) if order.get("driver_commission_value") is not None else None,
        zone_mode=zone_mode,
        zone_value=zone_val,
        default_driver_percent=default_split["driver_share_percent"],
    )
    return {
        "success": True,
        "data": serialize_row(order),
        "items": serialize_rows(items),
        "history": serialize_rows(history),
        "allowed_next_statuses": list(ORDER_TRANSITIONS.get(order["status"], ())),
        "suggested_delivery_split": suggested_split,
    }


@router.post("")
def create_manual_order(
    payload: ManualOrderCreateRequest,
    staff: StaffPrincipal = Depends(require_permission("orders.create")),
) -> dict:
    if payload.source not in ORDER_SOURCES:
        raise HTTPException(status_code=400, detail="مصدر الطلب غير صالح")

    shipping_address = {
        "full_name": payload.customer_name.strip(),
        "phone": payload.customer_phone.strip(),
        "city": payload.governorate.strip(),
        "state": payload.district.strip() if payload.district and payload.district.strip() else None,
        "address_line1": payload.address_line1.strip(),
        "address_line2": payload.address_line2.strip() if payload.address_line2 and payload.address_line2.strip() else None,
        "country": "",
        "latitude": payload.latitude,
        "longitude": payload.longitude,
    }
    items_json = [item.model_dump() for item in payload.items]

    res = db.call_rpc(
        "create_order_atomic",
        [
            payload.user_id,
            None,
            adapt_jsonb(items_json),
            payload.payment_method,
            payload.coupon_code,
            payload.payment_reference,
            None,
            payload.notes,
            None,
            adapt_jsonb(shipping_address),
            payload.source,
        ],
        actor_id=staff.id,
    )
    if not isinstance(res, dict) or not res.get("ok"):
        raise HTTPException(
            status_code=400,
            detail=(res or {}).get("message", "تعذر إنشاء الطلب") if isinstance(res, dict) else "تعذر إنشاء الطلب",
        )
    db.audit(
        staff.id,
        "order.created_manual",
        "order",
        res.get("order_id"),
        new_data=res,
    )
    if payload.user_id:
        realtime_hub.notify_user_sync(
            payload.user_id,
            "order_updated",
            {"order_id": res.get("order_id"), "order_number": res.get("order_number"), "status": "pending"},
        )
        send_push_to_users(
            [payload.user_id],
            title=f"تم تسجيل طلبك {res.get('order_number', '')}".strip(),
            body="تم إنشاء طلبك الجديد بنجاح وجارٍ مراجعته.",
            data={"type": "order", "order_id": str(res.get("order_id") or "")},
        )
    return {"success": True, "data": res}


_STATUS_LABELS_AR = {
    "pending": "قيد المراجعة",
    "confirmed": "تم تأكيد الطلب",
    "processing": "قيد التجهيز",
    "shipped": "خرج للتوصيل",
    "delivered": "تم التسليم",
    "cancelled": "تم إلغاء الطلب",
    "refunded": "تم استرجاع الطلب",
}


@router.put("/{order_id}/status")
def update_order_status(
    order_id: str,
    payload: OrderStatusUpdateRequest,
    staff: StaffPrincipal = Depends(require_permission("orders.update_status")),
) -> dict:
    db.ensure_drivers_schema()
    clean_note = payload.note.strip() if payload.note and payload.note.strip() else None
    res = db.call_rpc(
        "update_order_status",
        [order_id, payload.status, clean_note],
        actor_id=staff.id,
    )
    if isinstance(res, dict) and not res.get("ok", True):
        raise HTTPException(status_code=400, detail=res.get("message", "تعذر تحديث حالة الطلب"))
    order_row = db.query_one(
        """
        SELECT
          o.id, o.user_id::text AS user_id, o.order_number, o.status,
          o.payment_method, o.total, o.shipping_cost, o.shipping_zone_id, o.shipping_address,
          o.driver_id, o.driver_delivery_fee, o.platform_delivery_fee, o.driver_fee_percent,
          o.driver_settled,
          d.commission_mode AS driver_commission_mode,
          d.commission_value AS driver_commission_value
        FROM public.orders o
        LEFT JOIN public.delivery_drivers d ON d.id = o.driver_id
        WHERE o.id = %s
        """,
        (order_id,),
        actor_id=staff.id,
    )
    if order_row and payload.status == "delivered":
        has_locked_split = (
            order_row.get("driver_fee_percent") is not None
            or float(order_row.get("driver_delivery_fee") or 0) > 0
            or float(order_row.get("platform_delivery_fee") or 0) > 0
        )
        if has_locked_split:
            driver_fee = float(order_row.get("driver_delivery_fee") or 0)
            platform_fee = float(order_row.get("platform_delivery_fee") or 0)
            driver_pct = order_row.get("driver_fee_percent")
        else:
            default_split = load_default_delivery_split(db, actor_id=staff.id)
            zone_mode, zone_val = _resolve_order_zone_split(order_row, actor_id=staff.id)
            split = compute_delivery_fee_split(
                float(order_row.get("shipping_cost") or 0),
                driver_mode=order_row.get("driver_commission_mode"),
                driver_value=float(order_row["driver_commission_value"]) if order_row.get("driver_commission_value") is not None else None,
                zone_mode=zone_mode,
                zone_value=zone_val,
                default_driver_percent=default_split["driver_share_percent"],
            )
            driver_fee = split["driver_delivery_fee"]
            platform_fee = split["platform_delivery_fee"]
            driver_pct = split["driver_fee_percent"]

        is_cod = (order_row.get("payment_method") or "").strip().lower() == "cash"
        cod_amt = round(float(order_row.get("total") or 0), 2) if is_cod else 0.0
        db.execute(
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
            actor_id=staff.id,
        )
    elif order_row and payload.status in ("cancelled", "refunded") and not order_row.get("driver_settled"):
        db.execute(
            """
            UPDATE public.orders
            SET cod_collected = false, cod_collected_at = NULL, updated_at = NOW()
            WHERE id = %s
            """,
            (order_id,),
            actor_id=staff.id,
        )
    if order_row and order_row.get("user_id"):
        uid = order_row["user_id"]
        status_ar = _STATUS_LABELS_AR.get(payload.status, payload.status)
        push_title = f"تحديث حالة الطلب {order_row.get('order_number') or ''}".strip()
        push_body = f"{status_ar} — {clean_note}" if clean_note else status_ar
        notif_row = db.query_one(
            """
            SELECT * FROM public.notifications
            WHERE user_id = %s AND data->>'order_id' = %s
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (uid, order_id),
        )
        realtime_hub.notify_user_sync(
            uid,
            "order_updated",
            {
                "order_id": order_id,
                "order_number": order_row.get("order_number"),
                "status": payload.status,
                "note": clean_note,
            },
        )
        realtime_hub.notify_user_sync(
            uid,
            "notification",
            serialize_row(notif_row)
            if notif_row
            else {
                "id": f"order-{order_id}-{payload.status}",
                "user_id": uid,
                "title": push_title,
                "body": push_body,
                "type": "order",
                "data": {"order_id": order_id, "status": payload.status, "note": clean_note},
                "is_read": False,
            },
        )
        push_data = {"type": "order", "order_id": order_id, "status": payload.status, "note": clean_note}
        if notif_row and notif_row.get("id"):
            push_data["notification_id"] = str(notif_row["id"])
        send_push_to_users(
            [uid],
            title=push_title,
            body=push_body,
            data=push_data,
        )
    return {"success": True, "data": res}


@router.put("/{order_id}/delivery")
def update_order_delivery(
    order_id: str,
    payload: OrderDeliveryUpdateRequest,
    staff: StaffPrincipal = Depends(require_permission("orders.update_notes")),
) -> dict:
    db.ensure_drivers_schema()
    existing = db.query_one(
        """
        SELECT
          id, status, payment_method, total, shipping_cost, shipping_zone_id, shipping_address,
          admin_notes, assigned_driver_name, assigned_driver_phone, driver_id,
          driver_delivery_fee, platform_delivery_fee, driver_fee_percent, driver_settled
        FROM public.orders
        WHERE id = %s
        """,
        (order_id,),
        actor_id=staff.id,
    )
    if not existing:
        raise HTTPException(status_code=404, detail="الطلب غير موجود")

    # support_agent can only update admin_notes; driver/tracking/fee requires orders.update_status
    changing_logistics = (
        payload.driver_id is not None
        or payload.assigned_driver_name is not None
        or payload.assigned_driver_phone is not None
        or payload.driver_delivery_fee is not None
        or payload.tracking_number is not None
    )
    if changing_logistics and not staff.can("orders.update_status"):
        raise HTTPException(status_code=403, detail="صلاحيتك تسمح بتحديث الملاحظات الإدارية فقط")

    if existing.get("driver_settled") and (
        payload.driver_id is not None or payload.driver_delivery_fee is not None
    ):
        raise HTTPException(
            status_code=400,
            detail="لا يمكن تعديل الموصل أو حصة التوصيل بعد تصفية الطلب في صندوق الموصل",
        )

    fields_set = payload.model_fields_set
    new_driver_id = existing.get("driver_id")
    driver_row: dict[str, Any] | None = None
    driver_name = payload.assigned_driver_name
    driver_phone = payload.assigned_driver_phone

    if "driver_id" in fields_set:
        raw_did = (payload.driver_id or "").strip()
        if raw_did:
            driver_row = db.query_one(
                "SELECT id, full_name, phone, commission_mode, commission_value, COALESCE(is_blocked, false) AS is_blocked, blocked_reason FROM public.delivery_drivers WHERE id = %s",
                (raw_did,),
                actor_id=staff.id,
            )
            if not driver_row:
                raise HTTPException(status_code=404, detail="الموصل المحدد غير موجود")
            if driver_row.get("is_blocked") and str(existing.get("driver_id") or "") != str(driver_row["id"]):
                reason = (driver_row.get("blocked_reason") or "").strip()
                detail = f"لا يمكن إسناد الطلب لهذا الكابتن لأنه محظور حالياً: {reason}" if reason else "لا يمكن إسناد الطلب لهذا الكابتن لأنه محظور حالياً"
                raise HTTPException(status_code=400, detail=detail)
            new_driver_id = driver_row["id"]
            if not (driver_name and driver_name.strip()):
                driver_name = driver_row["full_name"]
            if not (driver_phone and driver_phone.strip()):
                driver_phone = driver_row["phone"]
        else:
            new_driver_id = None
    elif new_driver_id:
        driver_row = db.query_one(
            "SELECT id, full_name, phone, commission_mode, commission_value FROM public.delivery_drivers WHERE id = %s",
            (new_driver_id,),
            actor_id=staff.id,
        )

    # Recompute or override delivery fee split when driver or explicit fee changes
    should_recalc_split = (
        "driver_id" in fields_set
        or "driver_delivery_fee" in fields_set
        or (existing.get("driver_fee_percent") is None and new_driver_id is not None)
    )
    driver_fee = float(existing.get("driver_delivery_fee") or 0)
    platform_fee = float(existing.get("platform_delivery_fee") or 0)
    driver_pct = existing.get("driver_fee_percent")

    if should_recalc_split:
        default_split = load_default_delivery_split(db, actor_id=staff.id)
        zone_mode, zone_val = _resolve_order_zone_split(existing, actor_id=staff.id)
        split = compute_delivery_fee_split(
            float(existing.get("shipping_cost") or 0),
            driver_mode=driver_row.get("commission_mode") if driver_row else None,
            driver_value=(
                float(driver_row["commission_value"])
                if driver_row and driver_row.get("commission_value") is not None
                else None
            ),
            zone_mode=zone_mode,
            zone_value=zone_val,
            default_driver_percent=default_split["driver_share_percent"],
            explicit_driver_fee=payload.driver_delivery_fee,
        )
        driver_fee = split["driver_delivery_fee"]
        platform_fee = split["platform_delivery_fee"]
        driver_pct = split["driver_fee_percent"]

    is_cod = (existing.get("payment_method") or "").strip().lower() == "cash"
    cod_amt = round(float(existing.get("total") or 0), 2) if is_cod else 0.0
    cod_collected_flag = bool(is_cod and existing.get("status") == "delivered")

    row = db.query_one(
        """
        UPDATE public.orders
        SET
          driver_id = %s,
          assigned_driver_name = COALESCE(%s, assigned_driver_name),
          assigned_driver_phone = COALESCE(%s, assigned_driver_phone),
          driver_delivery_fee = %s,
          platform_delivery_fee = %s,
          driver_fee_percent = %s,
          cod_amount = %s,
          cod_collected = CASE WHEN %s THEN true ELSE cod_collected END,
          cod_collected_at = CASE WHEN %s THEN COALESCE(cod_collected_at, NOW()) ELSE cod_collected_at END,
          tracking_number = COALESCE(%s, tracking_number),
          admin_notes = COALESCE(%s, admin_notes),
          updated_at = NOW()
        WHERE id = %s
        RETURNING *
        """,
        (
            new_driver_id,
            driver_name,
            driver_phone,
            driver_fee,
            platform_fee,
            driver_pct,
            cod_amt,
            cod_collected_flag,
            cod_collected_flag,
            payload.tracking_number,
            payload.admin_notes,
            order_id,
        ),
        actor_id=staff.id,
    )
    db.audit(staff.id, "order.delivery_updated", "order", order_id, new_data=payload.model_dump())

    # Notify newly assigned captain via in-app notification + realtime + FCM push
    prev_driver_id = str(existing.get("driver_id")) if existing.get("driver_id") else None
    curr_driver_id = str(new_driver_id) if new_driver_id else None
    if curr_driver_id and curr_driver_id != prev_driver_id:
        try:
            drv_acc = db.query_one(
                "SELECT user_id::text AS user_id, full_name FROM public.delivery_drivers WHERE id = %s",
                (curr_driver_id,),
                actor_id=staff.id,
            )
            driver_uid = drv_acc.get("user_id") if drv_acc else None
            if driver_uid:
                order_no = str((row or {}).get("order_number") or "")
                addr = (row or {}).get("shipping_address") or {}
                city = str(addr.get("city") or "").strip() if isinstance(addr, dict) else ""
                title = f"تم إسناد طلب جديد {order_no}".strip()
                body = f"المنطقة: {city} — افتح تطبيق الكابتن لمتابعة التوصيل" if city else "افتح تطبيق الكابتن لمتابعة تفاصيل وتوصيل الطلب"
                notif = db.query_one(
                    """
                    INSERT INTO public.notifications (user_id, title, body, type, data)
                    VALUES (%s, %s, %s, 'order', %s)
                    RETURNING *
                    """,
                    (
                        driver_uid,
                        title,
                        body,
                        adapt_jsonb({"order_id": order_id, "order_number": order_no, "event": "order_assigned"}),
                    ),
                    actor_id=staff.id,
                )
                realtime_hub.notify_user_sync(
                    driver_uid,
                    "order_assigned",
                    {"order_id": order_id, "order_number": order_no, "status": (row or {}).get("status")},
                )
                realtime_hub.notify_user_sync(
                    driver_uid,
                    "notification",
                    serialize_row(notif)
                    if notif
                    else {"title": title, "body": body, "type": "order", "data": {"order_id": order_id}},
                )
                send_push_to_users(
                    [driver_uid],
                    title=title,
                    body=body,
                    data={"type": "order_assigned", "order_id": order_id, "order_number": order_no},
                )
        except Exception:
            pass

    return {"success": True, "data": serialize_row(row)}


@router.delete("/{order_id}")
def delete_order(
    order_id: str,
    staff: StaffPrincipal = Depends(require_permission("orders.delete")),
) -> dict:
    with db.transaction(actor_id=staff.id) as conn:
        existing = conn.execute(
            "SELECT id, order_number, status, coupon_id FROM public.orders WHERE id = %s FOR UPDATE",
            (order_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="الطلب غير موجود")

        # Restore deducted stock if order was not already cancelled or refunded
        if existing["status"] not in ("cancelled", "refunded"):
            items = conn.execute(
                "SELECT product_id, variation_id, quantity FROM public.order_items WHERE order_id = %s",
                (order_id,),
            ).fetchall()
            for item in items:
                new_balance = 0
                if item.get("variation_id"):
                    v_row = conn.execute(
                        "UPDATE public.product_variations SET stock = stock + %s, updated_at = NOW() WHERE id = %s RETURNING stock",
                        (item["quantity"], item["variation_id"]),
                    ).fetchone()
                    new_balance = int(v_row["stock"]) if v_row else 0
                if item.get("product_id"):
                    p_row = conn.execute(
                        "UPDATE public.products SET stock = stock + %s, updated_at = NOW() WHERE id = %s RETURNING stock",
                        (item["quantity"], item["product_id"]),
                    ).fetchone()
                    if not item.get("variation_id") and p_row:
                        new_balance = int(p_row["stock"])
                    conn.execute(
                        """
                        INSERT INTO public.inventory_movements (
                          product_id, variation_id, order_id, change_qty, balance_after, reason, notes, created_by
                        )
                        VALUES (%s, %s, NULL, %s, %s, 'order_cancelled', %s, %s)
                        """,
                        (
                            item["product_id"],
                            item.get("variation_id"),
                            int(item["quantity"]),
                            new_balance,
                            f"استرجاع مخزون عند حذف الطلب {existing['order_number']}",
                            staff.id,
                        ),
                    )
            if existing.get("coupon_id"):
                conn.execute(
                    "UPDATE public.coupons SET used_count = GREATEST(0, used_count - 1) WHERE id = %s",
                    (existing["coupon_id"],),
                )

        deleted = conn.execute(
            "DELETE FROM public.orders WHERE id = %s RETURNING id, order_number",
            (order_id,),
        ).fetchone()
    db.audit(staff.id, "order.deleted", "order", order_id, old_data=deleted)
    return {"success": True, "id": order_id}
