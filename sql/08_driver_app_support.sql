-- ============================================================================
-- SHANZA (TStore) - 08_driver_app_support.sql
-- Adds dedicated 'driver' role support (isolated from STAFF_ROLES / admin dashboard)
-- and partial composite indexes for fast captain order listing queries.
-- Idempotent and safe to run multiple times on PostgreSQL / Supabase / Neon.
-- ============================================================================

BEGIN;

-- 1. Allow 'driver' role in public.profiles while keeping is_staff() strictly
--    restricted to dashboard staff roles only.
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

-- 2. Partial composite indexes for captain app order lists & live availability
CREATE INDEX IF NOT EXISTS idx_orders_driver_status_created
  ON public.orders(driver_id, status, created_at DESC)
  WHERE driver_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_delivery_drivers_active_availability
  ON public.delivery_drivers(availability_status, is_active)
  WHERE is_active = true;

COMMIT;
