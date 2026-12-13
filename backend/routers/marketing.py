"""Marketing router: banners, coupons + usage tracking, and flash sales."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from backend.db import db
from backend.helpers import serialize_row, serialize_rows
from backend.security import StaffPrincipal, require_permission

router = APIRouter(prefix="/api", tags=["Marketing"])

VALID_ACTION_TYPES = ("product", "category", "brand", "url", "none")


# ==================== BANNERS ====================
class BannerPayload(BaseModel):
    image_url: str
    title: Optional[str] = None
    subtitle: Optional[str] = None
    action_url: Optional[str] = None
    action_type: str = "none"
    sort_order: int = 0
    is_active: bool = True
    start_date: Optional[str] = None
    end_date: Optional[str] = None

    @field_validator("image_url")
    @classmethod
    def validate_image_url(cls, value: str) -> str:
        clean = str(value or "").strip()
        if not clean:
            raise ValueError("يرجى رفع صورة البانر أو إدخال رابط الصورة أولاً")
        return clean


@router.get("/banners")
def list_banners(staff: StaffPrincipal = Depends(require_permission("marketing.read"))) -> dict:
    rows = db.query(
        "SELECT * FROM public.banners ORDER BY sort_order ASC, created_at DESC",
        actor_id=staff.id,
    )
    return {"success": True, "data": serialize_rows(rows)}


@router.post("/banners")
def create_banner(
    payload: BannerPayload,
    staff: StaffPrincipal = Depends(require_permission("marketing.write")),
) -> dict:
    if payload.action_type not in VALID_ACTION_TYPES:
        raise HTTPException(status_code=400, detail="نوع الرابط غير صالح")
    row = db.query_one(
        """
        INSERT INTO public.banners (
          image_url, title, subtitle, action_url, action_type, sort_order, is_active, start_date, end_date
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (
            payload.image_url.strip(),
            payload.title,
            payload.subtitle,
            payload.action_url,
            payload.action_type,
            payload.sort_order,
            payload.is_active,
            payload.start_date or None,
            payload.end_date or None,
        ),
        actor_id=staff.id,
    )
    db.audit(staff.id, "banner.created", "banner", row["id"], new_data=row)
    return {"success": True, "data": serialize_row(row)}


@router.put("/banners/{banner_id}")
def update_banner(
    banner_id: str,
    payload: BannerPayload,
    staff: StaffPrincipal = Depends(require_permission("marketing.write")),
) -> dict:
    if payload.action_type not in VALID_ACTION_TYPES:
        raise HTTPException(status_code=400, detail="نوع الرابط غير صالح")
    row = db.query_one(
        """
        UPDATE public.banners
        SET image_url = %s, title = %s, subtitle = %s, action_url = %s,
            action_type = %s, sort_order = %s, is_active = %s,
            start_date = %s, end_date = %s, updated_at = NOW()
        WHERE id = %s
        RETURNING *
        """,
        (
            payload.image_url.strip(),
            payload.title,
            payload.subtitle,
            payload.action_url,
            payload.action_type,
            payload.sort_order,
            payload.is_active,
            payload.start_date or None,
            payload.end_date or None,
            banner_id,
        ),
        actor_id=staff.id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="البانر غير موجود")
    db.audit(staff.id, "banner.updated", "banner", banner_id, new_data=row)
    return {"success": True, "data": serialize_row(row)}


@router.delete("/banners/{banner_id}")
def delete_banner(
    banner_id: str,
    staff: StaffPrincipal = Depends(require_permission("marketing.write")),
) -> dict:
    deleted = db.query_one("DELETE FROM public.banners WHERE id = %s RETURNING id, title", (banner_id,), actor_id=staff.id)
    if not deleted:
        raise HTTPException(status_code=404, detail="البانر غير موجود")
    db.audit(staff.id, "banner.deleted", "banner", banner_id, old_data=deleted)
    return {"success": True, "id": banner_id}


# ==================== COUPONS ====================
class CouponPayload(BaseModel):
    code: str = Field(..., min_length=2)
    description: Optional[str] = None
    discount_type: str = Field(..., pattern="^(percentage|fixed)$")
    discount_value: float = Field(..., gt=0)
    min_order_amount: float = Field(default=0, ge=0)
    max_discount: Optional[float] = Field(default=None, ge=0)
    usage_limit: Optional[int] = Field(default=None, ge=1)
    per_user_limit: Optional[int] = Field(default=1, ge=1)
    is_active: bool = True
    starts_at: Optional[str] = None
    expires_at: Optional[str] = None


class CouponValidateRequest(BaseModel):
    code: str
    subtotal: float = Field(..., ge=0)
    user_id: Optional[str] = None


