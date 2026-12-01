-- Migration 004 — Sales module (sales, sale items, sale payments)
-- ==============================================================
-- Creates the sales tables in ONE tenant schema.
--   sales            one row per sale (direct or from the won pipeline stage)
--   sale_items       product lines of a sale, with price snapshots
--   sale_payments    money received against a sale (append-only; partial payments allowed)
--   sale_sequences   per-branch, per-year counter used to allocate sale_no without gaps
--   + index on lead_stage_log for the "won, no sale yet" lookup
--
-- Additive only: no drops, no data changes, no changes to existing tables.
-- Idempotent: every statement is CREATE TABLE/INDEX IF NOT EXISTS, and the whole
-- script runs in one transaction.
--
-- Payment status (unpaid / partial / paid) is NOT stored. It is derived from
-- sales.total_amount minus SUM(sale_payments.amount).
--
-- Requires: the tenant schema already has contacts, leads, branches, employees,
-- products and lead_stage_log (created by the app's tenant provisioning and
-- migrations 001 and 003).
--
-- Not included here: the unique index on contacts phone_key. That is in
-- migration 004b, which must run only after the duplicate-phone check on live data.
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
-- 1. sales
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS sales (
    id               BIGSERIAL     PRIMARY KEY,
    sale_no          VARCHAR(32)   NOT NULL UNIQUE,
    contact_id       BIGINT        NOT NULL REFERENCES contacts(id),
    lead_id          BIGINT        REFERENCES leads(id),
    branch_id        BIGINT        NOT NULL REFERENCES branches(id),
    source           VARCHAR(10)   NOT NULL,
    order_status     VARCHAR(12)   NOT NULL DEFAULT 'placed',
    subtotal         NUMERIC(12,2) NOT NULL DEFAULT 0,
    discount_total   NUMERIC(12,2) NOT NULL DEFAULT 0,
    total_amount     NUMERIC(12,2) NOT NULL DEFAULT 0,
    sold_at          TIMESTAMPTZ   NOT NULL DEFAULT now(),
    created_by       BIGINT        NOT NULL REFERENCES employees(id),
    created_at       TIMESTAMPTZ   NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ,
    notes            TEXT,
    cancel_reason    TEXT,
    idempotency_key  VARCHAR(64)   UNIQUE,
    CONSTRAINT ck_sales_source
        CHECK (source IN ('pipeline', 'direct')),
    CONSTRAINT ck_sales_order_status
        CHECK (order_status IN ('placed', 'confirmed', 'delivered', 'cancelled')),
    CONSTRAINT ck_sales_subtotal_nonneg
        CHECK (subtotal >= 0),
    CONSTRAINT ck_sales_discount_nonneg
        CHECK (discount_total >= 0),
    CONSTRAINT ck_sales_total_nonneg
        CHECK (total_amount >= 0),
    CONSTRAINT ck_sales_cancel_reason
        CHECK (order_status <> 'cancelled' OR (cancel_reason IS NOT NULL AND length(trim(cancel_reason)) > 0))
);

-- ─────────────────────────────────────────────────────────────────────────────
-- 2. sale_items
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS sale_items (
    id             BIGSERIAL     PRIMARY KEY,
    sale_id        BIGINT        NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    product_id     BIGINT        REFERENCES products(id),
    product_name   VARCHAR(120)  NOT NULL,
    quantity       NUMERIC(12,2) NOT NULL,
    unit_price     NUMERIC(12,2) NOT NULL,
    discount       NUMERIC(12,2) NOT NULL DEFAULT 0,
    line_total     NUMERIC(12,2) NOT NULL,
    CONSTRAINT ck_sale_items_quantity_positive
        CHECK (quantity > 0),
    CONSTRAINT ck_sale_items_unit_price_nonneg
        CHECK (unit_price >= 0),
    CONSTRAINT ck_sale_items_discount_nonneg
        CHECK (discount >= 0),
    CONSTRAINT ck_sale_items_line_total_nonneg
        CHECK (line_total >= 0)
);

-- ─────────────────────────────────────────────────────────────────────────────
-- 3. sale_payments
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS sale_payments (
    id           BIGSERIAL     PRIMARY KEY,
    sale_id      BIGINT        NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    amount       NUMERIC(12,2) NOT NULL,
    method       VARCHAR(10)   NOT NULL,
    other_note   VARCHAR(120),
    reference    VARCHAR(120),
    paid_at      TIMESTAMPTZ   NOT NULL DEFAULT now(),
    recorded_by  BIGINT        NOT NULL REFERENCES employees(id),
    CONSTRAINT ck_sale_payments_amount_positive
        CHECK (amount > 0),
    CONSTRAINT ck_sale_payments_method
        CHECK (method IN ('cash', 'upi', 'card', 'bank', 'other')),
    CONSTRAINT ck_sale_payments_other_note
        CHECK (method <> 'other' OR (other_note IS NOT NULL AND length(trim(other_note)) > 0))
);

-- ─────────────────────────────────────────────────────────────────────────────
-- 4. sale_sequences
--    One row per (branch, year). sale_no is allocated with
--    SELECT ... FOR UPDATE on this row, so numbers never repeat or skip.
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS sale_sequences (
    branch_id  BIGINT   NOT NULL REFERENCES branches(id),
    year       INTEGER  NOT NULL,
    last_no    INTEGER  NOT NULL DEFAULT 0,
    PRIMARY KEY (branch_id, year),
    CONSTRAINT ck_sale_sequences_last_no_nonneg
        CHECK (last_no >= 0)
);

-- ─────────────────────────────────────────────────────────────────────────────
-- 5. Indexes
-- ─────────────────────────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_sales_branch_sold_at      ON sales(branch_id, sold_at DESC);
CREATE INDEX IF NOT EXISTS idx_sales_order_status        ON sales(order_status);
CREATE INDEX IF NOT EXISTS idx_sales_source              ON sales(source);
CREATE INDEX IF NOT EXISTS idx_sales_created_by          ON sales(created_by);
CREATE INDEX IF NOT EXISTS idx_sales_contact_sold_at     ON sales(contact_id, sold_at DESC);
CREATE INDEX IF NOT EXISTS idx_sale_items_sale_id        ON sale_items(sale_id);
CREATE INDEX IF NOT EXISTS idx_sale_items_product_id     ON sale_items(product_id);
CREATE INDEX IF NOT EXISTS idx_sale_payments_sale_id     ON sale_payments(sale_id);
CREATE INDEX IF NOT EXISTS idx_lead_stage_log_contact_changed
    ON lead_stage_log(contact_id, changed_at DESC);

COMMIT;
