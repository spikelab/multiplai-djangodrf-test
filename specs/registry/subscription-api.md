## ADDED Requirements

### Requirement: Subscription endpoints and roles
Subscriptions SHALL be served at `/api/orgs/<slug>/subscriptions/` (list and create) and at `/api/orgs/<slug>/subscriptions/<id>/` (retrieve and PATCH), with a `cancel/` action under the detail route. Every member role, including viewer, can list and retrieve. Only admin and owner can create, PATCH or cancel. Member and viewer receive 403 with `{"detail": "You do not have permission to perform this action."}`, and nothing changes. The tenant guard from `tenancy-core` applies, so a non-member receives 404.

#### Scenario: Viewer reads subscriptions
- **WHEN** a viewer sends GET to the subscriptions list and to one subscription's detail
- **THEN** both responses are 200 and contain that subscription

#### Scenario: Member and viewer refused writes
- **WHEN** a member, and then a viewer, sends POST create, PATCH and POST `cancel/` on subscriptions
- **THEN** each response is 403 with the message above, and the test finds the same subscription count, price, status and `cancel_at_period_end` as it read before the requests

#### Scenario: Non-member gets 404
- **WHEN** a user who is not a member of the organization sends GET to its subscriptions list or to one subscription's detail
- **THEN** the response is 404

#### Scenario: Delete is not offered
- **WHEN** an owner sends DELETE to a subscription detail
- **THEN** the response is 405 and the subscription still exists

### Requirement: Create a subscription
POST to the list SHALL take `customer` and `price`. The first period SHALL start at the creation time. `billing_anchor_day` SHALL be the UTC day of month of that time. The first period's end SHALL follow the period rules. The response SHALL be 201 with status `active` and `cancel_at_period_end` false. `organization`, `status`, the period fields and `billing_anchor_day` are read-only, so values the client sends for them are not applied.

#### Scenario: Admin creates a subscription
- **WHEN** an admin POSTs an active customer and an active monthly recurring price at 2027-01-31T09:00:00Z
- **THEN** the response is 201 with `current_period_start` 2027-01-31T09:00:00Z, `current_period_end` 2027-02-28T09:00:00Z, `billing_anchor_day` 31 and status `active`

#### Scenario: Client-sent server fields are ignored
- **WHEN** an admin POSTs a valid customer and price together with `status` `canceled`, `billing_anchor_day` 5 and a `current_period_start` in 2020
- **THEN** the response is 201 and shows status `active`, the creation-time period start and the creation-day anchor

### Requirement: Create refuses invalid customers and prices
Create SHALL return 400, and create no subscription or invoice, in these cases:

| Case | Error |
|---|---|
| Customer is archived | `{"customer": ["Customer is archived."]}` |
| Customer belongs to another organization, or does not exist | a `customer` field error that the object does not exist |
| Price is inactive | `{"price": ["Price is not active."]}` |
| Price's product is inactive | `{"price": ["Product is not active."]}` |
| Price is not recurring | `{"price": ["Price is not recurring."]}` |
| Price belongs to another organization, or does not exist | a `price` field error that the object does not exist |

#### Scenario: Archived customer
- **WHEN** an admin POSTs a customer whose `archived_at` is set
- **THEN** the response is 400 with `{"customer": ["Customer is archived."]}`, and the subscription and invoice counts the test read beforehand are unchanged

#### Scenario: Customer of another organization
- **WHEN** an admin POSTs the id of a customer that belongs to a different organization
- **THEN** the response is 400 with an error on `customer`, and no subscription is created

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
- **THEN** the response is 400 with an error on `price`, and no subscription is created

### Requirement: Change the subscription's price
PATCH SHALL apply only `price`. The new price must be active, recurring, of an active product, and have the same currency, interval and `interval_count` as the current price. Otherwise the response is 400 and the price is not changed. An inactive price, a price of an inactive product or a non-recurring price gives the same messages as create. A mismatch gives `{"price": ["New price must have the same currency, interval and interval_count as the current price."]}`. A valid change SHALL apply from the next period billed. There is no proration and no invoice is created or changed. All other fields are read-only on PATCH.

That the `price` sent names a price of the subscription's organization is not one of these price rules. It is the related-record check of `tenancy-core` (step 3 of the shared order in "SQLite stays the database", and "Tenant querysets are filtered by the organization"): a `price` id that belongs to another organization, or that no price has, on the fresh read SHALL get 400 with body `{"price": ["Invalid pk \"<id>\" - object does not exist."]}`. This check runs before the canceled-subscription 409 below and before the price rules, whatever the subscription's status. The subscription is unchanged and no audit row is written.

