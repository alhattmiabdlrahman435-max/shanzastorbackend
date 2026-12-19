"""Public storefront endpoints for SHANZA (TStore) mobile & web clients."""

from __future__ import annotations

from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from backend.cache import build_cached_json_response, build_uncached_json_response, catalog_cache
from backend.db import db
from backend.helpers import (
    brand_matches_category,
    hydrate_product_color_and_attributes,
    load_checkout_payment_policy,
    serialize_row,
    serialize_rows,
)
from backend.rate_limit import rate_limit
from backend.security import CustomerPrincipal, get_optional_customer

router = APIRouter(prefix="/api/mobile", tags=["Mobile Storefront"])

def _is_force_refresh(request: Request) -> bool:
    qp = request.query_params
    if qp.get("_r") or str(qp.get("refresh") or "").lower() in ("1", "true", "yes"):
        return True
    cc = (request.headers.get("cache-control") or "").lower()
    return "no-cache" in cc or "no-store" in cc


def _cached_storefront_response(
    request: Request,
    *,
    namespace: str,
    cache_key: str,
    compute_fn: Any,
    origin_ttl: float,
    client_seconds: int,
    edge_seconds: int,
    swr_seconds: int | None = None,
) -> Response:
    bypass = _is_force_refresh(request)
    _, raw_bytes, etag, tier = catalog_cache.get_or_compute(
        namespace,
        cache_key,
        compute_fn,
        ttl_seconds=origin_ttl,
        swr_seconds=origin_ttl * 2,
        bypass=bypass,
    )
    if bypass:
        return build_uncached_json_response(
            raw_bytes,
            etag,
            origin_cache_tier=tier,
        )
    return build_cached_json_response(
        request,
        raw_bytes,
        etag,
        client_seconds=client_seconds,
        edge_seconds=edge_seconds,
        swr_seconds=swr_seconds if swr_seconds is not None else edge_seconds * 2,
        origin_cache_tier=tier,
    )

PUBLIC_PRODUCT_COLUMNS = """
  p.id, p.sku, p.name, p.name_ar, p.name_en,
  p.description, p.description_ar, p.description_en,
  p.price, p.sale_price, p.category_id, p.brand_id,
  p.stock, p.has_variations, p.thumbnail, p.images,
  p.rating, p.reviews_count, p.is_featured, p.is_yemeni,
  p.is_active, p.attributes, p.created_at, p.updated_at
"""

PUBLIC_STORE_SETTING_KEYS = (
    "store_identity",
    "whatsapp_support",
    "currency",
    "maintenance_mode",
    "policies",
    "checkout_payment_policy",
)

_ALLOWED_SORT_COLUMNS = {
    "created_at": "p.created_at",
    "price": "COALESCE(p.sale_price, p.price)",
    "rating": "p.rating",
    "name": "COALESCE(p.name_ar, p.name)",
}


