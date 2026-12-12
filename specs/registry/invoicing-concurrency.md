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
