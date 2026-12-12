# Capability: subscription-periods

## ADDED Requirements

### Requirement: Period length follows the price interval
A subscription period SHALL last `interval_count` × the price's interval in calendar months. An interval of `month` counts as 1 month and an interval of `year` counts as 12 months. Each period starts where the previous period ends.

#### Scenario: Monthly price with interval_count 1
- **WHEN** a period starts at 2027-01-15T10:00:00Z on a price with interval `month` and interval_count 1
- **THEN** the period ends at 2027-02-15T10:00:00Z

#### Scenario: Monthly price with interval_count 3
- **WHEN** a period starts at 2027-01-15T10:00:00Z on a price with interval `month` and interval_count 3
- **THEN** the period ends at 2027-04-15T10:00:00Z

#### Scenario: Yearly price
- **WHEN** a period starts at 2027-01-15T10:00:00Z on a price with interval `year` and interval_count 1
- **THEN** the period ends at 2028-01-15T10:00:00Z

#### Scenario: Consecutive periods are contiguous
- **WHEN** the period after a period ending at 2027-02-15T10:00:00Z is computed
- **THEN** that period's start is 2027-02-15T10:00:00Z

### Requirement: Period boundaries are computed from the anchor day
Each period boundary SHALL fall on the subscription's `billing_anchor_day`. In a month that lacks that day, the boundary SHALL fall on the month's last day. The boundary SHALL keep the time of day of the first period's start. A boundary is computed from the anchor day, not from the previous boundary's day, so a boundary moved to an earlier day in a short month returns to the anchor day in the next month.

#### Scenario: Anchor 31 in a non-leap year
- **WHEN** a monthly subscription with `billing_anchor_day` 31 has a period starting 2027-01-31T00:00:00Z and the next two periods are computed
- **THEN** the periods end at 2027-02-28T00:00:00Z and then at 2027-03-31T00:00:00Z

#### Scenario: Anchor 31 in a leap year
- **WHEN** a monthly subscription with `billing_anchor_day` 31 has a period starting 2028-01-31T00:00:00Z and the next two periods are computed
- **THEN** the periods end at 2028-02-29T00:00:00Z and then at 2028-03-31T00:00:00Z

#### Scenario: Anchor 30 across February
- **WHEN** a monthly subscription with `billing_anchor_day` 30 has a period starting 2027-01-30T08:00:00Z and the next two periods are computed
- **THEN** the periods end at 2027-02-28T08:00:00Z and then at 2027-03-30T08:00:00Z

#### Scenario: Yearly anchor on 29 February
- **WHEN** a yearly subscription with `billing_anchor_day` 29 has a period starting 2028-02-29T00:00:00Z
- **THEN** the period ends at 2029-02-28T00:00:00Z, and the following period ends at 2030-02-28T00:00:00Z

### Requirement: Subscription datetimes are timezone-aware UTC
`current_period_start`, `current_period_end`, and every invoice `period_start`, `period_end`, `issued_at` and `due_at` written by this component SHALL be timezone-aware UTC datetimes. R10 (`TIME_ZONE = "UTC"` and `USE_TZ = True` in `config/settings.py`) stays as it is, and this component relies on it.

#### Scenario: Stored subscription datetimes are aware UTC
- **WHEN** a subscription is created and then renewed by `run_billing`, and its datetimes and its invoices' datetimes are read back from the database
- **THEN** every one of them has `tzinfo` set and a UTC offset of zero

#### Scenario: Settings unchanged
- **WHEN** `django.conf.settings` is read in the test suite
- **THEN** `TIME_ZONE` equals `"UTC"` and `USE_TZ` is `True`

# Capability: subscription-model

## ADDED Requirements

### Requirement: Subscription model
The `subscriptions` app SHALL provide a `Subscription` model with these fields: `organization`, `customer`, `price`, `status` (`active` or `canceled`), `current_period_start`, `current_period_end`, `cancel_at_period_end` (default false) and `billing_anchor_day` (1–31). The model SHALL be registered in Django admin, and the system check SHALL report no warnings for the app.

`Subscription` SHALL be read-only in Django admin, as `AuditLog` is: staff can view its changelist and change pages but cannot add, change or delete a subscription there, whether or not it has invoices. No field of a subscription can be added or changed in admin. Subscriptions are created only through the subscriptions API. They are changed only through its PATCH and cancel actions and by `run_billing`. The foreign keys from `Subscription` to `Organization`, `Customer` and `Price` use `on_delete=PROTECT` under the operator-admin rule of `tenancy-core`. No API route and no admin action deletes a subscription.

#### Scenario: System check is clean
- **WHEN** `call_command("check", fail_level="WARNING")` runs in `tests/test_smoke.py`
- **THEN** it raises no error

