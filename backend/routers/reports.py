"""Unified All-in-One Executive & Multi-Dimension Filtered Reports router for SHANZA Admin Dashboard."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from backend.config import ORDER_STATUSES
from backend.db import db
from backend.helpers import serialize_row, serialize_rows, serialize_value
from backend.routers.settings import _collect_storage_and_cache_telemetry
from backend.security import StaffPrincipal, get_current_staff, require_permission

router = APIRouter(prefix="/api/reports", tags=["Executive Reports"])

_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


@dataclass(frozen=True)
class ReportFilters:
    category_id: str | None = None
    product_id: str | None = None
    supplier_id: str | None = None
    customer_id: str | None = None
    order_status: str | None = None
    order_query: str | None = None
    search_query: str | None = None

    @property
    def has_any(self) -> bool:
        return bool(
            self.category_id
            or self.product_id
            or self.supplier_id
            or self.customer_id
            or self.order_status
            or self.order_query
            or self.search_query
        )

    @property
    def has_item_scope(self) -> bool:
        return bool(self.category_id or self.product_id or self.supplier_id)


def _validate_optional_uuid(raw: Optional[str], field_label: str) -> str | None:
    if raw is None:
        return None
    clean = raw.strip()
    if not clean:
        return None
    if not _UUID_RE.match(clean):
        raise HTTPException(status_code=400, detail=f"صيغة معرّف «{field_label}» غير صالحة")
    return clean


def _parse_report_filters(
    *,
    category_id: Optional[str],
    product_id: Optional[str],
    supplier_id: Optional[str],
    customer_id: Optional[str],
    order_status: Optional[str],
    order_query: Optional[str],
    q: Optional[str] = None,
    staff: StaffPrincipal,
) -> ReportFilters:
    clean_cat = _validate_optional_uuid(category_id, "التصنيف")
    clean_prod = _validate_optional_uuid(product_id, "الصنف / المنتج")
    clean_sup = _validate_optional_uuid(supplier_id, "المورد")
    clean_cust = _validate_optional_uuid(customer_id, "العميل")
    if clean_cust and not staff.can("customers.read"):
        raise HTTPException(status_code=403, detail="ليس لديك صلاحية تصفية التقارير حسب العميل")

    clean_status = order_status.strip().lower() if order_status and order_status.strip() else None
    if clean_status and clean_status not in ORDER_STATUSES:
        raise HTTPException(status_code=400, detail=f"حالة الطلب غير صالحة: {clean_status}")

    clean_order_q = order_query.strip()[:80] if order_query and order_query.strip() else None
    clean_search_q = q.strip()[:100] if q and q.strip() else None
    return ReportFilters(
        category_id=clean_cat,
        product_id=clean_prod,
        supplier_id=clean_sup,
        customer_id=clean_cust,
        order_status=clean_status,
        order_query=clean_order_q,
        search_query=clean_search_q,
    )


def _build_order_conditions(
    filters: ReportFilters,
    *,
    alias: str = "o",
) -> tuple[list[str], list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    if filters.order_status:
        clauses.append(f"{alias}.status = %s")
        params.append(filters.order_status)

    if filters.customer_id:
        clauses.append(f"{alias}.user_id = %s")
        params.append(filters.customer_id)

    if filters.order_query:
        q = filters.order_query
        like = f"%{q}%"
        if _UUID_RE.match(q):
            clauses.append(
                f"({alias}.id = %s::uuid OR {alias}.order_number ILIKE %s OR COALESCE({alias}.tracking_number, '') ILIKE %s)"
            )
            params.extend([q, like, like])
        else:
            clauses.append(
                f"({alias}.order_number ILIKE %s OR COALESCE({alias}.tracking_number, '') ILIKE %s OR COALESCE({alias}.payment_reference, '') ILIKE %s)"
            )
            params.extend([like, like, like])

    if filters.has_item_scope:
        item_sub: list[str] = [f"f_oi.order_id = {alias}.id"]
        if filters.product_id:
            item_sub.append("f_oi.product_id = %s")
            params.append(filters.product_id)
        if filters.category_id:
            item_sub.append("f_p.category_id = %s")
            params.append(filters.category_id)
        if filters.supplier_id:
            item_sub.append("f_p.supplier_id = %s")
            params.append(filters.supplier_id)
        clauses.append(
            f"""EXISTS (
              SELECT 1
              FROM public.order_items f_oi
              LEFT JOIN public.products f_p ON f_p.id = f_oi.product_id
              WHERE {' AND '.join(item_sub)}
            )"""
        )

    if filters.search_query:
        like = f"%{filters.search_query}%"
        clauses.append(
            f"""(
              {alias}.order_number ILIKE %s
              OR COALESCE({alias}.tracking_number, '') ILIKE %s
              OR COALESCE({alias}.payment_reference, '') ILIKE %s
              OR COALESCE({alias}.shipping_address->>'full_name', '') ILIKE %s
              OR COALESCE({alias}.shipping_address->>'phone', '') ILIKE %s
              OR COALESCE({alias}.shipping_address->>'city', '') ILIKE %s
              OR EXISTS (
                SELECT 1
                FROM public.order_items s_oi
                LEFT JOIN public.products s_p ON s_p.id = s_oi.product_id
                LEFT JOIN public.categories s_c ON s_c.id = s_p.category_id
                LEFT JOIN public.suppliers s_s ON s_s.id = s_p.supplier_id
                WHERE s_oi.order_id = {alias}.id
                  AND (
                    COALESCE(s_p.name_ar, '') ILIKE %s
                    OR COALESCE(s_p.name, '') ILIKE %s
                    OR COALESCE(s_oi.product_name, '') ILIKE %s
                    OR COALESCE(s_p.sku, '') ILIKE %s
                    OR COALESCE(s_c.name_ar, '') ILIKE %s
                    OR COALESCE(s_c.name, '') ILIKE %s
                    OR COALESCE(s_s.name, '') ILIKE %s
                    OR COALESCE(s_s.store_name, '') ILIKE %s
                  )
              )
            )"""
        )
        params.extend([like] * 14)

    return clauses, params


def _build_item_conditions(
    filters: ReportFilters,
    *,
    oi_alias: str = "oi",
    p_alias: str = "p",
) -> tuple[list[str], list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if filters.product_id:
        clauses.append(f"{oi_alias}.product_id = %s")
        params.append(filters.product_id)
    if filters.category_id:
        clauses.append(f"{p_alias}.category_id = %s")
        params.append(filters.category_id)
    if filters.supplier_id:
        clauses.append(f"{p_alias}.supplier_id = %s")
        params.append(filters.supplier_id)
    return clauses, params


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


def _resolve_active_filter_labels(staff: StaffPrincipal, filters: ReportFilters) -> dict[str, Any]:
    labels: dict[str, Any] = {
        "has_filters": filters.has_any,
        "category_id": filters.category_id,
        "category_name": None,
        "product_id": filters.product_id,
        "product_name": None,
        "supplier_id": filters.supplier_id,
        "supplier_name": None,
        "customer_id": filters.customer_id,
        "customer_name": None,
        "order_status": filters.order_status,
        "order_query": filters.order_query,
        "q": filters.search_query,
    }
    if filters.category_id:
        row = db.query_one("SELECT name, name_ar FROM public.categories WHERE id = %s", (filters.category_id,), actor_id=staff.id)
        if row:
            labels["category_name"] = row.get("name_ar") or row.get("name")
    if filters.product_id:
        row = db.query_one("SELECT name, name_ar, sku FROM public.products WHERE id = %s", (filters.product_id,), actor_id=staff.id)
        if row:
            sku = f" ({row['sku']})" if row.get("sku") else ""
            labels["product_name"] = f"{row.get('name_ar') or row.get('name')}{sku}"
    if filters.supplier_id:
        row = db.query_one("SELECT name, store_name FROM public.suppliers WHERE id = %s", (filters.supplier_id,), actor_id=staff.id)
        if row:
            labels["supplier_name"] = f"{row.get('name')} — {row.get('store_name')}" if row.get("store_name") else row.get("name")
    if filters.customer_id and staff.can("customers.read"):
        row = db.query_one("SELECT full_name, phone, email FROM public.profiles WHERE id = %s", (filters.customer_id,), actor_id=staff.id)
        if row:
            labels["customer_name"] = row.get("full_name") or row.get("phone") or row.get("email")
    return labels


def _build_executive_section(
    staff: StaffPrincipal,
    dt_from: datetime,
    dt_to: datetime,
    prev_from: datetime,
    prev_to: datetime,
    filters: ReportFilters,
) -> dict[str, Any]:
    ord_clauses, ord_params = _build_order_conditions(filters, alias="o")
    where_cur = " AND ".join(["o.created_at >= %s", "o.created_at <= %s", *ord_clauses])
    where_prev = " AND ".join(["o.created_at >= %s", "o.created_at < %s", *ord_clauses])

    cur = db.query_one(
        f"""
        SELECT
          COUNT(*)::int AS total_orders,
          COUNT(*) FILTER (WHERE o.status NOT IN ('cancelled', 'refunded'))::int AS valid_orders,
          COUNT(*) FILTER (WHERE o.status = 'delivered')::int AS delivered_orders,
          COUNT(*) FILTER (WHERE o.status = 'cancelled')::int AS cancelled_orders,
          COUNT(*) FILTER (WHERE o.status = 'refunded')::int AS refunded_orders,
          COUNT(*) FILTER (WHERE o.status = 'pending')::int AS pending_orders,
          COUNT(*) FILTER (WHERE o.payment_status = 'awaiting_verification')::int AS awaiting_verification,
          COALESCE(SUM(o.total) FILTER (WHERE o.status NOT IN ('cancelled', 'refunded')), 0) AS gross_revenue,
          COALESCE(SUM(o.subtotal) FILTER (WHERE o.status NOT IN ('cancelled', 'refunded')), 0) AS subtotal_revenue,
          COALESCE(SUM(o.shipping_cost) FILTER (WHERE o.status NOT IN ('cancelled', 'refunded')), 0) AS shipping_collected,
          COALESCE(SUM(o.discount) FILTER (WHERE o.status NOT IN ('cancelled', 'refunded')), 0) AS discounts_granted,
          COALESCE(SUM(o.total) FILTER (WHERE o.status IN ('cancelled', 'refunded')), 0) AS lost_revenue,
          COALESCE(AVG(o.total) FILTER (WHERE o.status NOT IN ('cancelled', 'refunded')), 0) AS avg_order_value
        FROM public.orders o
        WHERE {where_cur}
        """,
        (dt_from, dt_to, *ord_params),
        actor_id=staff.id,
    ) or {}

    prev = db.query_one(
        f"""
        SELECT
          COUNT(*)::int AS total_orders,
          COALESCE(SUM(o.total) FILTER (WHERE o.status NOT IN ('cancelled', 'refunded')), 0) AS gross_revenue,
          COALESCE(AVG(o.total) FILTER (WHERE o.status NOT IN ('cancelled', 'refunded')), 0) AS avg_order_value
        FROM public.orders o
        WHERE {where_prev}
        """,
        (prev_from, prev_to, *ord_params),
        actor_id=staff.id,
    ) or {}

    cur_rev = float(cur.get("gross_revenue") or 0)
    prev_rev = float(prev.get("gross_revenue") or 0)

    # When filtered by Category/Product/Supplier, compute exact item-level revenue for accuracy!
    if filters.has_item_scope:
        item_clauses, item_params = _build_item_conditions(filters, oi_alias="oi", p_alias="p")
        item_where = " AND ".join(["o.created_at >= %s", "o.created_at <= %s", *ord_clauses, *item_clauses])
        item_prev_where = " AND ".join(["o.created_at >= %s", "o.created_at < %s", *ord_clauses, *item_clauses])
        item_cur = db.query_one(
            f"""
            SELECT
              COALESCE(SUM(oi.price * oi.quantity) FILTER (WHERE o.status NOT IN ('cancelled', 'refunded')), 0) AS scoped_rev
            FROM public.order_items oi
            JOIN public.orders o ON o.id = oi.order_id
            LEFT JOIN public.products p ON p.id = oi.product_id
            WHERE {item_where}
            """,
            (dt_from, dt_to, *ord_params, *item_params),
            actor_id=staff.id,
        ) or {}
        item_prev = db.query_one(
            f"""
            SELECT
              COALESCE(SUM(oi.price * oi.quantity) FILTER (WHERE o.status NOT IN ('cancelled', 'refunded')), 0) AS scoped_rev
            FROM public.order_items oi
            JOIN public.orders o ON o.id = oi.order_id
            LEFT JOIN public.products p ON p.id = oi.product_id
            WHERE {item_prev_where}
            """,
            (prev_from, prev_to, *ord_params, *item_params),
            actor_id=staff.id,
        ) or {}
        cur_rev = float(item_cur.get("scoped_rev") or 0)
        prev_rev = float(item_prev.get("scoped_rev") or 0)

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
        "scoped_to_items": filters.has_item_scope,
    }

    if staff.can("dashboard.profit"):
        item_clauses, item_params = _build_item_conditions(filters, oi_alias="oi", p_alias="p")
        profit_where = " AND ".join(
            ["o.created_at >= %s", "o.created_at <= %s", "o.status NOT IN ('cancelled', 'refunded')", *ord_clauses, *item_clauses]
        )
        profit_row = db.query_one(
            f"""
            SELECT
              COALESCE(SUM(COALESCE(p.cost_price, 0) * oi.quantity), 0) AS total_cogs,
              COALESCE(SUM((oi.price - COALESCE(p.cost_price, 0)) * oi.quantity), 0) AS estimated_profit
            FROM public.order_items oi
            JOIN public.orders o ON o.id = oi.order_id
            LEFT JOIN public.products p ON p.id = oi.product_id
            WHERE {profit_where}
            """,
            (dt_from, dt_to, *ord_params, *item_params),
            actor_id=staff.id,
        ) or {}
        est_profit = float(profit_row.get("estimated_profit") or 0)
        cogs = float(profit_row.get("total_cogs") or 0)
        out["profit_visible"] = True
        out["total_cogs"] = round(cogs, 2)
        out["estimated_profit"] = round(est_profit, 2)
        out["profit_margin_pct"] = round((est_profit / cur_rev) * 100.0, 1) if cur_rev > 0 else 0.0

    daily_rows = db.query(
        f"""
        SELECT
          to_char(date_trunc('day', o.created_at AT TIME ZONE 'Asia/Aden'), 'YYYY-MM-DD') AS day,
          COUNT(*)::int AS orders_count,
          COALESCE(SUM(o.total) FILTER (WHERE o.status NOT IN ('cancelled', 'refunded')), 0) AS revenue
        FROM public.orders o
        WHERE {where_cur}
        GROUP BY 1
        ORDER BY 1 ASC
        """,
        (dt_from, dt_to, *ord_params),
        actor_id=staff.id,
    )
    out["daily_trend"] = serialize_rows(daily_rows)
    return out


def _build_orders_section(
    staff: StaffPrincipal,
    dt_from: datetime,
    dt_to: datetime,
    filters: ReportFilters,
) -> dict[str, Any]:
    ord_clauses, ord_params = _build_order_conditions(filters, alias="o")
    where_sql = " AND ".join(["o.created_at >= %s", "o.created_at <= %s", *ord_clauses])

    by_status = db.query(
        f"""
        SELECT
          o.status,
          COUNT(*)::int AS orders_count,
          COALESCE(SUM(o.total), 0) AS total_amount
        FROM public.orders o
        WHERE {where_sql}
        GROUP BY o.status
        ORDER BY orders_count DESC
        """,
        (dt_from, dt_to, *ord_params),
        actor_id=staff.id,
    )
    by_channel = db.query(
        f"""
        SELECT
          COALESCE(o.source, 'app') AS source,
          COUNT(*)::int AS orders_count,
          COALESCE(SUM(o.total) FILTER (WHERE o.status NOT IN ('cancelled', 'refunded')), 0) AS revenue
        FROM public.orders o
        WHERE {where_sql}
        GROUP BY 1
        ORDER BY orders_count DESC
        """,
        (dt_from, dt_to, *ord_params),
        actor_id=staff.id,
    )
    top_orders = serialize_rows(
        db.query(
            f"""
            SELECT
              o.id::text AS id, o.order_number, o.status, o.payment_status, o.payment_method,
              o.source, o.subtotal, o.shipping_cost, o.discount, o.total, o.tracking_number, o.created_at,
              COALESCE(NULLIF(o.shipping_address->>'city', ''), 'غير محدد') AS governorate,
              COALESCE(o.shipping_address->>'full_name', p.full_name, 'عميل نقدي') AS customer_name,
              COALESCE(o.shipping_address->>'phone', p.phone, '') AS customer_phone
            FROM public.orders o
            LEFT JOIN public.profiles p ON p.id = o.user_id
            WHERE {where_sql}
            ORDER BY o.total DESC, o.created_at DESC
            LIMIT 25
            """,
            (dt_from, dt_to, *ord_params),
            actor_id=staff.id,
        )
    )
    order_ids = [r["id"] for r in top_orders if r.get("id")]
    items_by_order: dict[str, list[dict[str, Any]]] = {}
    if order_ids:
        item_rows = serialize_rows(
            db.query(
                """
                SELECT
                  oi.order_id::text AS order_id,
                  oi.product_id::text AS product_id,
                  COALESCE(p.name_ar, p.name, oi.product_name) AS product_name,
                  COALESCE(pv.sku, p.sku, '') AS sku,
                  oi.quantity,
                  oi.price AS unit_price,
                  (oi.price * oi.quantity) AS line_total,
                  oi.selected_attributes,
                  p.supplier_id::text AS supplier_id,
                  s.name AS supplier_name,
                  s.store_name AS supplier_store_name,
                  s.phone AS supplier_phone,
                  s.store_address AS supplier_store_address
                FROM public.order_items oi
                LEFT JOIN public.products p ON p.id = oi.product_id
                LEFT JOIN public.product_variations pv ON pv.id = oi.variation_id
                LEFT JOIN public.suppliers s ON s.id = p.supplier_id
                WHERE oi.order_id = ANY(%s::uuid[])
                ORDER BY oi.created_at ASC
                """,
                (order_ids,),
                actor_id=staff.id,
            )
        )
        for item in item_rows:
            oid = str(item.get("order_id") or "")
            if oid:
                items_by_order.setdefault(oid, []).append(item)
    for ord_row in top_orders:
        ord_row["items"] = items_by_order.get(str(ord_row.get("id") or ""), [])
    return {
        "by_status": serialize_rows(by_status),
        "by_channel": serialize_rows(by_channel),
        "top_orders": top_orders,
    }


def _build_payments_section(
    staff: StaffPrincipal,
    dt_from: datetime,
    dt_to: datetime,
    filters: ReportFilters,
) -> dict[str, Any]:
    ord_clauses, ord_params = _build_order_conditions(filters, alias="o")
    where_sql = " AND ".join(["o.created_at >= %s", "o.created_at <= %s", *ord_clauses])

    by_method = db.query(
        f"""
        SELECT
          o.payment_method,
          COUNT(*)::int AS orders_count,
          COALESCE(SUM(o.total) FILTER (WHERE o.status NOT IN ('cancelled', 'refunded')), 0) AS revenue,
          COUNT(*) FILTER (WHERE o.payment_status = 'paid')::int AS paid_count,
          COUNT(*) FILTER (WHERE o.payment_status = 'awaiting_verification')::int AS awaiting_count
        FROM public.orders o
        WHERE {where_sql}
        GROUP BY o.payment_method
        ORDER BY revenue DESC, orders_count DESC
        """,
        (dt_from, dt_to, *ord_params),
        actor_id=staff.id,
    )
    by_status = db.query(
        f"""
        SELECT
          o.payment_status,
          COUNT(*)::int AS count,
          COALESCE(SUM(o.total), 0) AS amount
        FROM public.orders o
        WHERE {where_sql}
        GROUP BY o.payment_status
        ORDER BY count DESC
        """,
        (dt_from, dt_to, *ord_params),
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


def _build_shipping_section(
    staff: StaffPrincipal,
    dt_from: datetime,
    dt_to: datetime,
    filters: ReportFilters,
) -> dict[str, Any]:
    ord_clauses, ord_params = _build_order_conditions(filters, alias="o")
    where_sql = " AND ".join(["o.created_at >= %s", "o.created_at <= %s", *ord_clauses])

    by_governorate = db.query(
        f"""
        SELECT
          COALESCE(NULLIF(o.shipping_address->>'city', ''), 'غير محدد') AS governorate,
          COUNT(*)::int AS orders_count,
          COUNT(*) FILTER (WHERE o.status = 'delivered')::int AS delivered_count,
          COALESCE(SUM(o.total) FILTER (WHERE o.status NOT IN ('cancelled', 'refunded')), 0) AS revenue,
          COALESCE(SUM(o.shipping_cost) FILTER (WHERE o.status NOT IN ('cancelled', 'refunded')), 0) AS shipping_collected
        FROM public.orders o
        WHERE {where_sql}
        GROUP BY 1
        ORDER BY revenue DESC, orders_count DESC
        LIMIT 25
        """,
        (dt_from, dt_to, *ord_params),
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


def _build_drivers_section(
    staff: StaffPrincipal,
    dt_from: datetime,
    dt_to: datetime,
) -> dict[str, Any]:
    db.ensure_drivers_schema()
    cod_expr = "(CASE WHEN o.payment_method = 'cash' THEN COALESCE(NULLIF(o.cod_amount, 0), o.total, 0) ELSE 0 END)"
    by_driver = db.query(
        f"""
        WITH period_stats AS (
          SELECT
            o.driver_id,
            COUNT(*)::int AS delivered_orders,
            COUNT(*) FILTER (WHERE o.payment_method = 'cash')::int AS cod_orders,
            COALESCE(SUM(o.shipping_cost), 0)::numeric(12,2) AS shipping_fees,
            COALESCE(SUM(o.driver_delivery_fee), 0)::numeric(12,2) AS driver_earnings,
            COALESCE(SUM(o.platform_delivery_fee), 0)::numeric(12,2) AS platform_share,
            COALESCE(SUM({cod_expr}), 0)::numeric(12,2) AS cod_collected
          FROM public.orders o
          WHERE o.driver_id IS NOT NULL
            AND o.status = 'delivered'
            AND COALESCE(o.delivered_at, o.updated_at, o.created_at) >= %s
            AND COALESCE(o.delivered_at, o.updated_at, o.created_at) <= %s
          GROUP BY o.driver_id
        ),
        unsettled AS (
          SELECT
            o.driver_id,
            COUNT(*)::int AS unsettled_orders,
            COALESCE(SUM({cod_expr}), 0)::numeric(12,2) AS unsettled_cod_cashbox,
            COALESCE(SUM(o.driver_delivery_fee), 0)::numeric(12,2) AS unsettled_driver_earnings
          FROM public.orders o
          WHERE o.driver_id IS NOT NULL
            AND o.status = 'delivered'
            AND COALESCE(o.driver_settled, false) = false
          GROUP BY o.driver_id
        )
        SELECT
          d.id,
          d.code,
          d.full_name,
          d.phone,
          d.vehicle_type,
          d.governorate,
          d.is_active,
          COALESCE(ps.delivered_orders, 0)::int AS delivered_orders,
          COALESCE(ps.cod_orders, 0)::int AS cod_orders,
          COALESCE(ps.shipping_fees, 0)::numeric(12,2) AS shipping_fees,
          COALESCE(ps.driver_earnings, 0)::numeric(12,2) AS driver_earnings,
          COALESCE(ps.platform_share, 0)::numeric(12,2) AS platform_share,
          COALESCE(ps.cod_collected, 0)::numeric(12,2) AS cod_collected,
          COALESCE(u.unsettled_orders, 0)::int AS unsettled_orders,
          COALESCE(u.unsettled_cod_cashbox, 0)::numeric(12,2) AS unsettled_cod_cashbox,
          COALESCE(u.unsettled_driver_earnings, 0)::numeric(12,2) AS unsettled_driver_earnings,
          (COALESCE(u.unsettled_cod_cashbox, 0) - COALESCE(u.unsettled_driver_earnings, 0))::numeric(12,2) AS unsettled_net_to_admin
        FROM public.delivery_drivers d
        LEFT JOIN period_stats ps ON ps.driver_id = d.id
        LEFT JOIN unsettled u ON u.driver_id = d.id
        ORDER BY COALESCE(ps.delivered_orders, 0) DESC, COALESCE(u.unsettled_cod_cashbox, 0) DESC, d.full_name ASC
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    )
    rows = serialize_rows(by_driver)
    settlements_summary = db.query_one(
        """
        SELECT
          COUNT(*)::int AS settlements_count,
          COALESCE(SUM(cod_collected_total), 0)::numeric(12,2) AS settled_cod_total,
          COALESCE(SUM(driver_earnings_total), 0)::numeric(12,2) AS settled_driver_earnings,
          COALESCE(SUM(platform_share_total), 0)::numeric(12,2) AS settled_platform_share,
          COALESCE(SUM(actual_cash_received), 0)::numeric(12,2) AS actual_cash_received
        FROM public.driver_settlements
        WHERE settled_at >= %s AND settled_at <= %s
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    ) or {}
    return {
        "summary": {
            "total_drivers": len(rows),
            "active_drivers": sum(1 for r in rows if r.get("is_active")),
            "delivered_orders": sum(int(r.get("delivered_orders") or 0) for r in rows),
            "shipping_fees": round(sum(float(r.get("shipping_fees") or 0) for r in rows), 2),
            "driver_earnings": round(sum(float(r.get("driver_earnings") or 0) for r in rows), 2),
            "platform_share": round(sum(float(r.get("platform_share") or 0) for r in rows), 2),
            "cod_collected": round(sum(float(r.get("cod_collected") or 0) for r in rows), 2),
            "unsettled_cod_cashbox": round(sum(float(r.get("unsettled_cod_cashbox") or 0) for r in rows), 2),
            "unsettled_driver_earnings": round(sum(float(r.get("unsettled_driver_earnings") or 0) for r in rows), 2),
            "unsettled_net_to_admin": round(sum(float(r.get("unsettled_net_to_admin") or 0) for r in rows), 2),
            **serialize_value(settlements_summary),
        },
        "by_driver": rows,
    }


def _build_catalog_section(
    staff: StaffPrincipal,
    dt_from: datetime,
    dt_to: datetime,
    filters: ReportFilters,
) -> dict[str, Any]:
    include_profit = staff.can("dashboard.profit")
    prod_clauses: list[str] = []
    prod_params: list[Any] = []
    if filters.category_id:
        prod_clauses.append("p.category_id = %s")
        prod_params.append(filters.category_id)
    if filters.product_id:
        prod_clauses.append("p.id = %s")
        prod_params.append(filters.product_id)
    if filters.supplier_id:
        prod_clauses.append("p.supplier_id = %s")
        prod_params.append(filters.supplier_id)
    prod_where_sql = f"WHERE {' AND '.join(prod_clauses)}" if prod_clauses else ""

    summary = db.query_one(
        f"""
        SELECT
          COUNT(*)::int AS total_products,
          COUNT(*) FILTER (WHERE p.is_active = true)::int AS active_products,
          COUNT(*) FILTER (WHERE p.is_featured = true AND p.is_active = true)::int AS featured_products,
          COUNT(*) FILTER (WHERE p.is_yemeni = true AND p.is_active = true)::int AS yemeni_products,
          (SELECT COUNT(*)::int FROM public.product_variations WHERE is_active = true) AS active_variations,
          (SELECT COUNT(*)::int FROM public.categories WHERE is_active = true) AS active_categories,
          (SELECT COUNT(*)::int FROM public.brands WHERE is_active = true) AS active_brands
        FROM public.products p
        {prod_where_sql}
        """,
        tuple(prod_params) if prod_params else None,
        actor_id=staff.id,
    ) or {}

    ord_clauses, ord_params = _build_order_conditions(filters, alias="o")
    extra_ord_sql = f"AND {' AND '.join(ord_clauses)}" if ord_clauses else ""
    valid_status_clause = (
        ""
        if filters.order_status in ("cancelled", "refunded")
        else "AND o.status NOT IN ('cancelled', 'refunded')"
    )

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
          s.name AS supplier_name,
          COALESCE(SUM(CASE WHEN o.id IS NOT NULL THEN oi.quantity ELSE 0 END), 0)::int AS units_sold,
          COALESCE(SUM(CASE WHEN o.id IS NOT NULL THEN oi.price * oi.quantity ELSE 0 END), 0) AS gross_sales
          {cost_select}
        FROM public.products p
        LEFT JOIN public.categories c ON c.id = p.category_id
        LEFT JOIN public.brands b ON b.id = p.brand_id
        LEFT JOIN public.suppliers s ON s.id = p.supplier_id
        LEFT JOIN public.order_items oi ON oi.product_id = p.id
        LEFT JOIN public.orders o
          ON o.id = oi.order_id
         {valid_status_clause}
         AND o.created_at >= %s
         AND o.created_at <= %s
         {extra_ord_sql}
        {prod_where_sql}
        GROUP BY p.id, c.name_ar, c.name, b.name_ar, b.name, s.name
        ORDER BY units_sold DESC, gross_sales DESC, p.created_at DESC
        LIMIT 20
        """,
        (dt_from, dt_to, *ord_params, *prod_params),
        actor_id=staff.id,
    )

    cat_where = "WHERE c.id = %s" if filters.category_id else ""
    cat_filter_param = [filters.category_id] if filters.category_id else []
    by_category = db.query(
        f"""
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
         {valid_status_clause}
         AND o.created_at >= %s
         AND o.created_at <= %s
         {extra_ord_sql}
        {cat_where}
        GROUP BY c.id, c.name_ar, c.name
        ORDER BY revenue DESC, products_count DESC
        LIMIT 15
        """,
        (dt_from, dt_to, *ord_params, *cat_filter_param),
        actor_id=staff.id,
    )

    by_brand = db.query(
        f"""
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
         {valid_status_clause}
         AND o.created_at >= %s
         AND o.created_at <= %s
         {extra_ord_sql}
        GROUP BY b.id, b.name_ar, b.name
        ORDER BY revenue DESC, products_count DESC
        LIMIT 12
        """,
        (dt_from, dt_to, *ord_params),
        actor_id=staff.id,
    )

    sup_where = "WHERE s.id = %s" if filters.supplier_id else ""
    sup_filter_param = [filters.supplier_id] if filters.supplier_id else []
    suppliers = db.query(
        f"""
        SELECT
          s.id, s.name, s.store_name, s.phone, s.store_address, s.is_active,
          COUNT(DISTINCT p.id)::int AS products_count,
          COALESCE((SELECT SUM(p2.stock) FROM public.products p2 WHERE p2.supplier_id = s.id), 0)::int AS total_stock,
          COALESCE(SUM(CASE WHEN o.id IS NOT NULL THEN oi.quantity ELSE 0 END), 0)::int AS units_sold,
          COALESCE(SUM(CASE WHEN o.id IS NOT NULL THEN oi.price * oi.quantity ELSE 0 END), 0) AS revenue
        FROM public.suppliers s
        LEFT JOIN public.products p ON p.supplier_id = s.id
        LEFT JOIN public.order_items oi ON oi.product_id = p.id
        LEFT JOIN public.orders o
          ON o.id = oi.order_id
         {valid_status_clause}
         AND o.created_at >= %s
         AND o.created_at <= %s
         {extra_ord_sql}
        {sup_where}
        GROUP BY s.id
        ORDER BY revenue DESC, products_count DESC
        LIMIT 20
        """,
        (dt_from, dt_to, *ord_params, *sup_filter_param),
        actor_id=staff.id,
    )

    return {
        "summary": serialize_value(summary),
        "top_products": serialize_rows(top_products),
        "by_category": serialize_rows(by_category),
        "by_brand": serialize_rows(by_brand),
        "suppliers": serialize_rows(suppliers),
    }