@router.get("/coupons")
def list_coupons(staff: StaffPrincipal = Depends(require_permission("marketing.read"))) -> dict:
    rows = db.query(
        """
        SELECT c.*, COUNT(cu.id)::int AS tracked_usages
        FROM public.coupons c
        LEFT JOIN public.coupon_usages cu ON cu.coupon_id = c.id
        GROUP BY c.id
        ORDER BY c.created_at DESC
        """,
        actor_id=staff.id,
    )
    return {"success": True, "data": serialize_rows(rows)}


@router.post("/coupons")
def create_coupon(
    payload: CouponPayload,
    staff: StaffPrincipal = Depends(require_permission("marketing.write")),
) -> dict:
    if payload.discount_type == "percentage" and payload.discount_value > 100:
        raise HTTPException(status_code=400, detail="نسبة الخصم لا يمكن أن تتجاوز 100%")
    row = db.query_one(
        """
        INSERT INTO public.coupons (
          code, description, discount_type, discount_value, min_order_amount,
          max_discount, usage_limit, per_user_limit, is_active, starts_at, expires_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (
            payload.code.strip().upper(),
            payload.description,
            payload.discount_type,
            payload.discount_value,
            payload.min_order_amount,
            payload.max_discount,
            payload.usage_limit,
            payload.per_user_limit,
            payload.is_active,
            payload.starts_at or None,
            payload.expires_at or None,
        ),
        actor_id=staff.id,
    )
    db.audit(staff.id, "coupon.created", "coupon", row["id"], new_data=row)
    return {"success": True, "data": serialize_row(row)}


@router.put("/coupons/{coupon_id}")
def update_coupon(
    coupon_id: str,
    payload: CouponPayload,
    staff: StaffPrincipal = Depends(require_permission("marketing.write")),
) -> dict:
    if payload.discount_type == "percentage" and payload.discount_value > 100:
        raise HTTPException(status_code=400, detail="نسبة الخصم لا يمكن أن تتجاوز 100%")
    row = db.query_one(
        """
        UPDATE public.coupons
        SET code = %s, description = %s, discount_type = %s, discount_value = %s,
            min_order_amount = %s, max_discount = %s, usage_limit = %s,
            per_user_limit = %s, is_active = %s, starts_at = %s, expires_at = %s,
            updated_at = NOW()
        WHERE id = %s
        RETURNING *
        """,
        (
            payload.code.strip().upper(),
            payload.description,
            payload.discount_type,
            payload.discount_value,
            payload.min_order_amount,
            payload.max_discount,
            payload.usage_limit,
            payload.per_user_limit,
            payload.is_active,
            payload.starts_at or None,
            payload.expires_at or None,
            coupon_id,
        ),
        actor_id=staff.id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="الكوبون غير موجود")
    db.audit(staff.id, "coupon.updated", "coupon", coupon_id, new_data=row)
    return {"success": True, "data": serialize_row(row)}


@router.delete("/coupons/{coupon_id}")
def delete_coupon(
    coupon_id: str,
    staff: StaffPrincipal = Depends(require_permission("marketing.write")),
) -> dict:
    deleted = db.query_one("DELETE FROM public.coupons WHERE id = %s RETURNING id, code", (coupon_id,), actor_id=staff.id)
    if not deleted:
        raise HTTPException(status_code=404, detail="الكوبون غير موجود")
    db.audit(staff.id, "coupon.deleted", "coupon", coupon_id, old_data=deleted)
    return {"success": True, "id": coupon_id}


@router.get("/coupons/{coupon_id}/usages")
def list_coupon_usages(
    coupon_id: str,
    staff: StaffPrincipal = Depends(require_permission("marketing.read")),
) -> dict:
    rows = db.query(
        """
        SELECT cu.*, p.full_name AS customer_name, p.phone AS customer_phone, o.order_number, o.total AS order_total
        FROM public.coupon_usages cu
        LEFT JOIN public.profiles p ON p.id = cu.user_id
        LEFT JOIN public.orders o ON o.id = cu.order_id
        WHERE cu.coupon_id = %s
        ORDER BY cu.used_at DESC
        """,
        (coupon_id,),
        actor_id=staff.id,
    )
    return {"success": True, "data": serialize_rows(rows)}


@router.post("/coupons/validate")
def validate_coupon_endpoint(
    payload: CouponValidateRequest,
    staff: StaffPrincipal = Depends(require_permission("marketing.read")),
) -> dict:
    row = db.query_one(
        "SELECT public.validate_coupon(%s::text, %s::uuid, %s::numeric) AS result",
        (payload.code, payload.user_id or None, payload.subtotal),
        actor_id=staff.id,
    )
    res = row["result"] if row else None
    return {"success": True, "data": res}


# ==================== FLASH SALES ====================
class FlashSalePayload(BaseModel):
    title: str = Field(..., min_length=2)
    description: Optional[str] = None
    starts_at: str
    ends_at: str
    is_active: bool = True


class FlashSaleItemPayload(BaseModel):
    product_id: str
    flash_price: float = Field(..., ge=0)
    stock_limit: Optional[int] = Field(default=None, ge=1)
    sort_order: int = 0


@router.get("/flash-sales")
def list_flash_sales(staff: StaffPrincipal = Depends(require_permission("marketing.read"))) -> dict:
    sales = db.query("SELECT * FROM public.flash_sales ORDER BY starts_at DESC", actor_id=staff.id)
    items = db.query(
        """
        SELECT fsi.*, p.name AS product_name, p.name_ar AS product_name_ar,
               p.price AS original_price, p.thumbnail, p.stock AS current_stock
        FROM public.flash_sale_items fsi
        JOIN public.products p ON p.id = fsi.product_id
        ORDER BY fsi.sort_order ASC
        """,
        actor_id=staff.id,
    )
    grouped: dict[str, list[dict]] = {}
    for item in serialize_rows(items):
        grouped.setdefault(item["flash_sale_id"], []).append(item)

    result = []
    for sale in serialize_rows(sales):
        sale["items"] = grouped.get(sale["id"], [])
        result.append(sale)
    return {"success": True, "data": result}


@router.post("/flash-sales")
def create_flash_sale(
    payload: FlashSalePayload,
    staff: StaffPrincipal = Depends(require_permission("marketing.write")),
) -> dict:
    row = db.query_one(
        """
        INSERT INTO public.flash_sales (title, description, starts_at, ends_at, is_active)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING *
        """,
        (payload.title.strip(), payload.description, payload.starts_at, payload.ends_at, payload.is_active),
        actor_id=staff.id,
    )
    db.audit(staff.id, "flash_sale.created", "flash_sale", row["id"], new_data=row)
    return {"success": True, "data": serialize_row(row)}


@router.put("/flash-sales/{sale_id}")
def update_flash_sale(
    sale_id: str,
    payload: FlashSalePayload,
    staff: StaffPrincipal = Depends(require_permission("marketing.write")),
) -> dict:
    row = db.query_one(
        """
        UPDATE public.flash_sales
        SET title = %s, description = %s, starts_at = %s, ends_at = %s, is_active = %s, updated_at = NOW()
        WHERE id = %s
        RETURNING *
        """,
        (payload.title.strip(), payload.description, payload.starts_at, payload.ends_at, payload.is_active, sale_id),
        actor_id=staff.id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="الحملة غير موجودة")
    db.audit(staff.id, "flash_sale.updated", "flash_sale", sale_id, new_data=row)
    return {"success": True, "data": serialize_row(row)}


@router.delete("/flash-sales/{sale_id}")
def delete_flash_sale(
    sale_id: str,
    staff: StaffPrincipal = Depends(require_permission("marketing.write")),
) -> dict:
    deleted = db.query_one("DELETE FROM public.flash_sales WHERE id = %s RETURNING id, title", (sale_id,), actor_id=staff.id)
    if not deleted:
        raise HTTPException(status_code=404, detail="الحملة غير موجودة")
    db.audit(staff.id, "flash_sale.deleted", "flash_sale", sale_id, old_data=deleted)
    return {"success": True, "id": sale_id}


@router.post("/flash-sales/{sale_id}/items")
def upsert_flash_sale_item(
    sale_id: str,
    payload: FlashSaleItemPayload,
    staff: StaffPrincipal = Depends(require_permission("marketing.write")),
) -> dict:
    row = db.query_one(
        """
        INSERT INTO public.flash_sale_items (flash_sale_id, product_id, flash_price, stock_limit, sort_order)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (flash_sale_id, product_id) DO UPDATE SET
          flash_price = EXCLUDED.flash_price,
          stock_limit = EXCLUDED.stock_limit,
          sort_order = EXCLUDED.sort_order
        RETURNING *
        """,
        (sale_id, payload.product_id, payload.flash_price, payload.stock_limit, payload.sort_order),
        actor_id=staff.id,
    )
    db.audit(staff.id, "flash_sale_item.upserted", "flash_sale_item", row["id"], new_data=row)
    return {"success": True, "data": serialize_row(row)}


@router.delete("/flash-sales/{sale_id}/items/{item_id}")
def remove_flash_sale_item(
    sale_id: str,
    item_id: str,
    staff: StaffPrincipal = Depends(require_permission("marketing.write")),
) -> dict:
    deleted = db.query_one(
        "DELETE FROM public.flash_sale_items WHERE id = %s AND flash_sale_id = %s RETURNING id",
        (item_id, sale_id),
        actor_id=staff.id,
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="العنصر غير موجود")
    return {"success": True, "id": item_id}
