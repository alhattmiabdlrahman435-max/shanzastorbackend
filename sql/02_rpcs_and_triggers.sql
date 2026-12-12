-- ============================================================================
-- SHANZA (TStore) - 02_rpcs_and_triggers.sql
-- Hardened functions, triggers, RBAC helpers, atomic checkout, state machine,
-- payment verification, inventory ledger, and analytics KPIs.
-- Every SECURITY DEFINER sets search_path explicitly.
-- ============================================================================

BEGIN;

-- ==================== 1. ACTOR & RBAC HELPERS ====================
CREATE OR REPLACE FUNCTION public.current_actor_id()
RETURNS UUID
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public, auth
AS $$
  SELECT COALESCE(
    NULLIF(current_setting('app.current_user_id', true), '')::uuid,
    auth.uid()
  );
$$;

CREATE OR REPLACE FUNCTION public.is_staff()
RETURNS BOOLEAN
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = public, auth
AS $$
DECLARE
  v_uid UUID := public.current_actor_id();
  v_role TEXT;
  v_blocked BOOLEAN;
BEGIN
  IF v_uid IS NULL THEN
    RETURN false;
  END IF;

  SELECT role, is_blocked
  INTO v_role, v_blocked
  FROM public.profiles
  WHERE id = v_uid;

  IF NOT FOUND OR COALESCE(v_blocked, false) THEN
    RETURN false;
  END IF;

  RETURN v_role IN ('super_admin', 'store_manager', 'order_operator', 'warehouse_staff', 'support_agent');
END;
$$;

CREATE OR REPLACE FUNCTION public.has_role(allowed_roles TEXT[])
RETURNS BOOLEAN
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = public, auth
AS $$
DECLARE
  v_uid UUID := public.current_actor_id();
  v_role TEXT;
  v_blocked BOOLEAN;
BEGIN
  IF v_uid IS NULL THEN
    RETURN false;
  END IF;

  SELECT role, is_blocked
  INTO v_role, v_blocked
  FROM public.profiles
  WHERE id = v_uid;

  IF NOT FOUND OR COALESCE(v_blocked, false) THEN
    RETURN false;
  END IF;

  RETURN v_role = ANY(allowed_roles);
END;
$$;

-- Backward compatibility wrapper for legacy RLS policies
CREATE OR REPLACE FUNCTION public.is_admin()
RETURNS BOOLEAN
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public, auth
AS $$
  SELECT public.has_role(ARRAY['super_admin', 'store_manager'])
      OR COALESCE((auth.jwt() -> 'app_metadata' ->> 'role') IN ('admin', 'super_admin'), false);
$$;

-- ==================== 2. STANDARD TRIGGERS (HARDENED SEARCH_PATH) ====================
CREATE OR REPLACE FUNCTION public.update_updated_at()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = public
AS $$
BEGIN
  NEW.updated_at = NOW();
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS update_categories_updated_at ON public.categories;
CREATE TRIGGER update_categories_updated_at
  BEFORE UPDATE ON public.categories
  FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();

DROP TRIGGER IF EXISTS update_brands_updated_at ON public.brands;
CREATE TRIGGER update_brands_updated_at
  BEFORE UPDATE ON public.brands
  FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();

DROP TRIGGER IF EXISTS update_product_variations_updated_at ON public.product_variations;
CREATE TRIGGER update_product_variations_updated_at
  BEFORE UPDATE ON public.product_variations
  FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();

DROP TRIGGER IF EXISTS update_shipping_zones_updated_at ON public.shipping_zones;
CREATE TRIGGER update_shipping_zones_updated_at
  BEFORE UPDATE ON public.shipping_zones
  FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();

DROP TRIGGER IF EXISTS update_coupons_updated_at ON public.coupons;
CREATE TRIGGER update_coupons_updated_at
  BEFORE UPDATE ON public.coupons
  FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();

DROP TRIGGER IF EXISTS update_banners_updated_at ON public.banners;
CREATE TRIGGER update_banners_updated_at
  BEFORE UPDATE ON public.banners
  FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();

