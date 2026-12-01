-- Seed the standard lead sources into one tenant schema.
--
-- Same 8 rows that services/tenant_provisioning.py (STANDARD_LEAD_SOURCES) inserts for a new company.
-- Safe to run more than once: rows whose name or slug already exists are skipped (ON CONFLICT DO NOTHING).
--
-- Usage: replace your_tenant_schema below with the tenant's schema_name (public.tenants.schema_name),
-- then run the script in psql. It only touches that one schema.
--
-- Run against a LOCAL or throwaway database first. The shared live database must not be changed without approval.

BEGIN;

SET LOCAL search_path TO your_tenant_schema;

INSERT INTO lead_sources (name, slug, is_active)
VALUES
    ('Walk-in',     'walk_in',     1),
    ('Referral',    'referral',    1),
    ('Meta Ads',    'meta_ads',    1),
    ('Website',     'website',     1),
    ('WhatsApp',    'whatsapp',    1),
    ('JustDial',    'justdial',    1),
    ('GMB',         'gmb',         1),
    ('Field Visit', 'field_visit', 1)
ON CONFLICT DO NOTHING;

-- Check the result: should list the 8 standard sources.
SELECT id, name, slug, is_active, created_at
FROM lead_sources
ORDER BY id;

COMMIT;
