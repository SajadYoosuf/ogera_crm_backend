# Email templates — premium redesign

## What changed

**`mailer.py`**
- All three outgoing email templates (welcome credentials, password reset code, password changed notice) replaced with a branded HTML design: dark `#09152b` header, clean white body, card-styled credentials block, and a gray footer.
- Verbose onboarding copy ("why we built this CRM", walkthrough session offer) removed. Text is now concise and professional.
- `send_employee_credentials` gains an optional `company: str = ""` parameter shown in the email body as "added as [Role] at [Company] on Ogera CRM".
- Subject lines updated: *"Your Ogera CRM Account is Ready — Login Details Inside"*, *"Your Ogera CRM Password Reset Code"*, *"Security Notice: Your Ogera CRM Password Was Changed"*.
- Password reset code displayed at 36 px monospace in a centred card.
- Password changed notice includes an amber security-alert banner.

**`routes/employees.py`**
- Added `_tenant_name_for(db, schema)` helper that reads `public.tenants.name` for the current tenant.
- `create_employee` passes `company=_tenant_name_for(...)` to `send_employee_credentials`.

## Access / data impact

No schema changes. No role-access changes. Email content only.

## Verification

- `uv sync --frozen` — passed (102 packages, no changes)
- `python -c "import main"` — silent, no errors
- `pytest -x -v --tb=short` — 31 passed, 1 pre-existing failure (`test_field_visit_mobile_requires_gps_on_create`) confirmed failing before this change
- `py_compile mailer.py routes/employees.py` — no syntax errors

## Known issues

`tests/test_contact_creation_rules.py::test_field_visit_mobile_requires_gps_on_create` fails independently of this change (pre-existing, unrelated to mailer).
