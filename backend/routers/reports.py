"""Unified All-in-One Executive & Operational Reports router for SHANZA Admin Dashboard."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from backend.config import settings
from backend.db import db
from backend.helpers import serialize_rows, serialize_value
from backend.routers.settings import _collect_storage_and_cache_telemetry
from backend.security import StaffPrincipal, get_current_staff

router = APIRouter(prefix="/api/reports", tags=["Executive Reports"])


def _parse_report_window(
    days: int,
    from_date: Optional[str],
    to_date: Optional[str],
) -> tuple[datetime, datetime, datetime, datetime]:
    now = datetime.now(timezone.utc)
    try:
        dt_to = (
            datetime.fromisoformat(to_date.replace("Z", "+00:00"))
            if to_date and to_date.strip()
            else now
        )
        if dt_to.tzinfo is None:
            dt_to = dt_to.replace(tzinfo=timezone.utc)

        dt_from = (
            datetime.fromisoformat(from_date.replace("Z", "+00:00"))
            if from_date and from_date.strip()
            else (dt_to - timedelta(days=days))
        )
        if dt_from.tzinfo is None:
            dt_from = dt_from.replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="صيغة التاريخ غير صالحة (المطلوب YYYY-MM-DD أو ISO-8601)") from exc

    # Include full end day if date-only string was provided
    if to_date and len(to_date.strip()) == 10:
        dt_to = dt_to.replace(hour=23, minute=59, second=59, microsecond=999999)

    if dt_from > dt_to:
        raise HTTPException(status_code=400, detail="تاريخ البداية يجب أن يكون أقدم من تاريخ النهاية")

    span = max(dt_to - dt_from, timedelta(hours=1))
    prev_to = dt_from
    prev_from = dt_from - span
    return dt_from, dt_to, prev_from, prev_to


def _pct_delta(current: float, previous: float) -> float | None:
    if previous <= 0:
        return None if current == 0 else 100.0
    return round(((current - previous) / previous) * 100.0, 1)


def _fetch_store_letterhead(actor_id: str) -> dict[str, Any]:
    rows = db.query(
        """
        SELECT key, value
        FROM public.store_settings
        WHERE key = ANY(%s)
        """,
        (["store_identity", "whatsapp_support", "currency"],),
        actor_id=actor_id,
    )
    settings_map = {str(r["key"]): r.get("value") for r in rows}
    identity = settings_map.get("store_identity") if isinstance(settings_map.get("store_identity"), dict) else {}
    support = settings_map.get("whatsapp_support") if isinstance(settings_map.get("whatsapp_support"), dict) else {}
    currency = settings_map.get("currency") if isinstance(settings_map.get("currency"), dict) else {}

    website = str(identity.get("website") or "https://shanza.ye").strip()
    return {
        "name_ar": str(identity.get("name_ar") or "متجر شانزا | SHANZA"),
        "name_en": str(identity.get("name_en") or "SHANZA Store"),
        "tagline": str(identity.get("tagline") or "للتسوق الإلكتروني والبيع بالتجزئة والجملة"),
        "address": str(identity.get("address") or "الجمهورية اليمنية — صنعاء"),
        "website": website,
        "website_host": website.removeprefix("https://").removeprefix("http://").strip("/"),
        "whatsapp_phone": str(support.get("phone") or "967733271647"),
        "currency_ar": str(currency.get("ar") or "ر.ي"),
        "currency_en": str(currency.get("en") or "YER"),
        "logo_url": "/static/logos/shanza-splash-logo.png",
    }


def _build_executive_section(
    staff: StaffPrincipal,
    dt_from: datetime,
    dt_to: datetime,
    prev_from: datetime,
    prev_to: datetime,
) -> dict[str, Any]:
    cur = db.query_one(
        """
        SELECT
          COUNT(*)::int AS total_orders,
          COUNT(*) FILTER (WHERE status NOT IN ('cancelled', 'refunded'))::int AS valid_orders,
          COUNT(*) FILTER (WHERE status = 'delivered')::int AS delivered_orders,
          COUNT(*) FILTER (WHERE status = 'cancelled')::int AS cancelled_orders,
          COUNT(*) FILTER (WHERE status = 'refunded')::int AS refunded_orders,
          COUNT(*) FILTER (WHERE status = 'pending')::int AS pending_orders,
          COUNT(*) FILTER (WHERE payment_status = 'awaiting_verification')::int AS awaiting_verification,
          COALESCE(SUM(total) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0) AS gross_revenue,
          COALESCE(SUM(subtotal) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0) AS subtotal_revenue,
          COALESCE(SUM(shipping_cost) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0) AS shipping_collected,
          COALESCE(SUM(discount) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0) AS discounts_granted,
          COALESCE(SUM(total) FILTER (WHERE status IN ('cancelled', 'refunded')), 0) AS lost_revenue,
          COALESCE(AVG(total) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0) AS avg_order_value
        FROM public.orders
        WHERE created_at >= %s AND created_at <= %s
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    ) or {}

    prev = db.query_one(
        """
        SELECT
          COUNT(*)::int AS total_orders,
          COALESCE(SUM(total) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0) AS gross_revenue,
          COALESCE(AVG(total) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0) AS avg_order_value
        FROM public.orders
        WHERE created_at >= %s AND created_at < %s
        """,
        (prev_from, prev_to),
        actor_id=staff.id,
    ) or {}

    cur_rev = float(cur.get("gross_revenue") or 0)
    prev_rev = float(prev.get("gross_revenue") or 0)
    cur_orders = int(cur.get("total_orders") or 0)
    prev_orders = int(prev.get("total_orders") or 0)
    cur_aov = float(cur.get("avg_order_value") or 0)
    prev_aov = float(prev.get("avg_order_value") or 0)
    delivered = int(cur.get("delivered_orders") or 0)

    out: dict[str, Any] = {
        "total_orders": cur_orders,
        "valid_orders": int(cur.get("valid_orders") or 0),
        "delivered_orders": delivered,
        "cancelled_orders": int(cur.get("cancelled_orders") or 0),
        "refunded_orders": int(cur.get("refunded_orders") or 0),
        "pending_orders": int(cur.get("pending_orders") or 0),
        "awaiting_verification": int(cur.get("awaiting_verification") or 0),
        "gross_revenue": round(cur_rev, 2),
        "subtotal_revenue": round(float(cur.get("subtotal_revenue") or 0), 2),
        "shipping_collected": round(float(cur.get("shipping_collected") or 0), 2),
        "discounts_granted": round(float(cur.get("discounts_granted") or 0), 2),
        "lost_revenue": round(float(cur.get("lost_revenue") or 0), 2),
        "avg_order_value": round(cur_aov, 2),
        "delivery_rate_pct": round((delivered / cur_orders) * 100.0, 1) if cur_orders > 0 else 0.0,
        "revenue_growth_pct": _pct_delta(cur_rev, prev_rev),
        "orders_growth_pct": _pct_delta(float(cur_orders), float(prev_orders)),
        "aov_growth_pct": _pct_delta(cur_aov, prev_aov),
        "profit_visible": False,
    }

    if staff.can("dashboard.profit"):
        profit_row = db.query_one(
            """
            SELECT
              COALESCE(SUM(COALESCE(p.cost_price, 0) * oi.quantity), 0) AS total_cogs,
              COALESCE(SUM((oi.price - COALESCE(p.cost_price, 0)) * oi.quantity), 0) AS estimated_profit
            FROM public.order_items oi
            JOIN public.orders o ON o.id = oi.order_id
            LEFT JOIN public.products p ON p.id = oi.product_id
            WHERE o.created_at >= %s AND o.created_at <= %s
              AND o.status NOT IN ('cancelled', 'refunded')
            """,
            (dt_from, dt_to),
            actor_id=staff.id,
        ) or {}
        est_profit = float(profit_row.get("estimated_profit") or 0)
        cogs = float(profit_row.get("total_cogs") or 0)
        out["profit_visible"] = True
        out["total_cogs"] = round(cogs, 2)
        out["estimated_profit"] = round(est_profit, 2)
        out["profit_margin_pct"] = round((est_profit / cur_rev) * 100.0, 1) if cur_rev > 0 else 0.0

    daily_rows = db.query(
        """
        SELECT
          to_char(date_trunc('day', created_at AT TIME ZONE 'Asia/Aden'), 'YYYY-MM-DD') AS day,
          COUNT(*)::int AS orders_count,
          COALESCE(SUM(total) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0) AS revenue
        FROM public.orders
        WHERE created_at >= %s AND created_at <= %s
        GROUP BY 1
        ORDER BY 1 ASC
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    )
    out["daily_trend"] = serialize_rows(daily_rows)
    return out


def _build_orders_section(staff: StaffPrincipal, dt_from: datetime, dt_to: datetime) -> dict[str, Any]:
    by_status = db.query(
        """
        SELECT
          status,
          COUNT(*)::int AS orders_count,
          COALESCE(SUM(total), 0) AS total_amount
        FROM public.orders
        WHERE created_at >= %s AND created_at <= %s
        GROUP BY status
        ORDER BY orders_count DESC
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    )
    by_channel = db.query(
        """
        SELECT
          COALESCE(source, 'app') AS source,
          COUNT(*)::int AS orders_count,
          COALESCE(SUM(total) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0) AS revenue
        FROM public.orders
        WHERE created_at >= %s AND created_at <= %s
        GROUP BY 1
        ORDER BY orders_count DESC
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    )
    top_orders = db.query(
        """
        SELECT
          o.order_number, o.status, o.payment_status, o.payment_method,
          o.source, o.total, o.created_at,
          COALESCE(NULLIF(o.shipping_address->>'city', ''), 'غير محدد') AS governorate,
          COALESCE(o.shipping_address->>'full_name', p.full_name, 'عميل نقدي') AS customer_name
        FROM public.orders o
        LEFT JOIN public.profiles p ON p.id = o.user_id
        WHERE o.created_at >= %s AND o.created_at <= %s
        ORDER BY o.total DESC, o.created_at DESC
        LIMIT 12
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    )
    return {
        "by_status": serialize_rows(by_status),
        "by_channel": serialize_rows(by_channel),
        "top_orders": serialize_rows(top_orders),
    }


