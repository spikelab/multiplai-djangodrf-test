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
