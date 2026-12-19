"""In-process WebSocket realtime hub for mobile chat, notifications, and order updates."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import Any

from fastapi import WebSocket

from backend.helpers import serialize_value

logger = logging.getLogger("shanza.realtime")


class RealtimeHub:
    """Tracks active WebSocket connections per user_id and pushes JSON events."""

    def __init__(self) -> None:
        self._connections: dict[str, set[WebSocket]] = defaultdict(set)
        self._loop: asyncio.AbstractEventLoop | None = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def connect(self, user_id: str, websocket: WebSocket) -> None:
        self._loop = asyncio.get_running_loop()
        await websocket.accept()
        self._connections[str(user_id)].add(websocket)

    def disconnect(self, user_id: str, websocket: WebSocket) -> None:
        uid = str(user_id)
        if uid in self._connections:
            self._connections[uid].discard(websocket)
            if not self._connections[uid]:
                del self._connections[uid]

    async def send_to_user(self, user_id: str, event_type: str, payload: Any) -> None:
        uid = str(user_id)
        sockets = list(self._connections.get(uid, ()))
        if not sockets:
            return
        message = {"type": event_type, "data": serialize_value(payload)}
        stale: list[WebSocket] = []
        for ws in sockets:
            try:
                await ws.send_json(message)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.disconnect(uid, ws)

    def notify_user_sync(self, user_id: str | None, event_type: str, payload: Any) -> None:
        """Schedule a WebSocket push safely from synchronous FastAPI handlers."""
        if not user_id:
            return
        uid = str(user_id)
        if uid not in self._connections:
            return
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(
                self.send_to_user(uid, event_type, payload),
                loop,
            )
        except Exception:
            logger.debug("Failed to schedule realtime push for user %s", uid)

    def broadcast_to_users_sync(self, user_ids: list[str], event_type: str, payload: Any) -> int:
        """Push an event only to users with an active socket, avoiding O(N) scans across 10k users."""
        if not self._connections or not user_ids:
            return 0
        connected_targets = [uid for uid in set(user_ids) if uid in self._connections]
        for uid in connected_targets:
            self.notify_user_sync(uid, event_type, payload)
        return len(connected_targets)

    def stats(self) -> dict[str, int]:
        return {
            "connected_users": len(self._connections),
            "connected_sockets": sum(len(s) for s in self._connections.values()),
        }


realtime_hub = RealtimeHub()
