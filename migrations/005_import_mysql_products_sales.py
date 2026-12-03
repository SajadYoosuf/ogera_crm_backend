"""
Migration 005 — Import products and sales from the old MySQL CRM into one tenant schema.
========================================================================================
Reads `products` and `sales` from the MySQL database named in DB_* (see .env) and writes them
into a tenant schema in PostgreSQL. Requires migrations 003 (products) and 004 (sales) to be
applied to that schema first.

What it does
------------
  Products (MySQL products -> ventino.products)
    - name, price (mrp), offer_price (sale_price, only when lower than mrp), description
      (short_description), is_active.
    - Extra MySQL columns (capacity, dimensions, tagline, model_number, ...) go into the JSONB
      `data` bag. Matching product_field_definitions rows are created if missing.
    - MySQL id is stored as data.legacy_mysql_id. Re-running skips products already imported.
    - Soft-deleted MySQL products are skipped unless --include-deleted (then imported inactive).

  Sales (MySQL sales -> ventino.sales, sale_items)
    - Customer matched to an existing contact by phone_key (last 10 digits). No contact -> sale skipped
      and reported (contacts are never created by this script).
    - Created-by matched to a Postgres employee by email. Unknown -> --default-employee-id is used.
    - Branch is --branch-id (MySQL sales have no branch).
    - One sale_item per sale. product matched by name (case-insensitive). quantity 1.
      Unmatched product -> product_id NULL and unit price 0 (reported).
    - sale_no is allocated from sale_sequences the same way the app does: YYYY-Bnnn-nnnnn.
    - idempotency_key = 'mysql-sale-<id>', so re-running skips sales already imported.
    - Payments: none. MySQL has no payment data, so imported sales show as unpaid.

Safety
------
  Default is a DRY RUN: everything runs inside one transaction and is rolled back. Nothing is written.
  --apply commits. Run --apply against the live database only after a backup and a review of the
  printed plan, with explicit approval.

Usage
-----
  # Dry run (default), against the Postgres in .env:
  python migrations/005_import_mysql_products_sales.py --schema ventino --branch-id 1 --default-employee-id 1

  # Apply:
  python migrations/005_import_mysql_products_sales.py --schema ventino --branch-id 1 --default-employee-id 1 --apply

  Env overrides for a local test database: POSTGRES_HOST, POSTGRES_PORT, POSTGRES_USER,
  POSTGRES_PASSWORD, POSTGRES_DB (existing environment variables win over .env).
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg2
import psycopg2.extras
import pymysql
import pymysql.cursors
from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))
from phone_utils import phone_key  # noqa: E402

load_dotenv(BACKEND_DIR / ".env")

IST = ZoneInfo("Asia/Kolkata")
_SCHEMA_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

# MySQL column -> (product_field_definitions label, field_type). Stored in products.data.
PRODUCT_DATA_FIELDS = {
    "model_number": ("Model number", "text"),
    "capacity_litres": ("Capacity (litres)", "number"),
    "capacity_display": ("Capacity", "text"),
    "orientation": ("Orientation", "text"),
    "material_id": ("Material ID (from old CRM)", "number"),
    "tagline": ("Tagline", "text"),
    "is_popular": ("Popular", "boolean"),
    "features": ("Features", "text"),
    "height_cm": ("Height (cm)", "number"),
    "length_cm": ("Length (cm)", "number"),
    "width_cm": ("Width (cm)", "number"),
    "tank_diameter_mm": ("Tank diameter (mm)", "number"),
    "inlet_in": ("Inlet (in)", "text"),
    "outlet_in": ("Outlet (in)", "text"),
    "drain_in": ("Drain (in)", "text"),
    "thickness_mm": ("Thickness (mm)", "number"),
    "weight_kg": ("Weight (kg)", "number"),
}


def _mysql_conn():
    return pymysql.connect(
        host=os.environ["DB_HOST"],
        port=int(os.getenv("DB_PORT", 3306)),
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        database=os.environ["DB_NAME"],
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=10,
    )


def _pg_conn(schema: str):
    conn = psycopg2.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", 5432)),
        user=os.getenv("POSTGRES_USER", "ogera_crm"),
        password=os.getenv("POSTGRES_PASSWORD", ""),
        dbname=os.getenv("POSTGRES_DB", "ogera_crm"),
        connect_timeout=10,
    )
    with conn.cursor() as cur:
        cur.execute("SET search_path TO " + schema)
    return conn


def _field_value(col: str, value):
    """Convert a MySQL value into a JSON-safe value for products.data."""
    if value is None or value == "":
        return None
    if col == "is_popular":
        return bool(value)
    if col == "features":
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except ValueError:
                return value
        else:
            parsed = value
        if isinstance(parsed, list):
            return ", ".join(str(x) for x in parsed) if parsed else None
        return str(parsed)
    if isinstance(value, Decimal):
        return float(value)
    if PRODUCT_DATA_FIELDS[col][1] == "number":
        return float(value)
    return str(value)


def import_products(my, pg, include_deleted: bool, report: dict) -> dict:
    """Insert MySQL products into pg products. Returns {mysql_name_lower: pg product id} for sale matching."""
    cur_pg = pg.cursor()
    cur_my = my.cursor()
    cur_my.execute("SELECT * FROM products ORDER BY id")
    rows = cur_my.fetchall()

    # Field definitions first, so products.data keys are valid for the app's validation.
    for col, (label, ftype) in PRODUCT_DATA_FIELDS.items():
        cur_pg.execute(
            "INSERT INTO product_field_definitions (field_name, field_label, field_type) "
            "VALUES (%s, %s, %s) ON CONFLICT (field_name) DO NOTHING",
            (col, label, ftype),
        )
        if cur_pg.rowcount:
            report["field_definitions_created"] += 1

    cur_pg.execute("SELECT data->>'legacy_mysql_id' FROM products WHERE data ? 'legacy_mysql_id'")
    already = {r[0] for r in cur_pg.fetchall()}

    for row in rows:
        legacy_id = str(row["id"])
        if legacy_id in already:
            report["products_skipped_existing"] += 1
            continue
        if row["deleted_at"] is not None and not include_deleted:
            report["products_skipped_deleted"] += 1
            continue

        name = (row["name"] or "").strip()
        if len(name) > 120:
            report["warnings"].append(f"product {legacy_id}: name cut to 120 characters")
            name = name[:120]
        mrp = Decimal(row["mrp"] or 0)
        sale = row["sale_price"]
        offer = None
        if sale is not None and Decimal(sale) < mrp:
            offer = Decimal(sale)
        elif sale is not None and Decimal(sale) >= mrp and mrp > 0:
            report["warnings"].append(f"product {legacy_id}: sale_price not below mrp, offer price dropped")

        data = {"legacy_mysql_id": legacy_id, "slug": row["slug"]}
        for col in PRODUCT_DATA_FIELDS:
            value = _field_value(col, row.get(col))
            if value is not None:
                data[col] = value

        cur_pg.execute(
            "INSERT INTO products (name, price, offer_price, sku, description, is_active, data) "
            "VALUES (%s, %s, %s, NULL, %s, %s, %s)",
            (
                name,
                mrp,
                offer,
                row["short_description"],
                bool(row["is_active"]) and row["deleted_at"] is None,
                psycopg2.extras.Json(data),
            ),
        )
        report["products_inserted"] += 1

    cur_pg.execute("SELECT lower(name), id, price FROM products WHERE is_active AND name IS NOT NULL")
    return {name: (pid, price) for name, pid, price in cur_pg.fetchall()}


def _next_sale_no(cur, branch_id: int, year: int) -> str:
    """Same format and locking as services/sale_create_service.py."""
    cur.execute(
        "INSERT INTO sale_sequences (branch_id, year, last_no) VALUES (%s, %s, 0) "
        "ON CONFLICT (branch_id, year) DO NOTHING",
        (branch_id, year),
    )
    cur.execute(
        "SELECT last_no FROM sale_sequences WHERE branch_id = %s AND year = %s FOR UPDATE",
        (branch_id, year),
    )
    last_no = cur.fetchone()[0] + 1
    cur.execute(
        "UPDATE sale_sequences SET last_no = %s WHERE branch_id = %s AND year = %s",
        (last_no, branch_id, year),
    )
    return f"{year}-B{branch_id:03d}-{last_no:05d}"


def import_sales(my, pg, products_by_name, branch_id: int, default_employee_id: int, report: dict) -> None:
    cur_pg = pg.cursor()
    cur_my = my.cursor()

    cur_pg.execute("SELECT id FROM branches WHERE id = %s", (branch_id,))
    if cur_pg.fetchone() is None:
        raise SystemExit(f"branch {branch_id} does not exist in this schema")
    cur_pg.execute("SELECT id FROM employees WHERE id = %s", (default_employee_id,))
    if cur_pg.fetchone() is None:
        raise SystemExit(f"default employee {default_employee_id} does not exist in this schema")

    # Lookup maps built from Postgres.
    cur_pg.execute("SELECT phone_key, id FROM contacts WHERE deleted_at IS NULL AND phone_key <> ''")
    contacts_by_key = dict(cur_pg.fetchall())
    cur_pg.execute("SELECT lower(email), id FROM employees")
    employees_by_email = dict(cur_pg.fetchall())

    # MySQL employee id -> email, to map created_by.
    cur_my.execute("SELECT id, lower(email) AS email FROM employees")
    my_emp_email = {r["id"]: r["email"] for r in cur_my.fetchall()}

    cur_my.execute("SELECT * FROM sales ORDER BY id")
    for sale in cur_my.fetchall():
        key = f"mysql-sale-{sale['id']}"
        cur_pg.execute("SELECT 1 FROM sales WHERE idempotency_key = %s", (key,))
        if cur_pg.fetchone():
            report["sales_skipped_existing"] += 1
            continue

        try:
            phone = phone_key(sale["phone"] or "")
        except ValueError:
            phone = ""
        contact_id = contacts_by_key.get(phone) if phone else None
        if contact_id is None:
            report["sales_skipped_no_contact"].append(f"sale {sale['id']} ({sale['name']}, {sale['phone']})")
            continue

        emp_id = employees_by_email.get(my_emp_email.get(sale["created_by_employee_id"], ""))
        if emp_id is None:
            emp_id = default_employee_id
            report["warnings"].append(f"sale {sale['id']}: created-by employee not found by email, using default")

        product_name = sale["purchased_product"] or ""
        match = products_by_name.get(product_name.strip().lower())
        if match is None:
            product_id, unit_price = None, Decimal("0")
            report["warnings"].append(f"sale {sale['id']}: '{product_name}' not matched to a product, price set to 0")
        else:
            product_id, unit_price = match[0], Decimal(match[1])

        year = sale["purchase_date"].year
        sale_no = _next_sale_no(cur_pg, branch_id, year)
        sold_at = datetime.combine(sale["purchase_date"], datetime.min.time().replace(hour=12), IST)
        notes_parts = [f"Imported from old CRM sale #{sale['id']}."]
        if sale["address"]:
            notes_parts.append(f"Address: {sale['address']}")
        if sale["alt_phone"]:
            notes_parts.append(f"Alt phone: {sale['alt_phone']}")

        cur_pg.execute(
            "INSERT INTO sales (sale_no, contact_id, branch_id, source, order_status, subtotal, "
            "discount_total, total_amount, sold_at, created_by, notes, idempotency_key) "
            "VALUES (%s, %s, %s, 'direct', 'placed', %s, 0, %s, %s, %s, %s, %s) RETURNING id",
            (sale_no, contact_id, branch_id, unit_price, unit_price, sold_at, emp_id,
             " ".join(notes_parts), key),
        )
        sale_pk = cur_pg.fetchone()[0]
        cur_pg.execute(
            "INSERT INTO sale_items (sale_id, product_id, product_name, quantity, unit_price, discount, line_total) "
            "VALUES (%s, %s, %s, 1, %s, 0, %s)",
            (sale_pk, product_id, (product_name or "Unknown product")[:120], unit_price, unit_price),
        )
        report["sales_inserted"] += 1


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--schema", required=True, help="Tenant schema name, e.g. ventino")
    parser.add_argument("--branch-id", type=int, required=True, help="Branch that receives imported sales")
    parser.add_argument("--default-employee-id", type=int, required=True,
                        help="Postgres employee used when a MySQL creator cannot be matched by email")
    parser.add_argument("--include-deleted", action="store_true", help="Import soft-deleted products as inactive")
    parser.add_argument("--apply", action="store_true", help="Commit. Without this, the run is a dry run and rolls back.")
    args = parser.parse_args()

    if not _SCHEMA_RE.match(args.schema):
        raise SystemExit("invalid schema name")

    report = {
        "field_definitions_created": 0,
        "products_inserted": 0,
        "products_skipped_existing": 0,
        "products_skipped_deleted": 0,
        "sales_inserted": 0,
        "sales_skipped_existing": 0,
        "sales_skipped_no_contact": [],
        "warnings": [],
    }

    my = _mysql_conn()
    pg = _pg_conn(args.schema)
    try:
        products_by_name = import_products(my, pg, args.include_deleted, report)
        import_sales(my, pg, products_by_name, args.branch_id, args.default_employee_id, report)
        if args.apply:
            pg.commit()
            mode = "APPLIED (committed)"
        else:
            pg.rollback()
            mode = "DRY RUN (rolled back, nothing written)"
    except Exception:
        pg.rollback()
        raise
    finally:
        my.close()
        pg.close()

    print(f"\nMode: {mode}  schema={args.schema}")
    for key, value in report.items():
        if isinstance(value, list):
            print(f"{key}: {len(value)}")
            for item in value:
                print(f"  - {item}")
        else:
            print(f"{key}: {value}")


if __name__ == "__main__":
    main()
