"""Lightweight thread-safe sliding-window rate limiter for FastAPI endpoints."""

from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque
from typing import Callable

from fastapi import HTTPException, Request, status

_LOCK = threading.Lock()
_BUCKETS: dict[str, deque[float]] = defaultdict(deque)


def reset_rate_limits() -> None:
    """Clear in-memory rate-limit state (useful in tests)."""
    with _LOCK:
        _BUCKETS.clear()


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").strip()
    if forwarded:
        return forwarded.split(",")[0].strip()
    real_ip = request.headers.get("x-real-ip", "").strip()
    if real_ip:
        return real_ip
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def rate_limit(
    bucket: str,
    *,
    max_requests: int = 20,
    window_seconds: int = 60,
) -> Callable[[Request], None]:
    """FastAPI dependency enforcing sliding-window rate limits per client IP."""

    def _dependency(request: Request) -> None:
        if os.getenv("DISABLE_RATE_LIMIT", "").lower() == "true":
            return
        if os.getenv("PYTEST_CURRENT_TEST") and os.getenv("ENABLE_TEST_RATE_LIMIT", "").lower() != "true":
            return

        now = time.monotonic()
        cutoff = now - window_seconds
        key = f"{bucket}:{_client_ip(request)}"

        with _LOCK:
            q = _BUCKETS[key]
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= max_requests:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="تم تجاوز الحد المسموح من المحاولات، يرجى المحاولة لاحقاً",
                )
            q.append(now)

    return _dependency