A PATCH sets the price only when the `price` it sends differs from the subscription's `price` on the fresh read described in "Subscription writes are checked against a fresh read and lose races cleanly". A `price` equal to the current price on that fresh read is not a price change, for example from a client that sends back the full subscription: the price rules above are not checked, even if the current price or its product has since been deactivated, the response is 200 with the subscription unchanged, and no audit row is written. A PATCH that sends no `price` is handled the same way. Both are defaults chosen here.

A price PATCH on a subscription whose status is `canceled` SHALL be refused with 409 and body `{"detail": "Subscription is already canceled."}`, checked after the related-record check above and before the price rules. The subscription is unchanged and no audit row is written. This refusal applies only to a PATCH that sets the price: a PATCH that sends no `price`, or sends the current price, on a canceled subscription gets 200 with the subscription unchanged and writes no audit row. A price PATCH on an `active` subscription with `cancel_at_period_end` true SHALL be allowed like any other valid change: the response is 200 and one `subscription.price_changed` row is written. Because the run cancels such a subscription at its period end without billing another period, the new price applies to no invoice. Both rules are defaults chosen here; the inputs say only that a canceled subscription cannot be restarted.

These rules bind the API. Django admin cannot get around them: under the operator-admin rule of `tenancy-core`, a price is immutable in Django admin as it is through the API, so on the `Price` change page every field except `active` is read-only, and the `organization` of a customer, product or price is read-only on its change page. Staff therefore cannot change the `currency`, `interval`, `interval_count`, `type` or `unit_amount` of a subscription's current price, and the same-currency, same-interval rule above holds for every price a subscription is ever billed on. Staff can only deactivate the price, which "Renew due subscriptions" covers.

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

#### Scenario: Price of another organization or no price
- **WHEN** an admin of `acme` PATCHes `price` on an `active` `acme` subscription, and then on a `canceled` `acme` subscription, each time once with the id of a `beta` price that is otherwise compatible and once with an id that no price has
- **THEN** each response is 400 with body `{"price": ["Invalid pk \"<id>\" - object does not exist."]}`, and none is 409
- **AND** both subscriptions keep the `price_id` and status the test read before the requests, and the audit row count matches what the test counted before the requests

#### Scenario: Other fields not applied
- **WHEN** an admin PATCHes `status`, `current_period_end`, `cancel_at_period_end` and `customer`
- **THEN** the response is 200, and those fields read the same as the test read before the request

#### Scenario: PATCH sending the current, since deactivated, price
- **WHEN** an `active` subscription's price is deactivated after the subscription was created, and an admin PATCHes the subscription with `price` set to that same price's id
- **THEN** the response is 200 showing the same `price`
- **AND** the subscription's `price_id`, status, `cancel_at_period_end` and period fields match what the test read before the request, and the audit row count matches what the test counted before the request

#### Scenario: PATCH without a price change on a canceled subscription
- **WHEN** an admin PATCHes a subscription whose status is `canceled`, once with a body that has no `price` and once with `price` set to its current price's id
- **THEN** each response is 200 showing status `canceled` and the same `price`
- **AND** the subscription matches what the test read before the requests, and the audit row count matches what the test counted before the requests

#### Scenario: Price change on a canceled subscription refused
- **WHEN** an admin PATCHes `price` to an otherwise compatible active price on a subscription whose status is `canceled`
- **THEN** the response is 409 with `{"detail": "Subscription is already canceled."}`
- **AND** the `price_id` and status are unchanged, and the audit row count matches what the test counted before the request

#### Scenario: Price change on a subscription scheduled to cancel
- **WHEN** an admin PATCHes `price` to a compatible price on an `active` subscription with `cancel_at_period_end` true, and `run_billing` then runs past its `current_period_end`
- **THEN** the PATCH response is 200 showing the new price, and one `subscription.price_changed` row is written
- **AND** the run sets the subscription to `canceled` and creates no invoice for it

### Requirement: Cancel a subscription
`POST /api/orgs/<slug>/subscriptions/<id>/cancel/` SHALL take an optional boolean `at_period_end`, default true, and return 200 with the subscription.

- With true, it sets `cancel_at_period_end` and leaves status `active`.
- With false, it sets status `canceled` at once.

In both cases the period fields and the subscription's existing invoices are left untouched. No void, credit or refund is created. A canceled subscription cannot be restarted.

A cancel of either kind on a subscription whose status is `canceled` SHALL get 409 with `{"detail": "Subscription is already canceled."}`. A cancel with `at_period_end` true on an `active` subscription whose `cancel_at_period_end` is already true SHALL get 409 with `{"detail": "Subscription is already scheduled to cancel at period end."}`. A cancel with `at_period_end` false on such a subscription SHALL be allowed and cancels it at once. Refused cancels change nothing and write no audit row. The 409 for a repeated scheduled cancel is a default chosen here.

