# Performance Analytics — Backend (B1 + B2)

**Date:** 2026-12-04
**Branch:** refactor/backend
**Counterpart web note:** `ogera_crm_web/docs/changes/2026-12-04-performance-dashboard-frontend.md`

## What changed

### B1 — Quarter and year period presets (`services/dashboard_service.py`)
- `resolve_period()` now accepts `"this_quarter"` (calendar quarter start → today) and `"this_year"` (Jan 1 → today) in addition to the existing `today|7d|30d|custom`.
- Both route through the same `Period` dataclass, so all existing helpers work unchanged.
- `_activity()` return dict gains `"trend_days_per_point"` (the bucket size from `_buckets()`), previously only computed locally inside that function.

### B2 — `GET /analytics/performance` endpoint (`routes/analytics.py`)
New route accessible only to heads (admin, manager):
```
GET /api/v1/analytics/performance
  ?period=today|7d|30d|this_quarter|this_year|custom
  &date_from=   (ISO date, custom only)
  &date_to=     (ISO date, custom only)
  &assigned_to= (employee id, drill-down to one employee)
```
Returns a `PerformanceData`-shaped JSON the web frontend consumes directly — no client-side reshape:
- `employee.kpis` — total team conversions, calls, connect rate, overdue follow-ups.
- `employee.team` — per-employee rows (null when `assigned_to` is set).
- `employee.activity_breakdown` — same `by_type` list the dashboard uses.
- `business.kpis` — new leads, converted, conversion rate, total contacts.
- `business.funnel` — lead statuses in display order.
- `business.sources` — lead sources with volume + converted counts.
- `business.trend` — activity by day/week with calls column.
- `business.pipelines` — contact pipelines by type, stages stripped of head-only fields.

New `build_performance()` function added to `services/dashboard_service.py`. It calls the same private helpers as `build_summary()` and packages their output in the new shape; no new SQL queries.

### Router wiring
- `routes/analytics.py` added.
- `routes/__init__.py` exports `analytics_router`.
- `main.py` imports `analytics_router`.

## Access / data impact

- 403 for any non-head employee (enforced in the route via `is_head()`).
- Read-only: no writes, no schema changes, no migrations.
- Calls the live database (same session as `/dashboard/summary`).

## Verification

- Not tested against the live server in this session (no local backend environment active).
- Logic reuses helpers that are exercised by `/dashboard/summary` on every page load.
- Python syntax visually reviewed; no test suite exists yet.

## Known issues / not done yet

- No unit tests (the backend has no test suite yet — `pytest` is installed but no test files exist).
- `custom` period on the new route works but the web UI does not expose a date-range picker on the
  Performance page (deferred UI task).
- Assigned-to drill-down returns `team: null`; the leaderboard is hidden client-side. A richer
  per-employee view may follow once the data model is clearer.
