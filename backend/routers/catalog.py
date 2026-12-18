"""Catalog, variations, categories tree, brands, suppliers, and inventory ledger router."""

from __future__ import annotations

from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.config import INVENTORY_REASONS
from backend.db import adapt_jsonb, db
from backend.helpers import (
    brand_matches_category,
    build_pagination,
    hydrate_product_color_and_attributes,
    prepare_attributes_for_storage,
    serialize_row,
    serialize_rows,
    slugify,
)
from backend.security import StaffPrincipal, require_permission

router = APIRouter(prefix="/api", tags=["Catalog & Inventory"])


# ==================== SCHEMAS ====================
class CategoryPayload(BaseModel):
    name: str = Field(..., min_length=1)
    name_ar: Optional[str] = None
    name_en: Optional[str] = None
    slug: Optional[str] = None
    description: Optional[str] = None
    image_url: Optional[str] = None
    parent_id: Optional[str] = None
    sort_order: int = 0
    is_active: bool = True


class BrandPayload(BaseModel):
    name: str = Field(..., min_length=1)
    name_ar: Optional[str] = None
    name_en: Optional[str] = None
    slug: Optional[str] = None
    description: Optional[str] = None
    logo_url: Optional[str] = None
    is_featured: bool = False
    is_active: bool = True
    category_ids: Optional[list[str]] = None


class SupplierPayload(BaseModel):
    name: str = Field(..., min_length=1)
    phone: str = Field(..., min_length=3)
    store_name: str = Field(..., min_length=1)
    store_address: str = Field(..., min_length=1)
    notes: Optional[str] = None
    is_active: bool = True


class ProductPayload(BaseModel):
    sku: Optional[str] = None
    name: str = Field(..., min_length=1)
    name_ar: Optional[str] = None
    name_en: Optional[str] = None
    description: Optional[str] = None
    description_ar: Optional[str] = None
    description_en: Optional[str] = None
    price: float = Field(..., ge=0)
    sale_price: Optional[float] = Field(default=None, ge=0)
    cost_price: float = Field(default=0, ge=0)
    category_id: Optional[str] = None
    brand_id: Optional[str] = None
    supplier_id: Optional[str] = None
    stock: int = Field(default=0, ge=0)
    low_stock_threshold: int = Field(default=10, ge=0)
    has_variations: bool = False
    thumbnail: Optional[str] = None
    images: list[str] = Field(default_factory=list)
    is_featured: bool = False
    is_yemeni: bool = False
    is_active: bool = True
    attributes: Optional[dict[str, Any]] = None
    color_media: Optional[dict[str, Any]] = None


class VariationPayload(BaseModel):
    sku: Optional[str] = None
    attributes: dict[str, Any] = Field(default_factory=dict)
    price: float = Field(..., ge=0)
    sale_price: Optional[float] = Field(default=None, ge=0)
    stock: int = Field(default=0, ge=0)
    image_url: Optional[str] = None
    is_active: bool = True


class InventoryAdjustRequest(BaseModel):
    product_id: str
    variation_id: Optional[str] = None
    change_qty: int
    reason: str
    notes: str = Field(..., min_length=2)


# ==================== CATEGORIES ====================
@router.get("/categories")
def list_categories(staff: StaffPrincipal = Depends(require_permission("catalog.read"))) -> dict:
    db.ensure_brand_categories_schema()
    rows = db.query(
        """
        SELECT
          c.*,
          COUNT(p.id)::int AS products_count,
          (SELECT COUNT(*)::int FROM public.brand_categories bc WHERE bc.category_id = c.id) AS brands_count
        FROM public.categories c
        LEFT JOIN public.products p ON p.category_id = c.id
        GROUP BY c.id
        ORDER BY c.sort_order ASC, c.created_at ASC
        """,
        actor_id=staff.id,
    )
    items = serialize_rows(rows)
    by_id = {item["id"]: {**item, "children": []} for item in items}
    roots: list[dict[str, Any]] = []
    for item in items:
        node = by_id[item["id"]]
        pid = item.get("parent_id")
        if pid and pid in by_id:
            by_id[pid]["children"].append(node)
        else:
            roots.append(node)
    return {"success": True, "data": items, "tree": roots}


