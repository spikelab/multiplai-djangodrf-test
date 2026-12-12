# Capability: invoicing-wiring

## ADDED Requirements

### Requirement: Invoicing and payments apps are installed and check clean
The apps `invoicing` and `payments` SHALL be in `INSTALLED_APPS` (R1). Their viewsets SHALL be on the tenant router (R11) and SHALL use the tenant base viewset (R20). `Invoice`, `LineItem`, `InvoiceSequence`, `Payment`, `Refund` and `CreditNote` SHALL each be registered in Django admin (R12). Together these SHALL raise no system-check message at `fail_level=WARNING`.

#### Scenario: System check stays clean
- **WHEN** `tests/test_smoke.py` runs the system check at `fail_level=WARNING` with both apps installed
- **THEN** the check reports no errors and no warnings

#### Scenario: Every new model is in admin
- **WHEN** a test inspects `django.contrib.admin.site._registry`
- **THEN** `Invoice`, `LineItem`, `InvoiceSequence`, `Payment`, `Refund` and `CreditNote` are all present

#### Scenario: Migrations agree with models
- **WHEN** the migrations check test (R25) runs `migrate` on an empty SQLite file and then `makemigrations --check --dry-run`
- **THEN** `migrate` completes, and `makemigrations` reports no changes for `invoicing` or `payments`

### Requirement: Routes for invoices and money records
Under `/api/orgs/<slug>/`, the tenant router SHALL expose these routes:
- `invoices/`, with the actions `invoices/<id>/finalize/`, `invoices/<id>/void/` and `invoices/<id>/mark-uncollectible/`
- `invoice-lines/`
- `payments/`
- `refunds/`
- `credit-notes/`

Each action is a `POST`.

#### Scenario: Routes resolve
- **WHEN** an admin of organization `acme` sends `GET` to each of `/api/orgs/acme/invoices/`, `/api/orgs/acme/invoice-lines/`, `/api/orgs/acme/payments/`, `/api/orgs/acme/refunds/` and `/api/orgs/acme/credit-notes/`
- **THEN** each response is 200 with a paginated JSON list

### Requirement: Test factories for invoicing records
`tests/factories.py` SHALL define one plain function for each of `Invoice`, `LineItem`, `Payment`, `Refund` and `CreditNote`. Each function SHALL save one valid row and return it. Callers can override any field through keyword arguments.

#### Scenario: Factories build valid rows
- **WHEN** a test calls each of the five factory functions with no arguments other than the parent objects it needs
- **THEN** each returns a saved instance whose `full_clean()` raises no error

# Capability: invoicing-access

## ADDED Requirements

### Requirement: Invoicing endpoints are tenant-scoped
The invoice, line, payment, refund and credit note viewsets SHALL inherit the tenant base viewset's cross-organization 404 rule (R20). Every id a request links to another record (`invoice`, `payment`, `price` and `customer`) SHALL be looked up only among the organization's own records. An id that belongs to another organization SHALL get 400 with the standard `Invalid pk` error on that field.

#### Scenario: Other organization's records are not found
- **WHEN** a user who is an owner of organization `beta` only requests `GET`, `PATCH` or `DELETE` on an invoice, a line, a payment, a refund or a credit note of organization `acme`, using `acme`'s slug
- **THEN** each response is 404
- **AND** the record is unchanged when the test reads it again after the request

#### Scenario: Records from another organization cannot be linked
- **WHEN** an admin of `acme` creates a line, a payment, a refund or a credit note in `acme` that points at an invoice or payment id belonging to `beta`
- **THEN** the response is 400
- **AND** the body is `{"<field>": ["Invalid pk \"<id>\" - object does not exist."]}`, where `<field>` is `invoice` or `payment`

#### Scenario: Price from another organization cannot be linked
- **WHEN** a member of `acme` adds a line to an `acme` draft with `price` set to the id of an active `beta` price in the draft's currency
- **THEN** the response is 400 with body `{"price": ["Invalid pk \"<id>\" - object does not exist."]}`
- **AND** the draft's line count and totals match what the test read before the request

### Requirement: Viewers can read every invoicing record
A viewer SHALL be able to list and retrieve invoices, lines, payments, refunds and credit notes.

#### Scenario: Viewer reads
- **WHEN** a viewer of `acme` sends `GET` to the list and detail routes of invoices, lines, payments, refunds and credit notes
- **THEN** every response is 200

### Requirement: Viewers cannot write invoicing records
Every write a viewer attempts on an invoicing route SHALL be refused.

#### Scenario: Viewer write refused
- **WHEN** a viewer of `acme` attempts any of these:
  - `POST`, `PATCH` or `DELETE` on invoices or lines
  - `POST` to finalize, void or mark-uncollectible
  - `POST` on payments, refunds or credit notes
- **THEN** each response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** the row count of each invoicing table and the invoice's status and amounts match what the test read before the requests

### Requirement: Members draft invoices and record payments
A member SHALL be able to do the following:
- create invoices;
- edit and delete draft invoices;
- create, edit and delete lines on draft invoices;
- create payments.

