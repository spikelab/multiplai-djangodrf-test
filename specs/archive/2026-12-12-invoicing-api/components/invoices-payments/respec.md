# Respec Proposal: invoicing-api/invoices-payments

Proposed spec delta derived from `implementation-notes.md`. **Nothing here has been applied** — no requirements or design file was modified by the build. Apply it deliberately (or fold it into the next change) using the ADDED/MODIFIED/REMOVED delta format.

## ADDED Requirements

### Requirement: Line unit amount cannot be negative
A line's `unit_amount` SHALL be refused when it is below 0, with 400 and body `{"unit_amount": ["Ensure this value is greater than or equal to 0."]}`. This applies on line create, and on line edit wherever the sent `unit_amount` would be applied under the rules in "Adding lines to a draft". A refused request SHALL leave the invoice's lines and totals unchanged.

#### Scenario: Negative unit amount on create
- **WHEN** a member adds `{"invoice": <draft id>, "description": "Refund adjustment", "quantity": 1, "unit_amount": -1}` to a draft
- **THEN** the response is 400 with body `{"unit_amount": ["Ensure this value is greater than or equal to 0."]}`
- **AND** the invoice's line count, `subtotal`, `discount`, `tax` and `total` match what the test read before the request

#### Scenario: Negative unit amount on edit of a line with no price
- **WHEN** a draft has a line with no `price` and `unit_amount` 1000, and a member sends `PATCH` with `{"unit_amount": -1}` to that line
- **THEN** the response is 400 with body `{"unit_amount": ["Ensure this value is greater than or equal to 0."]}`
- **AND** the line still shows `unit_amount` 1000, and the invoice's totals match what the test read before the request

_Motivated by:_ Block 2 test_writer (clarify): "The spec names no error body for a negative `unit_amount`, so I pinned DRF's default `min_value=0` message." The spec already says `unit_amount` is non-negative but gives no response. This writes down the body the build pinned. The tests pinned the create case. The edit case follows from the same field rule, and a test should confirm it before this delta is applied.

### Requirement: Line description length limit
A line's `description` SHALL be at most 500 characters, on line create and on line edit. A longer value SHALL get 400 with body `{"description": ["Ensure this field has no more than 500 characters."]}`, and nothing is stored. Every stored line therefore passes `full_clean()`.

#### Scenario: Description at the limit accepted
- **WHEN** a member adds a line with a `description` of exactly 500 characters, `quantity` 1 and `unit_amount` 1000 to a draft
- **THEN** the response is 201 and shows that `description`

#### Scenario: Over-long description refused on create and edit
- **WHEN** a member adds a line with a `description` of 501 characters, and separately sends `PATCH` with a 501-character `description` to an existing line of a draft
- **THEN** each response is 400 with body `{"description": ["Ensure this field has no more than 500 characters."]}`
- **AND** the invoice's line count and totals, and the existing line's `description`, match what the test read before the requests

_Motivated by:_ Block 2 implementer (clarify): "(1) The line serializers' `description` has a 500-character limit taken from the model field; the spec said only `CharField()`, and without the limit an over-long description would be stored and the saved line would then fail `full_clean()`."

### Requirement: A draft PATCH that changes nothing writes nothing
A draft `PATCH` whose `discount_percent` equals the draft's stored `discount_percent` on the fresh read, compared as a decimal value, SHALL not write `discount_percent`. When the request changes no field, the draft's `updated_at` SHALL keep its stored value. The response is still 200 in the invoice read form.

#### Scenario: Same discount sent again
- **WHEN** a draft has `discount_percent` `"10.00"` and one line, the test reads its `updated_at`, the clock is then advanced, and a member sends `PATCH` with `{"discount_percent": "10"}` to the draft
- **THEN** the response is 200 and shows `discount_percent` `"10.00"` and the same `discount` and `total` as before
- **AND** a fresh read from the database shows the `updated_at` the test read before the request

