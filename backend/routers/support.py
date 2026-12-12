"""Live support inbox, conversations, canned templates, and agent replies router."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.db import adapt_jsonb, db
from backend.fcm import send_push_to_users
from backend.helpers import serialize_row, serialize_rows
from backend.realtime import realtime_hub
from backend.security import StaffPrincipal, require_permission
from backend.uploads import sign_media_url

router = APIRouter(prefix="/api/support", tags=["Support Chat"])

CANNED_REPLIES = [
    {
        "id": "welcome",
        "title_ar": "ترحيب وخدمة",
        "title_en": "Greeting",
        "text": "أهلاً بك في متجر شانزا (SHANZA)! يسعدنا خدمتك، كيف يمكننا مساعدتك اليوم؟",
    },
    {
        "id": "transfer_check",
        "title_ar": "جاري مراجعة الحوالة",
        "title_en": "Verifying Transfer",
        "text": "تم استلام بيانات حوالتك بنجاح، يقوم فريقنا المالي الآن بمطابقتها وسيتم تأكيد الطلب خلال دقائق.",
    },
    {
        "id": "shipped_info",
        "title_ar": "الطلب مع المندوب",
        "title_en": "Out for Delivery",
        "text": "طلبك الآن في طريقه إليك مع مندوب التوصيل وسيتواصل معك هاتفياً قبل الوصول.",
    },
    {
        "id": "return_policy",
        "title_ar": "سياسة الاستبدال والاسترجاع",
        "title_en": "Return Policy",
        "text": "يمكنك استبدال أو استرجاع المنتج خلال 7 أيام من الاستلام بشرط وجوده بحالته الأصلية.",
    },
]


class SendMessageRequest(BaseModel):
    content: str = Field(..., min_length=1)
    message_type: str = Field(default="text", pattern="^(text|image|order_ref|system)$")
    attachment_url: Optional[str] = None


class UpdateConversationRequest(BaseModel):
    status: Optional[str] = Field(default=None, pattern="^(open|pending|resolved|closed)$")
    priority: Optional[str] = Field(default=None, pattern="^(low|normal|high|urgent)$")
    assigned_admin_id: Optional[str] = None
    order_id: Optional[str] = None


@router.get("/canned-replies")
def get_canned_replies(staff: StaffPrincipal = Depends(require_permission("support.read"))) -> dict:
    return {"success": True, "data": CANNED_REPLIES}


@router.get("/conversations")
def list_conversations(
    status: Optional[str] = None,
    priority: Optional[str] = None,
    assigned_to_me: bool = Query(default=False),
    search: Optional[str] = None,
    staff: StaffPrincipal = Depends(require_permission("support.read")),
) -> dict:
    conditions = ["1=1"]
    params: list[Any] = []

    if status:
        conditions.append("sc.status = %s")
        params.append(status)
    if priority:
        conditions.append("sc.priority = %s")
        params.append(priority)
    if assigned_to_me:
        conditions.append("sc.assigned_admin_id = %s")
        params.append(staff.id)
    if search:
        like = f"%{search.strip()}%"
        conditions.append("(c.full_name ILIKE %s OR c.phone ILIKE %s OR o.order_number ILIKE %s)")
        params.extend([like, like, like])

    where_sql = " AND ".join(conditions)
    rows = db.query(
        f"""
        SELECT
          sc.*,
          c.full_name AS customer_name, c.phone AS customer_phone, c.email AS customer_email, c.avatar_url AS customer_avatar,
          a.full_name AS assigned_admin_name,
          o.order_number, o.status AS order_status, o.total AS order_total
        FROM public.support_conversations sc
        JOIN public.profiles c ON c.id = sc.customer_id
        LEFT JOIN public.profiles a ON a.id = sc.assigned_admin_id
        LEFT JOIN public.orders o ON o.id = sc.order_id
        WHERE {where_sql}
        ORDER BY sc.last_message_at DESC
        LIMIT 100
        """,
        tuple(params),
        actor_id=staff.id,
    )
    return {"success": True, "data": serialize_rows(rows)}


@router.get("/conversations/{conv_id}/messages")
def list_conversation_messages(
    conv_id: str,
    staff: StaffPrincipal = Depends(require_permission("support.read")),
) -> dict:
    conv = db.query_one(
        """
        SELECT sc.*, c.full_name AS customer_name, c.phone AS customer_phone, o.order_number
        FROM public.support_conversations sc
        JOIN public.profiles c ON c.id = sc.customer_id
        LEFT JOIN public.orders o ON o.id = sc.order_id
        WHERE sc.id = %s
        """,
        (conv_id,),
        actor_id=staff.id,
    )
    if not conv:
        raise HTTPException(status_code=404, detail="المحادثة غير موجودة")

    messages = db.query(
        """
        SELECT m.*, p.full_name AS sender_name, p.role AS sender_role, p.avatar_url AS sender_avatar
        FROM public.chat_messages m
        LEFT JOIN public.profiles p ON p.id = m.sender_id
        WHERE m.conversation_id = %s
        ORDER BY m.created_at ASC
        """,
        (conv_id,),
        actor_id=staff.id,
    )

    if staff.can("support.write") and (conv.get("unread_admin_count") or 0) > 0:
        with db.transaction(actor_id=staff.id) as conn:
            conn.execute(
                "UPDATE public.support_conversations SET unread_admin_count = 0 WHERE id = %s",
                (conv_id,),
            )
            conn.execute(
                """
                UPDATE public.chat_messages
                SET is_read = true
                WHERE conversation_id = %s AND sender_id = %s AND is_read = false
                """,
                (conv_id, conv["customer_id"]),
            )

    serialized_msgs = serialize_rows(messages)
    for m in serialized_msgs:
        if m.get("attachment_url"):
            m["attachment_url"] = sign_media_url(m["attachment_url"], default_bucket="chat-attachments")

    return {
        "success": True,
        "conversation": serialize_row(conv),
        "messages": serialized_msgs,
    }


@router.post("/conversations/{conv_id}/messages")
def send_support_message(
    conv_id: str,
    payload: SendMessageRequest,
    staff: StaffPrincipal = Depends(require_permission("support.write")),
) -> dict:
    conv = db.query_one(
        "SELECT id::text, customer_id::text FROM public.support_conversations WHERE id = %s",
        (conv_id,),
        actor_id=staff.id,
    )
    if not conv:
        raise HTTPException(status_code=404, detail="المحادثة غير موجودة")

    with db.transaction(actor_id=staff.id) as conn:
        msg = conn.execute(
            """
            INSERT INTO public.chat_messages (conversation_id, sender_id, receiver_id, content, message_type, attachment_url)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                conv_id,
                staff.id,
                conv["customer_id"],
                payload.content.strip(),
                payload.message_type,
                payload.attachment_url,
            ),
        ).fetchone()

        conn.execute(
            """
            UPDATE public.support_conversations
            SET assigned_admin_id = COALESCE(assigned_admin_id, %s),
                unread_admin_count = 0
            WHERE id = %s
            """,
            (staff.id, conv_id),
        )

        notif_inserted = conn.execute(
            """
            INSERT INTO public.notifications (user_id, title, body, type, data)
            VALUES (%s, 'رسالة جديدة من دعم SHANZA', %s, 'chat', %s)
            RETURNING id
            """,
            (
                conv["customer_id"],
                payload.content.strip()[:140],
                adapt_jsonb({"conversation_id": conv_id}),
            ),
        ).fetchone()

    msg_out = serialize_row(msg) or {}
    msg_out["sender"] = {"full_name": staff.full_name, "avatar_url": staff.avatar_url}
    realtime_hub.notify_user_sync(conv["customer_id"], "chat_message", msg_out)
    realtime_hub.notify_user_sync(
        conv["customer_id"],
        "notification",
        {
            "title": "رسالة جديدة من دعم SHANZA",
            "body": payload.content.strip()[:140],
            "type": "chat",
            "data": {"conversation_id": conv_id},
        },
    )
    push_data = {"type": "chat", "conversation_id": conv_id}
    if notif_inserted and notif_inserted.get("id"):
        push_data["notification_id"] = str(notif_inserted["id"])
    send_push_to_users(
        [conv["customer_id"]],
        title="رسالة جديدة من دعم SHANZA",
        body=payload.content.strip()[:140],
        data=push_data,
    )
    return {"success": True, "data": msg_out}


@router.put("/conversations/{conv_id}")
def update_conversation(
    conv_id: str,
    payload: UpdateConversationRequest,
    staff: StaffPrincipal = Depends(require_permission("support.write")),
) -> dict:
    row = db.query_one(
        """
        UPDATE public.support_conversations
        SET
          status = COALESCE(%s, status),
          priority = COALESCE(%s, priority),
          assigned_admin_id = COALESCE(%s, assigned_admin_id),
          order_id = COALESCE(%s, order_id),
          updated_at = NOW()
        WHERE id = %s
        RETURNING *
        """,
        (
            payload.status,
            payload.priority,
            payload.assigned_admin_id,
            payload.order_id,
            conv_id,
        ),
        actor_id=staff.id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="المحادثة غير موجودة")
    db.audit(staff.id, "support.conversation_updated", "support_conversation", conv_id, new_data=payload.model_dump())
    return {"success": True, "data": serialize_row(row)}