@router.post("/categories")
def create_category(
    payload: CategoryPayload,
    staff: StaffPrincipal = Depends(require_permission("catalog.write")),
) -> dict:
    slug = payload.slug or slugify(payload.name_en or payload.name)
    row = db.query_one(
        """
        INSERT INTO public.categories (name, name_ar, name_en, slug, description, image_url, parent_id, sort_order, is_active)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (
            payload.name.strip(),
            payload.name_ar or payload.name.strip(),
            payload.name_en or payload.name.strip(),
            slug,
            payload.description,
            payload.image_url,
            payload.parent_id or None,
            payload.sort_order,
            payload.is_active,
        ),
        actor_id=staff.id,
    )
    db.audit(staff.id, "category.created", "category", row["id"], new_data=row)
    return {"success": True, "data": serialize_row(row)}


@router.put("/categories/{cat_id}")
def update_category(
    cat_id: str,
    payload: CategoryPayload,
    staff: StaffPrincipal = Depends(require_permission("catalog.write")),
) -> dict:
    if payload.parent_id == cat_id:
        raise HTTPException(status_code=400, detail="لا يمكن أن يكون التصنيف أباً لنفسه")
    slug = payload.slug or slugify(payload.name_en or payload.name)
    row = db.query_one(
        """
        UPDATE public.categories
        SET name = %s, name_ar = %s, name_en = %s, slug = %s, description = %s,
            image_url = %s, parent_id = %s, sort_order = %s, is_active = %s, updated_at = NOW()
        WHERE id = %s
        RETURNING *
        """,
        (
            payload.name.strip(),
            payload.name_ar or payload.name.strip(),
            payload.name_en or payload.name.strip(),
            slug,
            payload.description,
            payload.image_url,
            payload.parent_id or None,
            payload.sort_order,
            payload.is_active,
            cat_id,
        ),
        actor_id=staff.id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="التصنيف غير موجود")
    db.audit(staff.id, "category.updated", "category", cat_id, new_data=row)
    return {"success": True, "data": serialize_row(row)}


@router.delete("/categories/{cat_id}")
def delete_category(
    cat_id: str,
    staff: StaffPrincipal = Depends(require_permission("catalog.write")),
) -> dict:
    deleted = db.query_one("DELETE FROM public.categories WHERE id = %s RETURNING id, name", (cat_id,), actor_id=staff.id)
    if not deleted:
        raise HTTPException(status_code=404, detail="التصنيف غير موجود")
    db.audit(staff.id, "category.deleted", "category", cat_id, old_data=deleted)
    return {"success": True, "id": cat_id}


# ==================== BRANDS ====================
def _normalize_brand_category_ids(raw_ids: Optional[list[str]]) -> Optional[list[str]]:
    if raw_ids is None:
        return None
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in raw_ids:
        val = str(raw or "").strip()
        if not val:
            continue
        try:
            normalized = str(UUID(val))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="معرّف التصنيف المرتبط بالعلامة التجارية غير صالح") from exc
        if normalized not in seen:
            seen.add(normalized)
            cleaned.append(normalized)
    return cleaned


def _sync_brand_categories(conn: Any, brand_id: Any, category_ids: list[str]) -> None:
    if category_ids:
        existing_rows = conn.execute(
            "SELECT id::text AS id FROM public.categories WHERE id = ANY(%s::uuid[])",
            (category_ids,),
        ).fetchall()
        existing_ids = {str(r["id"]) for r in existing_rows}
        missing = [cid for cid in category_ids if cid not in existing_ids]
        if missing:
            raise HTTPException(status_code=400, detail="أحد التصنيفات المحددة غير موجود")

    conn.execute("DELETE FROM public.brand_categories WHERE brand_id = %s", (brand_id,))
    for cid in category_ids:
        conn.execute(
            """
            INSERT INTO public.brand_categories (brand_id, category_id)
            VALUES (%s, %s)
            ON CONFLICT (brand_id, category_id) DO NOTHING
            """,
            (brand_id, cid),
        )


def _hydrate_brands_with_categories(
    rows: list[dict[str, Any]],
    *,
    actor_id: Optional[str] = None,
) -> list[dict[str, Any]]:
    items = serialize_rows(rows)
    if not items:
        return []
    brand_ids = [item["id"] for item in items]
    links = db.query(
        """
        SELECT
          bc.brand_id,
          c.id AS category_id,
          c.name,
          c.name_ar,
          c.name_en,
          c.parent_id,
          c.is_active
        FROM public.brand_categories bc
        JOIN public.categories c ON c.id = bc.category_id
        WHERE bc.brand_id = ANY(%s::uuid[])
        ORDER BY c.sort_order ASC, c.name ASC
        """,
        (brand_ids,),
        actor_id=actor_id,
    )
    cats_by_brand: dict[str, list[dict[str, Any]]] = {}
    for link in links:
        bid = str(link["brand_id"])
        cats_by_brand.setdefault(bid, []).append(
            {
                "id": str(link["category_id"]),
                "name": link["name"],
                "name_ar": link["name_ar"],
                "name_en": link["name_en"],
                "parent_id": str(link["parent_id"]) if link.get("parent_id") else None,
                "is_active": bool(link.get("is_active", True)),
            }
        )
    for item in items:
        linked_cats = cats_by_brand.get(item["id"], [])
        item["categories"] = linked_cats
        item["category_ids"] = [c["id"] for c in linked_cats]
    return items


@router.get("/brands")
def list_brands(
    category_id: Optional[str] = None,
    staff: StaffPrincipal = Depends(require_permission("catalog.read")),
) -> dict:
    db.ensure_brand_categories_schema()
    rows = db.query(
        """
        SELECT b.*, COUNT(p.id)::int AS products_count
        FROM public.brands b
        LEFT JOIN public.products p ON p.brand_id = b.id
        GROUP BY b.id
        ORDER BY b.is_featured DESC, b.name ASC
        """,
        actor_id=staff.id,
    )
    items = _hydrate_brands_with_categories(rows, actor_id=staff.id)

    clean_cat = (category_id or "").strip()
    if clean_cat in ("unlinked", "none"):
        items = [b for b in items if not b.get("category_ids")]
    elif clean_cat:
        try:
            target_cat = str(UUID(clean_cat))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="معرّف التصنيف غير صالح") from exc
        all_cats = db.query(
            "SELECT id, parent_id FROM public.categories",
            actor_id=staff.id,
        )
        items = [
            b
            for b in items
            if brand_matches_category(b.get("category_ids") or [], target_cat, all_cats)
        ]

    return {"success": True, "data": items}


@router.post("/brands")
def create_brand(
    payload: BrandPayload,
    staff: StaffPrincipal = Depends(require_permission("catalog.write")),
) -> dict:
    db.ensure_brand_categories_schema()
    slug = payload.slug or slugify(payload.name_en or payload.name)
    category_ids = _normalize_brand_category_ids(payload.category_ids) or []

    with db.transaction(actor_id=staff.id) as conn:
        row = conn.execute(
            """
            INSERT INTO public.brands (name, name_ar, name_en, slug, description, logo_url, is_featured, is_active)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                payload.name.strip(),
                payload.name_ar or payload.name.strip(),
                payload.name_en or payload.name.strip(),
                slug,
                payload.description,
                payload.logo_url,
                payload.is_featured,
                payload.is_active,
            ),
        ).fetchone()
        if row and category_ids:
            _sync_brand_categories(conn, row["id"], category_ids)

    hydrated = _hydrate_brands_with_categories([row], actor_id=staff.id)[0]
    hydrated.setdefault("products_count", 0)
    db.audit(staff.id, "brand.created", "brand", row["id"], new_data=hydrated)
    return {"success": True, "data": hydrated}


