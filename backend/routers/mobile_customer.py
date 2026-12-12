"""Authenticated customer endpoints: profile, addresses, cart, wishlist, reviews, chat, notifications, FCM."""

from __future__ import annotations

import asyncio
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from backend.db import adapt_jsonb, db
from backend.helpers import serialize_row, serialize_rows
from backend.realtime import realtime_hub
from backend.routers.mobile_storefront import PUBLIC_PRODUCT_COLUMNS, _hydrate_products
from backend.security import CustomerPrincipal, get_current_customer
from backend.uploads import (
    save_validated_image,
    sign_media_url,
    stream_read_upload,
)

router = APIRouter(prefix="/api/mobile", tags=["Mobile Customer"])


def _save_customer_upload(bucket: str, content: bytes, filename: str | None) -> str:
    saved = save_validated_image(bucket, content, filename)
    return saved["url"]


# ==================== PROFILE ====================

class CustomerProfileUpdateRequest(BaseModel):
    full_name: Optional[str] = Field(default=None, max_length=120)
    phone: Optional[str] = Field(default=None, max_length=32)
    avatar_url: Optional[str] = None


@router.get("/profile")
def get_profile(customer: CustomerPrincipal = Depends(get_current_customer)) -> dict[str, Any]:
    row = db.query_one(
        """
        SELECT id, email, full_name, phone, avatar_url, role, is_blocked, blocked_reason, last_seen_at, created_at, updated_at
        FROM public.profiles
        WHERE id = %s
        """,
        (customer.id,),
        actor_id=customer.id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="الملف الشخصي غير موجود")
    return {"success": True, "data": serialize_row(row)}