Invoices and lines are edited with `PATCH` only. `PUT` SHALL not be offered on invoices or invoice lines. The write minimum of both viewsets is `member`, so under the tenant-access rule for methods not offered, a member, admin or owner who sends `PUT` gets 405 with body `{"detail": "Method \"PUT\" not allowed."}`, and a viewer gets 403 with body `{"detail": "You do not have permission to perform this action."}`.

#### Scenario: Member drafts and pays
- **WHEN** a member of `acme` creates an invoice, adds a line, edits the line, and records a payment on an open invoice
- **THEN** the create responses are 201 and the edit response is 200

#### Scenario: Member deletes a draft
- **WHEN** a member of `acme` sends `DELETE` for a draft invoice
- **THEN** the response is 204 and the invoice and its lines no longer exist

#### Scenario: PUT is not offered on invoices and lines
- **WHEN** a member, and then an owner, sends `PUT` with all writable fields to a draft invoice and to one of its lines, and a viewer sends the same requests
- **THEN** each member and owner response is 405 with body `{"detail": "Method \"PUT\" not allowed."}`, and each viewer response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** the invoice and the line match what the test read before the requests

### Requirement: Only admins and above finalize, void, write off, refund and credit
Finalize, void, mark-uncollectible, refund creation and credit note creation SHALL require the admin or owner role.

#### Scenario: Member refused privileged actions
- **WHEN** a member of `acme` sends `POST` to `finalize/`, `void/` or `mark-uncollectible/`, or `POST` to `refunds/` or `credit-notes/`
- **THEN** each response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** the invoice's status, number, `amount_refunded`, `amount_credited` and `amount_due` match what the test read before the requests

#### Scenario: Admin and owner allowed privileged actions
- **WHEN** an admin, and separately an owner, of `acme` finalizes a draft, records a refund, issues a credit note, marks an open invoice uncollectible and voids it
- **THEN** each response is 200 for an action, or 201 for a create

### Requirement: Payments, refunds and credit notes are immutable
Payments, refunds and credit notes SHALL support create, list and retrieve only. This is a default chosen here; the plan does not state it.

#### Scenario: Update or delete refused
- **WHEN** an owner of `acme` sends `PUT`, `PATCH` or `DELETE` to the detail route of a payment, a refund or a credit note
- **THEN** the response is 405 with body `{"detail": "Method \"<METHOD>\" not allowed."}`
- **AND** the record's fields match what the test read before the request

# Capability: invoice-drafts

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

# Capability: invoice-money

## ADDED Requirements

### Requirement: Line amounts use half-up rounding in integer minor units
Each line amount SHALL be an integer in minor units, computed as follows:
- `subtotal` = quantity × unit_amount
- `discount` = round_half_up(subtotal × discount_percent / 100), where `discount_percent` is the invoice's
- `tax` = round_half_up((subtotal − discount) × tax_rate / 100)
- line `total` = subtotal − discount + tax

The arithmetic SHALL use `Decimal` with `ROUND_HALF_UP`.

#### Scenario: Discount at exactly half a minor unit rounds up
- **WHEN** a draft has `discount_percent` `"10"` and one line with quantity 1, `unit_amount` 25 and `tax_rate` 0
- **THEN** the line's discount is 3 (2.5 rounded half up, not 2) and its total is 22

#### Scenario: Tax at exactly half a minor unit rounds up
- **WHEN** a draft has `discount_percent` 0 and one line with quantity 1, `unit_amount` 50 and `tax_rate` `"1"`
- **THEN** the line's tax is 1 (0.5 rounded half up, not 0) and its total is 51

#### Scenario: Tax applies after discount
- **WHEN** a draft has `discount_percent` `"50"` and one line with quantity 1, `unit_amount` 1000 and `tax_rate` `"10"`
- **THEN** the line shows discount 500, tax 50 and total 550

### Requirement: Invoice totals are sums of line amounts
The invoice's `subtotal`, `discount`, `tax` and `total` SHALL each be the sum of the corresponding line amounts. They SHALL not be recomputed from invoice-level sums.

#### Scenario: Totals equal line sums, not invoice-level rounding
- **WHEN** a draft has `discount_percent` `"10"` and two lines, each with quantity 1, `unit_amount` 25 and `tax_rate` 0
- **THEN** the invoice shows `subtotal` 50, `discount` 6 and `total` 44
- **AND** the discount is the sum 3 + 3, not round_half_up(50 × 10 / 100) = 5

### Requirement: Invoice amount fields
Each invoice SHALL show the following amounts, each as an integer in minor units:
- `amount_paid`: the sum of its payments
- `amount_credited`: the sum of its credit notes
- `amount_refunded`: the sum of refunds on its payments
- `amount_due`: `total` − `amount_paid` − `amount_credited`

#### Scenario: Amounts after mixed movements
- **WHEN** an open invoice with `total` 10000 receives a payment of 3000 and a credit note of 2000, and the payment is then refunded by 500
- **THEN** the invoice shows `amount_paid` 3000, `amount_credited` 2000, `amount_refunded` 500 and `amount_due` 5000

### Requirement: No float in money code
The `invoicing` and `payments` app code SHALL not use `float` for any money value or percentage.