@router.put("/brands/{brand_id}")
def update_brand(
    brand_id: str,
    payload: BrandPayload,
    staff: StaffPrincipal = Depends(require_permission("catalog.write")),
) -> dict:
    db.ensure_brand_categories_schema()
    slug = payload.slug or slugify(payload.name_en or payload.name)
    category_ids = _normalize_brand_category_ids(payload.category_ids)

    with db.transaction(actor_id=staff.id) as conn:
        row = conn.execute(
            """
            UPDATE public.brands
            SET name = %s, name_ar = %s, name_en = %s, slug = %s, description = %s,
                logo_url = %s, is_featured = %s, is_active = %s, updated_at = NOW()
            WHERE id = %s
            RETURNING *
            """,
            (
                payload.name.strip(),
                payload.name_ar or payload.name.strip(),
                payload.name_en or payload.name.strip(),
                slug,
                payload.description,
                payload.logo_url,
                payload.is_featured,
                payload.is_active,
                brand_id,
            ),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="العلامة التجارية غير موجودة")
        if category_ids is not None:
            _sync_brand_categories(conn, row["id"], category_ids)

    hydrated = _hydrate_brands_with_categories([row], actor_id=staff.id)[0]
    db.audit(staff.id, "brand.updated", "brand", brand_id, new_data=hydrated)
    return {"success": True, "data": hydrated}


@router.delete("/brands/{brand_id}")
def delete_brand(
    brand_id: str,
    staff: StaffPrincipal = Depends(require_permission("catalog.write")),
) -> dict:
    db.ensure_brand_categories_schema()
    deleted = db.query_one("DELETE FROM public.brands WHERE id = %s RETURNING id, name", (brand_id,), actor_id=staff.id)
    if not deleted:
        raise HTTPException(status_code=404, detail="العلامة التجارية غير موجودة")
    db.audit(staff.id, "brand.deleted", "brand", brand_id, old_data=deleted)
    return {"success": True, "id": brand_id}


# ==================== SUPPLIERS ====================
def _validate_supplier_fields(payload: SupplierPayload) -> tuple[str, str, str, str, Optional[str]]:
    name = (payload.name or "").strip()
    phone = (payload.phone or "").strip()
    store_name = (payload.store_name or "").strip()
    store_address = (payload.store_address or "").strip()
    notes = (payload.notes or "").strip() or None
    if not name:
        raise HTTPException(status_code=400, detail="يرجى إدخال اسم المورد")
    if not phone:
        raise HTTPException(status_code=400, detail="يرجى إدخال رقم هاتف المورد")
    if not store_name:
        raise HTTPException(status_code=400, detail="يرجى إدخال اسم المحل (المتجر)")
    if not store_address:
        raise HTTPException(status_code=400, detail="يرجى إدخال عنوان المحل (المتجر)")
    return name, phone, store_name, store_address, notes


