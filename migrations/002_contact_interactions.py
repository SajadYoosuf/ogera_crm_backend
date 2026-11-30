"""
Migration 002 — Contact interactions (activity + tasks) indexes and columns
==========================================================================
Run once per tenant schema. Safe to re-run: every statement is IF NOT EXISTS.

What this does (additive only — no drops, no data changes):
  1. interactions: adds any of the columns the contact activity API reads that are missing
     (entity_type, entity_id, kind, status, assigned_to, due_at, outcome).
     On a table that already has them, nothing changes.
  2. Index interactions(entity_type, entity_id, kind)   — contact/lead timelines and task lists.
  3. Index interactions(assigned_to, status)            — Tasks page and the contact visibility check.
  4. lead_stage_log.contact_id: checked only. It is created by migration 001; if it is missing,
     this script stops and asks you to run 001 first (it does not guess a foreign key).

Usage
-----
  # Dry run (default) — prints SQL, touches nothing:
  python migrations/002_contact_interactions.py

  # Apply to one tenant schema:
  python migrations/002_contact_interactions.py --apply --schema ventino

  # Apply to every active tenant schema in public.tenants:
  python migrations/002_contact_interactions.py --apply --all-tenants

Do not run --apply against the live database without a backup and a review of the printed SQL.
"""
import argparse
import os
import re
import sys

import psycopg2
from dotenv import load_dotenv

load_dotenv()

_SCHEMA_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

# Columns the interactions table must have. Types match models/interaction.py.
INTERACTION_COLUMNS = [
    ("entity_type", "VARCHAR(30)"),
    ("entity_id", "BIGINT"),
    ("kind", "VARCHAR(10)"),
    ("status", "VARCHAR(20)"),
    ("assigned_to", "BIGINT"),
    ("due_at", "TIMESTAMPTZ"),
    ("outcome", "VARCHAR(50)"),
]


def _connect():
    return psycopg2.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", 5432)),
        user=os.getenv("POSTGRES_USER", "ogera_crm"),
        password=os.getenv("POSTGRES_PASSWORD", ""),
        dbname=os.getenv("POSTGRES_DB", "ogera_crm"),
    )


def _check_schema(schema: str) -> None:
    if not _SCHEMA_RE.match(schema):
        raise ValueError(f"Refusing unsafe schema name: {schema!r}")


def _sql_add_columns(schema: str) -> list[str]:
    return [
        f"ALTER TABLE {schema}.interactions ADD COLUMN IF NOT EXISTS {name} {ddl};"
        for name, ddl in INTERACTION_COLUMNS
    ]


def _sql_indexes(schema: str) -> list[str]:
    return [
        f"CREATE INDEX IF NOT EXISTS idx_interactions_entity_kind "
        f"ON {schema}.interactions (entity_type, entity_id, kind);",
        f"CREATE INDEX IF NOT EXISTS idx_interactions_assignee_status "
        f"ON {schema}.interactions (assigned_to, status);",
    ]


_CONTACT_ID_CHECK = """
SELECT 1 FROM information_schema.columns
 WHERE table_schema = %s AND table_name = 'lead_stage_log' AND column_name = 'contact_id'
"""


def run(schema: str, dry_run: bool) -> None:
    _check_schema(schema)
    print(f"\n{'[DRY RUN] ' if dry_run else ''}Running migration 002 on schema: {schema}\n")
    statements = _sql_add_columns(schema) + _sql_indexes(schema)

    if dry_run:
        for sql in statements:
            print(sql)
        print(f"\n-- lead_stage_log.contact_id: checked at apply time (must exist from migration 001)")
        return

    conn = _connect()
    conn.autocommit = False
    cur = conn.cursor()
    try:
        cur.execute(_CONTACT_ID_CHECK, (schema,))
        if cur.fetchone() is None:
            raise RuntimeError(f"{schema}.lead_stage_log has no contact_id column; run migration 001 first")
        for sql in statements:
            print(f"  {sql}")
            cur.execute(sql)
        conn.commit()
        print(f"\n✓ Migration 002 applied to {schema}\n")
    except Exception as exc:
        conn.rollback()
        print(f"\n✗ FAILED — rolled back. Error: {exc}")
        sys.exit(1)
    finally:
        cur.close()
        conn.close()


def _all_tenant_schemas(conn) -> list[str]:
    cur = conn.cursor()
    cur.execute("SELECT schema_name FROM public.tenants WHERE is_active = 1 ORDER BY schema_name")
    rows = cur.fetchall()
    cur.close()
    return [r[0] for r in rows]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Migration 002 — Contact interactions indexes")
    parser.add_argument("--apply", action="store_true", help="Actually run against the DB (default: dry run)")
    parser.add_argument("--schema", default="ventino", help="Single tenant schema (default: ventino)")
    parser.add_argument("--all-tenants", action="store_true", help="Every active tenant schema in public.tenants")
    args = parser.parse_args()

    dry_run = not args.apply
    if dry_run:
        print("=== DRY RUN — pass --apply to execute ===")

    if args.all_tenants:
        conn = _connect()
        schemas = _all_tenant_schemas(conn)
        conn.close()
        print(f"Tenant schemas found: {schemas}")
        for s in schemas:
            run(s, dry_run)
    else:
        run(args.schema, dry_run)
