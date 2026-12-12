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