@router.get("/suppliers")
def list_suppliers(
    search: Optional[str] = None,
    is_active: Optional[bool] = None,
    staff: StaffPrincipal = Depends(require_permission("catalog.read")),
) -> dict:
    db.ensure_suppliers_schema()
    conditions = ["1=1"]
    params: list[Any] = []
    if search and search.strip():
        like = f"%{search.strip()}%"
        conditions.append(
            "(s.name ILIKE %s OR s.phone ILIKE %s OR s.store_name ILIKE %s OR s.store_address ILIKE %s)"
        )
        params.extend([like, like, like, like])
    if is_active is not None:
        conditions.append("s.is_active = %s")
        params.append(is_active)

    where_sql = " AND ".join(conditions)
    rows = db.query(
        f"""
        SELECT
          s.*,
          COUNT(p.id)::int AS products_count
        FROM public.suppliers s
        LEFT JOIN public.products p ON p.supplier_id = s.id
        WHERE {where_sql}
        GROUP BY s.id
        ORDER BY s.is_active DESC, s.created_at DESC
        """,
        tuple(params),
        actor_id=staff.id,
    )
    return {"success": True, "data": serialize_rows(rows)}


@router.get("/suppliers/{supplier_id}")
def get_supplier_detail(
    supplier_id: str,
    search: Optional[str] = None,
    staff: StaffPrincipal = Depends(require_permission("catalog.read")),
) -> dict:
    db.ensure_suppliers_schema()
    supplier = db.query_one(
        """
        SELECT s.*, COUNT(p.id)::int AS products_count
        FROM public.suppliers s
        LEFT JOIN public.products p ON p.supplier_id = s.id
        WHERE s.id = %s
        GROUP BY s.id
        """,
        (supplier_id,),
        actor_id=staff.id,
    )
    if not supplier:
        raise HTTPException(status_code=404, detail="المورد غير موجود")

    prod_conditions = ["p.supplier_id = %s"]
    prod_params: list[Any] = [supplier_id]
    if search and search.strip():
        like = f"%{search.strip()}%"
        prod_conditions.append(
            "(p.name ILIKE %s OR p.name_ar ILIKE %s OR p.name_en ILIKE %s OR p.sku ILIKE %s)"
        )
        prod_params.extend([like, like, like, like])

    products = db.query(
        f"""
        SELECT
          p.id, p.sku, p.name, p.name_ar, p.name_en,
          p.price, p.sale_price, p.cost_price, p.stock, p.low_stock_threshold,
          p.thumbnail, p.is_active, p.is_yemeni, p.supplier_id,
          c.name AS category_name, c.name_ar AS category_name_ar,
          b.name AS brand_name, b.name_ar AS brand_name_ar,
          s.name AS supplier_name, s.phone AS supplier_phone,
          s.store_name AS supplier_store_name, s.store_address AS supplier_store_address,
          (SELECT COUNT(*)::int FROM public.product_variations pv WHERE pv.product_id = p.id) AS variations_count
        FROM public.products p
        LEFT JOIN public.categories c ON c.id = p.category_id
        LEFT JOIN public.brands b ON b.id = p.brand_id
        LEFT JOIN public.suppliers s ON s.id = p.supplier_id
        WHERE {' AND '.join(prod_conditions)}
        ORDER BY p.created_at DESC
        """,
        tuple(prod_params),
        actor_id=staff.id,
    )
    return {
        "success": True,
        "data": serialize_row(supplier),
        "products": serialize_rows(products),
    }