#### Scenario: Registered in admin
- **WHEN** `django.contrib.admin.site.is_registered(Subscription)` is evaluated
- **THEN** it returns `True`

#### Scenario: Subscription is read-only in admin
- **WHEN** a superuser sends `GET` to the Subscription add page, posts the change form of a subscription with a different `price`, and posts the admin delete confirmation for a subscription that has no invoice
- **THEN** each of the three responses is 403, and the Subscription rows match what the test read before the requests
- **AND** `GET` on the change page of that subscription returns 200

### Requirement: Invoices link to a subscription period
`Invoice` SHALL gain a nullable `subscription` foreign key. A unique constraint SHALL cover (`subscription`, `period_start`). The field and the constraint SHALL arrive in a new `invoicing` migration that depends on the first `subscriptions` migration. The nullable `period_start` and `period_end` datetimes already exist on `Invoice`: `invoices-payments` creates them, and this component only fills them.

The `subscription` foreign key SHALL use `on_delete=PROTECT`. A subscription that has invoices therefore cannot be deleted, including from Django admin, and its invoices, their numbers and their money records stay as they are.

Only this component sets these three fields, through subscription create and `run_billing`. The invoice API SHALL show `subscription` (an id), `period_start` and `period_end` on every invoice read, null for invoices not made by this component. On the invoice API they SHALL be read-only, like the other server-set invoice fields: values a client sends for them on create or on a draft PATCH are ignored, without an error. In Django admin, the `Invoice` add and change pages SHALL show these three fields read-only, so an operator cannot set or change them there; values posted for them are not applied. This component defines the `subscription` field, and owns the tests of this read-only rule for the subscription link together with `period_start` and `period_end`, because `invoices-payments` is built before this component and its PR has no `Subscription` model, no subscription link on invoices and no `run_billing`.

#### Scenario: Second invoice for the same period is refused by the database
- **WHEN** an invoice already exists for subscription S with `period_start` P, and a second invoice with subscription S and `period_start` P is inserted
- **THEN** the insert raises `django.db.IntegrityError`

#### Scenario: Invoices without a subscription are not constrained
- **WHEN** two invoices with `subscription` null are created in the same organization
- **THEN** both are saved

#### Scenario: Migrations apply and agree with models
- **WHEN** `migrate` runs on an empty SQLite file, and then `makemigrations --check --dry-run` runs
- **THEN** `migrate` completes without error, and `makemigrations` exits 0 and reports no changes

#### Scenario: Subscription with invoices cannot be deleted
- **WHEN** a test calls `delete()` on a subscription that has a finalized invoice
- **THEN** `django.db.models.ProtectedError` is raised
- **AND** the subscription and the invoice still exist, and the invoice keeps the number the test read before the call

#### Scenario: Subscription link shown on invoice reads
- **WHEN** a viewer reads the first invoice of a subscription and, separately, an invoice drafted through the API
- **THEN** the first shows the subscription's id and its `period_start` and `period_end`
- **AND** the second shows `subscription`, `period_start` and `period_end` all null

#### Scenario: Client-sent subscription link ignored
- **WHEN** a member creates an invoice sending `subscription` set to subscription S's id and `period_start` and `period_end` set to S's next period, and separately sends a PATCH with those values to a draft
- **THEN** the create response is 201 and the PATCH response is 200, and both show `subscription`, `period_start` and `period_end` null
- **AND** a fresh read from the database shows the same null values
- **AND** a later `run_billing` past S's `current_period_end` bills S's next period and reports `periods_skipped=0`

#### Scenario: Subscription link read-only in Django admin
- **WHEN** a superuser posts the Django admin change form of a draft invoice with `subscription` set to subscription S's id and `period_start` and `period_end` set to S's next period, and posts the Invoice add form with the same values
- **THEN** a fresh read of the draft, and of any invoice the add form created, shows `subscription`, `period_start` and `period_end` null
- **AND** the Invoice change page shows the three fields without an input for them
- **AND** a later `run_billing` past S's `current_period_end` bills S's next period and reports `periods_skipped=0`

### Requirement: Subscription factories
`tests/factories.py` SHALL gain a plain-function factory. Given an organization, a customer and a recurring price, it returns a saved `Subscription`. The tests for this component SHALL use that factory.

#### Scenario: Factory builds a usable subscription
- **WHEN** the subscription factory is called with an organization, one of its customers and one of its active recurring prices
- **THEN** it returns a saved `Subscription` with status `active` whose `current_period_end` is after its `current_period_start`

# Capability: subscription-api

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

# Capability: subscription-invoicing

## ADDED Requirements

