"""
Alembic env.py — multi-tenant PostgreSQL setup.

HOW SCHEMA TARGETING WORKS
    Every migration runs against ONE tenant schema at a time.
    Pass the schema via the -x flag:
        alembic -x schema=ventino upgrade head

    env.py reads that value, opens a connection, runs
        SET search_path TO <schema>
    and then executes the migration ops. Because search_path is set, every
    unqualified table name in a migration (e.g. "quotations") resolves to
    <schema>.quotations automatically.

    The alembic_version table is also created inside the tenant schema, so
    each schema tracks its own migration state independently.

PUBLIC-SCHEMA MIGRATIONS
    For tables that live in the public schema (tenants, employee_tenant_map,
    tenant_api_keys, whatsapp_tenant_map), pass schema=public:
        alembic -x schema=public upgrade head
    Public migrations are tagged with the "public" branch label so they never
    appear in the tenant revision chain.

RUNNING AGAINST ALL TENANTS
    Use alembic_tools/migrate_all.py which queries public.tenants and loops.
"""

import os
import re
import sys
from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool, text

from alembic import context

# ---------------------------------------------------------------------------
# Project root on sys.path (env.py sits one level below the project root)
# ---------------------------------------------------------------------------
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

# ---------------------------------------------------------------------------
# Alembic Config object (gives access to alembic.ini values)
# ---------------------------------------------------------------------------
config = context.config

# Interpret the config file for Python logging.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# ---------------------------------------------------------------------------
# SQLAlchemy metadata — imported so autogenerate can compare models vs DB.
# Both Base (legacy SQLAlchemy models) and SQLModel's default_registry are
# the SAME registry (see database.py), so one metadata covers everything.
# ---------------------------------------------------------------------------
from database import Base  # noqa: E402  (import after sys.path is set)
import models  # noqa: E402  (registers all mappers via __init__.py)

target_metadata = Base.metadata

# ---------------------------------------------------------------------------
# Schema validation — same regex as database.py _validate_schema_name()
# ---------------------------------------------------------------------------
_SCHEMA_RE = re.compile(r'^[a-z][a-z0-9_]{0,62}$')


def _get_schema() -> str:
    schema = context.get_x_argument(as_dictionary=True).get("schema", "")
    if not schema:
        raise SystemExit(
            "ERROR: pass the target schema with -x schema=<name>\n"
            "  Example: alembic -x schema=ventino upgrade head\n"
            "  For public tables: alembic -x schema=public upgrade head"
        )
    if schema != "public" and not _SCHEMA_RE.match(schema):
        raise SystemExit(f"ERROR: invalid schema name: {schema!r}")
    return schema


# ---------------------------------------------------------------------------
# Database URL — mirrors database.py so the two never drift
# ---------------------------------------------------------------------------
def _build_url() -> str:
    url = os.getenv("DATABASE_URL")
    if url:
        return url
    user = os.getenv("POSTGRES_USER", "postgres")
    password = os.getenv("POSTGRES_PASSWORD", "")
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_PORT", "5432")
    db = os.getenv("POSTGRES_DB", "ogera_crm")
    return f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{db}"


# ---------------------------------------------------------------------------
# Migration runners
# ---------------------------------------------------------------------------

def run_migrations_offline() -> None:
    """
    Offline mode: emit SQL to stdout instead of running against a live DB.
    Useful for reviewing what will be applied before touching the database.
    """
    schema = _get_schema()
    url = _build_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        # Keep alembic_version inside the tenant schema.
        version_table_schema=schema,
        include_schemas=False,
        # Emit SET search_path before the migration SQL.
        # In offline mode this is a comment hint only.
        process_revision_directives=None,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """
    Online mode: connect to PostgreSQL and run migrations directly.
    SET search_path is executed before any migration op.
    """
    schema = _get_schema()

    # Build the engine configuration from the INI file, overriding the URL.
    config.set_main_option("sqlalchemy.url", _build_url())
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        # Switch to the target schema before Alembic touches anything.
        connection.execute(text(f"SET search_path TO {schema}"))
        connection.commit()

        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            # Store alembic_version in the tenant schema (not public).
            version_table_schema=schema,
            include_schemas=False,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
