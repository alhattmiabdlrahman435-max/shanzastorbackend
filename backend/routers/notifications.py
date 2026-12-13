"""Push/in-app notification campaigns and targeted fan-out router."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.db import adapt_jsonb, db
from backend.fcm import is_fcm_configured, send_push_to_topic, send_push_to_users
from backend.helpers import serialize_row, serialize_rows
from backend.realtime import realtime_hub
from backend.security import StaffPrincipal, require_permission

router = APIRouter(prefix="/api/notifications", tags=["Notifications"])


class CampaignCreateRequest(BaseModel):
    title: str = Field(..., min_length=2)
    body: str = Field(..., min_length=2)
    type: str = Field(default="promotion", pattern="^(promotion|promo|order|system|chat)$")
    target_audience: str = Field(default="all", pattern="^(all|governorate|user)$")
    target_value: Optional[str] = None
    data: dict[str, Any] = Field(default_factory=dict)


@router.get("/campaigns")
def list_campaigns(staff: StaffPrincipal = Depends(require_permission("notifications.read"))) -> dict:
    rows = db.query(
        """
        SELECT nc.*, p.full_name AS created_by_name
        FROM public.notification_campaigns nc
        LEFT JOIN public.profiles p ON p.id = nc.created_by
        ORDER BY nc.created_at DESC
        LIMIT 100
        """,
        actor_id=staff.id,
    )
    return {"success": True, "data": serialize_rows(rows)}


@router.post("/campaigns")
def send_campaign(
    payload: CampaignCreateRequest,
    staff: StaffPrincipal = Depends(require_permission("notifications.single")),
) -> dict:
    if payload.target_audience in ("all", "governorate") and not staff.can("notifications.broadcast"):
        raise HTTPException(
            status_code=403,
            detail="الحملات الجماعية مخصصة لمدير النظام ومدير المتجر فقط",
        )

    if payload.target_audience == "governorate" and not payload.target_value:
        raise HTTPException(status_code=400, detail="يرجى تحديد المحافظة المستهدفة")
    if payload.target_audience == "user" and not payload.target_value:
        raise HTTPException(status_code=400, detail="يرجى تحديد العميل المستهدف")

    target_filter = {"value": payload.target_value} if payload.target_value else {}
    campaign_type = "promotion" if payload.type == "promo" else payload.type

    with db.transaction(actor_id=staff.id) as conn:
        campaign = conn.execute(
            """
            INSERT INTO public.notification_campaigns (
              title, body, type, target_audience, target_filter, data, created_by, sent_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
            RETURNING *
            """,
            (
                payload.title.strip(),
                payload.body.strip(),
                campaign_type,
                payload.target_audience,
                adapt_jsonb(target_filter),
                adapt_jsonb(payload.data),
                staff.id,
            ),
        ).fetchone()

        if payload.target_audience == "all":
            recipients = conn.execute(
                "SELECT id FROM public.profiles WHERE role = 'customer' AND is_blocked = false"
            ).fetchall()
        elif payload.target_audience == "governorate":
            recipients = conn.execute(
                """
                SELECT DISTINCT p.id
                FROM public.profiles p
                JOIN public.addresses a ON a.user_id = p.id
                WHERE p.role = 'customer' AND p.is_blocked = false AND a.city = %s
                """,
                (payload.target_value,),
            ).fetchall()
        else:
            recipients = conn.execute(
                "SELECT id FROM public.profiles WHERE id = %s",
                (payload.target_value,),
            ).fetchall()

        recipient_ids = [r["id"] for r in recipients]
        if recipient_ids:
            conn.execute(
                """
                INSERT INTO public.notifications (campaign_id, user_id, title, body, type, data)
                SELECT %s, uid, %s, %s, %s, %s
                FROM unnest(%s::uuid[]) AS uid
                """,
                (
                    campaign["id"],
                    payload.title.strip(),
                    payload.body.strip(),
                    campaign_type,
                    adapt_jsonb(payload.data),
                    recipient_ids,
                ),
            )

        updated = conn.execute(
            "UPDATE public.notification_campaigns SET sent_count = %s WHERE id = %s RETURNING *",
            (len(recipient_ids), campaign["id"]),
        ).fetchone()

    db.audit(
        staff.id,
        "notification.campaign_sent",
        "notification_campaign",
        updated["id"],
        new_data={"audience": payload.target_audience, "sent_count": len(recipient_ids)},
    )

    push_configured = is_fcm_configured()
    push_sent_count = 0
    clean_title = payload.title.strip()
    clean_body = payload.body.strip()
    data_dict = dict(payload.data)
    uid_strs = [str(uid) for uid in recipient_ids]

    if uid_strs:
        realtime_hub.broadcast_to_users_sync(
            uid_strs,
            "notification",
            {"title": clean_title, "body": clean_body, "type": campaign_type, "data": data_dict},
        )
        # For large store-wide broadcasts (>50 customers), dispatch via O(1) FCM Topic
        # so 10,000+ recipients never exceed serverless/proxy request timeouts.
        if payload.target_audience == "all" and len(uid_strs) > 50:
            topic_ok = send_push_to_topic(
                "shanza_all",
                title=clean_title,
                body=clean_body,
                data={"type": campaign_type, **data_dict},
            )
            push_sent_count = len(uid_strs) if topic_ok else 0
        else:
            push_sent_count = send_push_to_users(
                uid_strs,
                title=clean_title,
                body=clean_body,
                data={"type": campaign_type, **data_dict},
            )
    return {
        "success": True,
        "data": serialize_row(updated),
        "push_sent_count": push_sent_count,
        "push_configured": push_configured,
    }
