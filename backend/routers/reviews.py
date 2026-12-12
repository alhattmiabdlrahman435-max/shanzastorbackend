"""Product reviews moderation, store reply, visibility toggle, and deletion router."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.db import db
from backend.helpers import build_pagination, serialize_row
from backend.security import StaffPrincipal, require_permission

router = APIRouter(prefix="/api/reviews", tags=["Reviews"])


class ReviewReplyRequest(BaseModel):
    admin_reply: str = Field(..., min_length=2)


class ReviewVisibilityRequest(BaseModel):
    is_hidden: Optional[bool] = None
    is_approved: Optional[bool] = None


@router.get("")
def list_reviews(
    rating: Optional[int] = Query(default=None, ge=1, le=5),
    is_hidden: Optional[bool] = None,
    has_reply: Optional[bool] = None,
    search: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    staff: StaffPrincipal = Depends(require_permission("reviews.read")),
) -> dict:
    conditions = ["1=1"]
    params: list[Any] = []

    if rating is not None:
        conditions.append("r.rating = %s")
        params.append(rating)
    if is_hidden is not None:
        conditions.append("r.is_hidden = %s")
        params.append(is_hidden)
    if has_reply is True:
        conditions.append("r.admin_reply IS NOT NULL AND btrim(r.admin_reply) <> ''")
    elif has_reply is False:
        conditions.append("(r.admin_reply IS NULL OR btrim(r.admin_reply) = '')")
    if search:
        like = f"%{search.strip()}%"
        conditions.append("(r.comment ILIKE %s OR r.title ILIKE %s OR p.name ILIKE %s OR u.full_name ILIKE %s)")
        params.extend([like, like, like, like])

    where_sql = " AND ".join(conditions)
    total_row = db.query_one(
        f"""
        SELECT COUNT(*)::int AS total
        FROM public.reviews r
        LEFT JOIN public.products p ON p.id = r.product_id
        LEFT JOIN public.profiles u ON u.id = r.user_id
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
          r.*,
          p.name AS product_name, p.name_ar AS product_name_ar, p.thumbnail AS product_thumbnail,
          u.full_name AS customer_name, u.avatar_url AS customer_avatar,
          rp.full_name AS replied_by_name
        FROM public.reviews r
        LEFT JOIN public.products p ON p.id = r.product_id
        LEFT JOIN public.profiles u ON u.id = r.user_id
        LEFT JOIN public.profiles rp ON rp.id = r.replied_by
        WHERE {where_sql}
        ORDER BY r.created_at DESC
        LIMIT %s OFFSET %s
        """,
        (*params, page_size, offset),
        actor_id=staff.id,
    )
    return build_pagination(rows, total, page, page_size)


@router.put("/{review_id}/reply")
def reply_to_review(
    review_id: str,
    payload: ReviewReplyRequest,
    staff: StaffPrincipal = Depends(require_permission("reviews.reply")),
) -> dict:
    row = db.query_one(
        """
        UPDATE public.reviews
        SET admin_reply = %s, replied_by = %s, replied_at = NOW(), updated_at = NOW()
        WHERE id = %s
        RETURNING *
        """,
        (payload.admin_reply.strip(), staff.id, review_id),
        actor_id=staff.id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="التقييم غير موجود")

    if row.get("user_id"):
        db.execute(
            """
            INSERT INTO public.notifications (user_id, title, body, type)
            VALUES (%s, 'رد المتجر على تقييمك', %s, 'system')
            """,
            (row["user_id"], payload.admin_reply.strip()),
            actor_id=staff.id,
        )

    db.audit(staff.id, "review.replied", "review", review_id, new_data={"admin_reply": payload.admin_reply.strip()})
    return {"success": True, "data": serialize_row(row)}


@router.put("/{review_id}/visibility")
def update_review_visibility(
    review_id: str,
    payload: ReviewVisibilityRequest,
    staff: StaffPrincipal = Depends(require_permission("reviews.reply")),
) -> dict:
    current = db.query_one("SELECT is_hidden, is_approved FROM public.reviews WHERE id = %s", (review_id,))
    if not current:
        raise HTTPException(status_code=404, detail="التقييم غير موجود")

    new_hidden = payload.is_hidden if payload.is_hidden is not None else current["is_hidden"]
    new_approved = payload.is_approved if payload.is_approved is not None else current["is_approved"]

    row = db.query_one(
        """
        UPDATE public.reviews
        SET is_hidden = %s, is_approved = %s, updated_at = NOW()
        WHERE id = %s
        RETURNING *
        """,
        (new_hidden, new_approved, review_id),
        actor_id=staff.id,
    )
    db.audit(
        staff.id,
        "review.visibility_updated",
        "review",
        review_id,
        old_data=current,
        new_data={"is_hidden": new_hidden, "is_approved": new_approved},
    )
    return {"success": True, "data": serialize_row(row)}


@router.delete("/{review_id}")
def delete_review(
    review_id: str,
    staff: StaffPrincipal = Depends(require_permission("reviews.delete")),
) -> dict:
    deleted = db.query_one("DELETE FROM public.reviews WHERE id = %s RETURNING id, product_id", (review_id,), actor_id=staff.id)
    if not deleted:
        raise HTTPException(status_code=404, detail="التقييم غير موجود")
    db.audit(staff.id, "review.deleted", "review", review_id, old_data=deleted)
    return {"success": True, "id": review_id}
