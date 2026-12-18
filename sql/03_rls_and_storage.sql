-- ============================================================================
-- SHANZA (TStore) - 03_rls_and_storage.sql
-- Granular RBAC Row-Level Security policies matching SRS Matrix (Section 2.2)
-- + Unified Storage Buckets & Policies (guarded when storage schema exists).
-- ============================================================================

BEGIN;

-- Enable RLS across all tables
ALTER TABLE public.profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.addresses ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.categories ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.brands ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.brand_categories ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.suppliers ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.products ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.product_variations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.inventory_movements ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.wishlist ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.cart_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.shipping_zones ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.delivery_drivers ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.driver_settlements ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.driver_cashbox_transactions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.payment_accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.coupons ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.coupon_usages ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.order_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.order_status_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.reviews ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.banners ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.flash_sales ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.flash_sale_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.support_conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.chat_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.notification_campaigns ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.in_app_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.notifications ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.store_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.admin_audit_logs ENABLE ROW LEVEL SECURITY;

-- ==================== PROFILES ====================
DROP POLICY IF EXISTS "Staff read all profiles" ON public.profiles;
CREATE POLICY "Staff read all profiles" ON public.profiles
  FOR SELECT USING (public.is_staff());

DROP POLICY IF EXISTS "Admin manage profiles" ON public.profiles;
CREATE POLICY "Admin manage profiles" ON public.profiles
  FOR UPDATE USING (public.has_role(ARRAY['super_admin', 'store_manager']));

DROP POLICY IF EXISTS "Super admin full profiles" ON public.profiles;
CREATE POLICY "Super admin full profiles" ON public.profiles
  FOR ALL USING (public.has_role(ARRAY['super_admin']));

-- ==================== CATALOG (CATEGORIES, BRANDS, PRODUCTS, VARIATIONS) ====================
DROP POLICY IF EXISTS "Staff read all categories" ON public.categories;
CREATE POLICY "Staff read all categories" ON public.categories
  FOR SELECT USING (public.is_staff());

DROP POLICY IF EXISTS "Catalog managers write categories" ON public.categories;
CREATE POLICY "Catalog managers write categories" ON public.categories
  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));

DROP POLICY IF EXISTS "Staff read all brands" ON public.brands;
CREATE POLICY "Staff read all brands" ON public.brands
  FOR SELECT USING (public.is_staff());

DROP POLICY IF EXISTS "Catalog managers write brands" ON public.brands;
CREATE POLICY "Catalog managers write brands" ON public.brands
  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));

DROP POLICY IF EXISTS "Public read brand_categories" ON public.brand_categories;
CREATE POLICY "Public read brand_categories" ON public.brand_categories
  FOR SELECT USING (true);

DROP POLICY IF EXISTS "Catalog managers write brand_categories" ON public.brand_categories;
CREATE POLICY "Catalog managers write brand_categories" ON public.brand_categories
  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));

DROP POLICY IF EXISTS "Staff read all suppliers" ON public.suppliers;
CREATE POLICY "Staff read all suppliers" ON public.suppliers
  FOR SELECT USING (public.is_staff());

DROP POLICY IF EXISTS "Catalog managers write suppliers" ON public.suppliers;
CREATE POLICY "Catalog managers write suppliers" ON public.suppliers
  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));

DROP POLICY IF EXISTS "Staff read all products" ON public.products;
CREATE POLICY "Staff read all products" ON public.products
  FOR SELECT USING (public.is_staff());

DROP POLICY IF EXISTS "Catalog managers write products" ON public.products;
CREATE POLICY "Catalog managers write products" ON public.products
  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));

DROP POLICY IF EXISTS "Warehouse update product stock" ON public.products;
CREATE POLICY "Warehouse update product stock" ON public.products
  FOR UPDATE USING (public.has_role(ARRAY['warehouse_staff']));

DROP POLICY IF EXISTS "Public read active variations" ON public.product_variations;
CREATE POLICY "Public read active variations" ON public.product_variations
  FOR SELECT USING (is_active = true OR public.is_staff());

