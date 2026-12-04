"""
Analytics router.

ENDPOINTS:
    GET /analytics/performance?period=today|7d|30d|this_quarter|this_year|custom
                               &date_from=&date_to=&assigned_to=

ACCESS:
    Head (admin, manager) only. Returns the full-team performance view shaped for the Performance
    Dashboard. Non-head employees receive 403.
"""
import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from auth import get_current_user, get_tenant_db
from models.employee import Employee
from services.dashboard_service import build_performance, resolve_period
from services.lead_access import is_head

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/performance", summary="Head-only performance analytics")
def analytics_performance(
    period: Literal["today", "7d", "30d", "this_quarter", "this_year", "custom"] = Query("30d"),
    date_from: datetime.date | None = Query(None, description="IST date, with period=custom"),
    date_to: datetime.date | None = Query(None, description="IST date, with period=custom"),
    assigned_to: int | None = Query(None, description="Drill into one employee's numbers"),
    db: Session = Depends(get_tenant_db),
    current_user: Employee = Depends(get_current_user),
):
    if not is_head(current_user):
        raise HTTPException(403, detail="Performance analytics is for admin and manager only")
    return build_performance(db, current_user, resolve_period(period, date_from, date_to), assigned_to)
