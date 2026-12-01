"""
Tenant provisioning — creates a new company in one database transaction.

What one call does (PostgreSQL):
  1. Checks the company name and the owner's email are free.
  2. Inserts public.tenants (the registry row) and public.tenant_profiles (the category).
  3. CREATE SCHEMA <schema_name>, then SET LOCAL search_path to it, so the tenant tables
     are created inside that schema.
  4. Creates every tenant table (the models with no explicit schema).
  5. Seeds the starting values every company needs: roles, lead sources, lead statuses,
     dropdown options and pipeline stages. Branches are NOT seeded; each company adds its own
     in Settings.
  6. Creates the owner as an active admin employee and registers the email in
     public.employee_tenant_map, so the owner can log in.
  7. Commits once. Any failure rolls everything back, so no half-built company is left.

Only this file decides what a new company starts with. Nothing here copies another company's rows.

SQLite (tests only) has no schemas: step 3 is skipped and the tables already exist.
"""
import logging
import re

from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlmodel import Session, SQLModel

import settings_catalog

from auth import get_password_hash
from database import DATABASE_URL, _validate_schema_name, engine
from models import Employee, EmployeeLookup, LeadSource, LeadStatus, Role, Tenant, TenantProfile
from schemas.platform_tenant import TenantCreate

logger = logging.getLogger(__name__)

_ADMIN_MODULES = (
    "team", "leads", "company", "contacts", "settings", "employees", "integrations",
    "lead_statuses", "whatsapp_settings",
)
_NO_ACCESS = {m: "" for m in _ADMIN_MODULES}

# Roles that can never be deleted or deactivated. Enforced in routes/roles.py.
PROTECTED_ROLE_SLUGS = frozenset({"admin", "manager"})

# Minimal starting roles. Nothing here is copied from another company.
#   admin     — has every permission implicitly (services/permissions.can), so its row stores none.
#   manager   — head role; starts with crud on the core modules and every manager-grantable feature.
#   sales_executive, tele_caller — staff roles with narrow lead/contact access.
# Everything else (what each role may do, feature switches, new roles) is changed in Settings.
# Each tuple is (name, crud permissions, see_all_records). Feature switches are set below.
STANDARD_ROLES: dict[str, tuple[str, dict, bool]] = {
    "admin": ("Admin", {}, True),
    "manager": ("Manager", {}, True),
    "sales_executive": ("Sales Executive", {**_NO_ACCESS, "leads": "cru", "contacts": "cru"}, False),
    "tele_caller": ("Tele Caller", {**_NO_ACCESS, "leads": "cr", "contacts": "r"}, False),
}


# Lead sources every company starts with (name, slug). slug "field_visit" is locked in settings_catalog.
STANDARD_LEAD_SOURCES: list[tuple[str, str]] = [
    ("Walk-in", "walk_in"),
    ("Referral", "referral"),
    ("Meta Ads", "meta_ads"),
    ("Website", "website"),
    ("WhatsApp", "whatsapp"),
    ("JustDial", "justdial"),
    ("GMB", "gmb"),
    ("Field Visit", "field_visit"),
]

# Lead statuses every company starts with (slug, name, sort_order). "new" is locked; "converted" is
# not a row (it is set by the convert action). Companies can rename, reorder or add statuses in Settings.
STANDARD_LEAD_STATUSES: list[tuple[str, str, int]] = [
    ("new", "New", 0),
    ("attempt_to_contact", "Attempt to Contact", 1),
    ("contact_in_future", "Contact in Future", 2),
    ("contacted", "Contacted", 3),
    ("junk_lead", "Junk Lead", 4),
    ("not_contacted", "Not Contacted", 5),
    ("lost_lead", "Lost Lead", 6),
    ("pre_qualified", "Pre-Qualified", 7),
    ("not_qualified", "Not Qualified", 8),
]

_RESERVED_SCHEMAS = {"public", "information_schema"}


class TenantConflict(Exception):
    """The company name or owner email is already in use (the route answers 409)."""


