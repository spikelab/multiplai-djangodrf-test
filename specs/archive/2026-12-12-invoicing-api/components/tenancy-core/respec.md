# Respec Proposal: invoicing-api/tenancy-core

Proposed spec delta derived from `implementation-notes.md`. **Nothing here has been applied** — no requirements or design file was modified by the build. Apply it deliberately (or fold it into the next change) using the ADDED/MODIFIED/REMOVED delta format.

## ADDED Requirements

### Requirement: The database holds the price interval rules
`catalog.Price` SHALL have a database check constraint that holds the interval rules of "Price creation and validation" on its own, without the serializer, the service or the admin form. The rules are:
- A `recurring` row SHALL have a non-null `interval` that is `month` or `year`, and a non-null `interval_count` of at least 1.
- A `one_off` row SHALL have both `interval` and `interval_count` null.

A `CHECK` accepts a condition that evaluates to NULL, and SQL evaluates `NULL >= 1` as NULL. The recurring branch SHALL therefore test `interval_count IS NOT NULL` explicitly, not only `interval_count >= 1`. The constraint is added by a migration, and `makemigrations --check --dry-run` SHALL still report `No changes detected`.

#### Scenario: Recurring row with a null interval_count is refused by the database
- **WHEN** a test saves, through the ORM, a `recurring` price with `interval` `month` and `interval_count` None
- **THEN** an `IntegrityError` is raised and no price is saved

#### Scenario: Recurring row with an unknown or blank interval is refused by the database
- **WHEN** a test saves, through the ORM, a `recurring` price with `interval_count` 1 and `interval` `week`, and then one with `interval` `""`
- **THEN** each save raises `IntegrityError`

#### Scenario: One-off row with an interval is refused by the database
- **WHEN** a test saves, through the ORM, a `one_off` price with `interval` `month` and `interval_count` 1
- **THEN** an `IntegrityError` is raised

_Motivated by:_ Block 8 implementer: "The spec's check constraint `Q(type="recurring", interval__isnull=False, interval_count__gte=1)` lets a recurring row with a null `interval_count` through, because SQL evaluates `NULL >= 1` as NULL and a CHECK accepts NULL. I implemented the constraint as written, except that the recurring branch also has `interval__in=["month", "year"]` … A recurring row with a null `interval_count` still passes the constraint; the serializer and the service refuse such a price, but the database alone does not."

Block 8 has two implementer entries, and they disagree. The second says "I implemented the constraint exactly as written", so it does not mention `interval__in`. The reviewer needs to check which one the code matches.

This is the one proposal in this delta that needs a code change: a new `catalog` migration that adds `interval_count__isnull=False` and, if it is missing, `interval__in=["month", "year"]`. The alternative is to write the current gap into the spec, which would leave the database accepting a price the API refuses. I do not recommend that.

## MODIFIED Requirements

### Requirement: HTTP Basic authentication is off for the API
HTTP Basic credentials SHALL NOT authenticate any API request (R6 changes, default of Q1). A password is used only at `POST /api/auth/token/`. A request refused because it has no token SHALL carry a `WWW-Authenticate: Token` header. This applies whether the request sent Basic credentials, a session cookie or nothing.

#### Scenario: Basic credentials alone are refused
- **WHEN** a member of an organization sends `GET /api/orgs/<slug>/` with a valid `Authorization: Basic <base64 username:password>` header and no token
- **THEN** the response is 401 with body `{"detail": "Authentication credentials were not provided."}` and a `WWW-Authenticate: Token` header

_Motivated by:_ Block 1 test_writer: "The session-cookie and Basic-auth tests also check `WWW-Authenticate: Token`; the spec asks for that header only on the session-cookie case, but the design's settings produce it on both."

### Requirement: Role ranks and per-action minimum role
Roles SHALL rank `owner` > `admin` > `member` > `viewer`. Each tenant viewset SHALL declare a minimum role per action through the shared mechanism. A caller whose role ranks below it SHALL get 403 with body `{"detail": "You do not have permission to perform this action."}`.

Default minimums:
- Safe methods (GET, HEAD, OPTIONS) with no declared minimum SHALL default to `viewer`.
- Unsafe actions that a viewset offers with no declared minimum SHALL default to `owner`. An unsafe action is any action reached by an unsafe method (POST, PUT, PATCH, DELETE). This includes an extra action such as customer `archive`, as well as `create`, `update`, `partial_update` and `destroy`.

Other components declare their own minimums with this mechanism.

A method that a route does not offer SHALL be checked against the viewset's write minimum:
- For a viewset that offers at least one unsafe action, the write minimum is the lowest minimum role that applies to any of its unsafe actions after the defaults above.
- For a viewset that offers no unsafe action, the write minimum is the minimum role of its reads. This is the lowest minimum of the `list` and `retrieve` actions the viewset actually offers. Other read actions, such as an extra `GET` action, do not count. A viewset that offers neither `list` nor `retrieve` has read minimum `viewer` for this purpose.

A caller whose role meets the write minimum SHALL get 405 with body `{"detail": "Method \"<METHOD>\" not allowed."}`. A caller below it SHALL get 403 with body `{"detail": "You do not have permission to perform this action."}`. This one rule applies to every tenant viewset of this and later components. Anonymous callers still get 401, and non-members get 404, before any role check.

Tenant viewsets of this and later components SHALL offer updates through `PATCH` only and SHALL NOT offer `PUT`, unless the component's spec states that a route offers `PUT`. A `PUT` that is not offered is answered under the rule for methods not offered above. In this component, no route offers `PUT`.

#### Scenario: Role below the minimum
- **WHEN** a viewer posts a valid customer to `/api/orgs/<slug>/customers/`, where the declared minimum is `member`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and no customer is created