### Requirement: First period invoiced on create
Creating a subscription SHALL, in the same transaction, create the first period's invoice and finalize it through the `invoices-payments` finalize service with `issued_at` = `period_start` (Q4), passing the requesting user as the acting user. If any step fails, neither the subscription nor the invoice is saved.

#### Scenario: One finalized invoice on create
- **WHEN** an admin creates a subscription
- **THEN** exactly one invoice exists for it, with status `open`, a number, `period_start` and `period_end` equal to the subscription's current period, and `issued_at` equal to `period_start`

#### Scenario: Failure rolls back the subscription
- **WHEN** the finalize service is patched to raise during create
- **THEN** the request fails, and the subscription and invoice counts the test read beforehand are unchanged

### Requirement: Subscription invoice content
Every subscription invoice, whether made on create or by `run_billing`, SHALL have these values (Q8):

- `customer` = the subscription's customer.
- Currency = the price's currency.
- `discount_percent` 0.
- `due_at` = `issued_at` + the organization's `payment_terms_days`.
- Exactly one line, with quantity 1, `unit_amount` = the price's `unit_amount`, `tax_rate` 0, linked to the price.
- Line description `<product name> (<period_start date> – <period_end date>)`, with dates as `YYYY-MM-DD` separated by a spaced en dash.

#### Scenario: Line and totals
- **WHEN** a subscription is created on a price of 1999 minor units in EUR for product "Pro plan", starting 2027-01-31 in an organization with `payment_terms_days` 14
- **THEN** the invoice has currency EUR, discount 0, tax 0 and total 1999, and one line with quantity 1, unit_amount 1999, tax_rate 0 and description `Pro plan (2027-01-31 – 2027-02-28)`. Its `due_at` is `issued_at` + 14 days.

# Capability: billing-run

## ADDED Requirements

### Requirement: run_billing command entry point
`manage.py run_billing [--now <ISO datetime>]` SHALL be provided as a management command of the `subscriptions` app. R22 (`main()` in `manage.py`) stays as it is and dispatches the command. Without `--now`, the run uses `django.utils.timezone.now()`. A `--now` value with no offset is read as UTC. A value that cannot be parsed raises `CommandError("Invalid --now value: <value>")`, and nothing is billed.

#### Scenario: Command runs with --now
- **WHEN** `call_command("run_billing", "--now", "2027-03-01T00:00:00Z")` runs
- **THEN** it completes without error and bills against that time

#### Scenario: Naive --now is UTC
- **WHEN** `run_billing --now 2027-03-01T00:00:00` runs
- **THEN** it bills exactly the periods that `--now 2027-03-01T00:00:00Z` would bill

#### Scenario: Invalid --now
- **WHEN** `run_billing --now yesterday` runs
- **THEN** it raises `CommandError` with message `Invalid --now value: yesterday`, and the invoice count the test read beforehand is unchanged

### Requirement: Renew due subscriptions
For each `active` subscription whose `current_period_end` ≤ now and whose `cancel_at_period_end` is false, the run SHALL do the following, then repeat until `current_period_end` > now, giving one invoice per missed period:

1. Create and finalize the invoice for the next period (the period starting at `current_period_end`) at the subscription's current price, with `issued_at` = that period's start. The run passes a null acting user to the finalize service, since a management command has no requesting user.
2. Advance `current_period_start` and `current_period_end` to that period.
3. Record `subscription.renewed`.

Subscriptions that are not yet due, or that are `canceled`, are not touched.

The run SHALL bill a due subscription as usual in each of these cases, which can arise after the subscription was created:
- Its customer has been archived. The archived-customer refusal of `invoices-payments` applies to invoices and subscriptions created through the API, not to renewals of an existing subscription. To stop billing that customer, an admin cancels the subscription.
- Its price, or that price's product, has been deactivated. Deactivation only stops new subscriptions and price changes onto that price or product. To change or stop the billing, an admin PATCHes the subscription's price or cancels the subscription. The renewal invoice's line is created by this component, not through the `…/invoice-lines/` API, and SHALL link the deactivated price with its `unit_amount`. The active-price rule of `invoices-payments` ("Adding lines to a draft") applies only to lines created through the `…/invoice-lines/` API, so it does not refuse this line.

Before billing a period, the run SHALL check the following on the fresh read of "One transaction per subscription period":
- The subscription's price is `recurring`, with an `interval` of `month` or `year` and an `interval_count` of at least 1.
- Its price and its customer belong to the subscription's organization.
- Its `billing_anchor_day` is between 1 and 31.
- Its `current_period_end` is the end the period rules give for a period starting at `current_period_start`.