def schema_name_for(name: str) -> str:
    """Turn a company name into a PostgreSQL schema name, e.g. 'Acme Corp!' -> 'acme_corp'.

    Raises ValueError when nothing usable is left (e.g. a name made only of symbols).
    """
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    if slug[:1].isdigit() or slug in _RESERVED_SCHEMAS or slug.startswith("pg_"):
        slug = f"co_{slug}"
    slug = slug[:63].strip("_")
    if not slug or not slug[0].isalpha():
        raise ValueError("Use letters or digits in the company name")
    return _validate_schema_name(slug)


def _ensure_free(db: Session, name: str, schema: str, owner_email: str) -> None:
    taken_name = db.scalar(
        select(Tenant.id).where(or_(func.lower(Tenant.name) == name.lower(), Tenant.schema_name == schema))
    )
    if taken_name is not None:
        raise TenantConflict("A company with this name already exists")
    if db.scalar(select(EmployeeLookup.email).where(EmployeeLookup.email == owner_email)) is not None:
        raise TenantConflict("This owner email is already used by another company or employee")


def _seed_roles(db: Session) -> None:
    for slug, (label, permissions, see_all) in STANDARD_ROLES.items():
        if db.scalar(select(Role.id).where(Role.slug == slug)) is None:
            db.add(Role(slug=slug, name=label,
                        permissions=permissions,
                        see_all_records=see_all,
                        is_system=1 if slug in PROTECTED_ROLE_SLUGS else 0))
    db.flush()


def _seed_lead_sources(db: Session) -> None:
    for name, slug in STANDARD_LEAD_SOURCES:
        if db.scalar(select(LeadSource.id).where(LeadSource.slug == slug)) is None:
            db.add(LeadSource(name=name, slug=slug, is_active=1))
    db.flush()


def _seed_lead_statuses(db: Session) -> None:
    for slug, name, sort_order in STANDARD_LEAD_STATUSES:
        if db.scalar(select(LeadStatus.id).where(LeadStatus.slug == slug)) is None:
            db.add(LeadStatus(slug=slug, name=name, sort_order=sort_order, is_active=True))
    db.flush()


def create_tenant(data: TenantCreate) -> dict:
    """Create the company and its owner. Returns the fields the response needs.

    Raises TenantConflict for a taken name or email, ValueError for a name that cannot become a schema.
    """
    schema = schema_name_for(data.name)
    owner_phone = data.owner_phone

    with Session(engine, expire_on_commit=False) as db:
        _ensure_free(db, data.name, schema, data.owner_email)
        try:
            tenant = Tenant(name=data.name, schema_name=schema, status="active")
            db.add(tenant)
            db.flush()  # gives tenant.id
            db.add(TenantProfile(tenant_id=tenant.id, category=data.category))

            if not DATABASE_URL.startswith("sqlite"):
                # schema is validated by schema_name_for(), so building the SQL string is safe.
                db.execute(text(f"CREATE SCHEMA {schema}"))
                db.execute(text(f"SET LOCAL search_path TO {schema}"))

            # Only the tenant tables: the public ones (tenants, tenant_api_keys, employee_tenant_map,
            # tenant_profiles) have an explicit schema and already exist.
            tenant_tables = [t for t in SQLModel.metadata.sorted_tables if t.schema is None]
            SQLModel.metadata.create_all(db.connection(), tables=tenant_tables)

            _seed_roles(db)
            _seed_lead_sources(db)
            _seed_lead_statuses(db)
            admin_role = db.scalar(select(Role).where(Role.slug == "admin"))
            db.add(Employee(
                name=data.owner_name,
                email=data.owner_email,
                password_hash=get_password_hash(data.owner_password),
                role_id=admin_role.id,
                phone=owner_phone,
            ))
            db.flush()
            db.add(EmployeeLookup(email=data.owner_email, tenant_id=tenant.id))

            settings_catalog.seed_defaults(db, commit=False)
            db.commit()
        except (IntegrityError, ProgrammingError) as exc:
            db.rollback()
            logger.warning("Tenant creation for %r rolled back: %s", schema, exc.orig if hasattr(exc, "orig") else exc)
            raise TenantConflict(
                "Could not create the company. The name, schema or email was just taken; try again with different values"
            )

        return {
            "tenant_id": tenant.id,
            "name": tenant.name,
            "category": data.category,
            "schema_name": schema,
            "owner_name": data.owner_name,
            "owner_email": data.owner_email,
            "owner_phone": owner_phone,
        }
