-- ============================================================================
-- SHANZA (TStore) - 05_mobile_api_support.sql
-- Adds standalone PostgreSQL support for Flutter Mobile REST API:
--   1. device_tokens (FCM push registration)
--   2. refresh_tokens (JWT refresh token rotation & revocation)
--   3. get_email_by_phone compatibility helper
-- Idempotent: safe to re-run.
-- ============================================================================

BEGIN;

-- ==================== 1. DEVICE TOKENS (FCM PUSH) ====================
CREATE TABLE IF NOT EXISTS public.device_tokens (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES public.profiles(id) ON DELETE CASCADE,
  token TEXT NOT NULL,
  platform TEXT NOT NULL DEFAULT 'android' CHECK (platform IN ('android', 'ios', 'web', 'macos', 'unknown')),
  device_name TEXT,
  is_active BOOLEAN NOT NULL DEFAULT true,
  last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE(user_id, token)
);

CREATE INDEX IF NOT EXISTS idx_device_tokens_user ON public.device_tokens(user_id) WHERE is_active = true;

DROP TRIGGER IF EXISTS update_device_tokens_updated_at ON public.device_tokens;
CREATE TRIGGER update_device_tokens_updated_at
  BEFORE UPDATE ON public.device_tokens
  FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();

-- ==================== 2. REFRESH TOKENS (MOBILE AUTH) ====================
CREATE TABLE IF NOT EXISTS public.refresh_tokens (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES public.profiles(id) ON DELETE CASCADE,
  token_hash TEXT NOT NULL UNIQUE,
  expires_at TIMESTAMPTZ NOT NULL,
  revoked_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_refresh_tokens_user ON public.refresh_tokens(user_id) WHERE revoked_at IS NULL;

-- ==================== 3. PHONE LOOKUP COMPATIBILITY ====================
CREATE OR REPLACE FUNCTION public.get_email_by_phone(phone_input TEXT)
RETURNS TEXT
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public
AS $$
  SELECT email
  FROM public.profiles
  WHERE phone = phone_input
     OR regexp_replace(COALESCE(phone, ''), '[^0-9]', '', 'g')
        = regexp_replace(COALESCE(phone_input, ''), '[^0-9]', '', 'g')
  LIMIT 1;
$$;

COMMIT;
