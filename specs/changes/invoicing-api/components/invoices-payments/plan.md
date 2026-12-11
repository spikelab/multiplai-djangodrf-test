# Plan: Invoices, money rules, numbering, payments, refunds and credit notes

> File: invoices-payments.md · Date: 2026-12-11

**Objective** — Deliver invoices with exact `Decimal` half-up money arithmetic, the invoice state machine and per-organization numbering, and payments, refunds and credit notes whose limits are checked under a row lock.

## Context

- This is component B. It covers plan items 3 and 4, the `invoicing` data migration from item 9, and interview answers Q4, Q5 and Q8.
- It depends on `tenancy-core`, which owns:
  - the tenant base viewset, 404 rule and role table (R20);
  - settings and routing (R1, R2, R11);
  - admin registration (R12);
  - `payment_terms_days` (R16);
  - the migrations check test (R25);
  - `Customer.archived_at`;
  - the audit helper `record_event`.
- No inventory rows are assigned here. Every row this component relies on is owned by `tenancy-core` and cited by id.

## Outcome

**Wiring**

- The apps `invoicing` and `payments` are added to `INSTALLED_APPS` (R1).
- Viewsets go on the tenant router (R11) and use the base viewset (R20).
- Models are registered in admin (R12).

**Models**

- `Invoice`: organization, customer, number, currency, status, discount_percent (`Decimal` 0–100), issued_at, due_at, and nullable `period_start` and `period_end` datetimes. This component creates the two period fields, leaves them null on every invoice it creates, and shows them read-only on every invoice read; `subscriptions-billing` fills them.
- `LineItem`: invoice, description, quantity ≥ 1, unit_amount in minor units, optional price, tax_rate (`Decimal` 0–100).
- `InvoiceSequence`: one row per organization.
- The subscription link and the period fields are added by `subscriptions-billing`.

**Money rules**

- Every amount is an integer in minor units. Per line:
  - subtotal = quantity × unit_amount;
  - discount = round_half_up(subtotal × discount_percent / 100);
  - tax = round_half_up((subtotal − discount) × tax_rate / 100).
- Invoice subtotal, discount, tax and total are sums of the lines.
- Money code uses `Decimal` only, never `float`.

**Currency and customer checks**

- An invoice's currency is set when it is created.
- Each of these gets 400:
  - a line linked to a price in another currency;
  - a payment in another currency;
  - an invoice for an archived customer;
  - an invoice for a customer of another organization.

**States**

- Allowed: draft→open (finalize), open→paid, open→void, open→uncollectible, uncollectible→paid, uncollectible→void.
- Every other transition gets 409.
- Only drafts can have lines added, edited or removed, or be deleted. Doing so on any other invoice gets 409. This status is a default to confirm in specs; the inputs say only that it is refused.
- Finalizing an invoice with no lines gets 400.

**Finalize and numbering**

- In one transaction, finalize:
  1. takes SQLite's write lock with an update that leaves the stored values unchanged, then re-reads the invoice and the organization's `InvoiceSequence` row, creating the sequence row if it is missing (spec: the re-reads also use row locks, kept for databases that have them);
  2. assigns the next number, `INV-000001` and on;
  3. sets `issued_at` = now and `due_at` = issued_at + `payment_terms_days` (Q4, R16).
- Numbers are unique per organization and never reused.
- The finalize service takes an optional `issued_at`, so that `subscriptions-billing` can pass a period start.

**Read-only fields**

- These are server-set and read-only: organization, number, status, subtotal, discount, tax, total, `amount_paid`, `amount_credited`, `amount_refunded`, `amount_due`, issued_at, due_at and timestamps.
- `amount_due` = total − paid − credited.

**Actions and roles**

- `POST …/invoices/<id>/finalize/`, `/void/` and `/mark-uncollectible/` need admin or above.
- Members create and edit drafts and their lines, and delete drafts.

**Payments** (member and above)

