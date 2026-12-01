# Contact list: product count and total per row

Web counterpart: [ogera_crm_web/docs/changes/2026-12-01-pipeline-mobile-product-totals.md](../../../ogera_crm_web/docs/changes/2026-12-01-pipeline-mobile-product-totals.md)

## What changed
- `schemas/contact.py`: `ContactListItem` has two new fields, `products_count` (int, default 0) and `products_total` (Decimal, default 0, sent as a string). Existing fields are unchanged.
- `routes/contacts.py`:
  - New helper `_product_totals(db, contact_ids)` runs one grouped query on `contact_products` for the page: count, and sum of `quantity × unit_price_snapshot` per contact.
  - `list_contacts` fills the two fields for each row. A contact with no products gets 0 and 0.
  - The sum uses the snapshot price, so later price changes do not alter it (same rule as the product lines).
- New test file `tests/test_contact_list_products.py`: a contact with two lines (including an offer-price snapshot) returns the right count and total, and a contact with no products returns 0.

## Access / data impact
- Read-only, and only on `GET /contacts`. It returns the same rows as before, plus the two fields. No migration, no writes.
- Staff who can list contacts see the totals. Product prices are already visible to them through `GET /contacts/{id}/products`, so no new data is exposed.

## Verification
- `pytest tests/test_contact_list_products.py tests/test_contact_list_stage.py`: 6 passed.
- `tests/test_contacts_module.py` and `tests/test_contact_types.py` fail (33 and 3 failures in this working tree). The same files fail on a clean checkout of HEAD (`2b24406`), with 43 failures in total, so these failures are not caused by this change. They come from older test fixtures (for example `POST /contacts` returns 422 "Lead source id is required").
- Not run against the live database.

## Known issues or not done yet
- One grouped query per list page. Fine for pages of up to 100 rows.
- This file, `routes/contacts.py` and `tests/` have other uncommitted work from earlier sessions (the staged timeline change and the `require_head` changes in `routes/contacts.py`). Commit only the hunks for this change: the `products_*` fields, `_product_totals`, the `Decimal` and `ContactProduct` imports, and the new test file.
