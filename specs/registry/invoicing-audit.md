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