#### Scenario: Undeclared unsafe action falls back to owner
- **WHEN** a test-only tenant viewset declares no minimum for `create`, and an admin and then an owner post to it
- **THEN** the admin gets 403 with body `{"detail": "You do not have permission to perform this action."}` and the owner gets 201

#### Scenario: Undeclared read falls back to viewer
- **WHEN** a viewer sends `GET` to the same test-only viewset's list
- **THEN** the response is 200

#### Scenario: Read-only viewset's write minimum counts only list and retrieve
- **WHEN** a test-only tenant viewset offers `retrieve` with declared minimum `admin`, an extra `GET` action with declared minimum `viewer`, no `list` and no unsafe action, and a member and then an admin send `DELETE` to its detail route
- **THEN** the member gets 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** the admin gets 405 with body `{"detail": "Method \"DELETE\" not allowed."}`

#### Scenario: An extra POST action counts as an unsafe action
- **WHEN** a test-only tenant viewset offers `list` with no declared minimum and an extra `POST` action with declared minimum `admin`, and a member and then an admin send `DELETE` to its list route
- **THEN** the member gets 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** the admin gets 405 with body `{"detail": "Method \"DELETE\" not allowed."}`

#### Scenario: Method not offered, caller meets the write minimum
- **WHEN** a member sends `DELETE /api/orgs/<slug>/customers/<id>/` (customers write minimum `member`), and an admin sends `DELETE /api/orgs/<slug>/products/<id>/` (products write minimum `admin`)
- **THEN** the responses are 405 with bodies `{"detail": "Method \"DELETE\" not allowed."}`
- **AND** the customer and the product still exist

#### Scenario: Method not offered, caller below the write minimum
- **WHEN** a viewer sends `DELETE /api/orgs/<slug>/customers/<id>/`, and a member sends `POST /api/orgs/<slug>/audit-log/` (audit log write minimum `admin`)
- **THEN** each response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** the customer still exists and the AuditLog row count is unchanged

#### Scenario: PUT is not offered on this component's viewsets
- **WHEN** a member sends `PUT` with all fields to a customer, an admin sends `PUT` with all fields to a product, and a viewer sends `PUT` with all fields to their own membership (memberships write minimum `viewer`); and then a viewer sends `PUT` to a customer and a member sends `PUT` to a product
- **THEN** the first three responses are 405 with body `{"detail": "Method \"PUT\" not allowed."}`
- **AND** the last two are 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** the customer, the product and the membership match what the test read before the requests

_Motivated by:_ Block 1 test_writer: "I chose two `write_min_role` behaviours the spec leaves open. First, for a viewset with no unsafe actions, the read fallback looks at `list` and `retrieve` only, so an extra GET action does not change the result … Second, a POST extra action counts as unsafe, and an undeclared `update`/`partial_update` defaults to owner."

Block 1 implementer, (3): "`write_min_role()` falls back to reads only among the `list`/`retrieve` actions the class actually defines, defaulting to viewer when it defines neither. The spec text says 'over list and retrieve', which would let an undefined `list` pull the minimum down to viewer."

### Requirement: Only the owner changes settings
`PATCH /api/orgs/<slug>/` SHALL change `name` and `payment_terms_days` for an owner only. Admin, member and viewer SHALL get 403.

Settings PATCH is a guarded change under the shared rule in "SQLite stays the database":
- Its transaction SHALL first take SQLite's write lock with an update to the organization's row that leaves its values unchanged.
- Only then SHALL it re-read the caller's membership and the organization, and make the checks in the shared order against that fresh read.
- The PATCH writes the `organization.updated` row only when it changes `name` or `payment_terms_days` from the values of that fresh read.

Of two concurrent settings PATCHes, each gets the response it would get had it run after the other. Each is applied in turn, and each that changes a value writes one row. One whose values equal the committed ones gets 200 and writes no row.

If the write lock still cannot be taken when SQLite's busy timeout expires, the PATCH SHALL be rolled back and SHALL get 409 with body `{"detail": "The organization is being changed by another request. Try again."}`. It changes nothing and writes no audit row.

#### Scenario: Owner changes settings
- **WHEN** an owner sends `PATCH /api/orgs/acme/` with `{"name": "Acme Ltd", "payment_terms_days": 14}`
- **THEN** the response is 200 showing `name` "Acme Ltd" and `payment_terms_days` 14, and a following GET returns the same values

#### Scenario: Admin is refused
- **WHEN** an admin sends `PATCH /api/orgs/acme/` with `{"payment_terms_days": 14}`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and `payment_terms_days` is unchanged

#### Scenario: Negative payment terms
- **WHEN** an owner sends `PATCH` with `{"payment_terms_days": -1}`
- **THEN** the response is 400 with body `{"payment_terms_days": ["Ensure this value is greater than or equal to 0."]}` and the value is unchanged

#### Scenario: Zero payment terms are allowed
- **WHEN** an owner sends `PATCH` with `{"payment_terms_days": 0}`
- **THEN** the response is 200 with `payment_terms_days` 0

#### Scenario: Write lock is taken before the re-read
- **WHEN** a test captures the SQL of an owner's settings `PATCH` with `CaptureQueriesContext`
- **THEN** the first statement after the change's transaction begins is an `UPDATE` of the organization's row
- **AND** every `SELECT` of memberships or of the organization made for the change's checks comes after that `UPDATE`

#### Scenario: Two identical settings changes at the same time
- **WHEN** an organization on a file-based SQLite database has `payment_terms_days` 30, and a transactional test releases two threads together, each sending `PATCH` with `{"payment_terms_days": 14}` as an owner
- **THEN** both responses are 200 with `payment_terms_days` 14, and neither is 500
- **AND** exactly one new `organization.updated` AuditLog row exists

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the organization-row update inside settings PATCH to raise `django.db.OperationalError("database is locked")`, and an owner sends `PATCH` with `{"payment_terms_days": 14}`
- **THEN** the response is 409 with body `{"detail": "The organization is being changed by another request. Try again."}`
- **AND** the organization's `name` and `payment_terms_days` and the AuditLog row count match what the test read before the request

