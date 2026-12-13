#!/usr/bin/env python3
"""SHANZA (TStore) Pure PostgreSQL Cloud Migration & Media Sync Utility.

Migrates schema, local media files (into public.media_files BYTEA), and optionally
full local database contents (via pg_dump/psql) to any pure PostgreSQL host
(Neon Free Tier, Render PostgreSQL, Aiven, Railway, or VPS).
"""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from backend.db import normalize_database_url  # noqa: E402
from backend.uploads import (  # noqa: E402
    _EXT_MIME_TYPES,
    ALLOWED_UPLOAD_BUCKETS,
    PRIVATE_BUCKETS,
    PUBLIC_MEDIA_URL_PREFIX,
)

SQL_DIR = BASE_DIR / "sql"
ORDERED_MIGRATIONS = [
    "00_standalone_postgres_init.sql",
    "01_incremental_migration.sql",
    "02_rpcs_and_triggers.sql",
    "03_rls_and_storage.sql",
    "04_seed_production_only.sql",
    "05_mobile_api_support.sql",
    "06_production_hardening.sql",
    "07_scale_indexes_and_free_tier.sql",
]


def apply_migrations(conn: psycopg.Connection) -> None:
    for fname in ORDERED_MIGRATIONS:
        sql_path = SQL_DIR / fname
        if not sql_path.exists():
            raise FileNotFoundError(f"Missing SQL file: {sql_path}")
        print(f"Applying {fname} ...")
        conn.execute(sql_path.read_text(encoding="utf-8"))

    conn.execute(
        """
        ALTER TABLE public.products ADD COLUMN IF NOT EXISTS is_yemeni BOOLEAN NOT NULL DEFAULT false;
        CREATE INDEX IF NOT EXISTS idx_products_yemeni ON public.products(is_yemeni) WHERE is_yemeni = true;
        """
    )
    conn.commit()
    print("All PostgreSQL migrations applied successfully.")


def import_local_media_to_postgres(conn: psycopg.Connection) -> int:
    """Import files from static/uploads and private_uploads into public.media_files and rewrite DB URLs."""
    url_map: dict[str, str] = {}
    imported = 0

    for root, is_private in ((BASE_DIR / "static" / "uploads", False), (BASE_DIR / "private_uploads", True)):
        if not root.exists():
            continue
        for file_path in root.rglob("*"):
            if not file_path.is_file() or file_path.name.startswith("."):
                continue
            rel = file_path.relative_to(root)
            parts = rel.parts
            if len(parts) >= 2 and parts[0] in ALLOWED_UPLOAD_BUCKETS:
                bucket = parts[0]
                filename = parts[-1]
            else:
                bucket = "payment-receipts" if is_private else "general"
                filename = file_path.name

            ext = file_path.suffix.lower() or ".png"
            content_type = _EXT_MIME_TYPES.get(ext, "application/octet-stream")
            raw = file_path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            priv_flag = bucket in PRIVATE_BUCKETS

            conn.execute(
                """
                INSERT INTO public.media_files (bucket, filename, content_type, is_private, size_bytes, sha256, data)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (bucket, filename) DO UPDATE SET
                  content_type = EXCLUDED.content_type,
                  is_private = EXCLUDED.is_private,
                  size_bytes = EXCLUDED.size_bytes,
                  sha256 = EXCLUDED.sha256,
                  data = EXCLUDED.data
                """,
                (bucket, filename, content_type, priv_flag, len(raw), digest, raw),
            )
            imported += 1

            if priv_flag:
                target_ref = f"private://{bucket}/{filename}"
                url_map[f"/static/uploads/{bucket}/{filename}"] = target_ref
                url_map[f"static/uploads/{bucket}/{filename}"] = target_ref
            else:
                target_ref = f"{PUBLIC_MEDIA_URL_PREFIX}{bucket}/{filename}"
                legacy_rel = "/" + str(file_path.relative_to(BASE_DIR)).replace("\\", "/")
                url_map[legacy_rel] = target_ref
                url_map[legacy_rel.lstrip("/")] = target_ref

    if url_map:
        single_cols = [
            ("public.products", "thumbnail"),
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
                conn.execute(f"UPDATE {table} SET {col} = %s WHERE {col} = %s", (new_val, old_val))

        rows = conn.execute("SELECT id, images FROM public.products WHERE images IS NOT NULL").fetchall()
        for row in rows:
            imgs = row["images"] or []
            updated = [url_map.get(u, u) for u in imgs]
            if updated != imgs:
                conn.execute("UPDATE public.products SET images = %s WHERE id = %s", (updated, row["id"]))

    conn.commit()
    print(f"Imported {imported} media file(s) into public.media_files and rewrote {len(url_map)} URL mapping(s).")
    return imported


def copy_database_via_pg_dump(source_db: str, target_db: str) -> None:
    """Dump local pure PostgreSQL data (auth + public schemas) and restore into target PostgreSQL."""
    target_norm = normalize_database_url(target_db)
    print("Dumping source PostgreSQL database (auth + public schemas)...")
    dump_proc = subprocess.run(
        [
            "pg_dump",
            source_db,
            "--schema=auth",
            "--schema=public",
            "--data-only",
            "--column-inserts",
            "--on-conflict-do-nothing",
            "--no-owner",
            "--no-privileges",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    print("Restoring data into target PostgreSQL database...")
    subprocess.run(
        ["psql", target_norm, "-v", "ON_ERROR_STOP=1"],
        input=dump_proc.stdout,
        text=True,
        check=True,
    )
    print("Database data copy completed safely.")


def main() -> int:
    parser = argparse.ArgumentParser(description="SHANZA Pure PostgreSQL Cloud Migration Utility")
    parser.add_argument("--target-db", required=True, help="Target cloud PostgreSQL URL")
    parser.add_argument("--source-db", default="", help="Optional local PostgreSQL URL to copy data from")
    parser.add_argument("--sync-media", action="store_true", help="Import local upload files into public.media_files")
    args = parser.parse_args()

    conninfo = normalize_database_url(args.target_db)
    with psycopg.connect(conninfo, row_factory=dict_row, prepare_threshold=None) as conn:
        apply_migrations(conn)

    if args.source_db:
        copy_database_via_pg_dump(args.source_db, args.target_db)

    if args.sync_media:
        with psycopg.connect(conninfo, row_factory=dict_row, prepare_threshold=None) as conn:
            import_local_media_to_postgres(conn)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