_Motivated by:_ Block 2 implementer (clarify): "(3) `update_draft` now writes `discount_percent` only when it actually changes, so a no-op discount `PATCH` no longer bumps `updated_at`." The existing "Draft PATCH sending its current, since archived, customer" scenario already treats a resent customer as unchanged. This extends the same rule to `discount_percent` and makes its effect on `updated_at` observable.

### Requirement: Refund and credit note reasons are required
`reason` SHALL be required and SHALL not be blank on refund creation and on credit note creation. A missing value SHALL get 400 with body `{"reason": ["This field is required."]}`. An empty string SHALL get 400 with body `{"reason": ["This field may not be blank."]}`. A refused request creates no record, writes no audit row and leaves the invoice's amounts unchanged.

#### Scenario: Credit note without a reason
- **WHEN** an admin issues a credit note of 100 on an open invoice with no `reason`, and separately with `reason` `""`
- **THEN** the responses are 400 with bodies `{"reason": ["This field is required."]}` and `{"reason": ["This field may not be blank."]}`
- **AND** the invoice's `amount_credited`, `amount_due` and status match what the test read before the requests, and no `CreditNote` row and no `credit_note.created` audit row exist for it

#### Scenario: Refund without a reason
- **WHEN** an admin refunds 100 of a 3000 payment with no `reason`, and separately with `reason` `""`
- **THEN** the responses are 400 with bodies `{"reason": ["This field is required."]}` and `{"reason": ["This field may not be blank."]}`
- **AND** the invoice's `amount_refunded` matches what the test read before the requests, and no `Refund` row and no `refund.created` audit row exist for the payment

_Motivated by:_ Block 7 test_writer (clarify): "The spec does not say whether `reason` may be blank; the tests require it to be present and not blank, as refunds do."

### Requirement: Audit object types of invoicing records
Each invoicing audit row's `object_type` SHALL be the model name of the object it records: `invoice` for the `invoice.*` events, `payment` for `payment.created`, `refund` for `refund.created` and `creditnote` (no underscore) for `credit_note.created`. The audit log's `object_type` filter matches these stored values exactly.

#### Scenario: Credit note audit row found by object type
- **WHEN** an admin issues a credit note on an open invoice, and an admin then requests `GET …/audit-log/?object_type=creditnote&object_id=<credit note id>`
- **THEN** the response lists exactly one row, with `action` `credit_note.created`
- **AND** the same request with `object_type=credit_note` lists no rows

_Motivated by:_ Block 7 test_writer (clarify): "The audit row's `object_type` is \"creditnote\" (from `_meta.model_name`)." The event is named `credit_note.created` but its `object_type` is `creditnote`. A client filtering the audit log would otherwise guess wrong. The note pins only `creditnote`. The other three values come from the same mechanism in the design (`record_event` sets `object_type = obj._meta.model_name`).

## MODIFIED Requirements

## REMOVED Requirements

