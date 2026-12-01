-- Migration 003 — Products module (Phase 5: product data model)
-- ==============================================================
-- Creates the product catalogue tables in ONE tenant schema.
--   products                   catalogue items (name, price, offer price, sku, JSONB data)
--   product_field_definitions  admin-defined extra fields for products.data
--   contact_products           product lines attached to a contact (unique per contact+product)
--
-- Additive only: no drops, no data changes, no changes to existing tables.
-- Idempotent: every statement is CREATE TABLE IF NOT EXISTS / CREATE INDEX IF NOT EXISTS,
-- and the whole script runs in one transaction.
--
-- Requires: the tenant schema already has `contacts` and `employees` (created by the app's
-- tenant provisioning and migration 001).
--
-- RUN ON A LOCAL DATABASE ONLY. Never run this against the live shared database from .env
-- without a backup and a review of the SQL. Migration 002 used the same rule.
--
-- Usage (psql, from the backend folder):
--   psql -h localhost -U <local_user> -d <local_db> -v schema=ventino -f migrations/003_products_module.sql
--
-- The `schema` variable is the tenant schema name (lowercase letters, digits, underscores).

\set ON_ERROR_STOP on
BEGIN;
SET LOCAL search_path TO :"schema";

-- ─────────────────────────────────────────────────────────────────────────────
-- 1. products
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS products (
    id           BIGSERIAL     PRIMARY KEY,
    name         VARCHAR(120)  NOT NULL,
    price        NUMERIC(12,2) NOT NULL,
    offer_price  NUMERIC(12,2),
    sku          VARCHAR(64),
    description  TEXT,
    is_active    BOOLEAN       NOT NULL DEFAULT TRUE,
    data         JSONB         NOT NULL DEFAULT '{}'::jsonb,
    created_by   BIGINT        REFERENCES employees(id),
    created_at   TIMESTAMPTZ   NOT NULL DEFAULT now(),
    updated_at   TIMESTAMPTZ,
    updated_by   BIGINT        REFERENCES employees(id)
);

-- ─────────────────────────────────────────────────────────────────────────────
-- 2. product_field_definitions
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS product_field_definitions (
    id           SERIAL        PRIMARY KEY,
    field_name   VARCHAR(50)   NOT NULL UNIQUE,
    field_label  VARCHAR(100)  NOT NULL,
    field_type   VARCHAR(20)   NOT NULL,
    options      JSONB,
    is_required  BOOLEAN       NOT NULL DEFAULT FALSE,
    sort_order   INTEGER       NOT NULL DEFAULT 0,
    show_in_list BOOLEAN       NOT NULL DEFAULT FALSE,
    is_active    BOOLEAN       NOT NULL DEFAULT TRUE,
    created_at   TIMESTAMPTZ   NOT NULL DEFAULT now(),
    CONSTRAINT ck_product_field_type
        CHECK (field_type IN ('text', 'dropdown', 'number', 'boolean'))
);

-- ─────────────────────────────────────────────────────────────────────────────
-- 3. contact_products
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS contact_products (
    id                   BIGSERIAL     PRIMARY KEY,
    contact_id           BIGINT        NOT NULL REFERENCES contacts(id),
    product_id           BIGINT        NOT NULL REFERENCES products(id),
    quantity             NUMERIC(12,2) NOT NULL DEFAULT 1,
    notes                TEXT,
    unit_price_snapshot  NUMERIC(12,2) NOT NULL,
    added_by             BIGINT        REFERENCES employees(id),
    added_at             TIMESTAMPTZ   NOT NULL DEFAULT now(),
    CONSTRAINT uq_contact_products_contact_product UNIQUE (contact_id, product_id),
    CONSTRAINT ck_contact_products_quantity_positive CHECK (quantity > 0)
);

-- ─────────────────────────────────────────────────────────────────────────────
-- 4. Indexes
-- ─────────────────────────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_products_is_active_name         ON products(is_active, name);
CREATE INDEX IF NOT EXISTS idx_contact_products_contact_id     ON contact_products(contact_id);
CREATE INDEX IF NOT EXISTS idx_contact_products_product_id     ON contact_products(product_id);

COMMIT;
