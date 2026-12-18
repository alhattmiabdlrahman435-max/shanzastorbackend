-- ============================================================================
-- SHANZA (TStore) - 00_standalone_postgres_init.sql
-- Standalone PostgreSQL 15/16/17 Bootstrap (NO Supabase Cloud required)
-- Run this ONLY on a fresh standalone PostgreSQL database before 01..04.
-- Do NOT run on Supabase hosted projects (auth & base tables already exist).
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ==================== AUTH COMPATIBILITY SCHEMA ====================
CREATE SCHEMA IF NOT EXISTS auth;

CREATE TABLE IF NOT EXISTS auth.users (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  email TEXT UNIQUE,
  phone TEXT UNIQUE,
  encrypted_password TEXT,
  raw_app_meta_data JSONB NOT NULL DEFAULT '{"provider":"email","providers":["email"]}'::jsonb,
  raw_user_meta_data JSONB NOT NULL DEFAULT '{}'::jsonb,
  email_confirmed_at TIMESTAMPTZ DEFAULT NOW(),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE OR REPLACE FUNCTION auth.uid()
RETURNS UUID
LANGUAGE sql
STABLE
AS $$
  SELECT NULLIF(current_setting('app.current_user_id', true), '')::uuid;
$$;

CREATE OR REPLACE FUNCTION auth.role()
RETURNS TEXT
LANGUAGE sql
STABLE
AS $$
  SELECT COALESCE(NULLIF(current_setting('app.current_pg_role', true), ''), 'authenticated');
$$;

CREATE OR REPLACE FUNCTION auth.jwt()
RETURNS JSONB
LANGUAGE sql
STABLE
AS $$
  SELECT COALESCE(
    NULLIF(current_setting('request.jwt.claims', true), '')::jsonb,
    '{}'::jsonb
  );
$$;

-- ==================== CORE BASE TABLES ====================
CREATE TABLE IF NOT EXISTS public.profiles (
  id UUID REFERENCES auth.users(id) ON DELETE CASCADE PRIMARY KEY,
  email TEXT UNIQUE,
  full_name TEXT,
  phone TEXT UNIQUE,
  avatar_url TEXT,
  created_at TIMESTAMPTZ DEFAULT NOW(),
  updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.categories (
  id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT,
  image_url TEXT,
  parent_id UUID REFERENCES public.categories(id) ON DELETE SET NULL,
  sort_order INTEGER DEFAULT 0,
  is_active BOOLEAN DEFAULT true,
  created_at TIMESTAMPTZ DEFAULT NOW(),
  updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.brands (
  id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT,
  logo_url TEXT,
  is_featured BOOLEAN DEFAULT false,
  is_active BOOLEAN DEFAULT true,
  created_at TIMESTAMPTZ DEFAULT NOW(),
  updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.brand_categories (
  brand_id UUID NOT NULL REFERENCES public.brands(id) ON DELETE CASCADE,
  category_id UUID NOT NULL REFERENCES public.categories(id) ON DELETE CASCADE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (brand_id, category_id)
);

CREATE TABLE IF NOT EXISTS public.suppliers (
  id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
  name TEXT NOT NULL,
  phone TEXT NOT NULL,
  store_name TEXT NOT NULL,
  store_address TEXT NOT NULL,
  notes TEXT,
  is_active BOOLEAN NOT NULL DEFAULT true,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.delivery_drivers (
  id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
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

CREATE TABLE IF NOT EXISTS public.driver_settlements (
  id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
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

CREATE TABLE IF NOT EXISTS public.driver_cashbox_transactions (
  id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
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

CREATE TABLE IF NOT EXISTS public.products (
  id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT,
  price NUMERIC(12,2) NOT NULL,
  sale_price NUMERIC(12,2),
  category_id UUID REFERENCES public.categories(id) ON DELETE SET NULL,
  brand_id UUID REFERENCES public.brands(id) ON DELETE SET NULL,
  supplier_id UUID REFERENCES public.suppliers(id) ON DELETE SET NULL,
  stock INTEGER DEFAULT 0,
  thumbnail TEXT,
  images TEXT[],
  rating NUMERIC(3,2) DEFAULT 0,
  reviews_count INTEGER DEFAULT 0,
  is_featured BOOLEAN DEFAULT false,
  is_yemeni BOOLEAN DEFAULT false,
  is_active BOOLEAN DEFAULT true,
  attributes JSONB,
  created_at TIMESTAMPTZ DEFAULT NOW(),
  updated_at TIMESTAMPTZ DEFAULT NOW()
);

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

CREATE TABLE IF NOT EXISTS public.addresses (
  id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
  user_id UUID REFERENCES public.profiles(id) ON DELETE CASCADE,
  full_name TEXT NOT NULL,
  phone TEXT NOT NULL,
  address_line1 TEXT NOT NULL,
  address_line2 TEXT,
  city TEXT NOT NULL,
  state TEXT,
  postal_code TEXT,
  country TEXT NOT NULL DEFAULT 'اليمن',
  is_default BOOLEAN DEFAULT false,
  created_at TIMESTAMPTZ DEFAULT NOW(),
  updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.wishlist (
  id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
  user_id UUID REFERENCES public.profiles(id) ON DELETE CASCADE,
  product_id UUID REFERENCES public.products(id) ON DELETE CASCADE,
  created_at TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE(user_id, product_id)
);

CREATE TABLE IF NOT EXISTS public.cart_items (
  id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
  user_id UUID REFERENCES public.profiles(id) ON DELETE CASCADE,
  product_id UUID REFERENCES public.products(id) ON DELETE CASCADE,
  quantity INTEGER NOT NULL DEFAULT 1,
  selected_attributes JSONB,
  created_at TIMESTAMPTZ DEFAULT NOW(),
  updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.coupons (
  id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
  code TEXT UNIQUE NOT NULL,
  description TEXT,
  discount_type TEXT NOT NULL,
  discount_value NUMERIC(12,2) NOT NULL,
  min_order_amount NUMERIC(12,2) DEFAULT 0,
  max_discount NUMERIC(12,2),
  usage_limit INTEGER,
  used_count INTEGER DEFAULT 0,
  is_active BOOLEAN DEFAULT true,
  starts_at TIMESTAMPTZ,
  expires_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.orders (
  id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
  user_id UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
  address_id UUID REFERENCES public.addresses(id) ON DELETE SET NULL,
  status TEXT DEFAULT 'pending',
  subtotal NUMERIC(12,2) NOT NULL,
  shipping_cost NUMERIC(12,2) DEFAULT 0,
  discount NUMERIC(12,2) DEFAULT 0,
  total NUMERIC(12,2) NOT NULL,
  coupon_code TEXT,
  payment_method TEXT NOT NULL,
  payment_status TEXT DEFAULT 'pending',
  notes TEXT,
  shipping_address JSONB,
  created_at TIMESTAMPTZ DEFAULT NOW(),
  updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.order_items (
  id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
  order_id UUID REFERENCES public.orders(id) ON DELETE CASCADE,
  product_id UUID REFERENCES public.products(id) ON DELETE SET NULL,
  product_name TEXT NOT NULL,
  product_image TEXT,
  price NUMERIC(12,2) NOT NULL,
  quantity INTEGER NOT NULL,
  selected_attributes JSONB,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.reviews (
  id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
  user_id UUID REFERENCES public.profiles(id) ON DELETE CASCADE,
  product_id UUID REFERENCES public.products(id) ON DELETE CASCADE,
  rating INTEGER NOT NULL CHECK (rating >= 1 AND rating <= 5),
  title TEXT,
  comment TEXT,
  images TEXT[],
  is_verified_purchase BOOLEAN DEFAULT false,
  helpful_count INTEGER DEFAULT 0,
  created_at TIMESTAMPTZ DEFAULT NOW(),
  updated_at TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE(user_id, product_id)
);

CREATE TABLE IF NOT EXISTS public.banners (
  id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
  image_url TEXT NOT NULL,
  title TEXT,
  subtitle TEXT,
  action_url TEXT,
  action_type TEXT,
  sort_order INTEGER DEFAULT 0,
  is_active BOOLEAN DEFAULT true,
  start_date TIMESTAMPTZ,
  end_date TIMESTAMPTZ,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.chat_messages (
  id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
  sender_id UUID REFERENCES public.profiles(id) ON DELETE CASCADE,
  receiver_id UUID REFERENCES public.profiles(id) ON DELETE CASCADE,
  content TEXT NOT NULL,
  message_type TEXT DEFAULT 'text',
  is_read BOOLEAN DEFAULT false,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.notifications (
  id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
  user_id UUID REFERENCES public.profiles(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  type TEXT DEFAULT 'system',
  data JSONB,
  is_read BOOLEAN DEFAULT false,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

-- ==================== BASE TRIGGER FOR AUTO-PROFILE ====================
CREATE OR REPLACE FUNCTION public.handle_new_user()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
  INSERT INTO public.profiles (id, email, full_name, phone)
  VALUES (
    NEW.id,
    NULLIF(NEW.email, ''),
    NEW.raw_user_meta_data->>'full_name',
    COALESCE(NULLIF(NEW.raw_user_meta_data->>'phone', ''), NULLIF(NEW.phone, ''))
  )
  ON CONFLICT (id) DO UPDATE SET
    email = COALESCE(EXCLUDED.email, public.profiles.email),
    full_name = COALESCE(EXCLUDED.full_name, public.profiles.full_name),
    phone = COALESCE(EXCLUDED.phone, public.profiles.phone),
    updated_at = NOW();
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS on_auth_user_created ON auth.users;
CREATE TRIGGER on_auth_user_created
  AFTER INSERT ON auth.users
  FOR EACH ROW EXECUTE FUNCTION public.handle_new_user();

-- Seed base catalog items when standalone DB is brand new
INSERT INTO public.categories (id, name, description, image_url, sort_order, is_active) VALUES
  ('c1000000-0000-0000-0000-000000000001', 'Electronics', 'Smartphones, Laptops, Headphones, and Gadgets', 'https://i.imgur.com/ZANVnHE.jpeg', 1, true),
  ('c1000000-0000-0000-0000-000000000002', 'Clothes', 'T-Shirts, Hoodies, Jackets, and Fashion', 'https://i.imgur.com/QkIa5tT.jpeg', 2, true),
  ('c1000000-0000-0000-0000-000000000003', 'Shoes', 'Sneakers, Boots, Heels, and Sandals', 'https://i.imgur.com/qNOjJje.jpeg', 3, true),
  ('c1000000-0000-0000-0000-000000000004', 'Furniture', 'Sofas, Tables, Chairs, and Home Decor', 'https://i.imgur.com/Qphac99.jpeg', 4, true),
  ('c1000000-0000-0000-0000-000000000005', 'Accessories', 'Bags, Watches, Jewelry, and More', 'https://i.imgur.com/BG8J0Fj.jpg', 5, true)
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.brands (id, name, description, logo_url, is_featured, is_active) VALUES
  ('b1000000-0000-0000-0000-000000000001', 'TechPro', 'Premium Electronics & Gadgets', 'https://i.imgur.com/ItHcq7o.jpeg', true, true),
  ('b1000000-0000-0000-0000-000000000002', 'StyleWear', 'Modern Fashion & Apparel', 'https://i.imgur.com/QkIa5tT.jpeg', true, true),
  ('b1000000-0000-0000-0000-000000000003', 'StepUp', 'Quality Footwear for Every Occasion', 'https://i.imgur.com/qNOjJje.jpeg', true, true),
  ('b1000000-0000-0000-0000-000000000004', 'HomeElegance', 'Elegant Furniture & Home Decor', 'https://i.imgur.com/Qphac99.jpeg', false, true),
  ('b1000000-0000-0000-0000-000000000005', 'UrbanStyle', 'Urban Fashion Accessories', 'https://i.imgur.com/BG8J0Fj.jpg', false, true)
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.products (id, name, description, price, sale_price, category_id, brand_id, stock, thumbnail, images, rating, reviews_count, is_featured, is_active) VALUES
  ('a1000000-0000-0000-0000-000000000001', 'Sleek Wireless Headphones', 'Premium wireless headphones with noise cancellation and 30-hour battery life.', 45000, 36000, 'c1000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 50, 'https://i.imgur.com/yVeIeDa.jpeg', ARRAY['https://i.imgur.com/yVeIeDa.jpeg', 'https://i.imgur.com/jByJ4ih.jpeg'], 4.8, 124, true, true),
  ('a1000000-0000-0000-0000-000000000005', 'Modern Laptop for Professionals', 'High-performance laptop with 16GB RAM, 512GB SSD, and crisp display.', 380000, 340000, 'c1000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 25, 'https://i.imgur.com/ItHcq7o.jpeg', ARRAY['https://i.imgur.com/ItHcq7o.jpeg', 'https://i.imgur.com/55GM3XZ.jpeg'], 4.9, 67, true, true),
  ('a1000000-0000-0000-0000-000000000011', 'Classic Heather Gray Hoodie', 'Cozy hoodie with kangaroo pocket and adjustable drawstring hood.', 18500, 14500, 'c1000000-0000-0000-0000-000000000002', 'b1000000-0000-0000-0000-000000000002', 90, 'https://i.imgur.com/cHddUCu.jpeg', ARRAY['https://i.imgur.com/cHddUCu.jpeg', 'https://i.imgur.com/CFOjAgK.jpeg'], 4.7, 187, true, true),
  ('a1000000-0000-0000-0000-000000000015', 'Bold Orange & Blue Sneakers', 'Vibrant runners with cushioned sole and breathable mesh upper.', 24000, NULL, 'c1000000-0000-0000-0000-000000000003', 'b1000000-0000-0000-0000-000000000003', 80, 'https://i.imgur.com/hKcMNJs.jpeg', ARRAY['https://i.imgur.com/hKcMNJs.jpeg', 'https://i.imgur.com/NYToymX.jpeg'], 4.7, 203, true, true),
  ('a1000000-0000-0000-0000-000000000021', 'Ergonomic Office Chair', 'Modern ergonomic chair with lumbar support and adjustable height.', 78000, 65000, 'c1000000-0000-0000-0000-000000000004', 'b1000000-0000-0000-0000-000000000004', 8, 'https://i.imgur.com/3dU0m72.jpeg', ARRAY['https://i.imgur.com/3dU0m72.jpeg', 'https://i.imgur.com/zPU3EVa.jpeg'], 4.7, 89, true, true),
  ('a1000000-0000-0000-0000-000000000026', 'Olive Green Hardshell Carry-On Luggage', 'Sleek carry-on with durable hardshell design and smooth-rolling wheels.', 49000, 39000, 'c1000000-0000-0000-0000-000000000005', 'b1000000-0000-0000-0000-000000000005', 40, 'https://i.imgur.com/jVfoZnP.jpg', ARRAY['https://i.imgur.com/jVfoZnP.jpg', 'https://i.imgur.com/Tnl15XK.jpg'], 4.6, 78, true, true)
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.banners (id, image_url, title, subtitle, action_url, action_type, sort_order, is_active, start_date, end_date) VALUES
  ('ba100000-0000-0000-0000-000000000001', 'https://i.imgur.com/ItHcq7o.jpeg', 'تشكيلة التقنية الجديدة', 'أحدث اللابتوبات والسماعات بأسعار منافسة', '/category/electronics', 'category', 1, true, NOW(), NOW() + INTERVAL '90 days'),
  ('ba100000-0000-0000-0000-000000000002', 'https://i.imgur.com/cHddUCu.jpeg', 'تشكيلة الشتاء', 'أجود الملابس والهوديز القطنية', '/category/clothes', 'category', 2, true, NOW(), NOW() + INTERVAL '90 days'),
  ('ba100000-0000-0000-0000-000000000005', 'https://i.imgur.com/yVeIeDa.jpeg', 'عروض الصوتيات', 'سماعات لاسلكية فاخرة بخصم حصري', '/product/a1000000-0000-0000-0000-000000000001', 'product', 3, true, NOW(), NOW() + INTERVAL '90 days')
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.coupons (id, code, description, discount_type, discount_value, min_order_amount, max_discount, usage_limit, used_count, is_active, starts_at, expires_at) VALUES
  ('ca100000-0000-0000-0000-000000000001', 'WELCOME10', 'خصم ترحيبي 10% للطلبات الأولى', 'percentage', 10, 10000, 15000, 1000, 0, true, NOW(), NOW() + INTERVAL '180 days'),
  ('ca100000-0000-0000-0000-000000000002', 'SAVE5000', 'خصم 5000 ر.ي للطلبات فوق 40000 ر.ي', 'fixed', 5000, 40000, NULL, 500, 0, true, NOW(), NOW() + INTERVAL '180 days'),
  ('ca100000-0000-0000-0000-000000000003', 'SHANZA25', 'خصم 25% في حملة العروض الخاطفة', 'percentage', 25, 0, 20000, 200, 0, true, NOW(), NOW() + INTERVAL '30 days')
ON CONFLICT (id) DO NOTHING;
