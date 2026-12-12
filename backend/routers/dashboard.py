"""Dashboard KPIs, analytics charts, low-stock alerts, and live counters router."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.db import db
from backend.helpers import serialize_row, serialize_rows, serialize_value
from backend.security import StaffPrincipal, require_permission

router = APIRouter(prefix="/api/dashboard", tags=["Dashboard"])


@router.get("/metrics")
def get_metrics(
    days: int = Query(default=30, ge=1, le=365),
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    staff: StaffPrincipal = Depends(require_permission("dashboard.read")),
) -> dict:
    now = datetime.now(timezone.utc)
    try:
        dt_to = datetime.fromisoformat(to_date.replace("Z", "+00:00")) if to_date else now
        dt_from = (
            datetime.fromisoformat(from_date.replace("Z", "+00:00"))
            if from_date
            else (dt_to - timedelta(days=days))
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="صيغة التاريخ غير صالحة (المطلوب ISO-8601)") from exc

    rpc_res = db.call_rpc("get_dashboard_metrics", [dt_from, dt_to], actor_id=staff.id) or {}
    kpis = dict(rpc_res.get("kpis") or {})

    # Enforce RBAC on sensitive profit metric (SRS Section 2.2)
    if not staff.can("dashboard.profit"):
        kpis.pop("estimated_profit", None)

    daily_rows = db.query(
        """
        SELECT
          to_char(date_trunc('day', created_at AT TIME ZONE 'Asia/Aden'), 'YYYY-MM-DD') AS day,
          COALESCE(SUM(total) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0) AS revenue,
          COUNT(*)::int AS orders_count
        FROM public.orders
        WHERE created_at >= %s AND created_at <= %s
        GROUP BY 1
        ORDER BY 1 ASC
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    )

    status_rows = db.query(
        """
        SELECT status, COUNT(*)::int AS count
        FROM public.orders
        WHERE created_at >= %s AND created_at <= %s
        GROUP BY status
        ORDER BY count DESC
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    )

    gov_rows = db.query(
        """
        SELECT
          COALESCE(NULLIF(shipping_address->>'city', ''), 'غير محدد') AS governorate,
          COUNT(*)::int AS orders_count,
          COALESCE(SUM(total) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0) AS revenue
        FROM public.orders
        WHERE created_at >= %s AND created_at <= %s
        GROUP BY 1
        ORDER BY orders_count DESC
        LIMIT 10
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    )

    payment_rows = db.query(
        """
        SELECT
          payment_method,
          COUNT(*)::int AS orders_count,
          COALESCE(SUM(total) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0) AS revenue
        FROM public.orders
        WHERE created_at >= %s AND created_at <= %s
        GROUP BY payment_method
        ORDER BY orders_count DESC
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    )

    top_products = db.query(
        """
        SELECT
          p.id, p.name, p.name_ar, p.sku, p.price, p.sale_price, p.stock, p.thumbnail, p.rating,
          COALESCE(SUM(CASE WHEN o.id IS NOT NULL THEN oi.quantity ELSE 0 END), 0)::int AS units_sold,
          COALESCE(SUM(CASE WHEN o.id IS NOT NULL THEN oi.price * oi.quantity ELSE 0 END), 0) AS gross_sales
        FROM public.products p
        LEFT JOIN public.order_items oi ON oi.product_id = p.id
        LEFT JOIN public.orders o
          ON o.id = oi.order_id
         AND o.status NOT IN ('cancelled', 'refunded')
         AND o.created_at >= %s
         AND o.created_at <= %s
        WHERE p.is_active = true
        GROUP BY p.id
        ORDER BY units_sold DESC, p.rating DESC
        LIMIT 6
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    )

    low_stock = db.query(
        """
        SELECT id, name, name_ar, sku, stock, low_stock_threshold, thumbnail
        FROM public.products
        WHERE is_active = true AND stock <= low_stock_threshold
        ORDER BY stock ASC, updated_at DESC
        LIMIT 8
        """,
        actor_id=staff.id,
    )

    recent_orders = db.query(
        """
        SELECT
          o.id, o.order_number, o.status, o.payment_status, o.payment_method,
          o.total, o.source, o.shipping_address, o.created_at,
          p.full_name AS customer_name, p.phone AS customer_phone
        FROM public.orders o
        LEFT JOIN public.profiles p ON p.id = o.user_id
        ORDER BY o.created_at DESC
        LIMIT 6
        """,
        actor_id=staff.id,
    )

    return {
        "success": True,
        "period": {"from": dt_from.isoformat(), "to": dt_to.isoformat()},
        "kpis": serialize_value(kpis),
        "charts": {
            "daily_sales": serialize_rows(daily_rows),
            "orders_by_status": serialize_rows(status_rows),
            "orders_by_governorate": serialize_rows(gov_rows),
            "orders_by_payment": serialize_rows(payment_rows),
        },
        "top_products": serialize_rows(top_products),
        "low_stock_products": serialize_rows(low_stock),
        "recent_orders": serialize_rows(recent_orders),
        "badges": {
            "pending_orders": kpis.get("pending_orders", 0),
            "awaiting_verification": kpis.get("awaiting_verification", 0),
            "unread_chats": kpis.get("unread_chats", 0),
            "low_stock_count": kpis.get("low_stock_count", 0),
        },
    }