def _build_inventory_section(
    staff: StaffPrincipal,
    dt_from: datetime,
    dt_to: datetime,
    filters: ReportFilters,
) -> dict[str, Any]:
    include_profit = staff.can("dashboard.profit")
    cost_expr = ", COALESCE(SUM(p.stock * COALESCE(p.cost_price, 0)), 0) AS total_cost_value" if include_profit else ""
    prod_clauses: list[str] = []
    prod_params: list[Any] = []
    if filters.category_id:
        prod_clauses.append("p.category_id = %s")
        prod_params.append(filters.category_id)
    if filters.product_id:
        prod_clauses.append("p.id = %s")
        prod_params.append(filters.product_id)
    if filters.supplier_id:
        prod_clauses.append("p.supplier_id = %s")
        prod_params.append(filters.supplier_id)
    prod_where = f"WHERE {' AND '.join(prod_clauses)}" if prod_clauses else ""

    summary = db.query_one(
        f"""
        SELECT
          COUNT(*)::int AS total_skus,
          COALESCE(SUM(p.stock), 0)::int AS total_units,
          COUNT(*) FILTER (WHERE p.is_active = true AND p.stock <= 0)::int AS out_of_stock_count,
          COUNT(*) FILTER (WHERE p.is_active = true AND p.stock > 0 AND p.stock <= p.low_stock_threshold)::int AS low_stock_count,
          COALESCE(SUM(p.stock * COALESCE(p.sale_price, p.price)) FILTER (WHERE p.is_active = true), 0) AS total_retail_value
          {cost_expr}
        FROM public.products p
        {prod_where}
        """,
        tuple(prod_params) if prod_params else None,
        actor_id=staff.id,
    ) or {}

    mv_clauses = ["im.created_at >= %s", "im.created_at <= %s", *prod_clauses]
    mv_params: list[Any] = [dt_from, dt_to, *prod_params]
    movements_by_reason = db.query(
        f"""
        SELECT
          im.reason,
          COUNT(*)::int AS movements_count,
          COALESCE(SUM(im.change_qty) FILTER (WHERE im.change_qty > 0), 0)::int AS units_in,
          COALESCE(ABS(SUM(im.change_qty) FILTER (WHERE im.change_qty < 0)), 0)::int AS units_out
        FROM public.inventory_movements im
        LEFT JOIN public.products p ON p.id = im.product_id
        WHERE {' AND '.join(mv_clauses)}
        GROUP BY im.reason
        ORDER BY movements_count DESC
        """,
        tuple(mv_params),
        actor_id=staff.id,
    )

    alert_clauses = ["p.is_active = true", "p.stock <= p.low_stock_threshold", *prod_clauses]
    low_stock_alerts = db.query(
        f"""
        SELECT p.id, p.name, p.name_ar, p.sku, p.stock, p.low_stock_threshold, p.price
        FROM public.products p
        WHERE {' AND '.join(alert_clauses)}
        ORDER BY p.stock ASC, p.updated_at DESC
        LIMIT 12
        """,
        tuple(prod_params) if prod_params else None,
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
    filters: ReportFilters,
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

    ord_clauses, ord_params = _build_order_conditions(filters, alias="o")
    cust_extra = f"AND {' AND '.join(ord_clauses)}" if ord_clauses else ""
    top_customers = db.query(
        f"""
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
          {cust_extra}
        GROUP BY p.id
        ORDER BY total_spent DESC, orders_count DESC
        LIMIT 15
        """,
        (dt_from, dt_to, *ord_params),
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


def _build_filtered_detail_section(
    staff: StaffPrincipal,
    dt_from: datetime,
    dt_to: datetime,
    filters: ReportFilters,
) -> dict[str, Any]:
    """Entity spotlights + full itemized order-line statement across product, category, supplier, customer, status & order."""
    include_profit = staff.can("dashboard.profit")
    include_customers = staff.can("customers.read")

    ord_clauses, ord_params = _build_order_conditions(filters, alias="o")
    item_clauses, item_params = _build_item_conditions(filters, oi_alias="oi", p_alias="p")
    where_items = " AND ".join(["o.created_at >= %s", "o.created_at <= %s", *ord_clauses, *item_clauses])
    all_params = (dt_from, dt_to, *ord_params, *item_params)

    profit_cols = (
        ", COALESCE(p.cost_price, 0) AS unit_cost, ((oi.price - COALESCE(p.cost_price, 0)) * oi.quantity) AS line_profit"
        if include_profit
        else ""
    )
    sum_profit_cols = (
        ", COALESCE(SUM(COALESCE(p.cost_price, 0) * oi.quantity), 0) AS total_cogs, COALESCE(SUM((oi.price - COALESCE(p.cost_price, 0)) * oi.quantity), 0) AS total_profit"
        if include_profit
        else ""
    )

    items_ledger = db.query(
        f"""
        SELECT
          o.id::text AS order_id,
          o.order_number,
          o.status AS order_status,
          o.payment_status,
          o.payment_method,
          o.created_at,
          COALESCE(NULLIF(o.shipping_address->>'city', ''), 'غير محدد') AS governorate,
          COALESCE(o.shipping_address->>'full_name', cust.full_name, 'عميل نقدي') AS customer_name,
          oi.product_id::text AS product_id,
          COALESCE(p.name_ar, p.name, oi.product_name) AS product_name,
          p.sku,
          COALESCE(c.name_ar, c.name, '—') AS category_name,
          p.supplier_id::text AS supplier_id,
          s.name AS supplier_name,
          s.store_name AS supplier_store_name,
          s.phone AS supplier_phone,
          s.store_address AS supplier_store_address,
          oi.quantity,
          oi.price AS unit_price,
          (oi.price * oi.quantity) AS line_total
          {profit_cols}
        FROM public.order_items oi
        JOIN public.orders o ON o.id = oi.order_id
        LEFT JOIN public.products p ON p.id = oi.product_id
        LEFT JOIN public.categories c ON c.id = p.category_id
        LEFT JOIN public.suppliers s ON s.id = p.supplier_id
        LEFT JOIN public.profiles cust ON cust.id = o.user_id
        WHERE {where_items}
        ORDER BY o.created_at DESC, line_total DESC
        LIMIT 80
        """,
        all_params,
        actor_id=staff.id,
    )

    totals = db.query_one(
        f"""
        SELECT
          COUNT(DISTINCT o.id)::int AS matched_orders_count,
          COALESCE(SUM(oi.quantity), 0)::int AS matched_units_sold,
          COALESCE(SUM(oi.price * oi.quantity), 0) AS matched_items_revenue
          {sum_profit_cols}
        FROM public.order_items oi
        JOIN public.orders o ON o.id = oi.order_id
        LEFT JOIN public.products p ON p.id = oi.product_id
        WHERE {where_items}
        """,
        all_params,
        actor_id=staff.id,
    ) or {}

    spotlights: dict[str, Any] = {}
    if filters.category_id:
        cat_spot = db.query_one(
            """
            SELECT
              c.id::text AS id, COALESCE(c.name_ar, c.name) AS name,
              COUNT(DISTINCT p.id)::int AS products_count,
              COALESCE(SUM(p.stock), 0)::int AS total_stock
            FROM public.categories c
            LEFT JOIN public.products p ON p.category_id = c.id
            WHERE c.id = %s
            GROUP BY c.id
            """,
            (filters.category_id,),
            actor_id=staff.id,
        )
        if cat_spot:
            spotlights["category"] = serialize_row(cat_spot)

    if filters.product_id:
        p_cost = ", p.cost_price" if include_profit else ""
        p_spot = db.query_one(
            f"""
            SELECT
              p.id::text AS id, COALESCE(p.name_ar, p.name) AS name, p.sku, p.price, p.sale_price, p.stock, p.rating,
              COALESCE(c.name_ar, c.name, '—') AS category_name,
              p.supplier_id::text AS supplier_id,
              s.name AS supplier_name,
              s.store_name AS supplier_store_name,
              s.phone AS supplier_phone,
              s.store_address AS supplier_store_address
              {p_cost}
            FROM public.products p
            LEFT JOIN public.categories c ON c.id = p.category_id
            LEFT JOIN public.suppliers s ON s.id = p.supplier_id
            WHERE p.id = %s
            """,
            (filters.product_id,),
            actor_id=staff.id,
        )
        if p_spot:
            spotlights["product"] = serialize_row(p_spot)

    if filters.supplier_id:
        sup_spot = db.query_one(
            """
            SELECT
              s.id::text AS id, s.name, s.store_name, s.phone, s.store_address, s.is_active,
              COUNT(DISTINCT p.id)::int AS products_count,
              COALESCE(SUM(p.stock), 0)::int AS total_stock
            FROM public.suppliers s
            LEFT JOIN public.products p ON p.supplier_id = s.id
            WHERE s.id = %s
            GROUP BY s.id
            """,
            (filters.supplier_id,),
            actor_id=staff.id,
        )
        if sup_spot:
            spotlights["supplier"] = serialize_row(sup_spot)

    if filters.customer_id and include_customers:
        cust_spot = db.query_one(
            """
            SELECT
              p.id::text AS id, COALESCE(NULLIF(p.full_name, ''), p.phone, p.email, 'عميل') AS full_name,
              p.phone, p.email, p.is_blocked, p.created_at,
              COUNT(o.id)::int AS lifetime_orders,
              COALESCE(SUM(o.total) FILTER (WHERE o.status NOT IN ('cancelled', 'refunded')), 0) AS lifetime_spent
            FROM public.profiles p
            LEFT JOIN public.orders o ON o.user_id = p.id
            WHERE p.id = %s
            GROUP BY p.id
            """,
            (filters.customer_id,),
            actor_id=staff.id,
        )
        if cust_spot:
            spotlights["customer"] = serialize_row(cust_spot)

    if filters.order_query:
        ord_where = " AND ".join(["1=1", *ord_clauses])
        ord_spot = db.query_one(
            f"""
            SELECT
              o.id::text AS id, o.order_number, o.status, o.payment_status, o.payment_method, o.source,
              o.subtotal, o.shipping_cost, o.discount, o.total, o.coupon_code, o.tracking_number,
              o.assigned_driver_name, o.created_at,
              COALESCE(NULLIF(o.shipping_address->>'city', ''), 'غير محدد') AS governorate,
              COALESCE(o.shipping_address->>'full_name', cust.full_name, 'عميل نقدي') AS customer_name,
              COALESCE(o.shipping_address->>'phone', cust.phone, '') AS customer_phone
            FROM public.orders o
            LEFT JOIN public.profiles cust ON cust.id = o.user_id
            WHERE {ord_where}
            ORDER BY o.created_at DESC
            LIMIT 1
            """,
            tuple(ord_params) if ord_params else None,
            actor_id=staff.id,
        )
        if ord_spot:
            spot_dict = serialize_row(ord_spot) or {}
            ord_items_rows = db.query(
                """
                SELECT
                  COALESCE(p.name_ar, p.name, oi.product_name) AS product_name,
                  COALESCE(pv.sku, p.sku) AS sku,
                  p.supplier_id::text AS supplier_id,
                  s.name AS supplier_name,
                  s.store_name AS supplier_store_name,
                  s.phone AS supplier_phone,
                  s.store_address AS supplier_store_address,
                  oi.quantity,
                  oi.price AS unit_price,
                  (oi.price * oi.quantity) AS line_total,
                  oi.selected_attributes
                FROM public.order_items oi
                LEFT JOIN public.products p ON p.id = oi.product_id
                LEFT JOIN public.product_variations pv ON pv.id = oi.variation_id
                LEFT JOIN public.suppliers s ON s.id = p.supplier_id
                WHERE oi.order_id = %s
                ORDER BY oi.created_at ASC
                """,
                (ord_spot["id"],),
                actor_id=staff.id,
            )
            spot_dict["items"] = serialize_rows(ord_items_rows)
            spotlights["order"] = spot_dict

    return {
        "totals": serialize_value(totals),
        "spotlights": spotlights,
        "items_ledger": serialize_rows(items_ledger),
    }


@router.get("/filters")
def get_report_filter_options(
    response: Response,
    q: Optional[str] = Query(default=None),
    staff: StaffPrincipal = Depends(require_permission("reports.read")),
) -> dict[str, Any]:
    """Provide lightweight filter lists (categories, products, suppliers, customers, orders) for the Reports bar."""
    response.headers["Cache-Control"] = "private, no-store"
    search = q.strip() if q and q.strip() else ""
    like = f"%{search}%"
    data: dict[str, Any] = {
        "order_statuses": list(ORDER_STATUSES),
    }

    if staff.can("catalog.read"):
        if search:
            data["categories"] = serialize_rows(
                db.query(
                    """
                    SELECT id::text AS id, COALESCE(name_ar, name) AS name
                    FROM public.categories
                    WHERE COALESCE(name_ar, '') ILIKE %s OR name ILIKE %s
                    ORDER BY sort_order ASC, name ASC LIMIT 30
                    """,
                    (like, like),
                    actor_id=staff.id,
                )
            )
            data["suppliers"] = serialize_rows(
                db.query(
                    """
                    SELECT id::text AS id, name, store_name, phone
                    FROM public.suppliers
                    WHERE name ILIKE %s OR COALESCE(store_name, '') ILIKE %s OR COALESCE(phone, '') ILIKE %s
                    ORDER BY name ASC LIMIT 30
                    """,
                    (like, like, like),
                    actor_id=staff.id,
                )
            )
            data["products"] = serialize_rows(
                db.query(
                    """
                    SELECT id::text AS id, COALESCE(name_ar, name) AS name, sku, category_id::text AS category_id, supplier_id::text AS supplier_id
                    FROM public.products
                    WHERE COALESCE(name_ar, '') ILIKE %s OR name ILIKE %s OR COALESCE(sku, '') ILIKE %s
                    ORDER BY created_at DESC LIMIT 40
                    """,
                    (like, like, like),
                    actor_id=staff.id,
                )
            )
        else:
            data["categories"] = serialize_rows(
                db.query(
                    "SELECT id::text AS id, COALESCE(name_ar, name) AS name FROM public.categories ORDER BY sort_order ASC, name ASC LIMIT 120",
                    actor_id=staff.id,
                )
            )
            data["suppliers"] = serialize_rows(
                db.query(
                    "SELECT id::text AS id, name, store_name, phone FROM public.suppliers ORDER BY name ASC LIMIT 200",
                    actor_id=staff.id,
                )
            )
            data["products"] = serialize_rows(
                db.query(
                    """
                    SELECT id::text AS id, COALESCE(name_ar, name) AS name, sku, category_id::text AS category_id, supplier_id::text AS supplier_id
                    FROM public.products
                    ORDER BY is_active DESC, created_at DESC LIMIT 250
                    """,
                    actor_id=staff.id,
                )
            )

    if staff.can("customers.read"):
        if search:
            data["customers"] = serialize_rows(
                db.query(
                    """
                    SELECT id::text AS id, COALESCE(NULLIF(full_name, ''), phone, email, 'عميل') AS full_name, phone
                    FROM public.profiles
                    WHERE role = 'customer' AND (COALESCE(full_name, '') ILIKE %s OR COALESCE(phone, '') ILIKE %s OR COALESCE(email, '') ILIKE %s)
                    ORDER BY created_at DESC LIMIT 60
                    """,
                    (like, like, like),
                    actor_id=staff.id,
                )
            )
        else:
            data["customers"] = serialize_rows(
                db.query(
                    """
                    SELECT id::text AS id, COALESCE(NULLIF(full_name, ''), phone, email, 'عميل') AS full_name, phone
                    FROM public.profiles
                    WHERE role = 'customer'
                    ORDER BY created_at DESC LIMIT 150
                    """,
                    actor_id=staff.id,
                )
            )

    if staff.can("orders.read"):
        if search:
            data["recent_orders"] = serialize_rows(
                db.query(
                    """
                    SELECT id::text AS id, order_number, status, total
                    FROM public.orders
                    WHERE order_number ILIKE %s
                       OR COALESCE(tracking_number, '') ILIKE %s
                       OR COALESCE(shipping_address->>'full_name', '') ILIKE %s
                       OR COALESCE(shipping_address->>'phone', '') ILIKE %s
                    ORDER BY created_at DESC LIMIT 30
                    """,
                    (like, like, like, like),
                    actor_id=staff.id,
                )
            )
        else:
            data["recent_orders"] = serialize_rows(
                db.query(
                    """
                    SELECT id::text AS id, order_number, status, total
                    FROM public.orders
                    ORDER BY created_at DESC LIMIT 80
                    """,
                    actor_id=staff.id,
                )
            )

    return {"success": True, "data": data}


@router.get("/comprehensive")
def get_comprehensive_report(
    response: Response,
    days: int = Query(default=30, ge=1, le=730),
    from_date: Optional[str] = Query(default=None),
    to_date: Optional[str] = Query(default=None),
    category_id: Optional[str] = Query(default=None),
    product_id: Optional[str] = Query(default=None),
    supplier_id: Optional[str] = Query(default=None),
    customer_id: Optional[str] = Query(default=None),
    order_status: Optional[str] = Query(default=None),
    order_query: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    staff: StaffPrincipal = Depends(require_permission("reports.read")),
) -> dict[str, Any]:
    """Single-endpoint comprehensive executive report spanning all dashboard modules & multi-dimension filters."""
    response.headers["Cache-Control"] = "private, no-store"
    dt_from, dt_to, prev_from, prev_to = _parse_report_window(days, from_date, to_date)
    filters = _parse_report_filters(
        category_id=category_id,
        product_id=product_id,
        supplier_id=supplier_id,
        customer_id=customer_id,
        order_status=order_status,
        order_query=order_query,
        q=q,
        staff=staff,
    )
    active_filters = _resolve_active_filter_labels(staff, filters)
    now_iso = datetime.now(timezone.utc).isoformat()
    report_ref = f"REP-SHZ-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M')}"

    sections: dict[str, Any] = {}
    if staff.can("dashboard.read"):
        sections["executive"] = _build_executive_section(staff, dt_from, dt_to, prev_from, prev_to, filters)
    if staff.can("orders.read"):
        sections["orders"] = _build_orders_section(staff, dt_from, dt_to, filters)
        sections["filtered_detail"] = _build_filtered_detail_section(staff, dt_from, dt_to, filters)
    if staff.can("payments.read"):
        sections["payments"] = _build_payments_section(staff, dt_from, dt_to, filters)
    if staff.can("shipping.read"):
        sections["shipping"] = _build_shipping_section(staff, dt_from, dt_to, filters)
    if staff.can("drivers.read"):
        sections["drivers"] = _build_drivers_section(staff, dt_from, dt_to)
    if staff.can("catalog.read"):
        sections["catalog"] = _build_catalog_section(staff, dt_from, dt_to, filters)
    if staff.can("inventory.read"):
        sections["inventory"] = _build_inventory_section(staff, dt_from, dt_to, filters)
    if staff.can("marketing.read"):
        sections["marketing"] = _build_marketing_section(staff, dt_from, dt_to)
    if staff.can("customers.read"):
        sections["customers"] = _build_customers_section(staff, dt_from, dt_to, prev_from, prev_to, filters)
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
            "active_filters": active_filters,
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