def _build_payments_section(staff: StaffPrincipal, dt_from: datetime, dt_to: datetime) -> dict[str, Any]:
    by_method = db.query(
        """
        SELECT
          payment_method,
          COUNT(*)::int AS orders_count,
          COALESCE(SUM(total) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0) AS revenue,
          COUNT(*) FILTER (WHERE payment_status = 'paid')::int AS paid_count,
          COUNT(*) FILTER (WHERE payment_status = 'awaiting_verification')::int AS awaiting_count
        FROM public.orders
        WHERE created_at >= %s AND created_at <= %s
        GROUP BY payment_method
        ORDER BY revenue DESC, orders_count DESC
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    )
    by_status = db.query(
        """
        SELECT
          payment_status,
          COUNT(*)::int AS count,
          COALESCE(SUM(total), 0) AS amount
        FROM public.orders
        WHERE created_at >= %s AND created_at <= %s
        GROUP BY payment_status
        ORDER BY count DESC
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    )
    accounts = db.query(
        """
        SELECT method_code, name_ar, name_en, account_name, account_number, is_active, requires_receipt
        FROM public.payment_accounts
        ORDER BY sort_order ASC, method_code ASC
        """,
        actor_id=staff.id,
    )
    return {
        "by_method": serialize_rows(by_method),
        "by_status": serialize_rows(by_status),
        "accounts": serialize_rows(accounts),
        "active_accounts_count": sum(1 for a in accounts if a.get("is_active")),
    }


