-- =============================================================================
-- migrate_tenant_profiles.sql
-- Adds public.tenant_profiles (the business category of each company).
--
-- Run ONCE on the live database, BEFORE using POST /platform/tenants.
-- Nothing else reads this table, so existing logins and pages are not affected
-- if it is not created yet. Only tenant creation needs it.
--
-- Safe to re-run (IF NOT EXISTS). Does not touch public.tenants or any tenant schema.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS public.tenant_profiles (
    tenant_id   INTEGER      PRIMARY KEY REFERENCES public.tenants(id) ON DELETE CASCADE,
    category    VARCHAR(60)  NOT NULL,
    created_at  TIMESTAMP    NOT NULL DEFAULT NOW()
);

COMMIT;

-- Verify
SELECT column_name, data_type
FROM information_schema.columns
WHERE table_schema = 'public' AND table_name = 'tenant_profiles'
ORDER BY ordinal_position;
