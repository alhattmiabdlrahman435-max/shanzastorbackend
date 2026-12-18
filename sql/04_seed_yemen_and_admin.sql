-- ============================================================================
-- SHANZA (TStore) - 04_seed_yemen_and_admin.sql
-- Promotes admin@tstore.com -> super_admin, seeds all 21 Yemeni governorates,
-- payment accounts, bilingual catalog metadata, store settings, and safe demo data.
-- Idempotent: safe to re-run without duplicating rows.
-- ============================================================================

BEGIN;

-- ==================== 1. SUPER ADMIN & DEMO STAFF ACCOUNTS ====================
-- Standalone PostgreSQL only: seed auth.users when Supabase instance_id column is absent.
-- On Supabase hosted projects, auth.users is managed by Supabase Auth; only role metadata is updated.
DO $$
DECLARE
  v_is_supabase BOOLEAN;
BEGIN
  SELECT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'auth' AND table_name = 'users' AND column_name = 'instance_id'
  ) INTO v_is_supabase;

  IF NOT v_is_supabase THEN
    INSERT INTO auth.users (id, email, encrypted_password, raw_app_meta_data, raw_user_meta_data)
    VALUES
      ('c38c5421-6f93-4308-a563-a87c748ebb4d', 'admin@tstore.com', crypt('Admin@123456', gen_salt('bf')), '{"role":"super_admin","provider":"email","providers":["email"]}'::jsonb, '{"full_name":"مدير النظام العام - SHANZA","phone":"+967770000000"}'::jsonb),
      ('d1000000-0000-0000-0000-000000000001', 'manager@shanza.ye', crypt('Staff@123456', gen_salt('bf')), '{"role":"store_manager","provider":"email","providers":["email"]}'::jsonb, '{"full_name":"سالم باوزير (مدير المتجر)","phone":"+967771111111"}'::jsonb),
      ('d1000000-0000-0000-0000-000000000002', 'orders@shanza.ye', crypt('Staff@123456', gen_salt('bf')), '{"role":"order_operator","provider":"email","providers":["email"]}'::jsonb, '{"full_name":"عمار الشرعبي (منسق الطلبات)","phone":"+967772222222"}'::jsonb),
      ('d1000000-0000-0000-0000-000000000003', 'warehouse@shanza.ye', crypt('Staff@123456', gen_salt('bf')), '{"role":"warehouse_staff","provider":"email","providers":["email"]}'::jsonb, '{"full_name":"وليد المقطري (أمين المستودع)","phone":"+967773333333"}'::jsonb),
      ('d1000000-0000-0000-0000-000000000004', 'support@shanza.ye', crypt('Staff@123456', gen_salt('bf')), '{"role":"support_agent","provider":"email","providers":["email"]}'::jsonb, '{"full_name":"أروى الحميري (خدمة العملاء)","phone":"+967774444444"}'::jsonb),
      ('f6ee6bea-d142-4265-9aab-f3092ef2d3c1', 'ahmed.ali@example.com', crypt('Customer@123', gen_salt('bf')), '{"provider":"email","providers":["email"]}'::jsonb, '{"full_name":"أحمد علي","phone":"+967770000001"}'::jsonb),
      ('f075adfc-729a-4b35-ab66-1811613d231a', 'sarah.m@example.com', crypt('Customer@123', gen_salt('bf')), '{"provider":"email","providers":["email"]}'::jsonb, '{"full_name":"سارة محمد","phone":"+967770000002"}'::jsonb)
    ON CONFLICT (email) DO UPDATE SET
      raw_app_meta_data = COALESCE(auth.users.raw_app_meta_data, '{}'::jsonb) || EXCLUDED.raw_app_meta_data;
  ELSE
    UPDATE auth.users
    SET raw_app_meta_data = COALESCE(raw_app_meta_data, '{}'::jsonb) || '{"role":"super_admin"}'::jsonb
    WHERE email = 'admin@tstore.com';
  END IF;
END $$;

INSERT INTO public.profiles (id, email, full_name, phone, role, is_blocked)
SELECT
  u.id,
  u.email,
  COALESCE(u.raw_user_meta_data->>'full_name', 'مدير المتجر'),
  COALESCE(u.raw_user_meta_data->>'phone', '+967770000000'),
  'super_admin',
  false
FROM auth.users u
WHERE u.email = 'admin@tstore.com'
ON CONFLICT (id) DO UPDATE SET
  role = 'super_admin',
  is_blocked = false,
  updated_at = NOW();

