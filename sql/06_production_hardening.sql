-- ============================================================================
-- SHANZA (TStore) - 06_production_hardening.sql
-- Production hardening migration:
-- 1. Password reset verification code table (server-managed OTP / WhatsApp flow)
-- 2. Atomic order creation with flash-sale pricing/limits, aggregated duplicate
--    item stock checks, FOR UPDATE coupon locking, and payment method validation
-- 3. Coupon usage restoration on order cancellation/refund
-- 4. Guard against verifying payment as 'paid' on cancelled orders
-- 5. Complete customer & storefront RLS policies for least-privilege DB roles
-- Idempotent: safe to re-run multiple times.
-- ============================================================================

BEGIN;

-- ==================== 1. PASSWORD RESET TOKENS ====================
CREATE TABLE IF NOT EXISTS public.password_reset_tokens (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  code_hash TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  expires_at TIMESTAMPTZ NOT NULL,
  used_at TIMESTAMPTZ,
  issued_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_password_reset_tokens_user_active
  ON public.password_reset_tokens (user_id, created_at DESC)
  WHERE used_at IS NULL;

-- ==================== 2. HARDENED ATOMIC ORDER CREATION RPC ====================
CREATE OR REPLACE FUNCTION public.create_order_atomic(
  p_user_id UUID,
  p_address_id UUID,
  p_items JSONB,
  p_payment_method TEXT,
  p_coupon_code TEXT DEFAULT NULL,
  p_payment_reference TEXT DEFAULT NULL,
  p_payment_receipt_url TEXT DEFAULT NULL,
  p_notes TEXT DEFAULT NULL,
  p_shipping_zone_id UUID DEFAULT NULL,
  p_shipping_address JSONB DEFAULT NULL,
  p_source TEXT DEFAULT 'app'
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, auth
AS $$
DECLARE
  v_actor UUID := public.current_actor_id();
  v_order_id UUID;
  v_order_number TEXT;
  v_item JSONB;
  v_agg RECORD;
  v_product public.products%ROWTYPE;
  v_variation public.product_variations%ROWTYPE;
  v_flash RECORD;
  v_pay_acct public.payment_accounts%ROWTYPE;
  v_has_pay_accts BOOLEAN := false;
  v_unit_price NUMERIC(12,2);
  v_qty INTEGER;
  v_subtotal NUMERIC(12,2) := 0;
  v_shipping_cost NUMERIC(12,2) := 0;
  v_discount NUMERIC(12,2) := 0;
  v_total NUMERIC(12,2) := 0;
  v_coupon_res JSONB;
  v_coupon_id UUID;
  v_zone public.shipping_zones%ROWTYPE;
  v_addr JSONB := p_shipping_address;
  v_payment_status TEXT := 'pending';
  v_new_stock INTEGER;
  v_item_name TEXT;
  v_item_img TEXT;
BEGIN
  IF p_items IS NULL OR jsonb_typeof(p_items) <> 'array' OR jsonb_array_length(p_items) = 0 THEN
    RAISE EXCEPTION 'Order must contain at least one item';
  END IF;

  -- Non-staff users may only create orders for themselves
  IF v_actor IS NOT NULL AND NOT public.is_staff() AND p_user_id IS DISTINCT FROM v_actor THEN
    RAISE EXCEPTION 'Unauthorized: cannot create order for another user';
  END IF;

  -- Validate payment method against active payment_accounts when configured
  SELECT EXISTS(SELECT 1 FROM public.payment_accounts WHERE is_active = true) INTO v_has_pay_accts;
  IF v_has_pay_accts AND COALESCE(p_source, 'app') = 'app' THEN
    SELECT * INTO v_pay_acct
    FROM public.payment_accounts
    WHERE method_code = btrim(p_payment_method) AND is_active = true
    LIMIT 1;

    IF NOT FOUND THEN
      RAISE EXCEPTION 'وسيلة الدفع المحددة غير متاحة حالياً: %', p_payment_method;
    END IF;

    IF v_pay_acct.requires_receipt
       AND (p_payment_reference IS NULL OR btrim(p_payment_reference) = '')
       AND (p_payment_receipt_url IS NULL OR btrim(p_payment_receipt_url) = '') THEN
      RAISE EXCEPTION 'يرجى إدخال رقم الحوالة أو إرفاق صورة إشعار التحويل لإتمام الطلب';
    END IF;
  END IF;

  -- Snapshot address if address_id provided and shipping_address not explicitly passed
  IF v_addr IS NULL AND p_address_id IS NOT NULL THEN
    SELECT jsonb_build_object(
      'full_name', a.full_name,
      'phone', a.phone,
      'address_line1', a.address_line1,
      'address_line2', a.address_line2,
      'city', a.city,
      'state', a.state,
      'postal_code', a.postal_code,
      'country', a.country,
      'latitude', a.latitude,
      'longitude', a.longitude
    ) INTO v_addr
    FROM public.addresses a
    WHERE a.id = p_address_id;
  END IF;

  -- Pass 0: Validate aggregated quantities per (product_id, variation_id) so duplicate items cannot bypass stock
  FOR v_agg IN
    SELECT
      NULLIF(btrim(elem->>'product_id'), '')::uuid AS product_id,
      NULLIF(btrim(elem->>'variation_id'), '')::uuid AS variation_id,
      SUM(COALESCE((elem->>'quantity')::int, 1))::int AS total_qty
    FROM jsonb_array_elements(p_items) AS elem
    WHERE NULLIF(btrim(elem->>'product_id'), '') IS NOT NULL
    GROUP BY 1, 2
    ORDER BY 1, 2 NULLS FIRST
  LOOP
    IF v_agg.total_qty <= 0 THEN
      RAISE EXCEPTION 'Invalid item quantity';
    END IF;

    SELECT * INTO v_product
    FROM public.products
    WHERE id = v_agg.product_id
    FOR UPDATE;

    IF NOT FOUND OR NOT v_product.is_active THEN
      RAISE EXCEPTION 'Product not found or inactive: %', v_agg.product_id;
    END IF;

    IF v_agg.variation_id IS NOT NULL THEN
      SELECT * INTO v_variation
      FROM public.product_variations
      WHERE id = v_agg.variation_id AND product_id = v_product.id
      FOR UPDATE;

      IF NOT FOUND OR NOT v_variation.is_active THEN
        RAISE EXCEPTION 'Product variation not found or inactive';
      END IF;

      IF v_variation.stock < v_agg.total_qty THEN
        RAISE EXCEPTION 'Insufficient stock for variation %', v_variation.id;
      END IF;
    ELSE
      IF v_product.stock < v_agg.total_qty THEN
        RAISE EXCEPTION 'Insufficient stock for product %', v_product.name;
      END IF;
    END IF;
  END LOOP;

  -- Pass 1: Compute authoritative subtotal including active flash sales
  FOR v_item IN SELECT * FROM jsonb_array_elements(p_items)
  LOOP
    v_qty := COALESCE((v_item->>'quantity')::int, 1);
    IF v_qty <= 0 THEN
      RAISE EXCEPTION 'Invalid item quantity';
    END IF;

    IF v_item->>'product_id' IS NOT NULL AND btrim(v_item->>'product_id') <> '' THEN
      SELECT * INTO v_product FROM public.products WHERE id = (v_item->>'product_id')::uuid;

      IF v_item->>'variation_id' IS NOT NULL AND btrim(v_item->>'variation_id') <> '' THEN
        SELECT * INTO v_variation
        FROM public.product_variations
        WHERE id = (v_item->>'variation_id')::uuid AND product_id = v_product.id;
        v_unit_price := COALESCE(v_variation.sale_price, v_variation.price);
      ELSE
        v_unit_price := COALESCE(v_product.sale_price, v_product.price);
      END IF;

      -- Check active flash sale price and limit for this product
      SELECT fsi.id, fsi.flash_price, fsi.stock_limit, fsi.sold_count
      INTO v_flash
      FROM public.flash_sale_items fsi
      JOIN public.flash_sales fs ON fs.id = fsi.flash_sale_id
      WHERE fsi.product_id = v_product.id
        AND fs.is_active = true
        AND fs.starts_at <= NOW()
        AND fs.ends_at > NOW()
        AND (fsi.stock_limit IS NULL OR (fsi.sold_count + v_qty) <= fsi.stock_limit)
      ORDER BY fsi.flash_price ASC
      LIMIT 1
      FOR UPDATE OF fsi;

      IF FOUND AND v_flash.flash_price < v_unit_price THEN
        v_unit_price := v_flash.flash_price;
      END IF;
    ELSE
      IF NOT public.is_staff() THEN
        RAISE EXCEPTION 'product_id is required for customer orders';
      END IF;
      v_unit_price := COALESCE((v_item->>'price')::numeric, 0);
    END IF;

    v_subtotal := v_subtotal + (v_unit_price * v_qty);
  END LOOP;

  -- Coupon validation with row lock to prevent concurrent usage-limit race
  IF p_coupon_code IS NOT NULL AND btrim(p_coupon_code) <> '' THEN
    PERFORM 1 FROM public.coupons WHERE upper(btrim(code)) = upper(btrim(p_coupon_code)) FOR UPDATE;
    v_coupon_res := public.validate_coupon(p_coupon_code, p_user_id, v_subtotal);
    IF NOT COALESCE((v_coupon_res->>'valid')::boolean, false) THEN
      RAISE EXCEPTION '%', COALESCE(v_coupon_res->>'reason', 'Invalid coupon');
    END IF;
    v_coupon_id := (v_coupon_res->>'coupon_id')::uuid;
    v_discount := COALESCE((v_coupon_res->>'discount_amount')::numeric, 0);
  END IF;

  -- Shipping zone fee calculation
  IF p_shipping_zone_id IS NOT NULL THEN
    SELECT * INTO v_zone FROM public.shipping_zones WHERE id = p_shipping_zone_id AND is_active = true;
    IF FOUND THEN
      IF v_zone.free_shipping_threshold IS NOT NULL AND v_subtotal >= v_zone.free_shipping_threshold THEN
        v_shipping_cost := 0;
      ELSE
        v_shipping_cost := v_zone.shipping_fee;
      END IF;
    END IF;
  ELSIF v_addr IS NOT NULL AND v_addr->>'city' IS NOT NULL THEN
    SELECT * INTO v_zone
    FROM public.shipping_zones
    WHERE governorate = v_addr->>'city'
      AND is_active = true
      AND (district IS NULL OR district = '' OR district = COALESCE(v_addr->>'state', ''))
    ORDER BY (district = COALESCE(v_addr->>'state', '')) DESC, (district IS NULL OR district = '') DESC
    LIMIT 1;

    IF FOUND THEN
      p_shipping_zone_id := v_zone.id;
      IF v_zone.free_shipping_threshold IS NOT NULL AND v_subtotal >= v_zone.free_shipping_threshold THEN
        v_shipping_cost := 0;
      ELSE
        v_shipping_cost := v_zone.shipping_fee;
      END IF;
    END IF;
  END IF;

  v_total := GREATEST(v_subtotal + v_shipping_cost - v_discount, 0);

  IF p_payment_method <> 'cash' AND (
    (p_payment_reference IS NOT NULL AND btrim(p_payment_reference) <> '') OR
    (p_payment_receipt_url IS NOT NULL AND btrim(p_payment_receipt_url) <> '')
  ) THEN
    v_payment_status := 'awaiting_verification';
  END IF;

  INSERT INTO public.orders (
    user_id, address_id, coupon_id, shipping_zone_id,
    status, subtotal, shipping_cost, discount, total,
    coupon_code, payment_method, payment_status,
    payment_reference, payment_receipt_url, source,
    notes, shipping_address
  )
  VALUES (
    p_user_id, p_address_id, v_coupon_id, p_shipping_zone_id,
    'pending', v_subtotal, v_shipping_cost, v_discount, v_total,
    NULLIF(btrim(p_coupon_code), ''), p_payment_method, v_payment_status,
    NULLIF(btrim(p_payment_reference), ''), NULLIF(btrim(p_payment_receipt_url), ''), COALESCE(p_source, 'app'),
    p_notes, v_addr
  )
  RETURNING id, order_number INTO v_order_id, v_order_number;

  -- Pass 2: insert order_items, deduct inventory, increment flash_sale_items.sold_count
  FOR v_item IN SELECT * FROM jsonb_array_elements(p_items)
  LOOP
    v_qty := (v_item->>'quantity')::int;

    IF v_item->>'product_id' IS NOT NULL AND btrim(v_item->>'product_id') <> '' THEN
      SELECT * INTO v_product FROM public.products WHERE id = (v_item->>'product_id')::uuid;
      v_item_name := COALESCE(NULLIF(v_item->>'product_name', ''), v_product.name_ar, v_product.name);
      v_item_img := COALESCE(NULLIF(v_item->>'product_image', ''), v_product.thumbnail);

      IF v_item->>'variation_id' IS NOT NULL AND btrim(v_item->>'variation_id') <> '' THEN
        SELECT * INTO v_variation FROM public.product_variations WHERE id = (v_item->>'variation_id')::uuid;
        v_unit_price := COALESCE(v_variation.sale_price, v_variation.price);
        v_new_stock := v_variation.stock - v_qty;

        UPDATE public.product_variations SET stock = v_new_stock, updated_at = NOW() WHERE id = v_variation.id;

        UPDATE public.products
        SET stock = (SELECT COALESCE(SUM(stock), 0) FROM public.product_variations WHERE product_id = v_product.id AND is_active = true),
            updated_at = NOW()
        WHERE id = v_product.id;

        INSERT INTO public.inventory_movements (
          product_id, variation_id, order_id, change_qty, balance_after, reason, notes, created_by
        ) VALUES (
          v_product.id, v_variation.id, v_order_id, -v_qty, v_new_stock, 'order_placed',
          'خصم تلقائي عند إنشاء الطلب ' || v_order_number, v_actor
        );
      ELSE
        v_unit_price := COALESCE(v_product.sale_price, v_product.price);
        v_new_stock := v_product.stock - v_qty;

        UPDATE public.products SET stock = v_new_stock, updated_at = NOW() WHERE id = v_product.id;

        INSERT INTO public.inventory_movements (
          product_id, variation_id, order_id, change_qty, balance_after, reason, notes, created_by
        ) VALUES (
          v_product.id, NULL, v_order_id, -v_qty, v_new_stock, 'order_placed',
          'خصم تلقائي عند إنشاء الطلب ' || v_order_number, v_actor
        );
      END IF;

      -- Apply and record flash sale sold_count if eligible
      SELECT fsi.id, fsi.flash_price, fsi.stock_limit, fsi.sold_count
      INTO v_flash
      FROM public.flash_sale_items fsi
      JOIN public.flash_sales fs ON fs.id = fsi.flash_sale_id
      WHERE fsi.product_id = v_product.id
        AND fs.is_active = true
        AND fs.starts_at <= NOW()
        AND fs.ends_at > NOW()
        AND (fsi.stock_limit IS NULL OR (fsi.sold_count + v_qty) <= fsi.stock_limit)
      ORDER BY fsi.flash_price ASC
      LIMIT 1;

      IF FOUND AND v_flash.flash_price < v_unit_price THEN
        v_unit_price := v_flash.flash_price;
        UPDATE public.flash_sale_items
        SET sold_count = sold_count + v_qty
        WHERE id = v_flash.id;
      END IF;

      INSERT INTO public.order_items (
        order_id, product_id, variation_id, product_name, product_image, price, quantity, selected_attributes
      ) VALUES (
        v_order_id, v_product.id,
        NULLIF(v_item->>'variation_id', '')::uuid,
        v_item_name, v_item_img, v_unit_price, v_qty, v_item->'selected_attributes'
      );
    ELSE
      INSERT INTO public.order_items (
        order_id, product_id, variation_id, product_name, product_image, price, quantity, selected_attributes
      ) VALUES (
        v_order_id, NULL, NULL,
        COALESCE(v_item->>'product_name', 'منتج مخصص'),
        v_item->>'product_image',
        COALESCE((v_item->>'price')::numeric, 0),
        v_qty,
        v_item->'selected_attributes'
      );
    END IF;
  END LOOP;

  IF v_coupon_id IS NOT NULL AND p_user_id IS NOT NULL THEN
    INSERT INTO public.coupon_usages (coupon_id, user_id, order_id, discount_applied)
    VALUES (v_coupon_id, p_user_id, v_order_id, v_discount);

    UPDATE public.coupons SET used_count = used_count + 1, updated_at = NOW() WHERE id = v_coupon_id;
  END IF;

  INSERT INTO public.order_status_history (order_id, from_status, to_status, note, changed_by)
  VALUES (v_order_id, NULL, 'pending', 'تم إنشاء الطلب', v_actor);

  IF p_user_id IS NOT NULL THEN
    INSERT INTO public.notifications (user_id, title, body, type, data)
    VALUES (
      p_user_id,
      'تم استلام طلبك بنجاح',
      format('تم تسجيل طلبك رقم %s بمبلغ إجمالي %s ر.ي', v_order_number, v_total),
      'order',
      jsonb_build_object('order_id', v_order_id, 'order_number', v_order_number, 'status', 'pending')
    );
  END IF;

  RETURN jsonb_build_object(
    'ok', true,
    'order_id', v_order_id,
    'order_number', v_order_number,
    'subtotal', v_subtotal,
    'shipping_cost', v_shipping_cost,
    'discount', v_discount,
    'total', v_total,
    'status', 'pending',
    'payment_status', v_payment_status
  );
END;
$$;

-- ==================== 3. RESTORE COUPON ON ORDER CANCEL / REFUND ====================
CREATE OR REPLACE FUNCTION public.trg_restore_coupon_on_order_cancel()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
  IF NEW.status IN ('cancelled', 'refunded')
     AND OLD.status NOT IN ('cancelled', 'refunded')
     AND NEW.coupon_id IS NOT NULL THEN
    DELETE FROM public.coupon_usages WHERE order_id = NEW.id;
    UPDATE public.coupons
    SET used_count = GREATEST(0, used_count - 1), updated_at = NOW()
    WHERE id = NEW.coupon_id;
  END IF;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_restore_coupon_on_cancel ON public.orders;
CREATE TRIGGER trg_restore_coupon_on_cancel
  AFTER UPDATE OF status ON public.orders
  FOR EACH ROW
  EXECUTE FUNCTION public.trg_restore_coupon_on_order_cancel();

-- ==================== 4. HARDENED PAYMENT VERIFICATION RPC ====================
CREATE OR REPLACE FUNCTION public.verify_order_payment(
  order_uuid UUID,
  new_payment_status TEXT,
  note_text TEXT DEFAULT NULL
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, auth
AS $$
DECLARE
  v_actor UUID := public.current_actor_id();
  v_order public.orders%ROWTYPE;
  v_title TEXT;
  v_body TEXT;
BEGIN
  IF NOT public.has_role(ARRAY['super_admin', 'store_manager', 'order_operator']) THEN
    RAISE EXCEPTION 'Unauthorized: role cannot verify payments';
  END IF;

  IF new_payment_status NOT IN ('pending', 'awaiting_verification', 'paid', 'failed', 'refunded') THEN
    RAISE EXCEPTION 'Invalid payment status: %', new_payment_status;
  END IF;

  SELECT * INTO v_order FROM public.orders WHERE id = order_uuid FOR UPDATE;
  IF NOT FOUND THEN
    RETURN jsonb_build_object('ok', false, 'message', 'الطلب غير موجود');
  END IF;

  IF v_order.status = 'cancelled' AND new_payment_status = 'paid' THEN
    RETURN jsonb_build_object('ok', false, 'message', 'لا يمكن اعتماد الدفع لطلب ملغي');
  END IF;

  UPDATE public.orders
  SET
    payment_status = new_payment_status,
    payment_verified_at = CASE WHEN new_payment_status = 'paid' THEN NOW() ELSE payment_verified_at END,
    payment_verified_by = CASE WHEN new_payment_status IN ('paid', 'failed', 'refunded') THEN v_actor ELSE payment_verified_by END,
    admin_notes = CASE
      WHEN note_text IS NOT NULL AND btrim(note_text) <> ''
      THEN trim(both E'\n' from COALESCE(admin_notes, '') || E'\n[مراجعة الدفع] ' || note_text)
      ELSE admin_notes
    END,
    updated_at = NOW()
  WHERE id = order_uuid;

  IF new_payment_status = 'paid' THEN
    IF v_order.payment_method = 'cash' THEN
      v_title := 'تم استلام الدفع عند الاستلام للطلب ' || COALESCE(v_order.order_number, '');
      v_body := COALESCE(NULLIF(btrim(note_text), ''), 'تم تأكيد استلام المبلغ نقداً عند التسليم بنجاح.');
    ELSE
      v_title := 'تم اعتماد الحوالة للطلب ' || COALESCE(v_order.order_number, '');
      v_body := COALESCE(NULLIF(btrim(note_text), ''), 'تم التحقق من دفعتك واعتمادها بنجاح.');
    END IF;
  ELSIF new_payment_status = 'failed' THEN
    v_title := 'تعذر اعتماد الحوالة للطلب ' || COALESCE(v_order.order_number, '');
    v_body := COALESCE(NULLIF(btrim(note_text), ''), 'يرجى مراجعة رقم المرجع أو إرفاق إشعار حوالة واضح.');
  ELSIF new_payment_status = 'refunded' THEN
    v_title := 'تم استرداد مبلغ الطلب ' || COALESCE(v_order.order_number, '');
    v_body := COALESCE(NULLIF(btrim(note_text), ''), 'تمت معالجة استرداد المبلغ لحسابك.');
  END IF;

  IF v_order.user_id IS NOT NULL AND v_title IS NOT NULL THEN
    INSERT INTO public.notifications (user_id, title, body, type, data)
    VALUES (
      v_order.user_id, v_title, v_body, 'order',
      jsonb_build_object('order_id', order_uuid, 'payment_status', new_payment_status)
    );
  END IF;

  INSERT INTO public.admin_audit_logs (actor_id, action, entity_type, entity_id, old_data, new_data)
  VALUES (
    v_actor, 'order.payment_verified', 'order', order_uuid::text,
    jsonb_build_object('payment_status', v_order.payment_status),
    jsonb_build_object('payment_status', new_payment_status, 'note', note_text)
  );

  RETURN jsonb_build_object('ok', true, 'order_id', order_uuid, 'payment_status', new_payment_status);
END;
$$;

-- ==================== 5. COMPLETE CUSTOMER & STOREFRONT RLS POLICIES ====================
ALTER TABLE public.device_tokens ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.refresh_tokens ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.password_reset_tokens ENABLE ROW LEVEL SECURITY;

DO $$
BEGIN
  -- Customer own-row access
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='profiles' AND policyname='Customer manage own profile') THEN
    CREATE POLICY "Customer manage own profile" ON public.profiles
      FOR ALL USING (id = public.current_actor_id()) WITH CHECK (id = public.current_actor_id());
  END IF;

  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='addresses' AND policyname='Customer manage own addresses') THEN
    CREATE POLICY "Customer manage own addresses" ON public.addresses
      FOR ALL USING (user_id = public.current_actor_id()) WITH CHECK (user_id = public.current_actor_id());
  END IF;

  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='wishlist' AND policyname='Customer manage own wishlist') THEN
    CREATE POLICY "Customer manage own wishlist" ON public.wishlist
      FOR ALL USING (user_id = public.current_actor_id()) WITH CHECK (user_id = public.current_actor_id());
  END IF;

  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='cart_items' AND policyname='Customer manage own cart') THEN
    CREATE POLICY "Customer manage own cart" ON public.cart_items
      FOR ALL USING (user_id = public.current_actor_id()) WITH CHECK (user_id = public.current_actor_id());
  END IF;

  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='orders' AND policyname='Customer read own orders') THEN
    CREATE POLICY "Customer read own orders" ON public.orders
      FOR SELECT USING (user_id = public.current_actor_id());
  END IF;

  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='order_items' AND policyname='Customer read own order items') THEN
    CREATE POLICY "Customer read own order items" ON public.order_items
      FOR SELECT USING (EXISTS (SELECT 1 FROM public.orders o WHERE o.id = order_id AND o.user_id = public.current_actor_id()));
  END IF;

  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='notifications' AND policyname='Customer manage own notifications') THEN
    CREATE POLICY "Customer manage own notifications" ON public.notifications
      FOR ALL USING (user_id = public.current_actor_id()) WITH CHECK (user_id = public.current_actor_id());
  END IF;

  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='chat_messages' AND policyname='Customer access own chat') THEN
    CREATE POLICY "Customer access own chat" ON public.chat_messages
      FOR ALL USING (sender_id = public.current_actor_id() OR receiver_id = public.current_actor_id())
      WITH CHECK (sender_id = public.current_actor_id());
  END IF;

  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='device_tokens' AND policyname='Customer manage own device tokens') THEN
    CREATE POLICY "Customer manage own device tokens" ON public.device_tokens
      FOR ALL USING (user_id = public.current_actor_id() OR public.is_staff())
      WITH CHECK (user_id = public.current_actor_id() OR public.is_staff());
  END IF;

  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='refresh_tokens' AND policyname='Customer manage own refresh tokens') THEN
    CREATE POLICY "Customer manage own refresh tokens" ON public.refresh_tokens
      FOR ALL USING (user_id = public.current_actor_id() OR public.is_staff())
      WITH CHECK (user_id = public.current_actor_id() OR public.is_staff());
  END IF;

  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='password_reset_tokens' AND policyname='Staff and own reset tokens') THEN
    CREATE POLICY "Staff and own reset tokens" ON public.password_reset_tokens
      FOR ALL USING (user_id = public.current_actor_id() OR public.is_staff())
      WITH CHECK (user_id = public.current_actor_id() OR public.is_staff());
  END IF;
END $$;

COMMIT;
