-- ============================================================================
-- SHANZA (TStore) - 01_incremental_migration.sql
-- Safe, idempotent incremental migration (preserves all existing data).
-- Covers every gap and new table specified in SRS & ERD v1.0.
-- ============================================================================

BEGIN;

-- ==================== 1. PROFILES RBAC EXPANSION ====================
ALTER TABLE public.profiles
  ADD COLUMN IF NOT EXISTS role TEXT NOT NULL DEFAULT 'customer',
  ADD COLUMN IF NOT EXISTS is_blocked BOOLEAN NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS blocked_reason TEXT,
  ADD COLUMN IF NOT EXISTS last_seen_at TIMESTAMPTZ;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'profiles_role_check'
  ) THEN
    ALTER TABLE public.profiles
      ADD CONSTRAINT profiles_role_check
      CHECK (role IN ('customer', 'super_admin', 'store_manager', 'order_operator', 'warehouse_staff', 'support_agent'));
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_profiles_role ON public.profiles(role);
CREATE INDEX IF NOT EXISTS idx_profiles_blocked ON public.profiles(is_blocked) WHERE is_blocked = true;

-- Backfill profiles from auth.users (if any auth users lack a profile row)
DO $$
BEGIN
  IF to_regclass('auth.users') IS NOT NULL THEN
    INSERT INTO public.profiles (id, email, full_name, phone)
    SELECT
      u.id,
      NULLIF(u.email, ''),
      u.raw_user_meta_data->>'full_name',
      COALESCE(NULLIF(u.raw_user_meta_data->>'phone', ''), NULLIF(u.phone, ''))
    FROM auth.users u
    WHERE NOT EXISTS (SELECT 1 FROM public.profiles p WHERE p.id = u.id)
    ON CONFLICT (id) DO NOTHING;
  END IF;
END $$;

-- ==================== 2. RE-POINT FOREIGN KEYS TO public.profiles(id) ====================
-- Enables PostgREST joins like .select('*, profiles(full_name, avatar_url)')
ALTER TABLE public.addresses DROP CONSTRAINT IF EXISTS addresses_user_id_fkey;
ALTER TABLE public.addresses
  ADD CONSTRAINT addresses_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.profiles(id) ON DELETE CASCADE;

ALTER TABLE public.wishlist DROP CONSTRAINT IF EXISTS wishlist_user_id_fkey;
ALTER TABLE public.wishlist
  ADD CONSTRAINT wishlist_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.profiles(id) ON DELETE CASCADE;

ALTER TABLE public.cart_items DROP CONSTRAINT IF EXISTS cart_items_user_id_fkey;
ALTER TABLE public.cart_items
  ADD CONSTRAINT cart_items_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.profiles(id) ON DELETE CASCADE;

ALTER TABLE public.orders DROP CONSTRAINT IF EXISTS orders_user_id_fkey;
ALTER TABLE public.orders
  ADD CONSTRAINT orders_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.profiles(id) ON DELETE SET NULL;

ALTER TABLE public.reviews DROP CONSTRAINT IF EXISTS reviews_user_id_fkey;
ALTER TABLE public.reviews
  ADD CONSTRAINT reviews_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.profiles(id) ON DELETE CASCADE;

ALTER TABLE public.chat_messages DROP CONSTRAINT IF EXISTS chat_messages_sender_id_fkey;
ALTER TABLE public.chat_messages
  ADD CONSTRAINT chat_messages_sender_id_fkey FOREIGN KEY (sender_id) REFERENCES public.profiles(id) ON DELETE CASCADE;

ALTER TABLE public.chat_messages DROP CONSTRAINT IF EXISTS chat_messages_receiver_id_fkey;
ALTER TABLE public.chat_messages
  ADD CONSTRAINT chat_messages_receiver_id_fkey FOREIGN KEY (receiver_id) REFERENCES public.profiles(id) ON DELETE CASCADE;

ALTER TABLE public.notifications DROP CONSTRAINT IF EXISTS notifications_user_id_fkey;
ALTER TABLE public.notifications
  ADD CONSTRAINT notifications_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.profiles(id) ON DELETE CASCADE;

-- ==================== 3. ADDRESSES EXPANSION ====================
ALTER TABLE public.addresses
  ADD COLUMN IF NOT EXISTS latitude DOUBLE PRECISION,
  ADD COLUMN IF NOT EXISTS longitude DOUBLE PRECISION;

