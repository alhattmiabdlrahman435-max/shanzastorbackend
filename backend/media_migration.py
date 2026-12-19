"""Serverless-safe media URL reference rewriter for Cloud Storage (Backblaze B2 / R2 / Cloudinary) migrations."""

from __future__ import annotations

from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from backend.uploads import PRIVATE_BUCKETS, PUBLIC_MEDIA_URL_PREFIX, S3_PRIVATE_PREFIX


def build_r2_target_reference(bucket: str, filename: str, *, public_base_url: str) -> tuple[str, str]:
    """Return (primary_db_url_or_ref, alternate_legacy_prefix_value)."""
    if bucket in PRIVATE_BUCKETS:
        ref = f"{S3_PRIVATE_PREFIX}{bucket}/{filename}"
        return ref, ref
    base = public_base_url.strip().rstrip("/")
    if base:
        return f"{base}/{bucket}/{filename}", f"{PUBLIC_MEDIA_URL_PREFIX}{bucket}/{filename}"
    return f"{PUBLIC_MEDIA_URL_PREFIX}{bucket}/{filename}", f"/static/uploads/{bucket}/{filename}"


def rewrite_url_value(raw_url: str | None, url_map: dict[str, str]) -> str | None:
    """Rewrite legacy `/api/media/*`, `private://`, or `/static/uploads/*` strings via url_map."""
    if not raw_url or not isinstance(raw_url, str):
        return raw_url
    clean = raw_url.strip()
    if clean in url_map:
        return url_map[clean]
    no_query = clean.split("?", 1)[0]
    if no_query in url_map:
        return url_map[no_query]
    if clean.startswith("/") and clean.lstrip("/") in url_map:
        return url_map[clean.lstrip("/")]
    return raw_url


def rewrite_color_meta_images(attributes: Any, url_map: dict[str, str]) -> tuple[Any, bool]:
    """Rewrite any URLs stored inside `products.attributes['__color_meta']`."""
    if not isinstance(attributes, dict):
        return attributes, False
    meta = attributes.get("__color_meta")
    if not isinstance(meta, dict):
        return attributes, False

    changed = False
    new_meta: dict[str, Any] = {}
    for color_name, info in meta.items():
        if not isinstance(info, dict):
            new_meta[color_name] = info
            continue
        imgs = info.get("images")
        if isinstance(imgs, list):
            updated_imgs = []
            for u in imgs:
                nu = rewrite_url_value(u, url_map)
                if nu != u:
                    changed = True
                updated_imgs.append(nu)
            new_info = {**info, "images": updated_imgs}
        else:
            new_info = info
        new_meta[color_name] = new_info

    if not changed:
        return attributes, False
    return {**attributes, "__color_meta": new_meta}, True


def collect_media_url_aliases(bucket: str, filename: str, target_ref: str) -> dict[str, str]:
    aliases: dict[str, str] = {}
    if bucket in PRIVATE_BUCKETS:
        for legacy in (
            f"private://{bucket}/{filename}",
            f"/api/media/private/{bucket}/{filename}",
            f"/static/uploads/{bucket}/{filename}",
            f"static/uploads/{bucket}/{filename}",
        ):
            aliases[legacy] = target_ref
    else:
        for legacy in (
            f"{PUBLIC_MEDIA_URL_PREFIX}{bucket}/{filename}",
            f"/static/uploads/{bucket}/{filename}",
            f"static/uploads/{bucket}/{filename}",
        ):
            aliases[legacy] = target_ref
    return aliases


def rewrite_database_media_references(conn: psycopg.Connection, url_map: dict[str, str]) -> int:
    """Update single URL columns, product arrays, variations, and color metadata atomically with minimal queries."""
    changed_map = {k: v for k, v in (url_map or {}).items() if k != v}
    if not changed_map:
        return 0
    old_keys = list(changed_map.keys())
    updates = 0
    single_cols = [
        ("public.products", "thumbnail"),
        ("public.product_variations", "image_url"),
        ("public.categories", "image_url"),
        ("public.brands", "logo_url"),
        ("public.payment_accounts", "icon_url"),
        ("public.banners", "image_url"),
        ("public.in_app_messages", "portrait_image_url"),
        ("public.in_app_messages", "landscape_image_url"),
        ("public.orders", "payment_receipt_url"),
        ("public.chat_messages", "attachment_url"),
        ("public.profiles", "avatar_url"),
    ]
    for table, col in single_cols:
        matched = conn.execute(
            f"SELECT id, {col} AS val FROM {table} "
            f"WHERE {col} IS NOT NULL AND ({col} = ANY(%s) OR split_part({col}, '?', 1) = ANY(%s))",
            (old_keys, old_keys),
        ).fetchall()
        for m in matched:
            new_val = rewrite_url_value(m["val"], changed_map)
            if new_val != m["val"]:
                conn.execute(f"UPDATE {table} SET {col} = %s WHERE id = %s", (new_val, m["id"]))
                updates += 1

    rows = conn.execute(
        "SELECT id, images, attributes FROM public.products WHERE images IS NOT NULL OR attributes ? '__color_meta'"
    ).fetchall()
    for row in rows:
        imgs = row.get("images") or []
        new_imgs = [rewrite_url_value(u, changed_map) for u in imgs]
        new_attrs, attrs_changed = rewrite_color_meta_images(row.get("attributes"), changed_map)
        if new_imgs != imgs or attrs_changed:
            conn.execute(
                "UPDATE public.products SET images = %s, attributes = %s WHERE id = %s",
                (new_imgs, Jsonb(new_attrs) if new_attrs is not None else None, row["id"]),
            )
            updates += 1
    return updates
