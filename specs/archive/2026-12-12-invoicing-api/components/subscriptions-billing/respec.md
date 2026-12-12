# Respec Proposal: invoicing-api/subscriptions-billing

Proposed spec delta derived from `implementation-notes.md`. **Nothing here has been applied** — no requirements or design file was modified by the build. Apply it deliberately (or fold it into the next change) using the ADDED/MODIFIED/REMOVED delta format.

## ADDED Requirements

### Requirement: Cancel service runs without a requesting user
The cancel service SHALL accept a null acting user together with no required role. Callers that have no API request use it this way, such as the `run_billing` test hooks and service-level tests that pass a stale subscription instance.

When called like this, the service:
- skips the membership re-check (steps 1 and 2 of the shared order in "Subscription writes are checked against a fresh read and lose races cleanly");
- does everything else it does for an API cancel:
  - takes the write lock on the subscription's row;
  - re-reads the subscription;
  - applies the status and `cancel_at_period_end` checks of "Cancel a subscription" to the fresh read;
  - writes only `status` or `cancel_at_period_end`;
  - records `subscription.canceled` or `subscription.cancel_scheduled` with a null actor, in the same transaction.

A refusal from those checks changes nothing and writes no audit row, as it does for an API cancel.

#### Scenario: Immediate cancel with no acting user
- **WHEN** a test calls the cancel service on an `active` subscription with a null acting user, no required role and `at_period_end` false
- **THEN** the subscription reads `canceled`, and its period fields match what the test read before the call
- **AND** exactly one `subscription.canceled` row exists for it, with a null actor, `from_state` `active` and `to_state` `canceled`

#### Scenario: Stale instance with no acting user
- **WHEN** a test loads a due subscription into memory, `run_billing` then advances its period, and the test calls the cancel service with that stale instance, a null acting user, no required role and `at_period_end` false
- **THEN** the subscription reads `canceled`, and its `current_period_start` and `current_period_end` equal the values `run_billing` wrote

_Motivated by:_ Block 5 test_writer (clarify): "The stale-instance service test uses `actor=None, require_role=None`; the spec implies this works (`require_role: str | None`, and run_billing hooks cancel through the service) but never states the null-actor case for this service outright." The null actor on the audit row is my inference: the service has no other actor to record. No note reports a test that asserts it directly.

## MODIFIED Requirements

### Requirement: Create refuses invalid customers and prices
Create SHALL return 400, and create no subscription or invoice, in these cases:

| Case | Error |
|---|---|
| Customer is archived | `{"customer": ["Customer is archived."]}` |
| Customer belongs to another organization, or does not exist | `{"customer": ["Invalid pk \"<id>\" - object does not exist."]}` |
| Price is inactive | `{"price": ["Price is not active."]}` |
| Price's product is inactive | `{"price": ["Product is not active."]}` |
| Price is not recurring | `{"price": ["Price is not recurring."]}` |
| Price belongs to another organization, or does not exist | `{"price": ["Invalid pk \"<id>\" - object does not exist."]}` |

The two "another organization, or does not exist" cases are the related-record check of `tenancy-core`, which is step 3 of the shared order in "Subscription writes are checked against a fresh read and lose races cleanly". Their body is the shared `Invalid pk` body from the global constraints, with `<id>` set to the id the client sent.

#### Scenario: Archived customer
- **WHEN** an admin POSTs a customer whose `archived_at` is set
- **THEN** the response is 400 with `{"customer": ["Customer is archived."]}`, and the subscription and invoice counts the test read beforehand are unchanged

#### Scenario: Customer of another organization
- **WHEN** an admin POSTs the id of a customer that belongs to a different organization
- **THEN** the response is 400 with body `{"customer": ["Invalid pk \"<id>\" - object does not exist."]}`, where `<id>` is that customer's id, and no subscription is created

#### Scenario: Inactive price
- **WHEN** an admin POSTs a recurring price that has been deactivated
- **THEN** the response is 400 with `{"price": ["Price is not active."]}`, and no subscription is created

