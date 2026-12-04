"""
migrate_all.py — run an Alembic command against every active tenant schema.

Usage:
    python alembic_tools/migrate_all.py upgrade head
    python alembic_tools/migrate_all.py upgrade head --dry-run
    python alembic_tools/migrate_all.py current
    python alembic_tools/migrate_all.py downgrade -1

This script reads all active tenant schemas from public.tenants and calls
`alembic -x schema=<name> <command>` for each one.

Pass --dry-run to print the commands without executing them.
"""
import argparse
import os
import subprocess
import sys

import psycopg2
from dotenv import load_dotenv

load_dotenv()


def _connect():
    return psycopg2.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", 5432)),
        user=os.getenv("POSTGRES_USER", "postgres"),
        password=os.getenv("POSTGRES_PASSWORD", ""),
        dbname=os.getenv("POSTGRES_DB", "ogera_crm"),
    )


def _all_active_schemas() -> list[str]:
    conn = _connect()
    cur = conn.cursor()
    cur.execute("SELECT schema_name FROM public.tenants WHERE status = 'active' ORDER BY schema_name")
    schemas = [row[0] for row in cur.fetchall()]
    cur.close()
    conn.close()
    return schemas


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Alembic against all active tenant schemas")
    parser.add_argument("alembic_args", nargs=argparse.REMAINDER, help="Alembic command and options; --dry-run prints commands without running them")
    args = parser.parse_args()

    dry_run = "--dry-run" in args.alembic_args
    alembic_args = [arg for arg in args.alembic_args if arg != "--dry-run"]
    if not alembic_args:
        parser.print_help()
        sys.exit(1)

    schemas = _all_active_schemas()
    if not schemas:
        print("No active tenant schemas found in public.tenants.")
        sys.exit(0)

    print(f"Found {len(schemas)} active schema(s): {schemas}\n")

    failed = []
    for schema in schemas:
        cmd = ["alembic", "-x", f"schema={schema}"] + alembic_args
        print(f"{'[DRY] ' if dry_run else ''}Running: {' '.join(cmd)}")
        if dry_run:
            continue
        result = subprocess.run(cmd)
        if result.returncode != 0:
            print(f"  ✗ FAILED for schema: {schema}")
            failed.append(schema)
        else:
            print(f"  ✓ OK: {schema}")

    if failed:
        print(f"\n✗ {len(failed)} schema(s) failed: {failed}")
        sys.exit(1)
    else:
        print(f"\n✓ All {len(schemas)} schema(s) done.")


if __name__ == "__main__":
    main()