DROP TRIGGER IF EXISTS update_flash_sales_updated_at ON public.flash_sales;
CREATE TRIGGER update_flash_sales_updated_at
  BEFORE UPDATE ON public.flash_sales
  FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();

DROP TRIGGER IF EXISTS update_support_conversations_updated_at ON public.support_conversations;
CREATE TRIGGER update_support_conversations_updated_at
  BEFORE UPDATE ON public.support_conversations
  FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();

-- Keep legacy product column sync safe with explicit search_path
CREATE OR REPLACE FUNCTION public.sync_product_fields()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = public
AS $$
BEGIN
  IF NEW.stock IS NOT NULL THEN
    IF to_jsonb(NEW) ? 'stock_quantity' THEN
      -- handled only when column exists
      NULL;
    END IF;
  END IF;
  IF NEW.name_en IS NULL AND NEW.name IS NOT NULL THEN
    NEW.name_en := NEW.name;
  END IF;
  IF NEW.name_ar IS NULL AND NEW.name IS NOT NULL THEN
    NEW.name_ar := NEW.name;
  END IF;
  RETURN NEW;
END;
$$;

-- Recalculate rating excluding hidden / unapproved reviews
CREATE OR REPLACE FUNCTION public.update_product_rating()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = public
AS $$
DECLARE
  v_product_id UUID;
BEGIN
  v_product_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.product_id ELSE NEW.product_id END;

  UPDATE public.products
  SET
    rating = COALESCE((
      SELECT ROUND(AVG(rating)::numeric, 1)
      FROM public.reviews
      WHERE product_id = v_product_id AND is_approved = true AND is_hidden = false
    ), 0),
    reviews_count = (
      SELECT COUNT(*)::int
      FROM public.reviews
      WHERE product_id = v_product_id AND is_approved = true AND is_hidden = false
    )
  WHERE id = v_product_id;

  RETURN COALESCE(NEW, OLD);
END;
$$;

DROP TRIGGER IF EXISTS update_rating_after_review ON public.reviews;
CREATE TRIGGER update_rating_after_review
  AFTER INSERT OR UPDATE OR DELETE ON public.reviews
  FOR EACH ROW EXECUTE FUNCTION public.update_product_rating();

-- ==================== 3. ORDER NUMBER GENERATOR ====================
CREATE OR REPLACE FUNCTION public.generate_order_number()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = public
AS $$
DECLARE
  v_seq BIGINT;
  v_date_part TEXT;
BEGIN
  IF NEW.order_number IS NULL OR btrim(NEW.order_number) = '' THEN
    v_seq := nextval('public.order_number_seq');
    v_date_part := to_char(COALESCE(NEW.created_at, NOW()) AT TIME ZONE 'Asia/Aden', 'YYYYMMDD');
    NEW.order_number := 'SHZ-' || v_date_part || '-' || lpad(v_seq::text, 4, '0');
  END IF;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_generate_order_number ON public.orders;
CREATE TRIGGER trg_generate_order_number
  BEFORE INSERT ON public.orders
  FOR EACH ROW EXECUTE FUNCTION public.generate_order_number();

-- ==================== 4. VALIDATE COUPON RPC ====================
CREATE OR REPLACE FUNCTION public.validate_coupon(
  code_input TEXT,
  user_uuid UUID,
  subtotal_input NUMERIC
)
RETURNS JSONB
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_coupon public.coupons%ROWTYPE;
  v_user_uses INTEGER := 0;
  v_discount NUMERIC(12,2) := 0;
