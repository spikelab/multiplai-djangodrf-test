## ADDED Requirements

### Requirement: Creating an invoice
`POST …/invoices/` SHALL create an invoice from `customer`, `currency` and an optional `discount_percent`, which defaults to 0. `currency` SHALL follow the same rule as catalogue prices: three letters, stored upper case. Any other value SHALL get 400 with body `{"currency": ["Currency must be a 3-letter code."]}`. Every currency comparison in this component is made on the stored upper-case values. The new invoice SHALL have:
- status `draft`
- no number
- no `issued_at` or `due_at`
- every total and amount at 0

#### Scenario: Draft created
- **WHEN** a member of `acme` posts `{"customer": <active acme customer id>, "currency": "EUR", "discount_percent": "10"}`
- **THEN** the response is 201
- **AND** it shows:
  - `organization` equal to `acme`'s id
  - status `draft`
  - `number` null
  - `issued_at` and `due_at` null
  - `subtotal`, `discount`, `tax`, `total`, `amount_paid`, `amount_credited`, `amount_refunded` and `amount_due` all 0

#### Scenario: Currency missing
- **WHEN** a member posts an invoice without `currency`
- **THEN** the response is 400 with body `{"currency": ["This field is required."]}`

#### Scenario: Lower-case currency stored upper case
- **WHEN** a member posts an invoice with `currency` `"eur"`, and then adds a line linked to an active `acme` price whose currency is `EUR`
- **THEN** the invoice create response is 201 and shows `currency` `EUR`
- **AND** the line create response is 201

#### Scenario: Bad currency
- **WHEN** a member posts an invoice with `currency` `"EU1"`, and separately with `"EURO"`
- **THEN** each response is 400 with body `{"currency": ["Currency must be a 3-letter code."]}`
- **AND** no invoice is created

### Requirement: Invoice currency is fixed after creation
An invoice's `currency` SHALL be writable only on create. A `currency` sent on update SHALL be ignored.

#### Scenario: Currency change ignored
- **WHEN** a member sends `PATCH` with `{"currency": "USD"}` to a `EUR` draft
- **THEN** the response is 200 and shows `currency` `EUR`
- **AND** a fresh read shows `EUR`

### Requirement: Invoice discount percent range
`discount_percent` SHALL be a `Decimal` from 0 to 100 inclusive, with at most 2 decimal places.

#### Scenario: Discount out of range
- **WHEN** a member creates an invoice with `discount_percent` `"100.01"`, and separately with `"-1"`
- **THEN** the responses are 400 with bodies `{"discount_percent": ["Ensure this value is less than or equal to 100."]}` and `{"discount_percent": ["Ensure this value is greater than or equal to 0."]}`

#### Scenario: Discount with too many decimal places
- **WHEN** a member creates an invoice with `discount_percent` `"10.555"`
- **THEN** the response is 400 with body `{"discount_percent": ["Ensure that there are no more than 2 decimal places."]}`
- **AND** no invoice is created

### Requirement: Archived customers cannot be invoiced
Setting an invoice's customer through the invoice API to a customer whose `archived_at` is set SHALL be refused, both on create and on a draft `PATCH`. The check is made only when the invoice API sets the customer, and it is made against the fresh read of the customer described in "Balance and state changes are serialized and checked against a fresh read". A draft `PATCH` sets the customer only when the `customer` it sends differs from the draft's `customer` on the fresh read of the draft. A draft `PATCH` that sends the draft's current customer, for example from a client that sends back the full invoice with a changed `discount_percent`, does not set the customer: the value is treated as unchanged and is not checked, even if that customer has since been archived. Finalizing a draft whose customer was archived after the draft was created SHALL be allowed. The finalize service does not check whether the customer is archived. What `run_billing` does for a subscription whose customer is archived is specified by `subscriptions-billing`.

#### Scenario: Archived customer refused
- **WHEN** a member of `acme` creates an invoice for an archived `acme` customer
- **THEN** the response is 400 with body `{"customer": ["Customer is archived."]}`
- **AND** the number of `acme` invoices matches what the test counted before the request

#### Scenario: Draft PATCH to an archived customer refused
- **WHEN** a member sends `PATCH` with `{"customer": <archived acme customer id>}` to a draft
- **THEN** the response is 400 with body `{"customer": ["Customer is archived."]}`
- **AND** the draft's `customer` is the one the test read before the request

