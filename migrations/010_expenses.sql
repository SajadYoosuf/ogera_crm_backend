-- Migration 010: expenses table
-- Run once per tenant schema (SET search_path TO <schema> first).

CREATE TABLE IF NOT EXISTS expenses (
    id               BIGSERIAL PRIMARY KEY,
    employee_id      BIGINT REFERENCES employees(id) ON DELETE SET NULL,
    title            VARCHAR(500)  NOT NULL,
    category         VARCHAR(50)   NOT NULL,
    amount           NUMERIC(12,2) NOT NULL CHECK (amount >= 0),
    bill_photo_url   TEXT,
    status           VARCHAR(20)   NOT NULL DEFAULT 'pending'
                         CHECK (status IN ('pending', 'approved', 'rejected')),
    rejection_reason TEXT,
    reviewed_by      BIGINT REFERENCES employees(id) ON DELETE SET NULL,
    reviewed_at      TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_expenses_employee ON expenses(employee_id);
CREATE INDEX IF NOT EXISTS idx_expenses_status   ON expenses(status);
CREATE INDEX IF NOT EXISTS idx_expenses_created  ON expenses(created_at);
