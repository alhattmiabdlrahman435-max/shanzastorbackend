"""WebSocket endpoint for real-time mobile notifications, chat messages, and order updates."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from backend.realtime import realtime_hub
from backend.security import decode_mobile_access_token, load_customer_profile

router = APIRouter(tags=["Mobile Realtime"])


@router.websocket("/ws/mobile/events")
async def mobile_events_socket(websocket: WebSocket) -> None:
    token = ""
    auth_header = websocket.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
    if not token:
        token = websocket.query_params.get("token", "").strip()

    if not token:
        await websocket.close(code=4401)
        return

    try:
        claims = decode_mobile_access_token(token)
        customer = await asyncio.to_thread(load_customer_profile, str(claims["sub"]))
    except Exception:
        await websocket.close(code=4401)
        return

    await realtime_hub.connect(customer.id, websocket)
    try:
        while True:
            text = await websocket.receive_text()
            if text == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        realtime_hub.disconnect(customer.id, websocket)
    except Exception:
        realtime_hub.disconnect(customer.id, websocket)