#### Scenario: Draft PATCH sending its current, since archived, customer
- **WHEN** a draft with one line of quantity 1, `unit_amount` 1000 and `tax_rate` 0 exists for an active customer, the customer is then archived, and a member sends `PATCH` with `{"customer": <that customer's id>, "discount_percent": "10"}` to the draft
- **THEN** the response is 200 and shows the same `customer`, `discount_percent` `"10.00"`, `discount` 100 and `total` 900
- **AND** a fresh read from the database shows the same values

#### Scenario: Draft finalized after its customer is archived
- **WHEN** a draft with one line exists for an active customer, the customer is then archived, and an admin posts to `finalize/` for the draft
- **THEN** the response is 200 and shows status `open` and a number

### Requirement: Customers of other organizations cannot be invoiced
Setting an invoice's customer, on create or on a draft `PATCH`, to a customer of another organization SHALL be refused.

#### Scenario: Foreign customer refused
- **WHEN** a member of `acme` creates an invoice with the id of a `beta` customer
- **THEN** the response is 400 with body `{"customer": ["Invalid pk \"<id>\" - object does not exist."]}`
- **AND** no invoice is created

#### Scenario: Draft PATCH to a foreign customer refused
- **WHEN** a member of `acme` sends `PATCH` with `{"customer": <beta customer id>}` to an `acme` draft
- **THEN** the response is 400 with body `{"customer": ["Invalid pk \"<id>\" - object does not exist."]}`
- **AND** the draft's `customer` is the one the test read before the request

### Requirement: Adding lines to a draft
`POST …/invoice-lines/` SHALL add a line to a draft invoice. The line has `invoice`, `description`, `quantity`, `unit_amount`, an optional `price` and an optional `tax_rate`. Its fields SHALL obey these rules on line create and on line edit:
- `invoice` is required on create. It is set on create only: a value sent on line edit SHALL be ignored, without an error, so a line never moves to another invoice. On line edit, `invoice` is read-only and the value sent is not looked up. An id of another organization's invoice, or an id that no invoice has, is therefore ignored like any other value, and the request gets the response it would get without `invoice`. This is an explicit exception to the tenant-access rule that refuses a foreign related id with 400 `Invalid pk`: that rule applies to related fields a request writes, and `invoice` is not written on edit.
- `description` is required text and SHALL not be blank. A missing value gets 400 with body `{"description": ["This field is required."]}`, and an empty string gets 400 with body `{"description": ["This field may not be blank."]}`. Scenarios in this component that add a line send a non-blank `description` unless they say otherwise.
- `quantity` is an integer of at least 1.
- `unit_amount` is a non-negative integer in minor units. The non-negative bound is a default chosen here.
- When no `price` is linked, `unit_amount` is required. When `price` is given, `unit_amount` SHALL be copied from the price, and any value the client sends for it SHALL be ignored.
- `price`, when given, SHALL be an active price of the same organization. Both one-off and recurring prices may be linked. An inactive price SHALL get 400 with body `{"price": ["Price is not active."]}`. On line edit, this check applies only when the request sets `price`.
- `tax_rate` is a `Decimal` from 0 to 100 inclusive, with at most 2 decimal places. When it is left out on create, it defaults to 0.

On line edit, `price` and `unit_amount` SHALL follow these rules:
- On a line that links a price, a `unit_amount` sent without `price` SHALL be ignored, without an error. The line keeps the amount copied from its price, and the link stays.
- A `price` equal to the line's current `price` on the fresh read of the line does not set `price`. The request is handled as if no `price` were sent: the price is not checked, even if it has since been deactivated, the link stays, and a `unit_amount` sent in the same request is ignored under the rule above. A client that sends back the full line with a changed `quantity` therefore gets the response it would get without `price`.
- A `price` set to another price SHALL be checked as on create, and the line's `unit_amount` SHALL be copied from the new price. Any `unit_amount` sent in the same request is ignored.
- A `price` set to null SHALL be allowed. It removes the link. The line's `unit_amount` becomes the value sent in the same request, or keeps its current value when none is sent.
- On a line with no price, a `unit_amount` sent without `price` SHALL be applied.

The active-price rule applies only to lines created or edited through the invoice-lines API. Lines that `subscriptions-billing` creates for subscription invoices, including renewals by `run_billing`, may link a price that has since been deactivated; `subscriptions-billing` specifies those lines. The finalize service does not check whether a linked price is still active.