DROP POLICY IF EXISTS "Catalog managers write variations" ON public.product_variations;
CREATE POLICY "Catalog managers write variations" ON public.product_variations
  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager', 'warehouse_staff']))
  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager', 'warehouse_staff']));

-- ==================== INVENTORY MOVEMENTS ====================
DROP POLICY IF EXISTS "Staff view inventory movements" ON public.inventory_movements;
CREATE POLICY "Staff view inventory movements" ON public.inventory_movements
  FOR SELECT USING (public.has_role(ARRAY['super_admin', 'store_manager', 'order_operator', 'warehouse_staff']));

DROP POLICY IF EXISTS "Inventory staff insert movements" ON public.inventory_movements;
CREATE POLICY "Inventory staff insert movements" ON public.inventory_movements
  FOR INSERT WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager', 'warehouse_staff']));

-- ==================== SHIPPING ZONES & PAYMENT ACCOUNTS ====================
DROP POLICY IF EXISTS "Public read active shipping zones" ON public.shipping_zones;
CREATE POLICY "Public read active shipping zones" ON public.shipping_zones
  FOR SELECT USING (is_active = true OR public.is_staff());

DROP POLICY IF EXISTS "Managers write shipping zones" ON public.shipping_zones;
CREATE POLICY "Managers write shipping zones" ON public.shipping_zones
  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));

DROP POLICY IF EXISTS "Staff read delivery drivers" ON public.delivery_drivers;
CREATE POLICY "Staff read delivery drivers" ON public.delivery_drivers
  FOR SELECT USING (public.is_staff() OR user_id = public.current_actor_id());

DROP POLICY IF EXISTS "Managers write delivery drivers" ON public.delivery_drivers;
CREATE POLICY "Managers write delivery drivers" ON public.delivery_drivers
  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));

DROP POLICY IF EXISTS "Staff read driver settlements" ON public.driver_settlements;
CREATE POLICY "Staff read driver settlements" ON public.driver_settlements
  FOR SELECT USING (public.is_staff());

DROP POLICY IF EXISTS "Operators settle driver cashbox" ON public.driver_settlements;
CREATE POLICY "Operators settle driver cashbox" ON public.driver_settlements
  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager', 'order_operator']))
  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager', 'order_operator']));

DROP POLICY IF EXISTS "Staff read driver cashbox transactions" ON public.driver_cashbox_transactions;
CREATE POLICY "Staff read driver cashbox transactions" ON public.driver_cashbox_transactions
  FOR SELECT USING (public.is_staff());

DROP POLICY IF EXISTS "Operators write driver cashbox transactions" ON public.driver_cashbox_transactions;
CREATE POLICY "Operators write driver cashbox transactions" ON public.driver_cashbox_transactions
  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager', 'order_operator']))
  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager', 'order_operator']));

DROP POLICY IF EXISTS "Public read active payment accounts" ON public.payment_accounts;
CREATE POLICY "Public read active payment accounts" ON public.payment_accounts
  FOR SELECT USING (is_active = true OR public.is_staff());

DROP POLICY IF EXISTS "Super admin write payment accounts" ON public.payment_accounts;
CREATE POLICY "Super admin write payment accounts" ON public.payment_accounts
  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));

-- ==================== ORDERS, ITEMS & STATUS HISTORY ====================
DROP POLICY IF EXISTS "Staff read orders" ON public.orders;
CREATE POLICY "Staff read orders" ON public.orders
  FOR SELECT USING (public.is_staff());

DROP POLICY IF EXISTS "Staff manage orders" ON public.orders;
CREATE POLICY "Staff manage orders" ON public.orders
  FOR UPDATE USING (public.is_staff());

DROP POLICY IF EXISTS "Managers insert/delete orders" ON public.orders;
CREATE POLICY "Managers insert/delete orders" ON public.orders
  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager', 'order_operator']))
  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager', 'order_operator']));

DROP POLICY IF EXISTS "Staff read order items" ON public.order_items;
CREATE POLICY "Staff read order items" ON public.order_items
  FOR SELECT USING (public.is_staff());

DROP POLICY IF EXISTS "Order operators write order items" ON public.order_items;
CREATE POLICY "Order operators write order items" ON public.order_items
  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager', 'order_operator']))
  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager', 'order_operator']));