-- ==================== 4. CATEGORIES & BRANDS BILINGUAL + SLUG ====================
ALTER TABLE public.categories
  ADD COLUMN IF NOT EXISTS name_ar TEXT,
  ADD COLUMN IF NOT EXISTS name_en TEXT,
  ADD COLUMN IF NOT EXISTS slug TEXT;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'categories_slug_key') THEN
    CREATE UNIQUE INDEX IF NOT EXISTS idx_categories_slug_unique ON public.categories(slug) WHERE slug IS NOT NULL;
  END IF;
END $$;

ALTER TABLE public.brands
  ADD COLUMN IF NOT EXISTS name_ar TEXT,
  ADD COLUMN IF NOT EXISTS name_en TEXT,
  ADD COLUMN IF NOT EXISTS slug TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS idx_brands_slug_unique ON public.brands(slug) WHERE slug IS NOT NULL;

CREATE TABLE IF NOT EXISTS public.brand_categories (
  brand_id UUID NOT NULL REFERENCES public.brands(id) ON DELETE CASCADE,
  category_id UUID NOT NULL REFERENCES public.categories(id) ON DELETE CASCADE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (brand_id, category_id)
);

CREATE INDEX IF NOT EXISTS idx_brand_categories_category_id
  ON public.brand_categories(category_id, brand_id);

-- One-time safe backfill from existing products when brand_categories is empty
INSERT INTO public.brand_categories (brand_id, category_id)
SELECT DISTINCT p.brand_id, p.category_id
FROM public.products p
WHERE p.brand_id IS NOT NULL
  AND p.category_id IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM public.brand_categories)
ON CONFLICT (brand_id, category_id) DO NOTHING;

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

CREATE INDEX IF NOT EXISTS idx_suppliers_active ON public.suppliers(is_active, created_at DESC);

-- ==================== 5. PRODUCTS EXPANSION & VARIATIONS ====================
ALTER TABLE public.products
  ADD COLUMN IF NOT EXISTS sku TEXT,
  ADD COLUMN IF NOT EXISTS name_ar TEXT,
  ADD COLUMN IF NOT EXISTS name_en TEXT,
  ADD COLUMN IF NOT EXISTS description_ar TEXT,
  ADD COLUMN IF NOT EXISTS description_en TEXT,
  ADD COLUMN IF NOT EXISTS cost_price NUMERIC(12,2) DEFAULT 0,
  ADD COLUMN IF NOT EXISTS low_stock_threshold INTEGER NOT NULL DEFAULT 10,
  ADD COLUMN IF NOT EXISTS has_variations BOOLEAN NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS is_yemeni BOOLEAN NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS supplier_id UUID REFERENCES public.suppliers(id) ON DELETE SET NULL;

-- Normalize price/stock before adding constraints
UPDATE public.products SET stock = GREATEST(COALESCE(stock, 0), 0) WHERE stock IS NULL OR stock < 0;
UPDATE public.products SET cost_price = 0 WHERE cost_price IS NULL OR cost_price < 0;
UPDATE public.products SET sale_price = NULL WHERE sale_price IS NOT NULL AND (sale_price < 0 OR sale_price >= price);

CREATE UNIQUE INDEX IF NOT EXISTS idx_products_sku_unique ON public.products(sku) WHERE sku IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_products_yemeni ON public.products(is_yemeni) WHERE is_yemeni = true;
CREATE INDEX IF NOT EXISTS idx_products_supplier_id ON public.products(supplier_id);