The line's `unit_amount` SHALL be stored on the line. Later changes to the linked price, such as deactivation, SHALL not alter it.

A line read SHALL show `id`, `invoice`, `description`, `quantity`, `unit_amount`, `price` (an id or null), `tax_rate`, `subtotal`, `discount`, `tax` and `total`. `subtotal`, `discount`, `tax` and `total` are server-set and read-only, computed as stated in "Line amounts use half-up rounding in integer minor units". Values a client sends for them SHALL be ignored, without an error.

#### Scenario: Line added and totals recomputed
- **WHEN** a member adds `{"invoice": <draft id>, "description": "Consulting", "quantity": 2, "unit_amount": 1500, "tax_rate": "20"}` to a draft with `discount_percent` 0
- **THEN** the response is 201
- **AND** the invoice then shows `subtotal` 3000, `discount` 0, `tax` 600 and `total` 3600

#### Scenario: Line read fields and client-sent amounts ignored
- **WHEN** a member adds `{"invoice": <draft id>, "description": "Consulting", "quantity": 2, "unit_amount": 1500, "tax_rate": "20", "subtotal": 1, "discount": 1, "tax": 1, "total": 1}` to a draft with `discount_percent` 0
- **THEN** the response is 201 and shows exactly the keys `id`, `invoice`, `description`, `quantity`, `unit_amount`, `price`, `tax_rate`, `subtotal`, `discount`, `tax` and `total`, with `price` null, `tax_rate` `"20.00"`, `subtotal` 3000, `discount` 0, `tax` 600 and `total` 3600
- **AND** a fresh read from the database shows the same amounts

#### Scenario: Description missing or blank
- **WHEN** a member adds a line with no `description`, and separately with `description` `""`
- **THEN** the responses are 400 with bodies `{"description": ["This field is required."]}` and `{"description": ["This field may not be blank."]}`
- **AND** the invoice's line count matches what the test read before the requests

#### Scenario: Tax rate defaults to 0
- **WHEN** a member adds a line with `description` "Setup", `quantity` 1 and `unit_amount` 1000, and no `tax_rate`, to a draft with `discount_percent` 0
- **THEN** the response is 201 with `tax_rate` `"0.00"`, `tax` 0 and `total` 1000

#### Scenario: Line cannot be moved to another invoice
- **WHEN** a member sends `PATCH` with `{"invoice": <id of an open EUR invoice>, "quantity": 3}` to a line of a `EUR` draft, and separately with `{"invoice": <id of another USD draft>}`
- **THEN** each response is 200, the line still belongs to its original draft, and the first response shows `quantity` 3
- **AND** the open invoice and the `USD` draft have the line counts and totals the test read before the requests, and the original draft's totals reflect quantity 3

#### Scenario: Foreign or unknown invoice id on line edit is ignored
- **WHEN** a member of `acme` sends `PATCH` with `{"invoice": <id of a beta draft>, "quantity": 2}` to a line of an `acme` draft, and separately with `{"invoice": <an id that no invoice has>, "quantity": 4}`
- **THEN** each response is 200, the line still belongs to its original draft, and the responses show `quantity` 2 and then 4
- **AND** the `beta` draft has the line count and totals the test read before the requests

#### Scenario: Quantity below 1
- **WHEN** a member adds a line with `quantity` 0
- **THEN** the response is 400 with body `{"quantity": ["Ensure this value is greater than or equal to 1."]}`

#### Scenario: Tax rate out of range
- **WHEN** a member adds a line with `tax_rate` `"101"`
- **THEN** the response is 400 with body `{"tax_rate": ["Ensure this value is less than or equal to 100."]}`

#### Scenario: Tax rate with too many decimal places
- **WHEN** a member adds a line with `tax_rate` `"20.125"`
- **THEN** the response is 400 with body `{"tax_rate": ["Ensure that there are no more than 2 decimal places."]}`
- **AND** the invoice's line count matches what the test read before the request

#### Scenario: Unit amount copied from the linked price
- **WHEN** a member adds a line to a `EUR` draft with `price` set to an active `EUR` price of `acme` whose `unit_amount` is 1999, and also sends `unit_amount` 1
- **THEN** the response is 201 and the line shows `unit_amount` 1999

