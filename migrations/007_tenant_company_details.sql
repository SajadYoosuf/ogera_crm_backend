-- =============================================================================
-- 007_tenant_company_details.sql
-- Adds company profile fields to public.tenants:
--   address, pan, phone, email, signature_url
--
-- Run ONCE on the live database (safe to run on a copy first).
-- Uses IF NOT EXISTS / ADD COLUMN IF NOT EXISTS, so re-running is harmless.
-- Does not touch any tenant schema.
-- =============================================================================

BEGIN;

ALTER TABLE public.tenants
    ADD COLUMN IF NOT EXISTS address       TEXT,
    ADD COLUMN IF NOT EXISTS pan           VARCHAR(20),
    ADD COLUMN IF NOT EXISTS phone         VARCHAR(30),
    ADD COLUMN IF NOT EXISTS email         VARCHAR(120),
    ADD COLUMN IF NOT EXISTS signature_url VARCHAR(500);

COMMIT;

-- Verify
SELECT column_name, data_type
FROM information_schema.columns
WHERE table_schema = 'public' AND table_name = 'tenants'
ORDER BY ordinal_position;