Neither the API nor Django admin can make a subscription fail these checks. The API never makes such a subscription, and Django admin cannot add or change a subscription. Under the operator-admin rule of `tenancy-core`, every field of a price except `active` is read-only on the Django admin `Price` change page, and the `organization` of a customer, product or price is read-only on its change page, so staff cannot change a subscribed price's `type`, `interval`, `interval_count`, `currency` or `unit_amount`, or move a subscribed price or customer to another organization, in admin. A subscription can come to fail these checks only through code outside the API and Django admin that writes the rows directly, such as the Django shell. For a subscription that fails any check, the run SHALL write nothing for it: no invoice, no period advance and no audit row. It SHALL write one line to stderr, `run_billing: subscription <id> not billed: <reason>`, leave the subscription out of every count in the summary, and go on with the next subscription. Such a subscription does not end the run. A later run checks it again. Until the rows are corrected, every run leaves the subscription unbilled, and this shows only as that stderr line on each run. A due subscription with `cancel_at_period_end` set is canceled under "Cancel at period end during the run" without these checks, since no period is billed.

Each renewal bills the currency and `unit_amount` of the price on the period's fresh read. Because a price's fields other than `active` cannot change after creation, through the API or in Django admin, a renewal bills the same currency and `unit_amount` as every earlier period on that price, and invoices already issued keep the amounts on their lines.

#### Scenario: Three periods behind
- **WHEN** a monthly subscription whose current period ends 2027-02-15T00:00:00Z is billed with `--now 2027-04-20T00:00:00Z`
- **THEN** exactly three new invoices exist, with `period_start` 2027-02-15, 2027-03-15 and 2027-04-15 and `issued_at` equal to each one's `period_start`. The subscription's current period is now 2027-04-15 to 2027-05-15.

#### Scenario: Catch-up matches on-time billing
- **WHEN** one subscription is billed once at a time three periods late, and an identical subscription is billed by three runs, each at the moment its period ends
- **THEN** both sets of invoices have the same `period_start`, `period_end`, `issued_at`, `due_at`, line description and totals

#### Scenario: Not yet due
- **WHEN** a subscription's `current_period_end` is after `--now`
- **THEN** the run creates no invoice for it, and its period fields are unchanged

#### Scenario: Canceled subscription untouched
- **WHEN** a subscription with status `canceled` and a past `current_period_end` is in the database
- **THEN** the run creates no invoice for it

#### Scenario: Archived customer still billed
- **WHEN** a due subscription's customer is archived after the subscription was created, and `run_billing` runs past its `current_period_end`
- **THEN** the run completes, the subscription gets one new finalized invoice for its next period and its period advances
- **AND** the summary reports that subscription in `subscriptions_billed` and `periods_skipped=0`

#### Scenario: Deactivated price and product still billed
- **WHEN** a due subscription's price and that price's product are both deactivated after the subscription was created, and `run_billing` runs past its `current_period_end`
- **THEN** the subscription gets one new finalized invoice whose line is linked to that price with its `unit_amount`, and its period advances
- **AND** the summary reports `periods_skipped=0`

#### Scenario: Subscription that breaks the period rules is not billed
- **WHEN** two subscriptions are due, the test sets the first one's `price` through the ORM to a one-off price of the same organization, and `run_billing` runs past both `current_period_end` values
- **THEN** the run completes without raising, and the first subscription has no new invoice, no new audit row and the period fields the test read before the run
- **AND** stderr contains exactly one line beginning `run_billing: subscription <first id> not billed:`
- **AND** the second subscription is billed, and the summary reports `subscriptions_billed=1` and `periods_skipped=0`

#### Scenario: Subscription with a mismatched period end is not billed
- **WHEN** a due monthly subscription with `billing_anchor_day` 15 has its `current_period_end` set through the ORM to a day other than the 15th, and `run_billing` runs past it
- **THEN** the run completes without raising, the subscription has no new invoice and the period fields the test set, and stderr contains one `run_billing: subscription <id> not billed:` line for it

#### Scenario: Django admin cannot stop or reprice a subscription's billing
- **WHEN** a due subscription's first invoice has total 1000 on a monthly `USD` price with `interval_count` 1, a superuser posts the Django admin change form of that price with `type` `one_off`, `interval` `year`, `interval_count` 3, `currency` `EUR` and `unit_amount` 1200, and the change form of the subscription's customer with `organization` set to another organization, and `run_billing` then runs past the subscription's `current_period_end`
- **THEN** a fresh read before the run shows the price's fields and the customer's organization as the test read them before the posts
- **AND** the run bills the subscription with one new invoice of total 1000 in `USD`, with a line of `unit_amount` 1000 linked to that price, and its period advances
- **AND** stderr contains no `run_billing: subscription <id> not billed:` line for it, and the first invoice still has total 1000 and the line the test read before the posts