def _build_shipping_section(staff: StaffPrincipal, dt_from: datetime, dt_to: datetime) -> dict[str, Any]:
    by_governorate = db.query(
        """
        SELECT
          COALESCE(NULLIF(shipping_address->>'city', ''), 'غير محدد') AS governorate,
          COUNT(*)::int AS orders_count,
          COUNT(*) FILTER (WHERE status = 'delivered')::int AS delivered_count,
          COALESCE(SUM(total) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0) AS revenue,
          COALESCE(SUM(shipping_cost) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0) AS shipping_collected
        FROM public.orders
        WHERE created_at >= %s AND created_at <= %s
        GROUP BY 1
        ORDER BY revenue DESC, orders_count DESC
        LIMIT 25
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    )
    zones_summary = db.query_one(
        """
        SELECT
          COUNT(*)::int AS total_zones,
          COUNT(*) FILTER (WHERE is_active = true)::int AS active_zones,
          COUNT(DISTINCT governorate) FILTER (WHERE is_active = true)::int AS covered_governorates,
          COALESCE(AVG(shipping_fee) FILTER (WHERE is_active = true), 0) AS avg_shipping_fee,
          COALESCE(MIN(estimated_days_min) FILTER (WHERE is_active = true), 0) AS min_days,
          COALESCE(MAX(estimated_days_max) FILTER (WHERE is_active = true), 0) AS max_days
        FROM public.shipping_zones
        """,
        actor_id=staff.id,
    ) or {}
    return {
        "by_governorate": serialize_rows(by_governorate),
        "zones_summary": serialize_value(zones_summary),
    }


def _build_catalog_section(staff: StaffPrincipal, dt_from: datetime, dt_to: datetime) -> dict[str, Any]:
    include_profit = staff.can("dashboard.profit")
    summary = db.query_one(
        """
        SELECT
          COUNT(*)::int AS total_products,
          COUNT(*) FILTER (WHERE is_active = true)::int AS active_products,
          COUNT(*) FILTER (WHERE is_featured = true AND is_active = true)::int AS featured_products,
          COUNT(*) FILTER (WHERE is_yemeni = true AND is_active = true)::int AS yemeni_products,
          (SELECT COUNT(*)::int FROM public.product_variations WHERE is_active = true) AS active_variations,
          (SELECT COUNT(*)::int FROM public.categories WHERE is_active = true) AS active_categories,
          (SELECT COUNT(*)::int FROM public.brands WHERE is_active = true) AS active_brands
        FROM public.products
        """,
        actor_id=staff.id,
    ) or {}

    cost_select = (
        ", p.cost_price, COALESCE(SUM(CASE WHEN o.id IS NOT NULL THEN (oi.price - COALESCE(p.cost_price, 0)) * oi.quantity ELSE 0 END), 0) AS est_profit"
        if include_profit
        else ""
    )
    top_products = db.query(
        f"""
        SELECT
          p.id, p.name, p.name_ar, p.sku, p.price, p.sale_price, p.stock, p.rating,
          c.name_ar AS category_name_ar, c.name AS category_name,
          b.name_ar AS brand_name_ar, b.name AS brand_name,
          COALESCE(SUM(CASE WHEN o.id IS NOT NULL THEN oi.quantity ELSE 0 END), 0)::int AS units_sold,
          COALESCE(SUM(CASE WHEN o.id IS NOT NULL THEN oi.price * oi.quantity ELSE 0 END), 0) AS gross_sales
          {cost_select}
        FROM public.products p
        LEFT JOIN public.categories c ON c.id = p.category_id
        LEFT JOIN public.brands b ON b.id = p.brand_id
        LEFT JOIN public.order_items oi ON oi.product_id = p.id
        LEFT JOIN public.orders o
          ON o.id = oi.order_id
         AND o.status NOT IN ('cancelled', 'refunded')
         AND o.created_at >= %s
         AND o.created_at <= %s
        GROUP BY p.id, c.name_ar, c.name, b.name_ar, b.name
        ORDER BY units_sold DESC, gross_sales DESC, p.created_at DESC
        LIMIT 15
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    )

    by_category = db.query(
        """
        SELECT
          c.id, COALESCE(c.name_ar, c.name) AS category_name,
          COUNT(DISTINCT p.id)::int AS products_count,
          COALESCE(SUM(CASE WHEN o.id IS NOT NULL THEN oi.quantity ELSE 0 END), 0)::int AS units_sold,
          COALESCE(SUM(CASE WHEN o.id IS NOT NULL THEN oi.price * oi.quantity ELSE 0 END), 0) AS revenue
        FROM public.categories c
        LEFT JOIN public.products p ON p.category_id = c.id
        LEFT JOIN public.order_items oi ON oi.product_id = p.id
        LEFT JOIN public.orders o
          ON o.id = oi.order_id
         AND o.status NOT IN ('cancelled', 'refunded')
         AND o.created_at >= %s
         AND o.created_at <= %s
        GROUP BY c.id, c.name_ar, c.name
        ORDER BY revenue DESC, products_count DESC
        LIMIT 15
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    )

    by_brand = db.query(
        """
        SELECT
          b.id, COALESCE(b.name_ar, b.name) AS brand_name,
          COUNT(DISTINCT p.id)::int AS products_count,
          COALESCE(SUM(CASE WHEN o.id IS NOT NULL THEN oi.quantity ELSE 0 END), 0)::int AS units_sold,
          COALESCE(SUM(CASE WHEN o.id IS NOT NULL THEN oi.price * oi.quantity ELSE 0 END), 0) AS revenue
        FROM public.brands b
        LEFT JOIN public.products p ON p.brand_id = b.id
        LEFT JOIN public.order_items oi ON oi.product_id = p.id
        LEFT JOIN public.orders o
          ON o.id = oi.order_id
         AND o.status NOT IN ('cancelled', 'refunded')
         AND o.created_at >= %s
         AND o.created_at <= %s
        GROUP BY b.id, b.name_ar, b.name
        ORDER BY revenue DESC, products_count DESC
        LIMIT 12
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    )

    suppliers = db.query(
        """
        SELECT
          s.id, s.name, s.store_name, s.phone, s.is_active,
          COUNT(DISTINCT p.id)::int AS products_count,
          COALESCE((SELECT SUM(p2.stock) FROM public.products p2 WHERE p2.supplier_id = s.id), 0)::int AS total_stock,
          COALESCE(SUM(CASE WHEN o.id IS NOT NULL THEN oi.quantity ELSE 0 END), 0)::int AS units_sold,
          COALESCE(SUM(CASE WHEN o.id IS NOT NULL THEN oi.price * oi.quantity ELSE 0 END), 0) AS revenue
        FROM public.suppliers s
        LEFT JOIN public.products p ON p.supplier_id = s.id
        LEFT JOIN public.order_items oi ON oi.product_id = p.id
        LEFT JOIN public.orders o
          ON o.id = oi.order_id
         AND o.status NOT IN ('cancelled', 'refunded')
         AND o.created_at >= %s
         AND o.created_at <= %s
        GROUP BY s.id
        ORDER BY revenue DESC, products_count DESC
        LIMIT 15
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    )

    return {
        "summary": serialize_value(summary),
        "top_products": serialize_rows(top_products),
        "by_category": serialize_rows(by_category),
        "by_brand": serialize_rows(by_brand),
        "suppliers": serialize_rows(suppliers),
    }


def _build_inventory_section(staff: StaffPrincipal, dt_from: datetime, dt_to: datetime) -> dict[str, Any]:
    include_profit = staff.can("dashboard.profit")
    cost_expr = ", COALESCE(SUM(stock * COALESCE(cost_price, 0)), 0) AS total_cost_value" if include_profit else ""
    summary = db.query_one(
        f"""
        SELECT
          COUNT(*)::int AS total_skus,
          COALESCE(SUM(stock), 0)::int AS total_units,
          COUNT(*) FILTER (WHERE is_active = true AND stock <= 0)::int AS out_of_stock_count,
          COUNT(*) FILTER (WHERE is_active = true AND stock > 0 AND stock <= low_stock_threshold)::int AS low_stock_count,
          COALESCE(SUM(stock * COALESCE(sale_price, price)) FILTER (WHERE is_active = true), 0) AS total_retail_value
          {cost_expr}
        FROM public.products
        """,
        actor_id=staff.id,
    ) or {}

    movements_by_reason = db.query(
        """
        SELECT
          reason,
          COUNT(*)::int AS movements_count,
          COALESCE(SUM(change_qty) FILTER (WHERE change_qty > 0), 0)::int AS units_in,
          COALESCE(ABS(SUM(change_qty) FILTER (WHERE change_qty < 0)), 0)::int AS units_out
        FROM public.inventory_movements
        WHERE created_at >= %s AND created_at <= %s
        GROUP BY reason
        ORDER BY movements_count DESC
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    )

    low_stock_alerts = db.query(
        """
        SELECT id, name, name_ar, sku, stock, low_stock_threshold, price
        FROM public.products
        WHERE is_active = true AND stock <= low_stock_threshold
        ORDER BY stock ASC, updated_at DESC
        LIMIT 12
        """,
        actor_id=staff.id,
    )
    return {
        "summary": serialize_value(summary),
        "movements_by_reason": serialize_rows(movements_by_reason),
        "low_stock_alerts": serialize_rows(low_stock_alerts),
    }


