# Consumer Quotation Feature — Full Spec

**Date:** 2026-12-02  
**Status:** Design — not yet built  
**Scope:** Consumer contacts only. Dealer quotation is deferred.

---

## 1. What this feature does

A staff member creates a price quote for a consumer contact while they are
in the **Quotation** pipeline stage (the quote has been sent and the contact is waiting for a reply). The quote lists products (from the
contact's existing product list), their quantities, unit prices, and
discounts. The staff member shares it with the customer (PDF via WhatsApp
or in person). The customer responds — accepted or rejected — and the staff
member records that outcome. An accepted quote auto-moves the contact to
**Won** and the staff member then converts it to a sale.

---

## 2. Pipeline stage moves

| Event | Contact stage |
|---|---|
| Contact moved into `quotation` stage | Popup "Create a quote?" — no stage change |
| Quote created (draft) | `quotation` — no change |
| Quote marked Sent | `quotation` — no change (3-day follow-up clock runs) |
| Quote marked Accepted | → **`won`** (automatic) |
| Quote marked Rejected | → **`negotiation`** (automatic, price talks continue) |
| Quote expires (`valid_until` passed, status = Sent) | `quotation` — no stage change |
| Sale created from accepted quote | stays `won` |

**Note:** `won` can exist before a sale exists (accepted quote not yet
converted). Reports that count `won` will include accepted-but-unsold
contacts. This is acceptable for MVP; a "won, no sale" report filter can be
added later.

---

## 3. Role matrix

| Action | Staff | Manager | Admin |
|---|---|---|---|
| Create a draft quote | own contacts only¹ | any contact | any contact |
| Edit a draft quote | own drafts only | any draft | any draft |
| Mark as Sent | own drafts only | any draft | any draft |
| Mark Accepted / Rejected | own sent quotes | any sent quote | any sent quote |
| Convert accepted quote to sale | own accepted quotes | any accepted quote | any accepted quote |
| View quote list | own + assigned contacts | all | all |
| View quote detail | own + assigned contacts | all | all |
| Delete a draft (soft) | own drafts only | any draft | any draft |

¹ "own contacts" = contact is assigned to this employee via `contact_assignment`,
  or this employee created the quote.  `branch_id` is not required.

---

## 4. Database schema

### 4a. Quote number sequence (new table)

```sql
-- One row per tenant per year. Allocates QT-YYYY-NNNN numbers.
CREATE TABLE quote_sequences (
    id        BIGSERIAL PRIMARY KEY,
    year      INT  NOT NULL,
    last_seq  INT  NOT NULL DEFAULT 0,
    UNIQUE (year)
);
```

### 4b. Quotations

```sql
CREATE TABLE quotations (
    id              BIGSERIAL PRIMARY KEY,
    quote_no        VARCHAR(32)  UNIQUE NOT NULL,   -- QT-2024-0001
    contact_id      BIGINT       NOT NULL REFERENCES contacts(id),
    lead_id         BIGINT       REFERENCES leads(id),   -- nullable
    created_by      BIGINT       NOT NULL REFERENCES employees(id),
    updated_by      BIGINT       REFERENCES employees(id),

    -- Status: draft | sent | accepted | rejected | expired
    status          VARCHAR(16)  NOT NULL DEFAULT 'draft'
                    CHECK (status IN ('draft','sent','accepted','rejected','expired')),

    valid_until     DATE,                -- null = no expiry
    notes           TEXT,
    reject_reason   TEXT,                -- required when status = rejected

    -- Money (Decimal, never float)
    subtotal        NUMERIC(12,2) NOT NULL DEFAULT 0,
    discount_total  NUMERIC(12,2) NOT NULL DEFAULT 0,
    total_amount    NUMERIC(12,2) NOT NULL DEFAULT 0,

    -- Timestamps for each lifecycle event
    sent_at         TIMESTAMPTZ,
    accepted_at     TIMESTAMPTZ,
    rejected_at     TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ,

    -- When an accepted quote is converted, record the sale
    sale_id         BIGINT       REFERENCES sales(id),

    CHECK (status <> 'rejected' OR
           (reject_reason IS NOT NULL AND length(trim(reject_reason)) > 0))
);

CREATE INDEX idx_quotations_contact_id  ON quotations(contact_id);
CREATE INDEX idx_quotations_created_by  ON quotations(created_by);
CREATE INDEX idx_quotations_status      ON quotations(status);
CREATE INDEX idx_quotations_contact_status ON quotations(contact_id, status);
```

### 4c. Quotation items

```sql
CREATE TABLE quotation_items (
    id              BIGSERIAL PRIMARY KEY,
    quotation_id    BIGINT       NOT NULL REFERENCES quotations(id) ON DELETE CASCADE,

    -- Snapshots (same pattern as sale_items)
    product_id      BIGINT       REFERENCES products(id),   -- nullable if product deleted
    product_name    VARCHAR(120) NOT NULL,
    quantity        NUMERIC(12,2) NOT NULL
                    CHECK (quantity > 0),
    unit_price      NUMERIC(12,2) NOT NULL
                    CHECK (unit_price >= 0),
    discount        NUMERIC(12,2) NOT NULL DEFAULT 0
                    CHECK (discount >= 0),
    line_total      NUMERIC(12,2) NOT NULL
                    CHECK (line_total >= 0),
    sort_order      INT NOT NULL DEFAULT 0,

    CONSTRAINT ck_quotation_items_line_total
        CHECK (line_total = ROUND(quantity * unit_price - discount, 2))
);

CREATE INDEX idx_quotation_items_quotation_id ON quotation_items(quotation_id);
```

### 4d. Item source

Quote items are populated by pre-loading the contact's `contact_products`
rows (product_name snapshot + unit_price_snapshot from that table). Staff
can then adjust quantity, unit_price, and line discount before saving.
Items added to the quote are **independent snapshots** — editing the quote
later does not touch the contact product list.

---

## 5. Backend — API endpoints

All routes under `/api/v1/quotations`. No tenant in the path: the tenant comes from the JWT `tenant` claim, and `get_tenant_db` switches to that tenant's schema.  
Auth: `Depends(get_current_user)` + `Depends(get_tenant_db)` on every route.  
Access helper: `services/quote_access.py` (mirrors `sales_access.py`).

```
POST   /quotations                       Create draft (staff: own contacts only)
GET    /quotations                       List quotes (staff: own+assigned; manager/admin: all)
GET    /quotations/{id}                  Get one quote with items
PATCH  /quotations/{id}                  Edit draft (items, notes, valid_until, prices)
DELETE /quotations/{id}                  Soft-delete a draft (sets status = deleted)

POST   /quotations/{id}/send             Mark as Sent (sets sent_at)
POST   /quotations/{id}/accept           Mark as Accepted → auto-move contact to won
POST   /quotations/{id}/reject           Mark as Rejected + reject_reason → auto-move to negotiation
POST   /quotations/{id}/convert-to-sale  Create a Sale from an accepted quote
GET    /quotations/{id}/pdf              Stream PDF bytes (Content-Type: application/pdf)
```

**Services needed:**
- `services/quote_service.py` — CRUD, status transitions, money calculation
- `services/quote_access.py` — visibility rules (creator or assigned)
- `services/quote_number.py` — allocate QT-YYYY-NNNN via `quote_sequences`
- `services/quote_pdf.py` — build PDF bytes (server-side, see §8)

**Stage move logic (in `quote_service.py`):**
```python
def accept_quote(quote_id, employee, db):
    quote = _get_or_403(quote_id, employee, db)
    assert quote.status == 'sent'
    quote.status = 'accepted'
    quote.accepted_at = datetime.now(UTC)
    _move_contact_stage(quote.contact_id, 'won', employee.id, db)
    db.commit()

def reject_quote(quote_id, reason, employee, db):
    quote = _get_or_403(quote_id, employee, db)
    assert quote.status == 'sent'
    quote.status = 'rejected'
    quote.reject_reason = reason
    quote.rejected_at = datetime.now(UTC)
    _move_contact_stage(quote.contact_id, 'negotiation', employee.id, db)
    db.commit()
```

**Convert to sale (in `quote_service.py`):**
- Creates a `Sale` with `source='pipeline'`, items copied from quotation items.
- Sets `quotation.sale_id = sale.id`.
- Does NOT move the contact stage (already `won`).

**Expiry** is derived at read time: if `status == 'sent'` and `valid_until < today`, the
response returns `status = 'expired'`. A nightly background job (or on-read check)
can update the DB row; for MVP, derive it on read.

---

## 6. Backend — schemas (Pydantic)

```python
class QuotationItemCreate(BaseModel):
    product_id: int | None = None
    product_name: str
    quantity: Decimal
    unit_price: Decimal
    discount: Decimal = Decimal("0")

class QuotationCreate(BaseModel):
    contact_id: int
    lead_id: int | None = None
    items: list[QuotationItemCreate]
    notes: str | None = None
    valid_until: date | None = None

class QuotationUpdate(BaseModel):
    items: list[QuotationItemCreate] | None = None
    notes: str | None = None
    valid_until: date | None = None

class QuotationReject(BaseModel):
    reject_reason: str

class QuotationItemResponse(BaseModel):
    id: int
    product_id: int | None
    product_name: str
    quantity: Decimal
    unit_price: Decimal
    discount: Decimal
    line_total: Decimal
    sort_order: int

class QuotationResponse(BaseModel):
    id: int
    quote_no: str
    contact_id: int
    contact_name: str            # joined
    lead_id: int | None
    created_by: int
    created_by_name: str         # joined
    status: str                  # may be 'expired' even if DB says 'sent'
    valid_until: date | None
    notes: str | None
    reject_reason: str | None
    subtotal: Decimal
    discount_total: Decimal
    total_amount: Decimal
    sent_at: datetime | None
    accepted_at: datetime | None
    rejected_at: datetime | None
    created_at: datetime
    sale_id: int | None
    items: list[QuotationItemResponse]
```

---

## 7. Frontend — pages and routes

All under `src/app/dashboard/contacts/[id]/quotations/` and a standalone list.

```
/dashboard/quotations                    All-quotes list (manager/admin + staff own)
/dashboard/contacts/[id]/quotations      Per-contact quote list (tab on contact detail)
/dashboard/contacts/[id]/quotations/new  Create quote (pre-loads contact products)
/dashboard/contacts/[id]/quotations/[qid] Quote detail + actions
```

Feature module: `src/features/quotations/`
```
api/
  quotations.ts          apiCall wrappers for all endpoints
hooks/
  useQuotations.ts       list + pagination
  useQuotation.ts        single quote
  useCreateQuotation.ts  form submit
  useQuoteActions.ts     send / accept / reject / convert
components/
  QuotationList.tsx      table with status badge, actions
  QuotationForm.tsx      create/edit form with line-item editor
  QuotationDetail.tsx    read-only detail view
  QuoteStatusBadge.tsx   color-coded pill
  QuoteLineItems.tsx     editable or read-only line item table
  QuotePDFDownload.tsx   button that hits /pdf endpoint and triggers download
```

---

## 8. PDF generation — package recommendation

### Recommended: `@react-pdf/renderer` (v3)

**Why:**  
- Runs server-side in a Next.js App Route handler — no browser required.  
- Outputs a real PDF (not a screenshot of HTML).  
- Uses a React-like component API, so the template stays in TSX.  
- Actively maintained, 14k+ stars.

**Install:**
```bash
npm install @react-pdf/renderer
```

**Usage pattern** (API route in Next.js App Router):
```ts
// src/app/api/quotations/[id]/pdf/route.ts
import { renderToBuffer } from '@react-pdf/renderer';
import { QuotePDFDocument } from '@/features/quotations/pdf/QuotePDFDocument';

export async function GET(req, { params }) {
  const quote = await fetchQuote(params.id);           // server-side fetch
  const pdfBytes = await renderToBuffer(<QuotePDFDocument quote={quote} />);
  return new Response(pdfBytes, {
    headers: {
      'Content-Type': 'application/pdf',
      'Content-Disposition': `inline; filename="quote-${quote.quote_no}.pdf"`,
    },
  });
}
```

**PDF template structure** (`src/features/quotations/pdf/QuotePDFDocument.tsx`):
```tsx
import { Document, Page, Text, View, StyleSheet } from '@react-pdf/renderer';

// Header: company name + logo (from tenant profile)
// Quote meta: quote_no, date, valid_until, contact name
// Line items table: product_name | qty | unit_price | discount | line_total
// Totals block: subtotal, discount_total, total_amount
// Footer: notes, terms
```

**Alternative if you want client-side only:** `jsPDF` + `html2canvas` — renders
the visible DOM to a canvas then converts to PDF. Easier to set up but
quality is lower (rasterised text, not selectable) and file size is larger.
Not recommended for a document the customer reads.

---

## 9. User stories — end to end

### US-Q01 · Staff creates a draft quote at Quotation

**Actor:** Staff  
**Precondition:** Contact is in `quotation` stage (or `negotiation` after a rejection). Contact has at least one product in their product list.

1. Staff opens the contact detail → Quotations tab → **New Quote**.
2. The form pre-loads all `contact_products` for this contact as line items (product_name from snapshot, unit_price from `unit_price_snapshot`).
3. Staff adjusts quantities and per-line discounts. Totals recalculate in real time.
4. Staff optionally sets **Valid Until** date and adds notes.
5. Staff clicks **Save Draft**.
6. Backend: creates `quotations` row (status=`draft`), creates `quotation_items` rows, allocates quote number (QT-YYYY-NNNN), returns the full quote.
7. Frontend: redirects to quote detail. Status badge shows **Draft**.

---

### US-Q02 · Staff edits a draft before sending

**Actor:** Staff (creator) or Manager/Admin  
**Precondition:** Quote is in `draft`.

1. Staff opens quote detail → **Edit**.
2. Staff can change items, prices, discounts, notes, valid_until.
3. Staff saves. Backend replaces all `quotation_items` rows and recalculates totals.

---

### US-Q03 · Staff marks quote as Sent

**Actor:** Staff (creator) or Manager/Admin  
**Precondition:** Quote is `draft`.

1. Staff clicks **Mark as Sent** on the quote detail.
2. Backend: sets `status=sent`, `sent_at=now()`.
3. Staff downloads the PDF → **Download PDF** button fetches `/quotations/{id}/pdf`.
4. Staff shares the PDF with the customer via WhatsApp (manual for MVP).
5. Contact stage stays `quotation`.

---

### US-Q04 · Customer accepts — staff marks Accepted

**Actor:** Staff (quote creator or assigned) or Manager/Admin  
**Precondition:** Quote is `sent`.

1. Customer verbally or via WhatsApp confirms they accept the quote.
2. Staff opens quote → **Mark Accepted**.
3. Backend:
   - Sets `status=accepted`, `accepted_at=now()`.
   - Calls `_move_contact_stage(contact_id, 'won', employee.id, db)`.
   - Logs the stage move in `lead_stage_log`.
4. Frontend: shows success toast "Quote accepted. Contact moved to Won."
5. Status badge changes to **Accepted**.

---

### US-Q05 · Customer rejects — staff marks Rejected

**Actor:** Staff or Manager/Admin  
**Precondition:** Quote is `sent`.

1. Customer declines (price too high, changed mind, etc.).
2. Staff opens quote → **Mark Rejected** → enters reject reason in dialog.
3. Backend:
   - Sets `status=rejected`, `reject_reason`, `rejected_at=now()`.
   - Calls `_move_contact_stage(contact_id, 'negotiation', employee.id, db)`.
4. Frontend: toast "Quote rejected. Contact returned to Negotiation."
5. Staff can open a new draft quote with revised pricing (US-Q01 repeats).

---

### US-Q06 · Quote expires automatically

**Actor:** System (derived)  
**Precondition:** Quote is `sent` and today > `valid_until`.

1. Staff or manager opens the quote. The backend sees `status=sent` and `valid_until < today`.
2. Response includes `status='expired'`.
3. Frontend shows **Expired** badge. No stage change.
4. Staff can create a new draft if the contact is still interested.

---

### US-Q07 · Staff converts accepted quote to sale

**Actor:** Staff (creator) or Manager/Admin  
**Precondition:** Quote is `accepted` and `sale_id` is null.

1. Staff opens the accepted quote → **Convert to Sale**.
2. Backend (`POST /quotations/{id}/convert-to-sale`):
   - Allocates a `sale_no` via `sale_sequences`.
   - Creates a `Sale` row (`source='pipeline'`, `contact_id`, `lead_id`, `branch_id` from creator's branch or null).
   - Creates `SaleItem` rows mirroring `quotation_items`.
   - Sets `quotation.sale_id = sale.id`.
3. Frontend: redirects to the new sale detail. Toast "Sale created from quote."
4. Contact remains in `won`. Normal sale flow (payments, delivery status) continues.

---

### US-Q08 · Manager views all quotes

**Actor:** Manager / Admin  
**Precondition:** Logged in.

1. Manager opens **Quotations** in the sidebar.
2. Backend `GET /quotations` with no filter returns all quotes across all contacts.
3. Manager can filter by status, date range, created-by employee.
4. Manager can open any quote, mark accepted/rejected, or convert.

---

### US-Q09 · Staff views own quotes

**Actor:** Staff  
1. Staff opens **Quotations** (or opens a contact → Quotations tab).
2. Backend filters to quotes where `created_by = employee.id` OR `contact_id IN (assigned contacts)`.
3. Staff can only act on their own quotes.

---

## 10. Access service (`services/quote_access.py`)

```python
def can_view(quote, employee) -> bool:
    if employee.role in ('admin', 'manager'):
        return True
    if quote.created_by == employee.id:
        return True
    # check contact_assignment
    return is_assigned(quote.contact_id, employee.id, db)

def can_edit(quote, employee) -> bool:
    if quote.status != 'draft':
        return False
    return can_view(quote, employee)

def can_act(quote, employee) -> bool:
    # send / accept / reject / convert
    return can_view(quote, employee)
```

---

## 11. Frontend form — line item editor

The `QuoteLineItems` component:
- Renders a table with columns: Product, Qty, Unit Price, Discount, Line Total.
- Each row has a product autocomplete (search `contact_products` for this contact).
- When a product is selected, Qty and Unit Price pre-fill from `contact_product.unit_price_snapshot`.
- Line total = `(qty × unit_price) - discount`, recalculated on every change.
- Staff can add free-text product names (no product_id) for custom items.
- Subtotal, discount_total, total_amount shown at the bottom, updated live.

---

## 12. Frontend — quote status badge colors

| Status | Color |
|---|---|
| draft | gray |
| sent | blue |
| accepted | green |
| rejected | red |
| expired | amber/orange |

Use existing token conventions from `tokens.json`.

---

## 13. What is NOT in MVP

- WhatsApp PDF send button (staff shares PDF manually for now).
- Quote revisions / version history.
- Quote approval workflow (manager must approve before sending).
- Dealer quotation (payment terms, Net-30, trade pricing).
- Quote templates.
- Quote expiry background job (derived on read for MVP).
- Email delivery.

---

## 14. Files to create

### Backend (`ogera_crm_backend-leads/`)
```
models/quotation.py
models/quotation_item.py
models/quote_sequence.py
schemas/quotation.py
services/quote_service.py
services/quote_access.py
services/quote_number.py
services/quote_pdf.py          (PDF bytes, library TBD — reportlab or weasyprint)
routes/quotations.py
migrations/005_quotations.sql
```
Register in `routes/__init__.py` and `main.py`.

### Web (`ogera_crm_web/`)
```
src/features/quotations/api/quotations.ts
src/features/quotations/hooks/useQuotations.ts
src/features/quotations/hooks/useQuotation.ts
src/features/quotations/hooks/useQuoteActions.ts
src/features/quotations/components/QuotationList.tsx
src/features/quotations/components/QuotationForm.tsx
src/features/quotations/components/QuotationDetail.tsx
src/features/quotations/components/QuoteStatusBadge.tsx
src/features/quotations/components/QuoteLineItems.tsx
src/features/quotations/components/QuotePDFDownload.tsx
src/features/quotations/pdf/QuotePDFDocument.tsx   (react-pdf template)
src/app/dashboard/quotations/page.tsx
src/app/dashboard/contacts/[id]/quotations/page.tsx
src/app/dashboard/contacts/[id]/quotations/new/page.tsx
src/app/dashboard/contacts/[id]/quotations/[qid]/page.tsx
src/app/api/quotations/[id]/pdf/route.ts
```

### Note
> PDF generation should run server-side (Next.js API route) so the PDF bytes
> never travel through the browser. The frontend button hits the Next.js route,
> which calls the FastAPI `/pdf` endpoint or generates locally with
> `@react-pdf/renderer`. Keeping it in the Next.js route avoids CORS on the
> PDF endpoint and makes the download URL clean.

---

## 15. Backend PDF note

`@react-pdf/renderer` is a JavaScript library. For Python-side PDF generation
(needed if the mobile app or a webhook must fetch the PDF directly from
FastAPI), use **`reportlab`** or **`weasyprint`**:

- `reportlab` — pure Python, draws PDF primitives, no HTML rendering. Fast.
- `weasyprint` — renders HTML+CSS to PDF. Easier to template but heavier to
  install (requires Cairo).

For MVP the Next.js API route handles PDF so the FastAPI backend needs no
PDF library. Add a FastAPI `/pdf` endpoint only when the mobile app needs it.