_Motivated by:_ Block 2 test_writer: "The settings-PATCH lock-order test is my own: the spec writes that scenario for membership PATCH, but the 'Only the owner changes settings' requirement states the same ordering for settings PATCH."

### Requirement: Customer CRUD for members and above
`/api/orgs/<slug>/customers/` SHALL let a member, admin or owner create (POST) and edit (PATCH) customers with `name` and `email`. Every member can list and retrieve. Each customer shows `id`, `name`, `email` and `archived_at`.

DELETE and PUT SHALL not be offered. Under the tenant-access rule for methods not offered (write minimum `member`), a member, admin or owner gets 405 with body `{"detail": "Method \"<METHOD>\" not allowed."}`, and a viewer gets 403.

Field rules:
- `name` and `email` SHALL both be required on create. Neither SHALL be null or blank, on create or on PATCH. The `Customer` model SHALL store both as non-null fields that do not allow blank values.
- A missing field SHALL get 400 with `["This field is required."]` under that field's key.
- An empty string SHALL get 400 with `["This field may not be blank."]` under that field's key.
- A JSON `null` SHALL get 400 with `["This field may not be null."]` under that field's key.
- A refused request creates or changes no customer.

#### Scenario: Member creates a customer
- **WHEN** a member posts `{"name": "Acme Buyer", "email": "buyer@example.com"}`
- **THEN** the response is 201 with that name and email and `archived_at` null

#### Scenario: Member edits a customer
- **WHEN** a member sends `PATCH /customers/<id>/` with `{"name": "New Name"}`
- **THEN** the response is 200 with `name` "New Name"

#### Scenario: Invalid email
- **WHEN** a member posts `{"name": "X", "email": "not-an-email"}`
- **THEN** the response is 400 with body `{"email": ["Enter a valid email address."]}`

#### Scenario: Name and email are required
- **WHEN** a member posts `{}`
- **THEN** the response is 400 with body `{"name": ["This field is required."], "email": ["This field is required."]}` and no customer is created

#### Scenario: Blank email or name is refused
- **WHEN** a member posts `{"name": "X", "email": ""}`, and then `{"name": "", "email": "x@example.com"}`
- **THEN** the first response is 400 with body `{"email": ["This field may not be blank."]}`, the second is 400 with body `{"name": ["This field may not be blank."]}`, and no customer is created

#### Scenario: Null name is refused
- **WHEN** a member posts `{"name": null, "email": "x@example.com"}`
- **THEN** the response is 400 with body `{"name": ["This field may not be null."]}` and no customer is created

#### Scenario: Email cannot be cleared by PATCH
- **WHEN** a member sends `PATCH /customers/<id>/` with `{"email": ""}`
- **THEN** the response is 400 with body `{"email": ["This field may not be blank."]}` and the customer's email is unchanged

#### Scenario: Delete is refused
- **WHEN** an owner sends `DELETE /customers/<id>/`
- **THEN** the response is 405 with body `{"detail": "Method \"DELETE\" not allowed."}` and the customer still exists

#### Scenario: Viewer delete is refused with 403
- **WHEN** a viewer sends `DELETE /customers/<id>/`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and the customer still exists

_Motivated by:_ Block 5 test_writer: "The null-name test expects DRF's default message 'This field may not be null.', which the spec does not state."

### Requirement: Customer email is unique per organization, ignoring case
Two customers of one organization SHALL NOT share an email when compared case-insensitively. A clash SHALL get 400 with body `{"email": ["A customer with this email already exists in this organization."]}`. The same email in another organization SHALL be allowed. Every customer has a non-blank email (see Customer CRUD for members and above), so the rule covers every customer of the organization, archived or not, and there are no empty emails to exempt.

The rule SHALL hold under concurrent creates and edits. Customer create and PATCH follow the shared rule for guarded changes in "SQLite stays the database":
- The transaction first takes SQLite's write lock with an update to the organization's row that leaves its values unchanged.
- It then re-reads the caller's membership and, for PATCH, the customer.
- It makes the checks in the shared order against that fresh read, ending with the clash check. The service's clash check is the module-level function `customers.services.email_taken`, which the service calls by that name.

A database constraint, `UniqueConstraint(Lower("email"), "organization")`, SHALL also hold the rule. A create or PATCH that loses a race with a concurrent clashing write, or whose clash is caught only by the database constraint, SHALL get the same 400 body and change nothing. It SHALL NOT get a 500.

If the write lock still cannot be taken when SQLite's busy timeout expires, the create or PATCH SHALL be rolled back and SHALL get 409 with body `{"detail": "The organization is being changed by another request. Try again."}`. It changes no customer.

#### Scenario: Same email in different case
- **WHEN** a customer `buyer@example.com` exists and a member posts a customer with `Buyer@Example.COM`
- **THEN** the response is 400 with body `{"email": ["A customer with this email already exists in this organization."]}` and the organization still has one customer with that email

#### Scenario: Edit into a clash
- **WHEN** a member sends `PATCH` changing a second customer's email to `BUYER@example.com`
- **THEN** the response is 400 with the same body and the second customer's email is unchanged

#### Scenario: Same email in another organization
- **WHEN** a member of `beta` posts a customer with `buyer@example.com`, which exists in `acme`
- **THEN** the response is 201

#### Scenario: Database refuses a clash
- **WHEN** a test saves, through the ORM, a second `acme` customer whose email is `BUYER@EXAMPLE.COM` while `acme` has `buyer@example.com`
- **THEN** an `IntegrityError` is raised

