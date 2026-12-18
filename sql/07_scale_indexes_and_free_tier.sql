-- ============================================================================
-- SHANZA (TStore) - 07_scale_indexes_and_free_tier.sql
-- High-scale B-Tree, Partial, and Trigram indexes for 10,000+ customer scale
-- on Free/Low-RAM PostgreSQL instances without adding infrastructure cost.
-- Idempotent: safe to re-run multiple times.
-- ============================================================================

BEGIN;

-- ==================== 1. TRIGRAM EXTENSION (IF PERMITTED) ====================
DO $$
BEGIN
  CREATE EXTENSION IF NOT EXISTS pg_trgm;
EXCEPTION
  WHEN insufficient_privilege OR undefined_file OR feature_not_supported THEN
    NULL;
END $$;

-- ==================== 2. ORDERS & ORDER ITEMS HOT PATHS ====================
CREATE INDEX IF NOT EXISTS idx_orders_user_created
  ON public.orders(user_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_orders_status_created
  ON public.orders(status, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_orders_driver_unsettled
  ON public.orders(driver_id, status, driver_settled)
  WHERE driver_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_driver_settlements_driver_date
  ON public.driver_settlements(driver_id, settled_at DESC);

CREATE INDEX IF NOT EXISTS idx_driver_cashbox_tx_driver_date
  ON public.driver_cashbox_transactions(driver_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_order_items_order_id
  ON public.order_items(order_id);

CREATE INDEX IF NOT EXISTS idx_order_items_product_id
  ON public.order_items(product_id);

-- ==================== 3. NOTIFICATIONS & UNREAD BADGE ====================
CREATE INDEX IF NOT EXISTS idx_notifications_user_created
  ON public.notifications(user_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_notifications_user_unread
  ON public.notifications(user_id)
  WHERE is_read = false;

-- ==================== 4. ADDRESSES, REVIEWS & CHAT ====================
CREATE INDEX IF NOT EXISTS idx_addresses_user_default
  ON public.addresses(user_id, is_default DESC, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_reviews_product_public
  ON public.reviews(product_id, created_at DESC)
  WHERE is_approved = true AND is_hidden = false;

CREATE INDEX IF NOT EXISTS idx_chat_messages_sender_created
  ON public.chat_messages(sender_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_chat_messages_receiver_unread
  ON public.chat_messages(receiver_id, created_at DESC)
  WHERE is_read = false;

-- ==================== 5. STOREFRONT CATALOG & IN-APP MESSAGES ====================
CREATE INDEX IF NOT EXISTS idx_products_active_listing
  ON public.products(is_active, category_id, brand_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_brand_categories_category_id
  ON public.brand_categories(category_id, brand_id);

CREATE INDEX IF NOT EXISTS idx_products_supplier_id
  ON public.products(supplier_id);

CREATE INDEX IF NOT EXISTS idx_products_active_on_sale
  ON public.products(price, sale_price)
  WHERE is_active = true AND sale_price IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_in_app_messages_active_sort
  ON public.in_app_messages(status, trigger_event, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_finance_journal_entries_date
  ON public.finance_journal_entries(entry_date DESC, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_finance_journal_lines_entry
  ON public.finance_journal_lines(entry_id);
CREATE INDEX IF NOT EXISTS idx_finance_journal_lines_account
  ON public.finance_journal_lines(account_id);
CREATE INDEX IF NOT EXISTS idx_finance_expenses_date
  ON public.finance_expenses(expense_date DESC, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_supplier_payouts_supplier_date
  ON public.supplier_payouts(supplier_id, payout_date DESC);

-- Optional Trigram GIN indexes for instant bilingual product ILIKE search
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm') THEN
    CREATE INDEX IF NOT EXISTS idx_products_name_trgm
      ON public.products USING gin (name gin_trgm_ops);
    CREATE INDEX IF NOT EXISTS idx_products_name_ar_trgm
      ON public.products USING gin (name_ar gin_trgm_ops);
    CREATE INDEX IF NOT EXISTS idx_products_name_en_trgm
      ON public.products USING gin (name_en gin_trgm_ops);
  END IF;
END $$;

COMMIT;