### Requirement: Cancel at period end during the run
When a due `active` subscription has `cancel_at_period_end` set, the run SHALL set its status to `canceled`, record `subscription.canceled` and create no invoice. Its period fields stay as they were.

#### Scenario: Canceled at the next run with no invoice
- **WHEN** a subscription canceled with `at_period_end` true is billed with `--now` after its `current_period_end`
- **THEN** its status reads `canceled`, its invoice count matches the count the test read before the run, and the summary reports 1 subscription canceled

### Requirement: One transaction per subscription period
Each period billed or canceled SHALL run inside its own `transaction.atomic` block, under the shared rule for guarded changes in "SQLite stays the database" of `tenancy-core`. The block SHALL first take SQLite's write lock with an update to the subscription's row that leaves its values unchanged. Only then SHALL it re-read the subscription, and make every check against that fresh read, never against an instance read earlier in the run. The checks are: its status, whether its `current_period_end` is still ≤ now, `cancel_at_period_end`, its current price, and the checks in "Renew due subscriptions". `select_for_update` is not used, because it takes no lock on SQLite. For a billed period, the invoice, its `invoice.finalized` audit row (written by the finalize service with a null actor), the period advance and the `subscription.renewed` row are committed together or not at all. For a period-end cancel, the status change and the `subscription.canceled` row are committed together or not at all.

The fresh read decides what the period does. A run that waited for the lock therefore acts on the state the other writer committed:
- If the subscription is now `canceled`, the run writes nothing for it, counts nothing for it, and goes on with the next subscription.
- If its `current_period_start` is already at or past the start of the period the run was about to bill, another writer has billed that period. The run writes nothing for that period, counts it as skipped, and continues from the re-read period.
- Otherwise the period is billed, or canceled at period end, as stated above, using the price and `cancel_at_period_end` of the fresh read.

The write lock serializes each period with API changes to the subscription and with other runs. The (`subscription`, `period_start`) unique constraint stays as a second guard against double billing (see "Uniqueness conflict counted as skipped"). If the database reports that it is locked (`django.db.OperationalError` whose message contains `database is locked`) anywhere in a period's work, including when the write lock cannot be taken within SQLite's busy timeout, the run SHALL roll back that period, count it as skipped, leave the subscription unadvanced, and go on with the next subscription. A later run bills that period.

"Anywhere in a period's work" includes the writes the `invoices-payments` finalize service makes, such as its `InvoiceSequence` update. The finalize service reports a locked database to `run_billing` only as a `django.db.OperationalError` whose message contains `database is locked`, which it passes on unchanged, as `invoices-payments` states. That is the only error from the finalize service that counts as a locked-database skip. The 409 response `The invoice is being changed by another request. Try again.` of `invoices-payments` applies only to API requests; `run_billing` writes no HTTP response. Every other error from the finalize service, including its 409 transition refusals such as `Cannot finalize an invoice with status '<status>'.`, rolls back the current period and ends the run with that error, as stated in "Uniqueness conflict counted as skipped"; periods already committed stay committed.

#### Scenario: Write lock is taken before the re-read
- **WHEN** a test captures the SQL of `run_billing` billing one period of one due subscription with `CaptureQueriesContext`
- **THEN** the first statement after the period's transaction begins is an `UPDATE` of the subscription's row
- **AND** every `SELECT` of the subscription made for the period's checks comes after that `UPDATE`

#### Scenario: Subscription canceled after the run listed it
- **WHEN** a subscription is due, and a hook the test installs in `run_billing` cancels it through the cancel service with `at_period_end` false after the run lists due subscriptions and before that subscription's period transaction starts
- **THEN** the run completes, creates no invoice for it and writes no `subscription.renewed` row for it, and the subscription reads `canceled`
- **AND** exactly one `subscription.canceled` row exists for it, and the summary reports `subscriptions_billed=0` and `periods_skipped=0`

#### Scenario: Period billed by another writer after the run listed it
- **WHEN** a subscription is one period behind, and a hook the test installs in `run_billing` bills that period through the run's period service after the run lists due subscriptions and before that subscription's period transaction starts
- **THEN** the run completes and reports `periods_skipped=1`
- **AND** that period has exactly one invoice and one `subscription.renewed` row, and the subscription's period has advanced once

#### Scenario: Earlier periods survive a later failure
- **WHEN** a subscription is two periods behind and the finalize service is patched to raise on the second period
- **THEN** after the run, the first period's invoice, its `invoice.finalized` row, its `subscription.renewed` row and the advanced period are committed
- **AND** the second period has no invoice, no `invoice.finalized` row and no `subscription.renewed` row