#### Scenario: Active price of an inactive product
- **WHEN** an admin POSTs an active recurring price whose product has `active` false
- **THEN** the response is 400 with `{"price": ["Product is not active."]}`, and the subscription and invoice counts the test read beforehand are unchanged

#### Scenario: One-off price
- **WHEN** an admin POSTs a price that is not recurring
- **THEN** the response is 400 with `{"price": ["Price is not recurring."]}`, and no subscription is created

#### Scenario: Price of another organization
- **WHEN** an admin POSTs the id of a price that belongs to a different organization
- **THEN** the response is 400 with body `{"price": ["Invalid pk \"<id>\" - object does not exist."]}`, where `<id>` is that price's id, and no subscription is created

_Motivated by:_ Block 3 test_writer (clarify): "The spec only asks for 'an error on `customer`/`price`' for another organization's records. The tests assert the exact `Invalid pk \"<id>\" - object does not exist.` body from the global constraints."

### Requirement: Change the subscription's price
PATCH SHALL apply only `price`. The new price must meet all of these rules:
- it is active;
- it is recurring;
- its product is active;
- it has the same currency, interval and `interval_count` as the current price.

Otherwise the response is 400 and the price is not changed.
- An inactive price, a price of an inactive product or a non-recurring price gives the same messages as create.
- A mismatch gives `{"price": ["New price must have the same currency, interval and interval_count as the current price."]}`.

The price rules SHALL be checked in this order, and the first that fails decides the response:
1. The price is inactive.
2. The price's product is inactive.
3. The price is not recurring.
4. The currency, interval and `interval_count` do not match the current price.

The first three follow the order of "Create refuses invalid customers and prices". A new price that fails one of them and also mismatches the current price gets that rule's message, not the mismatch message.

A valid change SHALL apply from the next period billed. There is no proration and no invoice is created or changed. All other fields are read-only on PATCH.

The rule that the `price` sent must name a price of the subscription's organization is not one of these price rules. It is the related-record check of `tenancy-core`: step 3 of the shared order in "SQLite stays the database", together with "Tenant querysets are filtered by the organization".
- A `price` id that belongs to another organization, or that no price has, on the fresh read SHALL get 400 with body `{"price": ["Invalid pk \"<id>\" - object does not exist."]}`.
- This check runs before the canceled-subscription 409 below and before the price rules, whatever the subscription's status.
- The subscription is unchanged and no audit row is written.

A PATCH sets the price only when the `price` it sends differs from the subscription's `price` on the fresh read described in "Subscription writes are checked against a fresh read and lose races cleanly".
- A `price` equal to the current price on that fresh read is not a price change. A client that sends back the full subscription is one example. In this case:
  - the price rules above are not checked, even if the current price or its product has since been deactivated;
  - the response is 200 with the subscription unchanged;
  - no audit row is written.
- A PATCH that sends no `price` is handled the same way.
- Both are defaults chosen here.

A PATCH that is refused, or that does not change the price, SHALL NOT save the subscription row, so its `updated_at` keeps the value it had before the request. This covers:
- any 400, 403, 404 or 409 response;
- a PATCH that sends no `price`;
- a PATCH that sends the current price.

A valid price change SHALL write `updated_at`, set to the request time, together with `price`.

A price PATCH on a subscription whose status is `canceled` SHALL be refused with 409 and body `{"detail": "Subscription is already canceled."}`.
- This is checked after the related-record check above and before the price rules.
- The subscription is unchanged and no audit row is written.
- This refusal applies only to a PATCH that sets the price. A PATCH on a canceled subscription that sends no `price`, or sends the current price, gets 200 with the subscription unchanged and writes no audit row.

A price PATCH on an `active` subscription with `cancel_at_period_end` true SHALL be allowed like any other valid change: the response is 200 and one `subscription.price_changed` row is written. The run cancels such a subscription at its period end without billing another period, so the new price applies to no invoice.

Both of these rules are defaults chosen here. The inputs say only that a canceled subscription cannot be restarted.

