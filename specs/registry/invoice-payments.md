## ADDED Requirements

### Requirement: Recording a payment
`POST …/payments/` SHALL record a payment with these fields:
- `invoice`;
- `amount`, an integer of at least 1, in minor units;
- `method`, required text;
- `currency`, which defaults to the invoice's currency when omitted. When sent, it SHALL be three letters and is stored upper case. Any other value SHALL get 400 with body `{"currency": ["Currency must be a 3-letter code."]}`;
- `received_at`, which defaults to the request time when omitted.

The payment SHALL raise the invoice's `amount_paid` and lower its `amount_due` by `amount`.

The checks against the invoice SHALL run on the fresh read of the invoice in this order: status, then currency, then amount. Only the first failing check's error is returned.

Every payment read SHALL show exactly these keys: `id`, `organization`, `invoice`, `amount`, `currency`, `method`, `received_at` and `created_at`. `organization` and `invoice` SHALL be shown as ids. `id`, `organization` and `created_at` are server-set and read-only: values a client sends for them are ignored, without an error. `currency` and `received_at` show the stored values, including the defaults applied when the client omitted them. The create response, the list and detail reads, and the `data` of the `payment.created` audit row all use this read form.

#### Scenario: Partial payment
- **WHEN** a member records a payment of 4000 on an open invoice with `total` 10000 and no prior movements
- **THEN** the response is 201
- **AND** the invoice shows `amount_paid` 4000, `amount_due` 6000 and status `open`

#### Scenario: Payment read keys
- **WHEN** with the clock frozen at 2026-03-01T10:00:00Z a member of `acme` records a payment of 100 with `method` "card" on an open `EUR` invoice, sending no `currency` or `received_at` but also sending `organization` set to the `beta` id and `created_at` `"2020-01-01T00:00:00Z"`, and a viewer then sends `GET` for the payment's detail and lists `…/payments/`
- **THEN** the create response, the detail response and the payment's item in the list each have exactly the keys `id`, `organization`, `invoice`, `amount`, `currency`, `method`, `received_at` and `created_at`
- **AND** `organization` equals `acme`'s id, `invoice` equals the invoice's id, `currency` is `EUR`, and `received_at` and `created_at` are 2026-03-01T10:00:00Z

#### Scenario: Non-positive amount
- **WHEN** a member records a payment with `amount` 0
- **THEN** the response is 400 with body `{"amount": ["Ensure this value is greater than or equal to 1."]}`

#### Scenario: Lower-case payment currency accepted
- **WHEN** a member records a payment of 100 with `currency` `"eur"` on an open `EUR` invoice
- **THEN** the response is 201 and shows `currency` `EUR`

#### Scenario: Bad payment currency
- **WHEN** a member records a payment of 100 with `currency` `"EU1"` on an open `EUR` invoice
- **THEN** the response is 400 with body `{"currency": ["Currency must be a 3-letter code."]}`
- **AND** the invoice's amounts match what the test read before the request

#### Scenario: Status is checked before currency and amount
- **WHEN** a member records a payment of 999999 with `currency` `USD` on a paid `EUR` invoice
- **THEN** the response is 400 with body `{"invoice": ["Payments can be recorded only on open or uncollectible invoices."]}`

#### Scenario: Currency is checked before amount
- **WHEN** a member records a payment of 999999 with `currency` `USD` on an open `EUR` invoice with `amount_due` 1000
- **THEN** the response is 400 with body `{"currency": ["Payment currency must match the invoice currency (EUR)."]}`

### Requirement: Payments only on open or uncollectible invoices
A payment on an invoice in status `draft`, `paid` or `void` SHALL be refused.

#### Scenario: Payment on wrong status refused
- **WHEN** a member records a payment of 100 on a draft, a paid invoice and a void invoice
- **THEN** each response is 400 with body `{"invoice": ["Payments can be recorded only on open or uncollectible invoices."]}`
- **AND** each invoice's status and amounts match what the test read before the request

### Requirement: Payments cannot exceed the amount due
A payment larger than the invoice's current `amount_due` SHALL be refused.

#### Scenario: Overpayment refused
- **WHEN** a member records a payment of 6001 on an open invoice with `amount_due` 6000
- **THEN** the response is 400 with body `{"amount": ["Amount exceeds the amount due (6000)."]}`
- **AND** the invoice's `amount_paid`, `amount_due` and status match what the test read before the request

#### Scenario: Second payment checked against the updated balance
- **WHEN** an open invoice has `amount_due` 1000, and a member records a payment of 600 followed by a payment of 600
- **THEN** the first response is 201
- **AND** the second response is 400 with body `{"amount": ["Amount exceeds the amount due (400)."]}`

### Requirement: Payment currency must match the invoice
A payment whose `currency` differs from the invoice's currency SHALL be refused.

#### Scenario: Mismatched payment currency
- **WHEN** a member records a payment with `currency` `USD` on a `EUR` invoice
- **THEN** the response is 400 with body `{"currency": ["Payment currency must match the invoice currency (EUR)."]}`
- **AND** the invoice's amounts match what the test read before the request

### Requirement: Clearing payment marks the invoice paid
When a payment brings `amount_due` to 0, the invoice SHALL become `paid` in the same transaction as the payment.

#### Scenario: Clearing payment
- **WHEN** a member records a payment equal to the full `amount_due` of an open invoice
- **THEN** the response is 201
- **AND** an immediate read of the invoice shows status `paid` and `amount_due` 0

### Requirement: Payments list filters by invoice
`GET …/payments/?invoice=<id>` SHALL return only that invoice's payments.

The `invoice` filter is matched only among the organization's own invoices. An `invoice` value that is the id of another organization's invoice, or an id that no invoice has, SHALL get 200 with `count` 0, null `next` and `previous`, and an empty `results` list. Both cases get the same response, and it never lists another organization's payments. The tenancy-core rule that refuses a foreign related id with 400 `Invalid pk` covers ids sent in a request body, not query parameters; this 200 empty list is a default chosen here.

#### Scenario: Filter by invoice
- **WHEN** invoice A has two payments and invoice B has one, and a viewer requests `?invoice=<A id>`
- **THEN** the response lists exactly A's two payments

#### Scenario: Filter by a foreign or unknown invoice id
- **WHEN** `acme` and `beta` each have an invoice with one payment, and a viewer of `acme` requests `GET /api/orgs/acme/payments/?invoice=<beta invoice id>`, and separately `?invoice=<an id that no invoice has>`
- **THEN** each response is 200 with `count` 0, null `next` and `previous`, and an empty `results` list
- **AND** the two response bodies are identical
