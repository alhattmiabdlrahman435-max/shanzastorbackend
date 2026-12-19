"""Thread-safe, RAM-bounded Edge/Origin micro-cache, Singleflight coalescing, ETag builder & Cloudflare purge."""

from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import logging
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse

from backend.config import settings

logger = logging.getLogger("shanza.cache")


class _InflightSlot:
    __slots__ = ("event", "value", "error", "waiters")

    def __init__(self) -> None:
        self.event = threading.Event()
        self.value: Any = None
        self.error: BaseException | None = None
        self.waiters: int = 0


class CatalogEdgeCache:
    """Bounded in-process SWR + singleflight cache protecting Neon 512MB / Serverless RAM."""

    def __init__(
        self,
        *,
        max_entries: int = 128,
        max_total_bytes: int = 8 * 1024 * 1024,
    ) -> None:
        self._max_entries = max(1, max_entries)
        self._max_total_bytes = max(1024, max_total_bytes)
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._inflight: dict[str, _InflightSlot] = {}
        self._total_bytes = 0
        self._version = 1
        self._hits = 0
        self._misses = 0
        self._coalesced = 0
        self._invalidations = 0
        self._last_purge_at: float | None = None

    @property
    def version(self) -> int:
        with self._lock:
            return self._version

    def _evict_if_needed(self) -> None:
        while self._entries and (
            len(self._entries) > self._max_entries or self._total_bytes > self._max_total_bytes
        ):
            _, oldest = self._entries.popitem(last=False)
            self._total_bytes = max(0, self._total_bytes - int(oldest.get("size_bytes", 0)))

    def get_or_compute(
        self,
        namespace: str,
        key_suffix: str,
        compute_fn: Callable[[], Any],
        *,
        ttl_seconds: float = 20.0,
        swr_seconds: float = 40.0,
        bypass: bool = False,
    ) -> tuple[Any, bytes, str, str]:
        """Return (payload, json_bytes, etag, cache_tier) with singleflight protection.

        - Within `ttl_seconds`: immediate memory HIT (0 SQL queries).
        - When `bypass=True` (explicit pull-to-refresh): skips stale memory cache,
          queries live data, refreshes the cached entry, and returns tier `BYPASS`.
        - Errors in `compute_fn` are never cached and propagate cleanly to waiters.
        - Serialized JSON + SHA256 ETag are computed once per miss and reused across all HITs.
        """
        cache_key = f"{namespace}:{key_suffix}"
        now = time.monotonic()

        if bypass:
            with self._lock:
                version_snapshot = self._version
                self._misses += 1
            payload = compute_fn()
            raw_bytes, etag = _encode_json_with_etag(payload, version_snapshot)
            size_bytes = len(raw_bytes) + 256
            if size_bytes <= self._max_total_bytes // 4:
                with self._lock:
                    if self._version == version_snapshot:
                        prev = self._entries.pop(cache_key, None)
                        if prev:
                            self._total_bytes = max(0, self._total_bytes - int(prev.get("size_bytes", 0)))
                        done_at = time.monotonic()
                        self._entries[cache_key] = {
                            "namespace": namespace,
                            "payload": payload,
                            "raw_bytes": raw_bytes,
                            "etag": etag,
                            "size_bytes": size_bytes,
                            "fresh_until": done_at + max(1.0, ttl_seconds),
                            "stale_until": done_at + max(1.0, ttl_seconds + swr_seconds),
                        }
                        self._total_bytes += size_bytes
                        self._evict_if_needed()
            return payload, raw_bytes, etag, "BYPASS"

        with self._lock:
            cached = self._entries.get(cache_key)
            if cached and now <= cached["fresh_until"]:
                self._entries.move_to_end(cache_key)
                self._hits += 1
                return cached["payload"], cached["raw_bytes"], cached["etag"], "HIT"

            slot = self._inflight.get(cache_key)
            if slot is not None:
                slot.waiters += 1
                self._coalesced += 1
                leader = False
            else:
                slot = _InflightSlot()
                self._inflight[cache_key] = slot
                self._misses += 1
                leader = True
            version_snapshot = self._version

        if not leader:
            slot.event.wait(timeout=20.0)
            if slot.error is not None:
                raise slot.error
            if slot.value is not None:
                payload, raw_bytes, etag = slot.value
                return payload, raw_bytes, etag, "COALESCED"
            # Defensive fallback if wait timed out cleanly
            payload = compute_fn()
            raw_bytes, etag = _encode_json_with_etag(payload, version_snapshot)
            return payload, raw_bytes, etag, "MISS"

        try:
            payload = compute_fn()
            raw_bytes, etag = _encode_json_with_etag(payload, version_snapshot)
            size_bytes = len(raw_bytes) + 256
            slot.value = (payload, raw_bytes, etag)

            # Only store if version hasn't been invalidated mid-flight and payload fits RAM cap
            if size_bytes <= self._max_total_bytes // 4:
                with self._lock:
                    if self._version == version_snapshot:
                        prev = self._entries.pop(cache_key, None)
                        if prev:
                            self._total_bytes = max(0, self._total_bytes - int(prev.get("size_bytes", 0)))
                        done_at = time.monotonic()
                        self._entries[cache_key] = {
                            "namespace": namespace,
                            "payload": payload,
                            "raw_bytes": raw_bytes,
                            "etag": etag,
                            "size_bytes": size_bytes,
                            "fresh_until": done_at + max(1.0, ttl_seconds),
                            "stale_until": done_at + max(1.0, ttl_seconds + swr_seconds),
                        }
                        self._total_bytes += size_bytes
                        self._evict_if_needed()
            return payload, raw_bytes, etag, "MISS"
        except BaseException as exc:
            slot.error = exc
            raise
        finally:
            with self._lock:
                self._inflight.pop(cache_key, None)
            slot.event.set()

    def invalidate(self, namespaces: tuple[str, ...] | None = None, *, purge_cdn: bool = True) -> int:
        """Clear matching cached entries and bump catalog version atomically."""
        removed = 0
        with self._lock:
            self._version += 1
            self._invalidations += 1
            self._last_purge_at = time.time()
            if not namespaces:
                removed = len(self._entries)
                self._entries.clear()
                self._total_bytes = 0
            else:
                ns_set = set(namespaces)
                keys_to_drop = [k for k, v in self._entries.items() if v.get("namespace") in ns_set]
                for k in keys_to_drop:
                    prev = self._entries.pop(k, None)
                    if prev:
                        self._total_bytes = max(0, self._total_bytes - int(prev.get("size_bytes", 0)))
                    removed += 1

        if purge_cdn and settings.cloudflare_purge_enabled:
            threading.Thread(
                target=_purge_cloudflare_edge_cache_sync,
                args=(namespaces,),
                daemon=True,
            ).start()
        return removed

    def stats(self) -> dict[str, Any]:
        with self._lock:
            total_reqs = self._hits + self._misses + self._coalesced
            hit_rate = round(((self._hits + self._coalesced) / total_reqs) * 100, 1) if total_reqs else 0.0
            return {
                "catalog_version": self._version,
                "entries": len(self._entries),
                "max_entries": self._max_entries,
                "ram_bytes": self._total_bytes,
                "ram_kb": round(self._total_bytes / 1024, 2),
                "max_ram_mb": round(self._max_total_bytes / (1024 * 1024), 2),
                "hits": self._hits,
                "misses": self._misses,
                "coalesced_waits": self._coalesced,
                "invalidations": self._invalidations,
                "hit_rate_percent": hit_rate,
            }

    def namespace_breakdown(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        by_ns: dict[str, dict[str, Any]] = {}
        with self._lock:
            for entry in self._entries.values():
                if float(entry.get("expires_at") or 0.0) < now:
                    continue
                ns = str(entry.get("namespace") or "other")
                bucket = by_ns.setdefault(ns, {"namespace": ns, "entries": 0, "ram_bytes": 0})
                bucket["entries"] += 1
                bucket["ram_bytes"] += int(entry.get("size_bytes") or 0)
        out = [
            {
                "namespace": v["namespace"],
                "entries": v["entries"],
                "ram_kb": round(v["ram_bytes"] / 1024.0, 2),
            }
            for v in by_ns.values()
        ]
        out.sort(key=lambda item: item["ram_kb"], reverse=True)
        return out


def _encode_json_with_etag(payload: Any, catalog_version: int) -> tuple[bytes, str]:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()[:20]
    etag = f'W/"v{catalog_version}-{digest}"'
    return raw, etag


def _etag_matches(if_none_match: str | None, etag: str) -> bool:
    if not if_none_match:
        return False
    raw = if_none_match.strip()
    if raw == "*":
        return True
    target_core = etag.removeprefix("W/").strip()
    for candidate in raw.split(","):
        clean = candidate.strip()
        if clean == etag or clean.removeprefix("W/").strip() == target_core:
            return True
    return False


def build_edge_cache_headers(
    *,
    client_seconds: int,
    edge_seconds: int,
    swr_seconds: int | None = None,
    stale_if_error: int = 600,
    etag: str | None = None,
    catalog_version: int | None = None,
    origin_cache_tier: str | None = None,
) -> dict[str, str]:
    swr = swr_seconds if swr_seconds is not None else edge_seconds * 2
    edge_directive = f"public, max-age={edge_seconds}, stale-while-revalidate={swr}, stale-if-error={stale_if_error}"
    headers: dict[str, str] = {
        "Cache-Control": (
            f"public, max-age={client_seconds}, s-maxage={edge_seconds}, "
            f"stale-while-revalidate={swr}, stale-if-error={stale_if_error}"
        ),
        "CDN-Cache-Control": edge_directive,
        "Cloudflare-CDN-Cache-Control": edge_directive,
        "Vercel-CDN-Cache-Control": edge_directive,
    }
    if etag:
        headers["ETag"] = etag
    if catalog_version is not None:
        headers["X-Catalog-Version"] = str(catalog_version)
    if origin_cache_tier:
        headers["X-Origin-Cache"] = origin_cache_tier
    return headers


def build_cached_json_response(
    request: Request | None,
    raw_bytes: bytes,
    etag: str,
    *,
    client_seconds: int = 30,
    edge_seconds: int = 60,
    swr_seconds: int | None = None,
    origin_cache_tier: str = "MISS",
    catalog_version: int | None = None,
) -> Response:
    headers = build_edge_cache_headers(
        client_seconds=client_seconds,
        edge_seconds=edge_seconds,
        swr_seconds=swr_seconds,
        etag=etag,
        catalog_version=catalog_version if catalog_version is not None else catalog_cache.version,
        origin_cache_tier=origin_cache_tier,
    )
    inm = request.headers.get("if-none-match") if request is not None else None
    if _etag_matches(inm, etag):
        return Response(status_code=304, headers=headers)
    return Response(content=raw_bytes, media_type="application/json", headers=headers)


def build_uncached_json_response(
    raw_bytes: bytes,
    etag: str,
    *,
    origin_cache_tier: str = "BYPASS",
    catalog_version: int | None = None,
) -> Response:
    """Return fresh JSON with explicit no-store headers so pull-to-refresh never gets stuck in Edge CDN."""
    ver = catalog_version if catalog_version is not None else catalog_cache.version
    headers = {
        "Cache-Control": "private, no-store, max-age=0",
        "CDN-Cache-Control": "no-store",
        "Cloudflare-CDN-Cache-Control": "no-store",
        "Vercel-CDN-Cache-Control": "no-store",
        "ETag": etag,
        "X-Catalog-Version": str(ver),
        "X-Origin-Cache": origin_cache_tier,
    }
    return Response(content=raw_bytes, media_type="application/json", headers=headers)


def _purge_cloudflare_edge_cache_sync(namespaces: tuple[str, ...] | None = None) -> None:
    """Optionally notify Cloudflare Cache API to purge public endpoints on admin mutation."""
    if not settings.cloudflare_purge_enabled:
        return
    base = settings.cdn_base_url.rstrip("/")
    if not base:
        return

    namespace_urls: dict[str, list[str]] = {
        "categories": [f"{base}/api/mobile/categories"],
        "brands": [f"{base}/api/mobile/brands", f"{base}/api/mobile/brands?featured=true"],
        "banners": [f"{base}/api/mobile/banners"],
        "products": [f"{base}/api/mobile/products"],
        "flash_sales": [f"{base}/api/mobile/storefront/flash-sales/active"],
        "shipping_zones": [f"{base}/api/mobile/storefront/shipping-zones"],
        "payment_accounts": [f"{base}/api/mobile/storefront/payment-accounts"],
        "settings": [f"{base}/api/mobile/storefront/settings"],
        "in_app_messages": [f"{base}/api/in-app-messages/active"],
    }

    if not namespaces:
        payload: dict[str, Any] = {"purge_everything": True}
    else:
        files: list[str] = []
        for ns in namespaces:
            files.extend(namespace_urls.get(ns, []))
        if not files:
            return
        payload = {"files": list(dict.fromkeys(files))[:30]}

    req = urllib.request.Request(
        f"https://api.cloudflare.com/client/v4/zones/{settings.cloudflare_zone_id}/purge_cache",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {settings.cloudflare_api_token}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            if resp.status >= 400:
                logger.warning("Cloudflare purge returned HTTP %s", resp.status)
    except Exception as exc:
        logger.debug("Cloudflare cache purge skipped: %s", exc)


def invalidate_storefront_cache(*namespaces: str, purge_cdn: bool = True) -> int:
    """Public helper called after admin catalog/marketing/settings writes."""
    ns_tuple = tuple(namespaces) if namespaces else None
    return catalog_cache.invalidate(ns_tuple, purge_cdn=purge_cdn)


catalog_cache = CatalogEdgeCache()