- `Payment`: invoice, amount > 0, method, received_at.
- Allowed only on open or uncollectible invoices, and never more than `amount_due`; otherwise 400.
- When `amount_due` reaches 0, the invoice becomes paid in the same transaction.

**Refunds** (admin and above)

- `Refund`: payment, amount > 0, reason.
- The sum of a payment's refunds never exceeds the payment's amount (400).
- A refund is allowed whatever the invoice's status (Q5). It never changes the invoice's status or `amount_due`.

**Credit notes** (admin and above)

- `CreditNote`: invoice, amount > 0, reason.
- Allowed only on open invoices, and never more than `amount_due`; otherwise 400.
- When it brings `amount_due` to 0, the invoice becomes paid.

**Void**

- Voiding is allowed when payments or credit notes exist (Q5). They stay as recorded, and nothing is refunded automatically.

**Locking**

- Every balance or state change runs in one database transaction whose first statement takes SQLite's write lock with an update that leaves the stored values unchanged; it then re-reads the invoice and checks against that fresh read (the re-reads also use row locks, kept for databases that have them).

**Audit**

- In the same transaction as the change, `record_event` writes `invoice.finalized`, `invoice.paid`, `invoice.voided`, `invoice.marked_uncollectible`, `payment.created`, `refund.created` and `credit_note.created`.
- `data` is the object's read serializer output.

**Lists**

- Invoices filter by status, customer and issued date range. Payments filter by invoice.
- Lists load related rows with `select_related` and `prefetch_related`.

**Data migration and factories**

- A data migration creates an `InvoiceSequence` row for every organization that lacks one, starting after the highest number already used. It uses `apps.get_model` and has a reverse function.
- Factories for invoices, lines, payments, refunds and credit notes are added to `tests/factories.py`.

## Constraints / out of scope

- No subscription fields or `run_billing` (`subscriptions-billing`). No webhook deliveries (`webhooks-store`).
- No proration, no currency conversion, no tax by jurisdiction, no PDF, no email.
- No new runtime dependency and no outbound HTTP.

## Done means

1. On a fresh clone of the PR branch, all of these pass: `uv run ruff check .`, `uv run python manage.py check`, `uv run pytest -q`, `migrate` on an empty SQLite file, and `makemigrations --check --dry-run`.
2. There is one test for each allowed transition, and one for each refused transition showing 409 and an unchanged invoice.
3. Rounding tests: one case with an exact .5 minor unit for the line discount rule and one for the line tax rule, plus one case where the invoice totals equal the line sums. `grep -n float` over the `invoicing` and `payments` app code finds no money use.
4. Numbering tests:
   - two finalizes give `INV-000001` and then `INV-000002`;
   - a voided invoice's number is not reused;
   - a second organization starts at `INV-000001`;
   - `issued_at` is the finalize time and `due_at` is issued_at + `payment_terms_days`;
   - finalizing with no lines returns 400;
   - changing a line on a non-draft invoice is refused.
5. Limit tests:
   - Payments: over `amount_due` returns 400; on a draft, paid or void invoice returns 400; the clearing payment makes the invoice paid.
   - Refunds: over the payment's amount returns 400; a refund on a void invoice succeeds with `amount_due` unchanged.
   - Credit notes: on a non-open invoice returns 400; over `amount_due` returns 400; a credit note that reaches 0 makes the invoice paid.
   - Currency: a mismatched line or payment returns 400.
   - Customers: an invoice for an archived customer returns 400.
6. Role tests:
   - a member records a payment, but is refused finalize, void, mark-uncollectible, refunds and credit notes;
   - a viewer is refused every write;
   - an admin is allowed all of them.
7. A cross-organization 404 test for the invoice, line, payment, refund and credit note viewsets.
8. Each audited event writes one row. A test that forces an error after the change shows both the change and the audit row are rolled back.
9. Values the client sends for server-set fields are ignored, and the response shows the server's values.
10. The `InvoiceSequence` data migration test passes forward and backward on a database migrated to the step before.
11. The invoice list query count does not grow with the number of invoices (`django_assert_num_queries`).
