-- ============================================================================
-- SHANZA (TStore) - 09_driver_block.sql
-- Adds driver-level ban/block columns so blocking works even before a captain
-- creates/links an app login account, with full audit reason & timestamp.
-- ============================================================================

BEGIN;

ALTER TABLE public.delivery_drivers
  ADD COLUMN IF NOT EXISTS is_blocked BOOLEAN NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS blocked_reason TEXT,
  ADD COLUMN IF NOT EXISTS blocked_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS blocked_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_delivery_drivers_not_blocked
  ON public.delivery_drivers(is_active, is_blocked)
  WHERE is_blocked = false;

COMMIT;
