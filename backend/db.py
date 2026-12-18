"""PostgreSQL (psycopg3) database manager for SHANZA Admin & Mobile API."""

from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterator
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from backend.config import settings

logger = logging.getLogger("shanza.db")


class DatabaseUnavailableError(RuntimeError):
    """Raised when no database connection is configured or reachable."""


class DatabaseError(RuntimeError):
    """Raised for domain or SQL errors returned by PostgreSQL."""


def _json_safe(value: Any) -> Any:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


def adapt_jsonb(value: Any) -> Jsonb | None:
    if value is None:
        return None
    return Jsonb(_json_safe(value))


def normalize_database_url(raw_url: str) -> str:
    """Ensure cloud PostgreSQL connections (Supabase/Neon/Render) enforce SSL when sslmode is omitted."""
    clean = raw_url.strip()
    if not clean:
        return clean
    parsed = urlparse(clean)
    host = (parsed.hostname or "").lower()
    if not host or host in {"localhost", "127.0.0.1", "::1", "postgres", "db"}:
        return clean
    query_params = dict(parse_qsl(parsed.query, keep_blank_values=True))
    if "sslmode" not in query_params:
        query_params["sslmode"] = "require"
        return urlunparse(parsed._replace(query=urlencode(query_params)))
    return clean


class DatabaseManager:
    """Unified database manager prioritizing direct PostgreSQL via psycopg_pool."""

    def __init__(self) -> None:
        self._pool: ConnectionPool | None = None
        self._suppliers_schema_ensured: bool = False
        self._brand_categories_schema_ensured: bool = False
        self._schema_lock = threading.Lock()

    def ensure_suppliers_schema(self) -> None:
        """Idempotently ensure public.suppliers and products.supplier_id exist (once per process)."""
        if self._suppliers_schema_ensured or self.mode != "postgres":
            return
        with self._schema_lock:
            if self._suppliers_schema_ensured or self.mode != "postgres":
                return
            try:
                with self.transaction() as conn:
                    check = conn.execute(
                        """
                        SELECT
                          to_regclass('public.suppliers') IS NOT NULL AS has_table,
                          EXISTS (
                            SELECT 1
                            FROM information_schema.columns
                            WHERE table_schema = 'public'
                              AND table_name = 'products'
                              AND column_name = 'supplier_id'
                          ) AS has_col
                        """
                    ).fetchone()
                    if not (check and check.get("has_table") and check.get("has_col")):
                        conn.execute(
                            """
                            CREATE TABLE IF NOT EXISTS public.suppliers (
                              id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                              name TEXT NOT NULL,
                              phone TEXT NOT NULL,
                              store_name TEXT NOT NULL,
                              store_address TEXT NOT NULL,
                              notes TEXT,
                              is_active BOOLEAN NOT NULL DEFAULT true,
                              created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                              updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                            );
                            CREATE INDEX IF NOT EXISTS idx_suppliers_active
                              ON public.suppliers(is_active, created_at DESC);
                            ALTER TABLE public.products
                              ADD COLUMN IF NOT EXISTS supplier_id UUID REFERENCES public.suppliers(id) ON DELETE SET NULL;
                            CREATE INDEX IF NOT EXISTS idx_products_supplier_id
                              ON public.products(supplier_id);
                            ALTER TABLE public.suppliers ENABLE ROW LEVEL SECURITY;
                            DO $$
                            BEGIN
                              IF to_regprocedure('public.is_staff()') IS NOT NULL THEN
                                DROP POLICY IF EXISTS "Staff read all suppliers" ON public.suppliers;
                                CREATE POLICY "Staff read all suppliers" ON public.suppliers
                                  FOR SELECT USING (public.is_staff());
                              END IF;
                              IF to_regprocedure('public.has_role(text[])') IS NOT NULL THEN
                                DROP POLICY IF EXISTS "Catalog managers write suppliers" ON public.suppliers;
                                CREATE POLICY "Catalog managers write suppliers" ON public.suppliers
                                  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
                                  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));
                              END IF;
                            END $$;
                            """
                        )
                self._suppliers_schema_ensured = True
            except Exception:
                logger.exception("Failed to auto-ensure suppliers schema")

    def ensure_brand_categories_schema(self) -> None:
        """Idempotently ensure public.brand_categories M:N join table exists (once per process)."""
        if self._brand_categories_schema_ensured or self.mode != "postgres":
            return
        with self._schema_lock:
            if self._brand_categories_schema_ensured or self.mode != "postgres":
                return
            try:
                with self.transaction() as conn:
                    check = conn.execute(
                        "SELECT to_regclass('public.brand_categories') IS NOT NULL AS has_table"
                    ).fetchone()
                    if not (check and check.get("has_table")):
                        conn.execute(
                            """
                            CREATE TABLE IF NOT EXISTS public.brand_categories (
                              brand_id UUID NOT NULL REFERENCES public.brands(id) ON DELETE CASCADE,
                              category_id UUID NOT NULL REFERENCES public.categories(id) ON DELETE CASCADE,
                              created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                              PRIMARY KEY (brand_id, category_id)
                            );
                            CREATE INDEX IF NOT EXISTS idx_brand_categories_category_id
                              ON public.brand_categories(category_id, brand_id);
                            ALTER TABLE public.brand_categories ENABLE ROW LEVEL SECURITY;
                            DO $$
                            BEGIN
                              DROP POLICY IF EXISTS "Public read brand_categories" ON public.brand_categories;
                              CREATE POLICY "Public read brand_categories" ON public.brand_categories
                                FOR SELECT USING (true);
                              IF to_regprocedure('public.has_role(text[])') IS NOT NULL THEN
                                DROP POLICY IF EXISTS "Catalog managers write brand_categories" ON public.brand_categories;
                                CREATE POLICY "Catalog managers write brand_categories" ON public.brand_categories
                                  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
                                  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));
                              END IF;
                            END $$;
                            INSERT INTO public.brand_categories (brand_id, category_id)
                            SELECT DISTINCT p.brand_id, p.category_id
                            FROM public.products p
                            WHERE p.brand_id IS NOT NULL
                              AND p.category_id IS NOT NULL
                            ON CONFLICT (brand_id, category_id) DO NOTHING;
                            """
                        )
                self._brand_categories_schema_ensured = True
            except Exception:
                logger.exception("Failed to auto-ensure brand_categories schema")

    @property
    def mode(self) -> str:
        return settings.db_mode

    def _get_pool(self) -> ConnectionPool:
        if not settings.database_url:
            raise DatabaseUnavailableError(
                "DATABASE_URL is not configured in .env. Configure PostgreSQL connection string first."
            )
        if self._pool is None:
            conninfo = normalize_database_url(settings.database_url)
            self._pool = ConnectionPool(
                conninfo=conninfo,
                min_size=settings.db_pool_min,
                max_size=settings.db_pool_max,
                timeout=20.0,
                max_idle=180.0,
                max_lifetime=1800.0,
                check=ConnectionPool.check_connection,
                kwargs={
                    "row_factory": dict_row,
                    "autocommit": False,
                    # Disable server-side prepared statements for PgBouncer transaction poolers (e.g. Neon/Supabase :6543)
                    "prepare_threshold": None,
                },
                open=True,
            )
        return self._pool

    def close(self) -> None:
        if self._pool is not None:
            self._pool.close()
            self._pool = None

    @contextmanager
    def transaction(self, actor_id: str | None = None) -> Iterator[psycopg.Connection]:
        """Yield a PostgreSQL connection inside a transaction, binding actor_id and query timeout."""
        pool = self._get_pool()
        with pool.connection() as conn:
            with conn.transaction():
                if actor_id:
                    conn.execute(
                        "SELECT set_config('app.current_user_id', %s, true), set_config('statement_timeout', '15000', true)",
                        (str(actor_id),),
                    )
                else:
                    conn.execute("SELECT set_config('statement_timeout', '15000', true)")
                yield conn

    def query(
        self,
        sql: str,
        params: tuple[Any, ...] | dict[str, Any] | None = None,
        actor_id: str | None = None,
    ) -> list[dict[str, Any]]:
        try:
            with self.transaction(actor_id=actor_id) as conn:
                cur = conn.execute(sql, params)
                return list(cur.fetchall())
        except psycopg.Error as exc:
            logger.exception("PostgreSQL query error")
            raise DatabaseError(self._format_pg_error(exc)) from exc

    def query_one(
        self,
        sql: str,
        params: tuple[Any, ...] | dict[str, Any] | None = None,
        actor_id: str | None = None,
    ) -> dict[str, Any] | None:
        try:
            with self.transaction(actor_id=actor_id) as conn:
                cur = conn.execute(sql, params)
                return cur.fetchone()
        except psycopg.Error as exc:
            logger.exception("PostgreSQL query_one error")
            raise DatabaseError(self._format_pg_error(exc)) from exc

    def execute(
        self,
        sql: str,
        params: tuple[Any, ...] | dict[str, Any] | None = None,
        actor_id: str | None = None,
    ) -> int:
        try:
            with self.transaction(actor_id=actor_id) as conn:
                cur = conn.execute(sql, params)
                return cur.rowcount or 0
        except psycopg.Error as exc:
            logger.exception("PostgreSQL execute error")
            raise DatabaseError(self._format_pg_error(exc)) from exc

    def call_rpc(
        self,
        fn_name: str,
        args: list[Any] | None = None,
        actor_id: str | None = None,
    ) -> Any:
        """Invoke a PostgreSQL stored function returning JSONB or scalar."""
        params = tuple(args or [])
        placeholders = ", ".join(["%s"] * len(params))
        sql = f"SELECT public.{fn_name}({placeholders}) AS result"
        row = self.query_one(sql, params, actor_id=actor_id)
        return row["result"] if row else None

    def audit(
        self,
        actor_id: str | None,
        action: str,
        entity_type: str,
        entity_id: str | None = None,
        old_data: Any = None,
        new_data: Any = None,
    ) -> None:
        """Write an immutable entry to admin_audit_logs (best-effort inside postgres mode)."""
        if not settings.database_url:
            return
        try:
            self.execute(
                """
                INSERT INTO public.admin_audit_logs (actor_id, action, entity_type, entity_id, old_data, new_data)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    actor_id,
                    action,
                    entity_type,
                    str(entity_id) if entity_id is not None else None,
                    adapt_jsonb(old_data),
                    adapt_jsonb(new_data),
                ),
                actor_id=actor_id,
            )
        except Exception:
            logger.warning("Failed to record audit log for %s:%s", entity_type, entity_id)

    def check_health(self) -> dict[str, Any]:
        """Inspect active DB connection and verify whether SRS migration tables are installed."""
        info: dict[str, Any] = {
            "mode": self.mode,
            "connected": False,
            "schema_ready": False,
            "missing_tables": [],
            "postgres_version": None,
        }
        required_tables = [
            "profiles",
            "categories",
            "brands",
            "brand_categories",
            "suppliers",
            "products",
            "product_variations",
            "inventory_movements",
            "shipping_zones",
            "payment_accounts",
            "coupons",
            "coupon_usages",
            "orders",
            "order_items",
            "order_status_history",
            "reviews",
            "banners",
            "flash_sales",
            "flash_sale_items",
            "support_conversations",
            "chat_messages",
            "notification_campaigns",
            "notifications",
            "store_settings",
            "admin_audit_logs",
            "in_app_messages",
            "addresses",
            "cart_items",
            "wishlist",
            "device_tokens",
            "refresh_tokens",
        ]
        if self.mode == "postgres":
            try:
                self.ensure_suppliers_schema()
                self.ensure_brand_categories_schema()
                ver_row = self.query_one("SELECT version() AS ver")
                info["postgres_version"] = ver_row["ver"] if ver_row else None
                info["connected"] = True
                rows = self.query(
                    """
                    SELECT tablename
                    FROM pg_tables
                    WHERE schemaname = 'public'
                    """
                )
                existing = {r["tablename"] for r in rows}
                missing = [t for t in required_tables if t not in existing]
                info["missing_tables"] = missing
                info["schema_ready"] = len(missing) == 0
            except Exception as exc:
                info["error"] = str(exc)
        return info

    @staticmethod
    def _format_pg_error(exc: psycopg.Error) -> str:
        if settings.is_production:
            code = getattr(exc, "sqlstate", None)
            if code == "23505":
                return "القيمة المدخلة مسجلة مسبقاً"
            if code == "23503":
                return "لا يمكن تنفيذ العملية لارتباط السجل ببيانات أخرى"
            if code == "22P02":
                return "صيغة المعرّف أو البيانات المدخلة غير صالحة"
            if code == "23514":
                return "القيمة المدخلة تخالف قيود البيانات"
            return "تعذر تنفيذ العملية في قاعدة البيانات"
        diag = getattr(exc, "diag", None)
        msg = getattr(diag, "message_primary", None) or str(exc)
        detail = getattr(diag, "message_detail", None)
        return f"{msg} ({detail})" if detail else msg


db = DatabaseManager()