#### Scenario: Grep finds no float money use
- **WHEN** `grep -rn float invoicing payments --include=*.py --exclude-dir=migrations` runs
- **THEN** it prints no line that converts, stores or computes a money amount or percentage

# Capability: invoice-lifecycle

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

# Capability: invoice-numbering

## ADDED Requirements

### Requirement: Sequential per-organization invoice numbers
Finalize SHALL assign the organization's next number in the form `INV-` followed by six zero-padded digits, starting at `INV-000001`. The number SHALL come from the organization's `InvoiceSequence` row. A database constraint SHALL keep `(organization, number)` unique.

Each `InvoiceSequence` row SHALL store `last_number`, a non-negative integer: the numeric part of the last number issued in the organization, or 0 when none has been issued. Finalize SHALL add 1 to `last_number`, save it, and use the new value as the numeric part of the invoice's number.

#### Scenario: Consecutive numbers
- **WHEN** an admin finalizes two drafts in `acme` in turn
- **THEN** they show `INV-000001` and then `INV-000002`
- **AND** `acme`'s `InvoiceSequence` row has `last_number` 2

#### Scenario: Each organization numbers separately
- **WHEN** `acme` has already finalized `INV-000001` and `INV-000002`, and an admin of `beta` finalizes `beta`'s first draft
- **THEN** that invoice shows `INV-000001`

#### Scenario: Duplicate number rejected by the database
- **WHEN** a test saves a second `acme` invoice with a number another `acme` invoice already has
- **THEN** an `IntegrityError` is raised

### Requirement: Numbers are never reused
A number once assigned SHALL never be assigned again in the same organization, including after the invoice is voided. Issued invoices SHALL not be deleted when a record they reference is deleted. Every foreign key from `Invoice` to another model SHALL use `on_delete=PROTECT`. This covers its customer. The `subscription` foreign key that `subscriptions-billing` adds to `Invoice` is specified by that component. Deleting such a record, including in Django admin, is therefore refused while invoices reference it.

The other foreign keys of this component SHALL use these `on_delete` rules:
- `LineItem.invoice`: `CASCADE`, so deleting a draft removes its lines.
- `LineItem.price`: `PROTECT`.
- `Payment.invoice`, `Refund.payment` and `CreditNote.invoice`: `PROTECT`.

Deleting a price, payment or invoice that one of these records points at is therefore refused with `django.db.models.ProtectedError`, including in Django admin, and nothing is deleted.

Django admin SHALL be view-only for adding and changing `Invoice`, `LineItem`, `Payment`, `Refund`, `CreditNote` and `InvoiceSequence`, as it is for `AuditLog`. Staff can open the changelist and change page of each of these models, but Django admin's add and change permissions SHALL be false for all six, whatever the invoice's status, so their add pages and a posted change form return 403 and change nothing. This covers every field of `Invoice`, including `number`, `status`, the totals and amounts, `period_start` and `period_end`, and the `subscription` field that `subscriptions-billing` adds. No admin page of another model SHALL offer an inline that adds or changes rows of these six models. Admin therefore cannot create an invoice or a money record, change an invoice's number, status, amounts or lines, or change an `InvoiceSequence` row, and the numbering, draft-only and amount-limit rules of this component hold for every record admin shows. Invoices and money records are created and changed only through this component's API and services and through `subscriptions-billing`.

Issued invoices and money records SHALL not be deleted in Django admin. For an invoice whose status is not `draft`, a line of such an invoice, and every `Payment`, `Refund`, `CreditNote` and `InvoiceSequence` row, Django admin's delete permission SHALL be false, so its delete page returns 403. Django admin SHALL offer no bulk delete action for `Invoice`, `LineItem`, `Payment`, `Refund`, `CreditNote` or `InvoiceSequence`. A draft invoice, with its lines, can still be deleted from its own admin delete page.

The Django admin delete of a draft invoice is a guarded change under the shared rule in "SQLite stays the database" (tenancy-core), because it depends on the invoice's stored status. A posted delete confirmation SHALL run in one transaction. Its first statement SHALL take SQLite's write lock with an update to the invoice's row that leaves its values unchanged. Only then SHALL it re-read the invoice and check its status against that fresh read, never against the status read when the delete page or its permission check was first served. The checks run in this order, and the first that fails decides the response:
1. The invoice no longer exists on the fresh read: nothing is deleted, and the response is Django admin's usual response for a missing object, a redirect to the admin index.
2. The invoice's status on the fresh read is not `draft`: the response is 403, and nothing is deleted.
3. Otherwise the draft and its lines are deleted in that transaction.

The admin delete therefore takes part in the serialization of "Balance and state changes are serialized and checked against a fresh read". An admin delete that waits for a finalize which commits first gets 403 and deletes nothing, so an issued invoice is never deleted in admin. An API operation that waits for an admin delete which commits first gets the step 3 response stated there. If the write lock still cannot be taken when SQLite's busy timeout expires, the admin delete SHALL be rolled back, delete nothing and respond with status 409 and a page showing the message "The invoice is being changed by another request. Try again." It SHALL NOT give a 500 or a raw database-locked error.

