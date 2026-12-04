-- =============================================================================
-- staff_location_attendance_ddl.sql
-- Generated from the SQLAlchemy models: live location and attendance tables only.
--
-- Usage: replace <TENANT_SCHEMA> below with the tenant schema name, e.g. ventino.
-- Every CREATE statement is unqualified and runs inside the schema set by search_path.
-- Does NOT drop or alter existing objects. Review before running; test on a local copy first.
-- Not run against any database.
-- =============================================================================

BEGIN;
SET search_path TO ventino;

CREATE TABLE IF NOT EXISTS staff_locations (
	id BIGSERIAL NOT NULL, 
	employee_id BIGINT NOT NULL, 
	latitude FLOAT NOT NULL, 
	longitude FLOAT NOT NULL, 
	recorded_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (employee_id), 
	FOREIGN KEY(employee_id) REFERENCES employees (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS staff_location_history (
	id BIGSERIAL NOT NULL, 
	employee_id BIGINT NOT NULL, 
	latitude FLOAT NOT NULL, 
	longitude FLOAT NOT NULL, 
	recorded_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(employee_id) REFERENCES employees (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS staff_attendance (
	id BIGSERIAL NOT NULL, 
	employee_id BIGINT NOT NULL, 
	date DATE NOT NULL, 
	checkin_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	checkout_at TIMESTAMP WITHOUT TIME ZONE, 
	checkin_lat FLOAT, 
	checkin_lng FLOAT, 
	created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_staff_attendance_employee_date UNIQUE (employee_id, date), 
	FOREIGN KEY(employee_id) REFERENCES employees (id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_staff_location_history_employee_recorded ON staff_location_history (employee_id, recorded_at);
CREATE INDEX IF NOT EXISTS idx_staff_attendance_employee_date ON staff_attendance (employee_id, date);

COMMIT;

-- Verify: expect one row per table
SELECT table_name FROM information_schema.tables WHERE table_schema = '<TENANT_SCHEMA>' ORDER BY table_name;
