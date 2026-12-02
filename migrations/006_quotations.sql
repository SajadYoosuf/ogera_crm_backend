-- Migration 006 — Consumer quotations (quote_sequences, quotations, quotation_items)
-- ==================================================================================
-- Creates the quotation tables in ONE tenant schema. Spec: docs/quotations-consumer-spec.md.
--   quote_sequences   per-year counter used to allocate quote_no (QT-YYYY-NNNN) without gaps
--   quotations        one row per quote; status draft | sent | accepted | rejected | expired | deleted
--   quotation_items   product lines of a quote, with price snapshots
--
-- Additive only: no drops, no data changes, no changes to existing tables.
-- Idempotent: every statement is CREATE TABLE/INDEX IF NOT EXISTS, and the whole script runs
-- in one transaction.
--
-- Differences from the spec SQL (all deliberate):
--   - File number is 006, because 005 is already taken by 005_import_mysql_products_sales.py.
--   - status also allows 'deleted' (the spec's DELETE endpoint is a soft delete that sets
--     status = 'deleted', but its CHECK list left that value out).
--   - 'expired' is allowed by the CHECK but the app derives it at read time for MVP; the
--     database row stays 'sent'.
--
-- Requires: the tenant schema already has contacts, leads, employees, products and sales
-- (created by tenant provisioning and migrations 001, 003 and 004).
--
-- RUN ON A LOCAL DATABASE ONLY. Never run this against the live shared database from .env
-- without a backup, a review of the SQL, and explicit approval.
--
-- Usage: works in any SQL client (pgAdmin, DBeaver, psql). No psql-only commands.
--   1. Find-and-replace the word  ventino  with your tenant schema name in the
--      SET LOCAL line below (lowercase letters, digits, underscores only).
--   2. Run the whole script in one go. It is one transaction: if any statement
--      fails, everything is rolled back.

BEGIN;
SET LOCAL search_path TO ventino;

-- ─────────────────────────────────────────────────────────────────────────────
-- 1. quote_sequences  (one row per year; allocated with SELECT ... FOR UPDATE)
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS quote_sequences (
    id        BIGSERIAL PRIMARY KEY,
    year      INTEGER   NOT NULL,
    last_seq  INTEGER   NOT NULL DEFAULT 0,
    CONSTRAINT uq_quote_sequences_year UNIQUE (year),
    CONSTRAINT ck_quote_sequences_last_seq_nonneg CHECK (last_seq >= 0)
);

-- ─────────────────────────────────────────────────────────────────────────────
-- 2. quotations
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS quotations (
    id              BIGSERIAL     PRIMARY KEY,
    quote_no        VARCHAR(32)   NOT NULL UNIQUE,
    contact_id      BIGINT        NOT NULL REFERENCES contacts(id),
    lead_id         BIGINT        REFERENCES leads(id),
    created_by      BIGINT        NOT NULL REFERENCES employees(id),
    updated_by      BIGINT        REFERENCES employees(id),
    status          VARCHAR(16)   NOT NULL DEFAULT 'draft',
    valid_until     DATE,
    notes           TEXT,
    reject_reason   TEXT,
    subtotal        NUMERIC(12,2) NOT NULL DEFAULT 0,
    discount_total  NUMERIC(12,2) NOT NULL DEFAULT 0,
    total_amount    NUMERIC(12,2) NOT NULL DEFAULT 0,
    sent_at         TIMESTAMPTZ,
    accepted_at     TIMESTAMPTZ,
    rejected_at     TIMESTAMPTZ,
    created_at      TIMESTAMPTZ   NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ,
    sale_id         BIGINT        REFERENCES sales(id),
    CONSTRAINT ck_quotations_status
        CHECK (status IN ('draft', 'sent', 'accepted', 'rejected', 'expired', 'deleted')),
    CONSTRAINT ck_quotations_reject_reason
        CHECK (status <> 'rejected' OR (reject_reason IS NOT NULL AND length(trim(reject_reason)) > 0)),
    CONSTRAINT ck_quotations_subtotal_nonneg CHECK (subtotal >= 0),
    CONSTRAINT ck_quotations_discount_nonneg CHECK (discount_total >= 0),
    CONSTRAINT ck_quotations_total_nonneg    CHECK (total_amount >= 0)
);

-- ─────────────────────────────────────────────────────────────────────────────
-- 3. quotation_items
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS quotation_items (
    id            BIGSERIAL     PRIMARY KEY,
    quotation_id  BIGINT        NOT NULL REFERENCES quotations(id) ON DELETE CASCADE,
    product_id    BIGINT        REFERENCES products(id),
    product_name  VARCHAR(120)  NOT NULL,
    quantity      NUMERIC(12,2) NOT NULL,
    unit_price    NUMERIC(12,2) NOT NULL,
    discount      NUMERIC(12,2) NOT NULL DEFAULT 0,
    line_total    NUMERIC(12,2) NOT NULL,
    sort_order    INTEGER       NOT NULL DEFAULT 0,
    CONSTRAINT ck_quotation_items_quantity_positive CHECK (quantity > 0),
    CONSTRAINT ck_quotation_items_unit_price_nonneg CHECK (unit_price >= 0),
    CONSTRAINT ck_quotation_items_discount_nonneg   CHECK (discount >= 0),
    CONSTRAINT ck_quotation_items_line_total_nonneg CHECK (line_total >= 0),
    CONSTRAINT ck_quotation_items_line_total
        CHECK (line_total = ROUND(quantity * unit_price - discount, 2))
);

-- ─────────────────────────────────────────────────────────────────────────────
-- 4. Indexes
-- ─────────────────────────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_quotations_contact_id      ON quotations(contact_id);
CREATE INDEX IF NOT EXISTS idx_quotations_created_by      ON quotations(created_by);
CREATE INDEX IF NOT EXISTS idx_quotations_status          ON quotations(status);
CREATE INDEX IF NOT EXISTS idx_quotations_contact_status  ON quotations(contact_id, status);
CREATE INDEX IF NOT EXISTS idx_quotation_items_quotation_id ON quotation_items(quotation_id);

COMMIT;