A single line SHALL not be deleted on its own in Django admin, whatever its invoice's status. The `LineItem` admin delete page SHALL return 403 on `GET` and `POST` for every line, including a line of a draft, and delete nothing. A draft's lines are deleted in admin only as part of deleting the whole draft from the `Invoice` admin delete page, and the draft's lines do not block that delete. A draft's stored totals therefore always equal the sum of its lines' amounts in admin as well.

An organization's `InvoiceSequence` `last_number` is never lowered, and deleting an invoice never changes it. A number used by an invoice that is later deleted, by any means, is therefore still never issued again while the organization's `InvoiceSequence` row exists.

#### Scenario: Voided number not reused
- **WHEN** `acme` finalizes `INV-000001`, voids it, and finalizes another draft
- **THEN** the new invoice shows `INV-000002`

#### Scenario: Deleting a referenced customer is refused
- **WHEN** a test calls `delete()` on the customer of a finalized `acme` invoice
- **THEN** `django.db.models.ProtectedError` is raised
- **AND** the invoice still exists with the number the test read before the call

#### Scenario: Deleting a referenced price, payment or invoice is refused
- **WHEN** a test calls `delete()` on a price linked by a line of a finalized invoice, on a payment that has a refund, and on an open invoice that has a payment and a credit note
- **THEN** each call raises `django.db.models.ProtectedError`
- **AND** the price, the line, the payment, the refund, the invoice and the credit note all still exist, and the invoice's totals and amounts match what the test read before the calls

#### Scenario: Django admin refuses deleting issued records
- **WHEN** a superuser sends `GET` and then `POST` to the Django admin delete page of an open invoice, a line of that invoice, a payment, a refund, a credit note and `acme`'s `InvoiceSequence` row
- **THEN** each response is 403
- **AND** every one of those rows still exists, and the changelist of each of the six models offers no `delete_selected` action

#### Scenario: Django admin refuses adding and changing invoicing records
- **WHEN** a superuser sends `GET` to the Django admin add page of each of `Invoice`, `LineItem`, `Payment`, `Refund`, `CreditNote` and `InvoiceSequence`, and posts the change form of an open invoice with a different `number` and `status`, of a draft invoice with a different `discount_percent`, of a line of the open invoice with a different `quantity`, of a payment with a larger `amount`, and of `acme`'s `InvoiceSequence` row with a lower `last_number`
- **THEN** each response is 403
- **AND** the row counts of the six models and every field of the posted rows match what the test read before the requests
- **AND** `GET` on the change page of the open invoice returns 200

#### Scenario: Draft deleted in Django admin
- **WHEN** a superuser posts the Django admin delete confirmation for a draft invoice with one line
- **THEN** the response is a redirect, and the draft and its line no longer exist

#### Scenario: Admin draft delete takes the write lock first
- **WHEN** a test captures the SQL that a superuser's posted Django admin delete confirmation for a draft invoice with one line runs
- **THEN** the first statement run inside the delete's transaction is an `UPDATE` of the invoice's row
- **AND** every `SELECT` of the invoice made for the status check comes after that `UPDATE`

#### Scenario: Admin draft delete loses to a finalize
- **WHEN** a superuser posts the Django admin delete confirmation for a draft invoice with one line, and a hook the test installs in the invoice admin's delete finalizes that draft as an admin after the delete page's permission check and before the delete's transaction starts
- **THEN** the response is 403
- **AND** the invoice and its line still exist, the invoice reads `open` with the number, `issued_at`, `due_at` and `total` its finalize left, and exactly one `invoice.finalized` audit row exists for it

#### Scenario: Admin draft delete write lock not obtained in time
- **WHEN** a test patches the invoice-row update inside the Django admin draft delete to raise `django.db.OperationalError("database is locked")`, and a superuser posts the delete confirmation for a draft invoice with one line
- **THEN** the response status is 409 and the page shows "The invoice is being changed by another request. Try again."
- **AND** the draft and its line still exist, with the fields the test read before the request

#### Scenario: Single draft line cannot be deleted in Django admin
- **WHEN** a superuser sends `GET` and then `POST` to the Django admin `LineItem` delete page of one of two lines on a draft
- **THEN** each response is 403
- **AND** the draft still has both lines, and its `subtotal`, `discount`, `tax` and `total` match what the test read before the requests and equal the sums of its lines' amounts

#### Scenario: Number of a deleted invoice not reissued
- **WHEN** `acme` has finalized `INV-000001` and `INV-000002`, a test removes the `INV-000002` invoice, which has no money records, with a queryset `delete()`, and an admin then finalizes another draft
- **THEN** the new invoice shows `INV-000003`

### Requirement: Missing sequence row is created safely
If the organization has no `InvoiceSequence` row at finalize, finalize SHALL create one. The new row's `last_number` SHALL be the highest numeric part of the numbers already used by that organization's invoices, or 0 when it has none; finalize then adds 1 to it as usual. A database constraint SHALL keep `InvoiceSequence` unique per organization. The row is created inside the finalize transaction, after the write lock described in "Balance and state changes are serialized and checked against a fresh read" is taken.