INSERT INTO public.profiles (id, email, full_name, phone, role, is_blocked)
SELECT
  u.id,
  u.email,
  u.raw_user_meta_data->>'full_name',
  u.raw_user_meta_data->>'phone',
  COALESCE(u.raw_app_meta_data->>'role', 'customer'),
  false
FROM auth.users u
WHERE u.email IN (
  'manager@shanza.ye',
  'orders@shanza.ye',
  'warehouse@shanza.ye',
  'support@shanza.ye',
  'ahmed.ali@example.com',
  'sarah.m@example.com'
)
ON CONFLICT (id) DO UPDATE SET
  role = CASE
    WHEN public.profiles.role = 'customer' AND EXCLUDED.role <> 'customer' THEN EXCLUDED.role
    ELSE public.profiles.role
  END;

-- ==================== 2. BILINGUAL CATEGORIES, BRANDS & PRODUCT METADATA ====================
UPDATE public.categories SET name_en = COALESCE(name_en, name),
  name_ar = COALESCE(name_ar, CASE lower(trim(name))
    WHEN 'electronics' THEN 'إلكترونيات'
    WHEN 'clothes' THEN 'ملابس'
    WHEN 'clothing' THEN 'ملابس'
    WHEN 'shoes' THEN 'أحذية'
    WHEN 'furniture' THEN 'أثاث'
    WHEN 'accessories' THEN 'إكسسوارات'
    ELSE name
  END),
  slug = COALESCE(slug, lower(regexp_replace(trim(name), '[^a-zA-Z0-9]+', '-', 'g')))
WHERE name_ar IS NULL OR name_en IS NULL OR slug IS NULL;

UPDATE public.brands SET name_en = COALESCE(name_en, name),
  name_ar = COALESCE(name_ar, name),
  slug = COALESCE(slug, lower(regexp_replace(trim(name), '[^a-zA-Z0-9]+', '-', 'g')))
WHERE name_ar IS NULL OR name_en IS NULL OR slug IS NULL;

UPDATE public.products
SET
  name_en = COALESCE(name_en, name),
  name_ar = COALESCE(name_ar, name),
  description_en = COALESCE(description_en, description),
  description_ar = COALESCE(description_ar, description),
  sku = COALESCE(sku, 'SHZ-' || upper(right(replace(id::text, '-', ''), 8))),
  cost_price = CASE WHEN COALESCE(cost_price, 0) = 0 THEN ROUND((price * 0.68)::numeric, 2) ELSE cost_price END
WHERE sku IS NULL OR name_ar IS NULL OR cost_price = 0;

-- ==================== 3. YEMEN 21 GOVERNORATES SHIPPING ZONES ====================
INSERT INTO public.shipping_zones (governorate, district, shipping_fee, free_shipping_threshold, estimated_days_min, estimated_days_max, is_active)
VALUES
  ('صنعاء', NULL, 1000, 35000, 1, 2, true),
  ('عدن', NULL, 1500, 40000, 1, 3, true),
  ('تعز', NULL, 1800, 45000, 2, 4, true),
  ('إب', NULL, 1800, 45000, 2, 3, true),
  ('حضرموت', NULL, 2500, 60000, 3, 5, true),
  ('الحديدة', NULL, 2000, 50000, 2, 4, true),
  ('مأرب', NULL, 2200, 55000, 2, 4, true),
  ('ذمار', NULL, 1500, 40000, 1, 3, true),
  ('لحج', NULL, 1800, 45000, 2, 4, true),
  ('شبوة', NULL, 2500, 60000, 3, 5, true),
  ('صعدة', NULL, 2500, 60000, 3, 5, true),
  ('حجة', NULL, 2200, 55000, 2, 4, true),
  ('أبين', NULL, 2000, 50000, 2, 4, true),
  ('المهرة', NULL, 3500, 80000, 4, 7, true),
  ('سقطرى', NULL, 5000, 120000, 5, 10, true),
  ('عمران', NULL, 1500, 40000, 1, 3, true),
  ('الضالع', NULL, 2000, 50000, 2, 4, true),
  ('البيضاء', NULL, 2200, 55000, 2, 4, true),
  ('المحويت', NULL, 2000, 50000, 2, 4, true),
  ('ريمة', NULL, 2200, 55000, 2, 4, true),
  ('الجوف', NULL, 2500, 60000, 3, 5, true)
ON CONFLICT DO NOTHING;

