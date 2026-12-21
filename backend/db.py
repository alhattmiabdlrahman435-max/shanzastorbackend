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
        self._drivers_schema_ensured: bool = False
        self._finance_schema_ensured: bool = False
        self._staff_perms_schema_ensured: bool = False
        self._payment_accounts_schema_ensured: bool = False
        self._driver_app_schema_ensured: bool = False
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

    def ensure_payment_accounts_schema(self) -> None:
        """Idempotently ensure public.payment_accounts has icon_url column (once per process)."""
        if self._payment_accounts_schema_ensured or self.mode != "postgres":
            return
        with self._schema_lock:
            if self._payment_accounts_schema_ensured or self.mode != "postgres":
                return
            try:
                with self.transaction() as conn:
                    check = conn.execute(
                        """
                        SELECT EXISTS (
                          SELECT 1 FROM information_schema.columns
                          WHERE table_schema = 'public'
                            AND table_name = 'payment_accounts'
                            AND column_name = 'icon_url'
                        ) AS has_icon_url
                        """
                    ).fetchone()
                    if not (check and check.get("has_icon_url")):
                        conn.execute(
                            "ALTER TABLE public.payment_accounts ADD COLUMN IF NOT EXISTS icon_url TEXT;"
                        )
                self._payment_accounts_schema_ensured = True
            except Exception:
                logger.exception("Failed to auto-ensure payment_accounts schema")

    def ensure_drivers_schema(self) -> None:
        """Idempotently ensure delivery_drivers, driver_settlements, shipping split, and order COD columns exist."""
        if self._drivers_schema_ensured or self.mode != "postgres":
            return
        with self._schema_lock:
            if self._drivers_schema_ensured or self.mode != "postgres":
                return
            try:
                with self.transaction() as conn:
                    check = conn.execute(
                        """
                        SELECT
                          to_regclass('public.delivery_drivers') IS NOT NULL AS has_drivers,
                          to_regclass('public.driver_settlements') IS NOT NULL AS has_settlements,
                          to_regclass('public.driver_cashbox_transactions') IS NOT NULL AS has_cashbox_tx,
                          EXISTS (
                            SELECT 1 FROM information_schema.columns
                            WHERE table_schema = 'public' AND table_name = 'shipping_zones' AND column_name = 'driver_share_value'
                          ) AS has_zone_split,
                          EXISTS (
                            SELECT 1 FROM information_schema.columns
                            WHERE table_schema = 'public' AND table_name = 'orders' AND column_name = 'driver_settlement_id'
                          ) AS has_order_cols,
                          EXISTS (
                            SELECT 1 FROM information_schema.columns
                            WHERE table_schema = 'public' AND table_name = 'driver_cashbox_transactions' AND column_name = 'is_voided'
                          ) AS has_tx_void_cols
                        """
                    ).fetchone()
                    if not (
                        check
                        and check.get("has_drivers")
                        and check.get("has_settlements")
                        and check.get("has_cashbox_tx")
                        and check.get("has_zone_split")
                        and check.get("has_order_cols")
                        and check.get("has_tx_void_cols")
                    ):
                        conn.execute(
                            """
                            CREATE TABLE IF NOT EXISTS public.delivery_drivers (
                              id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                              code TEXT UNIQUE,
                              full_name TEXT NOT NULL,
                              phone TEXT NOT NULL,
                              national_id TEXT,
                              vehicle_type TEXT NOT NULL DEFAULT 'motorcycle',
                              vehicle_plate TEXT,
                              governorate TEXT,
                              district TEXT,
                              address TEXT,
                              commission_mode TEXT NOT NULL DEFAULT 'inherit',
                              commission_value NUMERIC(12,2),
                              user_id UUID UNIQUE REFERENCES public.profiles(id) ON DELETE SET NULL,
                              availability_status TEXT NOT NULL DEFAULT 'offline',
                              last_lat DOUBLE PRECISION,
                              last_lng DOUBLE PRECISION,
                              last_location_at TIMESTAMPTZ,
                              notes TEXT,
                              is_active BOOLEAN NOT NULL DEFAULT true,
                              created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                              updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                            );
                            CREATE INDEX IF NOT EXISTS idx_delivery_drivers_active
                              ON public.delivery_drivers(is_active, created_at DESC);

                            CREATE TABLE IF NOT EXISTS public.driver_settlements (
                              id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                              reference_no TEXT UNIQUE NOT NULL,
                              driver_id UUID NOT NULL REFERENCES public.delivery_drivers(id) ON DELETE RESTRICT,
                              settlement_date DATE NOT NULL DEFAULT CURRENT_DATE,
                              settlement_mode TEXT NOT NULL DEFAULT 'net_deduct',
                              orders_count INTEGER NOT NULL DEFAULT 0,
                              cod_orders_count INTEGER NOT NULL DEFAULT 0,
                              total_shipping_fees NUMERIC(12,2) NOT NULL DEFAULT 0,
                              driver_earnings_total NUMERIC(12,2) NOT NULL DEFAULT 0,
                              platform_share_total NUMERIC(12,2) NOT NULL DEFAULT 0,
                              cod_collected_total NUMERIC(12,2) NOT NULL DEFAULT 0,
                              net_handover_to_admin NUMERIC(12,2) NOT NULL DEFAULT 0,
                              actual_cash_received NUMERIC(12,2) NOT NULL DEFAULT 0,
                              variance_amount NUMERIC(12,2) NOT NULL DEFAULT 0,
                              notes TEXT,
                              settled_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
                              settled_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                              created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                            );
                            CREATE INDEX IF NOT EXISTS idx_driver_settlements_driver_date
                              ON public.driver_settlements(driver_id, settled_at DESC);

                            CREATE TABLE IF NOT EXISTS public.driver_cashbox_transactions (
                              id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                              reference_no TEXT UNIQUE NOT NULL,
                              driver_id UUID NOT NULL REFERENCES public.delivery_drivers(id) ON DELETE RESTRICT,
                              settlement_id UUID REFERENCES public.driver_settlements(id) ON DELETE SET NULL,
                              tx_type TEXT NOT NULL CHECK (tx_type IN ('driver_remittance', 'admin_payout', 'settlement_net_deduct', 'settlement_gross_handover')),
                              cash_from_driver NUMERIC(12,2) NOT NULL DEFAULT 0,
                              cash_to_driver NUMERIC(12,2) NOT NULL DEFAULT 0,
                              earnings_offset NUMERIC(12,2) NOT NULL DEFAULT 0,
                              payment_method TEXT NOT NULL DEFAULT 'cash',
                              payment_reference TEXT,
                              tx_date DATE NOT NULL DEFAULT CURRENT_DATE,
                              notes TEXT,
                              created_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
                              created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                            );
                            CREATE INDEX IF NOT EXISTS idx_driver_cashbox_tx_driver_date
                              ON public.driver_cashbox_transactions(driver_id, created_at DESC);

                            ALTER TABLE public.driver_cashbox_transactions
                              ADD COLUMN IF NOT EXISTS is_voided BOOLEAN NOT NULL DEFAULT false,
                              ADD COLUMN IF NOT EXISTS voided_at TIMESTAMPTZ,
                              ADD COLUMN IF NOT EXISTS voided_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
                              ADD COLUMN IF NOT EXISTS void_reason TEXT,
                              ADD COLUMN IF NOT EXISTS reverses_tx_id UUID REFERENCES public.driver_cashbox_transactions(id) ON DELETE SET NULL;

                            ALTER TABLE public.shipping_zones
                              ADD COLUMN IF NOT EXISTS driver_share_type TEXT NOT NULL DEFAULT 'percentage',
                              ADD COLUMN IF NOT EXISTS driver_share_value NUMERIC(12,2);

                            ALTER TABLE public.orders
                              ADD COLUMN IF NOT EXISTS driver_id UUID REFERENCES public.delivery_drivers(id) ON DELETE SET NULL,
                              ADD COLUMN IF NOT EXISTS driver_delivery_fee NUMERIC(12,2) NOT NULL DEFAULT 0,
                              ADD COLUMN IF NOT EXISTS platform_delivery_fee NUMERIC(12,2) NOT NULL DEFAULT 0,
                              ADD COLUMN IF NOT EXISTS driver_fee_percent NUMERIC(5,2),
                              ADD COLUMN IF NOT EXISTS cod_amount NUMERIC(12,2) NOT NULL DEFAULT 0,
                              ADD COLUMN IF NOT EXISTS cod_collected BOOLEAN NOT NULL DEFAULT false,
                              ADD COLUMN IF NOT EXISTS cod_collected_at TIMESTAMPTZ,
                              ADD COLUMN IF NOT EXISTS driver_settled BOOLEAN NOT NULL DEFAULT false,
                              ADD COLUMN IF NOT EXISTS driver_settlement_id UUID REFERENCES public.driver_settlements(id) ON DELETE SET NULL,
                              ADD COLUMN IF NOT EXISTS delivered_at TIMESTAMPTZ;

                            CREATE INDEX IF NOT EXISTS idx_orders_driver_id
                              ON public.orders(driver_id) WHERE driver_id IS NOT NULL;
                            CREATE INDEX IF NOT EXISTS idx_orders_driver_unsettled
                              ON public.orders(driver_id, status, driver_settled)
                              WHERE driver_id IS NOT NULL;

                            ALTER TABLE public.delivery_drivers ENABLE ROW LEVEL SECURITY;
                            ALTER TABLE public.driver_settlements ENABLE ROW LEVEL SECURITY;
                            ALTER TABLE public.driver_cashbox_transactions ENABLE ROW LEVEL SECURITY;

                            DO $$
                            BEGIN
                              IF to_regprocedure('public.is_staff()') IS NOT NULL THEN
                                DROP POLICY IF EXISTS "Staff read delivery drivers" ON public.delivery_drivers;
                                CREATE POLICY "Staff read delivery drivers" ON public.delivery_drivers
                                  FOR SELECT USING (public.is_staff() OR user_id = public.current_actor_id());
                                DROP POLICY IF EXISTS "Staff read driver settlements" ON public.driver_settlements;
                                CREATE POLICY "Staff read driver settlements" ON public.driver_settlements
                                  FOR SELECT USING (public.is_staff());
                                DROP POLICY IF EXISTS "Staff read driver cashbox transactions" ON public.driver_cashbox_transactions;
                                CREATE POLICY "Staff read driver cashbox transactions" ON public.driver_cashbox_transactions
                                  FOR SELECT USING (public.is_staff());
                              END IF;
                              IF to_regprocedure('public.has_role(text[])') IS NOT NULL THEN
                                DROP POLICY IF EXISTS "Managers write delivery drivers" ON public.delivery_drivers;
                                CREATE POLICY "Managers write delivery drivers" ON public.delivery_drivers
                                  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
                                  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));
                                DROP POLICY IF EXISTS "Operators settle driver cashbox" ON public.driver_settlements;
                                CREATE POLICY "Operators settle driver cashbox" ON public.driver_settlements
                                  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager', 'order_operator']))
                                  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager', 'order_operator']));
                                DROP POLICY IF EXISTS "Operators write driver cashbox transactions" ON public.driver_cashbox_transactions;
                                CREATE POLICY "Operators write driver cashbox transactions" ON public.driver_cashbox_transactions
                                  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager', 'order_operator']))
                                  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager', 'order_operator']));
                              END IF;
                            END $$;

                            -- Backfill any pre-existing settlements into driver_cashbox_transactions once
                            INSERT INTO public.driver_cashbox_transactions (
                              reference_no, driver_id, settlement_id, tx_type,
                              cash_from_driver, cash_to_driver, earnings_offset,
                              payment_method, tx_date, notes, created_by, created_at
                            )
                            SELECT
                              'CBX-' || ds.reference_no,
                              ds.driver_id,
                              ds.id,
                              CASE WHEN ds.settlement_mode = 'gross_handover' THEN 'settlement_gross_handover' ELSE 'settlement_net_deduct' END,
                              CASE WHEN ds.actual_cash_received > 0 THEN ds.actual_cash_received ELSE 0 END,
                              CASE WHEN ds.actual_cash_received < 0 THEN ABS(ds.actual_cash_received) ELSE 0 END,
                              CASE
                                WHEN ds.settlement_mode = 'gross_handover' THEN 0
                                ELSE LEAST(ds.cod_collected_total, ds.driver_earnings_total)
                              END,
                              'cash',
                              ds.settlement_date,
                              ds.notes,
                              ds.settled_by,
                              ds.settled_at
                            FROM public.driver_settlements ds
                            WHERE NOT EXISTS (
                              SELECT 1 FROM public.driver_cashbox_transactions t WHERE t.settlement_id = ds.id
                            )
                            ON CONFLICT (reference_no) DO NOTHING;

                            INSERT INTO public.store_settings (key, value)
                            VALUES (
                              'delivery_pricing_split',
                              '{"driver_share_percent": 80, "platform_share_percent": 20}'::jsonb
                            )
                            ON CONFLICT (key) DO NOTHING;
                            """
                        )
                self._drivers_schema_ensured = True
            except Exception:
                logger.exception("Failed to auto-ensure drivers schema")

    def ensure_finance_schema(self) -> None:
        """Idempotently ensure Double-Entry Finance & Accounting tables, constraints, RLS, and Chart of Accounts exist."""
        if self._finance_schema_ensured or self.mode != "postgres":
            return
        with self._schema_lock:
            if self._finance_schema_ensured or self.mode != "postgres":
                return
            try:
                self.ensure_suppliers_schema()
                self.ensure_drivers_schema()
                with self.transaction() as conn:
                    check = conn.execute(
                        """
                        SELECT
                          to_regclass('public.finance_accounts') IS NOT NULL AS has_accounts,
                          to_regclass('public.finance_journal_entries') IS NOT NULL AS has_entries,
                          to_regclass('public.finance_journal_lines') IS NOT NULL AS has_lines,
                          to_regclass('public.finance_expenses') IS NOT NULL AS has_expenses,
                          to_regclass('public.supplier_payouts') IS NOT NULL AS has_sup_payouts
                        """
                    ).fetchone()
                    if not (
                        check
                        and check.get("has_accounts")
                        and check.get("has_entries")
                        and check.get("has_lines")
                        and check.get("has_expenses")
                        and check.get("has_sup_payouts")
                    ):
                        conn.execute(
                            """
                            CREATE TABLE IF NOT EXISTS public.finance_accounts (
                              id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                              code TEXT UNIQUE NOT NULL,
                              name_ar TEXT NOT NULL,
                              name_en TEXT NOT NULL,
                              account_type TEXT NOT NULL CHECK (account_type IN ('asset', 'liability', 'equity', 'revenue', 'expense')),
                              normal_side TEXT NOT NULL CHECK (normal_side IN ('debit', 'credit')),
                              is_system BOOLEAN NOT NULL DEFAULT true,
                              is_active BOOLEAN NOT NULL DEFAULT true,
                              created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                            );

                            CREATE TABLE IF NOT EXISTS public.finance_journal_entries (
                              id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                              entry_no TEXT UNIQUE NOT NULL,
                              entry_date DATE NOT NULL DEFAULT CURRENT_DATE,
                              entry_type TEXT NOT NULL DEFAULT 'manual',
                              reference_type TEXT,
                              reference_id TEXT,
                              description TEXT NOT NULL,
                              total_debit NUMERIC(14,2) NOT NULL CHECK (total_debit > 0),
                              total_credit NUMERIC(14,2) NOT NULL CHECK (total_credit > 0),
                              is_reversed BOOLEAN NOT NULL DEFAULT false,
                              reversed_at TIMESTAMPTZ,
                              reversed_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
                              reverses_entry_id UUID REFERENCES public.finance_journal_entries(id) ON DELETE SET NULL,
                              created_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
                              created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                              CONSTRAINT chk_finance_journal_balanced CHECK (total_debit = total_credit)
                            );
                            CREATE INDEX IF NOT EXISTS idx_finance_journal_entries_date
                              ON public.finance_journal_entries(entry_date DESC, created_at DESC);

                            CREATE TABLE IF NOT EXISTS public.finance_journal_lines (
                              id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                              entry_id UUID NOT NULL REFERENCES public.finance_journal_entries(id) ON DELETE CASCADE,
                              account_id UUID NOT NULL REFERENCES public.finance_accounts(id) ON DELETE RESTRICT,
                              debit NUMERIC(14,2) NOT NULL DEFAULT 0 CHECK (debit >= 0),
                              credit NUMERIC(14,2) NOT NULL DEFAULT 0 CHECK (credit >= 0),
                              memo TEXT,
                              created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                              CONSTRAINT chk_finance_journal_line_side CHECK ((debit > 0 AND credit = 0) OR (credit > 0 AND debit = 0))
                            );
                            CREATE INDEX IF NOT EXISTS idx_finance_journal_lines_entry
                              ON public.finance_journal_lines(entry_id);
                            CREATE INDEX IF NOT EXISTS idx_finance_journal_lines_account
                              ON public.finance_journal_lines(account_id);

                            CREATE TABLE IF NOT EXISTS public.finance_expenses (
                              id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                              voucher_no TEXT UNIQUE NOT NULL,
                              category TEXT NOT NULL DEFAULT 'operations',
                              title TEXT NOT NULL,
                              amount NUMERIC(14,2) NOT NULL CHECK (amount > 0),
                              payment_method TEXT NOT NULL DEFAULT 'cash',
                              expense_date DATE NOT NULL DEFAULT CURRENT_DATE,
                              reference_no TEXT,
                              notes TEXT,
                              journal_entry_id UUID REFERENCES public.finance_journal_entries(id) ON DELETE SET NULL,
                              is_voided BOOLEAN NOT NULL DEFAULT false,
                              voided_at TIMESTAMPTZ,
                              voided_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
                              void_reason TEXT,
                              created_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
                              created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                            );
                            CREATE INDEX IF NOT EXISTS idx_finance_expenses_date
                              ON public.finance_expenses(expense_date DESC, created_at DESC);

                            CREATE TABLE IF NOT EXISTS public.supplier_payouts (
                              id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                              voucher_no TEXT UNIQUE NOT NULL,
                              supplier_id UUID NOT NULL REFERENCES public.suppliers(id) ON DELETE RESTRICT,
                              amount NUMERIC(14,2) NOT NULL CHECK (amount > 0),
                              payment_method TEXT NOT NULL DEFAULT 'cash',
                              payment_reference TEXT,
                              payout_date DATE NOT NULL DEFAULT CURRENT_DATE,
                              notes TEXT,
                              journal_entry_id UUID REFERENCES public.finance_journal_entries(id) ON DELETE SET NULL,
                              is_voided BOOLEAN NOT NULL DEFAULT false,
                              voided_at TIMESTAMPTZ,
                              voided_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
                              void_reason TEXT,
                              created_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
                              created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                            );
                            CREATE INDEX IF NOT EXISTS idx_supplier_payouts_supplier_date
                              ON public.supplier_payouts(supplier_id, payout_date DESC);

                            ALTER TABLE public.finance_accounts ENABLE ROW LEVEL SECURITY;
                            ALTER TABLE public.finance_journal_entries ENABLE ROW LEVEL SECURITY;
                            ALTER TABLE public.finance_journal_lines ENABLE ROW LEVEL SECURITY;
                            ALTER TABLE public.finance_expenses ENABLE ROW LEVEL SECURITY;
                            ALTER TABLE public.supplier_payouts ENABLE ROW LEVEL SECURITY;

                            DO $$
                            BEGIN
                              IF to_regprocedure('public.has_role(text[])') IS NOT NULL THEN
                                DROP POLICY IF EXISTS "Managers manage finance accounts" ON public.finance_accounts;
                                CREATE POLICY "Managers manage finance accounts" ON public.finance_accounts
                                  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
                                  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));

                                DROP POLICY IF EXISTS "Managers manage finance journal entries" ON public.finance_journal_entries;
                                CREATE POLICY "Managers manage finance journal entries" ON public.finance_journal_entries
                                  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
                                  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));

                                DROP POLICY IF EXISTS "Managers manage finance journal lines" ON public.finance_journal_lines;
                                CREATE POLICY "Managers manage finance journal lines" ON public.finance_journal_lines
                                  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
                                  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));

                                DROP POLICY IF EXISTS "Managers manage finance expenses" ON public.finance_expenses;
                                CREATE POLICY "Managers manage finance expenses" ON public.finance_expenses
                                  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
                                  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));

                                DROP POLICY IF EXISTS "Managers manage supplier payouts" ON public.supplier_payouts;
                                CREATE POLICY "Managers manage supplier payouts" ON public.supplier_payouts
                                  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
                                  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));
                              END IF;
                            END $$;

                            INSERT INTO public.finance_accounts (code, name_ar, name_en, account_type, normal_side) VALUES
                              ('1010', 'الخزينة النقدية (الصندوق الرئيسي)', 'Main Cash Treasury', 'asset', 'debit'),
                              ('1020', 'البنوك والمحافظ الإلكترونية (الكريمي / المحافظ)', 'Banks & Electronic Wallets', 'asset', 'debit'),
                              ('1110', 'عهدة الكباتن (تحصيل COD بيد الموصلين)', 'Drivers COD Cashboxes', 'asset', 'debit'),
                              ('1120', 'ذمم العملاء (طلبات قيد التحصيل)', 'Accounts Receivable', 'asset', 'debit'),
                              ('1200', 'المخزون السلعي (بالتكلفة)', 'Merchandise Inventory', 'asset', 'debit'),
                              ('2010', 'ذمم الموردين (مستحقات الموردين)', 'Suppliers Accounts Payable', 'liability', 'credit'),
                              ('2020', 'مستحقات الكباتن (أجور توصيل)', 'Drivers Earnings Payable', 'liability', 'credit'),
                              ('3010', 'رأس المال والأرباح المحتجزة', 'Owner Equity & Retained Earnings', 'equity', 'credit'),
                              ('4010', 'إيرادات مبيعات البضائع', 'Merchandise Sales Revenue', 'revenue', 'credit'),
                              ('4020', 'إيرادات حصة الإدارة من التوصيل', 'Platform Delivery Fee Revenue', 'revenue', 'credit'),
                              ('4090', 'خصومات وكوبونات المبيعات', 'Sales Discounts & Coupons', 'expense', 'debit'),
                              ('5010', 'تكلفة البضاعة المباعة (COGS)', 'Cost of Goods Sold', 'expense', 'debit'),
                              ('5100', 'مصروفات تشغيلية وإدارية', 'Operating & Admin Expenses', 'expense', 'debit'),
                              ('5200', 'مصروفات تسويق وإعلانات', 'Marketing & Advertising Expenses', 'expense', 'debit'),
                              ('5300', 'مصروفات تغليف وشحن وتوالف', 'Packaging, Logistics & Loss Expenses', 'expense', 'debit')
                            ON CONFLICT (code) DO NOTHING;
                            """
                        )
                self._finance_schema_ensured = True
            except Exception:
                logger.exception("Failed to auto-ensure finance schema")

    def ensure_staff_permissions_schema(self) -> None:
        """Idempotently ensure public.profiles.custom_permissions JSONB column exists."""
        if self._staff_perms_schema_ensured or self.mode != "postgres":
            return
        with self._schema_lock:
            if self._staff_perms_schema_ensured or self.mode != "postgres":
                return
            try:
                with self.transaction() as conn:
                    check = conn.execute(
                        """
                        SELECT EXISTS (
                          SELECT 1 FROM information_schema.columns
                          WHERE table_schema = 'public'
                            AND table_name = 'profiles'
                            AND column_name = 'custom_permissions'
                        ) AS has_col
                        """
                    ).fetchone()
                    if not (check and check.get("has_col")):
                        conn.execute(
                            """
                            ALTER TABLE public.profiles
                              ADD COLUMN IF NOT EXISTS custom_permissions JSONB DEFAULT NULL;
                            """
                        )
                self._staff_perms_schema_ensured = True
            except Exception:
                logger.exception("Failed to auto-ensure staff custom_permissions schema")

    def ensure_driver_app_schema(self) -> None:
        """Idempotently allow 'driver' role in profiles and add captain order composite indexes."""
        if self._driver_app_schema_ensured or self.mode != "postgres":
            return
        self.ensure_drivers_schema()
        with self._schema_lock:
            if self._driver_app_schema_ensured or self.mode != "postgres":
                return
            try:
                with self.transaction() as conn:
                    check = conn.execute(
                        """
                        SELECT
                          COALESCE(
                            (
                              SELECT pg_get_constraintdef(c.oid) LIKE '%driver%'
                              FROM pg_constraint c
                              JOIN pg_class t ON t.oid = c.conrelid
                              JOIN pg_namespace n ON n.oid = t.relnamespace
                              WHERE n.nspname = 'public'
                                AND t.relname = 'profiles'
                                AND c.conname = 'profiles_role_check'
                            ),
                            false
                          ) AS has_driver_role,
                          to_regclass('public.idx_orders_driver_status_created') IS NOT NULL AS has_orders_idx,
                          to_regclass('public.idx_delivery_drivers_active_availability') IS NOT NULL AS has_avail_idx,
                          EXISTS (
                            SELECT 1 FROM information_schema.columns
                            WHERE table_schema = 'public'
                              AND table_name = 'delivery_drivers'
                              AND column_name = 'is_blocked'
                          ) AS has_block_cols,
                          EXISTS (
                            SELECT 1 FROM information_schema.columns
                            WHERE table_schema = 'public'
                              AND table_name = 'delivery_drivers'
                              AND column_name = 'last_speed_kmh'
                          ) AS has_tracking_cols,
                          to_regclass('public.driver_location_logs') IS NOT NULL AS has_location_logs
                        """
                    ).fetchone()
                    if not (
                        check
                        and check.get("has_driver_role")
                        and check.get("has_orders_idx")
                        and check.get("has_avail_idx")
                        and check.get("has_block_cols")
                        and check.get("has_tracking_cols")
                        and check.get("has_location_logs")
                    ):
                        conn.execute(
                            """
                            ALTER TABLE public.profiles
                              DROP CONSTRAINT IF EXISTS profiles_role_check;
                            ALTER TABLE public.profiles
                              ADD CONSTRAINT profiles_role_check
                              CHECK (
                                role IN (
                                  'customer',
                                  'driver',
                                  'super_admin',
                                  'store_manager',
                                  'order_operator',
                                  'warehouse_staff',
                                  'support_agent'
                                )
                              );
                            ALTER TABLE public.delivery_drivers
                              ADD COLUMN IF NOT EXISTS is_blocked BOOLEAN NOT NULL DEFAULT false,
                              ADD COLUMN IF NOT EXISTS blocked_reason TEXT,
                              ADD COLUMN IF NOT EXISTS blocked_at TIMESTAMPTZ,
                              ADD COLUMN IF NOT EXISTS blocked_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
                              ADD COLUMN IF NOT EXISTS last_speed_kmh NUMERIC(6,2),
                              ADD COLUMN IF NOT EXISTS last_heading NUMERIC(6,2),
                              ADD COLUMN IF NOT EXISTS last_accuracy_m NUMERIC(8,2),
                              ADD COLUMN IF NOT EXISTS last_battery_pct SMALLINT,
                              ADD COLUMN IF NOT EXISTS is_mock_location BOOLEAN NOT NULL DEFAULT false;
                            CREATE TABLE IF NOT EXISTS public.driver_location_logs (
                              id BIGSERIAL PRIMARY KEY,
                              driver_id UUID NOT NULL REFERENCES public.delivery_drivers(id) ON DELETE CASCADE,
                              order_id UUID REFERENCES public.orders(id) ON DELETE SET NULL,
                              latitude DOUBLE PRECISION NOT NULL,
                              longitude DOUBLE PRECISION NOT NULL,
                              speed_kmh NUMERIC(6,2),
                              heading NUMERIC(6,2),
                              accuracy_m NUMERIC(8,2),
                              battery_pct SMALLINT,
                              is_mock BOOLEAN NOT NULL DEFAULT false,
                              availability_status TEXT,
                              recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                            );
                            CREATE INDEX IF NOT EXISTS idx_orders_driver_status_created
                              ON public.orders(driver_id, status, created_at DESC)
                              WHERE driver_id IS NOT NULL;
                            CREATE INDEX IF NOT EXISTS idx_delivery_drivers_active_availability
                              ON public.delivery_drivers(availability_status, is_active)
                              WHERE is_active = true;
                            CREATE INDEX IF NOT EXISTS idx_delivery_drivers_not_blocked
                              ON public.delivery_drivers(is_active, is_blocked)
                              WHERE is_blocked = false;
                            CREATE INDEX IF NOT EXISTS idx_driver_location_logs_driver_time
                              ON public.driver_location_logs(driver_id, recorded_at DESC);
                            CREATE INDEX IF NOT EXISTS idx_delivery_drivers_last_location
                              ON public.delivery_drivers(last_location_at DESC)
                              WHERE last_lat IS NOT NULL AND last_lng IS NOT NULL;
                            ALTER TABLE public.driver_location_logs ENABLE ROW LEVEL SECURITY;
                            DO $$
                            BEGIN
                              IF to_regprocedure('public.is_staff()') IS NOT NULL THEN
                                DROP POLICY IF EXISTS "Staff read driver location logs" ON public.driver_location_logs;
                                CREATE POLICY "Staff read driver location logs" ON public.driver_location_logs
                                  FOR SELECT USING (public.is_staff());
                              END IF;
                            END $$;
                            """
                        )
                self._driver_app_schema_ensured = True
            except Exception:
                logger.exception("Failed to auto-ensure driver app schema")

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
            "delivery_drivers",
            "driver_settlements",
            "driver_cashbox_transactions",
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
                self.ensure_payment_accounts_schema()
                self.ensure_drivers_schema()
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
