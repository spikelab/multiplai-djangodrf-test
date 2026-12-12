# Plan: Subscriptions, period arithmetic and idempotent run_billing

> File: subscriptions-billing.md · Date: 2026-12-11

**Objective** — Deliver subscriptions on calendar-month periods with price change and cancel, and a `run_billing` command that bills each period exactly once, catches up missed periods, and is safe to stop, rerun or overlap (Stop and resume rows S1–S5).

## Context

- This is component C. It covers plan item 5, Stop and resume rows S1–S5, and interview answers Q4, Q6, Q7 and Q8.
- It depends on:
  - `tenancy-core`, for the access rule and role table (R20), R1, R11, R12, `record_event` and `Customer.archived_at`;
  - `invoices-payments`, for the `Invoice` model, the money rules, and the finalize service with its optional `issued_at`.
- Rows owned here: R10 (UTC, timezone-aware, unchanged and relied on) and R22 (`manage.py` gains `run_billing`).

## Outcome

**Models**

- The app `subscriptions` is added (R1).
- `Subscription`: organization, customer, price, status (`active` or `canceled`), current_period_start, current_period_end, cancel_at_period_end, billing_anchor_day.
- `Invoice` gains an optional `subscription`, with a unique constraint on (subscription, period_start). These arrive in a new `invoicing` migration that depends on the first `subscriptions` migration. The nullable `period_start` and `period_end` fields already exist on `Invoice` (created by `invoices-payments`); this component only fills them.

**Periods**

- A period is interval × interval_count calendar months (12 months per year) from the anchor day.
- A day the month lacks becomes that month's last day: anchor 31 gives 28 or 29 February, then 31 March.
- All datetimes are timezone-aware UTC (R10).

**Create** (admin and above)

- Refused with 400:
  - an archived customer, or a customer of another organization;
  - a price that is inactive, not recurring, or from another organization.
- The first period starts at the creation time, and `billing_anchor_day` is that day. Reading the start time as the creation time is an interpretation of 'its start time'.
- In one transaction it creates and finalizes the first period's invoice, with `issued_at` = period_start (Q4), and records `subscription.created`.

**Subscription invoices** (Q8)

- discount_percent 0 and the price's currency.
- One line: quantity 1, unit_amount = price.unit_amount, tax_rate 0, linked to the price.
- Line description: `<product name> (<period_start date> – <period_end date>)`.
- `due_at` = issued_at + `payment_terms_days`.

**Price change** (Q6, admin and above)

- `PATCH` on `price` only.
- The new price must be active, recurring, of the same organization, and have the same currency, interval and interval_count; otherwise 400.
- It applies from the next period billed. There is no proration, and earlier invoices are not changed.
- Status and period fields are read-only.

**Cancel** (Q7, admin and above)

- `POST …/subscriptions/<id>/cancel/` takes body `at_period_end`, default true.
  - true: sets `cancel_at_period_end`.
  - false: sets status `canceled` at once and records `subscription.canceled`.
- An already canceled subscription gets 409.
- The current invoice is left untouched.
- There is no restart.

**`manage.py run_billing [--now <ISO datetime>]`** (R22)

- It handles each active subscription whose `current_period_end` ≤ now:
  - If `cancel_at_period_end` is set, it sets `canceled`, records `subscription.canceled` and bills nothing.
  - Otherwise it creates and finalizes the invoice for the next period at the subscription's current price, with `issued_at` = that period's start, then advances the period and records `subscription.renewed`.
  - It repeats this until the subscription is current, giving one invoice per missed period.
- Each subscription period is one database transaction. Its first statement takes SQLite's write lock with an update to the subscription's row that leaves its values unchanged; only then does it re-read the subscription and check it against that fresh read (spec: "One transaction per subscription period").
- If an insert hits the (subscription, period_start) constraint:
  - that period's transaction rolls back and the period is counted as skipped;
  - the subscription is re-read, and the run goes on.
- It prints one summary line with the counts of subscriptions billed, invoices created, subscriptions canceled and periods skipped.
- Factories for subscriptions are added.

## Constraints / out of scope

- No proration, no restart of canceled subscriptions, no change of currency or interval.
- No automatic void or credit on cancel.
- No Celery, no scheduler, no outbound HTTP.
- No resume behaviour beyond rows S1–S5.
- Webhook deliveries for these events are added by `webhooks-store`.

## Done means

1. On a fresh clone of the PR branch, all of these pass: `uv run ruff check .`, `uv run python manage.py check`, `uv run pytest -q`, `migrate` on an empty SQLite file, and `makemigrations --check --dry-run`.
2. Period tests:
   - anchor 31 gives periods ending 28 February (29 in a leap year), then 31 March;
   - a yearly interval and an `interval_count` of 3 each move the expected number of months;
   - every stored datetime is aware UTC.
3. Creating a subscription produces one finalized invoice with `issued_at` = period_start, the single line and description above, discount 0 and tax 0. An archived customer or an invalid price returns 400.
4. Tests named `test_S1_…` to `test_S5_…` each compare the database result with a run that never stopped:
   - S1: killed after some subscriptions committed; the next run bills only what is still due.
   - S2: an error inside one period's transaction leaves nothing for that period; the next run bills it.
   - S3: a second run creates no invoice and reports 0 billed.
   - S4: a period already invoiced by another process is counted as skipped, and the period still has one invoice.
   - S5: after a price change, later periods use the new price and earlier invoices are unchanged.
5. A subscription three periods behind gets exactly three invoices, dated by their own `period_start`s.
6. Price change tests: a PATCH to a price with a different currency, interval or `interval_count` returns 400 and the price stays the same; a valid PATCH succeeds.
7. Cancel tests:
   - with `at_period_end` true, the subscription is canceled at the next run with no invoice;
   - with false, it is canceled at once and its invoice is unchanged;
   - a second cancel returns 409.
8. Role tests: member and viewer are refused create, PATCH and cancel. A non-member gets 404 on the subscriptions viewset.
9. Audit rows are written for `subscription.created`, `subscription.renewed` and `subscription.canceled`, with a null actor for the command.
10. The command output contains one summary line with the four counts.