-- ==================== 4. YEMENI PAYMENT ACCOUNTS ====================
INSERT INTO public.payment_accounts (method_code, name_ar, name_en, account_name, account_number, instructions_ar, instructions_en, requires_receipt, sort_order, is_active)
VALUES
  ('cash', 'الدفع عند الاستلام', 'Cash on Delivery', NULL, NULL, 'ادفع نقداً لمندوب التوصيل عند استلام الطلب.', 'Pay cash to the courier upon delivery.', false, 1, true),
  ('kuraimi', 'بنك الكريمي (كريمي جوال)', 'Kuraimi Bank (Kuraimi Jawal)', 'SHANZA Store', '12345678', 'حول عبر تطبيق كريمي جوال إلى حساب حاسب/مميز رقم 12345678 باسم SHANZA وأرفق إشعار التحويل.', 'Transfer via Kuraimi Jawal to account 12345678 (SHANZA) and attach the receipt.', true, 2, true),
  ('one_cash', 'محفظة ون كاش (OneCash)', 'OneCash Wallet', 'SHANZA Store', '733271647', 'أرسل المبلغ إلى محفظة ون كاش رقم 733271647 باسم SHANZA وأدخل رقم العملية.', 'Send amount to OneCash wallet 733271647 (SHANZA) and enter reference.', true, 3, true),
  ('mfloos', 'محفظة إم فلوس (mFloos)', 'mFloos Wallet', 'SHANZA Store', '733271647', 'حول عبر إم فلوس إلى الرقم 733271647 باسم SHANZA وأرفق الإيصال.', 'Transfer via mFloos to 733271647 (SHANZA) and upload receipt.', true, 4, true),
  ('floosak', 'محفظة فلوسك (Floosak)', 'Floosak Wallet', 'SHANZA Store', '733271647', 'أرسل المبلغ إلى محفظة فلوسك رقم 733271647 وأرفق رقم الحوالة.', 'Transfer via Floosak to 733271647 and submit reference.', true, 5, true),
  ('jaib', 'محفظة جيب (Jaib)', 'Jaib Wallet', 'SHANZA Store', '733271647', 'حوّل عبر محفظة جيب إلى حساب المتجر 733271647 وأرفق الإشعار.', 'Pay via Jaib wallet 733271647 and attach receipt.', true, 6, true),
  ('jawali', 'محفظة جوالي (Jawali)', 'Jawali Wallet', 'SHANZA Store', '733271647', 'ادفع عبر محفظة جوالي إلى الرقم 733271647 وأرفق رقم المرجع.', 'Pay via Jawali wallet 733271647 and attach reference.', true, 7, true),
  ('exchange_transfer', 'حوالة صرافة (النجم / الامتياز / الحزمي)', 'Money Transfer (Al-Najm / Al-Emtiaz)', 'إدارة متجر SHANZA', '733271647', 'أرسل الحوالة باسم: إدارة SHANZA - هاتف: 733271647 عبر النجم أو الامتياز أو الحزمي وأرفق رقم السند.', 'Send transfer to: SHANZA Management - Tel: 733271647 via Al-Najm/Al-Emtiaz and enter receipt ID.', true, 8, true)
ON CONFLICT (method_code) DO NOTHING;

-- ==================== 5. STORE SETTINGS ====================
INSERT INTO public.store_settings (key, value, description)
VALUES
  ('store_identity', '{"name_ar": "شانزا - SHANZA", "name_en": "SHANZA", "tagline": "SHOP EVERYTHING, ANYWHERE", "support_email": "support@shanza.ye"}'::jsonb, 'هوية المتجر الأساسية'),
  ('whatsapp_support', '{"phone": "967733271647", "enabled": true, "greeting_ar": "مرحباً SHANZA، أود الاستفسار عن طلب"}'::jsonb, 'رقم واتساب خدمة العملاء والطلب السريع'),
  ('currency', '{"code": "YER", "symbol_ar": "ر.ي", "symbol_en": "YER", "decimal_places": 0}'::jsonb, 'العملة الافتراضية للمتجر'),
  ('maintenance_mode', '{"enabled": false, "message_ar": "المتجر قيد الصيانة المجدولة وسنعود قريباً"}'::jsonb, 'وضع الصيانة لتطبيق العملاء'),
  ('policies', '{"return_days": 7, "terms_url": "https://shanzastorbackend.vercel.app/terms", "privacy_url": "https://shanzastorbackend.vercel.app/privacy"}'::jsonb, 'سياسات الاسترجاع والخصوصية'),
  ('checkout_payment_policy', '{"min_order_amount": 1000, "cod_max_enabled": true, "cod_max_amount": 5000}'::jsonb, 'ضوابط الحد الأدنى للطلب والحد الأعلى للدفع عند الاستلام (كاش)')
ON CONFLICT (key) DO NOTHING;