#### Scenario: Clash caught only by the database is still a 400
- **WHEN** a test patches `customers.services.email_taken`, the service's email clash check, so that it reports no clash, `acme` has a customer `buyer@example.com`, and a member posts a customer with `Buyer@Example.com`
- **THEN** the response is 400 with body `{"email": ["A customer with this email already exists in this organization."]}`, not 500
- **AND** the organization still has one customer with that email

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the organization-row update inside customer create and PATCH to raise `django.db.OperationalError("database is locked")`, and a member posts a new customer and sends `PATCH` with `{"name": "New Name"}` to an existing one
- **THEN** each response is 409 with body `{"detail": "The organization is being changed by another request. Try again."}`, and neither is 500
- **AND** the customer count and the existing customer's fields match what the test read before the requests

_Motivated by:_ Block 5 test_writer: "The spec scenario 'Clash caught only by the database' says to patch 'the serializer's email clash check', but the block says it lives in `customers.services.email_taken`. I patched `customers.services.email_taken`, so the service must call it as a module-level name."

Block 5 implementer confirms: "the spec's 'serializer's email clash check' is `customers.services.email_taken` … I implemented it there as a module-level function."

### Requirement: Products are managed by admins and owners
`/api/orgs/<slug>/products/` SHALL let admin and owner create (POST) and edit (PATCH) products with `name` and `active`. `active` defaults to true. A create that sends `active` false SHALL be honored: the product is created inactive, and, like every product create, it writes no audit row. Every member can list and retrieve. Member and viewer writes SHALL get 403.

DELETE and PUT SHALL not be offered. Under the tenant-access rule for methods not offered (write minimum `admin`), an admin or owner gets 405 with body `{"detail": "Method \"<METHOD>\" not allowed."}`, and a member or viewer gets 403.

Deactivating a product SHALL change only its `active` flag; it does not deactivate its prices. Its effect on new subscriptions and renewals is specified by `subscriptions-billing`.

Product create and PATCH are guarded changes under the shared rule in "SQLite stays the database":
- Product create SHALL first take SQLite's write lock with an update to the organization's row that leaves its values unchanged. It then re-reads the caller's membership and makes the checks in the shared order against that fresh read.
- Product PATCH SHALL first take the write lock with an update to the product's row that leaves its values unchanged. It then re-reads the caller's membership and the product and makes the checks in the shared order against that fresh read.
- A PATCH writes the `product.deactivated` or `product.activated` row only when it changes `active` from the value of that fresh read.

Of two concurrent PATCHes that set `active` to the same value on the same product, both get 200 showing that value, and only the one that changes `active` writes a row.

If the write lock still cannot be taken when SQLite's busy timeout expires, the request SHALL be rolled back, change nothing and write no audit row:
- a create gets 409 with body `{"detail": "The organization is being changed by another request. Try again."}`;
- a PATCH gets 409 with body `{"detail": "The product is being changed by another request. Try again."}`.

#### Scenario: Admin creates a product
- **WHEN** an admin posts `{"name": "Hosting"}`
- **THEN** the response is 201 with `name` "Hosting" and `active` true

#### Scenario: Admin creates an inactive product
- **WHEN** an admin posts `{"name": "Legacy", "active": false}`
- **THEN** the response is 201 with `name` "Legacy" and `active` false
- **AND** the AuditLog row count matches what the test counted before the request

#### Scenario: Admin deactivates a product
- **WHEN** an admin sends `PATCH /products/<id>/` with `{"active": false}`
- **THEN** the response is 200 with `active` false

#### Scenario: Member is refused
- **WHEN** a member posts `{"name": "Hosting"}`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and no product is created

#### Scenario: Delete is not offered
- **WHEN** an admin sends `DELETE /products/<id>/`, and then a member sends the same request
- **THEN** the admin gets 405 with body `{"detail": "Method \"DELETE\" not allowed."}`, the member gets 403 with body `{"detail": "You do not have permission to perform this action."}`, and the product still exists

#### Scenario: Two product deactivations at the same time
- **WHEN** an active product on a file-based SQLite database is deactivated by two threads that a transactional test releases together, each sending `PATCH` with `{"active": false}` as an admin
- **THEN** both responses are 200 with `active` false, and neither is 500
- **AND** exactly one `product.deactivated` AuditLog row exists for the product

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the organization-row update inside product create and the product-row update inside product PATCH to raise `django.db.OperationalError("database is locked")`, and an admin posts `{"name": "Hosting"}` and sends `PATCH` with `{"active": false}` on an active product
- **THEN** the create response is 409 with body `{"detail": "The organization is being changed by another request. Try again."}` and the PATCH response is 409 with body `{"detail": "The product is being changed by another request. Try again."}`, and neither is 500
- **AND** the product count, the existing product's `active` and the AuditLog row count match what the test read before the requests

_Motivated by:_ Block 7 test_writer: "The spec doesn't say what a create with `active: false` does; I assumed it is honored and writes no audit row."

### Requirement: A price can only be deactivated after creation
After creation, the only allowed change to a price SHALL be `PATCH` with `{"active": false}`. Any PATCH that changes another field, or that sets `active` to true, SHALL get 400 with body `{"detail": "A price cannot be changed after creation; only active can be set to false."}` and leave the price unchanged. PUT and DELETE SHALL not be offered. Under the tenant-access rule for methods not offered (write minimum `admin`), an admin or owner gets 405, and a member or viewer gets 403.

**How a PATCH value is compared.** Every price field other than `active` that a PATCH sends is compared with the price's stored value on the fresh read. The value is first parsed with the same serializer fields that create uses; Python's `int()` is never used for this:
- `currency` is compared upper-cased, so `usd` equals a stored `USD`.
- `unit_amount` is parsed by the create serializer's integer field. `"1999.0"` therefore equals a stored 1999. `1999.5` and `true` are values that field refuses, so they are changes.

