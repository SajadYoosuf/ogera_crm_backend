BEGIN;
SET LOCAL search_path TO ajmi_puttopodi;   -- ← replace with your actual schema name if different

CREATE TABLE IF NOT EXISTS quote_sequences (
    id        BIGSERIAL PRIMARY KEY,
    year      INTEGER   NOT NULL,
    last_seq  INTEGER   NOT NULL DEFAULT 0,
    CONSTRAINT uq_quote_sequences_year UNIQUE (year),
    CONSTRAINT ck_quote_sequences_last_seq_nonneg CHECK (last_seq >= 0)
);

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
    CONSTRAINT ck_quotation_items_line_total_nonneg CHECK (line_total >= 0)
);

CREATE INDEX IF NOT EXISTS idx_quotations_contact_id      ON quotations(contact_id);
CREATE INDEX IF NOT EXISTS idx_quotations_created_by      ON quotations(created_by);
CREATE INDEX IF NOT EXISTS idx_quotations_status          ON quotations(status);
CREATE INDEX IF NOT EXISTS idx_quotations_contact_status  ON quotations(contact_id, status);
CREATE INDEX IF NOT EXISTS idx_quotation_items_quotation_id ON quotation_items(quotation_id);

COMMIT;