@router.post("/suppliers")
def create_supplier(
    payload: SupplierPayload,
    staff: StaffPrincipal = Depends(require_permission("catalog.write")),
) -> dict:
    db.ensure_suppliers_schema()
    name, phone, store_name, store_address, notes = _validate_supplier_fields(payload)
    row = db.query_one(
        """
        INSERT INTO public.suppliers (name, phone, store_name, store_address, notes, is_active)
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (name, phone, store_name, store_address, notes, payload.is_active),
        actor_id=staff.id,
    )
    db.audit(staff.id, "supplier.created", "supplier", row["id"], new_data=row)
    out = serialize_row(row) or {}
    out.setdefault("products_count", 0)
    return {"success": True, "data": out}


@router.put("/suppliers/{supplier_id}")
def update_supplier(
    supplier_id: str,
    payload: SupplierPayload,
    staff: StaffPrincipal = Depends(require_permission("catalog.write")),
) -> dict:
    name, phone, store_name, store_address, notes = _validate_supplier_fields(payload)
    row = db.query_one(
        """
        UPDATE public.suppliers
        SET name = %s, phone = %s, store_name = %s, store_address = %s,
            notes = %s, is_active = %s, updated_at = NOW()
        WHERE id = %s
        RETURNING *
        """,
        (name, phone, store_name, store_address, notes, payload.is_active, supplier_id),
        actor_id=staff.id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="المورد غير موجود")
    db.audit(staff.id, "supplier.updated", "supplier", supplier_id, new_data=row)
    return {"success": True, "data": serialize_row(row)}


@router.delete("/suppliers/{supplier_id}")
def delete_supplier(
    supplier_id: str,
    staff: StaffPrincipal = Depends(require_permission("catalog.write")),
) -> dict:
    deleted = db.query_one(
        "DELETE FROM public.suppliers WHERE id = %s RETURNING id, name, store_name",
        (supplier_id,),
        actor_id=staff.id,
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="المورد غير موجود")
    db.audit(staff.id, "supplier.deleted", "supplier", supplier_id, old_data=deleted)
    return {"success": True, "id": supplier_id}


# ==================== PRODUCTS ====================
@router.get("/products")
def list_products(
    search: Optional[str] = None,
    category_id: Optional[str] = None,
    brand_id: Optional[str] = None,
    supplier_id: Optional[str] = None,
    is_featured: Optional[bool] = None,
    is_yemeni: Optional[bool] = None,
    on_sale: Optional[bool] = None,
    stock_status: str = Query(default="all"),
    is_active: Optional[bool] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    staff: StaffPrincipal = Depends(require_permission("catalog.read")),
) -> dict:
    db.ensure_suppliers_schema()
    conditions = ["1=1"]
    params: list[Any] = []

    if search:
        like = f"%{search.strip()}%"
        conditions.append(
            "(p.name ILIKE %s OR p.name_ar ILIKE %s OR p.name_en ILIKE %s OR p.sku ILIKE %s OR s.name ILIKE %s OR s.store_name ILIKE %s)"
        )
        params.extend([like, like, like, like, like, like])
    if category_id:
        conditions.append("p.category_id = %s")
        params.append(category_id)
    if brand_id:
        conditions.append("p.brand_id = %s")
        params.append(brand_id)
    if supplier_id == "none":
        conditions.append("p.supplier_id IS NULL")
    elif supplier_id:
        conditions.append("p.supplier_id = %s")
        params.append(supplier_id)
    if is_featured is not None:
        conditions.append("p.is_featured = %s")
        params.append(is_featured)
    if is_yemeni is not None:
        conditions.append("p.is_yemeni = %s")
        params.append(is_yemeni)
    if on_sale:
        conditions.append("p.sale_price IS NOT NULL AND p.sale_price < p.price")
    if is_active is not None:
        conditions.append("p.is_active = %s")
        params.append(is_active)
    if stock_status == "low":
        conditions.append("p.stock > 0 AND p.stock <= p.low_stock_threshold")
    elif stock_status == "out":
        conditions.append("p.stock <= 0")
    elif stock_status == "in":
        conditions.append("p.stock > p.low_stock_threshold")

    where_sql = " AND ".join(conditions)
    count_row = db.query_one(
        f"""
        SELECT COUNT(*)::int AS total
        FROM public.products p
        LEFT JOIN public.suppliers s ON s.id = p.supplier_id
        WHERE {where_sql}
        """,
        tuple(params),
        actor_id=staff.id,
    )
    total = count_row["total"] if count_row else 0

    offset = (page - 1) * page_size
    rows = db.query(
        f"""
        SELECT
          p.*,
          c.name AS category_name, c.name_ar AS category_name_ar,
          b.name AS brand_name, b.name_ar AS brand_name_ar,
          s.name AS supplier_name, s.phone AS supplier_phone,
          s.store_name AS supplier_store_name, s.store_address AS supplier_store_address,
          (SELECT COUNT(*)::int FROM public.product_variations pv WHERE pv.product_id = p.id) AS variations_count
        FROM public.products p
        LEFT JOIN public.categories c ON c.id = p.category_id
        LEFT JOIN public.brands b ON b.id = p.brand_id
        LEFT JOIN public.suppliers s ON s.id = p.supplier_id
        WHERE {where_sql}
        ORDER BY p.created_at DESC
        LIMIT %s OFFSET %s
        """,
        (*params, page_size, offset),
        actor_id=staff.id,
    )
    page_out = build_pagination(rows, total, page, page_size)
    page_out["data"] = [hydrate_product_color_and_attributes(r) for r in page_out["data"]]
    return page_out


@router.get("/products/{product_id}")
def get_product_detail(
    product_id: str,
    staff: StaffPrincipal = Depends(require_permission("catalog.read")),
) -> dict:
    db.ensure_suppliers_schema()
    product = db.query_one(
        """
        SELECT p.*, c.name AS category_name, c.name_ar AS category_name_ar,
               b.name AS brand_name, b.name_ar AS brand_name_ar,
               s.name AS supplier_name, s.phone AS supplier_phone,
               s.store_name AS supplier_store_name, s.store_address AS supplier_store_address
        FROM public.products p
        LEFT JOIN public.categories c ON c.id = p.category_id
        LEFT JOIN public.brands b ON b.id = p.brand_id
        LEFT JOIN public.suppliers s ON s.id = p.supplier_id
        WHERE p.id = %s
        """,
        (product_id,),
        actor_id=staff.id,
    )
    if not product:
        raise HTTPException(status_code=404, detail="المنتج غير موجود")

    variations = db.query(
        "SELECT * FROM public.product_variations WHERE product_id = %s ORDER BY created_at ASC",
        (product_id,),
        actor_id=staff.id,
    )
    movements = db.query(
        """
        SELECT im.*, pr.full_name AS actor_name
        FROM public.inventory_movements im
        LEFT JOIN public.profiles pr ON pr.id = im.created_by
        WHERE im.product_id = %s
        ORDER BY im.created_at DESC
        LIMIT 25
        """,
        (product_id,),
        actor_id=staff.id,
    )
    product_out = hydrate_product_color_and_attributes(
        serialize_row(product) or {},
        serialize_rows(variations),
    )
    return {
        "success": True,
        "data": product_out,
        "variations": serialize_rows(variations),
        "movements": serialize_rows(movements),
    }


@router.post("/products")
def create_product(
    payload: ProductPayload,
    staff: StaffPrincipal = Depends(require_permission("catalog.write")),
) -> dict:
    db.ensure_suppliers_schema()
    if payload.sale_price is not None and payload.sale_price >= payload.price:
        raise HTTPException(status_code=400, detail="سعر العرض يجب أن يكون أقل من السعر الأساسي")

    images = payload.images or ([payload.thumbnail] if payload.thumbnail else [])
    thumbnail = payload.thumbnail or (images[0] if images else None)
    prepared_attrs = prepare_attributes_for_storage(payload.attributes, payload.color_media)
    clean_supplier_id = (payload.supplier_id or "").strip() or None

    with db.transaction(actor_id=staff.id) as conn:
        row = conn.execute(
            """
            INSERT INTO public.products (
              sku, name, name_ar, name_en, description, description_ar, description_en,
              price, sale_price, cost_price, category_id, brand_id, supplier_id,
              stock, low_stock_threshold, has_variations, thumbnail, images,
              is_featured, is_yemeni, is_active, attributes
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                payload.sku or None,
                payload.name.strip(),
                payload.name_ar or payload.name.strip(),
                payload.name_en or payload.name.strip(),
                payload.description,
                payload.description_ar or payload.description,
                payload.description_en or payload.description,
                payload.price,
                payload.sale_price,
                payload.cost_price,
                payload.category_id or None,
                payload.brand_id or None,
                clean_supplier_id,
                payload.stock,
                payload.low_stock_threshold,
                payload.has_variations,
                thumbnail,
                images,
                payload.is_featured,
                payload.is_yemeni,
                payload.is_active,
                adapt_jsonb(prepared_attrs),
            ),
        ).fetchone()

        if row and payload.stock > 0:
            conn.execute(
                """
                INSERT INTO public.inventory_movements (product_id, change_qty, balance_after, reason, notes, created_by)
                VALUES (%s, %s, %s, 'initial', 'رصيد افتتاحي عند إنشاء المنتج', %s)
                """,
                (row["id"], payload.stock, payload.stock, staff.id),
            )

    db.audit(
        staff.id,
        "product.created",
        "product",
        row["id"],
        new_data={"name": payload.name, "price": payload.price, "supplier_id": clean_supplier_id},
    )
    return {"success": True, "data": hydrate_product_color_and_attributes(serialize_row(row) or {})}