A value equal to the stored one is not a change. Any other value, valid or not, is a change and gets the 400 above. A price PATCH never gets a field-level validation body for a field other than `active`, such as `{"unit_amount": ["Ensure this value is greater than or equal to 0."]}` or `{"currency": ["Currency must be a 3-letter code."]}`.

Server-set fields are ignored as stated in "Server-set fields are read-only". A key in the body that is not a field of the price is ignored and is not a change.

**The `product` field.** `product` is a write-once related field under "Tenant querysets are filtered by the organization". On PATCH its value is not looked up. A `product` equal to the price's current product id is not a change. Any other value is a change to another field and gets the 400 above: the id of another product of the same organization, the id of another organization's product, or an id that no product has. Such a request never gets the related-field `Invalid pk` body.

**Concurrency.** Price PATCH is a guarded change under the shared rule in "SQLite stays the database". Its transaction SHALL first take SQLite's write lock with an update to the price's row that leaves its values unchanged. It then re-reads the caller's membership and the price and makes the checks in the shared order against that fresh read, ending with the checks above. Of two concurrent `{"active": false}` PATCHes of the same active price, both get 200 with `active` false, and only the one that changes `active` writes the `price.deactivated` row.

If the write lock still cannot be taken when SQLite's busy timeout expires, the PATCH SHALL be rolled back and SHALL get 409 with body `{"detail": "The price is being changed by another request. Try again."}`. It leaves the price unchanged and writes no audit row.

#### Scenario: Deactivate
- **WHEN** an admin sends `PATCH /prices/<id>/` with `{"active": false}`
- **THEN** the response is 200 with `active` false

#### Scenario: Edit the amount
- **WHEN** an admin sends `PATCH` with `{"unit_amount": 2500}`
- **THEN** the response is 400 with body `{"detail": "A price cannot be changed after creation; only active can be set to false."}` and `unit_amount` is unchanged

#### Scenario: Invalid value for another field
- **WHEN** an admin sends `PATCH` on an active `USD` price with `{"unit_amount": -1}`, then with `{"currency": "US1"}`, then with `{"interval_count": 0}`
- **THEN** each response is 400 with body `{"detail": "A price cannot be changed after creation; only active can be set to false."}`
- **AND** the price's fields match what the test read before the requests

#### Scenario: Value equal after parsing is not a change
- **WHEN** an admin sends `PATCH` with `{"currency": "usd", "unit_amount": 1999, "active": false}` on an active price whose stored `currency` is `USD` and `unit_amount` is 1999
- **THEN** the response is 200 with `currency` "USD", `unit_amount` 1999 and `active` false

#### Scenario: unit_amount is parsed the way create parses it
- **WHEN** an admin sends `PATCH` on an active price whose stored `unit_amount` is 1999 with `{"unit_amount": 1999.5}`, then with `{"unit_amount": true}`, and then with `{"unit_amount": "1999.0", "active": false}`
- **THEN** the first two responses are 400 with body `{"detail": "A price cannot be changed after creation; only active can be set to false."}`
- **AND** the third is 200 with `unit_amount` 1999 and `active` false

#### Scenario: Unknown keys are ignored
- **WHEN** an admin sends `PATCH` with `{"active": false, "nickname": "x"}` on an active price
- **THEN** the response is 200 with `active` false, and the response has no `nickname` key

#### Scenario: Product sent on PATCH
- **WHEN** an admin of `acme` sends `PATCH /prices/<id>/` with `{"product": <id of another acme product>}`, then with `{"product": <id of a beta product>}`, then with `{"product": <an id that no product has>}`
- **THEN** each response is 400 with body `{"detail": "A price cannot be changed after creation; only active can be set to false."}`
- **AND** the price's `product` and `active` are unchanged

#### Scenario: Reactivate
- **WHEN** an admin sends `PATCH` with `{"active": true}` on an inactive price
- **THEN** the response is 400 with the same body and `active` stays false

#### Scenario: Delete a price
- **WHEN** an owner sends `DELETE /prices/<id>/`
- **THEN** the response is 405 with body `{"detail": "Method \"DELETE\" not allowed."}` and the price still exists

#### Scenario: Member delete is refused with 403
- **WHEN** a member sends `DELETE /prices/<id>/`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and the price still exists

#### Scenario: Two deactivations at the same time
- **WHEN** an active price on a file-based SQLite database is deactivated by two threads that a transactional test releases together, each sending `PATCH` with `{"active": false}` as an admin
- **THEN** both responses are 200 with `active` false, and neither is 500
- **AND** exactly one `price.deactivated` AuditLog row exists for the price

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the price-row update inside price PATCH to raise `django.db.OperationalError("database is locked")`, and an admin sends `PATCH` with `{"active": false}` on an active price
- **THEN** the response is 409 with body `{"detail": "The price is being changed by another request. Try again."}`
- **AND** the price is still active and the AuditLog row count matches what the test counted before the request

_Motivated by:_ Block 8 test_writer: "The design's Component section says the price PATCH compares `unit_amount` with Python `int()`. The block's Build section says to use the serializer's field objects and never `int()`. The tests follow the Build section: `1999.5` and `true` count as changes, and `"1999.0"` counts as equal."

Block 8 implementer: "unknown keys in a price PATCH are ignored rather than counted as a change; the spec only names `id` and `organization`."

The design's tenancy-core "Price PATCH" bullet ("`unit_amount` is compared after `int()`") should be corrected to match.

### Requirement: Audit log filters by object type and id
The audit log list SHALL filter by `?object_type=` and `?object_id=`.

