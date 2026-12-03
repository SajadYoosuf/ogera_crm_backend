# Customer Support Ticketing — MVP Plan

Dec 3, 2026 · @Irshad

## Overview

A customer support ticket system lets staff log, track, and resolve customer issues in one place. This MVP gives Ogera CRM a lightweight helpdesk layer: customers (or staff on their behalf) raise a ticket, it is routed to an agent, and the conversation lives on that ticket until it is closed. Every ticket is linked to a contact, so the full customer context is one click away.

## Business Case

**Who needs it:** Any tenant that sells or services — real estate, finance, field services. Their customers have problems (a stalled deal, a billing query, a site visit that went wrong) and they need somewhere to log and track those problems without switching to a separate tool.

**What problem it solves:** Without tickets, issues get buried in WhatsApp threads, email inboxes, and sticky notes. No one can see what is unresolved, who owns it, or how long it has been open. SLA promises get broken silently.

**What happens without it:** Customer issues fall through the cracks, repeat contacts rise, and trust erodes. Agents waste time saying "let me check and get back to you" because they have no history.

**Business value:**

- Reduces repeat contacts and duplicated effort
- Makes response-time SLAs visible and accountable
- Gives managers a live view of team workload
- Ties issues directly to contacts and leads, so agents have context

## Business Flow

The ticket lifecycle has five states. Each arrow is a deliberate action by a person (or a system rule).

**1. Create** — A staff member opens a ticket manually from a contact or lead record (MVP: no customer-facing portal). They fill in: subject, description, priority, category, and optionally assign it to themselves or another agent.

**2. Open (Unassigned)** — Ticket sits in the team inbox. Any agent can pick it up, or a manager assigns it. SLA clock starts at this moment.

**3. In Progress (Assigned)** — An agent owns the ticket. They can add internal notes, reply to the customer (via phone / WhatsApp / email logged manually), and update the status. Other agents can view but not change assignment without manager role.

**4. Pending** — Agent is waiting on the customer or a third party. SLA clock pauses. Ticket resurfaces after a configurable timeout (default 48 h) if no update.

**5. Resolved / Closed** — Agent marks resolved; ticket moves to Closed after a hold period (default 24 h with no customer re-open). Closed tickets are read-only. A re-contact within the hold period re-opens to In Progress.

**Key interactions along the way:**

- Agent adds a note (internal, not visible to customer)
- Agent logs a contact event (call made, message sent)
- Priority escalated by manager (Low → High bumps to top of inbox)
- SLA breach: ticket turns red in the inbox; manager notified
- Contact re-opens a closed ticket → new ticket linked to the original

## Core Data Model

| Entity | Key fields | Notes |
| --- | --- | --- |
| **Ticket** | id, ticket\_number, subject, description, status, priority, category, created\_at, updated\_at, resolved\_at | Lives in the tenant schema. `ticket_number` = human-readable (TKT-0001) |
| **TicketComment** | id, ticket\_id, author\_id, body, is\_internal, created\_at | Internal = agent note; external = customer reply logged |
| **TicketAssignment** | id, ticket\_id, assignee\_id, assigned\_by\_id, assigned\_at | History log; current assignee = latest row |
| **TicketStatusHistory** | id, ticket\_id, from\_status, to\_status, changed\_by\_id, changed\_at | Audit trail for SLA calculation |
| **SLAPolicy** | id, name, priority, first\_response\_hours, resolution\_hours | Per tenant, per priority level |

**Relationships:**

- Ticket → Contact (many-to-one, nullable until linked)
- Ticket → Employee (assignee, many-to-one, nullable = unassigned)
- TicketComment → Ticket (many-to-one)

**Status values:** `open` → `in_progress` → `pending` → `resolved` → `closed`

**Priority values:** `low`, `medium`, `high`, `urgent`

## MVP Scope (In)

### Backend endpoints (FastAPI, tenant schema)

