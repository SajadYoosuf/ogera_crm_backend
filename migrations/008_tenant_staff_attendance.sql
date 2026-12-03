-- =============================================================================
-- 008_tenant_staff_attendance.sql
-- Creates staff_attendance in every tenant schema listed in public.tenants.
--
-- Superseded by migrations/staff_location_attendance_ddl.sql, which creates
-- this table together with the live-location tables. Kept for reference only.
--
-- NOT RUN. Run once on the live database only after review, and test on a copy first.
-- Uses CREATE TABLE IF NOT EXISTS, so re-running is harmless.
-- =============================================================================

BEGIN;

DO $$
DECLARE
    s text;
BEGIN
    FOR s IN SELECT schema_name FROM public.tenants LOOP
        EXECUTE format($sql$
            CREATE TABLE IF NOT EXISTS %1$I.staff_attendance (
                id           BIGSERIAL PRIMARY KEY,
                employee_id  BIGINT NOT NULL REFERENCES %1$I.employees(id) ON DELETE CASCADE,
                date         DATE NOT NULL,
                checkin_at   TIMESTAMP NOT NULL,
                checkout_at  TIMESTAMP NULL,
                checkin_lat  DOUBLE PRECISION NULL,
                checkin_lng  DOUBLE PRECISION NULL,
                created_at   TIMESTAMP DEFAULT now(),
                CONSTRAINT uq_staff_attendance_employee_date UNIQUE (employee_id, date)
            )
        $sql$, s);
    END LOOP;
END $$;

COMMIT;

-- Verify: one row per tenant schema
SELECT table_schema, table_name
FROM information_schema.tables
WHERE table_name = 'staff_attendance'
ORDER BY table_schema;
