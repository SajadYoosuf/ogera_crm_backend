# Backend dead-code cleanup — 2026-11-28

## What changed

### Removed: `staff_locations` route + models
- Deleted `routes/staff_locations.py` (5 endpoints: POST/GET staff location, live view, history)
- Deleted `models/staff_location.py` (`StaffLocation` → `staff_locations` table)
- Deleted `models/staff_location_history.py` (`StaffLocationHistory` → `staff_location_history` table)
- Neither table exists in the live `ventino` schema; all 5 endpoints crashed with `relation "staff_locations" does not exist`
- Deregistered from `routes/__init__.py`, `models/__init__.py`, and `main.py`

### Removed: `services/permissions.py`
- Deleted the `can()` / `require_permission()` helper that was only adopted in 3 WhatsApp routes
- Reverted those 3 routes to the app-standard guards:
  - `routes/whatsapp_config.py` — 6 endpoints now use `require_admin_or_manager`
  - `routes/whatsapp_templates.py` — 7 endpoints now use `require_admin_or_manager`
  - `routes/whatsapp_inbox.py` — 4 endpoints now use `get_current_user` (inbox is accessible to all authenticated employees; access is filtered by `is_head()` downstream)
- Access behaviour is unchanged: only admins/managers could reach config/templates; any signed-in user could reach the inbox

### Removed: `db_diagnostics.py`
- 9-line dead file (`from routes.diagnostics import router; __all__ = ["router"]`)
- Nothing in the app imported from it

### Removed: `scripts/` top-level migration files (50+ files)
- All one-off MySQL-era migration `.sql` and `.py` files at the top level of `scripts/` deleted
- Includes orphaned sales/products migrations (`migrate_sales_table.sql`, `migrate_products_table.sql`, etc.) that reference a `sales` table that was never ported to the Python backend
- **Kept**: `scripts/seed.py`, `scripts/seed_demo.py`, `scripts/__init__.py`
- **Kept**: `scripts/migrations/` (numbered PostgreSQL schema migrations 002–006)
- **Kept**: `scripts/new_tenant/init_tenant_schema.sql` (required for tenant onboarding)

## Access / data impact

No live data touched. No schema changes. The removed routes were already non-functional (crashed on every call). The WhatsApp auth change uses the same underlying JWT-based identity; only the dependency used to verify it changed.

## Verification

- File deletions confirmed with `ls` after each removal
- No remaining import of `StaffLocation`, `StaffLocationHistory`, `staff_locations_router`, or `require_permission` from services
- Not tested against a running server (no local test database in this session)

## Known issues / not done yet

- `routes/diagnostics.py` still uses MySQL-only SQL (`SHOW TABLES`, `DATABASE()`) — it will error on PostgreSQL. Kept for now since it is registered as a router; fix or delete separately
- `DealerProfile` typed columns (`business_name`, `gstin`, etc.) are never written by the contact form — noted as dead schema, not removed