#### Scenario: Sequence row recreated after deletion
- **WHEN** `acme` has finalized `INV-000003`, a test deletes `acme`'s `InvoiceSequence` row, and an admin finalizes another draft
- **THEN** the new invoice shows `INV-000004`
- **AND** `acme` has exactly one `InvoiceSequence` row, with `last_number` 4

#### Scenario: First finalize with no sequence row
- **WHEN** an organization that has never finalized an invoice and has no sequence row finalizes its first draft
- **THEN** the invoice shows `INV-000001` and one `InvoiceSequence` row exists for the organization, with `last_number` 1

#### Scenario: Second sequence row rejected by the database
- **WHEN** a test saves a second `InvoiceSequence` row for an organization that already has one
- **THEN** an `IntegrityError` is raised

# Capability: invoice-payments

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

# Capability: payment-refunds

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

# Capability: invoice-credit-notes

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

# Capability: invoicing-concurrency

## ADDED Requirements

### Requirement: Balance and state changes are serialized and checked against a fresh read
The operations below are guarded changes under the shared rule in "SQLite stays the database" (tenancy-core). Each SHALL run inside one `transaction.atomic` block.

The six balance and state operations are:
- finalize
- void
- mark-uncollectible
- payment creation
- refund creation
- credit note creation

The six draft operations, guarded by the draft-only rule and the archived-customer rule, are:
- invoice creation
- draft invoice `PATCH`
- draft invoice `DELETE`
- line creation
- line edit
- line deletion

The first statement inside that block SHALL take SQLite's write lock with an update that leaves the stored values unchanged:
- for invoice creation, an update to the row of the customer named in the request;
- for a refund, an update to the row of the invoice the payment belongs to;
- for line creation, an update to the row of the invoice named in the request;
- for line edit and line deletion, an update to the row of the invoice the line belongs to;
- for every other operation, an update to the invoice's row.

Only then SHALL each operation re-read from the database the rows it checks:
- the invoice, and for a refund also the payment and its refund total;
- for line edit and line deletion, the line;
- the customer, when invoice creation or a draft `PATCH` sets it;
- the price, when line creation or line edit sets it;
- for a request to this component's routes, the requesting user's membership in the organization.

Every check SHALL be made against that fresh read, never against an instance the caller passed in or a read made before the block. Finalize SHALL also read the organization's `InvoiceSequence` row inside the same block, after the write lock is taken, and create it there when it is missing. These re-reads SHALL also use `select_for_update`, which is kept so the code stays correct on databases with row locks. On SQLite, which this project uses, `select_for_update` takes no lock, and the operations SHALL NOT rely on it.

The checks run in this order, and the first that fails decides the response:
1. The caller no longer has a membership in the organization: 404 with body `{"detail": "Not found."}`.
2. The caller's current role no longer meets the action's minimum role: 403 with body `{"detail": "You do not have permission to perform this action."}`.
3. A record the operation acts on no longer exists. An invoice or line named in the URL gets 404 with body `{"detail": "Not found."}`. An invoice, payment, customer or price named in the body gets 400 with body `{"<field>": ["Invalid pk \"<id>\" - object does not exist."]}`.
4. The operation's own checks, in this order:
   - finalize, void and mark-uncollectible: the status (409 with the refused-transition body), then for finalize the line count (400);
   - payment creation: status, currency, then amount, as stated in "Recording a payment";
   - refund creation: the refund limit;
   - credit note creation: status, then amount;
   - invoice creation: the customer's archived state (400 with body `{"customer": ["Customer is archived."]}`);
   - draft `PATCH`: the draft status (409 with body `{"detail": "Only draft invoices can be changed."}`), then, when it sets `customer`, the customer's archived state;
   - draft `DELETE` and line deletion: the draft status;
   - line creation and line edit: the invoice's draft status, then, when the request sets `price`, the price's active state and then its currency.

Steps 1 and 2 apply to requests to this component's routes. When another component calls the finalize service, such as `subscriptions-billing` on subscription create or in `run_billing`, the finalize service makes steps 3 and 4 only, and that component checks its own caller as it states.

A concurrent operation therefore waits until the first one commits and then checks against the committed state. It gets the response it would get had it run after the first one: the normal success, or the normal refusal, such as 400 with the amount-due error or 409 with the refused-transition error. In particular:
- A draft `PATCH` or `DELETE`, or a line creation, edit or deletion, that waits for a finalize which commits first gets 409 with body `{"detail": "Only draft invoices can be changed."}`. An issued invoice's lines and totals therefore never change.
- An invoice creation or draft `PATCH` that waits for an archive of the customer it sets gets 400 with body `{"customer": ["Customer is archived."]}`.
- A line creation or edit that waits for a deactivation of the price it sets gets 400 with body `{"price": ["Price is not active."]}`.
- An operation that waits for a deletion of the draft or line it acts on gets the step 3 response.
- An operation whose caller was removed or demoted by a membership change that commits first gets the step 1 or step 2 response.

Two of these operations racing each other, or racing a membership, customer or price change, SHALL never give a 500 or a database-locked error, and the loser of a refusal writes no change and no audit row.

