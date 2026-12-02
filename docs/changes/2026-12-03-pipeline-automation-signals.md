# Pipeline Automation Signals — US-A1-01 & US-A2-02

**Date:** 2026-12-03
**Branch:** feat/sales-lifecycle-refactoring
**Spec:** docs/quotations-consumer-spec.md · Pipeline Automation Stories.md

---

## What changed

Two backend signals required by the Pipeline Automation Stories were missing from
the initial quotations build.

### US-A1-01 — `quotation_prompt` on stage move

| File | Change |
|---|---|
| `schemas/contact.py` | `ContactStageMoveResponse` gains `quotation_prompt: bool = False`. |
| `routes/contacts.py` | `POST /contacts/{id}/stage` sets `quotation_prompt=True` when `stage.slug == "quotation"`. Creates nothing — the frontend uses the flag to show "Create Quotation?" modal. |

Mirrors the existing `sale_prompt` pattern (BE-23) introduced in
`docs/changes/2026-12-01-pipeline-sale-prompt.md`.

### US-A2-02 — `sale_prompt` on quote accept

| File | Change |
|---|---|
| `schemas/quotation.py` | `QuotationResponse` gains `sale_prompt: bool = False`. |
| `routes/quotations.py` | `POST /quotations/{id}/accept` sets `sale_prompt=True` in the response after the contact moves to `won`. Same semantics as the manual Won move. |

The flag is `False` on all other transitions (send, reject, convert, list, get).

---

## Access / data impact

- No schema changes. No new tables or columns.
- `quotation_prompt` and `sale_prompt` are computed at response time — no DB write.

---

## Verification

- `tests/test_quotations_api.py` — `TestAcceptQuote.test_sent_to_accepted` asserts `sale_prompt=True`; `test_send_does_not_return_sale_prompt` asserts no prompt on send.
- `tests/test_sale_pipeline_prompt.py` — two new tests: `test_move_to_quotation_returns_quotation_prompt` and `test_move_to_non_quotation_stage_has_no_quotation_prompt`.
- Full run: **44 passed** (`test_quotations_api` + `test_sale_pipeline_prompt`), **67 passed** (`test_quotations_service` + `test_quotations_foundation`). 0 failures.
- Not run: full backend suite; no live DB changes made.

---

## Known issues / not done yet

- Frontend modal (`QuotationStagePrompt.tsx`) is not built yet — that is US-A1-02 / US-A2-01 / US-A2-03 (web side).
- `sale_prompt` on `QuotationResponse` defaults to `False` on GET/list responses; the frontend should not prompt from cached quote data, only from the POST /accept response.
