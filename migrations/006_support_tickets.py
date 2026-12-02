"""
Migration 006 — Support tickets
================================
Run once per tenant schema. Safe to re-run: every CREATE TABLE uses IF NOT EXISTS.

Creates five tables:
  tickets                — the core ticket record
  ticket_comments        — agent notes and logged customer replies
  ticket_assignments     — assignment history (current = latest row)
  ticket_status_history  — audit trail for SLA calculation
  sla_policies           — per-priority SLA targets

Also seeds one SLA policy row per priority (low/medium/high/urgent) if none exist.

Usage
-----
  # Dry run (default) — prints SQL, touches nothing:
  python migrations/006_support_tickets.py

  # Apply to one tenant schema:
  python migrations/006_support_tickets.py --apply --schema ventino

  # Apply to every active tenant schema in public.tenants:
  python migrations/006_support_tickets.py --apply --all-tenants
"""

import argparse
import os
import re
import sys

import psycopg2
from dotenv import load_dotenv

load_dotenv()

_SCHEMA_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

# ── DDL ───────────────────────────────────────────────────────────────────────

def _ddl(schema: str) -> list[str]:
    s = schema
    return [
        # ── ticket_number sequence ──────────────────────────────────────────
        f"""
        CREATE SEQUENCE IF NOT EXISTS {s}.ticket_number_seq
            START WITH 1 INCREMENT BY 1 NO CYCLE
        """,

        # ── tickets ────────────────────────────────────────────────────────
        f"""
        CREATE TABLE IF NOT EXISTS {s}.tickets (
            id              BIGSERIAL PRIMARY KEY,
            ticket_number   TEXT NOT NULL DEFAULT 'TKT-' || LPAD(NEXTVAL('{s}.ticket_number_seq')::text, 4, '0'),
            subject         VARCHAR(500) NOT NULL,
            description     TEXT,
            status          VARCHAR(30) NOT NULL DEFAULT 'open',
            priority        VARCHAR(20) NOT NULL DEFAULT 'medium',
            category        VARCHAR(100),
            contact_id      BIGINT REFERENCES {s}.contacts(id) ON DELETE SET NULL,
            assigned_to     BIGINT REFERENCES {s}.employees(id) ON DELETE SET NULL,
            created_by      BIGINT REFERENCES {s}.employees(id) ON DELETE SET NULL,
            sla_breached    BOOLEAN NOT NULL DEFAULT FALSE,
            resolved_at     TIMESTAMPTZ,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,

        # ── ticket_comments ────────────────────────────────────────────────
        f"""
        CREATE TABLE IF NOT EXISTS {s}.ticket_comments (
            id          BIGSERIAL PRIMARY KEY,
            ticket_id   BIGINT NOT NULL REFERENCES {s}.tickets(id) ON DELETE CASCADE,
            author_id   BIGINT REFERENCES {s}.employees(id) ON DELETE SET NULL,
            body        TEXT NOT NULL,
            is_internal BOOLEAN NOT NULL DEFAULT FALSE,
            created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,

        # ── ticket_assignments ─────────────────────────────────────────────
        f"""
        CREATE TABLE IF NOT EXISTS {s}.ticket_assignments (
            id              BIGSERIAL PRIMARY KEY,
            ticket_id       BIGINT NOT NULL REFERENCES {s}.tickets(id) ON DELETE CASCADE,
            assignee_id     BIGINT REFERENCES {s}.employees(id) ON DELETE SET NULL,
            assigned_by_id  BIGINT REFERENCES {s}.employees(id) ON DELETE SET NULL,
            assigned_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,

        # ── ticket_status_history ──────────────────────────────────────────
        f"""
        CREATE TABLE IF NOT EXISTS {s}.ticket_status_history (
            id              BIGSERIAL PRIMARY KEY,
            ticket_id       BIGINT NOT NULL REFERENCES {s}.tickets(id) ON DELETE CASCADE,
            from_status     VARCHAR(30),
            to_status       VARCHAR(30) NOT NULL,
            changed_by_id   BIGINT REFERENCES {s}.employees(id) ON DELETE SET NULL,
            changed_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,

        # ── sla_policies ───────────────────────────────────────────────────
        f"""
        CREATE TABLE IF NOT EXISTS {s}.sla_policies (
            id                      BIGSERIAL PRIMARY KEY,
            name                    VARCHAR(200) NOT NULL,
            priority                VARCHAR(20) NOT NULL UNIQUE,
            first_response_hours    INT NOT NULL DEFAULT 4,
            resolution_hours        INT NOT NULL DEFAULT 24
        )
        """,

        # ── indexes ────────────────────────────────────────────────────────
        f"CREATE INDEX IF NOT EXISTS idx_tickets_status   ON {s}.tickets(status)",
        f"CREATE INDEX IF NOT EXISTS idx_tickets_priority ON {s}.tickets(priority)",
        f"CREATE INDEX IF NOT EXISTS idx_tickets_assigned ON {s}.tickets(assigned_to)",
        f"CREATE INDEX IF NOT EXISTS idx_tickets_contact  ON {s}.tickets(contact_id)",
        f"CREATE INDEX IF NOT EXISTS idx_tickets_created  ON {s}.tickets(created_at)",
        f"CREATE INDEX IF NOT EXISTS idx_ticket_comments_ticket ON {s}.ticket_comments(ticket_id)",
        f"CREATE INDEX IF NOT EXISTS idx_ticket_assignments_ticket ON {s}.ticket_assignments(ticket_id)",
        f"CREATE INDEX IF NOT EXISTS idx_ticket_status_history_ticket ON {s}.ticket_status_history(ticket_id)",
    ]


_SEED_SQL = """
INSERT INTO {schema}.sla_policies (name, priority, first_response_hours, resolution_hours)
VALUES
    ('Low priority SLA',    'low',    8,  72),
    ('Medium priority SLA', 'medium', 4,  24),
    ('High priority SLA',   'high',   2,   8),
    ('Urgent SLA',          'urgent', 1,   4)
ON CONFLICT (priority) DO NOTHING
"""


# ── Helpers ────────────────────────────────────────────────────────────────────

def _connect():
    return psycopg2.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", 5432)),
        user=os.getenv("POSTGRES_USER", "ogera_crm"),
        password=os.getenv("POSTGRES_PASSWORD", ""),
        dbname=os.getenv("POSTGRES_DB", "ogera_crm"),
    )


def _all_tenant_schemas(cur) -> list[str]:
    cur.execute("SELECT schema_name FROM public.tenants WHERE is_active = TRUE ORDER BY schema_name")
    return [row[0] for row in cur.fetchall()]


def _run(schema: str, apply: bool):
    if not _SCHEMA_RE.match(schema):
        print(f"ERROR: invalid schema name '{schema}'", file=sys.stderr)
        sys.exit(1)

    statements = _ddl(schema)
    seed = _SEED_SQL.format(schema=schema)

    if not apply:
        print(f"\n── DRY RUN for schema: {schema} ──────────────────────")
        for stmt in statements:
            print(stmt.strip(), ";", sep="")
        print(seed.strip(), ";", sep="")
        return

    conn = _connect()
    conn.autocommit = False
    cur = conn.cursor()
    try:
        for stmt in statements:
            cur.execute(stmt)
        cur.execute(seed)
        conn.commit()
        print(f"✓ Migration 006 applied to schema: {schema}")
    except Exception as exc:
        conn.rollback()
        print(f"ERROR on schema '{schema}': {exc}", file=sys.stderr)
        sys.exit(1)
    finally:
        cur.close()
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="Migration 006 — support tickets")
    parser.add_argument("--apply", action="store_true", help="Apply changes (default: dry run)")
    parser.add_argument("--schema", help="Target a specific tenant schema")
    parser.add_argument("--all-tenants", action="store_true", help="Apply to every active tenant schema")
    args = parser.parse_args()

    if args.all_tenants:
        conn = _connect()
        cur = conn.cursor()
        schemas = _all_tenant_schemas(cur)
        cur.close()
        conn.close()
        for s in schemas:
            _run(s, args.apply)
    elif args.schema:
        _run(args.schema, args.apply)
    else:
        print("Pass --schema <name> or --all-tenants")
        print("Add --apply to execute (default is dry run).\n")
        parser.print_help()


if __name__ == "__main__":
    main()