#### Scenario: Cancel at period end
- **WHEN** an admin POSTs `cancel/` with an empty body
- **THEN** the response is 200 with `cancel_at_period_end` true and status `active`

#### Scenario: Cancel immediately
- **WHEN** an admin POSTs `cancel/` with `{"at_period_end": false}`
- **THEN** the response is 200 with status `canceled`, and the current period's invoice has the same status, total and amounts the test read before the request

#### Scenario: Cancel an already canceled subscription
- **WHEN** an admin POSTs `cancel/` on a subscription whose status is `canceled`, once with an empty body and once with `{"at_period_end": false}`
- **THEN** each response is 409 with `{"detail": "Subscription is already canceled."}`, and the subscription is unchanged
- **AND** the audit row count matches what the test counted before the requests

#### Scenario: Repeated scheduled cancel
- **WHEN** an admin POSTs `cancel/` with an empty body on an `active` subscription whose `cancel_at_period_end` is already true
- **THEN** the response is 409 with `{"detail": "Subscription is already scheduled to cancel at period end."}`
- **AND** the subscription is unchanged, and exactly one `subscription.cancel_scheduled` row exists for it

#### Scenario: Immediate cancel of a scheduled subscription
- **WHEN** an admin POSTs `cancel/` with `{"at_period_end": false}` on an `active` subscription whose `cancel_at_period_end` is true
- **THEN** the response is 200 with status `canceled`, and one `subscription.canceled` row is written

#### Scenario: Invalid at_period_end
- **WHEN** an admin POSTs `cancel/` with `{"at_period_end": "soon"}`
- **THEN** the response is 400 with an error on `at_period_end`, and the subscription is unchanged

### Requirement: Subscription writes are checked against a fresh read and lose races cleanly
Create, price PATCH and cancel SHALL each run inside one `transaction.atomic` block, together with their audit rows and, for create, the first invoice and its finalize. Each follows the shared rule for guarded changes in "SQLite stays the database" of `tenancy-core`.

- PATCH and cancel SHALL first take SQLite's write lock with an update to the subscription's row that leaves its values unchanged. Only then do they re-read the subscription and check its status, `cancel_at_period_end` and the price rules against that fresh read, never against an instance read earlier.
- Create SHALL first take SQLite's write lock with an update to the organization's row that leaves its values unchanged. Only then does it re-read the customer, the price and the price's product, and check them against that fresh read, never against an instance read earlier. A create that races with a customer archive or a price or product deactivation waits until that change commits, and then gets the 400 its fresh read calls for under "Create refuses invalid customers and prices", such as `{"customer": ["Customer is archived."]}`. It creates no subscription, no invoice and no audit row, and makes no `InvoiceSequence` change.
- Each request SHALL write only the fields it changes: PATCH writes `price`, cancel writes `status` or `cancel_at_period_end`. None of them writes the period fields, so a period that `run_billing` has advanced is never overwritten.

After taking the write lock, create, PATCH and cancel SHALL also re-read the requesting user's membership in the organization, and check the caller against that fresh read, never against a role or membership read earlier in the request. The checks run in the shared order of `tenancy-core`, and the first that fails decides the response:
1. The caller no longer has a membership in the organization: 404 with body `{"detail": "Not found."}`.
2. The caller's current role is below `admin`: 403 with body `{"detail": "You do not have permission to perform this action."}`.
3. A customer or price named in the body by its id has no row in the organization on the fresh read, whether it belongs to another organization or no row has that id: 400 with body `{"<field>": ["Invalid pk \"<id>\" - object does not exist."]}`. For PATCH this applies only when the body sends `price`. No subscription is ever deleted, so the subscription named in the URL always exists at this step.
4. The request's own checks: for create, the remaining cases of "Create refuses invalid customers and prices"; for PATCH, the canceled-subscription 409 and then the price rules of "Change the subscription's price"; for cancel, the status and `cancel_at_period_end` checks of "Cancel a subscription".

A request refused by these checks changes nothing: no subscription row or field, no invoice, no `InvoiceSequence` change and no audit row. For create, the finalize service of `invoices-payments` is called only after these checks pass, with the requesting user as the acting user; this is how this component checks its own caller for that service.

On SQLite only one writer can commit at a time. If the database reports that it is locked (`django.db.OperationalError` whose message contains `database is locked`) anywhere in the request's transaction, including when the write lock cannot be taken within SQLite's busy timeout and inside the `invoices-payments` finalize service during create, the transaction SHALL be rolled back and the response SHALL be 409 with body `{"detail": "The subscription is being changed by another request. Try again."}`. Such a request changes nothing: no subscription row or field, no invoice, no `InvoiceSequence` change and no audit row. It SHALL never get 500. A request that waits for the lock and then finds a changed state gets the response that state calls for, such as 409 `Subscription is already canceled.`