Both filters select only among the resolved organization's audit rows, by comparing the values stored on those rows. They do not look up the record the values name, so it does not matter whether that record still exists or which organization it belongs to. Filtering by the id of a record that has since been deleted returns the organization's audit rows for it.

A value that matches none of the organization's audit rows returns 200 with `count` 0, null `next` and `previous` and an empty `results`, never 400 and never 404. An `object_id` value that is not a plain decimal integer from 0 to 9223372036854775807 matches no row, even when its numeric value equals a stored `object_id`. Such values include non-numeric text, exponent forms such as `1e3`, and numbers above 9223372036854775807.

When `object_id` is given without `object_type`, it matches the organization's rows of every object type with that `object_id`.

#### Scenario: Filter to one membership
- **WHEN** two memberships each have audit rows and an admin lists with `?object_type=membership&object_id=<first id>`
- **THEN** every result has object_type `membership` and object_id equal to the first id, and `count` equals that membership's row count

#### Scenario: Filter by the id of a deleted record
- **WHEN** an admin adds a viewer and then deletes that membership, and lists with `?object_type=membership&object_id=<deleted id>`
- **THEN** the response is 200 with `count` 2, listing the `membership.deleted` row first and the `membership.created` row second

#### Scenario: Filter value that matches no row of the organization
- **WHEN** an owner of `acme` lists with `?object_type=customer&object_id=<an id that no acme audit row names>`
- **THEN** the response is 200 with `count` 0, null `next` and `previous` and an empty `results`

#### Scenario: object_id values that are not a stored id
- **WHEN** `acme` has an audit row whose `object_id` is 1000, and an owner of `acme` lists with `?object_id=abc`, then `?object_id=1e3`, then `?object_id=9223372036854775808`
- **THEN** each response is 200 with `count` 0, null `next` and `previous` and an empty `results`, and none is 400

#### Scenario: Largest stored id still filters
- **WHEN** `acme` has an audit row whose `object_id` is 9223372036854775807, and an owner of `acme` lists with `?object_id=9223372036854775807`
- **THEN** the response is 200 and lists that row

_Motivated by:_ Block 9 test_writer: "They also pin two edge cases the specs don't name: 2**63 (`9223372036854775808`) and `1e3` must give an empty page, which matches the block's regex-plus-range check, and 2**63 - 1 must still filter."

Block 9 implementer and refactorer: "a `NumberFilter` would answer 400 for a non-numeric value, which the spec forbids."

The design's "Lists and filters" section (`object_id` → `NumberFilter`) should be corrected to `CharFilter(method=...)`.

### Requirement: Every model of this component is registered in Django admin, unscoped
Django admin SHALL register `Organization`, `Membership`, `Customer`, `Product`, `Price` and `AuditLog`, alongside the existing User and Group (R12 changes, default of Q11). Admin SHALL show rows of every organization with no tenant scoping and SHALL stay limited to staff and superusers. Later components register their models under this rule.

Deletes in admin are bound by the foreign keys' `on_delete` rules:
- Every foreign key, in this and later components, that points at `Organization`, `Customer`, `Product` or `Price` SHALL use `on_delete=PROTECT`.
- The foreign keys from `Membership` and `AuditLog` to `User` SHALL use `on_delete=PROTECT`.

Deleting an organization, customer, product, price or user is therefore refused, in admin and in code, while any of those records references it. An operator who wants to stop a user signing in sets `is_active` to false instead. Memberships and audit rows are never deleted, cleared or reassigned by deleting a user or an organization. `AuditLog` SHALL be read-only in admin: staff can view its changelist and rows but cannot add, change or delete them.

Staff can add and change rows of the other five models of this component in admin, within these limits:
- On the change pages of `Membership`, `Customer`, `Product` and `Price`, `organization` SHALL be read-only, so a row never moves to another organization after it is added. On the `Membership` change page, and in existing rows of the `Organization` membership inline, `user` SHALL also be read-only, so only `role` can be changed.
- A price SHALL be immutable in admin as it is through the API (see "A price can only be deactivated after creation"):
  - On the `Price` change page every field except `active` SHALL be read-only, and values posted for them are not applied.
  - A save that sets `active` from false to true SHALL be refused with a form error and change nothing.
  - Staff SHALL NOT delete a price in admin, whether or not any record references it. The `Price` admin offers no delete, and a posted delete confirmation gets 403 and changes nothing.
- The `Price` add page SHALL apply the field rules of "Price creation and validation" to `currency`, `unit_amount`, `type`, `interval` and `interval_count`, and SHALL refuse a `product` whose organization differs from the price's organization. Each refusal is a form error with the message the API gives for that field, and no price is saved.
  - The add form's `currency` field SHALL apply no length limit of its own before that check. A non-empty value of any length that is not three letters, such as `US1` or `USDX`, therefore gets "Currency must be a 3-letter code.".
  - A blank `currency` on the add page gets Django's "This field is required.".
- The `Organization` add form SHALL show `payment_terms_days` with the default 30 filled in. A post that carries that value, or any value of 0 or more, is accepted.

Other admin edits are held to the database constraints and the `on_delete` rules, not to this component's API rules; for example, the last-owner rule does not apply.

Membership adds, role changes and deletes made in admin, including through the `Organization` inline, SHALL each write one audit row through `record_event` in the same transaction as the change. The row has the staff user as actor and the action, states, `object_id` and `data` given in "Membership changes write audit rows". An admin save that leaves a membership's role unchanged writes no row. Other admin edits of this component write no audit row.

Each later component states, for each of its own models, whether Django admin may add, change or delete it, and whether admin edits are held to that component's rules.

The `Organization` add and change pages SHALL offer an inline for memberships. The operator adds an organization's first owner through it, or through the `Membership` add page.

#### Scenario: Superuser sees every changelist
- **WHEN** a superuser with a session login sends `GET` to the admin changelist of each of the six models
- **THEN** each response is 200