These rules bind the API, and Django admin cannot get around them. Under the operator-admin rule of `tenancy-core`, a price is immutable in Django admin as it is through the API:
- on the `Price` change page, every field except `active` is read-only;
- the `organization` of a customer, product or price is read-only on its change page.

Staff therefore cannot change the `currency`, `interval`, `interval_count`, `type` or `unit_amount` of a subscription's current price. The same-currency, same-interval rule above holds for every price a subscription is ever billed on. Staff can only deactivate the price, which "Renew due subscriptions" covers.

#### Scenario: Valid price change
- **WHEN** an admin PATCHes `price` to another active recurring price with the same currency, interval and interval_count
- **THEN** the response is 200 showing the new price, and the test finds the same invoice count and the same invoice totals as it read before the request

#### Scenario: Different currency refused
- **WHEN** an admin PATCHes `price` to a price in a different currency
- **THEN** the response is 400 with the mismatch message, and the subscription's `price_id`, which the test read before the request, is unchanged

#### Scenario: Different interval refused
- **WHEN** an admin PATCHes a monthly subscription's `price` to a yearly price
- **THEN** the response is 400 with the mismatch message, and the `price_id` is unchanged

#### Scenario: Different interval_count refused
- **WHEN** an admin PATCHes a subscription on a price with interval_count 1 to a price with interval_count 3
- **THEN** the response is 400 with the mismatch message, and the `price_id` is unchanged

#### Scenario: Price of an inactive product refused
- **WHEN** an admin PATCHes `price` to an otherwise compatible active price whose product has `active` false
- **THEN** the response is 400 with `{"price": ["Product is not active."]}`, and the `price_id` is unchanged

#### Scenario: Unsubscribable price is refused before a mismatch
- **WHEN** an admin PATCHes the `price` of an `active` subscription on a USD price to an inactive recurring EUR price
- **THEN** the response is 400 with `{"price": ["Price is not active."]}`, not the mismatch message
- **AND** the `price_id` is unchanged

#### Scenario: Price of another organization or no price
- **WHEN** an admin of `acme` PATCHes `price` twice: first on an `active` `acme` subscription, then on a `canceled` `acme` subscription
- **AND** each time the admin sends it once with the id of a `beta` price that is otherwise compatible, and once with an id that no price has
- **THEN** each response is 400 with body `{"price": ["Invalid pk \"<id>\" - object does not exist."]}`, and none is 409
- **AND** both subscriptions keep the `price_id` and status the test read before the requests
- **AND** the audit row count matches what the test counted before the requests

#### Scenario: Other fields not applied
- **WHEN** an admin PATCHes `status`, `current_period_end`, `cancel_at_period_end` and `customer`
- **THEN** the response is 200, and those fields read the same as the test read before the request

#### Scenario: PATCH sending the current, since deactivated, price
- **WHEN** an `active` subscription's price is deactivated after the subscription was created, and an admin PATCHes the subscription with `price` set to that same price's id
- **THEN** the response is 200 showing the same `price`
- **AND** the subscription's `price_id`, status, `cancel_at_period_end` and period fields match what the test read before the request
- **AND** the audit row count matches what the test counted before the request

#### Scenario: PATCH without a price change on a canceled subscription
- **WHEN** an admin PATCHes a subscription whose status is `canceled`, once with a body that has no `price` and once with `price` set to its current price's id
- **THEN** each response is 200 showing status `canceled` and the same `price`
- **AND** the subscription matches what the test read before the requests, and the audit row count matches what the test counted before the requests

#### Scenario: No-op and refused PATCH leave updated_at unchanged
- **WHEN** an admin PATCHes an `active` subscription three times: once with no `price`, once with `price` set to its current price's id, and once with `price` set to a price in a different currency
- **THEN** after each request the subscription's `updated_at` equals the value the test read before the requests

#### Scenario: Valid price change sets updated_at
- **WHEN** the clock is frozen at time T, and an admin PATCHes `price` to a compatible price
- **THEN** the response is 200, and the subscription's `updated_at` reads T

