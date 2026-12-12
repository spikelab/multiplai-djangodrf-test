## ADDED Requirements

### Requirement: Recording a refund
`POST …/refunds/` SHALL record a refund with `payment`, `amount` (an integer of at least 1, in minor units) and `reason`. The refund SHALL raise the invoice's `amount_refunded` by `amount`.

Every refund read SHALL show exactly these keys: `id`, `organization`, `payment`, `amount`, `reason` and `created_at`. `organization` and `payment` SHALL be shown as ids. `id`, `organization` and `created_at` are server-set and read-only: values a client sends for them are ignored, without an error. The create response, the list and detail reads, and the `data` of the `refund.created` audit row all use this read form.

#### Scenario: Refund recorded
- **WHEN** an admin refunds 500 of a 3000 payment on a paid invoice
- **THEN** the response is 201
- **AND** the invoice shows `amount_refunded` 500

#### Scenario: Refund read keys
- **WHEN** with the clock frozen at 2026-03-01T10:00:00Z an admin of `acme` refunds 500 of a 3000 payment with `reason` "Duplicate charge", also sending `organization` set to the `beta` id and `created_at` `"2020-01-01T00:00:00Z"`, and a viewer then sends `GET` for the refund's detail and lists `…/refunds/`
- **THEN** the create response, the detail response and the refund's item in the list each have exactly the keys `id`, `organization`, `payment`, `amount`, `reason` and `created_at`
- **AND** `organization` equals `acme`'s id, `payment` equals the payment's id, `amount` is 500, `reason` is "Duplicate charge" and `created_at` is 2026-03-01T10:00:00Z

#### Scenario: Non-positive refund
- **WHEN** an admin posts a refund with `amount` 0
- **THEN** the response is 400 with body `{"amount": ["Ensure this value is greater than or equal to 1."]}`

### Requirement: Refunds cannot exceed the payment
The sum of a payment's refunds SHALL never exceed the payment's amount.

#### Scenario: Over-refund refused
- **WHEN** a payment of 3000 already has refunds totalling 2500, and an admin refunds 501 more
- **THEN** the response is 400 with body `{"amount": ["Refunds would exceed the payment amount (500 remaining)."]}`
- **AND** the payment's refund total read after the request is 2500

#### Scenario: Refund of the exact remainder
- **WHEN** a payment of 3000 has refunds totalling 2500, and an admin refunds 500
- **THEN** the response is 201 and the payment's refund total is 3000

### Requirement: Refunds are allowed in any invoice status and do not change the balance
A refund SHALL be accepted whatever the invoice's status (Q5). It SHALL not change the invoice's `status`, `amount_paid` or `amount_due`.

#### Scenario: Refund on a void invoice
- **WHEN** an admin refunds 1000 of a 3000 payment on a void invoice
- **THEN** the response is 201
- **AND** the invoice still reads `void`, with `amount_paid` and `amount_due` equal to what the test read before the refund, and `amount_refunded` 1000

#### Scenario: Refund on a paid invoice keeps it paid
- **WHEN** an admin refunds part of a payment on a paid invoice
- **THEN** the invoice still reads `paid` with `amount_due` 0

#### Scenario: Refund on an open or uncollectible invoice
- **WHEN** an admin refunds part of a payment on an open invoice, and separately on an uncollectible one
- **THEN** each response is 201
- **AND** each invoice keeps the status and `amount_due` the test read before the refund