#### Scenario: Locked database skips the period
- **WHEN** two subscriptions are due, and invoice creation for the first one's next period is patched to raise `OperationalError("database is locked")` once
- **THEN** the run completes and reports `periods_skipped=1`
- **AND** the first subscription has no invoice for that period and the period fields the test read before the run
- **AND** the second subscription is billed
- **AND** a second run at the same `--now`, without the patch, bills the first subscription's period and reports `periods_skipped=0`

#### Scenario: Locked database inside the finalize service skips the period
- **WHEN** two subscriptions are due, and the finalize service's `InvoiceSequence` update for the first one's next period is patched to raise `OperationalError("database is locked")` once
- **THEN** the run completes without raising and reports `periods_skipped=1`
- **AND** the first subscription has no invoice, no `invoice.finalized` row and no `subscription.renewed` row for that period, and the period fields the test read before the run
- **AND** the second subscription is billed
- **AND** a second run at the same `--now`, without the patch, bills the first subscription's period and reports `periods_skipped=0`

#### Scenario: Transition refusal from the finalize service ends the run
- **WHEN** a subscription is due, and the finalize service is patched to raise its transition refusal for that subscription's next period, as it does for `Cannot finalize an invoice with status 'open'.`
- **THEN** the run raises that error instead of counting a skip
- **AND** that period has no invoice, no `invoice.finalized` row and no `subscription.renewed` row, and the subscription keeps the period fields the test read before the run

### Requirement: Uniqueness conflict counted as skipped
If inserting a period's invoice raises `IntegrityError` on the (`subscription`, `period_start`) constraint, the run SHALL roll back that period's transaction and count the period as skipped. In a new transaction, it SHALL then take SQLite's write lock with an update to the subscription's row that leaves its values unchanged, and only then re-read the subscription and the existing invoice for that period. This re-read follows the same fresh-read rules as a period under "One transaction per subscription period", never acting on an instance read earlier in the run. The period stays counted as skipped once in every case below, and the first case that applies decides what the run does:

- If the subscription is now `canceled`, the run writes nothing for it and goes on with the next subscription.
- If the subscription's `current_period_start` is already at or past that period's start, the run continues from the re-read period.
- If the subscription's `cancel_at_period_end` is now set, the run cancels it under "Cancel at period end during the run": it sets status `canceled`, records `subscription.canceled`, counts it in `subscriptions_canceled`, and leaves its period fields as they were. It does not advance the period.
- If the subscription fails a check in "Renew due subscriptions", the run writes nothing for it, writes the stderr line that requirement gives, does not advance it, and goes on with the next subscription.
- If the existing invoice is not an accepted period invoice (defined below), the run writes nothing for the subscription and does not advance it. It writes one line to stderr, `run_billing: subscription <id> not billed: invoice <invoice id> for period <period_start> cannot be used`, and goes on with the next subscription. Later runs meet the same conflict and report it the same way until an operator resolves it.
- Otherwise the run SHALL take the existing invoice as that period's invoice. It advances `current_period_start` and `current_period_end` to that period without creating or changing any invoice, and records `subscription.renewed`.

An accepted period invoice belongs to the subscription's organization and customer, has the currency of the subscription's current price, and has status `open`, `paid` or `uncollectible`. A draft or a void invoice is not accepted, because a draft can still be deleted and a void invoice bills nothing.

An invoice for a period whose subscription has not advanced can only come from code outside `run_billing`, the API and Django admin, such as the Django shell: `run_billing` commits each invoice together with its period advance, the invoice API ignores the subscription link fields, and Django admin shows them read-only (see "Invoices link to a subscription period").

When the run continues from the re-read period or advances past the existing invoice, it then goes on repeating for that subscription until `current_period_end` > now, so later due periods are billed and `cancel_at_period_end` applies. Later runs therefore never meet the same conflict again for a period the run has advanced past. Any other error, apart from a locked database, rolls back the current period and ends the run with that error; periods already committed stay committed.

#### Scenario: Period already invoiced elsewhere
- **WHEN** subscription S is two periods behind, an `open` invoice of S's organization, customer and currency for S's next period has been inserted outside `run_billing` while S's period has not advanced, and the run reaches S
- **THEN** the run completes and reports 1 period skipped
- **AND** that period still has exactly one invoice, the one inserted before the run, with the number and total the test read before the run
- **AND** S's period has advanced past that period, S's second due period has one new invoice, and other due subscriptions in the same run are billed

#### Scenario: Later runs are not stuck
- **WHEN** after that run, `run_billing` runs again at a `--now` one period later
- **THEN** it bills exactly S's next period with one new invoice and reports `periods_skipped=0`