#### Scenario: Unit amount alone is ignored on a price-linked line
- **WHEN** a draft has a line linked to an active `EUR` price whose `unit_amount` is 1999, and a member sends `PATCH` with `{"unit_amount": 1}` to that line
- **THEN** the response is 200 and shows `unit_amount` 1999 and `price` the same price id
- **AND** the invoice's totals match what the test read before the request

#### Scenario: Line PATCH sending its current, since deactivated, price
- **WHEN** a draft with `discount_percent` 0 has a line of quantity 1 and `tax_rate` 0 linked to a `EUR` price whose `unit_amount` is 1999, an admin then deactivates that price, and a member sends `PATCH` with `{"price": <that price's id>, "quantity": 3, "unit_amount": 1}` to that line
- **THEN** the response is 200 and shows `price` the same price id, `quantity` 3, `unit_amount` 1999 and `total` 5997
- **AND** a fresh read from the database shows the same values

#### Scenario: Line switched to another price
- **WHEN** a draft has a line linked to an active `EUR` price whose `unit_amount` is 1999, and a member sends `PATCH` with `{"price": <another active EUR price of acme with unit_amount 500>, "unit_amount": 1}` to that line
- **THEN** the response is 200 and shows the new `price` and `unit_amount` 500

#### Scenario: Price cleared keeps the unit amount
- **WHEN** a draft has a line linked to an active `EUR` price whose `unit_amount` is 1999, and a member sends `PATCH` with `{"price": null}` to that line
- **THEN** the response is 200 and shows `price` null and `unit_amount` 1999

#### Scenario: Price cleared with a new unit amount
- **WHEN** a draft has a line linked to an active `EUR` price whose `unit_amount` is 1999, and a member sends `PATCH` with `{"price": null, "unit_amount": 1200}` to that line
- **THEN** the response is 200 and shows `price` null and `unit_amount` 1200
- **AND** a following `PATCH` with `{"unit_amount": 1300}` to the same line returns 200 with `unit_amount` 1300

#### Scenario: Line without price needs unit_amount
- **WHEN** a member adds a line with no `price` and no `unit_amount`
- **THEN** the response is 400 with body `{"unit_amount": ["This field is required."]}`

#### Scenario: Inactive price refused
- **WHEN** a member adds a line to a `EUR` draft with `price` set to a deactivated `EUR` price of `acme`
- **THEN** the response is 400 with body `{"price": ["Price is not active."]}`
- **AND** the invoice's line count and totals match what the test read before the request

#### Scenario: Price deactivated before finalize
- **WHEN** a member adds a line linked to an active `EUR` price of `acme` to a `EUR` draft, an admin then deactivates that price, and an admin posts to `finalize/` for the draft
- **THEN** the response is 200 with status `open`
- **AND** the line is still linked to that price, with the `unit_amount` the test read before the deactivation

#### Scenario: Deactivated price keeps issued amount
- **WHEN** a finalized invoice has a line linked to a price, and an admin then deactivates that price
- **THEN** reading the invoice shows the same line `unit_amount` and `total` as the test read before the deactivation

### Requirement: Line price must match invoice currency
A line linked to a price whose currency differs from the invoice's currency SHALL be refused.

#### Scenario: Mismatched price currency
- **WHEN** a member adds a line to a `EUR` draft with `price` set to an active `USD` price of `acme`
- **THEN** the response is 400 with body `{"price": ["Price currency must match the invoice currency (EUR)."]}`
- **AND** the invoice's line count and totals match what the test read before the request

### Requirement: Only drafts can be changed
Each of these SHALL be refused unless the invoice's status is `draft`:
- editing invoice fields;
- deleting the invoice;
- adding, editing or removing its lines.

For a line edit or removal, the check applies to the invoice the line already belongs to, since a line's `invoice` cannot be changed. The check is made against the fresh read of the invoice described in "Balance and state changes are serialized and checked against a fresh read", so a change that waits for a finalize that commits first is refused.

A draft `PATCH` SHALL change only `customer` and `discount_percent`. Every other field sent is ignored, as stated in "Invoice currency is fixed after creation" and "Server-set invoice fields are read-only". A change to `discount_percent` SHALL recompute the line and invoice amounts.

The 409 status is a default to confirm. The inputs say only that such changes are refused.