#### Scenario: Admin is not tenant-scoped
- **WHEN** customers exist in `acme` and `beta` and a superuser opens the Customer changelist
- **THEN** the page lists customers of both organizations

#### Scenario: Non-staff user is kept out
- **WHEN** a user with `is_staff=False` logs in at `/admin/login/`
- **THEN** login is refused and `GET /admin/` redirects to `/admin/login/`

#### Scenario: Organization created in admin
- **WHEN** a superuser opens the Organization add page, and then posts it with name "Acme", slug "acme" and the `payment_terms_days` value the page showed
- **THEN** the page showed `payment_terms_days` 30, and an Organization with slug "acme" and `payment_terms_days` 30 exists

#### Scenario: First owner added in admin
- **WHEN** a superuser posts the Organization add form with name "Acme", slug "acme", `payment_terms_days` 30 and one membership inline row for user U with role `owner`, and U then sends `GET /api/orgs/acme/` and `PATCH /api/orgs/acme/` with `{"payment_terms_days": 14}` with their token
- **THEN** both responses are 200, and the membership list shows U as `owner`

#### Scenario: Membership changes in admin are audited
- **WHEN** a superuser does the following in order:
  - posts the Organization add form for "acme" with `payment_terms_days` 30 and one membership inline row for user U with role `owner`;
  - adds a membership for user V with role `viewer` on the Membership add page;
  - changes V's role to `member` on its change page;
  - saves V's change page again with role `member`;
  - deletes V's membership in admin
- **THEN** exactly one `membership.created` row exists for U's membership and one for V's, each with the superuser as actor, from_state null and to_state the role
- **AND** exactly one `membership.updated` row exists for V's membership, with from_state `viewer` and to_state `member`, and the second save wrote no row
- **AND** exactly one `membership.deleted` row exists with object_id V's former membership id, from_state `member` and to_state null

#### Scenario: Price is immutable in admin
- **WHEN** a superuser posts the change form of an active `acme` price with a different `unit_amount`, `currency`, `type`, `interval`, `interval_count`, `product` and `organization`, then posts it with `active` false, and then posts it with `active` true
- **THEN** after the first post a fresh read shows every field as the test read it before the request
- **AND** after the second post the price is inactive with its other fields unchanged
- **AND** the third post shows a form error and the price stays inactive

#### Scenario: Price cannot be deleted in admin
- **WHEN** a superuser posts the admin delete confirmation for an `acme` price that no record references
- **THEN** the response is 403
- **AND** the price still exists and a fresh read shows every field as the test read it before the request

#### Scenario: Price added in admin follows the creation rules
- **WHEN** a superuser posts the Price add form for a recurring `acme` price with no `interval`, and then for an `acme` price whose `product` is a `beta` product
- **THEN** each response shows a form error, and the price count matches what the test read before the requests

#### Scenario: Currency on the Price add page gets the API message
- **WHEN** a superuser posts the Price add form for an otherwise valid `acme` price with `currency` "US1", then "USDX", and then ""
- **THEN** the first two responses show the form error "Currency must be a 3-letter code." on `currency`, and neither shows "Ensure this value has at most 3 characters"
- **AND** the third shows "This field is required." on `currency`
- **AND** the price count matches what the test read before the requests

#### Scenario: Organization is fixed on admin change pages
- **WHEN** a superuser posts the change forms of an `acme` customer, an `acme` product and an `acme` membership with `organization` set to `beta`, and the membership's form also with a different `user`
- **THEN** a fresh read shows the customer, the product and the membership still in `acme`, and the membership still names its original user

#### Scenario: Referenced records cannot be deleted
- **WHEN** a test calls `delete()` on a product that has a price, on an organization that has a customer, on a user who has a membership, and on a user with no membership who is the actor of an audit row
- **THEN** each call raises `django.db.models.ProtectedError`
- **AND** each of those rows, and the price, customer, membership and audit row that reference them, still exist

#### Scenario: Admin delete of a referenced organization is refused
- **WHEN** a superuser posts the admin delete confirmation for organization `acme`, which has customers and memberships
- **THEN** `acme`, its customers and its memberships still exist

#### Scenario: Audit log is read-only in admin
- **WHEN** a superuser sends `GET` to the AuditLog add page, and posts the admin delete confirmation for one audit row
- **THEN** both responses are 403, and the AuditLog rows match what the test read before the requests
- **AND** the change page of that audit row returns 200

_Motivated by:_ Block 10 test_writer: "The spec says the Organization add form is posted with only name and slug. `payment_terms_days` is a required form field, so a post with only those two values would be refused. The tests post the form's shown default (30), as a browser does."

Block 11 test_writer: "A 4-letter currency such as `USDX` on the Price add page is refused by the model's `max_length=3` with Django's 'Ensure this value has at most 3 characters (it has 4).' before `clean_currency` runs. The spec requires the API message … so the form's currency field must not apply its own max-length check first."

Block 11 implementer: "The spec doesn't say what message a blank currency on the add page should get; Django's 'This field is required.' is kept."

### Requirement: Organization slug arrives in three migrations
`Organization.slug` SHALL be added in three migrations:
1. Add it as a nullable field.
2. Fill it from the name in a data migration that uses `apps.get_model` and has a reverse function.
3. Make it non-null and unique.

The data migration SHALL slugify the name, use `org` when the slugified name is empty, and add `-2`, `-3` and so on, on a clash. Every slug it writes SHALL fit the field's 50-character limit. The slugified name is cut so that it, together with any suffix it gets, is at most 50 characters, and clashes are checked on the cut values.