DROP POLICY IF EXISTS "View order history" ON public.order_status_history;
CREATE POLICY "View order history" ON public.order_status_history
  FOR SELECT USING (
    public.is_staff()
    OR EXISTS (SELECT 1 FROM public.orders o WHERE o.id = order_status_history.order_id AND o.user_id = public.current_actor_id())
  );

DROP POLICY IF EXISTS "Staff insert order history" ON public.order_status_history;
CREATE POLICY "Staff insert order history" ON public.order_status_history
  FOR INSERT WITH CHECK (public.is_staff());

-- ==================== MARKETING (BANNERS, COUPONS, FLASH SALES) ====================
DROP POLICY IF EXISTS "Staff read all banners" ON public.banners;
CREATE POLICY "Staff read all banners" ON public.banners
  FOR SELECT USING (public.is_staff());

DROP POLICY IF EXISTS "Marketing managers write banners" ON public.banners;
CREATE POLICY "Marketing managers write banners" ON public.banners
  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));

DROP POLICY IF EXISTS "Staff read all coupons" ON public.coupons;
CREATE POLICY "Staff read all coupons" ON public.coupons
  FOR SELECT USING (public.is_staff());

DROP POLICY IF EXISTS "Marketing managers write coupons" ON public.coupons;
CREATE POLICY "Marketing managers write coupons" ON public.coupons
  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));

DROP POLICY IF EXISTS "View coupon usages" ON public.coupon_usages;
CREATE POLICY "View coupon usages" ON public.coupon_usages
  FOR SELECT USING (public.is_staff() OR user_id = public.current_actor_id());

DROP POLICY IF EXISTS "Public read flash sales" ON public.flash_sales;
CREATE POLICY "Public read flash sales" ON public.flash_sales
  FOR SELECT USING (is_active = true OR public.is_staff());

DROP POLICY IF EXISTS "Marketing managers write flash sales" ON public.flash_sales;
CREATE POLICY "Marketing managers write flash sales" ON public.flash_sales
  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));

DROP POLICY IF EXISTS "Public read flash sale items" ON public.flash_sale_items;
CREATE POLICY "Public read flash sale items" ON public.flash_sale_items
  FOR SELECT USING (true);

DROP POLICY IF EXISTS "Marketing managers write flash sale items" ON public.flash_sale_items;
CREATE POLICY "Marketing managers write flash sale items" ON public.flash_sale_items
  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));

-- ==================== REVIEWS ====================
DROP POLICY IF EXISTS "Anyone can read reviews" ON public.reviews;
CREATE POLICY "Anyone can read reviews" ON public.reviews
  FOR SELECT USING ((is_approved = true AND is_hidden = false) OR public.is_staff() OR user_id = public.current_actor_id());

DROP POLICY IF EXISTS "Support & managers moderate reviews" ON public.reviews;
CREATE POLICY "Support & managers moderate reviews" ON public.reviews
  FOR UPDATE USING (public.has_role(ARRAY['super_admin', 'store_manager', 'support_agent']));

DROP POLICY IF EXISTS "Managers delete reviews" ON public.reviews;
CREATE POLICY "Managers delete reviews" ON public.reviews
  FOR DELETE USING (public.has_role(ARRAY['super_admin', 'store_manager']));

-- ==================== SUPPORT CHAT ====================
DROP POLICY IF EXISTS "Access support conversations" ON public.support_conversations;
CREATE POLICY "Access support conversations" ON public.support_conversations
  FOR SELECT USING (public.is_staff() OR customer_id = public.current_actor_id());

DROP POLICY IF EXISTS "Create support conversations" ON public.support_conversations;
CREATE POLICY "Create support conversations" ON public.support_conversations
  FOR INSERT WITH CHECK (public.is_staff() OR customer_id = public.current_actor_id());

DROP POLICY IF EXISTS "Support update conversations" ON public.support_conversations;
CREATE POLICY "Support update conversations" ON public.support_conversations
  FOR UPDATE USING (public.has_role(ARRAY['super_admin', 'store_manager', 'support_agent']));