#### Scenario: Unusable existing invoice is not taken
- **WHEN** four subscriptions are each one period behind, and through the ORM the test inserts for each one's next period, without advancing it, a draft invoice, a void invoice, an `open` invoice of another customer of the same organization, and an `open` invoice in another currency, and then `run_billing` runs
- **THEN** the run completes without raising and reports `periods_skipped=4`
- **AND** each of the four subscriptions keeps the period fields the test read before the run, has no new invoice and no new `subscription.renewed` row, and each inserted invoice keeps the status, number and total the test read before the run
- **AND** stderr contains one line beginning `run_billing: subscription <id> not billed: invoice` for each of the four subscriptions

#### Scenario: Subscription canceled between the conflict and the re-read
- **WHEN** subscription S is one period behind, an `open` invoice of S's organization, customer and currency for S's next period has been inserted without advancing S, and a hook the test installs in `run_billing` cancels S through the cancel service with `at_period_end` false after the period's transaction rolls back and before the re-read transaction starts
- **THEN** the run completes and reports `periods_skipped=1`
- **AND** S reads `canceled` with the period fields the test read before the run, and no `subscription.renewed` row exists for S

#### Scenario: Cancel scheduled between the conflict and the re-read
- **WHEN** subscription S is one period behind, an `open` invoice of S's organization, customer and currency for S's next period has been inserted without advancing S, and a hook the test installs in `run_billing` cancels S through the cancel service with `at_period_end` true after the period's transaction rolls back and before the re-read transaction starts
- **THEN** the run completes and reports `periods_skipped=1` and `subscriptions_canceled=1`
- **AND** S reads `canceled` with the period fields the test read before the run, one `subscription.canceled` row with a null actor exists for S, and no `subscription.renewed` row exists for S

### Requirement: Summary line
The run SHALL write exactly one summary line to stdout in this form:

`run_billing: subscriptions_billed=<n> invoices_created=<n> subscriptions_canceled=<n> periods_skipped=<n>`

`subscriptions_billed` counts the distinct subscriptions that got at least one invoice in the run. `periods_skipped` counts the periods skipped because of a uniqueness conflict, a locked database, or a period found already billed on the fresh read.

#### Scenario: Summary counts
- **WHEN** a run bills one subscription for two periods and one subscription for one period, cancels one subscription at period end, and skips one period
- **THEN** stdout contains exactly one line `run_billing: subscriptions_billed=2 invoices_created=3 subscriptions_canceled=1 periods_skipped=1`

# Capability: billing-stop-and-resume

## ADDED Requirements

### Requirement: S1 – killed run resumes
A run stopped after some subscriptions committed SHALL leave the database such that the next run bills only the periods still due. The test is named `test_S1_…`. It compares the result with a reference database billed by one uninterrupted run of the same data at the same `--now`.

#### Scenario: Resume after kill
- **WHEN** a run is stopped by an exception raised after the first of three due subscriptions commits, and then `run_billing` runs again with the same `--now`
- **THEN** the second run bills only the other two subscriptions, and the set of (subscription, period_start, issued_at, total) values equals the reference

### Requirement: S2 – error inside a period leaves nothing
An error inside one period's transaction SHALL leave no invoice, no audit row and no period advance for that period, and the next run SHALL bill it. The test is named `test_S2_…`. It compares the result with a reference database billed by one uninterrupted run of the same data at the same `--now`. The compared values are the set of (subscription, period_start, period_end, issued_at, due_at, total) of every invoice. Invoice numbers and `created_at` are not compared, because they depend on the order in which runs handle subscriptions.

#### Scenario: Rerun bills the failed period
- **WHEN** the finalize service is patched to raise once inside a period, and then `run_billing` runs again without the patch
- **THEN** after the first run that period has no invoice, no `invoice.finalized` row, no `subscription.renewed` row and an unadvanced subscription
- **AND** after the second run, the set of (subscription, period_start, period_end, issued_at, due_at, total) values equals the reference

### Requirement: S3 – second run does nothing
A run straight after a completed run at the same `--now` SHALL create no invoice. The test is named `test_S3_…`. It compares the result with a reference database billed by one run of the same data at the same `--now`, with no second run. The compared values are the set of (subscription, period_start, period_end, issued_at, due_at, total) of every invoice, together with each subscription's status, `current_period_start` and `current_period_end`. Invoice numbers and `created_at` are not compared.

#### Scenario: Immediate rerun
- **WHEN** `run_billing` completes, and then runs again with the same `--now`
- **THEN** the second run's summary reports `subscriptions_billed=0 invoices_created=0`, and the invoice count equals the count after the first run
- **AND** the set of compared values after the second run equals the reference