SQLite waits for the write lock only up to its busy timeout, which is the `sqlite3` default because `DATABASES` stays unchanged. If another writer, such as a `run_billing` period, holds the lock longer, the operation gets an `OperationalError` with message `database is locked`. The operation SHALL then be rolled back. Nothing is changed and no audit row is written. The services, including the finalize service, SHALL not catch or convert that error: they pass the `django.db.OperationalError` on to their caller unchanged, with its `database is locked` message. This is the only form in which the finalize service reports a locked database. Its other refusals, such as a refused transition or a draft with no lines, are never reported as an `OperationalError`.

Only the API turns that error into a response. For an API request to any of the twelve operations, the API SHALL respond 409 with body `{"detail": "The invoice is being changed by another request. Try again."}`. This 409 response applies only to API requests. Callers outside the API, such as `run_billing` in `subscriptions-billing`, receive the `OperationalError` itself, and what they do with it is specified by `subscriptions-billing`.

#### Scenario: Services take the write lock first and re-read inside the transaction
- **WHEN** a test captures the SQL each of the six balance and state operations runs, wraps `QuerySet.select_for_update` with a spy, and performs each operation
- **THEN** for each operation, the first statement run inside the atomic block is an `UPDATE` of the invoice's row
- **AND** the spy records a call on the `Invoice` queryset made after that statement while `transaction.get_connection().in_atomic_block` is true
- **AND** for finalize, it also records a call on the `InvoiceSequence` queryset

#### Scenario: Draft operations take the write lock first
- **WHEN** a test captures the SQL that invoice creation, draft `PATCH`, draft `DELETE`, line creation, line edit and line deletion each run through the API, and wraps `QuerySet.select_for_update` with a spy
- **THEN** for invoice creation, the first statement run inside the atomic block is an `UPDATE` of the customer's row, and for each other operation an `UPDATE` of the invoice's row
- **AND** every `SELECT` of the invoice, the line, the customer and the caller's membership made for the operation's checks comes after that `UPDATE`
- **AND** the spy records a call on the `Customer` queryset for invoice creation, and on the `Invoice` queryset for each other operation, made while `transaction.get_connection().in_atomic_block` is true

#### Scenario: Stale client view does not bypass the limit
- **WHEN** a test loads an open invoice with `amount_due` 1000 into memory, records a payment of 600 through the API, and then calls the payment service with the stale instance and amount 500
- **THEN** the call is refused with the "Amount exceeds the amount due (400)." error
- **AND** the invoice reads status `open`, `amount_paid` 600 and `amount_due` 400

#### Scenario: Two payments at the same time
- **WHEN** an open invoice on a file-based SQLite database has `amount_due` 1000, and a transactional test releases two threads together, each recording a payment of 600 as a member
- **THEN** one response is 201 and the other is 400 with body `{"amount": ["Amount exceeds the amount due (400)."]}`, and neither is 500 or 409
- **AND** the invoice reads `amount_paid` 600 and `amount_due` 400, and exactly one `Payment` row and one `payment.created` audit row exist for it

#### Scenario: Two finalizes at the same time
- **WHEN** an organization on a file-based SQLite database has never finalized an invoice and has two drafts with one line each, and a transactional test releases two threads together, each finalizing one draft as an admin
- **THEN** both responses are 200, the two invoices show `INV-000001` and `INV-000002`, and neither response is 500
- **AND** the organization has exactly one `InvoiceSequence` row

#### Scenario: Same draft finalized twice at the same time
- **WHEN** a draft on a file-based SQLite database has one line of `unit_amount` 1000, and a transactional test releases two threads together, each posting to `finalize/` for it as an admin
- **THEN** one response is 200 and the other is 409 with body `{"detail": "Cannot finalize an invoice with status 'open'."}`, and neither is 500
- **AND** the invoice has one number, and exactly one `invoice.finalized` audit row exists for it

#### Scenario: Line added while the draft is finalized
- **WHEN** a draft with `discount_percent` 0 has one line of quantity 1, `unit_amount` 1000 and `tax_rate` 0, a member adds a second line of `unit_amount` 500, and a hook the test installs in the line service finalizes the draft as an admin after the request's lookup and before its transaction starts
- **THEN** the line response is 409 with body `{"detail": "Only draft invoices can be changed."}`
- **AND** the invoice reads `open` with one line and `total` 1000, and its `invoice.finalized` row's `data` shows `total` 1000

#### Scenario: Line change and finalize at the same time
- **WHEN** a draft on a file-based SQLite database has `discount_percent` 0 and one line of quantity 1, `unit_amount` 1000 and `tax_rate` 0, and a transactional test releases two threads together, one finalizing the draft as an admin and one adding a line of `unit_amount` 500 as a member
- **THEN** the finalize response is 200, the line response is 201 or 409 with body `{"detail": "Only draft invoices can be changed."}`, and neither is 500
- **AND** when the line response is 201 the invoice has two lines and `total` 1500, and when it is 409 the invoice has one line and `total` 1000
- **AND** in both cases the invoice's `total` equals the sum of its lines' totals and equals the `total` in its `invoice.finalized` row's `data`