#### Scenario: Forward fills unique slugs
- **WHEN** a test migrates to step 1, inserts organizations named "Acme Co", "Acme Co" and "Acme-Co", then migrates forward through step 2
- **THEN** their slugs are `acme-co`, `acme-co-2` and `acme-co-3`, in insertion order, and all differ

#### Scenario: Empty slugified name
- **WHEN** an organization named "!!!" exists at step 1 and the data migration runs forward
- **THEN** its slug is `org`

#### Scenario: Long names fit the slug limit
- **WHEN** two organizations each named with 60 letters `a` exist at step 1 and the data migration runs forward
- **THEN** the first slug is 50 letters `a`, the second ends in `-2`, both slugs are at most 50 characters, and they differ

#### Scenario: Reverse clears slugs
- **WHEN** the test then migrates back to step 1
- **THEN** every Organization row has a null slug

#### Scenario: Final schema enforces uniqueness
- **WHEN** after all migrations a test creates two organizations with the same slug
- **THEN** an `IntegrityError` is raised

_Motivated by:_ Block 1 implementer, (5): "The backfill trims slugs to the field's 50-character limit before adding a suffix; the spec does not cover names longer than that."

The note does not say whether the suffix itself is kept within 50 characters. Read literally, "trims … to 50 … before adding a suffix" could produce a 52-character slug, and SQLite would not refuse it. This proposal requires the whole slug to fit, so the reviewer should confirm that the code cuts the base to `50 - len(suffix)` before this is applied.

## REMOVED Requirements

## Notes considered and not proposed
- **Block 1 test_writer, "`required_role()` reads the HTTP method from `self.request.method`".** This is an implementation detail with no observable contract.
- **Block 1 implementer, (1) Django 5.2 `shell` auto-import banner fixed with `--no-imports`.** This is a tool quirk worked around in a test.
- **Block 1 implementer, (2) hand-written migration 0004 because `makemigrations` prompts.** This is a local workaround. `makemigrations --check` already guards agreement with the models.
- **Block 1 implementer, (4) the 404 comes from one joined query.** The note says the result is the same, so the contract is unchanged.
- **Block 2 test_writer, three tests pass before the build and `tests.sql.block_statements` did not exist yet.** This is build process. The settings lock-order scenario from the same note is proposed above.
- **Block 2 implementer, test-support modules already written, and `PatchUpdateMixin` depends on each viewset defining `perform_update`.** This is internal structure with no requirement impact. It could be written into the design's `PatchUpdateMixin` contract row.
- **Block 3 test_writer, the `{"role": "boss"}` acceptance criterion omits `username`.** The spec scenario "Invalid role" already sends an existing username and expects only the `role` key. The gap was in the block's acceptance criterion, not the spec.
- **Block 3 test_writer, a `RuntimeError` from `record_event` propagates through APIClient instead of a 500.** This is test-client behaviour. "Audit failure rolls back the change" asserts only database state, which the test checks.
- **Block 3 implementer and refactorer, the `audit_membership_created -> AuditLog` annotation conflicts with layering.** No requirement names this function. It is a design and interface inconsistency: the block interface should drop the annotation, or the design should sanction `tenancy` importing `audit.models` for typing.
- **Block 4 test_writer, already-passing tests and ruff reformatting.** This is build process.
- **Block 4 implementer, the race helper's `_body` caught only `ValueError`.** This is a test-harness bug fix.
- **Block 4 implementer, `MembershipViewSet` overrides `partial_update` to return `id` and `username`.** The spec already requires the original `username` in PATCH responses ("Username in PATCH is ignored", "PATCH that leaves the role unchanged writes no row"). This is an implementation route to an existing contract.
- **Block 5 test_writer, hook tests assume `before_transaction` is called once per request with the points `customers.create_customer` and `customers.update_customer`.** This is a test seam owned by design D9. It could be added to the design's service table, but it is not a requirement.
- **Block 6 test_writer, hook context `{"customer_id": <pk>}`, `lock_row(Customer, pk)` called once, and `archived_at` rendered in DRF's UTC format.** The first two are design seams. The UTC rendering follows from `TIME_ZONE = "UTC"` and DRF defaults. The note marks no spec impact.
- **Block 7 test_writer, the layering test treats later app names as forbidden.** This concerns `tests/test_layering.py` and design D1, which already sanctions the `audit` → `webhooks` import. `webhooks-store` must update the test when it lands. This is not a requirement change.
- **Block 8 test_writer, `make_price` sets `organization` from `product.organization`.** This is a test factory detail and matches the design's model note.
- **Block 8 test_writer, a product deleted at create time gets the `Invalid pk` body.** This is already required: "A product that no longer exists gets the related-field 400 on `product`".
- **Block 8, the two implementer entries disagree on whether `interval__in` was added.** This is folded into the ADDED requirement above, with a request for the reviewer to check the code.
- **Block 9, design says `NumberFilter`, build and spec say `CharFilter(method=...)`.** The spec was already right. Only the design text needs correcting. The edge values from the same notes are proposed above.
- **Block 10 test_writer, the non-staff admin test already passes.** This is Django built-in behaviour and is already specified.
- **Block 10 implementer, `save_formset` order (deletes, then role changes, then adds) so that removing and re-adding the same user in one save cannot hit the unique constraint.** Not proposed. Django's inline formset validation may refuse a new row for a user whose to-be-deleted row still exists before `save_formset` runs, so I cannot state the observable outcome with confidence. If wanted, add a scenario after checking what the admin actually returns for that save.
- **Block 10 implementer, `MembershipAdmin.list_display` and `list_select_related`.** This is presentation with no contract.
- **Block 10 refactorer, `audit_membership_deleted` performs the delete itself.** The spec's wording fits. Which function issues the `DELETE` is internal.
- **Block 11 test_writer, the fresh-clone and `git diff main` criteria are left to the reviewer.** The spec already assigns these checks to the reviewer.
