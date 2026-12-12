"""Customers CRM, 360-degree history view, and block/unblock management router."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from backend.db import db
from backend.helpers import build_pagination, serialize_row, serialize_rows
from backend.routers.mobile_auth import create_password_reset_code
from backend.security import StaffPrincipal, require_permission

router = APIRouter(prefix="/api/customers", tags=["Customers"])


class BlockCustomerRequest(BaseModel):
    is_blocked: bool
    blocked_reason: Optional[str] = None


@router.get("")
def list_customers(
    search: Optional[str] = None,
    is_blocked: Optional[bool] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    staff: StaffPrincipal = Depends(require_permission("customers.read")),
) -> dict:
    conditions = ["p.role = 'customer'"]
    params: list[Any] = []

    if search:
        like = f"%{search.strip()}%"
        conditions.append("(p.full_name ILIKE %s OR p.email ILIKE %s OR p.phone ILIKE %s)")
        params.extend([like, like, like])
    if is_blocked is not None:
        conditions.append("p.is_blocked = %s")
        params.append(is_blocked)

    where_sql = " AND ".join(conditions)
    total_row = db.query_one(
        f"SELECT COUNT(*)::int AS total FROM public.profiles p WHERE {where_sql}",
        tuple(params),
        actor_id=staff.id,
    )
    total = total_row["total"] if total_row else 0
    offset = (page - 1) * page_size

    rows = db.query(
        f"""
        SELECT
          p.id, p.email, p.full_name, p.phone, p.avatar_url, p.is_blocked, p.blocked_reason, p.created_at,
          COUNT(o.id)::int AS orders_count,
          COALESCE(SUM(o.total) FILTER (WHERE o.status NOT IN ('cancelled', 'refunded')), 0) AS total_spent,
          MAX(o.created_at) AS last_order_at,
          (SELECT a.city FROM public.addresses a WHERE a.user_id = p.id ORDER BY a.is_default DESC, a.created_at DESC LIMIT 1) AS primary_city
        FROM public.profiles p
        LEFT JOIN public.orders o ON o.user_id = p.id
        WHERE {where_sql}
        GROUP BY p.id
        ORDER BY p.created_at DESC
        LIMIT %s OFFSET %s
        """,
        (*params, page_size, offset),
        actor_id=staff.id,
    )
    return build_pagination(rows, total, page, page_size)


@router.get("/{customer_id}")
def get_customer_detail(
    customer_id: str,
    staff: StaffPrincipal = Depends(require_permission("customers.read")),
) -> dict:
    profile = db.query_one(
        "SELECT * FROM public.profiles WHERE id = %s AND role = 'customer'",
        (customer_id,),
        actor_id=staff.id,
    )
    if not profile:
        raise HTTPException(status_code=404, detail="العميل غير موجود")

    orders = db.query(
        """
        SELECT id, order_number, status, payment_status, payment_method, total, created_at
        FROM public.orders
        WHERE user_id = %s
        ORDER BY created_at DESC
        LIMIT 50
        """,
        (customer_id,),
        actor_id=staff.id,
    )
    addresses = db.query(
        "SELECT * FROM public.addresses WHERE user_id = %s ORDER BY is_default DESC, created_at DESC",
        (customer_id,),
        actor_id=staff.id,
    )
    reviews = db.query(
        """
        SELECT r.*, pr.name AS product_name, pr.name_ar AS product_name_ar
        FROM public.reviews r
        LEFT JOIN public.products pr ON pr.id = r.product_id
        WHERE r.user_id = %s
        ORDER BY r.created_at DESC
        """,
        (customer_id,),
        actor_id=staff.id,
    )
    total_spent = sum(
        float(o["total"] or 0)
        for o in orders
        if o["status"] not in ("cancelled", "refunded")
    )
    return {
        "success": True,
        "data": {
            "profile": serialize_row(profile),
            "orders": serialize_rows(orders),
            "addresses": serialize_rows(addresses),
            "reviews": serialize_rows(reviews),
            "stats": {
                "orders_count": len(orders),
                "total_spent": round(total_spent, 2),
                "addresses_count": len(addresses),
                "reviews_count": len(reviews),
            },
        },
    }


@router.put("/{customer_id}/block")
def block_unblock_customer(
    customer_id: str,
    payload: BlockCustomerRequest,
    staff: StaffPrincipal = Depends(require_permission("customers.block")),
) -> dict:
    existing = db.query_one(
        "SELECT id::text, role, is_blocked FROM public.profiles WHERE id = %s",
        (customer_id,),
        actor_id=staff.id,
    )
    if not existing:
        raise HTTPException(status_code=404, detail="العميل غير موجود")
    if existing["role"] != "customer":
        raise HTTPException(status_code=400, detail="إدارة حظر الموظفين تتم من شاشة إدارة الطاقم")

    reason = payload.blocked_reason.strip() if payload.is_blocked and payload.blocked_reason else None
    updated = db.query_one(
        """
        UPDATE public.profiles
        SET is_blocked = %s, blocked_reason = %s, updated_at = NOW()
        WHERE id = %s
        RETURNING id, email, full_name, is_blocked, blocked_reason
        """,
        (payload.is_blocked, reason, customer_id),
        actor_id=staff.id,
    )
    db.audit(
        staff.id,
        "customer.blocked" if payload.is_blocked else "customer.unblocked",
        "profile",
        customer_id,
        old_data={"is_blocked": existing["is_blocked"]},
        new_data={"is_blocked": payload.is_blocked, "blocked_reason": reason},
    )
    return {"success": True, "data": serialize_row(updated)}


@router.post("/{customer_id}/reset-code")
def issue_customer_reset_code(
    customer_id: str,
    staff: StaffPrincipal = Depends(require_permission("support.write")),
) -> dict:
    existing = db.query_one(
        "SELECT id::text, role, full_name, phone, email FROM public.profiles WHERE id = %s",
        (customer_id,),
        actor_id=staff.id,
    )
    if not existing or existing["role"] != "customer":
        raise HTTPException(status_code=404, detail="العميل غير موجود")

    code, expires_at = create_password_reset_code(customer_id, issued_by=staff.id, ttl_minutes=15)
    db.audit(
        staff.id,
        "customer.password_reset_code_issued",
        "profile",
        customer_id,
        new_data={"expires_at": expires_at.isoformat()},
    )
    return {
        "success": True,
        "data": {
            "customer_id": customer_id,
            "customer_name": existing.get("full_name"),
            "phone": existing.get("phone"),
            "code": code,
            "expires_at": expires_at.isoformat(),
            "ttl_minutes": 15,
        },
    }