#### Scenario: Price change on a canceled subscription refused
- **WHEN** an admin PATCHes `price` to an otherwise compatible active price on a subscription whose status is `canceled`
- **THEN** the response is 409 with `{"detail": "Subscription is already canceled."}`
- **AND** the `price_id` and status are unchanged, and the audit row count matches what the test counted before the request

#### Scenario: Price change on a subscription scheduled to cancel
- **WHEN** an admin PATCHes `price` to a compatible price on an `active` subscription with `cancel_at_period_end` true, and `run_billing` then runs past its `current_period_end`
- **THEN** the PATCH response is 200 showing the new price, and one `subscription.price_changed` row is written
- **AND** the run sets the subscription to `canceled` and creates no invoice for it

_Motivated by:_ Block 4 test_writer (clarify):
- "(1) It does not say which refusal wins when a new price both fails a subscribable rule (inactive price, inactive product, not recurring) and mismatches the current price's currency, interval or interval_count. The tests follow the block's step order, so the subscribable check comes first: an inactive EUR price sent to a USD subscription gets `{"price": ["Price is not active."]}`, not the mismatch message."
- "(2) The spec says a no-op or refused PATCH leaves the subscription 'unchanged'. The tests take that to include `updated_at`, so a no-op must not save the row, while a valid change sets `updated_at` to the request time."
- "The spec could state all three."

### Requirement: Subscription events are audited
`record_event` from `tenancy-core` SHALL record these events, each naming the subscription, in the same transaction as the change. Price ids are written as strings, and period starts as ISO 8601 UTC datetimes.

| Event | Recorded when | Actor | `from_state` | `to_state` |
|---|---|---|---|---|
| `subscription.created` | on create | the requesting user | null | `active` |
| `subscription.price_changed` | on a valid price PATCH that sets a price other than the current one on the fresh read | the requesting user | the old price id | the new price id |
| `subscription.cancel_scheduled` | on cancel with `at_period_end` true | the requesting user | `active` | `active` |
| `subscription.renewed` | for each period billed by `run_billing`, or advanced past an existing invoice | null | the previous `current_period_start` | the new `current_period_start` |
| `subscription.canceled` | on immediate cancel | the requesting user | `active` | `canceled` |
| `subscription.canceled` | on cancel at period end, by `run_billing` | null | `active` | `canceled` |

The `data` of a `subscription.created` row and of a `subscription.price_changed` row SHALL be the subscription's read form after the change. This is the same form the subscriptions API returns. On a `subscription.price_changed` row, `data["price"]` is therefore the new price id.

Refused requests write no row. A PATCH that sends no `price`, or sends the subscription's current price, writes no row, as stated in "Change the subscription's price".

Each invoice this component finalizes SHALL also get exactly one `invoice.finalized` row, written by the `invoices-payments` finalize service. On create, its actor is the requesting user. Under `run_billing`, its actor is null.

#### Scenario: Create audited
- **WHEN** an admin creates a subscription
- **THEN** one `subscription.created` audit row exists for it, with that admin as actor, `from_state` null and `to_state` `active`
- **AND** its `data["id"]` is the subscription's id and its `data["status"]` is `active`
- **AND** one `invoice.finalized` row exists for its first invoice, with that admin as actor

#### Scenario: Renewal audited with null actor
- **WHEN** `run_billing` bills a subscription for two periods
- **THEN** two `subscription.renewed` rows exist for it, each with a null actor, and each with `from_state` the period start before that renewal and `to_state` the period start after it
- **AND** two `invoice.finalized` rows exist for the two new invoices, each with a null actor

#### Scenario: Price change audited
- **WHEN** an admin PATCHes a subscription's price from price A to a compatible price B
- **THEN** one `subscription.price_changed` row exists for it, with that admin as actor, `from_state` A's id and `to_state` B's id
- **AND** its `data` is the subscription's read form after the change, with `data["price"]` equal to B's id

#### Scenario: Same price sent writes no row
- **WHEN** an admin PATCHes a subscription on price A with `price` set to A's id
- **THEN** the response is 200, and no `subscription.price_changed` row exists for it, and the audit row count matches what the test counted before the request

