-- Migration 004c — Contacts phone_key must hold the normalised last-10-digit value (DB-10)
-- ==============================================================================
-- contacts.phone_key is the key every duplicate check uses (see phone_utils.phone_key).
-- This script (1) reports rows whose phone_key is not the last 10 digits of phone, and
-- (2) rewrites only those rows. Rows already correct are not touched.
--
-- DO NOT RUN against live without a backup and explicit approval. Run step 1 first (read-only).
-- Run 004b only after this reports no duplicate keys.
--
-- Usage: find-and-replace  ventino  with the tenant schema name in the SET LOCAL line, then run.
-- Idempotent: a second run finds nothing to change.

-- ── Step 1: read-only report (run on its own first) ─────────────────────────
-- SELECT id, phone, phone_key
-- FROM ventino.contacts
-- WHERE phone_key IS DISTINCT FROM RIGHT(regexp_replace(COALESCE(phone, ''), '\D', '', 'g'), 10);

-- ── Step 2: backfill ─────────────────────────────────────────────────────────
BEGIN;
SET LOCAL search_path TO ventino;

UPDATE contacts
SET phone_key = RIGHT(regexp_replace(COALESCE(phone, ''), '\D', '', 'g'), 10)
WHERE phone_key IS DISTINCT FROM RIGHT(regexp_replace(COALESCE(phone, ''), '\D', '', 'g'), 10);

COMMIT;
