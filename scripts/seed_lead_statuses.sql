-- Seed the standard lead statuses into one tenant schema.
--
-- Same 9 rows that services/tenant_provisioning.py (STANDARD_LEAD_STATUSES) inserts for a new company.
-- "converted" is not a row: it is set only by the convert action.
-- Safe to run more than once: rows whose slug or name already exists are skipped (ON CONFLICT DO NOTHING).
--
-- Usage: replace your_tenant_schema below with the tenant's schema_name (public.tenants.schema_name),
-- then run the script in psql. It only touches that one schema.
--
-- Run against a LOCAL or throwaway database first. The shared live database must not be changed without approval.

BEGIN;

SET LOCAL search_path TO your_tenant_schema;

INSERT INTO lead_statuses (slug, name, sort_order, is_active)
VALUES
    ('new',                  'New',                 0, TRUE),
    ('attempt_to_contact',   'Attempt to Contact',  1, TRUE),
    ('contact_in_future',    'Contact in Future',   2, TRUE),
    ('contacted',            'Contacted',           3, TRUE),
    ('junk_lead',            'Junk Lead',           4, TRUE),
    ('not_contacted',        'Not Contacted',       5, TRUE),
    ('lost_lead',            'Lost Lead',           6, TRUE),
    ('pre_qualified',        'Pre-Qualified',       7, TRUE),
    ('not_qualified',        'Not Qualified',       8, TRUE)
ON CONFLICT DO NOTHING;

-- Check the result: should list the 9 standard statuses in dropdown order.
SELECT id, slug, name, sort_order, is_active, created_at
FROM lead_statuses
ORDER BY sort_order;

COMMIT;