#### Scenario: Refused price change writes no row
- **WHEN** an admin's PATCH to a price in a different currency is refused with 400
- **THEN** the audit row count matches what the test counted before the request

#### Scenario: Scheduled cancel audited
- **WHEN** an owner cancels a subscription with an empty body
- **THEN** one `subscription.cancel_scheduled` row exists for it, with that owner as actor, `from_state` `active` and `to_state` `active`, and its `data` shows `cancel_at_period_end` true

#### Scenario: Immediate cancel audited
- **WHEN** an owner cancels a subscription with `at_period_end` false
- **THEN** one `subscription.canceled` row exists for it, with that owner as actor, `from_state` `active` and `to_state` `canceled`

#### Scenario: Period-end cancel audited by the command
- **WHEN** `run_billing` cancels a subscription marked `cancel_at_period_end`
- **THEN** one `subscription.canceled` row exists for it, with a null actor, `from_state` `active` and `to_state` `canceled`

_Motivated by:_
- Block 4 test_writer (clarify): "(3) The audit table gives no `data` for `subscription.price_changed`. The tests expect the subscription's read form after the change (`data["price"]` is the new price id), the same serializer that create uses."
- Block 3 test_writer (clarify): "The `subscription.created` audit test checks only `data["id"]` and `data["status"]`, not the whole serializer output."

The notes do not cover the `data` of `cancel_scheduled`, `renewed` or `canceled` rows beyond what the spec already says, so I left those open.

### Requirement: Uniqueness conflict counted as skipped
If inserting a period's invoice raises `IntegrityError` on the (`subscription`, `period_start`) constraint, the run SHALL roll back that period's transaction and count the period as skipped.

It SHALL then start a new transaction and:
1. take SQLite's write lock with an update to the subscription's row that leaves its values unchanged;
2. only then re-read the subscription and the existing invoice for that period, if one still exists.

This re-read follows the same fresh-read rules as a period under "One transaction per subscription period", and never acts on an instance read earlier in the run. In every case below the period stays counted as skipped exactly once. The first case that applies decides what the run does:

- **Subscription now `canceled`:** the run writes nothing for it and goes on with the next subscription.
- **`current_period_start` already at or past that period's start:** the run continues from the re-read period.
- **`cancel_at_period_end` now set:** the run cancels the subscription under "Cancel at period end during the run". It sets status `canceled`, records `subscription.canceled`, counts the subscription in `subscriptions_canceled`, and leaves its period fields as they were. It does not advance the period.
- **Subscription fails a check in "Renew due subscriptions":** the run writes nothing for it, writes the stderr line that requirement gives, does not advance it, and goes on with the next subscription.
- **No invoice exists for that subscription and period on the re-read**, because it was deleted after the conflict: the run continues from the re-read period. It bills that period as usual under "Renew due subscriptions", in its own period transaction. The newly billed period also counts in `invoices_created` and `subscriptions_billed`.
- **Existing invoice is not an accepted period invoice** (defined below): the run writes nothing for the subscription and does not advance it. It writes one line to stderr, `run_billing: subscription <id> not billed: invoice <invoice id> for period <period_start> cannot be used`, and goes on with the next subscription. Later runs meet the same conflict and report it the same way until an operator resolves it.
- **Otherwise:** the run SHALL take the existing invoice as that period's invoice. It advances `current_period_start` and `current_period_end` to that period without creating or changing any invoice, and records `subscription.renewed`.

An accepted period invoice meets all of these conditions:
- it belongs to the subscription's organization and customer;
- it has the currency of the subscription's current price;
- it has status `open`, `paid` or `uncollectible`.

A draft or a void invoice is not accepted, because a draft can still be deleted and a void invoice bills nothing.

An invoice for a period whose subscription has not advanced can only come from code outside `run_billing`, the API and Django admin, such as the Django shell. Within the system:
- `run_billing` commits each invoice together with its period advance;
- the invoice API ignores the subscription link fields;
- Django admin shows those fields read-only (see "Invoices link to a subscription period").

