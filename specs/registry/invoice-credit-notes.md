## ADDED Requirements

### Requirement: Issuing a credit note
`POST …/credit-notes/` SHALL record a credit note with `invoice`, `amount` (an integer of at least 1, in minor units) and `reason`. The credit note SHALL raise `amount_credited` and lower `amount_due` by `amount`.

Every credit note read SHALL show exactly these keys: `id`, `organization`, `invoice`, `amount`, `reason` and `created_at`. `organization` and `invoice` SHALL be shown as ids. `id`, `organization` and `created_at` are server-set and read-only: values a client sends for them are ignored, without an error. The create response, the list and detail reads, and the `data` of the `credit_note.created` audit row all use this read form.

#### Scenario: Partial credit note
- **WHEN** an admin issues a credit note of 2000 on an open invoice with `amount_due` 10000
- **THEN** the response is 201
- **AND** the invoice shows `amount_credited` 2000, `amount_due` 8000 and status `open`

#### Scenario: Credit note read keys
- **WHEN** with the clock frozen at 2026-03-01T10:00:00Z an admin of `acme` issues a credit note of 2000 with `reason` "Goodwill" on an open invoice, also sending `organization` set to the `beta` id and `created_at` `"2020-01-01T00:00:00Z"`, and a viewer then sends `GET` for the credit note's detail and lists `…/credit-notes/`
- **THEN** the create response, the detail response and the credit note's item in the list each have exactly the keys `id`, `organization`, `invoice`, `amount`, `reason` and `created_at`
- **AND** `organization` equals `acme`'s id, `invoice` equals the invoice's id, `amount` is 2000, `reason` is "Goodwill" and `created_at` is 2026-03-01T10:00:00Z

### Requirement: Credit notes only on open invoices
A credit note on an invoice in any status other than `open` SHALL be refused.

#### Scenario: Credit note on non-open invoice
- **WHEN** an admin issues a credit note of 100 on a draft, a paid, a void and an uncollectible invoice
- **THEN** each response is 400 with body `{"invoice": ["Credit notes can be issued only on open invoices."]}`
- **AND** each invoice's status and amounts match what the test read before the request

### Requirement: Credit notes cannot exceed the amount due
A credit note larger than the invoice's current `amount_due` SHALL be refused.

#### Scenario: Over-credit refused
- **WHEN** an admin issues a credit note of 8001 on an open invoice with `amount_due` 8000
- **THEN** the response is 400 with body `{"amount": ["Amount exceeds the amount due (8000)."]}`
- **AND** the invoice's `amount_credited`, `amount_due` and status match what the test read before the request

### Requirement: Clearing credit note marks the invoice paid
When a credit note brings `amount_due` to 0, the invoice SHALL become `paid` in the same transaction.

#### Scenario: Credit note clears the balance
- **WHEN** an admin issues a credit note equal to the full `amount_due` of an open invoice
- **THEN** the response is 201
- **AND** the invoice reads status `paid` and `amount_due` 0
