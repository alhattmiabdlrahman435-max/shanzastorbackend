-- ============================================================================
-- SHANZA (TStore) - 10_driver_live_tracking.sql
-- Adds real-time GPS telemetry snapshot columns on delivery_drivers and a
-- breadcrumb trail table (driver_location_logs) for live fleet tracking,
-- route playback, stop detection, distance & speed analytics.
-- ============================================================================

BEGIN;

ALTER TABLE public.delivery_drivers
  ADD COLUMN IF NOT EXISTS last_speed_kmh NUMERIC(6,2),
  ADD COLUMN IF NOT EXISTS last_heading NUMERIC(6,2),
  ADD COLUMN IF NOT EXISTS last_accuracy_m NUMERIC(8,2),
  ADD COLUMN IF NOT EXISTS last_battery_pct SMALLINT,
  ADD COLUMN IF NOT EXISTS is_mock_location BOOLEAN NOT NULL DEFAULT false;

CREATE TABLE IF NOT EXISTS public.driver_location_logs (
  id BIGSERIAL PRIMARY KEY,
  driver_id UUID NOT NULL REFERENCES public.delivery_drivers(id) ON DELETE CASCADE,
  order_id UUID REFERENCES public.orders(id) ON DELETE SET NULL,
  latitude DOUBLE PRECISION NOT NULL,
  longitude DOUBLE PRECISION NOT NULL,
  speed_kmh NUMERIC(6,2),
  heading NUMERIC(6,2),
  accuracy_m NUMERIC(8,2),
  battery_pct SMALLINT,
  is_mock BOOLEAN NOT NULL DEFAULT false,
  availability_status TEXT,
  recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_driver_location_logs_driver_time
  ON public.driver_location_logs(driver_id, recorded_at DESC);

CREATE INDEX IF NOT EXISTS idx_delivery_drivers_last_location
  ON public.delivery_drivers(last_location_at DESC)
  WHERE last_lat IS NOT NULL AND last_lng IS NOT NULL;

ALTER TABLE public.driver_location_logs ENABLE ROW LEVEL SECURITY;

DO $$
BEGIN
  IF to_regprocedure('public.is_staff()') IS NOT NULL THEN
    DROP POLICY IF EXISTS "Staff read driver location logs" ON public.driver_location_logs;
    CREATE POLICY "Staff read driver location logs" ON public.driver_location_logs
      FOR SELECT USING (public.is_staff());
  END IF;
END $$;

COMMIT;