def _build_marketing_section(staff: StaffPrincipal, dt_from: datetime, dt_to: datetime) -> dict[str, Any]:
    banners = db.query_one(
        """
        SELECT
          COUNT(*)::int AS total_banners,
          COUNT(*) FILTER (WHERE is_active = true)::int AS active_banners
        FROM public.banners
        """,
        actor_id=staff.id,
    ) or {}

    coupons_summary = db.query_one(
        """
        SELECT
          COUNT(*)::int AS total_coupons,
          COUNT(*) FILTER (WHERE is_active = true)::int AS active_coupons,
          (
            SELECT COUNT(*)::int
            FROM public.coupon_usages cu
            WHERE cu.used_at >= %s AND cu.used_at <= %s
          ) AS period_redemptions,
          (
            SELECT COALESCE(SUM(cu.discount_applied), 0)
            FROM public.coupon_usages cu
            WHERE cu.used_at >= %s AND cu.used_at <= %s
          ) AS period_discount_total
        FROM public.coupons
        """,
        (dt_from, dt_to, dt_from, dt_to),
        actor_id=staff.id,
    ) or {}

    top_coupons = db.query(
        """
        SELECT
          c.code, c.discount_type, c.discount_value, c.used_count, c.usage_limit, c.is_active,
          COUNT(cu.id)::int AS period_uses,
          COALESCE(SUM(cu.discount_applied), 0) AS period_discount
        FROM public.coupons c
        LEFT JOIN public.coupon_usages cu
          ON cu.coupon_id = c.id
         AND cu.used_at >= %s AND cu.used_at <= %s
        GROUP BY c.id
        ORDER BY period_uses DESC, c.used_count DESC
        LIMIT 10
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    )

    flash_sales_list = db.query(
        """
        SELECT
          fs.id, fs.title, fs.starts_at, fs.ends_at, fs.is_active,
          COUNT(fsi.id)::int AS items_count,
          COALESCE(SUM(fsi.sold_count), 0)::int AS units_sold,
          COALESCE(SUM(fsi.sold_count * fsi.flash_price), 0) AS estimated_flash_revenue
        FROM public.flash_sales fs
        LEFT JOIN public.flash_sale_items fsi ON fsi.flash_sale_id = fs.id
        GROUP BY fs.id
        ORDER BY fs.starts_at DESC
        LIMIT 8
        """,
        actor_id=staff.id,
    )

    in_app_summary = db.query_one(
        """
        SELECT
          COUNT(*)::int AS total_campaigns,
          COUNT(*) FILTER (WHERE status = 'active')::int AS active_campaigns,
          COALESCE(SUM(impressions_count), 0)::int AS total_impressions,
          COALESCE(SUM(clicks_count), 0)::int AS total_clicks,
          COALESCE(SUM(dismissals_count), 0)::int AS total_dismissals
        FROM public.in_app_messages
        """,
        actor_id=staff.id,
    ) or {}
    impr = int(in_app_summary.get("total_impressions") or 0)
    clicks = int(in_app_summary.get("total_clicks") or 0)
    in_app_summary["ctr_pct"] = round((clicks / impr) * 100.0, 2) if impr > 0 else 0.0

    return {
        "banners": serialize_value(banners),
        "coupons_summary": serialize_value(coupons_summary),
        "top_coupons": serialize_rows(top_coupons),
        "flash_sales": serialize_rows(flash_sales_list),
        "in_app_messages": serialize_value(in_app_summary),
    }


def _build_customers_section(
    staff: StaffPrincipal,
    dt_from: datetime,
    dt_to: datetime,
    prev_from: datetime,
    prev_to: datetime,
) -> dict[str, Any]:
    summary = db.query_one(
        """
        SELECT
          COUNT(*)::int AS total_customers,
          COUNT(*) FILTER (WHERE created_at >= %s AND created_at <= %s)::int AS new_customers,
          COUNT(*) FILTER (WHERE created_at >= %s AND created_at < %s)::int AS prev_new_customers,
          COUNT(*) FILTER (WHERE is_blocked = true)::int AS blocked_customers,
          (
            SELECT COUNT(*)::int FROM (
              SELECT user_id
              FROM public.orders
              WHERE user_id IS NOT NULL AND status NOT IN ('cancelled', 'refunded')
              GROUP BY user_id
              HAVING COUNT(*) >= 2
            ) rep
          ) AS repeat_buyers_count
        FROM public.profiles
        WHERE role = 'customer'
        """,
        (dt_from, dt_to, prev_from, prev_to),
        actor_id=staff.id,
    ) or {}

    new_c = int(summary.get("new_customers") or 0)
    prev_c = int(summary.get("prev_new_customers") or 0)
    summary["growth_pct"] = _pct_delta(float(new_c), float(prev_c))

    top_customers = db.query(
        """
        SELECT
          p.id, COALESCE(NULLIF(p.full_name, ''), p.email, p.phone, 'عميل') AS full_name,
          p.phone, p.is_blocked,
          COUNT(o.id)::int AS orders_count,
          COALESCE(SUM(o.total) FILTER (WHERE o.status NOT IN ('cancelled', 'refunded')), 0) AS total_spent,
          MAX(o.created_at) AS last_order_at
        FROM public.profiles p
        JOIN public.orders o ON o.user_id = p.id
        WHERE p.role = 'customer'
          AND o.created_at >= %s AND o.created_at <= %s
        GROUP BY p.id
        ORDER BY total_spent DESC, orders_count DESC
        LIMIT 10
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    )
    return {
        "summary": serialize_value(summary),
        "top_customers": serialize_rows(top_customers),
    }