#### Scenario: Draft PATCH and DELETE lose to a finalize
- **WHEN** a member sends `PATCH` with `{"discount_percent": "50"}` for a draft with one line, and separately `DELETE` for another such draft, and for each request a hook the test installs in the invoice service finalizes that draft as an admin after the request's lookup and before its transaction starts
- **THEN** each response is 409 with body `{"detail": "Only draft invoices can be changed."}`
- **AND** both invoices still exist and read `open`, with the `discount_percent` and `total` their finalize left

#### Scenario: Invoice created while its customer is archived
- **WHEN** a member posts an invoice for an active `acme` customer, and a hook the test installs in the invoice service archives that customer after the request's validation and before its transaction starts
- **THEN** the response is 400 with body `{"customer": ["Customer is archived."]}`
- **AND** the number of `acme` invoices matches what the test counted before the request

#### Scenario: Draft deleted before a line change is made
- **WHEN** a member sends `PATCH` with `{"quantity": 2}` to a line of a draft, and separately posts a new line for another draft, and for each request a hook the test installs in the line service deletes that draft after the request's lookup and before its transaction starts
- **THEN** the `PATCH` response is 404 with body `{"detail": "Not found."}`
- **AND** the line create response is 400 with body `{"invoice": ["Invalid pk \"<id>\" - object does not exist."]}`, and no `LineItem` row exists for either draft

#### Scenario: Caller's role is re-checked on the fresh read
- **WHEN** an admin posts to `finalize/` for a draft with one line, and a hook the test installs in the finalize service changes that admin's membership to `member` after the request's first role check and before its transaction starts
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** the invoice still reads `draft` with `number` null, the organization's `InvoiceSequence` row matches what the test read before the request, and no `invoice.finalized` audit row exists for the invoice

#### Scenario: Caller removed before the change is made
- **WHEN** a member records a payment of 100 on an open invoice, and a hook the test installs in the payment service deletes that member's membership after the request's first role check and before its transaction starts
- **THEN** the response is 404 with body `{"detail": "Not found."}`
- **AND** the invoice's `amount_paid`, `amount_due` and status match what the test read before the request, and no `Payment` row and no `payment.created` audit row exist for it

#### Scenario: Write lock not obtained in time
- **WHEN** a test patches the payment service so that its write-lock update raises `django.db.OperationalError("database is locked")`, and a member records a payment of 100 on an open invoice
- **THEN** the response is 409 with body `{"detail": "The invoice is being changed by another request. Try again."}`
- **AND** the invoice's `amount_paid`, `amount_due` and status match what the test read before the request, and no `Payment` row and no `payment.created` audit row exist for it

#### Scenario: Draft write lock not obtained in time
- **WHEN** a test patches the line service so that its write-lock update raises `django.db.OperationalError("database is locked")`, and a member adds a line to a draft
- **THEN** the response is 409 with body `{"detail": "The invoice is being changed by another request. Try again."}`
- **AND** the draft's line count and totals match what the test read before the request

#### Scenario: Finalize service passes a locked database on to its caller
- **WHEN** a test patches the `InvoiceSequence` update inside the finalize service to raise `django.db.OperationalError("database is locked")`, and calls the finalize service directly for a draft with one line and `actor` None
- **THEN** the call raises `django.db.OperationalError` whose message contains `database is locked`
- **AND** the invoice still reads `draft` with `number`, `issued_at` and `due_at` null, the organization's `InvoiceSequence` row matches what the test read before the call, and no `invoice.finalized` audit row exists for the invoice

# Capability: invoicing-audit

## ADDED Requirements

### Requirement: Audited invoicing events
Each event below SHALL write exactly one audit row through `record_event`. The row SHALL be written in the same transaction as the change, with the `from_state`, `to_state` and actor given in the table. Its `data` SHALL be the object's read serializer output taken at the moment the row is written, inside that same transaction. For an invoice this is the read form given in "Server-set invoice fields are read-only"; for a payment, a refund and a credit note it is the read form given in "Recording a payment", "Recording a refund" and "Issuing a credit note". Later changes to the object SHALL not change a row's `data`. The finalize service SHALL write `invoice.finalized` on every finalize, including the finalizes that `subscriptions-billing` makes on subscription create and in `run_billing`.

| Event | Written when | from_state | to_state | Actor |
|---|---|---|---|---|
| `invoice.finalized` | an invoice is finalized | `draft` | `open` | the actor passed to the finalize service: the requesting user, or null when `run_billing` finalizes |
| `invoice.paid` | an invoice becomes paid | the status before the change (`open` or `uncollectible`) | `paid` | the requesting user; for a zero-total finalize, the actor passed to the finalize service |
| `invoice.voided` | an invoice is voided | the status before the change (`open` or `uncollectible`) | `void` | the requesting user |
| `invoice.marked_uncollectible` | an invoice is marked uncollectible | `open` | `uncollectible` | the requesting user |
| `payment.created` | a payment is recorded | null | null | the requesting user |
| `refund.created` | a refund is recorded | null | null | the requesting user |
| `credit_note.created` | a credit note is issued | null | null | the requesting user |