def _hydrate_products(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not rows:
        return []
    product_ids = [r["id"] for r in rows]
    variations = db.query(
        """
        SELECT *
        FROM public.product_variations
        WHERE product_id = ANY(%s::uuid[]) AND is_active = true
        ORDER BY created_at ASC
        """,
        (product_ids,),
    )
    vars_by_prod: dict[str, list[dict[str, Any]]] = {}
    for v in variations:
        pid = str(v["product_id"])
        vars_by_prod.setdefault(pid, []).append(serialize_row(v) or {})

    hydrated: list[dict[str, Any]] = []
    for row in rows:
        item = serialize_row(row) or {}
        cat_name = item.pop("_cat_name", None)
        cat_name_ar = item.pop("_cat_name_ar", None)
        cat_name_en = item.pop("_cat_name_en", None)
        brand_name = item.pop("_brand_name", None)
        brand_name_ar = item.pop("_brand_name_ar", None)
        brand_name_en = item.pop("_brand_name_en", None)

        if cat_name or cat_name_ar or cat_name_en:
            item["categories"] = {
                "name": cat_name,
                "name_ar": cat_name_ar,
                "name_en": cat_name_en,
            }
        if brand_name or brand_name_ar or brand_name_en:
            item["brands"] = {
                "name": brand_name,
                "name_ar": brand_name_ar,
                "name_en": brand_name_en,
            }
        prod_vars = vars_by_prod.get(str(item["id"]), [])
        item["product_variations"] = prod_vars
        hydrate_product_color_and_attributes(item, prod_vars)
        hydrated.append(item)
    return hydrated


class ValidateCouponRequest(BaseModel):
    code: str = Field(..., min_length=1)
    subtotal: float = Field(..., ge=0)


@router.get("/categories")
def list_categories(request: Request, parent_id: Optional[str] = None) -> Response:
    def _compute() -> dict[str, Any]:
        if parent_id:
            rows = db.query(
                """
                SELECT * FROM public.categories
                WHERE is_active = true AND parent_id = %s
                ORDER BY sort_order ASC, name ASC
                """,
                (parent_id,),
            )
        else:
            rows = db.query(
                """
                SELECT * FROM public.categories
                WHERE is_active = true
                ORDER BY sort_order ASC, name ASC
                """
            )
        return {"success": True, "data": serialize_rows(rows)}

    return _cached_storefront_response(
        request,
        namespace="categories",
        cache_key=f"parent={parent_id or 'all'}",
        compute_fn=_compute,
        origin_ttl=15.0,
        client_seconds=15,
        edge_seconds=30,
        swr_seconds=30,
    )


@router.get("/brands")
def list_brands(
    request: Request,
    featured: Optional[bool] = None,
    category_id: Optional[str] = None,
) -> Response:
    clean_cat = (category_id or "").strip() or None
    if clean_cat is not None:
        try:
            clean_cat = str(UUID(clean_cat))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="معرّف التصنيف غير صالح") from exc

    def _compute() -> dict[str, Any]:
        db.ensure_brand_categories_schema()
        if featured is True:
            rows = db.query(
                """
                SELECT * FROM public.brands
                WHERE is_active = true AND is_featured = true
                ORDER BY name ASC
                """
            )
        else:
            rows = db.query(
                """
                SELECT * FROM public.brands
                WHERE is_active = true
                ORDER BY is_featured DESC, name ASC
                """
            )

        items = serialize_rows(rows)
        if items:
            brand_ids = [item["id"] for item in items]
            links = db.query(
                """
                SELECT bc.brand_id, bc.category_id
                FROM public.brand_categories bc
                JOIN public.categories c ON c.id = bc.category_id
                WHERE bc.brand_id = ANY(%s::uuid[]) AND c.is_active = true
                ORDER BY c.sort_order ASC, c.name ASC
                """,
                (brand_ids,),
            )
            cat_ids_by_brand: dict[str, list[str]] = {}
            for link in links:
                bid = str(link["brand_id"])
                cid = str(link["category_id"])
                cat_ids_by_brand.setdefault(bid, []).append(cid)

            for item in items:
                item["category_ids"] = cat_ids_by_brand.get(item["id"], [])

            if clean_cat is not None:
                active_cats = db.query(
                    "SELECT id, parent_id FROM public.categories WHERE is_active = true"
                )
                items = [
                    item
                    for item in items
                    if brand_matches_category(
                        item.get("category_ids") or [],
                        clean_cat,
                        active_cats,
                    )
                ]

        return {"success": True, "data": items}

    return _cached_storefront_response(
        request,
        namespace="brands",
        cache_key=f"featured={featured}|cat={clean_cat or 'all'}",
        compute_fn=_compute,
        origin_ttl=15.0,
        client_seconds=15,
        edge_seconds=30,
        swr_seconds=30,
    )


@router.get("/banners")
def list_banners(request: Request) -> Response:
    def _compute() -> dict[str, Any]:
        rows = db.query(
            """
            SELECT *
            FROM public.banners
            WHERE is_active = true
              AND (start_date IS NULL OR start_date <= NOW())
              AND (end_date IS NULL OR end_date >= NOW())
            ORDER BY sort_order ASC, created_at DESC
            """
        )
        return {"success": True, "data": serialize_rows(rows)}

    return _cached_storefront_response(
        request,
        namespace="banners",
        cache_key="active",
        compute_fn=_compute,
        origin_ttl=15.0,
        client_seconds=15,
        edge_seconds=30,
        swr_seconds=30,
    )


