"""Shared serialization, pagination, and slug helpers for API routers."""

from __future__ import annotations

import math
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID


def serialize_value(value: Any) -> Any:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, list):
        return [serialize_value(item) for item in value]
    if isinstance(value, dict):
        return {k: serialize_value(v) for k, v in value.items()}
    return value


def serialize_row(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {k: serialize_value(v) for k, v in row.items()}


def serialize_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [serialize_row(r) or {} for r in rows]


def slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9\u0600-\u06FF]+", "-", text.strip().lower())
    return cleaned.strip("-") or "item"


def build_pagination(
    items: list[dict[str, Any]],
    total: int,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    total_pages = max(1, math.ceil(total / page_size)) if page_size > 0 else 1
    return {
        "success": True,
        "data": serialize_rows(items),
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total": total,
            "total_pages": total_pages,
        },
    }


_ATTR_SPLIT_RE = re.compile(r"[,،;؛\n]+")
_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_COLOR_ATTR_KEYS = {"color", "colors", "colour", "colours", "اللون", "الوان", "الألوان"}


def is_color_attr_key(key: str) -> bool:
    return (key or "").strip().lower() in _COLOR_ATTR_KEYS


def clean_attr_token(raw: Any) -> str:
    text = str(raw or "").strip()
    return text.strip(" \t\r\n\"'“”‘’«»`")


def split_attribute_values(raw_val: Any) -> list[str]:
    if raw_val is None:
        return []
    candidates = raw_val if isinstance(raw_val, list) else [raw_val]
    out: list[str] = []
    seen: set[str] = set()
    for entry in candidates:
        for part in _ATTR_SPLIT_RE.split(str(entry or "")):
            cleaned = clean_attr_token(part)
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                out.append(cleaned)
    return out