#### Scenario: One row per event
- **WHEN** an admin finalizes invoice A, records a partial payment P on A, issues a credit note C on A, refunds part of P, marks invoice B uncollectible and voids open invoice D, and right after each event the test captures the read output (`GET` on the detail route) of the object that event names
- **THEN** the audit log has exactly one row for each of `invoice.finalized`, `payment.created`, `credit_note.created`, `refund.created`, `invoice.marked_uncollectible` and `invoice.voided` on the matching objects
- **AND** each row's `data` equals the read output the test captured right after that row's event
- **AND** the `invoice.finalized` row's `data` shows A's `amount_paid` 0 and `amount_credited` 0, although a read of A at the end of the test shows the payment and the credit note

#### Scenario: States recorded on each row
- **WHEN** an admin finalizes an invoice, records a payment on it, marks a second open invoice uncollectible and then voids it
- **THEN** the `invoice.finalized` row has from_state `draft` and to_state `open`
- **AND** the `payment.created` row has from_state and to_state null
- **AND** the `invoice.marked_uncollectible` row has from_state `open` and to_state `uncollectible`
- **AND** the `invoice.voided` row has from_state `uncollectible` and to_state `void`

#### Scenario: Clearing payment writes two rows
- **WHEN** a member records the payment that clears an open invoice
- **THEN** exactly one `payment.created` row and exactly one `invoice.paid` row are written
- **AND** the `invoice.paid` row has from_state `open`, to_state `paid` and that member as actor

#### Scenario: Refused action writes no row
- **WHEN** an admin's void of a paid invoice is refused with 409
- **THEN** the audit row count matches what the test counted before the request

### Requirement: Change and audit row roll back together
If an error is raised after the change and before the transaction commits, the change and its audit row SHALL both be rolled back.

#### Scenario: Forced error rolls back both
- **WHEN** a test patches `record_event` to raise after writing its row, and a member records a payment of 1000 on an open invoice
- **THEN** the request fails
- **AND** the invoice's `amount_paid` matches what the test read before the request
- **AND** no `Payment` row and no `payment.created` audit row exist

# Capability: invoicing-lists

## ADDED Requirements

### Requirement: Invoice list filters
`GET …/invoices/` SHALL accept these filters, which combine with AND:
- `status`
- `customer` (an id)
- `issued_at_after` and `issued_at_before` (dates, both inclusive)

The `customer` filter is matched only among the organization's own customers. A `customer` value that is the id of another organization's customer, or an id that no customer has, SHALL get 200 with `count` 0, null `next` and `previous`, and an empty `results` list. Both cases get the same response, and it never lists another organization's invoices. The tenancy-core rule that refuses a foreign related id with 400 `Invalid pk` covers ids sent in a request body, not query parameters; this 200 empty list is a default chosen here.

#### Scenario: Filter by status and customer
- **WHEN** `acme` has open and paid invoices for customers X and Y, and a viewer requests `?status=open&customer=<X id>`
- **THEN** the response lists exactly X's open invoices

#### Scenario: Filter by a foreign or unknown customer id
- **WHEN** `acme` and `beta` each have a customer with one invoice, and a viewer of `acme` requests `GET /api/orgs/acme/invoices/?customer=<beta customer id>`, and separately `?customer=<an id that no customer has>`
- **THEN** each response is 200 with `count` 0, null `next` and `previous`, and an empty `results` list
- **AND** the two response bodies are identical

#### Scenario: Filter by issued date range
- **WHEN** invoices were issued on 2026-02-28, 2026-03-01, 2026-03-31 and 2026-04-01, and a viewer requests `?issued_at_after=2026-03-01&issued_at_before=2026-03-31`
- **THEN** the response lists exactly the invoices issued on 2026-03-01 and 2026-03-31

### Requirement: Invoice list query count is constant
The invoice list SHALL load related rows with `select_related` and `prefetch_related`, so that its query count does not grow with the number of invoices.

#### Scenario: Same query count for 1 and 10 invoices
- **WHEN** a test measures `GET …/invoices/` with `django_assert_num_queries` for 1 invoice, and again for 10 invoices, each with lines, payments, refunds and credit notes
- **THEN** both requests run the same number of queries

# Capability: invoice-sequence-migration

## ADDED Requirements

### Requirement: Data migration seeds InvoiceSequence rows
An `invoicing` data migration SHALL create one `InvoiceSequence` row for every organization that lacks one. Each new row's `last_number` SHALL be the highest numeric part of the invoice numbers that organization has already used, or 0 when it has none, so that the next finalize assigns the number after it. The migration SHALL use `apps.get_model` only and SHALL have a reverse function that deletes `InvoiceSequence` rows.

#### Scenario: Forward migration seeds sequences
- **WHEN** a test migrates to the step before the data migration, then uses historical models to create:
  - organization `acme` with invoices numbered `INV-000001` and `INV-000007`
  - organization `beta` with no invoices
  - organization `gamma` that already has a sequence row

  and then migrates forward
- **THEN** `acme` and `beta` each have exactly one sequence row
- **AND** `acme`'s row has `last_number` 7 and `beta`'s row has `last_number` 0
- **AND** `gamma`'s sequence row has the values the test read before migrating forward

#### Scenario: Backward migration removes sequences
- **WHEN** the same test migrates back to the step before the data migration
- **THEN** no `InvoiceSequence` rows remain
- **AND** the invoices the test created still exist with their numbers
