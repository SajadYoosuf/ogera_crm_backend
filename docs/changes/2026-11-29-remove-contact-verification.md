# Remove contact verified / unverified rule

Lead-to-contact conversion now covers the lead flow, so contacts no longer carry a verified or unverified status. This removes that rule from the backend. Web counterpart: [ogera_crm_web/docs/changes/2026-11-29-remove-contact-verification.md](../../../ogera_crm_web/docs/changes/2026-11-29-remove-contact-verification.md).

## What changed

- Deleted `verification.py` (`missing_fields()` and `verified_clause()`).
- `routes/contacts.py`: removed the `verified` list filter, and removed `is_verified` / `missing_fields` from the list, create, read and update responses. The export call passes `(contact, stage)` pairs only.
- `schemas/contact.py`: removed `is_verified` and `missing_fields` from `ContactListItem` and `ContactResponse`.
- `contact_export.py`: removed the "Verified" column from the export headers and rows.
- `contact_import.py`: removed the "contact will be unverified" warnings for missing name and district, and the `MISSING_DISTRICT` constant. Import itself is unchanged.
- `models/contact.py`: comment only.
- Tests: `tests/test_contact_verification_flow.py` replaced by `tests/test_contact_creation_rules.py`, keeping the create, GPS, product, sale and referral tests and dropping the verification ones. Verification assertions removed from `tests/test_contact_types.py` and `tests/test_mobile_api.py`.

The stage-change gate (409 with `missing_fields`) is not in the code on this branch, so nothing there changes. Its old test in `test_mobile_api.py` was removed as stale.

## Access / data impact

- API responses for contacts no longer include `is_verified` or `missing_fields`. Clients that read them will get nothing; the web app no longer reads them.
- `GET /contacts?verified=...` is removed. Passing it now has no effect (FastAPI ignores unknown query params).
- Contact CSV / XLSX / PDF export loses the "Verified" column.
- No schema or migration change. The status was computed on read, never stored.

## Verification

- `tests/test_contact_types.py` and `tests/test_contact_creation_rules.py` run: 13 passed in the same run as `tests/test_mobile_api.py` (23 failed in that run, see below).
- Not fixed and not caused by this change: `/products` returns 404 (the products router is not wired in `main.py`), and field-visit GPS rules are not enforced on this branch. Those tests were already failing and are kept as they were.
- `tests/test_contacts_module.py`, `tests/test_contact_import.py`, `tests/test_partner_types.py`, `tests/test_partner_stages.py` have 56 failing tests (404s on pipeline and partner-type routes, 422 vs 400). Not checked against a clean baseline: HEAD itself cannot import `tests/test_contacts_module.py` (`require_permission` missing from `auth.py`).
- No mobile testing, as the mobile app is not present.

## Known issues or not done yet

- Nothing committed yet.
- The failing tests above need their own fix; they are not part of this change.