Such an invoice can disappear between the conflict and the re-read only if it is a draft, through the draft delete of the invoice API or Django admin.

When the run continues from the re-read period, or advances past the existing invoice, it goes on repeating for that subscription until `current_period_end` > now. Later due periods are therefore billed, and `cancel_at_period_end` applies. Later runs never meet the same conflict again for a period the run has advanced past or billed.

Any other error, apart from a locked database, rolls back the current period and ends the run with that error. Periods already committed stay committed.

#### Scenario: Period already invoiced elsewhere
- **WHEN** subscription S is two periods behind, an `open` invoice of S's organization, customer and currency for S's next period has been inserted outside `run_billing` while S's period has not advanced, and the run reaches S
- **THEN** the run completes and reports 1 period skipped
- **AND** that period still has exactly one invoice, the one inserted before the run, with the number and total the test read before the run
- **AND** S's period has advanced past that period, S's second due period has one new invoice, and other due subscriptions in the same run are billed

#### Scenario: Later runs are not stuck
- **WHEN** after that run, `run_billing` runs again at a `--now` one period later
- **THEN** it bills exactly S's next period with one new invoice and reports `periods_skipped=0`

#### Scenario: Unusable existing invoice is not taken
- **WHEN** four subscriptions are each one period behind
- **AND** through the ORM the test inserts an invoice for each one's next period, without advancing it: a draft invoice, a void invoice, an `open` invoice of another customer of the same organization, and an `open` invoice in another currency
- **AND** `run_billing` then runs
- **THEN** the run completes without raising and reports `periods_skipped=4`
- **AND** each of the four subscriptions keeps the period fields the test read before the run, and has no new invoice and no new `subscription.renewed` row
- **AND** each inserted invoice keeps the status, number and total the test read before the run
- **AND** stderr contains one line beginning `run_billing: subscription <id> not billed: invoice` for each of the four subscriptions

#### Scenario: Conflicting invoice deleted before the re-read
- **WHEN** subscription S is one period behind, and a draft invoice of S's organization, customer and currency for S's next period has been inserted through the ORM without advancing S
- **AND** a hook the test installs in `run_billing` deletes that draft after the period's transaction rolls back and before the re-read transaction starts
- **THEN** the run completes without raising and reports `subscriptions_billed=1 invoices_created=1 subscriptions_canceled=0 periods_skipped=1`
- **AND** S's next period has exactly one invoice, a new finalized one created by the run, and S's period has advanced past that period
- **AND** exactly one new `subscription.renewed` row exists for S

#### Scenario: Subscription canceled between the conflict and the re-read
- **WHEN** subscription S is one period behind, and an `open` invoice of S's organization, customer and currency for S's next period has been inserted without advancing S
- **AND** a hook the test installs in `run_billing` cancels S through the cancel service with `at_period_end` false, after the period's transaction rolls back and before the re-read transaction starts
- **THEN** the run completes and reports `periods_skipped=1`
- **AND** S reads `canceled` with the period fields the test read before the run, and no `subscription.renewed` row exists for S

#### Scenario: Cancel scheduled between the conflict and the re-read
- **WHEN** subscription S is one period behind, and an `open` invoice of S's organization, customer and currency for S's next period has been inserted without advancing S
- **AND** a hook the test installs in `run_billing` cancels S through the cancel service with `at_period_end` true, after the period's transaction rolls back and before the re-read transaction starts
- **THEN** the run completes and reports `periods_skipped=1` and `subscriptions_canceled=1`
- **AND** S reads `canceled` with the period fields the test read before the run
- **AND** one `subscription.canceled` row with a null actor exists for S, and no `subscription.renewed` row exists for S

_Motivated by:_
- Block 7 implementer (clarify): "The spec doesn't say what `resolve_conflict` does when the invoice for the period no longer exists. I return `ADVANCED` with the current period end, so the run bills that period."
- Block 7 refactorer (clarify): "The spec's `resolve_conflict` table doesn't cover a conflicting invoice that has been deleted before the re-read. The code returns `ADVANCED` with the current period end so the run goes on and bills the period, and I left that as it was."
- Block 7 test_writer: "The spec doesn't say what `resolve_conflict` does when no invoice exists for the period, so no test covers that case."