-- ==================== 6. SAFE SAMPLE FLASH SALE, REVIEWS, SUPPORT TICKET ====================
INSERT INTO public.flash_sales (id, title, description, starts_at, ends_at, is_active)
VALUES (
  'fa100000-0000-0000-0000-000000000001',
  'عروض الساعات الذهبية - صنعاء وعدن',
  'تخفيضات محدودة الوقت على الإلكترونيات والأزياء المختارة',
  NOW() - INTERVAL '2 hours',
  NOW() + INTERVAL '48 hours',
  true
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.flash_sale_items (flash_sale_id, product_id, flash_price, stock_limit, sold_count, sort_order)
SELECT 'fa100000-0000-0000-0000-000000000001', p.id, ROUND((p.price * 0.72)::numeric, 0), 20, 4, 1
FROM public.products p
WHERE p.id = 'a1000000-0000-0000-0000-000000000001'
ON CONFLICT (flash_sale_id, product_id) DO NOTHING;

INSERT INTO public.reviews (id, user_id, product_id, rating, title, comment, is_verified_purchase, is_approved, is_hidden)
SELECT
  'da100000-0000-0000-0000-000000000001',
  'f6ee6bea-d142-4265-9aab-f3092ef2d3c1',
  'a1000000-0000-0000-0000-000000000001',
  5,
  'جودة صوت ممتازة وتوصيل سريع لصنعاء',
  'المنتج أصلي والعزل ممتاز جداً، وصلني خلال أقل من 24 ساعة.',
  true, true, false
WHERE EXISTS (SELECT 1 FROM public.products WHERE id = 'a1000000-0000-0000-0000-000000000001')
ON CONFLICT DO NOTHING;

INSERT INTO public.support_conversations (id, customer_id, assigned_admin_id, status, priority, last_message_preview, unread_admin_count, unread_customer_count)
VALUES (
  '5a100000-0000-0000-0000-000000000001',
  'f6ee6bea-d142-4265-9aab-f3092ef2d3c1',
  'd1000000-0000-0000-0000-000000000004',
  'open',
  'high',
  'هل التوصيل متاح اليوم إلى شارع حدة؟',
  1,
  0
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.chat_messages (id, conversation_id, sender_id, receiver_id, content, message_type, is_read)
VALUES (
  'ca200000-0000-0000-0000-000000000001',
  '5a100000-0000-0000-0000-000000000001',
  'f6ee6bea-d142-4265-9aab-f3092ef2d3c1',
  'd1000000-0000-0000-0000-000000000004',
  'السلام عليكم، هل التوصيل متاح اليوم إلى شارع حدة؟',
  'text',
  false
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.in_app_messages (
  id, campaign_name, description, layout, bg_color, text_color, title, body,
  portrait_image_url, landscape_image_url, same_landscape_image,
  primary_button_text, primary_button_text_color, primary_button_action,
  secondary_button_text, secondary_button_text_color,
  target_audience, target_value, trigger_event, frequency_limit, status,
  impressions_count, clicks_count, created_by
)
VALUES
  (
    '1a100000-0000-0000-0000-000000000001',
    'حملة تحميل تطبيق SHANZA',
    'بطاقة ترحيبية لتحفيز زوار المتجر على تثبيت التطبيق والاستفادة من العروض',
    'card',
    '#FFFFFF',
    '#1E1915',
    'حمّل تطبيق SHANZA الآن',
    'استمتع بخصومات حصرية وتوصيل سريع لجميع المحافظات اليمنية',
    'https://i.imgur.com/ItHcq7o.jpeg',
    'https://i.imgur.com/ItHcq7o.jpeg',
    true,
    'حمّل التطبيق',
    '#654321',
    '/download-app',
    'لاحقاً',
    '#77716A',
    'all',
    NULL,
    'on_app_open',
    'once_per_device',
    'active',
    1240,
    318,
    'd1000000-0000-0000-0000-000000000001'
  ),
  (
    '1a100000-0000-0000-0000-000000000002',
    'شريط عروض نهاية الأسبوع - صنعاء',
    'شريط علوي تنبيهي لعروض الساعات الذهبية',
    'top_banner',
    '#241F1A',
    '#FFFFFF',
    'خصم 25% في الساعات الذهبية',
    'استخدم الكود SHANZA25 قبل انتهاء العرض',
    'https://i.imgur.com/yVeIeDa.jpeg',
    'https://i.imgur.com/yVeIeDa.jpeg',
    true,
    'تسوق الآن',
    '#D8B263',
    '/flash-sales',
    NULL,
    '#77716A',
    'governorate',
    'صنعاء',
    'on_home_view',
    'once_per_day',
    'active',
    680,
    145,
    'd1000000-0000-0000-0000-000000000001'
  )
ON CONFLICT (id) DO NOTHING;

COMMIT;
