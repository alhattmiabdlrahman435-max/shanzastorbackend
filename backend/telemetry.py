"""Lightweight in-process real-time telemetry ring buffer for SHANZA System Monitor."""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import os
import platform
import resource
import sys
import threading
import time
from typing import Any


def _classify_source(path: str) -> str:
    if path.startswith("/api/mobile/"):
        return "mobile"
    if path.startswith("/api/media/") or path.startswith("/static/"):
        return "media"
    if path.startswith("/api/health"):
        return "health"
    if path.startswith("/api/"):
        return "admin"
    return "web"


def _process_memory_mb() -> float:
    try:
        rss = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        if sys.platform == "darwin":
            return round(rss / (1024 * 1024), 1)
        return round(rss / 1024.0, 1)
    except Exception:
        return 0.0


class RuntimeTelemetry:
    """Thread-safe bounded metrics + live request stream with zero external dependencies."""

    def __init__(self, max_recent: int = 50) -> None:
        self._lock = threading.Lock()
        self._started_mono = time.monotonic()
        self._started_at = datetime.now(timezone.utc).isoformat()
        self._total = 0
        self._by_source: dict[str, int] = {"mobile": 0, "admin": 0, "media": 0, "health": 0, "web": 0}
        self._errors_4xx = 0
        self._errors_5xx = 0
        self._recent: deque[dict[str, Any]] = deque(maxlen=max_recent)
        self._latencies: deque[float] = deque(maxlen=250)
        self._timestamps_1m: deque[float] = deque(maxlen=2000)
        self._client_last_seen: dict[str, float] = {}

    def record_request(
        self,
        *,
        method: str,
        path: str,
        status_code: int,
        latency_ms: float,
        cache_status: str | None = None,
        client_ip: str | None = None,
    ) -> None:
        # Exclude the monitor polling endpoint itself so live traffic stays clean
        if path.startswith("/api/system/live-monitor") or path.startswith("/static/"):
            return

        now_mono = time.monotonic()
        src = _classify_source(path)
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "method": method.upper(),
            "path": path,
            "status": int(status_code),
            "latency_ms": round(float(latency_ms), 1),
            "cache": (cache_status or "").upper() or "-",
            "source": src,
        }

        with self._lock:
            self._total += 1
            self._by_source[src] = self._by_source.get(src, 0) + 1
            if 400 <= status_code < 500:
                self._errors_4xx += 1
            elif status_code >= 500:
                self._errors_5xx += 1

            self._recent.appendleft(entry)
            self._latencies.append(round(float(latency_ms), 1))
            self._timestamps_1m.append(now_mono)

            cutoff_1m = now_mono - 60.0
            while self._timestamps_1m and self._timestamps_1m[0] < cutoff_1m:
                self._timestamps_1m.popleft()

            if client_ip:
                self._client_last_seen[client_ip] = now_mono
                if len(self._client_last_seen) > 1000:
                    cutoff_15m = now_mono - 900.0
                    self._client_last_seen = {
                        ip: ts for ip, ts in self._client_last_seen.items() if ts >= cutoff_15m
                    }

    def snapshot(self, *, recent_limit: int = 30) -> dict[str, Any]:
        now_mono = time.monotonic()
        with self._lock:
            cutoff_1m = now_mono - 60.0
            while self._timestamps_1m and self._timestamps_1m[0] < cutoff_1m:
                self._timestamps_1m.popleft()

            lat_list = list(self._latencies)
            avg_ms = round(sum(lat_list) / len(lat_list), 1) if lat_list else 0.0
            if lat_list:
                sorted_lat = sorted(lat_list)
                p95_idx = min(len(sorted_lat) - 1, max(0, int(len(sorted_lat) * 0.95) - 1))
                p95_ms = round(sorted_lat[p95_idx], 1)
            else:
                p95_ms = 0.0

            total = self._total
            err_total = self._errors_4xx + self._errors_5xx
            err_rate = round((err_total / total) * 100.0, 2) if total else 0.0

            cutoff_5m = now_mono - 300.0
            cutoff_15m = now_mono - 900.0
            clients_5m = sum(1 for ts in self._client_last_seen.values() if ts >= cutoff_5m)
            clients_15m = sum(1 for ts in self._client_last_seen.values() if ts >= cutoff_15m)

            return {
                "started_at": self._started_at,
                "uptime_seconds": int(now_mono - self._started_mono),
                "python_version": platform.python_version(),
                "platform": platform.system(),
                "region": os.getenv("VERCEL_REGION") or "local",
                "is_vercel": bool(os.getenv("VERCEL")),
                "memory_mb": _process_memory_mb(),
                "active_threads": threading.active_count(),
                "total_requests": total,
                "mobile_requests": self._by_source.get("mobile", 0),
                "admin_requests": self._by_source.get("admin", 0),
                "media_requests": self._by_source.get("media", 0),
                "rpm_1m": len(self._timestamps_1m),
                "avg_latency_ms": avg_ms,
                "p95_latency_ms": p95_ms,
                "errors_4xx": self._errors_4xx,
                "errors_5xx": self._errors_5xx,
                "error_rate_pct": err_rate,
                "recent_unique_clients_5m": clients_5m,
                "recent_unique_clients_15m": clients_15m,
                "recent_requests": list(self._recent)[:recent_limit],
            }


runtime_telemetry = RuntimeTelemetry()