@router.put("/products/{product_id}")
def update_product(
    product_id: str,
    payload: ProductPayload,
    staff: StaffPrincipal = Depends(require_permission("catalog.write")),
) -> dict:
    db.ensure_suppliers_schema()
    if payload.sale_price is not None and payload.sale_price >= payload.price:
        raise HTTPException(status_code=400, detail="سعر العرض يجب أن يكون أقل من السعر الأساسي")

    images = payload.images or ([payload.thumbnail] if payload.thumbnail else [])
    thumbnail = payload.thumbnail or (images[0] if images else None)
    prepared_attrs = prepare_attributes_for_storage(payload.attributes, payload.color_media)
    clean_supplier_id = (payload.supplier_id or "").strip() or None

    with db.transaction(actor_id=staff.id) as conn:
        prev = conn.execute(
            "SELECT stock FROM public.products WHERE id = %s FOR UPDATE",
            (product_id,),
        ).fetchone()
        if not prev:
            raise HTTPException(status_code=404, detail="المنتج غير موجود")

        row = conn.execute(
            """
            UPDATE public.products
            SET sku = %s, name = %s, name_ar = %s, name_en = %s,
                description = %s, description_ar = %s, description_en = %s,
                price = %s, sale_price = %s, cost_price = %s,
                category_id = %s, brand_id = %s, supplier_id = %s, stock = %s, low_stock_threshold = %s,
                has_variations = %s, thumbnail = %s, images = %s,
                is_featured = %s, is_yemeni = %s, is_active = %s, attributes = %s, updated_at = NOW()
            WHERE id = %s
            RETURNING *
            """,
            (
                payload.sku or None,
                payload.name.strip(),
                payload.name_ar or payload.name.strip(),
                payload.name_en or payload.name.strip(),
                payload.description,
                payload.description_ar or payload.description,
                payload.description_en or payload.description,
                payload.price,
                payload.sale_price,
                payload.cost_price,
                payload.category_id or None,
                payload.brand_id or None,
                clean_supplier_id,
                payload.stock,
                payload.low_stock_threshold,
                payload.has_variations,
                thumbnail,
                images,
                payload.is_featured,
                payload.is_yemeni,
                payload.is_active,
                adapt_jsonb(prepared_attrs),
                product_id,
            ),
        ).fetchone()
        delta = int(payload.stock) - int(prev.get("stock") or 0)
        if delta != 0:
            conn.execute(
                """
                INSERT INTO public.inventory_movements (
                  product_id, variation_id, order_id, change_qty, balance_after, reason, notes, created_by
                )
                VALUES (%s, NULL, NULL, %s, %s, 'adjustment', 'تعديل المخزون من بطاقة المنتج', %s)
                """,
                (product_id, delta, int(payload.stock), staff.id),
            )

    db.audit(
        staff.id,
        "product.updated",
        "product",
        product_id,
        new_data={"name": payload.name, "price": payload.price, "supplier_id": clean_supplier_id},
    )
    return {"success": True, "data": hydrate_product_color_and_attributes(serialize_row(row) or {})}