DROP POLICY IF EXISTS "Staff read chat messages" ON public.chat_messages;
CREATE POLICY "Staff read chat messages" ON public.chat_messages
  FOR SELECT USING (public.is_staff());

DROP POLICY IF EXISTS "Support send chat messages" ON public.chat_messages;
CREATE POLICY "Support send chat messages" ON public.chat_messages
  FOR INSERT WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager', 'support_agent']) AND sender_id = public.current_actor_id());

DROP POLICY IF EXISTS "Support update chat messages" ON public.chat_messages;
CREATE POLICY "Support update chat messages" ON public.chat_messages
  FOR UPDATE USING (public.has_role(ARRAY['super_admin', 'store_manager', 'support_agent']));

-- ==================== NOTIFICATIONS & CAMPAIGNS ====================
DROP POLICY IF EXISTS "Managers manage notification campaigns" ON public.notification_campaigns;
CREATE POLICY "Managers manage notification campaigns" ON public.notification_campaigns
  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));

DROP POLICY IF EXISTS "Public read active in-app messages" ON public.in_app_messages;
CREATE POLICY "Public read active in-app messages" ON public.in_app_messages
  FOR SELECT USING ((status = 'active' AND (starts_at IS NULL OR starts_at <= NOW()) AND (ends_at IS NULL OR ends_at > NOW())) OR public.is_staff());

DROP POLICY IF EXISTS "Managers manage in-app messages" ON public.in_app_messages;
CREATE POLICY "Managers manage in-app messages" ON public.in_app_messages
  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));

DROP POLICY IF EXISTS "Staff read/insert notifications" ON public.notifications;
CREATE POLICY "Staff read/insert notifications" ON public.notifications
  FOR INSERT WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager', 'order_operator', 'support_agent']));

-- ==================== SETTINGS & AUDIT LOGS ====================
DROP POLICY IF EXISTS "Public read public store settings" ON public.store_settings;
CREATE POLICY "Public read public store settings" ON public.store_settings
  FOR SELECT USING (true);

DROP POLICY IF EXISTS "Managers write store settings" ON public.store_settings;
CREATE POLICY "Managers write store settings" ON public.store_settings
  FOR ALL USING (public.has_role(ARRAY['super_admin', 'store_manager']))
  WITH CHECK (public.has_role(ARRAY['super_admin', 'store_manager']));

DROP POLICY IF EXISTS "Managers view audit logs" ON public.admin_audit_logs;
CREATE POLICY "Managers view audit logs" ON public.admin_audit_logs
  FOR SELECT USING (public.has_role(ARRAY['super_admin', 'store_manager']));

DROP POLICY IF EXISTS "Staff insert audit logs" ON public.admin_audit_logs;
CREATE POLICY "Staff insert audit logs" ON public.admin_audit_logs
  FOR INSERT WITH CHECK (public.is_staff());

-- ==================== STORAGE BUCKETS (SUPABASE ONLY) ====================
DO $$
BEGIN
  IF to_regclass('storage.buckets') IS NOT NULL THEN
    INSERT INTO storage.buckets (id, name, public)
    VALUES
      ('product-images', 'product-images', true),
      ('category-images', 'category-images', true),
      ('brand-logos', 'brand-logos', true),
      ('banner-images', 'banner-images', true),
      ('in-app-messages', 'in-app-messages', true),
      ('avatars', 'avatars', true),
      ('review-images', 'review-images', true),
      ('payment-receipts', 'payment-receipts', false),
      ('chat-attachments', 'chat-attachments', false)
    ON CONFLICT (id) DO UPDATE SET public = EXCLUDED.public;
  END IF;
END $$;