#### Scenario: Locked database on cancel
- **WHEN** a test patches the subscription write in cancel to raise `django.db.OperationalError("database is locked")`, and an admin POSTs `cancel/` with `{"at_period_end": false}`
- **THEN** the response is 409 with `{"detail": "The subscription is being changed by another request. Try again."}`
- **AND** the subscription's status, `cancel_at_period_end` and period fields match what the test read before the request, and no `subscription.canceled` row exists for it

#### Scenario: Locked database on price change
- **WHEN** a test patches the subscription write in price PATCH to raise `django.db.OperationalError("database is locked")`, and an admin PATCHes `price` to a compatible price
- **THEN** the response is 409 with the same body
- **AND** the `price_id` is unchanged and no `subscription.price_changed` row exists for it

#### Scenario: Locked database inside the finalize service on create
- **WHEN** a test patches the finalize service's `InvoiceSequence` update to raise `django.db.OperationalError("database is locked")`, and an admin creates a subscription
- **THEN** the response is 409 with the same body
- **AND** the subscription and invoice counts, the organization's `InvoiceSequence` row and the audit row count match what the test read before the request

#### Scenario: Create takes the write lock before the re-read
- **WHEN** a test captures the SQL of an admin's subscription create with `CaptureQueriesContext`
- **THEN** the first statement after the create's transaction begins is an `UPDATE` of the organization's row
- **AND** every `SELECT` of the caller's membership, the customer, the price and the product made for the create's checks comes after that `UPDATE`

#### Scenario: Caller demoted before the create's transaction
- **WHEN** an admin POSTs an active customer and a valid price, and a hook the test installs in the subscription service changes that admin's membership to `member` after the request's first role check and before its transaction starts
- **THEN** the response is 403 with `{"detail": "You do not have permission to perform this action."}`
- **AND** the subscription and invoice counts, the organization's `InvoiceSequence` row and the audit row count match what the test read before the hook ran, and no `invoice.finalized` row names that admin

#### Scenario: Caller demoted before a price change or cancel
- **WHEN** an admin PATCHes `price` to a compatible price on one subscription, and separately POSTs `cancel/` with `{"at_period_end": false}` on another, and for each request a hook the test installs in the subscription service changes that admin's membership to `viewer` after the request's first role check and before its transaction starts
- **THEN** each response is 403 with `{"detail": "You do not have permission to perform this action."}`
- **AND** both subscriptions keep the `price_id`, status and `cancel_at_period_end` the test read before the requests, and the audit row count matches what the test counted before the hooks ran

#### Scenario: Caller removed before a cancel
- **WHEN** an admin POSTs `cancel/` with an empty body on an `active` subscription, and a hook the test installs in the subscription service deletes that admin's membership after the request's first role check and before its transaction starts
- **THEN** the response is 404 with `{"detail": "Not found."}`
- **AND** the subscription keeps status `active` and `cancel_at_period_end` false, and no `subscription.cancel_scheduled` row exists for it

#### Scenario: Customer archived before the create's transaction
- **WHEN** an admin POSTs an active customer and a valid price, and a hook the test installs in the subscription service archives that customer after the request's first validation and before its transaction starts
- **THEN** the response is 400 with `{"customer": ["Customer is archived."]}`
- **AND** the subscription and invoice counts, the organization's `InvoiceSequence` row and the audit row count match what the test read before the hook ran

#### Scenario: Price deactivated before the create's transaction
- **WHEN** an admin POSTs an active customer and an active recurring price, and a hook the test installs in the subscription service deactivates that price after the request's first validation and before its transaction starts
- **THEN** the response is 400 with `{"price": ["Price is not active."]}`
- **AND** the subscription and invoice counts match what the test read before the hook ran, and no `subscription.created` row exists

#### Scenario: Two immediate cancels at the same time
- **WHEN** a subscription on a file-based SQLite database is `active`, and a transactional test releases two threads together, each POSTing `cancel/` with `{"at_period_end": false}`
- **THEN** one response is 200 and the other is 409 with `{"detail": "Subscription is already canceled."}` or `{"detail": "The subscription is being changed by another request. Try again."}`, and neither is 500
- **AND** the subscription reads `canceled`, and exactly one `subscription.canceled` row exists for it

#### Scenario: Cancel does not overwrite an advanced period
- **WHEN** a test loads a due subscription into memory, `run_billing` then advances its period, and the test calls the cancel service with the stale instance and `at_period_end` false
- **THEN** the subscription reads `canceled`, and its `current_period_start` and `current_period_end` equal the values `run_billing` wrote
