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
