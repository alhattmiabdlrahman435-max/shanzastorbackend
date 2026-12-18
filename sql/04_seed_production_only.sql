-- ============================================================================
-- SHANZA (TStore) - 04_seed_production_only.sql
-- Clean production reference seed ONLY (NO demo products, NO demo customers,
-- NO hardcoded weak passwords, NO fake reviews/tickets/metrics).
-- After running this script, create your real Super Admin via:
--   .venv/bin/python -m backend.create_super_admin
-- ============================================================================

BEGIN;

-- 1. Yemen 21 Governorates Shipping Zones (edit fees from Admin Dashboard)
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

-- 2. Cash on Delivery baseline payment account (configure bank/wallet accounts from Admin Dashboard)
INSERT INTO public.payment_accounts (method_code, name_ar, name_en, account_name, account_number, instructions_ar, instructions_en, requires_receipt, sort_order, is_active)
VALUES
  ('cash', 'الدفع عند الاستلام', 'Cash on Delivery', NULL, NULL, 'ادفع نقداً لمندوب التوصيل عند استلام الطلب.', 'Pay cash to the courier upon delivery.', false, 1, true)
ON CONFLICT (method_code) DO NOTHING;

-- 3. Default Production Store Settings
INSERT INTO public.store_settings (key, value, description)
VALUES
  ('store_identity', '{"name_ar": "شانزا - SHANZA", "name_en": "SHANZA", "tagline": "تسوق كل ما تحتاجه بسهولة", "support_email": "support@shanza.ye", "website": "https://shanza.ye", "address": "الجمهورية اليمنية"}'::jsonb, 'هوية المتجر الأساسية'),
  ('whatsapp_support', '{"phone": "967733271647", "enabled": true, "greeting_ar": "مرحباً SHANZA، أود الاستفسار عن طلب"}'::jsonb, 'رقم واتساب خدمة العملاء والطلب السريع'),
  ('currency', '{"code": "YER", "symbol_ar": "ر.ي", "symbol_en": "YER", "decimal_places": 0}'::jsonb, 'العملة الافتراضية للمتجر'),
  ('maintenance_mode', '{"enabled": false, "message_ar": "المتجر قيد الصيانة المجدولة وسنعود قريباً"}'::jsonb, 'وضع الصيانة لتطبيق العملاء'),
  ('policies', '{"return_days": 7, "terms_url": "https://shanzastorbackend.vercel.app/terms", "privacy_url": "https://shanzastorbackend.vercel.app/privacy"}'::jsonb, 'سياسات الاسترجاع والخصوصية'),
  ('checkout_payment_policy', '{"min_order_amount": 1000, "cod_max_enabled": true, "cod_max_amount": 5000}'::jsonb, 'ضوابط الحد الأدنى للطلب والحد الأعلى للدفع عند الاستلام (كاش)')
ON CONFLICT (key) DO NOTHING;

COMMIT;