@router.get("/products")
def list_products(
    request: Request,
    category_id: Optional[str] = None,
    brand_id: Optional[str] = None,
    is_featured: Optional[bool] = None,
    is_yemeni: Optional[bool] = None,
    on_sale: Optional[bool] = None,
    in_stock: Optional[bool] = None,
    min_price: Optional[float] = None,
    max_price: Optional[float] = None,
    min_rating: Optional[float] = None,
    search: Optional[str] = None,
    sort_by: str = "created_at",
    ascending: bool = False,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> Response:
    clean_search = search.strip().lower() if search and search.strip() else ""
    key = (
        f"c={category_id}|b={brand_id}|f={is_featured}|y={is_yemeni}|s={on_sale}|"
        f"st={in_stock}|minp={min_price}|maxp={max_price}|minr={min_rating}|"
        f"q={clean_search}|sb={sort_by}|asc={ascending}|l={limit}|o={offset}"
    )

    def _compute() -> dict[str, Any]:
        conditions = ["p.is_active = true"]
        params: list[Any] = []

        if category_id:
            conditions.append("p.category_id = %s")
            params.append(category_id)
        if brand_id:
            conditions.append("p.brand_id = %s")
            params.append(brand_id)
        if is_featured is True:
            conditions.append("p.is_featured = true")
        if is_yemeni is not None:
            conditions.append("p.is_yemeni = %s")
            params.append(is_yemeni)
        if on_sale is True:
            conditions.append("p.sale_price IS NOT NULL AND p.sale_price < p.price")
        if in_stock is True:
            conditions.append("p.stock > 0")
        if min_price is not None:
            conditions.append("COALESCE(p.sale_price, p.price) >= %s")
            params.append(min_price)
        if max_price is not None:
            conditions.append("COALESCE(p.sale_price, p.price) <= %s")
            params.append(max_price)
        if min_rating is not None:
            conditions.append("p.rating >= %s")
            params.append(min_rating)
        if search and search.strip():
            like = f"%{search.strip()}%"
            conditions.append(
                """(
                  p.name ILIKE %s OR COALESCE(p.name_ar, '') ILIKE %s OR COALESCE(p.name_en, '') ILIKE %s
                  OR COALESCE(p.description, '') ILIKE %s OR COALESCE(p.description_ar, '') ILIKE %s
                  OR COALESCE(p.description_en, '') ILIKE %s OR COALESCE(p.sku, '') ILIKE %s
                )"""
            )
            params.extend([like] * 7)

        order_expr = _ALLOWED_SORT_COLUMNS.get(sort_by, "p.created_at")
        direction = "ASC" if ascending else "DESC"
        where_sql = " AND ".join(conditions)

        rows = db.query(
            f"""
            SELECT {PUBLIC_PRODUCT_COLUMNS},
                   c.name AS _cat_name, c.name_ar AS _cat_name_ar, c.name_en AS _cat_name_en,
                   b.name AS _brand_name, b.name_ar AS _brand_name_ar, b.name_en AS _brand_name_en
            FROM public.products p
            LEFT JOIN public.categories c ON c.id = p.category_id
            LEFT JOIN public.brands b ON b.id = p.brand_id
            WHERE {where_sql}
            ORDER BY {order_expr} {direction}, p.created_at DESC
            LIMIT %s OFFSET %s
            """,
            (*params, limit, offset),
        )
        return {"success": True, "data": _hydrate_products(rows)}

    return _cached_storefront_response(
        request,
        namespace="products",
        cache_key=key,
        compute_fn=_compute,
        origin_ttl=15.0,
        client_seconds=20,
        edge_seconds=60,
    )


@router.get("/products/{product_id}")
def get_product_detail(product_id: str, request: Request) -> Response:
    def _compute() -> dict[str, Any]:
        row = db.query_one(
            f"""
            SELECT {PUBLIC_PRODUCT_COLUMNS},
                   c.name AS _cat_name, c.name_ar AS _cat_name_ar, c.name_en AS _cat_name_en,
                   b.name AS _brand_name, b.name_ar AS _brand_name_ar, b.name_en AS _brand_name_en
            FROM public.products p
            LEFT JOIN public.categories c ON c.id = p.category_id
            LEFT JOIN public.brands b ON b.id = p.brand_id
            WHERE p.id = %s AND p.is_active = true
            """,
            (product_id,),
        )
        if not row:
            raise HTTPException(status_code=404, detail="المنتج غير موجود")
        return {"success": True, "data": _hydrate_products([row])[0]}

    return _cached_storefront_response(
        request,
        namespace="products",
        cache_key=f"detail:{product_id}",
        compute_fn=_compute,
        origin_ttl=15.0,
        client_seconds=30,
        edge_seconds=60,
    )


@router.get("/products/{product_id}/reviews")
def get_product_reviews(
    product_id: str,
    request: Request,
    page: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
) -> Response:
    def _compute() -> dict[str, Any]:
        offset = page * limit
        rows = db.query(
            """
            SELECT r.*, p.full_name AS _user_name, p.avatar_url AS _user_avatar
            FROM public.reviews r
            LEFT JOIN public.profiles p ON p.id = r.user_id
            WHERE r.product_id = %s AND r.is_hidden = false AND r.is_approved = true
            ORDER BY r.created_at DESC
            LIMIT %s OFFSET %s
            """,
            (product_id, limit, offset),
        )
        out = []
        for row in rows:
            item = serialize_row(row) or {}
            u_name = item.pop("_user_name", None)
            u_avatar = item.pop("_user_avatar", None)
            item["profiles"] = {"full_name": u_name, "avatar_url": u_avatar}
            out.append(item)
        return {"success": True, "data": out}

    return _cached_storefront_response(
        request,
        namespace="reviews",
        cache_key=f"{product_id}:p={page}:l={limit}",
        compute_fn=_compute,
        origin_ttl=30.0,
        client_seconds=30,
        edge_seconds=120,
    )


@router.get("/storefront/payment-accounts")
def get_active_payment_accounts(request: Request) -> Response:
    def _compute() -> dict[str, Any]:
        db.ensure_payment_accounts_schema()
        rows = db.query(
            """
            SELECT * FROM public.payment_accounts
            WHERE is_active = true
            ORDER BY sort_order ASC, method_code ASC
            """
        )
        return {
            "success": True,
            "data": serialize_rows(rows),
            "policy": load_checkout_payment_policy(db),
        }

    return _cached_storefront_response(
        request,
        namespace="payment_accounts",
        cache_key="active",
        compute_fn=_compute,
        origin_ttl=30.0,
        client_seconds=30,
        edge_seconds=60,
        swr_seconds=60,
    )


@router.get("/storefront/shipping-zones")
def get_active_shipping_zones(request: Request) -> Response:
    def _compute() -> dict[str, Any]:
        rows = db.query(
            """
            SELECT * FROM public.shipping_zones
            WHERE is_active = true
            ORDER BY governorate ASC, district NULLS FIRST
            """
        )
        return {"success": True, "data": serialize_rows(rows)}

    return _cached_storefront_response(
        request,
        namespace="shipping_zones",
        cache_key="active",
        compute_fn=_compute,
        origin_ttl=30.0,
        client_seconds=30,
        edge_seconds=60,
        swr_seconds=60,
    )


@router.get("/storefront/flash-sales/active")
def get_active_flash_sale(request: Request) -> Response:
    def _compute() -> dict[str, Any]:
        sale = db.query_one(
            """
            SELECT *
            FROM public.flash_sales
            WHERE is_active = true
              AND starts_at <= NOW()
              AND ends_at > NOW()
            ORDER BY ends_at ASC
            LIMIT 1
            """
        )
        if not sale:
            return {"success": True, "data": None}

        raw_items = db.query(
            f"""
            SELECT {PUBLIC_PRODUCT_COLUMNS},
                   fsi.id AS _fsi_id, fsi.flash_sale_id AS _fsi_sale_id,
                   fsi.product_id AS _fsi_product_id, fsi.flash_price AS _fsi_flash_price,
                   fsi.stock_limit AS _fsi_stock_limit, fsi.sold_count AS _fsi_sold_count,
                   fsi.sort_order AS _fsi_sort_order,
                   c.name AS _cat_name, c.name_ar AS _cat_name_ar, c.name_en AS _cat_name_en,
                   b.name AS _brand_name, b.name_ar AS _brand_name_ar, b.name_en AS _brand_name_en
            FROM public.flash_sale_items fsi
            JOIN public.products p ON p.id = fsi.product_id
            LEFT JOIN public.categories c ON c.id = p.category_id
            LEFT JOIN public.brands b ON b.id = p.brand_id
            WHERE fsi.flash_sale_id = %s AND p.is_active = true
            ORDER BY fsi.sort_order ASC
            """,
            (sale["id"],),
        )

        product_rows = []
        fsi_meta: list[dict[str, Any]] = []
        for r in raw_items:
            fsi_meta.append(
                {
                    "id": str(r["_fsi_id"]),
                    "flash_sale_id": str(r["_fsi_sale_id"]),
                    "product_id": str(r["_fsi_product_id"]),
                    "flash_price": float(r["_fsi_flash_price"]),
                    "stock_limit": r["_fsi_stock_limit"],
                    "sold_count": int(r["_fsi_sold_count"] or 0),
                    "sort_order": int(r["_fsi_sort_order"] or 0),
                }
            )
            prod_row = {
                k: v
                for k, v in r.items()
                if not k.startswith("_fsi_") and k not in ("flash_sale_id", "flash_price", "stock_limit", "sold_count")
            }
            prod_row["id"] = r["_fsi_product_id"]
            product_rows.append(prod_row)

        hydrated_products = _hydrate_products(product_rows)
        items_payload = []
        for meta, prod in zip(fsi_meta, hydrated_products):
            meta["products"] = prod
            items_payload.append(meta)

        sale_payload = serialize_row(sale) or {}
        sale_payload["flash_sale_items"] = items_payload
        return {"success": True, "data": sale_payload}

    return _cached_storefront_response(
        request,
        namespace="flash_sales",
        cache_key="active",
        compute_fn=_compute,
        origin_ttl=10.0,
        client_seconds=15,
        edge_seconds=30,
    )


@router.get("/storefront/settings")
def get_store_settings(request: Request) -> Response:
    def _compute() -> dict[str, Any]:
        rows = db.query(
            "SELECT key, value FROM public.store_settings WHERE key = ANY(%s) ORDER BY key ASC",
            (list(PUBLIC_STORE_SETTING_KEYS),),
        )
        serialized = serialize_rows(rows)
        if not any(r.get("key") == "checkout_payment_policy" for r in serialized):
            serialized.append(
                {
                    "key": "checkout_payment_policy",
                    "value": load_checkout_payment_policy(db),
                }
            )
        return {"success": True, "data": serialized}

    return _cached_storefront_response(
        request,
        namespace="settings",
        cache_key="public",
        compute_fn=_compute,
        origin_ttl=20.0,
        client_seconds=20,
        edge_seconds=45,
        swr_seconds=45,
    )


@router.post(
    "/coupons/validate",
    dependencies=[Depends(rate_limit("mobile_coupon_validate", max_requests=25, window_seconds=300))],
)
def validate_coupon_mobile(
    payload: ValidateCouponRequest,
    customer: Optional[CustomerPrincipal] = Depends(get_optional_customer),
) -> dict[str, Any]:
    user_uuid = customer.id if customer else None
    row = db.query_one(
        "SELECT public.validate_coupon(%s::text, %s::uuid, %s::numeric) AS result",
        (payload.code.strip(), user_uuid, payload.subtotal),
        actor_id=user_uuid,
    )
    res = row["result"] if row else None
    return {"success": True, "data": res or {"valid": False, "reason": "استجابة غير صالحة"}}