#### Scenario: Line change on a non-draft refused
- **WHEN** a member adds a line to, edits a line of, or deletes a line of an invoice in status `open`, `paid`, `void` or `uncollectible`
- **THEN** each response is 409 with body `{"detail": "Only draft invoices can be changed."}`
- **AND** the invoice's lines, `subtotal`, `discount`, `tax` and `total` match what the test read before the request

#### Scenario: Invoice edit or delete on a non-draft refused
- **WHEN** a member sends `PATCH` with `{"discount_percent": "50"}` to, or `DELETE` for, an `open` invoice
- **THEN** each response is 409 with body `{"detail": "Only draft invoices can be changed."}`
- **AND** the invoice still exists, with the `discount_percent` and `total` the test read before the request

#### Scenario: Draft line removed
- **WHEN** a member deletes one of two lines on a draft
- **THEN** the response is 204
- **AND** the invoice's totals equal those of the remaining line

#### Scenario: Draft PATCH changes customer and discount
- **WHEN** a member sends `PATCH` with `{"customer": <another active acme customer id>, "discount_percent": "50"}` to a draft with one line of quantity 1, `unit_amount` 1000 and `tax_rate` 0
- **THEN** the response is 200 and shows the new `customer`, `discount_percent` `"50.00"`, `discount` 500 and `total` 500

### Requirement: Server-set invoice fields are read-only
The following invoice fields SHALL be read-only:
- `organization`, `number` and `status`
- `subtotal`, `discount`, `tax` and `total`
- `amount_paid`, `amount_credited`, `amount_refunded` and `amount_due`
- `issued_at`, `due_at`, `created_at` and `updated_at`
- `lines`

Values a client sends for them SHALL be ignored, without an error.

Every invoice read SHALL show exactly these keys: `id`, `organization`, `customer`, `currency`, `discount_percent`, `number`, `status`, `subtotal`, `discount`, `tax`, `total`, `amount_paid`, `amount_credited`, `amount_refunded`, `amount_due`, `issued_at`, `due_at`, `period_start`, `period_end`, `created_at`, `updated_at` and `lines`. `subscriptions-billing` adds `subscription` to this set. `organization` SHALL be shown as the organization's id, not its slug, and `customer` as the customer's id.

Every invoice read SHALL include `lines`: the list of the invoice's lines, each in the line read form given in "Adding lines to a draft". Lines are created and changed only through `invoice-lines/`.

`Invoice` SHALL also have nullable `period_start` and `period_end` datetimes, created by this component's migrations. Every invoice this component creates SHALL leave them null. Every invoice read SHALL show them, and they SHALL be read-only: values a client sends for them are ignored, without an error. Only `subscriptions-billing` sets them. The `subscription` foreign key that `subscriptions-billing` adds to `Invoice`, and its read-only rule, are defined and tested by that component.

#### Scenario: Client values ignored
- **WHEN** a member creates an invoice and also sends these values:
  - `organization` set to the `beta` id
  - `number` `"INV-999999"` and `status` `"paid"`
  - `total` 1 and `amount_due` 0
  - `issued_at` `"2020-01-01T00:00:00Z"`
- **THEN** the response is 201 and shows `organization` equal to `acme`'s id, `number` null, status `draft`, `total` 0, `amount_due` 0 and `issued_at` null
- **AND** a fresh read from the database shows the same values

#### Scenario: Invoice read keys
- **WHEN** a member of `acme` creates a draft, and a viewer then sends `GET` for its detail and lists `…/invoices/`
- **THEN** the create response, the detail response and the draft's item in the list each have exactly the keys `id`, `organization`, `customer`, `currency`, `discount_percent`, `number`, `status`, `subtotal`, `discount`, `tax`, `total`, `amount_paid`, `amount_credited`, `amount_refunded`, `amount_due`, `issued_at`, `due_at`, `period_start`, `period_end`, `created_at`, `updated_at` and `lines`
- **AND** `organization` equals `acme`'s id, `customer` equals the customer's id, and `period_start` and `period_end` are null

#### Scenario: Invoice read includes its lines
- **WHEN** a draft has two lines and a viewer sends `GET` for the invoice detail and for each line's detail
- **THEN** the invoice response has a `lines` list of two items, each equal to the response for that line's detail
- **AND** a member's `PATCH` to the draft with `{"lines": []}` returns 200 and the draft still has both lines
