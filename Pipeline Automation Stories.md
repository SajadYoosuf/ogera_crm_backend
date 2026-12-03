Ogera CRM · Pipeline Automations

# Quotation → Won → Sale

Two triggered prompts that close the gap between a pipeline stage move and the next action staff need to take.

Lead → Contact → Quotation → popup → Quote sent → accept → Won → popup → Sale

## Automation 1 — Quotation stage reached

Not built

US-A1-01

Backend signals "quotation needed" on Quotation stage move

As a system, when a contact is moved to the Quotation stage, the stage-move response includes a flag so the frontend knows to prompt for a new quotation.

Backend

Files: schemas/contact.py routes/contacts.py or contact_products.py services/quote_access.py tests/

US-A1-02

Frontend shows "Create Quotation?" modal when contact enters Quotation

As a staff member, when I move a contact to Quotation, a prompt appears so I can jump straight to drafting a quote without navigating manually.

Frontend

Files: features/contacts/api/contacts.ts features/contacts/components/QuotationStagePrompt.tsx Pipeline board / stage-move handler tests/

Automation 2

## Automation 2 — Won stage & quote accepted → Create Sale

Partial

✓

**Already built (Dec 1 · BE-23):** Moving a contact manually to *Won* via `POST /contacts/{id}/stage` returns `sale_prompt: true`. The frontend must already handle this — if not, it is US-A2-01 below.

US-A2-01

Frontend shows "Create Sale?" prompt when contact is manually moved to Won

As a staff member, when I drag a contact to Won on the pipeline board, a prompt appears offering to create a sale — same flow already built on the backend.

Frontend

Files: features/contacts/components/WonSalePrompt.tsx Pipeline board / stage-move handler

US-A2-02

Backend: quote accept triggers "Won" and returns a `sale_prompt` signal

As a system, when staff marks a quotation Accepted, the contact auto-moves to Won and the response signals that a sale should be created — same semantics as the manual Won move.

Backend

Files: routes/quotations.py services/quote_service.py schemas/quotation.py tests/test_quotations_api.py

US-A2-03

Frontend shows "Create Sale?" prompt when a quotation is accepted

As a staff member, when I mark a quotation as Accepted, the contact moves to Won and I'm immediately prompted to convert the quote to a sale — no extra navigation needed.

Frontend

Files: features/quotations/api/quotations.ts features/quotations/hooks/useQuoteActions.ts features/quotations/components/QuotationDetail.tsx features/contacts/components/WonSalePrompt.tsx tests/