BEGIN
  IF code_input IS NULL OR btrim(code_input) = '' THEN
    RETURN jsonb_build_object('valid', false, 'reason', 'يرجى إدخال رمز الكوبون');
  END IF;

  SELECT * INTO v_coupon
  FROM public.coupons
  WHERE upper(btrim(code)) = upper(btrim(code_input));

  IF NOT FOUND THEN
    RETURN jsonb_build_object('valid', false, 'reason', 'رمز الخصم غير موجود');
  END IF;

  IF NOT v_coupon.is_active THEN
    RETURN jsonb_build_object('valid', false, 'reason', 'هذا الكوبون غير مفعل حالياً');
  END IF;

  IF v_coupon.starts_at IS NOT NULL AND NOW() < v_coupon.starts_at THEN
    RETURN jsonb_build_object('valid', false, 'reason', 'لم يبدأ وقت صلاحية الكوبون بعد');
  END IF;

  IF v_coupon.expires_at IS NOT NULL AND NOW() > v_coupon.expires_at THEN
    RETURN jsonb_build_object('valid', false, 'reason', 'انتهت صلاحية هذا الكوبون');
  END IF;

  IF v_coupon.usage_limit IS NOT NULL AND v_coupon.used_count >= v_coupon.usage_limit THEN
    RETURN jsonb_build_object('valid', false, 'reason', 'تم استنفاد الحد الأقصى لاستخدام الكوبون');
  END IF;

  IF user_uuid IS NOT NULL AND v_coupon.per_user_limit IS NOT NULL THEN
    SELECT COUNT(*)::int INTO v_user_uses
    FROM public.coupon_usages
    WHERE coupon_id = v_coupon.id AND user_id = user_uuid;

    IF v_user_uses >= v_coupon.per_user_limit THEN
      RETURN jsonb_build_object('valid', false, 'reason', 'لقد وصلت للحد الأقصى لاستخدام هذا الكوبون');
    END IF;
  END IF;

  IF subtotal_input < COALESCE(v_coupon.min_order_amount, 0) THEN
    RETURN jsonb_build_object(
      'valid', false,
      'reason', format('الحد الأدنى للطلب هو %s ر.ي', v_coupon.min_order_amount)
    );
  END IF;

  IF v_coupon.discount_type = 'percentage' THEN
    v_discount := ROUND((subtotal_input * v_coupon.discount_value / 100.0)::numeric, 2);
    IF v_coupon.max_discount IS NOT NULL AND v_discount > v_coupon.max_discount THEN
      v_discount := v_coupon.max_discount;
    END IF;
  ELSE
    v_discount := v_coupon.discount_value;
  END IF;

  v_discount := LEAST(v_discount, subtotal_input);

  RETURN jsonb_build_object(
    'valid', true,
    'coupon_id', v_coupon.id,
    'code', v_coupon.code,
    'discount_type', v_coupon.discount_type,
    'discount_value', v_coupon.discount_value,
    'discount_amount', v_discount
  );
END;
$$;

-- ==================== 5. ATOMIC ORDER CREATION RPC ====================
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
  v_product public.products%ROWTYPE;
  v_variation public.product_variations%ROWTYPE;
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

  -- First pass: lock products/variations, validate stock, compute authoritative subtotal
  FOR v_item IN SELECT * FROM jsonb_array_elements(p_items)
  LOOP
    v_qty := COALESCE((v_item->>'quantity')::int, 1);
    IF v_qty <= 0 THEN
      RAISE EXCEPTION 'Invalid item quantity';
    END IF;

    IF v_item->>'product_id' IS NOT NULL AND btrim(v_item->>'product_id') <> '' THEN
      SELECT * INTO v_product
      FROM public.products
      WHERE id = (v_item->>'product_id')::uuid
      FOR UPDATE;

      IF NOT FOUND OR NOT v_product.is_active THEN
        RAISE EXCEPTION 'Product not found or inactive: %', v_item->>'product_id';
      END IF;

      IF v_item->>'variation_id' IS NOT NULL AND btrim(v_item->>'variation_id') <> '' THEN
        SELECT * INTO v_variation
        FROM public.product_variations
        WHERE id = (v_item->>'variation_id')::uuid AND product_id = v_product.id
        FOR UPDATE;

        IF NOT FOUND OR NOT v_variation.is_active THEN
          RAISE EXCEPTION 'Product variation not found or inactive';
        END IF;

        IF v_variation.stock < v_qty THEN
          RAISE EXCEPTION 'Insufficient stock for variation %', v_variation.id;
        END IF;

        v_unit_price := COALESCE(v_variation.sale_price, v_variation.price);
      ELSE
        IF v_product.stock < v_qty THEN
          RAISE EXCEPTION 'Insufficient stock for product %', v_product.name;
        END IF;

        v_unit_price := COALESCE(v_product.sale_price, v_product.price);
      END IF;
    ELSE
      -- Custom manual item (admin_manual / whatsapp order without catalog product_id)
      IF NOT public.is_staff() THEN
        RAISE EXCEPTION 'product_id is required for customer orders';
      END IF;
      v_unit_price := COALESCE((v_item->>'price')::numeric, 0);
    END IF;

    v_subtotal := v_subtotal + (v_unit_price * v_qty);
  END LOOP;

  -- Coupon validation
  IF p_coupon_code IS NOT NULL AND btrim(p_coupon_code) <> '' THEN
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

  -- Insert order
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

  -- Second pass: insert order_items and deduct inventory with ledger entries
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

        -- Sync parent product stock summary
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

  -- Record coupon usage
  IF v_coupon_id IS NOT NULL AND p_user_id IS NOT NULL THEN
    INSERT INTO public.coupon_usages (coupon_id, user_id, order_id, discount_applied)
    VALUES (v_coupon_id, p_user_id, v_order_id, v_discount);

    UPDATE public.coupons SET used_count = used_count + 1, updated_at = NOW() WHERE id = v_coupon_id;
  END IF;

  -- Initial order status history
  INSERT INTO public.order_status_history (order_id, from_status, to_status, note, changed_by)
  VALUES (v_order_id, NULL, 'pending', 'تم إنشاء الطلب', v_actor);

  -- Notify customer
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

