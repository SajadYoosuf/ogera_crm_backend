-- =============================================================================
-- staff_location_attendance_ddl.sql
-- Generated from the SQLAlchemy models: live location and attendance tables plus the employees dependencies (roles, branches).
--
-- Usage: replace <TENANT_SCHEMA> below with the tenant schema name, e.g. ventino.
-- Every CREATE statement is unqualified and runs inside the schema set by search_path.
-- Does NOT drop or alter existing objects. Review before running; test on a local copy first.
-- Not run against any database.
-- =============================================================================

BEGIN;
SET search_path TO <TENANT_SCHEMA>;

CREATE TABLE IF NOT EXISTS roles (
	id SERIAL NOT NULL, 
	slug VARCHAR(40) NOT NULL, 
	name VARCHAR(80) NOT NULL, 
	is_active SMALLINT DEFAULT '1' NOT NULL, 
	parent_id INTEGER, 
	is_system SMALLINT DEFAULT '0' NOT NULL, 
	description VARCHAR(255), 
	see_all_records BOOLEAN DEFAULT 'false' NOT NULL, 
	permissions JSON DEFAULT '{}' NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (slug), 
	UNIQUE (name), 
	FOREIGN KEY(parent_id) REFERENCES roles (id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS branches (
	id BIGSERIAL NOT NULL, 
	name VARCHAR(100) NOT NULL, 
	code VARCHAR(30) NOT NULL, 
	is_active BOOLEAN NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (code)
);

CREATE TABLE IF NOT EXISTS employees (
	id BIGSERIAL NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	email VARCHAR(180) NOT NULL, 
	password_hash VARCHAR(255) NOT NULL, 
	role_id INTEGER NOT NULL, 
	phone VARCHAR(20), 
	is_active SMALLINT DEFAULT '1' NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL, 
	deleted_at TIMESTAMP WITHOUT TIME ZONE, 
	fcm_token VARCHAR(512), 
	branch_id BIGINT, 
	PRIMARY KEY (id), 
	UNIQUE (email), 
	FOREIGN KEY(role_id) REFERENCES roles (id), 
	UNIQUE (phone), 
	FOREIGN KEY(branch_id) REFERENCES branches (id)
);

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
