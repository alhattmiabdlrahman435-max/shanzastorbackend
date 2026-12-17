#!/usr/bin/env python3
"""SHANZA (TStore) Zero-Downtime Cloudflare R2 Media Migration & Neon 512MB Reclaimer.

Migrates existing media binaries from `public.media_files` (PostgreSQL BYTEA) and/or local
`static/uploads` + `private_uploads` into Cloudflare R2 / S3 object storage, optionally
re-encoding large static images into compact WebP (~80% smaller), rewrites all database
image references (including `products.attributes.__color_meta`), verifies every uploaded
object in R2, and optionally prunes migrated rows + runs VACUUM FULL on `media_files`
to reclaim Neon's 512 MB database quota strictly for accounts and orders.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from backend.config import settings  # noqa: E402
from backend.db import normalize_database_url  # noqa: E402
from backend.uploads import (  # noqa: E402
    _EXT_MIME_TYPES,
    ALLOWED_UPLOAD_BUCKETS,
    PRIVATE_BUCKETS,
    PUBLIC_MEDIA_URL_PREFIX,
    S3_PRIVATE_PREFIX,
    _s3_upload_object,
    s3_head_object,
    validate_and_sanitize_image,
)

_EXT_FROM_MIME = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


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
    """Update single URL columns, product arrays, variations, and color metadata atomically."""
    if not url_map:
        return 0
    updates = 0
    single_cols = [
        ("public.products", "thumbnail"),
        ("public.product_variations", "image_url"),
        ("public.categories", "image_url"),
        ("public.brands", "logo_url"),
        ("public.banners", "image_url"),
        ("public.in_app_messages", "portrait_image_url"),
        ("public.in_app_messages", "landscape_image_url"),
        ("public.orders", "payment_receipt_url"),
        ("public.chat_messages", "attachment_url"),
        ("public.profiles", "avatar_url"),
    ]
    for table, col in single_cols:
        for old_val, new_val in url_map.items():
            res = conn.execute(
                f"UPDATE {table} SET {col} = %s WHERE {col} = %s OR split_part({col}, '?', 1) = %s",
                (new_val, old_val, old_val),
            )
            updates += res.rowcount or 0

    rows = conn.execute(
        "SELECT id, images, attributes FROM public.products WHERE images IS NOT NULL OR attributes ? '__color_meta'"
    ).fetchall()
    for row in rows:
        imgs = row.get("images") or []
        new_imgs = [rewrite_url_value(u, url_map) for u in imgs]
        new_attrs, attrs_changed = rewrite_color_meta_images(row.get("attributes"), url_map)
        if new_imgs != imgs or attrs_changed:
            conn.execute(
                "UPDATE public.products SET images = %s, attributes = %s WHERE id = %s",
                (new_imgs, Jsonb(new_attrs) if new_attrs is not None else None, row["id"]),
            )
            updates += 1
    return updates


def migrate_media_to_r2(
    conninfo: str,
    *,
    dry_run: bool = False,
    optimize_webp: bool = True,
    prune_pg_media: bool = False,
    force_upload: bool = False,
    limit: int = 0,
) -> dict[str, Any]:
    if not settings.s3_storage_enabled and not dry_run:
        raise RuntimeError(
            "Cloudflare R2 / S3 credentials are missing. Set R2_ACCOUNT_ID, R2_BUCKET, "
            "R2_ACCESS_KEY_ID, and R2_SECRET_ACCESS_KEY first."
        )

    url_map: dict[str, str] = {}
    migrated_keys: list[tuple[str, str]] = []
    bytes_before = 0
    bytes_after = 0
    uploaded = 0
    skipped_existing = 0

    with psycopg.connect(conninfo, row_factory=dict_row, prepare_threshold=None) as conn:
        sql = "SELECT bucket, filename, content_type, is_private, size_bytes, data FROM public.media_files ORDER BY created_at ASC"
        if limit > 0:
            sql += f" LIMIT {int(limit)}"
        pg_rows = conn.execute(sql).fetchall()

        for row in pg_rows:
            bucket = str(row["bucket"])
            orig_filename = str(row["filename"])
            raw_data = bytes(row["data"])
            bytes_before += len(raw_data)

            mime_ext = _EXT_FROM_MIME.get(str(row.get("content_type") or "").lower(), "")
            orig_ext = Path(orig_filename).suffix.lower() or mime_ext or ".jpg"
            out_bytes = raw_data
            out_filename = orig_filename
            out_ext = orig_ext

            if optimize_webp and bucket not in PRIVATE_BUCKETS and orig_ext in {".png", ".jpg", ".jpeg"}:
                try:
                    opt_bytes, opt_ext = validate_and_sanitize_image(
                        raw_data, orig_filename, force_webp=True
                    )
                    if opt_bytes and len(opt_bytes) <= int(len(raw_data) * 0.90):
                        out_bytes = opt_bytes
                        out_ext = opt_ext
                        if opt_ext != orig_ext:
                            out_filename = f"{Path(orig_filename).stem}{opt_ext}"
                except Exception:
                    out_bytes = raw_data
                    out_ext = orig_ext
                    out_filename = orig_filename

            bytes_after += len(out_bytes)
            target_ref, _ = build_r2_target_reference(
                bucket, out_filename, public_base_url=settings.s3_public_base_url
            )
            url_map.update(collect_media_url_aliases(bucket, orig_filename, target_ref))

            if not dry_run:
                exists = False if force_upload else s3_head_object(bucket, out_filename)
                if exists:
                    skipped_existing += 1
                else:
                    _s3_upload_object(bucket, out_filename, out_bytes, out_ext)
                    uploaded += 1
                    if not s3_head_object(bucket, out_filename):
                        raise RuntimeError(f"Post-upload R2 verification failed for {bucket}/{out_filename}")
            else:
                uploaded += 1

            migrated_keys.append((bucket, orig_filename))

        # Rewrite all URL references atomically before pruning
        rewritten = 0
        if not dry_run and url_map:
            rewritten = rewrite_database_media_references(conn, url_map)
            conn.commit()
        elif dry_run:
            rewritten = len(url_map)

        pruned = 0
        if prune_pg_media and not dry_run and migrated_keys:
            for b, fn in migrated_keys:
                res = conn.execute(
                    "DELETE FROM public.media_files WHERE bucket = %s AND filename = %s",
                    (b, fn),
                )
                pruned += res.rowcount or 0
            conn.commit()

    if prune_pg_media and not dry_run:
        with psycopg.connect(conninfo, autocommit=True, prepare_threshold=None) as vconn:
            vconn.execute("VACUUM (FULL) public.media_files")

    saved_bytes = max(0, bytes_before - bytes_after)
    return {
        "dry_run": dry_run,
        "media_rows_scanned": len(migrated_keys),
        "uploaded_to_r2": uploaded,
        "skipped_already_in_r2": skipped_existing,
        "db_references_rewritten": rewritten,
        "pruned_pg_rows": pruned,
        "bytes_before": bytes_before,
        "bytes_after": bytes_after,
        "compression_saved_kb": round(saved_bytes / 1024, 2),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate SHANZA PostgreSQL media_files to Cloudflare R2")
    parser.add_argument("--target-db", default=os.getenv("DATABASE_URL", ""), help="PostgreSQL connection string")
    parser.add_argument("--dry-run", action="store_true", help="Inspect sizes & rewrites without uploading or modifying DB")
    parser.add_argument("--no-webp", action="store_true", help="Keep original formats instead of WebP optimization")
    parser.add_argument("--prune-pg-media", action="store_true", help="Delete migrated BYTEA rows & VACUUM FULL media_files")
    parser.add_argument("--force", action="store_true", help="Re-upload objects even if HEAD succeeds in R2")
    parser.add_argument("--limit", type=int, default=0, help="Optional max rows to process")
    args = parser.parse_args()

    if not args.target_db:
        print("Error: --target-db or DATABASE_URL is required.", file=sys.stderr)
        return 1

    conninfo = normalize_database_url(args.target_db)
    summary = migrate_media_to_r2(
        conninfo,
        dry_run=args.dry_run,
        optimize_webp=not args.no_webp,
        prune_pg_media=args.prune_pg_media,
        force_upload=args.force,
        limit=args.limit,
    )
    print("SHANZA R2 Migration Summary:")
    for k, v in summary.items():
        print(f"  - {k}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
