## ADDED Requirements

### Requirement: Allowed invoice transitions
The invoice status SHALL change only along these transitions:

| From | To | Trigger |
|---|---|---|
| `draft` | `open` | finalize |
| `open` | `paid` | payment or credit note brings `amount_due` to 0 |
| `open` | `paid` | finalize leaves `amount_due` at 0 (invoice `total` 0), in the same transaction as the finalize |
| `open` | `void` | void |
| `open` | `uncollectible` | mark-uncollectible |
| `uncollectible` | `paid` | payment brings `amount_due` to 0 |
| `uncollectible` | `void` | void |

#### Scenario: Draft to open
- **WHEN** an admin posts to `finalize/` for a draft with at least one line
- **THEN** the response is 200 and shows status `open`

#### Scenario: Open to void
- **WHEN** an admin posts to `void/` for an open invoice
- **THEN** the response is 200 and shows status `void`

#### Scenario: Open to uncollectible
- **WHEN** an admin posts to `mark-uncollectible/` for an open invoice
- **THEN** the response is 200 and shows status `uncollectible`

#### Scenario: Uncollectible to void
- **WHEN** an admin posts to `void/` for an uncollectible invoice
- **THEN** the response is 200 and shows status `void`

#### Scenario: Open to paid
- **WHEN** a member records a payment equal to `amount_due` on an open invoice
- **THEN** the invoice reads status `paid` and `amount_due` 0

#### Scenario: Uncollectible to paid by late payment
- **WHEN** a member records a payment equal to `amount_due` on an uncollectible invoice
- **THEN** the invoice reads status `paid` and `amount_due` 0

### Requirement: Zero-total invoices are paid on finalize
When finalize leaves an invoice with `total` 0, and so `amount_due` 0, the finalize service SHALL, in the same transaction, assign the number and dates, set the status to `open`, and then set it to `paid`. It writes `invoice.finalized` and then `invoice.paid`. This applies to every caller of the finalize service, including subscription invoices on a price of 0.

#### Scenario: Zero-total draft finalized
- **WHEN** an admin posts to `finalize/` for a draft whose only line has quantity 1 and `unit_amount` 0, in an organization that has never finalized an invoice
- **THEN** the response is 200 and shows status `paid`, `number` `INV-000001`, `issued_at` and `due_at` set, `total` 0 and `amount_due` 0
- **AND** exactly one `invoice.finalized` row (from `draft` to `open`) and one `invoice.paid` row (from `open` to `paid`) exist for that invoice
- **AND** the `invoice.finalized` row's `data` shows status `open`, and the `invoice.paid` row's `data` shows status `paid`

#### Scenario: Full discount finalized
- **WHEN** an admin posts to `finalize/` for a draft with `discount_percent` `"100"` and one line with quantity 1, `unit_amount` 1000 and `tax_rate` `"20"`
- **THEN** the response is 200 and shows status `paid`, `total` 0 and `amount_due` 0

### Requirement: Refused invoice transitions
Any transition outside the allowed table SHALL be refused with 409. The body SHALL be `{"detail": "Cannot <action> an invoice with status '<status>'."}`, where `<action>` is `finalize`, `void` or `mark uncollectible`. Each refused combination is:

- finalize on `open`, `paid`, `void` or `uncollectible`
- void on `draft`, `paid` or `void`
- mark-uncollectible on `draft`, `paid`, `void` or `uncollectible`

#### Scenario: Each refused transition returns 409 and leaves the invoice unchanged
- **WHEN** an admin posts each refused action to an invoice in each refused status
- **THEN** each response is 409 with the body above, filled in for that action and status
- **AND** the invoice's status, number, `issued_at`, `due_at` and amounts match what the test read before the request

#### Scenario: Voiding a paid invoice
- **WHEN** an admin posts to `void/` for a paid invoice
- **THEN** the response is 409 with body `{"detail": "Cannot void an invoice with status 'paid'."}`
- **AND** the invoice still reads `paid`

### Requirement: Finalizing requires at least one line
Finalizing a draft with no lines SHALL be refused, and the attempt SHALL not consume an invoice number.

#### Scenario: Empty draft refused
- **WHEN** an admin posts to `finalize/` for a draft with no lines
- **THEN** the response is 400 with body `{"detail": "Cannot finalize an invoice with no lines."}`
- **AND** the invoice still reads `draft` with `number` null
- **AND** the next successful finalize in that organization is assigned `INV-000001`

### Requirement: Finalize sets issue and due dates
On finalize, the server SHALL set:
- `issued_at` to the finalize time;
- `due_at` to `issued_at` plus the organization's `payment_terms_days` in days (Q4, R16).

#### Scenario: Dates from payment terms
- **WHEN** an admin finalizes a draft in an organization with `payment_terms_days` 14, with the clock frozen at 2026-03-01T10:00:00Z
- **THEN** the invoice shows `issued_at` 2026-03-01T10:00:00Z and `due_at` 2026-03-15T10:00:00Z

#### Scenario: Changed terms apply to the next finalize
- **WHEN** an owner changes `payment_terms_days` from 14 to 30, and an admin then finalizes a draft
- **THEN** that invoice's `due_at` is its `issued_at` plus 30 days
- **AND** invoices finalized earlier keep the `due_at` the test read before the change

### Requirement: Finalize service accepts an explicit issue time and actor
The finalize service SHALL accept an optional `issued_at` and an `actor`, which is a user or null. When `issued_at` is given, the service SHALL use that value for `issued_at`, and `due_at` SHALL be computed from it. The service SHALL always write the `invoice.finalized` audit row, and the `invoice.paid` row for a zero-total invoice, with `actor` as the actor. The `finalize/` action passes the requesting user. `subscriptions-billing` passes the requesting user when a subscription is created, and passes null with the period start as `issued_at` when `run_billing` renews a subscription.

#### Scenario: Explicit issued_at
- **WHEN** a test calls the finalize service for a draft with `issued_at` 2026-01-31T00:00:00Z in an organization with `payment_terms_days` 30
- **THEN** the invoice reads `open` with `issued_at` 2026-01-31T00:00:00Z and `due_at` 2026-03-02T00:00:00Z

#### Scenario: Null actor from a management command
- **WHEN** a test calls the finalize service for a draft with one line of `unit_amount` 1000 and `actor` None
- **THEN** exactly one `invoice.finalized` audit row exists for the invoice, with a null actor, from_state `draft` and to_state `open`

#### Scenario: Requesting user as actor
- **WHEN** an admin posts to `finalize/` for a draft with one line of `unit_amount` 1000
- **THEN** exactly one `invoice.finalized` audit row exists for the invoice, with that admin as actor

### Requirement: Voiding keeps existing money records
Voiding an invoice that has payments or credit notes SHALL be allowed (Q5). Its payments and credit notes SHALL stay as recorded, and nothing SHALL be refunded automatically.

#### Scenario: Void with partial payment and credit note
- **WHEN** an open invoice with `total` 10000 has a payment of 3000 and a credit note of 1000, and an admin voids it
- **THEN** the response is 200 with status `void`
- **AND** `GET …/payments/?invoice=<id>` still lists the payment
- **AND** the credit note is still listed
- **AND** `amount_paid` reads 3000, `amount_credited` 1000 and `amount_refunded` 0
