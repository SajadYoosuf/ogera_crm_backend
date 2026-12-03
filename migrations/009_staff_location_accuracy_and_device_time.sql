-- =============================================================================
-- 009_staff_location_accuracy_and_device_time.sql
-- Adds the GPS accuracy column to the live and history location tables.
--
-- Usage: replace <TENANT_SCHEMA> below with the tenant schema, e.g. ventino.
-- Run once per tenant that has the staff location tables. Idempotent.
-- Adds nullable columns only; no data is changed.
-- NOT run against any database. Test on a local copy first.
--
-- Run this BEFORE deploying the backend that writes accuracy_m, otherwise
-- every ping insert fails with "column accuracy_m does not exist".
-- =============================================================================

BEGIN;
SET search_path TO <TENANT_SCHEMA>;

ALTER TABLE staff_locations ADD COLUMN IF NOT EXISTS accuracy_m DOUBLE PRECISION;
ALTER TABLE staff_location_history ADD COLUMN IF NOT EXISTS accuracy_m DOUBLE PRECISION;

COMMIT;

-- Verify: expect accuracy_m in both tables
SELECT table_name, column_name
FROM information_schema.columns
WHERE table_schema = '<TENANT_SCHEMA>'
  AND column_name = 'accuracy_m'
ORDER BY table_name;