@router.delete("/products/{product_id}")
def delete_product(
    product_id: str,
    staff: StaffPrincipal = Depends(require_permission("catalog.write")),
) -> dict:
    deleted = db.query_one("DELETE FROM public.products WHERE id = %s RETURNING id, name", (product_id,), actor_id=staff.id)
    if not deleted:
        raise HTTPException(status_code=404, detail="المنتج غير موجود")
    db.audit(staff.id, "product.deleted", "product", product_id, old_data=deleted)
    return {"success": True, "id": product_id}


# ==================== VARIATIONS ====================
def _sync_parent_variations_stock(conn: Any, product_id: str) -> None:
    conn.execute(
        """
        UPDATE public.products
        SET
          has_variations = EXISTS (SELECT 1 FROM public.product_variations WHERE product_id = %s),
          stock = COALESCE((SELECT SUM(stock) FROM public.product_variations WHERE product_id = %s AND is_active = true), stock),
          updated_at = NOW()
        WHERE id = %s
        """,
        (product_id, product_id, product_id),
    )


@router.get("/products/{product_id}/variations")
def list_variations(
    product_id: str,
    staff: StaffPrincipal = Depends(require_permission("catalog.read")),
) -> dict:
    rows = db.query(
        "SELECT * FROM public.product_variations WHERE product_id = %s ORDER BY created_at ASC",
        (product_id,),
        actor_id=staff.id,
    )
    return {"success": True, "data": serialize_rows(rows)}