def _build_reviews_section(staff: StaffPrincipal, dt_from: datetime, dt_to: datetime) -> dict[str, Any]:
    summary = db.query_one(
        """
        SELECT
          COUNT(*)::int AS total_reviews,
          COUNT(*) FILTER (WHERE created_at >= %s AND created_at <= %s)::int AS period_reviews,
          COALESCE(ROUND(AVG(rating)::numeric, 2), 0) AS avg_rating,
          COUNT(*) FILTER (WHERE is_verified_purchase = true)::int AS verified_reviews,
          COUNT(*) FILTER (WHERE admin_reply IS NOT NULL AND admin_reply <> '')::int AS replied_reviews,
          COUNT(*) FILTER (WHERE is_hidden = true)::int AS hidden_reviews
        FROM public.reviews
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    ) or {}
    distribution = db.query(
        """
        SELECT rating, COUNT(*)::int AS count
        FROM public.reviews
        GROUP BY rating
        ORDER BY rating DESC
        """,
        actor_id=staff.id,
    )
    return {
        "summary": serialize_value(summary),
        "distribution": serialize_rows(distribution),
    }


def _build_support_section(staff: StaffPrincipal, dt_from: datetime, dt_to: datetime) -> dict[str, Any]:
    summary = db.query_one(
        """
        SELECT
          COUNT(*)::int AS total_conversations,
          COUNT(*) FILTER (WHERE status = 'open')::int AS open_conversations,
          COUNT(*) FILTER (WHERE status = 'pending')::int AS pending_conversations,
          COUNT(*) FILTER (WHERE status IN ('resolved', 'closed'))::int AS resolved_conversations,
          COUNT(*) FILTER (WHERE priority IN ('high', 'urgent') AND status IN ('open', 'pending'))::int AS urgent_open,
          COALESCE(SUM(unread_admin_count), 0)::int AS unread_admin_messages,
          (
            SELECT COUNT(*)::int
            FROM public.chat_messages cm
            WHERE cm.created_at >= %s AND cm.created_at <= %s
          ) AS period_messages_count
        FROM public.support_conversations
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    ) or {}
    return {"summary": serialize_value(summary)}


