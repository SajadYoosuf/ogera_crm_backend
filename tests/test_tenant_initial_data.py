"""What a new company starts with (services/tenant_provisioning.py).

Runs the seed functions on their own empty SQLite database, so the shared test database (which
already has roles from tests/seed_data.py) does not hide what a fresh company gets."""
import pytest
from sqlalchemy import create_engine, func
from sqlalchemy.pool import StaticPool
from sqlmodel import Session

from models import LeadSource, LeadStatus, Role
from services.tenant_provisioning import (
    PROTECTED_ROLE_SLUGS,
    STANDARD_LEAD_SOURCES,
    STANDARD_LEAD_STATUSES,
    _seed_lead_sources,
    _seed_lead_statuses,
    _seed_roles,
)


@pytest.fixture()
def fresh_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    for table in (Role.__table__, LeadSource.__table__, LeadStatus.__table__):
        table.create(engine)
    with Session(engine) as db:
        yield db


def test_new_company_gets_only_the_standard_roles(fresh_db):
    _seed_roles(fresh_db)
    fresh_db.commit()
    rows = fresh_db.query(Role).all()
    assert {r.slug for r in rows} == {"admin", "manager", "sales_executive", "tele_caller"}
    assert {r.slug for r in rows if r.is_system} == {"admin", "manager"}
    assert PROTECTED_ROLE_SLUGS == {"admin", "manager"}


def test_new_company_gets_the_standard_lead_sources_and_statuses(fresh_db):
    _seed_lead_sources(fresh_db)
    _seed_lead_statuses(fresh_db)
    fresh_db.commit()
    assert fresh_db.query(func.count(LeadSource.id)).scalar() == len(STANDARD_LEAD_SOURCES) == 8
    assert fresh_db.query(func.count(LeadStatus.id)).scalar() == len(STANDARD_LEAD_STATUSES) == 9
    assert fresh_db.query(LeadStatus).filter(LeadStatus.slug == "new").one().sort_order == 0
    assert fresh_db.query(LeadSource).filter(LeadSource.slug == "field_visit").one().is_active == 1


def test_seeding_twice_adds_nothing_new(fresh_db):
    for _ in range(2):
        _seed_roles(fresh_db)
        _seed_lead_sources(fresh_db)
        _seed_lead_statuses(fresh_db)
    fresh_db.commit()
    assert fresh_db.query(func.count(Role.id)).scalar() == 4
    assert fresh_db.query(func.count(LeadSource.id)).scalar() == 8
    assert fresh_db.query(func.count(LeadStatus.id)).scalar() == 9
