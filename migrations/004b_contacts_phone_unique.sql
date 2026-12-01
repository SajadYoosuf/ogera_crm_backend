-- Migration 004b — Unique live phone on contacts (sales module: customer resolution)
-- ==============================================================================
-- Adds a unique partial index on contacts.phone_key for LIVE contacts only
-- (deleted_at IS NULL). Two live contacts can never share the same last-10-digit phone.
--
-- DO NOT RUN until the duplicate check below returns ZERO rows on the target schema.
-- If it returns rows, the CREATE UNIQUE INDEX will fail and nothing is changed.
--
-- Step 1 — duplicate check (read-only, run first):
--   SELECT phone_key, COUNT(*) AS n
--   FROM ventino.contacts
--   WHERE deleted_at IS NULL AND phone_key IS NOT NULL AND phone_key <> ''
--   GROUP BY phone_key HAVING COUNT(*) > 1;
--
-- Step 2 — this script (local first; live only with explicit approval and a backup).
-- Works in any SQL client. Find-and-replace  ventino  with your tenant schema name
-- in the SET LOCAL line below, then run the whole script.
--
-- Idempotent: CREATE UNIQUE INDEX IF NOT EXISTS.

BEGIN;
SET LOCAL search_path TO ventino;

CREATE UNIQUE INDEX IF NOT EXISTS uq_contacts_phone_key_live
    ON contacts(phone_key)
    WHERE deleted_at IS NULL AND phone_key IS NOT NULL AND phone_key <> '';

COMMIT;