def _build_notifications_section(staff: StaffPrincipal, dt_from: datetime, dt_to: datetime) -> dict[str, Any]:
    summary = db.query_one(
        """
        SELECT
          (SELECT COUNT(*)::int FROM public.notification_campaigns WHERE created_at >= %s AND created_at <= %s) AS period_campaigns,
          (SELECT COALESCE(SUM(sent_count), 0)::int FROM public.notification_campaigns WHERE created_at >= %s AND created_at <= %s) AS period_sent,
          (SELECT COUNT(*)::int FROM public.device_tokens WHERE is_active = true) AS active_device_tokens,
          (SELECT COUNT(*)::int FROM public.notifications WHERE created_at >= %s AND created_at <= %s) AS period_notifications,
          (SELECT COUNT(*)::int FROM public.notifications WHERE created_at >= %s AND created_at <= %s AND is_read = true) AS period_read_notifications
        """,
        (dt_from, dt_to, dt_from, dt_to, dt_from, dt_to, dt_from, dt_to),
        actor_id=staff.id,
    ) or {}
    return {"summary": serialize_value(summary)}


def _build_governance_section(staff: StaffPrincipal, dt_from: datetime, dt_to: datetime) -> dict[str, Any]:
    data: dict[str, Any] = {}
    if staff.can("staff.read"):
        staff_by_role = db.query(
            """
            SELECT role, COUNT(*)::int AS count, COUNT(*) FILTER (WHERE is_blocked = false)::int AS active_count
            FROM public.profiles
            WHERE role <> 'customer'
            GROUP BY role
            ORDER BY count DESC
            """,
            actor_id=staff.id,
        )
        data["staff_by_role"] = serialize_rows(staff_by_role)
    if staff.can("audit.read"):
        audit_summary = db.query(
            """
            SELECT entity_type, action, COUNT(*)::int AS count
            FROM public.admin_audit_logs
            WHERE created_at >= %s AND created_at <= %s
            GROUP BY entity_type, action
            ORDER BY count DESC
            LIMIT 12
            """,
            (dt_from, dt_to),
            actor_id=staff.id,
        )
        data["audit_summary"] = serialize_rows(audit_summary)
    if staff.can("settings.read"):
        data["infrastructure"] = _collect_storage_and_cache_telemetry(probe_r2=False)
    return data