CREATE TABLE IF NOT EXISTS public.media_files (
  bucket TEXT NOT NULL,
  filename TEXT NOT NULL,
  content_type TEXT NOT NULL,
  is_private BOOLEAN NOT NULL DEFAULT false,
  size_bytes INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  data BYTEA NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (bucket, filename)
);

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'products_price_check') THEN
    ALTER TABLE public.products ADD CONSTRAINT products_price_check CHECK (price >= 0);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'products_sale_price_check') THEN
    ALTER TABLE public.products ADD CONSTRAINT products_sale_price_check CHECK (sale_price IS NULL OR (sale_price >= 0 AND sale_price < price));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'products_stock_check') THEN
    ALTER TABLE public.products ADD CONSTRAINT products_stock_check CHECK (stock >= 0);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'products_cost_price_check') THEN
    ALTER TABLE public.products ADD CONSTRAINT products_cost_price_check CHECK (cost_price >= 0);
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.product_variations (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  product_id UUID NOT NULL REFERENCES public.products(id) ON DELETE CASCADE,
  sku TEXT UNIQUE,
  attributes JSONB NOT NULL DEFAULT '{}'::jsonb,
  price NUMERIC(12,2) NOT NULL CHECK (price >= 0),
  sale_price NUMERIC(12,2) CHECK (sale_price IS NULL OR (sale_price >= 0 AND sale_price < price)),
  stock INTEGER NOT NULL DEFAULT 0 CHECK (stock >= 0),
  image_url TEXT,
  is_active BOOLEAN NOT NULL DEFAULT true,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_product_variations_product ON public.product_variations(product_id);
CREATE INDEX IF NOT EXISTS idx_product_variations_active ON public.product_variations(is_active) WHERE is_active = true;

-- ==================== 6. CART ITEMS VARIATION SUPPORT ====================
ALTER TABLE public.cart_items
  ADD COLUMN IF NOT EXISTS variation_id UUID REFERENCES public.product_variations(id) ON DELETE CASCADE;

ALTER TABLE public.cart_items DROP CONSTRAINT IF EXISTS cart_items_user_id_product_id_key;

ALTER TABLE public.cart_items
  ADD COLUMN IF NOT EXISTS attributes_hash TEXT
  GENERATED ALWAYS AS (
    COALESCE(variation_id::text, '') || ':' || COALESCE(md5(selected_attributes::text), '')
  ) STORED;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'cart_items_user_prod_variant_unique') THEN
    ALTER TABLE public.cart_items
      ADD CONSTRAINT cart_items_user_prod_variant_unique UNIQUE (user_id, product_id, attributes_hash);
  END IF;
END $$;