-- ==================== 6. ORDER STATE MACHINE RPC ====================
CREATE OR REPLACE FUNCTION public.update_order_status(
  order_uuid UUID,
  new_status TEXT,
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
  v_allowed BOOLEAN := false;
  v_oi RECORD;
  v_new_stock INTEGER;
  v_restore_reason TEXT;
  v_status_ar TEXT;
BEGIN
  SELECT * INTO v_order FROM public.orders WHERE id = order_uuid FOR UPDATE;
  IF NOT FOUND THEN
    RETURN jsonb_build_object('ok', false, 'message', 'الطلب غير موجود');
  END IF;

  IF v_order.status = new_status THEN
    RETURN jsonb_build_object('ok', true, 'order_id', order_uuid, 'status', new_status, 'message', 'الحالة مطابقة للحالية');
  END IF;

  -- Customer self-cancellation rule
  IF NOT public.is_staff() THEN
    IF v_actor IS DISTINCT FROM v_order.user_id THEN
      RAISE EXCEPTION 'Unauthorized';
    END IF;
    IF NOT (new_status = 'cancelled' AND v_order.status IN ('pending', 'confirmed')) THEN
      RAISE EXCEPTION 'لا يمكن تعديل حالة هذا الطلب';
    END IF;
    v_allowed := true;
  ELSE
    -- Staff State Machine transitions (SRS FR-ORD-03)
    v_allowed := CASE
      WHEN v_order.status = 'pending' AND new_status IN ('confirmed', 'cancelled') THEN true
      WHEN v_order.status = 'confirmed' AND new_status IN ('processing', 'cancelled') THEN true
      WHEN v_order.status = 'processing' AND new_status IN ('shipped', 'cancelled') THEN true
      WHEN v_order.status = 'shipped' AND new_status IN ('delivered', 'refunded') THEN true
      WHEN v_order.status = 'delivered' AND new_status IN ('refunded') THEN true
      ELSE false
    END;
  END IF;

  IF NOT v_allowed THEN
    RAISE EXCEPTION 'انتقال الحالة غير مسموح من % إلى %', v_order.status, new_status;
  END IF;

  UPDATE public.orders
  SET status = new_status, updated_at = NOW()
  WHERE id = order_uuid;

  INSERT INTO public.order_status_history (order_id, from_status, to_status, note, changed_by)
  VALUES (order_uuid, v_order.status, new_status, note_text, v_actor);

  -- 1. Deduct inventory when order transitions to 'processing' (قيد التجهيز)
  IF new_status = 'processing' THEN
    IF NOT EXISTS (
      SELECT 1 FROM public.inventory_movements
      WHERE order_id = order_uuid AND change_qty < 0
    ) THEN
      FOR v_oi IN SELECT * FROM public.order_items WHERE order_id = order_uuid
      LOOP
        IF v_oi.variation_id IS NOT NULL THEN
          UPDATE public.product_variations
          SET stock = GREATEST(stock - v_oi.quantity, 0), updated_at = NOW()
          WHERE id = v_oi.variation_id
          RETURNING stock INTO v_new_stock;

          IF v_oi.product_id IS NOT NULL THEN
            UPDATE public.products
            SET stock = (SELECT COALESCE(SUM(stock), 0) FROM public.product_variations WHERE product_id = v_oi.product_id AND is_active = true),
                updated_at = NOW()
            WHERE id = v_oi.product_id;

            INSERT INTO public.inventory_movements (
              product_id, variation_id, order_id, change_qty, balance_after, reason, notes, created_by
            ) VALUES (
              v_oi.product_id, v_oi.variation_id, order_uuid, -v_oi.quantity, COALESCE(v_new_stock, 0),
              'order_placed', COALESCE(note_text, 'خصم المخزون عند بدء تجهيز الطلب ' || COALESCE(v_order.order_number, '')), v_actor
            );
          END IF;
        ELSIF v_oi.product_id IS NOT NULL THEN
          UPDATE public.products
          SET stock = GREATEST(stock - v_oi.quantity, 0), updated_at = NOW()
          WHERE id = v_oi.product_id
          RETURNING stock INTO v_new_stock;

          INSERT INTO public.inventory_movements (
            product_id, variation_id, order_id, change_qty, balance_after, reason, notes, created_by
          ) VALUES (
            v_oi.product_id, NULL, order_uuid, -v_oi.quantity, COALESCE(v_new_stock, 0),
            'order_placed', COALESCE(note_text, 'خصم المخزون عند بدء تجهيز الطلب ' || COALESCE(v_order.order_number, '')), v_actor
          );
        END IF;
      END LOOP;
    END IF;
  END IF;

  -- 2. Restore stock if moving from active state into cancelled or refunded (only if previously deducted)
  IF new_status IN ('cancelled', 'refunded') AND v_order.status NOT IN ('cancelled', 'refunded') THEN
    IF EXISTS (
      SELECT 1 FROM public.inventory_movements
      WHERE order_id = order_uuid AND change_qty < 0
    ) AND NOT EXISTS (
      SELECT 1 FROM public.inventory_movements
      WHERE order_id = order_uuid AND reason IN ('order_cancelled', 'order_refunded')
    ) THEN
      v_restore_reason := CASE WHEN new_status = 'cancelled' THEN 'order_cancelled' ELSE 'order_refunded' END;

      FOR v_oi IN SELECT * FROM public.order_items WHERE order_id = order_uuid
      LOOP
        IF v_oi.variation_id IS NOT NULL THEN
          UPDATE public.product_variations
          SET stock = stock + v_oi.quantity, updated_at = NOW()
          WHERE id = v_oi.variation_id
          RETURNING stock INTO v_new_stock;

          IF v_oi.product_id IS NOT NULL THEN
            UPDATE public.products
            SET stock = (SELECT COALESCE(SUM(stock), 0) FROM public.product_variations WHERE product_id = v_oi.product_id AND is_active = true),
                updated_at = NOW()
            WHERE id = v_oi.product_id;

            INSERT INTO public.inventory_movements (
              product_id, variation_id, order_id, change_qty, balance_after, reason, notes, created_by
            ) VALUES (
              v_oi.product_id, v_oi.variation_id, order_uuid, v_oi.quantity, COALESCE(v_new_stock, 0),
              v_restore_reason, COALESCE(note_text, 'استرجاع مخزون الطلب ' || COALESCE(v_order.order_number, '')), v_actor
            );
          END IF;
        ELSIF v_oi.product_id IS NOT NULL THEN
          UPDATE public.products
          SET stock = stock + v_oi.quantity, updated_at = NOW()
          WHERE id = v_oi.product_id
          RETURNING stock INTO v_new_stock;

          INSERT INTO public.inventory_movements (
            product_id, variation_id, order_id, change_qty, balance_after, reason, notes, created_by
          ) VALUES (
            v_oi.product_id, NULL, order_uuid, v_oi.quantity, COALESCE(v_new_stock, 0),
            v_restore_reason, COALESCE(note_text, 'استرجاع مخزون الطلب ' || COALESCE(v_order.order_number, '')), v_actor
          );
        END IF;
      END LOOP;
    END IF;
  END IF;

  v_status_ar := CASE new_status
    WHEN 'confirmed' THEN 'تم تأكيد الطلب'
    WHEN 'processing' THEN 'قيد التجهيز'
    WHEN 'shipped' THEN 'خرج للتوصيل'
    WHEN 'delivered' THEN 'تم التسليم'
    WHEN 'cancelled' THEN 'تم إلغاء الطلب'
    WHEN 'refunded' THEN 'تم استرجاع الطلب'
    ELSE new_status
  END;

  IF v_order.user_id IS NOT NULL THEN
    INSERT INTO public.notifications (user_id, title, body, type, data)
    VALUES (
      v_order.user_id,
      'تحديث حالة الطلب ' || COALESCE(v_order.order_number, ''),
      v_status_ar || COALESCE(' — ' || NULLIF(btrim(note_text), ''), ''),
      'order',
      jsonb_build_object(
        'order_id', order_uuid,
        'order_number', v_order.order_number,
        'status', new_status,
        'note', NULLIF(btrim(note_text), '')
      )
    );
  END IF;

  IF public.is_staff() THEN
    INSERT INTO public.admin_audit_logs (actor_id, action, entity_type, entity_id, old_data, new_data)
    VALUES (
      v_actor, 'order.status_updated', 'order', order_uuid::text,
      jsonb_build_object('status', v_order.status),
      jsonb_build_object('status', new_status, 'note', note_text)
    );
  END IF;

  RETURN jsonb_build_object(
    'ok', true,
    'order_id', order_uuid,
    'from_status', v_order.status,
    'status', new_status
  );
END;
$$;

-- Legacy alias updated cleanly
CREATE OR REPLACE FUNCTION public.transition_order_status(order_id uuid, next_status text)
RETURNS jsonb
LANGUAGE sql
SECURITY DEFINER
SET search_path = public, auth
AS $$
  SELECT public.update_order_status(order_id, next_status, NULL);
$$;

-- ==================== 7. PAYMENT VERIFICATION RPC ====================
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

-- ==================== 8. INVENTORY ADJUSTMENT RPC ====================
CREATE OR REPLACE FUNCTION public.adjust_inventory(
  p_product_id UUID,
  p_variation_id UUID,
  p_change_qty INTEGER,
  p_reason TEXT,
  p_notes TEXT DEFAULT NULL
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, auth
AS $$
DECLARE
  v_actor UUID := public.current_actor_id();
  v_current_stock INTEGER;
  v_new_stock INTEGER;
BEGIN
  IF NOT public.has_role(ARRAY['super_admin', 'store_manager', 'warehouse_staff']) THEN
    RAISE EXCEPTION 'Unauthorized: role cannot adjust inventory';
  END IF;

  IF p_reason NOT IN ('restock', 'adjustment', 'damage', 'return', 'initial', 'order_placed', 'order_cancelled', 'order_refunded') THEN
    RAISE EXCEPTION 'Invalid inventory reason: %', p_reason;
  END IF;

  IF p_variation_id IS NOT NULL THEN
    SELECT stock INTO v_current_stock FROM public.product_variations WHERE id = p_variation_id FOR UPDATE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'Variation not found';
    END IF;

    v_new_stock := v_current_stock + p_change_qty;
    IF v_new_stock < 0 THEN
      RAISE EXCEPTION 'الرصيد الناتج لا يمكن أن يكون سالباً (% -> %)', v_current_stock, v_new_stock;
    END IF;

    UPDATE public.product_variations SET stock = v_new_stock, updated_at = NOW() WHERE id = p_variation_id;
    UPDATE public.products
    SET stock = (SELECT COALESCE(SUM(stock), 0) FROM public.product_variations WHERE product_id = p_product_id AND is_active = true),
        updated_at = NOW()
    WHERE id = p_product_id;
  ELSE
    SELECT stock INTO v_current_stock FROM public.products WHERE id = p_product_id FOR UPDATE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'Product not found';
    END IF;

    v_new_stock := v_current_stock + p_change_qty;
    IF v_new_stock < 0 THEN
      RAISE EXCEPTION 'الرصيد الناتج لا يمكن أن يكون سالباً (% -> %)', v_current_stock, v_new_stock;
    END IF;

    UPDATE public.products SET stock = v_new_stock, updated_at = NOW() WHERE id = p_product_id;
  END IF;

  INSERT INTO public.inventory_movements (
    product_id, variation_id, change_qty, balance_after, reason, notes, created_by
  ) VALUES (
    p_product_id, p_variation_id, p_change_qty, v_new_stock, p_reason, p_notes, v_actor
  );

  INSERT INTO public.admin_audit_logs (actor_id, action, entity_type, entity_id, old_data, new_data)
  VALUES (
    v_actor, 'inventory.adjusted',
    CASE WHEN p_variation_id IS NOT NULL THEN 'product_variation' ELSE 'product' END,
    COALESCE(p_variation_id, p_product_id)::text,
    jsonb_build_object('stock', v_current_stock),
    jsonb_build_object('stock', v_new_stock, 'change_qty', p_change_qty, 'reason', p_reason, 'notes', p_notes)
  );

  RETURN jsonb_build_object('ok', true, 'previous_stock', v_current_stock, 'balance_after', v_new_stock);
END;
$$;

-- ==================== 9. CHAT CONVERSATION SYNC TRIGGER ====================
CREATE OR REPLACE FUNCTION public.sync_chat_conversation()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_sender_role TEXT;
  v_conv_id UUID := NEW.conversation_id;
  v_customer_id UUID;
  v_admin_id UUID;
BEGIN
  SELECT role INTO v_sender_role FROM public.profiles WHERE id = NEW.sender_id;

  IF v_sender_role IS NULL OR v_sender_role = 'customer' THEN
    v_customer_id := NEW.sender_id;
    v_admin_id := NULL;
  ELSE
    v_customer_id := NEW.receiver_id;
    v_admin_id := NEW.sender_id;
  END IF;

  IF v_conv_id IS NULL THEN
    SELECT id INTO v_conv_id
    FROM public.support_conversations
    WHERE customer_id = v_customer_id AND status IN ('open', 'pending')
    ORDER BY last_message_at DESC
    LIMIT 1;

    IF v_conv_id IS NULL THEN
      INSERT INTO public.support_conversations (
        customer_id, assigned_admin_id, status, last_message_preview,
        unread_admin_count, unread_customer_count, last_message_at
      ) VALUES (
        v_customer_id, v_admin_id, 'open', LEFT(NEW.content, 120),
        CASE WHEN v_sender_role = 'customer' OR v_sender_role IS NULL THEN 1 ELSE 0 END,
        CASE WHEN v_sender_role IS NOT NULL AND v_sender_role <> 'customer' THEN 1 ELSE 0 END,
        NEW.created_at
      )
      RETURNING id INTO v_conv_id;
    ELSE
      UPDATE public.support_conversations
      SET
        last_message_preview = LEFT(NEW.content, 120),
        last_message_at = NEW.created_at,
        assigned_admin_id = COALESCE(assigned_admin_id, v_admin_id),
        unread_admin_count = unread_admin_count + CASE WHEN v_sender_role = 'customer' OR v_sender_role IS NULL THEN 1 ELSE 0 END,
        unread_customer_count = unread_customer_count + CASE WHEN v_sender_role IS NOT NULL AND v_sender_role <> 'customer' THEN 1 ELSE 0 END,
        updated_at = NOW()
      WHERE id = v_conv_id;
    END IF;

    UPDATE public.chat_messages SET conversation_id = v_conv_id WHERE id = NEW.id;
  ELSE
    UPDATE public.support_conversations
    SET
      last_message_preview = LEFT(NEW.content, 120),
      last_message_at = NEW.created_at,
      assigned_admin_id = COALESCE(assigned_admin_id, v_admin_id),
      unread_admin_count = unread_admin_count + CASE WHEN v_sender_role = 'customer' OR v_sender_role IS NULL THEN 1 ELSE 0 END,
      unread_customer_count = unread_customer_count + CASE WHEN v_sender_role IS NOT NULL AND v_sender_role <> 'customer' THEN 1 ELSE 0 END,
      updated_at = NOW()
    WHERE id = v_conv_id;
  END IF;

  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_sync_chat_conversation ON public.chat_messages;
CREATE TRIGGER trg_sync_chat_conversation
  AFTER INSERT ON public.chat_messages
  FOR EACH ROW EXECUTE FUNCTION public.sync_chat_conversation();

-- ==================== 10. DASHBOARD ANALYTICS & KPIs RPC ====================
CREATE OR REPLACE FUNCTION public.get_dashboard_metrics(
  from_date TIMESTAMPTZ DEFAULT NULL,
  to_date TIMESTAMPTZ DEFAULT NULL
)
RETURNS JSONB
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = public, auth
AS $$
DECLARE
  v_from TIMESTAMPTZ := COALESCE(from_date, NOW() - INTERVAL '30 days');
  v_to TIMESTAMPTZ := COALESCE(to_date, NOW());
  v_revenue NUMERIC(14,2) := 0;
  v_est_profit NUMERIC(14,2) := 0;
  v_orders_count INTEGER := 0;
  v_pending_orders INTEGER := 0;
  v_awaiting_verification INTEGER := 0;
  v_new_customers INTEGER := 0;
  v_aov NUMERIC(14,2) := 0;
  v_low_stock_count INTEGER := 0;
  v_unread_chats INTEGER := 0;
BEGIN
  IF NOT public.is_staff() THEN
    RAISE EXCEPTION 'Unauthorized';
  END IF;

  SELECT
    COALESCE(SUM(total) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0),
    COUNT(*)::int,
    COUNT(*) FILTER (WHERE status = 'pending')::int,
    COUNT(*) FILTER (WHERE payment_status = 'awaiting_verification')::int
  INTO v_revenue, v_orders_count, v_pending_orders, v_awaiting_verification
  FROM public.orders
  WHERE created_at >= v_from AND created_at <= v_to;

  SELECT COALESCE(SUM((oi.price - COALESCE(p.cost_price, 0)) * oi.quantity), 0)
  INTO v_est_profit
  FROM public.order_items oi
  JOIN public.orders o ON o.id = oi.order_id
  LEFT JOIN public.products p ON p.id = oi.product_id
  WHERE o.created_at >= v_from AND o.created_at <= v_to
    AND o.status NOT IN ('cancelled', 'refunded');

  SELECT COUNT(*)::int INTO v_new_customers
  FROM public.profiles
  WHERE role = 'customer' AND created_at >= v_from AND created_at <= v_to;

  SELECT COUNT(*)::int INTO v_low_stock_count
  FROM public.products
  WHERE is_active = true AND stock <= low_stock_threshold;

  SELECT COALESCE(SUM(unread_admin_count), 0)::int INTO v_unread_chats
  FROM public.support_conversations
  WHERE status IN ('open', 'pending');

  v_aov := CASE WHEN v_orders_count > 0 THEN ROUND((v_revenue / v_orders_count)::numeric, 2) ELSE 0 END;

  RETURN jsonb_build_object(
    'ok', true,
    'period', jsonb_build_object('from', v_from, 'to', v_to),
    'kpis', jsonb_build_object(
      'total_revenue', v_revenue,
      'estimated_profit', v_est_profit,
      'total_orders', v_orders_count,
      'pending_orders', v_pending_orders,
      'awaiting_verification', v_awaiting_verification,
      'new_customers', v_new_customers,
      'aov', v_aov,
      'low_stock_count', v_low_stock_count,
      'unread_chats', v_unread_chats
    )
  );
END;
$$;

-- Hardened get_admin_kpis wrapper
CREATE OR REPLACE FUNCTION public.get_admin_kpis()
RETURNS JSONB
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public, auth
AS $$
  SELECT public.get_dashboard_metrics(NOW() - INTERVAL '365 days', NOW());
$$;

COMMIT;