@router.put("/profile")
def update_profile(
    payload: CustomerProfileUpdateRequest,
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    row = db.query_one(
        """
        UPDATE public.profiles
        SET full_name = COALESCE(%s, full_name),
            phone = COALESCE(%s, phone),
            avatar_url = COALESCE(%s, avatar_url),
            updated_at = NOW()
        WHERE id = %s
        RETURNING id, email, full_name, phone, avatar_url, role, is_blocked, blocked_reason, last_seen_at, created_at, updated_at
        """,
        (
            payload.full_name.strip() if payload.full_name is not None else None,
            payload.phone.strip() if payload.phone is not None else None,
            payload.avatar_url,
            customer.id,
        ),
        actor_id=customer.id,
    )
    return {"success": True, "data": serialize_row(row)}


@router.post("/profile/avatar")
async def upload_profile_avatar(
    file: UploadFile = File(...),
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    content = await stream_read_upload(file)
    url = await asyncio.to_thread(_save_customer_upload, "avatars", content, file.filename)
    await asyncio.to_thread(
        db.execute,
        "UPDATE public.profiles SET avatar_url = %s, updated_at = NOW() WHERE id = %s",
        (url, customer.id),
        customer.id,
    )
    return {"success": True, "url": url}


@router.delete("/profile/avatar")
def delete_profile_avatar(customer: CustomerPrincipal = Depends(get_current_customer)) -> dict[str, Any]:
    db.execute(
        "UPDATE public.profiles SET avatar_url = NULL, updated_at = NOW() WHERE id = %s",
        (customer.id,),
        actor_id=customer.id,
    )
    return {"success": True}


# ==================== ADDRESSES ====================

class AddressPayload(BaseModel):
    full_name: Optional[str] = Field(default=None, max_length=120)
    phone: Optional[str] = Field(default=None, max_length=32)
    address_line1: str = Field(..., min_length=2)
    address_line2: Optional[str] = None
    city: str = Field(..., min_length=2)
    state: Optional[str] = None
    postal_code: Optional[str] = None
    country: str = ""
    is_default: bool = False
    latitude: Optional[float] = None
    longitude: Optional[float] = None


@router.get("/addresses")
def list_addresses(customer: CustomerPrincipal = Depends(get_current_customer)) -> dict[str, Any]:
    rows = db.query(
        """
        SELECT * FROM public.addresses
        WHERE user_id = %s
        ORDER BY is_default DESC, created_at DESC
        """,
        (customer.id,),
        actor_id=customer.id,
    )
    return {"success": True, "data": serialize_rows(rows)}


@router.get("/addresses/{address_id}")
def get_address(address_id: str, customer: CustomerPrincipal = Depends(get_current_customer)) -> dict[str, Any]:
    row = db.query_one(
        "SELECT * FROM public.addresses WHERE id = %s AND user_id = %s",
        (address_id, customer.id),
        actor_id=customer.id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="العنوان غير موجود")
    return {"success": True, "data": serialize_row(row)}


@router.post("/addresses")
def create_address(
    payload: AddressPayload,
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    resolved_name = (payload.full_name or "").strip() or (customer.full_name or "").strip() or "عميل"
    resolved_phone = (payload.phone or "").strip() or (customer.phone or "").strip() or ""
    with db.transaction(actor_id=customer.id) as conn:
        if payload.is_default:
            conn.execute(
                "UPDATE public.addresses SET is_default = false WHERE user_id = %s",
                (customer.id,),
            )
        row = conn.execute(
            """
            INSERT INTO public.addresses (
              user_id, full_name, phone, address_line1, address_line2,
              city, state, postal_code, country, is_default, latitude, longitude
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                customer.id,
                resolved_name,
                resolved_phone,
                payload.address_line1.strip(),
                payload.address_line2.strip() if payload.address_line2 else None,
                payload.city.strip(),
                payload.state.strip() if payload.state else None,
                payload.postal_code.strip() if payload.postal_code else None,
                payload.country.strip(),
                payload.is_default,
                payload.latitude,
                payload.longitude,
            ),
        ).fetchone()
    return {"success": True, "data": serialize_row(row)}


@router.put("/addresses/{address_id}")
def update_address(
    address_id: str,
    payload: AddressPayload,
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    resolved_name = (payload.full_name or "").strip() or (customer.full_name or "").strip() or "عميل"
    resolved_phone = (payload.phone or "").strip() or (customer.phone or "").strip() or ""
    with db.transaction(actor_id=customer.id) as conn:
        if payload.is_default:
            conn.execute(
                "UPDATE public.addresses SET is_default = false WHERE user_id = %s",
                (customer.id,),
            )
        row = conn.execute(
            """
            UPDATE public.addresses
            SET full_name = %s, phone = %s, address_line1 = %s, address_line2 = %s,
                city = %s, state = %s, postal_code = %s, country = %s,
                is_default = %s, latitude = %s, longitude = %s, updated_at = NOW()
            WHERE id = %s AND user_id = %s
            RETURNING *
            """,
            (
                resolved_name,
                resolved_phone,
                payload.address_line1.strip(),
                payload.address_line2.strip() if payload.address_line2 else None,
                payload.city.strip(),
                payload.state.strip() if payload.state else None,
                payload.postal_code.strip() if payload.postal_code else None,
                payload.country.strip(),
                payload.is_default,
                payload.latitude,
                payload.longitude,
                address_id,
                customer.id,
            ),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="العنوان غير موجود")
    return {"success": True, "data": serialize_row(row)}


@router.delete("/addresses/{address_id}")
def delete_address(address_id: str, customer: CustomerPrincipal = Depends(get_current_customer)) -> dict[str, Any]:
    deleted = db.query_one(
        "DELETE FROM public.addresses WHERE id = %s AND user_id = %s RETURNING id",
        (address_id, customer.id),
        actor_id=customer.id,
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="العنوان غير موجود")
    return {"success": True, "id": address_id}


# ==================== WISHLIST ====================

class WishlistAddRequest(BaseModel):
    product_id: str


@router.get("/wishlist")
def list_wishlist(customer: CustomerPrincipal = Depends(get_current_customer)) -> dict[str, Any]:
    rows = db.query(
        f"""
        SELECT {PUBLIC_PRODUCT_COLUMNS},
               w.id AS _wl_id, w.user_id AS _wl_user_id, w.product_id AS _wl_product_id, w.created_at AS _wl_created_at,
               c.name AS _cat_name, c.name_ar AS _cat_name_ar, c.name_en AS _cat_name_en,
               b.name AS _brand_name, b.name_ar AS _brand_name_ar, b.name_en AS _brand_name_en
        FROM public.wishlist w
        JOIN public.products p ON p.id = w.product_id AND p.is_active = true
        LEFT JOIN public.categories c ON c.id = p.category_id
        LEFT JOIN public.brands b ON b.id = p.brand_id
        WHERE w.user_id = %s
        ORDER BY w.created_at DESC
        """,
        (customer.id,),
        actor_id=customer.id,
    )
    if not rows:
        return {"success": True, "data": []}

    wl_meta = []
    prod_rows = []
    for r in rows:
        wl_meta.append(
            {
                "id": str(r["_wl_id"]),
                "user_id": str(r["_wl_user_id"]),
                "product_id": str(r["_wl_product_id"]),
                "created_at": r["_wl_created_at"].isoformat() if r["_wl_created_at"] else None,
            }
        )
        pr = {k: v for k, v in r.items() if not k.startswith("_wl_") and k != "user_id" and k != "product_id"}
        pr["id"] = r["_wl_product_id"]
        prod_rows.append(pr)

    hydrated = _hydrate_products(prod_rows)
    out = []
    for meta, prod in zip(wl_meta, hydrated):
        meta["products"] = prod
        out.append(meta)
    return {"success": True, "data": out}


@router.post("/wishlist")
def add_to_wishlist(
    payload: WishlistAddRequest,
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    row = db.query_one(
        """
        INSERT INTO public.wishlist (user_id, product_id)
        VALUES (%s, %s)
        ON CONFLICT (user_id, product_id) DO UPDATE SET product_id = EXCLUDED.product_id
        RETURNING *
        """,
        (customer.id, payload.product_id),
        actor_id=customer.id,
    )
    return {"success": True, "data": serialize_row(row)}


@router.delete("/wishlist/{product_id}")
def remove_from_wishlist(
    product_id: str,
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    db.execute(
        "DELETE FROM public.wishlist WHERE user_id = %s AND product_id = %s",
        (customer.id, product_id),
        actor_id=customer.id,
    )
    return {"success": True}


# ==================== CART ====================

class CartAddRequest(BaseModel):
    product_id: str
    variation_id: Optional[str] = None
    quantity: int = Field(default=1, ge=1, le=99)
    selected_attributes: Optional[dict[str, Any]] = None


class CartUpdateRequest(BaseModel):
    quantity: int = Field(..., ge=0, le=99)


class CartSyncRequest(BaseModel):
    items: list[CartAddRequest] = Field(default_factory=list, max_length=50)


def _fetch_hydrated_cart(user_id: str) -> list[dict[str, Any]]:
    rows = db.query(
        f"""
        SELECT ci.id AS _ci_id, ci.user_id AS _ci_user_id, ci.product_id AS _ci_product_id,
               ci.variation_id AS _ci_variation_id, ci.quantity AS _ci_quantity,
               ci.selected_attributes AS _ci_selected_attributes,
               ci.created_at AS _ci_created_at, ci.updated_at AS _ci_updated_at,
               {PUBLIC_PRODUCT_COLUMNS},
               c.name AS _cat_name, c.name_ar AS _cat_name_ar, c.name_en AS _cat_name_en,
               b.name AS _brand_name, b.name_ar AS _brand_name_ar, b.name_en AS _brand_name_en
        FROM public.cart_items ci
        JOIN public.products p ON p.id = ci.product_id
        LEFT JOIN public.categories c ON c.id = p.category_id
        LEFT JOIN public.brands b ON b.id = p.brand_id
        WHERE ci.user_id = %s
        ORDER BY ci.created_at DESC
        """,
        (user_id,),
        actor_id=user_id,
    )
    if not rows:
        return []

    var_ids = [r["_ci_variation_id"] for r in rows if r.get("_ci_variation_id")]
    var_map: dict[str, dict[str, Any]] = {}
    if var_ids:
        v_rows = db.query(
            "SELECT * FROM public.product_variations WHERE id = ANY(%s::uuid[])",
            (var_ids,),
            actor_id=user_id,
        )
        for v in v_rows:
            var_map[str(v["id"])] = serialize_row(v) or {}

    ci_meta = []
    prod_rows = []
    for r in rows:
        vid = str(r["_ci_variation_id"]) if r.get("_ci_variation_id") else None
        ci_meta.append(
            {
                "id": str(r["_ci_id"]),
                "user_id": str(r["_ci_user_id"]),
                "product_id": str(r["_ci_product_id"]),
                "variation_id": vid,
                "quantity": int(r["_ci_quantity"]),
                "selected_attributes": r["_ci_selected_attributes"],
                "created_at": r["_ci_created_at"].isoformat() if r["_ci_created_at"] else None,
                "updated_at": r["_ci_updated_at"].isoformat() if r["_ci_updated_at"] else None,
                "product_variations": var_map.get(vid) if vid else None,
            }
        )
        pr = {k: v for k, v in r.items() if not k.startswith("_ci_")}
        pr["id"] = r["_ci_product_id"]
        prod_rows.append(pr)

    hydrated_prods = _hydrate_products(prod_rows)
    out = []
    for meta, prod in zip(ci_meta, hydrated_prods):
        meta["products"] = prod
        out.append(meta)
    return out


def _validate_cart_stock(conn: Any, product_id: str, variation_id: str | None, desired_qty: int) -> int:
    prod = conn.execute(
        "SELECT id, is_active, stock FROM public.products WHERE id = %s",
        (product_id,),
    ).fetchone()
    if not prod or not prod.get("is_active"):
        raise HTTPException(status_code=400, detail="المنتج غير متوفر حالياً")
    available = int(prod.get("stock") or 0)
    if variation_id:
        var = conn.execute(
            "SELECT id, is_active, stock FROM public.product_variations WHERE id = %s AND product_id = %s",
            (variation_id, product_id),
        ).fetchone()
        if not var or not var.get("is_active"):
            raise HTTPException(status_code=400, detail="خيار المنتج المحدد غير متوفر")
        available = int(var.get("stock") or 0)
    if available <= 0:
        raise HTTPException(status_code=400, detail="المنتج غير متوفر في المخزون حالياً")
    return min(desired_qty, available)


def _upsert_cart_item(
    conn: Any,
    user_id: str,
    product_id: str,
    variation_id: str | None,
    quantity: int,
    selected_attributes: dict[str, Any] | None,
    *,
    strict: bool = True,
) -> str | None:
    attr_json = adapt_jsonb(selected_attributes)
    existing = conn.execute(
        """
        SELECT id, quantity
        FROM public.cart_items
        WHERE user_id = %s
          AND product_id = %s
          AND COALESCE(variation_id::text, '') = COALESCE(%s, '')
          AND COALESCE(md5(selected_attributes::text), '') = COALESCE(md5(%s::jsonb::text), '')
        LIMIT 1
        """,
        (user_id, product_id, variation_id, attr_json),
    ).fetchone()

    desired_qty = (int(existing["quantity"]) + quantity) if existing else quantity
    try:
        capped_qty = _validate_cart_stock(conn, product_id, variation_id, desired_qty)
    except HTTPException:
        if not strict:
            return None
        raise
    if strict and capped_qty < desired_qty:
        raise HTTPException(
            status_code=400,
            detail=f"الكمية المتاحة في المخزون هي {capped_qty} فقط",
        )

    if existing:
        conn.execute(
            "UPDATE public.cart_items SET quantity = %s, updated_at = NOW() WHERE id = %s",
            (capped_qty, existing["id"]),
        )
        return str(existing["id"])

    row = conn.execute(
        """
        INSERT INTO public.cart_items (user_id, product_id, variation_id, quantity, selected_attributes)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING id
        """,
        (user_id, product_id, variation_id, capped_qty, attr_json),
    ).fetchone()
    return str(row["id"])


@router.get("/cart")
def get_cart(customer: CustomerPrincipal = Depends(get_current_customer)) -> dict[str, Any]:
    return {"success": True, "data": _fetch_hydrated_cart(customer.id)}


@router.post("/cart")
def add_to_cart(
    payload: CartAddRequest,
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    with db.transaction(actor_id=customer.id) as conn:
        item_id = _upsert_cart_item(
            conn,
            customer.id,
            payload.product_id,
            payload.variation_id,
            payload.quantity,
            payload.selected_attributes,
        )
    items = _fetch_hydrated_cart(customer.id)
    matched = next((i for i in items if i["id"] == item_id), None)
    return {"success": True, "data": matched}


@router.post("/cart/sync")
def sync_guest_cart(
    payload: CartSyncRequest,
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    with db.transaction(actor_id=customer.id) as conn:
        for item in payload.items:
            _upsert_cart_item(
                conn,
                customer.id,
                item.product_id,
                item.variation_id,
                item.quantity,
                item.selected_attributes,
                strict=False,
            )
    return {"success": True, "data": _fetch_hydrated_cart(customer.id)}


@router.patch("/cart/{item_id}")
def update_cart_item(
    item_id: str,
    payload: CartUpdateRequest,
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    if payload.quantity <= 0:
        db.execute(
            "DELETE FROM public.cart_items WHERE id = %s AND user_id = %s",
            (item_id, customer.id),
            actor_id=customer.id,
        )
        return {"success": True, "deleted": True}

    with db.transaction(actor_id=customer.id) as conn:
        existing = conn.execute(
            "SELECT id, product_id::text, variation_id::text FROM public.cart_items WHERE id = %s AND user_id = %s",
            (item_id, customer.id),
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="عنصر السلة غير موجود")
        capped = _validate_cart_stock(conn, existing["product_id"], existing.get("variation_id"), payload.quantity)
        if capped < payload.quantity:
            raise HTTPException(status_code=400, detail=f"الكمية المتاحة في المخزون هي {capped} فقط")
        conn.execute(
            "UPDATE public.cart_items SET quantity = %s, updated_at = NOW() WHERE id = %s AND user_id = %s",
            (payload.quantity, item_id, customer.id),
        )
    items = _fetch_hydrated_cart(customer.id)
    matched = next((i for i in items if i["id"] == item_id), None)
    return {"success": True, "data": matched}


@router.delete("/cart/{item_id}")
def remove_cart_item(
    item_id: str,
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    db.execute(
        "DELETE FROM public.cart_items WHERE id = %s AND user_id = %s",
        (item_id, customer.id),
        actor_id=customer.id,
    )
    return {"success": True}


@router.delete("/cart")
def clear_cart(customer: CustomerPrincipal = Depends(get_current_customer)) -> dict[str, Any]:
    db.execute(
        "DELETE FROM public.cart_items WHERE user_id = %s",
        (customer.id,),
        actor_id=customer.id,
    )
    return {"success": True}


# ==================== REVIEWS ====================

class ReviewCreateRequest(BaseModel):
    product_id: str
    rating: int = Field(..., ge=1, le=5)
    title: Optional[str] = None
    comment: Optional[str] = None
    images: Optional[list[str]] = None


class ReviewUpdateRequest(BaseModel):
    rating: int = Field(..., ge=1, le=5)
    title: Optional[str] = None
    comment: Optional[str] = None
    images: Optional[list[str]] = None


@router.post("/reviews")
def add_review(
    payload: ReviewCreateRequest,
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    existing = db.query_one(
        "SELECT id FROM public.reviews WHERE user_id = %s AND product_id = %s",
        (customer.id, payload.product_id),
        actor_id=customer.id,
    )
    if existing:
        raise HTTPException(status_code=409, detail="لقد قمت بتقييم هذا المنتج مسبقاً")

    purchased = db.query_one(
        """
        SELECT oi.id
        FROM public.order_items oi
        JOIN public.orders o ON o.id = oi.order_id
        WHERE o.user_id = %s AND oi.product_id = %s AND o.status = 'delivered'
        LIMIT 1
        """,
        (customer.id, payload.product_id),
        actor_id=customer.id,
    )
    row = db.query_one(
        """
        INSERT INTO public.reviews (
          user_id, product_id, rating, title, comment, images, is_verified_purchase
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (
            customer.id,
            payload.product_id,
            payload.rating,
            payload.title,
            payload.comment,
            payload.images,
            bool(purchased),
        ),
        actor_id=customer.id,
    )
    out = serialize_row(row) or {}
    out["profiles"] = {"full_name": customer.full_name, "avatar_url": customer.avatar_url}
    return {"success": True, "data": out}


@router.put("/reviews/{review_id}")
def update_review(
    review_id: str,
    payload: ReviewUpdateRequest,
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    row = db.query_one(
        """
        UPDATE public.reviews
        SET rating = %s, title = %s, comment = %s, images = %s, updated_at = NOW()
        WHERE id = %s AND user_id = %s
        RETURNING *
        """,
        (payload.rating, payload.title, payload.comment, payload.images, review_id, customer.id),
        actor_id=customer.id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="التقييم غير موجود")
    out = serialize_row(row) or {}
    out["profiles"] = {"full_name": customer.full_name, "avatar_url": customer.avatar_url}
    return {"success": True, "data": out}


@router.delete("/reviews/{review_id}")
def delete_review(review_id: str, customer: CustomerPrincipal = Depends(get_current_customer)) -> dict[str, Any]:
    deleted = db.query_one(
        "DELETE FROM public.reviews WHERE id = %s AND user_id = %s RETURNING id",
        (review_id, customer.id),
        actor_id=customer.id,
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="التقييم غير موجود")
    return {"success": True}


# ==================== CHAT & SUPPORT ====================

class CustomerChatSendRequest(BaseModel):
    content: str = Field(..., min_length=1)
    message_type: str = Field(default="text", pattern="^(text|image|order_ref|system)$")
    attachment_url: Optional[str] = None
    receiver_id: Optional[str] = None


@router.get("/chat/messages")
def list_chat_messages(
    page: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    offset = page * limit
    conv = db.query_one(
        """
        SELECT id::text, assigned_admin_id::text
        FROM public.support_conversations
        WHERE customer_id = %s AND status <> 'closed'
        ORDER BY last_message_at DESC
        LIMIT 1
        """,
        (customer.id,),
        actor_id=customer.id,
    )
    if conv:
        rows = db.query(
            """
            SELECT m.*, p.full_name AS _sender_name, p.avatar_url AS _sender_avatar
            FROM public.chat_messages m
            LEFT JOIN public.profiles p ON p.id = m.sender_id
            WHERE m.conversation_id = %s
            ORDER BY m.created_at DESC
            LIMIT %s OFFSET %s
            """,
            (conv["id"], limit, offset),
            actor_id=customer.id,
        )
    else:
        rows = db.query(
            """
            SELECT m.*, p.full_name AS _sender_name, p.avatar_url AS _sender_avatar
            FROM public.chat_messages m
            LEFT JOIN public.profiles p ON p.id = m.sender_id
            WHERE m.sender_id = %s OR m.receiver_id = %s
            ORDER BY m.created_at DESC
            LIMIT %s OFFSET %s
            """,
            (customer.id, customer.id, limit, offset),
            actor_id=customer.id,
        )

    out = []
    for row in rows:
        item = serialize_row(row) or {}
        s_name = item.pop("_sender_name", None)
        s_avatar = item.pop("_sender_avatar", None)
        item["sender"] = {"full_name": s_name, "avatar_url": s_avatar}
        if item.get("attachment_url"):
            item["attachment_url"] = sign_media_url(item["attachment_url"], default_bucket="chat-attachments")
        out.append(item)
    return {"success": True, "data": out, "conversation_id": conv["id"] if conv else None}


@router.post("/chat/messages")
def send_chat_message(
    payload: CustomerChatSendRequest,
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    conv = db.query_one(
        """
        SELECT id::text, assigned_admin_id::text
        FROM public.support_conversations
        WHERE customer_id = %s AND status <> 'closed'
        ORDER BY last_message_at DESC
        LIMIT 1
        """,
        (customer.id,),
        actor_id=customer.id,
    )
    receiver_id = conv["assigned_admin_id"] if conv and conv.get("assigned_admin_id") else None
    if not receiver_id:
        staff_row = db.query_one(
            """
            SELECT id::text FROM public.profiles
            WHERE role IN ('support_agent', 'store_manager', 'super_admin', 'order_operator')
              AND is_blocked = false
              AND id <> %s
            ORDER BY CASE role WHEN 'support_agent' THEN 1 WHEN 'store_manager' THEN 2 ELSE 3 END
            LIMIT 1
            """,
            (customer.id,),
        )
        receiver_id = staff_row["id"] if staff_row else customer.id

    row = db.query_one(
        """
        INSERT INTO public.chat_messages (
          conversation_id, sender_id, receiver_id, content, message_type, attachment_url
        )
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (
            conv["id"] if conv else None,
            customer.id,
            receiver_id,
            payload.content.strip(),
            payload.message_type,
            payload.attachment_url,
        ),
        actor_id=customer.id,
    )
    out = serialize_row(row) or {}
    out["sender"] = {"full_name": customer.full_name, "avatar_url": customer.avatar_url}
    if out.get("attachment_url"):
        out["attachment_url"] = sign_media_url(out["attachment_url"], default_bucket="chat-attachments")
    realtime_hub.notify_user_sync(customer.id, "chat_message", out)
    return {"success": True, "data": out}


@router.post("/chat/attachments")
async def upload_chat_attachment(
    file: UploadFile = File(...),
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    content = await stream_read_upload(file)
    url = await asyncio.to_thread(_save_customer_upload, "chat-attachments", content, file.filename)
    return {"success": True, "url": url}


@router.post("/chat/read")
def mark_chat_read(customer: CustomerPrincipal = Depends(get_current_customer)) -> dict[str, Any]:
    with db.transaction(actor_id=customer.id) as conn:
        conn.execute(
            """
            UPDATE public.chat_messages
            SET is_read = true
            WHERE receiver_id = %s AND is_read = false
            """,
            (customer.id,),
        )
        conn.execute(
            "UPDATE public.support_conversations SET unread_customer_count = 0 WHERE customer_id = %s",
            (customer.id,),
        )
    return {"success": True}


# ==================== NOTIFICATIONS & FCM TOKENS ====================

class FcmTokenRequest(BaseModel):
    token: str = Field(..., min_length=10)
    platform: str = Field(default="android", pattern="^(android|ios|web|macos|unknown)$")
    device_name: Optional[str] = None


class FcmTokenDeleteRequest(BaseModel):
    token: str = Field(..., min_length=10)


@router.get("/notifications")
def list_notifications(
    page: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    offset = page * limit
    rows = db.query(
        """
        SELECT * FROM public.notifications
        WHERE user_id = %s
        ORDER BY created_at DESC
        LIMIT %s OFFSET %s
        """,
        (customer.id, limit, offset),
        actor_id=customer.id,
    )
    return {"success": True, "data": serialize_rows(rows)}


@router.get("/notifications/unread-count")
def get_unread_notifications_count(customer: CustomerPrincipal = Depends(get_current_customer)) -> dict[str, Any]:
    row = db.query_one(
        "SELECT COUNT(*)::int AS count FROM public.notifications WHERE user_id = %s AND is_read = false",
        (customer.id,),
        actor_id=customer.id,
    )
    return {"success": True, "count": int(row["count"]) if row else 0}


@router.post("/notifications/{notification_id}/read")
def mark_notification_read(
    notification_id: str,
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    db.execute(
        "UPDATE public.notifications SET is_read = true WHERE id = %s AND user_id = %s",
        (notification_id, customer.id),
        actor_id=customer.id,
    )
    return {"success": True}


@router.post("/notifications/read-all")
def mark_all_notifications_read(customer: CustomerPrincipal = Depends(get_current_customer)) -> dict[str, Any]:
    db.execute(
        "UPDATE public.notifications SET is_read = true WHERE user_id = %s AND is_read = false",
        (customer.id,),
        actor_id=customer.id,
    )
    return {"success": True}


@router.delete("/notifications/{notification_id}")
def delete_notification(
    notification_id: str,
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    db.execute(
        "DELETE FROM public.notifications WHERE id = %s AND user_id = %s",
        (notification_id, customer.id),
        actor_id=customer.id,
    )
    return {"success": True}


@router.delete("/notifications")
def delete_all_notifications(customer: CustomerPrincipal = Depends(get_current_customer)) -> dict[str, Any]:
    db.execute(
        "DELETE FROM public.notifications WHERE user_id = %s",
        (customer.id,),
        actor_id=customer.id,
    )
    return {"success": True}


@router.post("/devices/fcm-token")
def register_fcm_token(
    payload: FcmTokenRequest,
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    clean_token = payload.token.strip()
    with db.transaction(actor_id=customer.id) as conn:
        conn.execute(
            "UPDATE public.device_tokens SET is_active = false WHERE token = %s AND user_id <> %s",
            (clean_token, customer.id),
        )
        row = conn.execute(
            """
            INSERT INTO public.device_tokens (user_id, token, platform, device_name, is_active, last_seen_at)
            VALUES (%s, %s, %s, %s, true, NOW())
            ON CONFLICT (user_id, token) DO UPDATE SET
              platform = EXCLUDED.platform,
              device_name = COALESCE(EXCLUDED.device_name, public.device_tokens.device_name),
              is_active = true,
              last_seen_at = NOW(),
              updated_at = NOW()
            RETURNING id, user_id, platform, is_active
            """,
            (customer.id, clean_token, payload.platform, payload.device_name),
        ).fetchone()
    return {"success": True, "data": serialize_row(row)}


@router.delete("/devices/fcm-token")
def unregister_fcm_token(
    payload: FcmTokenDeleteRequest,
    customer: CustomerPrincipal = Depends(get_current_customer),
) -> dict[str, Any]:
    db.execute(
        "UPDATE public.device_tokens SET is_active = false WHERE token = %s AND user_id = %s",
        (payload.token.strip(), customer.id),
        actor_id=customer.id,
    )
    return {"success": True}