## Notes considered and not proposed
- **Block 1 implementer**: "`PatchUpdateMixin` answers with the serializer it validated with, so `InvoiceViewSet` overrides `partial_update` … to answer in the read form." This is an implementation detail. The spec already requires the read form.
- **Block 1 implementer**: "a change to discount_percent recomputes amounts" was not done in that block because `recalculate_totals` arrived later. This is block sequencing, and the spec stays as written. **Check before merge** that "Draft PATCH changes customer and discount" and "Draft PATCH sending its current, since archived, customer" pass, since both depend on the recompute.
- **Block 1 test_writer**: "`in_atomic_block` is always true because of the outer test transaction, so the spy also checks that the lock `UPDATE` ran before each `select_for_update` call." The contract does not change. However, the "while `transaction.get_connection().in_atomic_block` is true" condition in the two lock-order scenarios of "Balance and state changes are serialized and checked against a fresh read" is always true under pytest-django, so it proves nothing. A future change could replace it with "after the lock `UPDATE`". It is not proposed here because the note is marked none and that requirement would need a full rewrite.
- **Block 1 test_writer**: no `make_line` factory in that block. This is test scaffolding only. "Test factories for invoicing records" already requires the factories.
- **Block 2 test_writer**: the hook race tests simulate a finalize by setting status `open` directly, and Hypothesis is not installed. Both are test-local. Consider rewriting those race tests to use the real finalize service, now that it exists.
- **Block 2 implementer**: "(2) The `update_line`/`delete_line` signatures carry no organization …" and "(4) `get_queryset` now preloads lines". Both are internal. The design already specifies `prefetch_related("lines")`.
- **Block 2 refactorer**: mixin base order. This is internal.
- **Block 3 test_writer**: the migration test allows the `0002`/`0003` migrations, and the sequence test and changed-terms test were built through real calls. These are test choices that fit the spec.
- **Block 3 implementer**: the finalize service reuses the fresh `Organization` read, and `InvoiceSequence` admin was deferred. This is internal, and the admin gap is covered below.
- **Block 4 test_writer**: "payments and credit notes are left as recorded" was checked only through stored amounts because the payments app was not yet installed. The spec is unchanged. **Check** that "Void with partial payment and credit note" now runs against real `Payment`/`CreditNote` rows and the `?invoice=` payments list.
- **Block 5 test_writer**: `assert_invoice_consistent` is conditional on `payments` being installed, `record_event` is called through the module attribute, and `ruff format --check` flags 12 test files. The first two are test or design seams the design already states. The third is tooling, because CI runs only `ruff check`.
- **Block 5 implementer**: `ReadFormMixin` gave payments a crashing PATCH route, so it was split into `ReadFormMixin` and `ReadFormPatchMixin`. The spec ("Payments, refunds and credit notes are immutable") already requires 405, and the fix brings the code into line with it. No spec change is needed.
- **Block 5 refactorer**: `Payment.organization` has `related_name="payments"`. This is not part of any API contract.
- **Block 6 test_writer (1)**: a payment deleted between validation and the transaction gets 400 `{"payment": [Invalid pk]}`. The spec already covers this. Step 3 of "Balance and state changes are serialized and checked against a fresh read" gives the `Invalid pk` 400 for "an invoice, payment, customer or price named in the body", so the test choice matches.
- **Block 6 and 7, test_writer and implementer**: `payments/0001_initial` was regenerated to include `Refund` and `CreditNote` instead of adding new migrations, and "any existing database that already applied `payments/0001` needs rebuilding". No requirement names `payments` migrations, and "Migrations agree with models" still holds. This is a release and process concern: it is safe only if no shared database has applied an earlier `payments/0001`. Confirm before merging.
- **Block 5, 6 and 7 (several roles)**: `Payment`, `Refund` and `CreditNote` were not registered in Django admin, as invoicing-wiring requires. The requirement is correct and stays. **Check** that Block 8, the admin block, registered all six models, and that "Every new model is in admin" and "Django admin refuses adding and changing invoicing records" cover `Payment`, `Refund` and `CreditNote`. The notes do not confirm this.
- **Block 6 and 7, test_writer**: `make_payment` is not `ruff format`-clean. This is tooling only.
- **Block 8 test_writer**: the hook filters on `"invoicing.admin_delete"`, the lock `UPDATE` may carry a string pk, and the test checks Django 5.2 `delete_view` context keys. These are test-local details. The string pk departs from `lock_row`'s `pk: int` contract in the design, not the spec.
- **Block 8 implementer and refactorer**: a custom redirect goes to the changelist, and the delete uses `lock_invoice` instead of calling `lock_row` directly. The spec says only "a redirect" and "first statement … an `UPDATE` of the invoice's row", and both still hold. The design's D11 step 3 wording could say "through `invoicing.services.lock_invoice`", but that is a design edit, not a spec edit.
- **Block 9 test_writer and implementer**: the query count was already constant, and `DateFromToRangeFilter` exposes one form field whose widget yields `issued_at_after`/`issued_at_before`. The spec's parameter names are unchanged. Only a wiring test's expectation was wrong.
- **Block 10 refactorer (clarify)**: the `RunPython` functions are named `seed_sequences`/`remove_sequences`, not `forward`/`reverse`. "Data migration seeds InvoiceSequence rows" names no functions. Only the design's wording differs, and nothing depends on the names.
