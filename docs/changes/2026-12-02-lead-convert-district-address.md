# Lead conversion: district, address, name, phone, contact_type overrides

## What changed

**Files:** `schemas/lead.py`, `services/lead_service.py`, `routes/leads.py`

### `schemas/lead.py`
Added `ConvertLeadRequest` — a new Pydantic request body schema for
`POST /leads/{id}/convert`. All fields are optional:

| Field | Type | Notes |
|---|---|---|
| `contact_type` | `"consumer" \| "partner"` | Default: `"consumer"` |
| `name` | `str \| None` | Overrides the lead's first+last name |
| `phone` | `str \| None` | Overrides the lead's phone; phone_key recomputed |
| `address` | `str \| None` | Overrides the lead's address field |
| `district` | `str \| None` | Leads have no district column — this is the only way |

### `services/lead_service.py`
Updated `convert_lead()` signature to accept
`contact_type`, `name_override`, `phone_override`, `address_override`, `district`.

Behaviour:
- **name**: form override when non-empty; falls back to `first_name + last_name` from lead
- **phone / phone_key**: form override when non-empty; falls back to lead phone
- **address**: form override when non-empty; falls back to lead address
- **district**: set from form (always, since leads have no district); `None` = no district
- **contact_type**: from form (`"consumer"` or `"partner"`)

Duplicate detection now uses the **final phone** (after override), not just the lead phone.

### `routes/leads.py`
- Imported `ConvertLeadRequest`
- Route signature: added `body: ConvertLeadRequest = None` parameter
- Passes all override fields to `lead_svc.convert_lead()`

## Access / data impact

No schema migration required — the `district` and `address` columns already exist on
the `contacts` table. `contact_type` already supports `"partner"` values.
Existing converted contacts are unaffected (district remains `null` for pre-fix conversions).

## Verification

- Reviewed all code paths; no test suite run against live DB (follows the CLAUDE.md caution).
- Backend type-checks cleanly (no new imports beyond existing project dependencies).
- Frontend already sends `{ contact_type, name, phone, address, district }` in the convert body
  (`useLeadConvert.ts` → `confirm()`); no frontend changes needed.

## Known issues / not done yet

- Existing converted contacts that were created before this fix will still show `district: null`.
  They can be edited manually via the contact edit form.
- If `phone_override` conflicts with an existing contact's phone, the duplicate-link path runs
  (the existing contact is linked, not a new one created) — same as before.