def normalize_color_media_map(raw_color_media: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(raw_color_media, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for raw_name, raw_meta in raw_color_media.items():
        name = clean_attr_token(raw_name)
        if not name or not isinstance(raw_meta, dict):
            continue
        hex_val = str(raw_meta.get("hex") or "").strip()
        if not _HEX_COLOR_RE.match(hex_val):
            hex_val = ""
        imgs_raw = raw_meta.get("images")
        imgs: list[str] = []
        if isinstance(imgs_raw, list):
            for u in imgs_raw:
                clean_u = str(u or "").strip()
                if clean_u and clean_u not in imgs:
                    imgs.append(clean_u)
        out[name] = {
            **({"hex": hex_val.upper()} if hex_val else {}),
            "images": imgs,
        }
    return out


def prepare_attributes_for_storage(
    raw_attrs: dict[str, Any] | None,
    raw_color_media: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    source = dict(raw_attrs or {})
    meta_from_attrs = source.pop("__color_meta", None)
    color_media = normalize_color_media_map(
        raw_color_media if raw_color_media is not None else meta_from_attrs
    )

    color_key: str | None = None
    for k, v in source.items():
        ck = clean_attr_token(k)
        if not ck or ck.startswith("__"):
            continue
        vals = split_attribute_values(v)
        if not vals:
            continue
        if is_color_attr_key(ck):
            color_key = ck
            cleaned[ck] = vals
        else:
            cleaned[ck] = vals if len(vals) > 1 else vals[0]

    if color_media:
        target_key = color_key or "اللون"
        existing_colors = split_attribute_values(cleaned.get(target_key))
        merged_colors = list(existing_colors)
        for cname in color_media.keys():
            if cname not in merged_colors:
                merged_colors.append(cname)
        if merged_colors:
            cleaned[target_key] = merged_colors
        cleaned["__color_meta"] = color_media

    return cleaned


def hydrate_product_color_and_attributes(
    item: dict[str, Any],
    variations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    raw_attrs = item.get("attributes")
    attrs_dict = dict(raw_attrs) if isinstance(raw_attrs, dict) else {}
    color_meta = normalize_color_media_map(attrs_dict.pop("__color_meta", None))

    clean_attrs: dict[str, Any] = {}
    for k, v in attrs_dict.items():
        ck = clean_attr_token(k)
        if not ck or ck.startswith("__"):
            continue
        vals = split_attribute_values(v)
        if vals:
            clean_attrs[ck] = vals if (len(vals) > 1 or is_color_attr_key(ck)) else vals[0]

    # Also backfill color_meta images from product variations if a variation specifies image_url
    for var in variations or []:
        var_img = str(var.get("image_url") or "").strip()
        var_attrs = var.get("attributes")
        if not var_img or not isinstance(var_attrs, dict):
            continue
        for vk, vv in var_attrs.items():
            if is_color_attr_key(str(vk)):
                cname = clean_attr_token(vv)
                if not cname:
                    continue
                entry = color_meta.setdefault(cname, {"images": []})
                if var_img not in entry["images"]:
                    entry["images"].append(var_img)

    item["attributes"] = clean_attrs or None
    item["color_media"] = color_meta
    return item


def brand_matches_category(
    brand_category_ids: list[str] | set[str],
    target_category_id: str,
    categories: list[dict[str, Any]],
) -> bool:
    """Hierarchy-aware check for whether a brand belongs to target_category_id.

    Rules:
    - Unlinked brands (empty brand_category_ids) never match a specific category.
    - Direct link matches immediately.
    - A parent category matches brands linked to any of its descendants.
    - A subcategory matches brands linked broadly to an ancestor ONLY if the brand
      is not explicitly narrowed to specific descendant subcategories under that ancestor.
    """
    linked = {str(cid) for cid in brand_category_ids if cid}
    target = str(target_category_id or "").strip()
    if not linked or not target:
        return False
    if target in linked:
        return True

    parent_of: dict[str, str | None] = {}
    children_of: dict[str, list[str]] = {}
    for cat in categories:
        cid = str(cat.get("id") or "")
        if not cid:
            continue
        raw_pid = cat.get("parent_id")
        pid = str(raw_pid) if raw_pid else None
        parent_of[cid] = pid
        if pid:
            children_of.setdefault(pid, []).append(cid)

    def _descendants(root_id: str) -> set[str]:
        desc: set[str] = set()
        stack = list(children_of.get(root_id, ()))
        while stack:
            curr = stack.pop()
            if curr in desc or curr == root_id:
                continue
            desc.add(curr)
            stack.extend(children_of.get(curr, ()))
        return desc

    # 1. Parent department shows brands linked to any of its subcategories
    if linked & _descendants(target):
        return True

    # 2. Subcategory inherits brands linked broadly to an ancestor (not narrowed to sibling children)
    visited = {target}
    ancestor = parent_of.get(target)
    while ancestor and ancestor not in visited:
        visited.add(ancestor)
        if ancestor in linked:
            if not (linked & _descendants(ancestor)):
                return True
        ancestor = parent_of.get(ancestor)

    return False


DEFAULT_DRIVER_SHARE_PERCENT = 80.0


def load_default_delivery_split(db_mgr: Any, *, actor_id: str | None = None) -> dict[str, float]:
    """Load global variable delivery fee split from store_settings (default 80% driver / 20% admin)."""
    driver_pct = DEFAULT_DRIVER_SHARE_PERCENT
    try:
        row = db_mgr.query_one(
            "SELECT value FROM public.store_settings WHERE key = 'delivery_pricing_split' LIMIT 1",
            actor_id=actor_id,
        )
        val = row.get("value") if isinstance(row, dict) else None
        if isinstance(val, dict) and val.get("driver_share_percent") is not None:
            driver_pct = max(0.0, min(100.0, float(val["driver_share_percent"])))
    except Exception:
        pass
    driver_pct = round(driver_pct, 2)
    return {
        "driver_share_percent": driver_pct,
        "platform_share_percent": round(max(0.0, 100.0 - driver_pct), 2),
    }


def compute_delivery_fee_split(
    shipping_cost: float,
    *,
    driver_mode: str | None = None,
    driver_value: float | None = None,
    zone_mode: str | None = None,
    zone_value: float | None = None,
    default_driver_percent: float = DEFAULT_DRIVER_SHARE_PERCENT,
    explicit_driver_fee: float | None = None,
) -> dict[str, Any]:
    """Compute exact (driver_delivery_fee, platform_delivery_fee, driver_fee_percent, split_source).

    Priority:
    1. Explicit per-order override (explicit_driver_fee)
    2. Driver-specific commission override (driver_mode in ('percentage', 'fixed'))
    3. Shipping-zone split configuration (zone_value is not None)
    4. Global store default split (default_driver_percent, default 80% driver / 20% management)
    """
    fee = round(max(0.0, float(shipping_cost or 0.0)), 2)
    default_pct = round(max(0.0, min(100.0, float(default_driver_percent))), 2)

    if explicit_driver_fee is not None:
        driver_fee = round(max(0.0, float(explicit_driver_fee)), 2)
        platform_fee = round(max(0.0, fee - driver_fee), 2)
        driver_pct = round((driver_fee / fee) * 100.0, 2) if fee > 0 else 0.0
        return {
            "shipping_cost": fee,
            "driver_delivery_fee": driver_fee,
            "platform_delivery_fee": platform_fee,
            "driver_fee_percent": min(100.0, driver_pct),
            "platform_fee_percent": round(max(0.0, 100.0 - min(100.0, driver_pct)), 2),
            "split_source": "order_override",
        }

    if fee <= 0:
        return {
            "shipping_cost": 0.0,
            "driver_delivery_fee": 0.0,
            "platform_delivery_fee": 0.0,
            "driver_fee_percent": default_pct,
            "platform_fee_percent": round(max(0.0, 100.0 - default_pct), 2),
            "split_source": "free_shipping",
        }

    mode = "percentage"
    val = default_pct
    source = "global_default"

    if driver_mode in ("percentage", "fixed") and driver_value is not None:
        mode = driver_mode
        val = float(driver_value)
        source = "driver_override"
    elif zone_value is not None:
        mode = zone_mode if zone_mode in ("percentage", "fixed") else "percentage"
        val = float(zone_value)
        source = "shipping_zone"

    if mode == "fixed":
        driver_fee = round(max(0.0, min(fee, val)), 2)
        platform_fee = round(max(0.0, fee - driver_fee), 2)
        driver_pct = round((driver_fee / fee) * 100.0, 2) if fee > 0 else 0.0
    else:
        pct = max(0.0, min(100.0, val))
        driver_fee = round(fee * (pct / 100.0), 2)
        platform_fee = round(max(0.0, fee - driver_fee), 2)
        driver_pct = round(pct, 2)

    return {
        "shipping_cost": fee,
        "driver_delivery_fee": driver_fee,
        "platform_delivery_fee": platform_fee,
        "driver_fee_percent": driver_pct,
        "platform_fee_percent": round(max(0.0, 100.0 - driver_pct), 2),
        "split_source": source,
    }


DEFAULT_MIN_ORDER_AMOUNT = 1000.0
DEFAULT_COD_MAX_ENABLED = True
DEFAULT_COD_MAX_AMOUNT = 5000.0


def normalize_checkout_payment_policy(raw: Any) -> dict[str, Any]:
    """Normalize checkout & COD limits into a clean canonical policy dict."""
    data = raw if isinstance(raw, dict) else {}

    def _safe_float(val: Any, fallback: float) -> float:
        if val is None or val == "":
            return fallback
        try:
            num = float(val)
            return round(max(0.0, num), 2) if math.isfinite(num) else fallback
        except (TypeError, ValueError):
            return fallback

    min_order = _safe_float(data.get("min_order_amount"), DEFAULT_MIN_ORDER_AMOUNT)
    cod_enabled = (
        bool(data["cod_max_enabled"])
        if "cod_max_enabled" in data and data["cod_max_enabled"] is not None
        else DEFAULT_COD_MAX_ENABLED
    )
    cod_max = _safe_float(data.get("cod_max_amount"), DEFAULT_COD_MAX_AMOUNT)
    return {
        "min_order_amount": min_order,
        "cod_max_enabled": cod_enabled,
        "cod_max_amount": cod_max,
    }


def load_checkout_payment_policy(db_mgr: Any, *, actor_id: str | None = None) -> dict[str, Any]:
    """Load storefront checkout limits (min order amount & COD maximum cap) from store_settings."""
    try:
        row = db_mgr.query_one(
            "SELECT value FROM public.store_settings WHERE key = 'checkout_payment_policy' LIMIT 1",
            actor_id=actor_id,
        )
        val = row.get("value") if isinstance(row, dict) else None
        if isinstance(val, dict):
            return normalize_checkout_payment_policy(val)
    except Exception:
        pass
    return normalize_checkout_payment_policy({})


def validate_order_against_payment_policy(
    *,
    subtotal: float,
    total: float,
    payment_method: str,
    policy: dict[str, Any],
) -> str | None:
    """Validate order amounts against storefront min-order and COD-cap rules.

    Returns a clear Arabic error message if violated, or None when allowed.
    """
    norm = normalize_checkout_payment_policy(policy)
    min_order = float(norm["min_order_amount"])
    cod_enabled = bool(norm["cod_max_enabled"])
    cod_max = float(norm["cod_max_amount"])

    clean_subtotal = round(max(0.0, float(subtotal or 0.0)), 2)
    clean_total = round(max(0.0, float(total or 0.0)), 2)
    method = (payment_method or "").strip().lower()

    if min_order > 0 and clean_subtotal < min_order:
        return (
            f"عذراً، الحد الأدنى لقيمة الطلب هو {min_order:,.0f} ر.ي "
            f"(قيمة مشترياتك الحالية {clean_subtotal:,.0f} ر.ي)"
        )

    if method == "cash" and cod_enabled and cod_max > 0 and clean_total > cod_max:
        return (
            f"عذراً، الدفع عند الاستلام (كاش) غير متاح للطلبات التي تتجاوز {cod_max:,.0f} ر.ي. "
            f"إجمالي طلبك {clean_total:,.0f} ر.ي؛ يرجى اختيار الدفع عبر البنوك أو المحافظ الإلكترونية."
        )

    return None