-- ==================== 7. SHIPPING ZONES & PAYMENT ACCOUNTS ====================
CREATE TABLE IF NOT EXISTS public.shipping_zones (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  governorate TEXT NOT NULL,
  district TEXT,
  shipping_fee NUMERIC(12,2) NOT NULL DEFAULT 0 CHECK (shipping_fee >= 0),
  driver_share_type TEXT NOT NULL DEFAULT 'percentage',
  driver_share_value NUMERIC(12,2),
  free_shipping_threshold NUMERIC(12,2) CHECK (free_shipping_threshold IS NULL OR free_shipping_threshold >= 0),
  estimated_days_min INTEGER NOT NULL DEFAULT 1 CHECK (estimated_days_min >= 0),
  estimated_days_max INTEGER NOT NULL DEFAULT 3 CHECK (estimated_days_max >= estimated_days_min),
  is_active BOOLEAN NOT NULL DEFAULT true,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE public.shipping_zones
  ADD COLUMN IF NOT EXISTS driver_share_type TEXT NOT NULL DEFAULT 'percentage',
  ADD COLUMN IF NOT EXISTS driver_share_value NUMERIC(12,2);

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

CREATE UNIQUE INDEX IF NOT EXISTS idx_shipping_zones_gov_district
  ON public.shipping_zones(governorate, COALESCE(district, ''));
CREATE INDEX IF NOT EXISTS idx_shipping_zones_active ON public.shipping_zones(is_active) WHERE is_active = true;

CREATE TABLE IF NOT EXISTS public.payment_accounts (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  method_code TEXT UNIQUE NOT NULL,
  name_ar TEXT NOT NULL,
  name_en TEXT NOT NULL,
  account_name TEXT,
  account_number TEXT,
  icon_url TEXT,
  instructions_ar TEXT,
  instructions_en TEXT,
  requires_receipt BOOLEAN NOT NULL DEFAULT true,
  sort_order INTEGER NOT NULL DEFAULT 0,
  is_active BOOLEAN NOT NULL DEFAULT true,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE public.payment_accounts ADD COLUMN IF NOT EXISTS icon_url TEXT;

-- ==================== 8. COUPONS EXPANSION & USAGES ====================
ALTER TABLE public.coupons
  ADD COLUMN IF NOT EXISTS per_user_limit INTEGER DEFAULT 1,
  ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'coupons_discount_type_check') THEN
    ALTER TABLE public.coupons ADD CONSTRAINT coupons_discount_type_check CHECK (discount_type IN ('percentage', 'fixed'));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'coupons_discount_value_check') THEN
    ALTER TABLE public.coupons ADD CONSTRAINT coupons_discount_value_check CHECK (discount_value > 0);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'coupons_used_count_check') THEN
    ALTER TABLE public.coupons ADD CONSTRAINT coupons_used_count_check CHECK (used_count >= 0);
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.coupon_usages (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  coupon_id UUID NOT NULL REFERENCES public.coupons(id) ON DELETE CASCADE,
  user_id UUID NOT NULL REFERENCES public.profiles(id) ON DELETE CASCADE,
  order_id UUID,
  discount_applied NUMERIC(12,2) NOT NULL DEFAULT 0 CHECK (discount_applied >= 0),
  used_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_coupon_usages_coupon_user ON public.coupon_usages(coupon_id, user_id);

-- ==================== 9. ORDERS EXPANSION, ORDER ITEMS, HISTORY & INVENTORY ====================
CREATE SEQUENCE IF NOT EXISTS public.order_number_seq START 1;

ALTER TABLE public.orders
  ADD COLUMN IF NOT EXISTS order_number TEXT,
  ADD COLUMN IF NOT EXISTS coupon_id UUID REFERENCES public.coupons(id) ON DELETE SET NULL,
  ADD COLUMN IF NOT EXISTS shipping_zone_id UUID REFERENCES public.shipping_zones(id) ON DELETE SET NULL,
  ADD COLUMN IF NOT EXISTS payment_reference TEXT,
  ADD COLUMN IF NOT EXISTS payment_receipt_url TEXT,
  ADD COLUMN IF NOT EXISTS payment_verified_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS payment_verified_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
  ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'app',
  ADD COLUMN IF NOT EXISTS assigned_driver_name TEXT,
  ADD COLUMN IF NOT EXISTS assigned_driver_phone TEXT,
  ADD COLUMN IF NOT EXISTS driver_id UUID REFERENCES public.delivery_drivers(id) ON DELETE SET NULL,
  ADD COLUMN IF NOT EXISTS driver_delivery_fee NUMERIC(12,2) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS platform_delivery_fee NUMERIC(12,2) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS driver_fee_percent NUMERIC(5,2),
  ADD COLUMN IF NOT EXISTS cod_amount NUMERIC(12,2) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS cod_collected BOOLEAN NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS cod_collected_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS driver_settled BOOLEAN NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS driver_settlement_id UUID REFERENCES public.driver_settlements(id) ON DELETE SET NULL,
  ADD COLUMN IF NOT EXISTS delivered_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS tracking_number TEXT,
  ADD COLUMN IF NOT EXISTS admin_notes TEXT;

CREATE INDEX IF NOT EXISTS idx_orders_driver_id ON public.orders(driver_id) WHERE driver_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_orders_driver_unsettled
  ON public.orders(driver_id, status, driver_settled)
  WHERE driver_id IS NOT NULL;

-- Backfill order_number for existing orders without one
UPDATE public.orders
SET order_number = 'SHZ-' || to_char(COALESCE(created_at, NOW()) AT TIME ZONE 'Asia/Aden', 'YYYYMMDD') || '-' || lpad(nextval('public.order_number_seq')::text, 4, '0')
WHERE order_number IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_order_number_unique ON public.orders(order_number) WHERE order_number IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_orders_payment_status ON public.orders(payment_status);
CREATE INDEX IF NOT EXISTS idx_orders_created_at ON public.orders(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_orders_source ON public.orders(source);

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'orders_status_check') THEN
    ALTER TABLE public.orders
      ADD CONSTRAINT orders_status_check
      CHECK (status IN ('pending', 'confirmed', 'processing', 'shipped', 'delivered', 'cancelled', 'refunded'));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'orders_payment_status_check') THEN
    ALTER TABLE public.orders
      ADD CONSTRAINT orders_payment_status_check
      CHECK (payment_status IN ('pending', 'awaiting_verification', 'paid', 'failed', 'refunded'));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'orders_source_check') THEN
    ALTER TABLE public.orders
      ADD CONSTRAINT orders_source_check
      CHECK (source IN ('app', 'whatsapp', 'admin_manual'));
  END IF;
END $$;

-- Link coupon_usages.order_id FK cleanly after orders exists
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'coupon_usages_order_id_fkey') THEN
    ALTER TABLE public.coupon_usages
      ADD CONSTRAINT coupon_usages_order_id_fkey FOREIGN KEY (order_id) REFERENCES public.orders(id) ON DELETE CASCADE;
  END IF;
END $$;

ALTER TABLE public.order_items
  ADD COLUMN IF NOT EXISTS variation_id UUID REFERENCES public.product_variations(id) ON DELETE SET NULL;

