"""In-App Messaging (Firebase-style popup/banner/card campaigns) router."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from backend.cache import build_cached_json_response, catalog_cache
from backend.db import db
from backend.helpers import serialize_row, serialize_rows
from backend.rate_limit import rate_limit
from backend.security import CustomerPrincipal, StaffPrincipal, get_optional_customer, require_permission

router = APIRouter(prefix="/api/in-app-messages", tags=["In-App Messaging"])

IN_APP_LAYOUTS = ("card", "modal", "image_only", "top_banner")
IN_APP_AUDIENCES = ("all", "governorate", "new_customers", "vip_customers", "user")
IN_APP_TRIGGERS = ("on_app_open", "on_home_view", "on_add_to_cart", "on_checkout", "on_order_placed")
IN_APP_FREQUENCIES = ("once_per_device", "once_per_day", "every_session")
IN_APP_STATUSES = ("draft", "active", "paused", "ended")
HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")


class InAppMessagePayload(BaseModel):
    campaign_name: str = Field(..., min_length=2, max_length=120)
    description: Optional[str] = None
    layout: str = "card"
    bg_color: str = "#FFFFFF"
    text_color: str = "#1E1915"
    title: Optional[str] = None
    body: Optional[str] = None
    portrait_image_url: Optional[str] = None
    landscape_image_url: Optional[str] = None
    same_landscape_image: bool = True
    primary_button_text: Optional[str] = None
    primary_button_text_color: str = "#654321"
    primary_button_action: Optional[str] = None
    secondary_button_text: Optional[str] = None
    secondary_button_text_color: str = "#77716A"
    secondary_button_action: Optional[str] = None
    target_audience: str = "all"
    target_value: Optional[str] = None
    trigger_event: str = "on_app_open"
    frequency_limit: str = "once_per_device"
    status: str = "active"
    starts_at: Optional[str] = None
    ends_at: Optional[str] = None


class InAppStatusUpdate(BaseModel):
    status: str


class InAppTrackEvent(BaseModel):
    event_type: str = Field(..., pattern="^(impression|click|dismiss)$")


def _validate_hex(color: Optional[str], field_label: str, default: str) -> str:
    clean = (color or default).strip()
    if not HEX_COLOR_RE.match(clean):
        raise HTTPException(status_code=400, detail=f"قيمة اللون غير صالحة في {field_label}")
    return clean.upper()


def _parse_iso_dt(raw: Optional[str], field_label: str) -> Optional[datetime]:
    if not raw or not raw.strip():
        return None
    try:
        return datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"صيغة التاريخ غير صالحة في {field_label}") from exc


def _validate_payload(payload: InAppMessagePayload) -> dict[str, Any]:
    if payload.layout not in IN_APP_LAYOUTS:
        raise HTTPException(status_code=400, detail="نوع تخطيط الرسالة غير صالح")
    if payload.target_audience not in IN_APP_AUDIENCES:
        raise HTTPException(status_code=400, detail="الجمهور المستهدف غير صالح")
    if payload.trigger_event not in IN_APP_TRIGGERS:
        raise HTTPException(status_code=400, detail="حدث التشغيل غير صالح")
    if payload.frequency_limit not in IN_APP_FREQUENCIES:
        raise HTTPException(status_code=400, detail="معدل التكرار غير صالح")
    if payload.status not in IN_APP_STATUSES:
        raise HTTPException(status_code=400, detail="حالة الحملة غير صالحة")

    bg_color = _validate_hex(payload.bg_color, "لون الخلفية", "#FFFFFF")
    text_color = _validate_hex(payload.text_color, "لون النص", "#1E1915")
    primary_btn_color = _validate_hex(payload.primary_button_text_color, "لون نص الزر الرئيسي", "#654321")
    secondary_btn_color = _validate_hex(payload.secondary_button_text_color, "لون نص الزر الثانوي", "#77716A")

    title = (payload.title or "").strip() or None
    body = (payload.body or "").strip() or None
    portrait_url = (payload.portrait_image_url or "").strip() or None
    landscape_url = portrait_url if payload.same_landscape_image else ((payload.landscape_image_url or "").strip() or None)
    target_val = (payload.target_value or "").strip() or None

    if payload.layout == "image_only" and not portrait_url:
        raise HTTPException(status_code=400, detail="تخطيط الصورة فقط يتطلب رفع صورة أو إدخال رابطها")
    if payload.layout != "image_only" and not title:
        raise HTTPException(status_code=400, detail="يرجى إدخال عنوان الرسالة")

    if payload.target_audience in ("governorate", "user") and not target_val:
        raise HTTPException(status_code=400, detail="يرجى تحديد القيمة المستهدفة للجمهور")

    starts_dt = _parse_iso_dt(payload.starts_at, "تاريخ البدء")
    ends_dt = _parse_iso_dt(payload.ends_at, "تاريخ الانتهاء")
    if starts_dt and ends_dt and ends_dt <= starts_dt:
        raise HTTPException(status_code=400, detail="تاريخ الانتهاء يجب أن يكون بعد تاريخ البدء")

    return {
        "campaign_name": payload.campaign_name.strip(),
        "description": (payload.description or "").strip() or None,
        "layout": payload.layout,
        "bg_color": bg_color,
        "text_color": text_color,
        "title": title,
        "body": body,
        "portrait_image_url": portrait_url,
        "landscape_image_url": landscape_url,
        "same_landscape_image": payload.same_landscape_image,
        "primary_button_text": (payload.primary_button_text or "").strip() or None,
        "primary_button_text_color": primary_btn_color,
        "primary_button_action": (payload.primary_button_action or "").strip() or None,
        "secondary_button_text": (payload.secondary_button_text or "").strip() or None,
        "secondary_button_text_color": secondary_btn_color,
        "secondary_button_action": (payload.secondary_button_action or "").strip() or None,
        "target_audience": payload.target_audience,
        "target_value": target_val,
        "trigger_event": payload.trigger_event,
        "frequency_limit": payload.frequency_limit,
        "status": payload.status,
        "starts_at": payload.starts_at.strip() if payload.starts_at and payload.starts_at.strip() else None,
        "ends_at": payload.ends_at.strip() if payload.ends_at and payload.ends_at.strip() else None,
    }


def _enrich_row(row: dict[str, Any]) -> dict[str, Any]:
    out = serialize_row(row)
    impressions = int(out.get("impressions_count") or 0)
    clicks = int(out.get("clicks_count") or 0)
    out["ctr"] = round((clicks / impressions) * 100, 1) if impressions > 0 else 0.0
    return out


@router.get("")
def list_in_app_messages(
    status: Optional[str] = None,
    layout: Optional[str] = None,
    staff: StaffPrincipal = Depends(require_permission("marketing.read")),
) -> dict:
    conditions = ["1=1"]
    params: list[Any] = []
    if status and status in IN_APP_STATUSES:
        conditions.append("m.status = %s")
        params.append(status)
    if layout and layout in IN_APP_LAYOUTS:
        conditions.append("m.layout = %s")
        params.append(layout)

    where_sql = " AND ".join(conditions)
    rows = db.query(
        f"""
        SELECT m.*, p.full_name AS created_by_name
        FROM public.in_app_messages m
        LEFT JOIN public.profiles p ON p.id = m.created_by
        WHERE {where_sql}
        ORDER BY m.created_at DESC
        """,
        tuple(params),
        actor_id=staff.id,
    )

    stats = db.query_one(
        """
        SELECT
          COUNT(*)::int AS total,
          COUNT(*) FILTER (WHERE status = 'active')::int AS active,
          COUNT(*) FILTER (WHERE status = 'draft')::int AS draft,
          COUNT(*) FILTER (WHERE status = 'paused')::int AS paused,
          COALESCE(SUM(impressions_count), 0)::int AS total_impressions,
          COALESCE(SUM(clicks_count), 0)::int AS total_clicks
        FROM public.in_app_messages
        """,
        actor_id=staff.id,
    ) or {}
    total_imp = int(stats.get("total_impressions") or 0)
    total_clk = int(stats.get("total_clicks") or 0)
    stats["avg_ctr"] = round((total_clk / total_imp) * 100, 1) if total_imp > 0 else 0.0

    return {
        "success": True,
        "data": [_enrich_row(r) for r in rows],
        "summary": stats,
    }


@router.get("/active")
def list_active_client_messages(
    request: Request,
    response: Response,
    trigger_event: Optional[str] = Query(default=None),
    governorate: Optional[str] = Query(default=None),
    customer: Optional[CustomerPrincipal] = Depends(get_optional_customer),
) -> Any:
    """Public delivery endpoint consumed by SHANZA mobile/web app SDK."""
    base_conditions = [
        "status = 'active'",
        "(starts_at IS NULL OR starts_at <= NOW())",
        "(ends_at IS NULL OR ends_at > NOW())",
    ]
    base_params: list[Any] = []
    clean_trigger = trigger_event if (trigger_event and trigger_event in IN_APP_TRIGGERS) else None
    if clean_trigger:
        base_conditions.append("trigger_event = %s")
        base_params.append(clean_trigger)

    if customer is None:
        cache_key = f"t={clean_trigger or 'any'}|g={governorate or 'none'}"

        def _compute_public() -> dict[str, Any]:
            conds = list(base_conditions)
            params = list(base_params)
            audience_clauses = ["target_audience = ANY(%s)"]
            params.append(["all"])
            if governorate:
                audience_clauses.append("(target_audience = 'governorate' AND target_value = %s)")
                params.append(governorate)
            conds.append(f"({' OR '.join(audience_clauses)})")
            rows = db.query(
                f"""
                SELECT id, campaign_name, layout, bg_color, text_color, title, body,
                       portrait_image_url, landscape_image_url, same_landscape_image,
                       primary_button_text, primary_button_text_color, primary_button_action,
                       secondary_button_text, secondary_button_text_color, secondary_button_action,
                       target_audience, target_value, trigger_event, frequency_limit, starts_at, ends_at
                FROM public.in_app_messages
                WHERE {' AND '.join(conds)}
                ORDER BY updated_at DESC
                LIMIT 20
                """,
                tuple(params),
            )
            return {"success": True, "data": serialize_rows(rows)}

        _, raw_bytes, etag, tier = catalog_cache.get_or_compute(
            "in_app_messages",
            cache_key,
            _compute_public,
            ttl_seconds=30.0,
            swr_seconds=60.0,
        )
        return build_cached_json_response(
            request,
            raw_bytes,
            etag,
            client_seconds=30,
            edge_seconds=120,
            swr_seconds=240,
            origin_cache_tier=tier,
        )

    allowed_audiences = ["all"]
    stats = db.query_one(
        """
        SELECT
          COUNT(*)::int AS orders_count,
          COALESCE(SUM(total) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0) AS total_spent
        FROM public.orders
        WHERE user_id = %s
        """,
        (customer.id,),
        actor_id=customer.id,
    ) or {}
    orders_count = int(stats.get("orders_count") or 0)
    total_spent = float(stats.get("total_spent") or 0)
    if orders_count == 0:
        allowed_audiences.append("new_customers")
    if orders_count >= 3 or total_spent >= 100000:
        allowed_audiences.append("vip_customers")
    response.headers["Cache-Control"] = "private, no-store"

    audience_clauses = ["target_audience = ANY(%s)"]
    params = list(base_params)
    params.append(allowed_audiences)
    if governorate:
        audience_clauses.append("(target_audience = 'governorate' AND target_value = %s)")
        params.append(governorate)
    audience_clauses.append("(target_audience = 'user' AND target_value = %s)")
    params.append(customer.id)
    base_conditions.append(f"({' OR '.join(audience_clauses)})")

    rows = db.query(
        f"""
        SELECT id, campaign_name, layout, bg_color, text_color, title, body,
               portrait_image_url, landscape_image_url, same_landscape_image,
               primary_button_text, primary_button_text_color, primary_button_action,
               secondary_button_text, secondary_button_text_color, secondary_button_action,
               target_audience, target_value, trigger_event, frequency_limit, starts_at, ends_at
        FROM public.in_app_messages
        WHERE {' AND '.join(base_conditions)}
        ORDER BY updated_at DESC
        LIMIT 20
        """,
        tuple(params),
    )
    return {"success": True, "data": serialize_rows(rows)}


@router.post("")
def create_in_app_message(
    payload: InAppMessagePayload,
    staff: StaffPrincipal = Depends(require_permission("marketing.write")),
) -> dict:
    clean = _validate_payload(payload)
    row = db.query_one(
        """
        INSERT INTO public.in_app_messages (
          campaign_name, description, layout, bg_color, text_color, title, body,
          portrait_image_url, landscape_image_url, same_landscape_image,
          primary_button_text, primary_button_text_color, primary_button_action,
          secondary_button_text, secondary_button_text_color, secondary_button_action,
          target_audience, target_value, trigger_event, frequency_limit,
          status, starts_at, ends_at, created_by
        )
        VALUES (
          %s, %s, %s, %s, %s, %s, %s,
          %s, %s, %s,
          %s, %s, %s,
          %s, %s, %s,
          %s, %s, %s, %s,
          %s, COALESCE(%s::timestamptz, NOW()), %s::timestamptz, %s
        )
        RETURNING *
        """,
        (
            clean["campaign_name"],
            clean["description"],
            clean["layout"],
            clean["bg_color"],
            clean["text_color"],
            clean["title"],
            clean["body"],
            clean["portrait_image_url"],
            clean["landscape_image_url"],
            clean["same_landscape_image"],
            clean["primary_button_text"],
            clean["primary_button_text_color"],
            clean["primary_button_action"],
            clean["secondary_button_text"],
            clean["secondary_button_text_color"],
            clean["secondary_button_action"],
            clean["target_audience"],
            clean["target_value"],
            clean["trigger_event"],
            clean["frequency_limit"],
            clean["status"],
            clean["starts_at"],
            clean["ends_at"],
            staff.id,
        ),
        actor_id=staff.id,
    )
    db.audit(staff.id, "in_app_message.created", "in_app_message", row["id"], new_data=row)
    return {"success": True, "data": _enrich_row(row)}


@router.put("/{message_id}")
def update_in_app_message(
    message_id: str,
    payload: InAppMessagePayload,
    staff: StaffPrincipal = Depends(require_permission("marketing.write")),
) -> dict:
    clean = _validate_payload(payload)
    row = db.query_one(
        """
        UPDATE public.in_app_messages
        SET campaign_name = %s,
            description = %s,
            layout = %s,
            bg_color = %s,
            text_color = %s,
            title = %s,
            body = %s,
            portrait_image_url = %s,
            landscape_image_url = %s,
            same_landscape_image = %s,
            primary_button_text = %s,
            primary_button_text_color = %s,
            primary_button_action = %s,
            secondary_button_text = %s,
            secondary_button_text_color = %s,
            secondary_button_action = %s,
            target_audience = %s,
            target_value = %s,
            trigger_event = %s,
            frequency_limit = %s,
            status = %s,
            starts_at = COALESCE(%s::timestamptz, starts_at),
            ends_at = %s::timestamptz,
            updated_at = NOW()
        WHERE id = %s
        RETURNING *
        """,
        (
            clean["campaign_name"],
            clean["description"],
            clean["layout"],
            clean["bg_color"],
            clean["text_color"],
            clean["title"],
            clean["body"],
            clean["portrait_image_url"],
            clean["landscape_image_url"],
            clean["same_landscape_image"],
            clean["primary_button_text"],
            clean["primary_button_text_color"],
            clean["primary_button_action"],
            clean["secondary_button_text"],
            clean["secondary_button_text_color"],
            clean["secondary_button_action"],
            clean["target_audience"],
            clean["target_value"],
            clean["trigger_event"],
            clean["frequency_limit"],
            clean["status"],
            clean["starts_at"],
            clean["ends_at"],
            message_id,
        ),
        actor_id=staff.id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="الحملة غير موجودة")
    db.audit(staff.id, "in_app_message.updated", "in_app_message", message_id, new_data=row)
    return {"success": True, "data": _enrich_row(row)}


@router.patch("/{message_id}/status")
def update_in_app_message_status(
    message_id: str,
    payload: InAppStatusUpdate,
    staff: StaffPrincipal = Depends(require_permission("marketing.write")),
) -> dict:
    if payload.status not in IN_APP_STATUSES:
        raise HTTPException(status_code=400, detail="حالة الحملة غير صالحة")
    row = db.query_one(
        """
        UPDATE public.in_app_messages
        SET status = %s, updated_at = NOW()
        WHERE id = %s
        RETURNING *
        """,
        (payload.status, message_id),
        actor_id=staff.id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="الحملة غير موجودة")
    db.audit(staff.id, "in_app_message.status_changed", "in_app_message", message_id, new_data={"status": payload.status})
    return {"success": True, "data": _enrich_row(row)}


@router.delete("/{message_id}")
def delete_in_app_message(
    message_id: str,
    staff: StaffPrincipal = Depends(require_permission("marketing.write")),
) -> dict:
    deleted = db.query_one(
        "DELETE FROM public.in_app_messages WHERE id = %s RETURNING id, campaign_name",
        (message_id,),
        actor_id=staff.id,
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="الحملة غير موجودة")
    db.audit(staff.id, "in_app_message.deleted", "in_app_message", message_id, old_data=deleted)
    return {"success": True, "id": message_id}


@router.post(
    "/{message_id}/track",
    dependencies=[Depends(rate_limit("in_app_track", max_requests=60, window_seconds=60))],
)
def track_in_app_message_event(message_id: str, payload: InAppTrackEvent) -> dict:
    column_map = {
        "impression": "impressions_count",
        "click": "clicks_count",
        "dismiss": "dismissals_count",
    }
    col = column_map[payload.event_type]
    row = db.query_one(
        f"""
        UPDATE public.in_app_messages
        SET {col} = {col} + 1
        WHERE id = %s
        RETURNING id, impressions_count, clicks_count, dismissals_count
        """,
        (message_id,),
    )
    if not row:
        raise HTTPException(status_code=404, detail="الحملة غير موجودة")
    return {"success": True, "data": serialize_row(row)}