DO $$
BEGIN
  IF to_regclass('storage.objects') IS NOT NULL THEN
    EXECUTE 'DROP POLICY IF EXISTS "Staff upload public catalog buckets" ON storage.objects';
    EXECUTE $p$
      CREATE POLICY "Staff upload public catalog buckets" ON storage.objects
      FOR INSERT TO authenticated
      WITH CHECK (
        bucket_id IN ('product-images', 'category-images', 'brand-logos', 'banner-images')
        AND public.has_role(ARRAY['super_admin', 'store_manager'])
      )
    $p$;

    EXECUTE 'DROP POLICY IF EXISTS "Users upload own payment receipts" ON storage.objects';
    EXECUTE $p$
      CREATE POLICY "Users upload own payment receipts" ON storage.objects
      FOR INSERT TO authenticated
      WITH CHECK (
        bucket_id = 'payment-receipts'
        AND (storage.foldername(name))[1] = auth.uid()::text
      )
    $p$;

    EXECUTE 'DROP POLICY IF EXISTS "Staff & owner read payment receipts" ON storage.objects';
    EXECUTE $p$
      CREATE POLICY "Staff & owner read payment receipts" ON storage.objects
      FOR SELECT TO authenticated
      USING (
        bucket_id = 'payment-receipts'
        AND (
          public.has_role(ARRAY['super_admin', 'store_manager', 'order_operator'])
          OR (storage.foldername(name))[1] = auth.uid()::text
        )
      )
    $p$;

    EXECUTE 'DROP POLICY IF EXISTS "Authenticated upload chat attachments" ON storage.objects';
    EXECUTE $p$
      CREATE POLICY "Authenticated upload chat attachments" ON storage.objects
      FOR INSERT TO authenticated
      WITH CHECK (bucket_id = 'chat-attachments')
    $p$;

    EXECUTE 'DROP POLICY IF EXISTS "Staff & participants read chat attachments" ON storage.objects';
    EXECUTE $p$
      CREATE POLICY "Staff & participants read chat attachments" ON storage.objects
      FOR SELECT TO authenticated
      USING (
        bucket_id = 'chat-attachments'
        AND (public.is_staff() OR (storage.foldername(name))[1] = auth.uid()::text)
      )
    $p$;
  END IF;
END $$;

-- ==================== FUNCTION EXECUTION PERMISSIONS ====================
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
    REVOKE ALL ON FUNCTION public.get_admin_kpis() FROM anon;
    REVOKE ALL ON FUNCTION public.get_dashboard_metrics(TIMESTAMPTZ, TIMESTAMPTZ) FROM anon;
    REVOKE ALL ON FUNCTION public.verify_order_payment(UUID, TEXT, TEXT) FROM anon;
    REVOKE ALL ON FUNCTION public.adjust_inventory(UUID, UUID, INTEGER, TEXT, TEXT) FROM anon;
    REVOKE ALL ON FUNCTION public.update_order_status(UUID, TEXT, TEXT) FROM anon;
    REVOKE ALL ON FUNCTION public.transition_order_status(UUID, TEXT) FROM anon;
    GRANT EXECUTE ON FUNCTION public.validate_coupon(TEXT, UUID, NUMERIC) TO anon;
  END IF;

  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
    GRANT EXECUTE ON FUNCTION public.is_staff() TO authenticated;
    GRANT EXECUTE ON FUNCTION public.has_role(TEXT[]) TO authenticated;
    GRANT EXECUTE ON FUNCTION public.validate_coupon(TEXT, UUID, NUMERIC) TO authenticated;
    GRANT EXECUTE ON FUNCTION public.create_order_atomic(UUID, UUID, JSONB, TEXT, TEXT, TEXT, TEXT, TEXT, UUID, JSONB, TEXT) TO authenticated;
    GRANT EXECUTE ON FUNCTION public.update_order_status(UUID, TEXT, TEXT) TO authenticated;
    GRANT EXECUTE ON FUNCTION public.verify_order_payment(UUID, TEXT, TEXT) TO authenticated;
    GRANT EXECUTE ON FUNCTION public.adjust_inventory(UUID, UUID, INTEGER, TEXT, TEXT) TO authenticated;
    GRANT EXECUTE ON FUNCTION public.get_dashboard_metrics(TIMESTAMPTZ, TIMESTAMPTZ) TO authenticated;
    GRANT EXECUTE ON FUNCTION public.get_admin_kpis() TO authenticated;
  END IF;
END $$;

-- ==================== FINANCE & ACCOUNTING RLS ====================
ALTER TABLE IF EXISTS public.finance_accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.finance_journal_entries ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.finance_journal_lines ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.finance_expenses ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.supplier_payouts ENABLE ROW LEVEL SECURITY;

COMMIT;