CREATE TABLE IF NOT EXISTS public.order_status_history (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  order_id UUID NOT NULL REFERENCES public.orders(id) ON DELETE CASCADE,
  from_status TEXT,
  to_status TEXT NOT NULL,
  note TEXT,
  changed_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_order_status_history_order ON public.order_status_history(order_id, created_at);

CREATE TABLE IF NOT EXISTS public.inventory_movements (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  product_id UUID NOT NULL REFERENCES public.products(id) ON DELETE CASCADE,
  variation_id UUID REFERENCES public.product_variations(id) ON DELETE SET NULL,
  order_id UUID REFERENCES public.orders(id) ON DELETE SET NULL,
  change_qty INTEGER NOT NULL,
  balance_after INTEGER NOT NULL,
  reason TEXT NOT NULL CHECK (reason IN ('order_placed', 'order_cancelled', 'order_refunded', 'restock', 'adjustment', 'damage', 'return', 'initial')),
  notes TEXT,
  created_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_inventory_movements_product ON public.inventory_movements(product_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_inventory_movements_order ON public.inventory_movements(order_id) WHERE order_id IS NOT NULL;

-- ==================== 10. REVIEWS MODERATION & STORE REPLY ====================
ALTER TABLE public.reviews
  ADD COLUMN IF NOT EXISTS admin_reply TEXT,
  ADD COLUMN IF NOT EXISTS replied_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
  ADD COLUMN IF NOT EXISTS replied_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS is_approved BOOLEAN NOT NULL DEFAULT true,
  ADD COLUMN IF NOT EXISTS is_hidden BOOLEAN NOT NULL DEFAULT false;

-- ==================== 11. BANNERS & FLASH SALES ====================
ALTER TABLE public.banners
  ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

CREATE TABLE IF NOT EXISTS public.flash_sales (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  title TEXT NOT NULL,
  description TEXT,
  starts_at TIMESTAMPTZ NOT NULL,
  ends_at TIMESTAMPTZ NOT NULL,
  is_active BOOLEAN NOT NULL DEFAULT true,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  CHECK (ends_at > starts_at)
);

CREATE TABLE IF NOT EXISTS public.flash_sale_items (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  flash_sale_id UUID NOT NULL REFERENCES public.flash_sales(id) ON DELETE CASCADE,
  product_id UUID NOT NULL REFERENCES public.products(id) ON DELETE CASCADE,
  flash_price NUMERIC(12,2) NOT NULL CHECK (flash_price >= 0),
  stock_limit INTEGER CHECK (stock_limit IS NULL OR stock_limit > 0),
  sold_count INTEGER NOT NULL DEFAULT 0 CHECK (sold_count >= 0),
  sort_order INTEGER NOT NULL DEFAULT 0,
  UNIQUE(flash_sale_id, product_id)
);

CREATE INDEX IF NOT EXISTS idx_flash_sales_window ON public.flash_sales(is_active, starts_at, ends_at);

-- ==================== 12. SUPPORT CONVERSATIONS & CHAT ====================
CREATE TABLE IF NOT EXISTS public.support_conversations (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  customer_id UUID NOT NULL REFERENCES public.profiles(id) ON DELETE CASCADE,
  assigned_admin_id UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
  order_id UUID REFERENCES public.orders(id) ON DELETE SET NULL,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'pending', 'resolved', 'closed')),
  priority TEXT NOT NULL DEFAULT 'normal' CHECK (priority IN ('low', 'normal', 'high', 'urgent')),
  last_message_preview TEXT,
  unread_admin_count INTEGER NOT NULL DEFAULT 0 CHECK (unread_admin_count >= 0),
  unread_customer_count INTEGER NOT NULL DEFAULT 0 CHECK (unread_customer_count >= 0),
  last_message_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_support_conversations_customer ON public.support_conversations(customer_id);
CREATE INDEX IF NOT EXISTS idx_support_conversations_status ON public.support_conversations(status, last_message_at DESC);

ALTER TABLE public.chat_messages
  ADD COLUMN IF NOT EXISTS conversation_id UUID REFERENCES public.support_conversations(id) ON DELETE CASCADE,
  ADD COLUMN IF NOT EXISTS attachment_url TEXT;

CREATE INDEX IF NOT EXISTS idx_chat_messages_conversation ON public.chat_messages(conversation_id, created_at);

-- ==================== 13. NOTIFICATION CAMPAIGNS & NOTIFICATIONS ====================
CREATE TABLE IF NOT EXISTS public.notification_campaigns (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  type TEXT NOT NULL DEFAULT 'promotion',
  target_audience TEXT NOT NULL DEFAULT 'all' CHECK (target_audience IN ('all', 'governorate', 'user', 'role')),
  target_filter JSONB NOT NULL DEFAULT '{}'::jsonb,
  data JSONB NOT NULL DEFAULT '{}'::jsonb,
  sent_count INTEGER NOT NULL DEFAULT 0,
  created_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
  sent_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE public.notifications
  ADD COLUMN IF NOT EXISTS campaign_id UUID REFERENCES public.notification_campaigns(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_notifications_campaign ON public.notifications(campaign_id) WHERE campaign_id IS NOT NULL;

-- ==================== 14. STORE SETTINGS & ADMIN AUDIT LOGS ====================
CREATE TABLE IF NOT EXISTS public.store_settings (
  key TEXT PRIMARY KEY,
  value JSONB NOT NULL DEFAULT '{}'::jsonb,
  description TEXT,
  updated_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.admin_audit_logs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  actor_id UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
  action TEXT NOT NULL,
  entity_type TEXT NOT NULL,
  entity_id TEXT,
  old_data JSONB,
  new_data JSONB,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_admin_audit_logs_created ON public.admin_audit_logs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_admin_audit_logs_entity ON public.admin_audit_logs(entity_type, entity_id);
CREATE INDEX IF NOT EXISTS idx_admin_audit_logs_actor ON public.admin_audit_logs(actor_id);

-- ==================== 15. IN-APP MESSAGING CAMPAIGNS ====================
CREATE TABLE IF NOT EXISTS public.in_app_messages (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  campaign_name TEXT NOT NULL,
  description TEXT,
  layout TEXT NOT NULL DEFAULT 'card' CHECK (layout IN ('card', 'modal', 'image_only', 'top_banner')),
  bg_color TEXT NOT NULL DEFAULT '#FFFFFF',
  text_color TEXT NOT NULL DEFAULT '#1E1915',
  title TEXT,
  body TEXT,
  portrait_image_url TEXT,
  landscape_image_url TEXT,
  same_landscape_image BOOLEAN NOT NULL DEFAULT true,
  primary_button_text TEXT,
  primary_button_text_color TEXT NOT NULL DEFAULT '#654321',
  primary_button_action TEXT,
  secondary_button_text TEXT,
  secondary_button_text_color TEXT NOT NULL DEFAULT '#77716A',
  secondary_button_action TEXT,
  target_audience TEXT NOT NULL DEFAULT 'all' CHECK (target_audience IN ('all', 'governorate', 'new_customers', 'vip_customers', 'user')),
  target_value TEXT,
  trigger_event TEXT NOT NULL DEFAULT 'on_app_open' CHECK (trigger_event IN ('on_app_open', 'on_home_view', 'on_add_to_cart', 'on_checkout', 'on_order_placed')),
  frequency_limit TEXT NOT NULL DEFAULT 'once_per_device' CHECK (frequency_limit IN ('once_per_device', 'once_per_day', 'every_session')),
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('draft', 'active', 'paused', 'ended')),
  starts_at TIMESTAMPTZ DEFAULT NOW(),
  ends_at TIMESTAMPTZ,
  impressions_count INTEGER NOT NULL DEFAULT 0 CHECK (impressions_count >= 0),
  clicks_count INTEGER NOT NULL DEFAULT 0 CHECK (clicks_count >= 0),
  dismissals_count INTEGER NOT NULL DEFAULT 0 CHECK (dismissals_count >= 0),
  created_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_in_app_messages_active_window ON public.in_app_messages(status, starts_at, ends_at);
CREATE INDEX IF NOT EXISTS idx_in_app_messages_trigger ON public.in_app_messages(trigger_event);

-- ==================== 16. DOUBLE-ENTRY FINANCE, ACCOUNTING & SUPPLIER PAYABLES ====================
ALTER TABLE public.driver_cashbox_transactions
  ADD COLUMN IF NOT EXISTS is_voided BOOLEAN NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS voided_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS voided_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
  ADD COLUMN IF NOT EXISTS void_reason TEXT,
  ADD COLUMN IF NOT EXISTS reverses_tx_id UUID REFERENCES public.driver_cashbox_transactions(id) ON DELETE SET NULL;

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

-- ==================== 17. GRANULAR PER-PAGE STAFF PERMISSIONS ====================
ALTER TABLE public.profiles
  ADD COLUMN IF NOT EXISTS custom_permissions JSONB DEFAULT NULL;

COMMIT;
