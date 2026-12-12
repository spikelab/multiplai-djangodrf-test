## ADDED Requirements

### Requirement: First period invoiced on create
Creating a subscription SHALL, in the same transaction, create the first period's invoice and finalize it through the `invoices-payments` finalize service with `issued_at` = `period_start` (Q4), passing the requesting user as the acting user. If any step fails, neither the subscription nor the invoice is saved.

#### Scenario: One finalized invoice on create
- **WHEN** an admin creates a subscription
- **THEN** exactly one invoice exists for it, with status `open`, a number, `period_start` and `period_end` equal to the subscription's current period, and `issued_at` equal to `period_start`

#### Scenario: Failure rolls back the subscription
- **WHEN** the finalize service is patched to raise during create
- **THEN** the request fails, and the subscription and invoice counts the test read beforehand are unchanged

### Requirement: Subscription invoice content
Every subscription invoice, whether made on create or by `run_billing`, SHALL have these values (Q8):

- `customer` = the subscription's customer.
- Currency = the price's currency.
- `discount_percent` 0.
- `due_at` = `issued_at` + the organization's `payment_terms_days`.
- Exactly one line, with quantity 1, `unit_amount` = the price's `unit_amount`, `tax_rate` 0, linked to the price.
- Line description `<product name> (<period_start date> – <period_end date>)`, with dates as `YYYY-MM-DD` separated by a spaced en dash.

#### Scenario: Line and totals
- **WHEN** a subscription is created on a price of 1999 minor units in EUR for product "Pro plan", starting 2027-01-31 in an organization with `payment_terms_days` 14
- **THEN** the invoice has currency EUR, discount 0, tax 0 and total 1999, and one line with quantity 1, unit_amount 1999, tax_rate 0 and description `Pro plan (2027-01-31 – 2027-02-28)`. Its `due_at` is `issued_at` + 14 days.