@router.post("/products/{product_id}/variations")
def create_variation(
    product_id: str,
    payload: VariationPayload,
    staff: StaffPrincipal = Depends(require_permission("catalog.write")),
) -> dict:
    if payload.sale_price is not None and payload.sale_price >= payload.price:
        raise HTTPException(status_code=400, detail="سعر العرض يجب أن يكون أقل من السعر الأساسي")

    with db.transaction(actor_id=staff.id) as conn:
        row = conn.execute(
            """
            INSERT INTO public.product_variations (product_id, sku, attributes, price, sale_price, stock, image_url, is_active)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                product_id,
                payload.sku or None,
                adapt_jsonb(payload.attributes),
                payload.price,
                payload.sale_price,
                payload.stock,
                payload.image_url,
                payload.is_active,
            ),
        ).fetchone()
        _sync_parent_variations_stock(conn, product_id)

    db.audit(staff.id, "variation.created", "product_variation", row["id"], new_data=row)
    return {"success": True, "data": serialize_row(row)}


@router.put("/variations/{variation_id}")
def update_variation(
    variation_id: str,
    payload: VariationPayload,
    staff: StaffPrincipal = Depends(require_permission("inventory.write")),
) -> dict:
    if payload.sale_price is not None and payload.sale_price >= payload.price:
        raise HTTPException(status_code=400, detail="سعر العرض يجب أن يكون أقل من السعر الأساسي")

    with db.transaction(actor_id=staff.id) as conn:
        existing = conn.execute(
            "SELECT * FROM public.product_variations WHERE id = %s FOR UPDATE",
            (variation_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="المتغير غير موجود")

        # Warehouse staff without catalog.write can only adjust stock, not prices/SKU/attributes
        if not staff.can("catalog.write"):
            price_changed = float(existing["price"]) != float(payload.price)
            sale_changed = (
                float(existing["sale_price"]) if existing.get("sale_price") is not None else None
            ) != payload.sale_price
            if (
                price_changed
                or sale_changed
                or (existing.get("sku") or None) != (payload.sku or None)
                or (existing.get("attributes") or {}) != (payload.attributes or {})
                or bool(existing.get("is_active", True)) != bool(payload.is_active)
            ):
                raise HTTPException(
                    status_code=403,
                    detail="صلاحيات المستودع تقتصر على تعديل كمية المخزون فقط، وليس السعر أو بيانات المتغير",
                )

        row = conn.execute(
            """
            UPDATE public.product_variations
            SET sku = %s, attributes = %s, price = %s, sale_price = %s,
                stock = %s, image_url = %s, is_active = %s, updated_at = NOW()
            WHERE id = %s
            RETURNING *
            """,
            (
                payload.sku or None,
                adapt_jsonb(payload.attributes),
                payload.price,
                payload.sale_price,
                payload.stock,
                payload.image_url,
                payload.is_active,
                variation_id,
            ),
        ).fetchone()
        _sync_parent_variations_stock(conn, str(row["product_id"]))

    db.audit(staff.id, "variation.updated", "product_variation", variation_id, new_data=row)
    return {"success": True, "data": serialize_row(row)}


@router.delete("/variations/{variation_id}")
def delete_variation(
    variation_id: str,
    staff: StaffPrincipal = Depends(require_permission("catalog.write")),
) -> dict:
    with db.transaction(actor_id=staff.id) as conn:
        deleted = conn.execute(
            "DELETE FROM public.product_variations WHERE id = %s RETURNING id, product_id",
            (variation_id,),
        ).fetchone()
        if not deleted:
            raise HTTPException(status_code=404, detail="المتغير غير موجود")
        _sync_parent_variations_stock(conn, str(deleted["product_id"]))

    db.audit(staff.id, "variation.deleted", "product_variation", variation_id)
    return {"success": True, "id": variation_id}


# ==================== INVENTORY LEDGER ====================
@router.get("/inventory/movements")
def list_inventory_movements(
    product_id: Optional[str] = None,
    reason: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    staff: StaffPrincipal = Depends(require_permission("inventory.read")),
) -> dict:
    conditions = ["1=1"]
    params: list[Any] = []
    if product_id:
        conditions.append("im.product_id = %s")
        params.append(product_id)
    if reason:
        conditions.append("im.reason = %s")
        params.append(reason)

    where_sql = " AND ".join(conditions)
    total_row = db.query_one(
        f"SELECT COUNT(*)::int AS total FROM public.inventory_movements im WHERE {where_sql}",
        tuple(params),
        actor_id=staff.id,
    )
    total = total_row["total"] if total_row else 0
    offset = (page - 1) * page_size

    rows = db.query(
        f"""
        SELECT
          im.*,
          p.name AS product_name, p.name_ar AS product_name_ar, p.sku AS product_sku,
          pv.attributes AS variation_attributes,
          o.order_number,
          pr.full_name AS actor_name
        FROM public.inventory_movements im
        LEFT JOIN public.products p ON p.id = im.product_id
        LEFT JOIN public.product_variations pv ON pv.id = im.variation_id
        LEFT JOIN public.orders o ON o.id = im.order_id
        LEFT JOIN public.profiles pr ON pr.id = im.created_by
        WHERE {where_sql}
        ORDER BY im.created_at DESC
        LIMIT %s OFFSET %s
        """,
        (*params, page_size, offset),
        actor_id=staff.id,
    )
    page_out = build_pagination(rows, total, page, page_size)
    page_out["data"] = [hydrate_product_color_and_attributes(r) for r in page_out["data"]]
    return page_out


@router.post("/inventory/adjust")
def adjust_inventory(
    payload: InventoryAdjustRequest,
    staff: StaffPrincipal = Depends(require_permission("inventory.write")),
) -> dict:
    if payload.reason not in INVENTORY_REASONS:
        raise HTTPException(status_code=400, detail="سبب تعديل المخزون غير صالح")
    result = db.call_rpc(
        "adjust_inventory",
        [
            payload.product_id,
            payload.variation_id,
            payload.change_qty,
            payload.reason,
            payload.notes.strip(),
        ],
        actor_id=staff.id,
    )
    return {"success": True, "data": result}