| Method | Path | What it does |
| --- | --- | --- |
| POST | `/tickets` | Create ticket, link to contact |
| GET | `/tickets` | List (filterable: status, priority, assignee, date range) |
| GET | `/tickets/{id}` | Get one ticket with comments and history |
| PATCH | `/tickets/{id}` | Update status, priority, category, subject |
| POST | `/tickets/{id}/assign` | Assign or reassign (manager or self-assign) |
| POST | `/tickets/{id}/comments` | Add comment (internal or external) |
| GET | `/tickets/{id}/comments` | List comments on a ticket |
| GET | `/tickets/stats` | Counts by status (for dashboard) |

### Web screens (Next.js, under `/dashboard/tickets`)

- **Ticket inbox** — list view, columns: number, subject, contact, status chip, priority, assignee, age. Filterable by status and priority. Unassigned tickets show first.
- **New ticket form** — modal or page: subject, description, contact picker, priority, category.
- **Ticket detail** — full thread (comments in chronological order), status control, assignee control, linked contact card.
- **Ticket stats widget** — counts: open, in-progress, pending, overdue. Drops into the existing dashboard.

### Business rules

- Auto-generate ticket\_number per tenant (TKT-0001, TKT-0002 …)
- SLA clock starts at `open`; pauses at `pending`; resumes at `in_progress`
- Only `manager` or `admin` roles can reassign to another agent; any agent can self-assign from `open`
- Closed tickets are read-only; re-contact reopens to `in_progress` as a new ticket (linked)
- Internal comments are visible only to agents, not logged as contact events

## Out of Scope (MVP)

| Feature | Why deferred |
| --- | --- |
| Customer-facing portal (self-raise tickets online) | Requires auth outside the CRM; doubles the surface area |
| Email-to-ticket (inbound mailbox parsing) | Needs an email integration; can be added in sprint 2 |
| WhatsApp-to-ticket automation | Needs WhatsApp webhook wiring; phase 2 |
| Canned responses / reply templates | Nice to have; add once the inbox is in use |
| AI suggested replies or ticket tagging | Post-MVP; needs training data |
| Multi-department SLA policies | Single default SLA per priority is enough to start |
| Customer satisfaction (CSAT) surveys | Post-resolution survey flow; phase 3 |
| Reporting dashboard (beyond counts) | Full analytics tab deferred; counts widget is enough for MVP |
| Mobile app tickets | Web only for MVP; mobile sprint can follow |
| Automation / workflow rules | Auto-assign rules, triggers; phase 2 |

## Suggested Build Order

1. **Backend schema + migrations** — `tickets`, `ticket_comments`, `ticket_assignments`, `ticket_status_history`, `sla_policies` tables in the tenant schema. No data loss risk; additive only.
2. **Core CRUD endpoints** — `POST /tickets`, `GET /tickets`, `GET /tickets/{id}`, `PATCH /tickets/{id}`. Get the basic create-read-update cycle working and tested.
3. **Comment endpoints** — `POST /tickets/{id}/comments`, `GET /tickets/{id}/comments`. Needed before the UI can render a full ticket thread.
4. **Assign endpoint + SLA logic** — `POST /tickets/{id}/assign`, status history writes, SLA breach flag computed on read.
5. **Stats endpoint** — `GET /tickets/stats` (counts per status + overdue count). Cheap; unblocks the dashboard widget.
6. **Web: ticket inbox** — list view with filter bar. Connects to `GET /tickets`. Use existing table patterns from contacts screen.
7. **Web: new ticket form** — modal with contact picker (reuse existing contact search). Connects to `POST /tickets`.
8. **Web: ticket detail** — comment thread, status control, assignee control. Connects to `GET /tickets/{id}`, `POST /tickets/{id}/comments`, `POST /tickets/{id}/assign`.
9. **Web: dashboard widget** — four stat tiles (open / in-progress / pending / overdue). Connects to `GET /tickets/stats`.
10. **Change note + commit** — write `docs/changes/YYYY-MM-DD-support-tickets.md` in both repos per CLAUDE.md rules before merging.

Each step above is independently deployable. Steps 1–5 can be built and merged before the web work starts.