The new scenario is therefore not covered by a test yet. Placing the case after the canceled, already-advanced, scheduled-cancel and failed-check cases is my reading. The notes do not say where in the order the code makes this check. The counts in the scenario follow from the design's loop: the skip is counted at the `IntegrityError`, and `ADVANCED` re-enters `bill_next_period`, which bills the period. This means one period is counted both as skipped and as billed. Reviewers should confirm that this is the intended contract before applying the change.

## REMOVED Requirements

## Notes considered and not proposed
- Block 1 test_writer: "The project has no property-testing library (Hypothesis is not installed), so the pure functions in `periods.py` have example tests only." This is a tooling limit. Adding a dependency is forbidden, and the period scenarios are already example-based.
- Block 1 test_writer: the `INSTALLED_APPS` order check lives in the new test file, and the layering change touches a pre-existing test file. Both are test placement. The app order is already fixed in the design's global constraints, so there is no contract change.
- Block 2 test_writer: "`make_subscription` takes `billing_anchor_day` from `current_period_start.day`, which is the UTC day." This already matches "Create a subscription" and "Subscription datetimes are timezone-aware UTC".
- Block 2 test_writer: "the add and change posts don't assert a status code; the spec only requires that nothing is linked". The spec scenario deliberately asserts only on the database, so nothing changes.
- Block 2 implementer: the factory computed `current_period_end` even when one was passed, and the generated `invoicing/0003` had extra dependencies that were removed. Both were local fixes that bring the code into line with the existing design. Neither changes a requirement.
- Block 3 test_writer: "The non-member 404 test also fails today, but only because the route is missing; it relies on the existing tenant guard." The test failed for the expected reason, and the behavior is already specified.
- Block 4 test_writer (second entry): "SPEC_IMPACT: clarify … (no detail given)". There is nothing to act on, and the first Block 4 entry is fully covered above.
- Block 5 test_writer: "I wrote `tests/concurrent_scenarios/subscriptions.py` as test support; the module did not exist yet." This is test infrastructure that D10 already anticipates.
- Block 5 implementer and refactorer: `CancelSerializer` lives in `subscriptions/serializers.py`, not `subscriptions/views.py`. Module placement is a design and block-plan detail, not a requirement. The design or block plan should be updated to match, but no spec text names the module. Also "a POST with no body still gets the `default=True`", which already matches "Cancel a subscription".
- Block 6 test_writer (1), (2) and (5): `reference_snapshot`, `invoice_snapshot` accepting any `line_<column>`, and every hook filtering on `subscriptions.billing_period` because `finalize_invoice` fires its own hook. These are test-helper and hook-seam details that don't change the contract.
- Block 6 test_writer (3): "The `REASON_PERIOD_MISMATCH` test fills `{end}` with the stored `current_period_end` (ISO), which the spec table leaves open." The requirements keep `<reason>` free text, and every scenario matches only the `run_billing: subscription <id> not billed:` prefix. Pinning one of the four reason strings in the spec would be a partial contract. If the reasons should be stable, the design's reason table is the place to fix all four.
- Block 6 test_writer (4): "The hook that cancels a subscription after the run listed it expects an all-zero summary line." This already follows from "One transaction per subscription period": a subscription found canceled on the fresh read is counted nowhere. The existing scenario asserts the two counts that could plausibly be non-zero.
- Block 6 implementer: `run` takes `stdout` but never writes to it, and the `OutcomeKind` member values are lowercase strings. Both are internal interface details of the design. The summary line contract is met by the command.
- Block 7 implementer: "`resolve_conflict`'s `now` parameter is required by the interface but isn't used." Also, Block 6's enum-member test had to change when `ADVANCED` was added. Both are interface and test churn. The design already lists `ADVANCED` among the outcomes.