@router.get("/comprehensive")
def get_comprehensive_report(
    response: Response,
    days: int = Query(default=30, ge=1, le=730),
    from_date: Optional[str] = Query(default=None),
    to_date: Optional[str] = Query(default=None),
    staff: StaffPrincipal = Depends(get_current_staff),
) -> dict[str, Any]:
    """Single-endpoint comprehensive executive report spanning all dashboard modules with strict RBAC."""
    response.headers["Cache-Control"] = "private, no-store"
    dt_from, dt_to, prev_from, prev_to = _parse_report_window(days, from_date, to_date)
    now_iso = datetime.now(timezone.utc).isoformat()
    report_ref = f"REP-SHZ-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M')}"

    sections: dict[str, Any] = {}
    if staff.can("dashboard.read"):
        sections["executive"] = _build_executive_section(staff, dt_from, dt_to, prev_from, prev_to)
    if staff.can("orders.read"):
        sections["orders"] = _build_orders_section(staff, dt_from, dt_to)
    if staff.can("payments.read"):
        sections["payments"] = _build_payments_section(staff, dt_from, dt_to)
    if staff.can("shipping.read"):
        sections["shipping"] = _build_shipping_section(staff, dt_from, dt_to)
    if staff.can("catalog.read"):
        sections["catalog"] = _build_catalog_section(staff, dt_from, dt_to)
    if staff.can("inventory.read"):
        sections["inventory"] = _build_inventory_section(staff, dt_from, dt_to)
    if staff.can("marketing.read"):
        sections["marketing"] = _build_marketing_section(staff, dt_from, dt_to)
    if staff.can("customers.read"):
        sections["customers"] = _build_customers_section(staff, dt_from, dt_to, prev_from, prev_to)
    if staff.can("reviews.read"):
        sections["reviews"] = _build_reviews_section(staff, dt_from, dt_to)
    if staff.can("support.read"):
        sections["support"] = _build_support_section(staff, dt_from, dt_to)
    if staff.can("notifications.read"):
        sections["notifications"] = _build_notifications_section(staff, dt_from, dt_to)
    if staff.can("settings.read") or staff.can("staff.read") or staff.can("audit.read"):
        sections["governance"] = _build_governance_section(staff, dt_from, dt_to)

    return {
        "success": True,
        "report_meta": {
            "report_id": report_ref,
            "generated_at": now_iso,
            "period": {
                "days": days,
                "from": dt_from.isoformat(),
                "to": dt_to.isoformat(),
                "prev_from": prev_from.isoformat(),
                "prev_to": prev_to.isoformat(),
            },
            "prepared_by": {
                "id": staff.id,
                "full_name": staff.full_name,
                "email": staff.email,
                "role": staff.role,
            },
            "permissions": list(staff.permissions),
        },
        "letterhead": _fetch_store_letterhead(staff.id),
        "sections": sections,
    }