### Requirement: S5 – price change applies forward only
After a price change, periods billed later SHALL use the new price, and invoices issued earlier SHALL not change. The test is named `test_S5_…`. It bills the two periods after the price change with two runs, one at the end of each period. It compares the result with a reference database that has the same data and the same price change and is billed by one uninterrupted run at the later `--now`. The compared values are the set of (subscription, period_start, period_end, issued_at, due_at, total, line price id, line unit_amount) of every invoice. Invoice numbers and `created_at` are not compared.

#### Scenario: Billing after a price change
- **WHEN** a subscription's first invoice exists at 1000 minor units, its price is PATCHed to a compatible price of 1500, and `run_billing` bills two further periods, one run at the end of each period
- **THEN** the first invoice still has total 1000 and the same line it had before the change (read by the test before the PATCH), and both new invoices have total 1500 and lines linked to the new price
- **AND** the set of compared values equals the reference

### Requirement: S4 – overlapping runs bill once
Overlapping runs SHALL bill each period at most once. When a period has already been invoiced elsewhere by an accepted period invoice (see "Uniqueness conflict counted as skipped"), the run SHALL count it as skipped, keep exactly one invoice for it, and move the subscription on to its later periods. When the database is locked by another run, the run SHALL count the period as skipped and a later run bills it. On SQLite only one writer can commit at a time, so the test shows both cases without two real processes: it inserts an `open` invoice of the subscription's organization, customer and currency for the period before the run, or patches the invoice insert to report a locked database. The test is named `test_S4_…`.

The reference is a database billed by one uninterrupted run of the same data at the same `--now`, with no inserted invoice and no patch. The compared values are the set of (subscription, period_start, issued_at, total) of every invoice, leaving out the skipped (subscription, period_start) pair in the inserted-invoice case. Invoice numbers and `created_at` are not compared.

#### Scenario: Losing run skips an invoiced period
- **WHEN** an `open` invoice of a due subscription's organization, customer and currency for its next period is inserted, without advancing the subscription, and then `run_billing` runs
- **THEN** the summary reports `periods_skipped=1`
- **AND** the (subscription, period_start) pair has exactly one invoice, the inserted one
- **AND** all other invoices equal the reference on the compared values, including the skipped subscription's later periods

#### Scenario: Losing run skips a locked period and a rerun bills it
- **WHEN** invoice creation for one due subscription's next period is patched to raise `OperationalError("database is locked")` once, `run_billing` runs, and then it runs again with the same `--now` without the patch
- **THEN** the first run reports `periods_skipped=1` and creates no invoice for that period
- **AND** after the second run, each (subscription, period_start) pair has exactly one invoice, and the set of compared values equals the reference

# Capability: subscription-audit

## ADDED Requirements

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

Refused requests write no row. A PATCH that sends no `price`, or sends the subscription's current price, writes no row, as stated in "Change the subscription's price".

Each invoice this component finalizes SHALL also get exactly one `invoice.finalized` row, written by the `invoices-payments` finalize service. On create, its actor is the requesting user. Under `run_billing`, its actor is null.

#### Scenario: Create audited
- **WHEN** an admin creates a subscription
- **THEN** one `subscription.created` audit row exists for it, with that admin as actor, `from_state` null and `to_state` `active`
- **AND** one `invoice.finalized` row exists for its first invoice, with that admin as actor

#### Scenario: Renewal audited with null actor
- **WHEN** `run_billing` bills a subscription for two periods
- **THEN** two `subscription.renewed` rows exist for it, each with a null actor, and each with `from_state` the period start before that renewal and `to_state` the period start after it
- **AND** two `invoice.finalized` rows exist for the two new invoices, each with a null actor

#### Scenario: Price change audited
- **WHEN** an admin PATCHes a subscription's price from price A to a compatible price B
- **THEN** one `subscription.price_changed` row exists for it, with that admin as actor, `from_state` A's id and `to_state` B's id

#### Scenario: Same price sent writes no row
- **WHEN** an admin PATCHes a subscription on price A with `price` set to A's id
- **THEN** the response is 200, and no `subscription.price_changed` row exists for it and the audit row count matches what the test counted before the request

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

# Capability: subscriptions-build-checks

## ADDED Requirements

### Requirement: Component leaves main green
The PR for this component SHALL pass every repository check on a fresh clone of its branch.

#### Scenario: All checks pass
- **WHEN** `uv run ruff check .`, `uv run python manage.py check`, `uv run pytest -q`, `migrate` on an empty SQLite file and `makemigrations --check --dry-run` run on a fresh clone
- **THEN** each command exits 0, and `makemigrations` reports no changes
