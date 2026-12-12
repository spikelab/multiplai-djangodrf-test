## ADDED Requirements

### Requirement: Customer CRUD for members and above
`/api/orgs/<slug>/customers/` SHALL let a member, admin or owner create (POST) and edit (PATCH) customers with `name` and `email`. Every member can list and retrieve. Each customer shows `id`, `name`, `email` and `archived_at`. DELETE and PUT SHALL not be offered: under the tenant-access rule for methods not offered (write minimum `member`), a member, admin or owner gets 405 with body `{"detail": "Method \"<METHOD>\" not allowed."}`, and a viewer gets 403.
- `name` and `email` SHALL both be required on create. Neither SHALL be null or blank, on create or on PATCH; the `Customer` model SHALL store both as non-null fields that do not allow blank values.
- A missing field SHALL get 400 with `["This field is required."]` under that field's key, and an empty string SHALL get 400 with `["This field may not be blank."]` under that field's key. No customer is created or changed.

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

#### Scenario: Email cannot be cleared by PATCH
- **WHEN** a member sends `PATCH /customers/<id>/` with `{"email": ""}`
- **THEN** the response is 400 with body `{"email": ["This field may not be blank."]}` and the customer's email is unchanged

#### Scenario: Delete is refused
- **WHEN** an owner sends `DELETE /customers/<id>/`
- **THEN** the response is 405 with body `{"detail": "Method \"DELETE\" not allowed."}` and the customer still exists

#### Scenario: Viewer delete is refused with 403
- **WHEN** a viewer sends `DELETE /customers/<id>/`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and the customer still exists

### Requirement: Customer email is unique per organization, ignoring case
Two customers of one organization SHALL NOT share an email when compared case-insensitively. A clash SHALL get 400 with body `{"email": ["A customer with this email already exists in this organization."]}`. The same email in another organization SHALL be allowed. Because every customer has a non-blank email (see Customer CRUD for members and above), the rule covers every customer of the organization, archived or not, and there are no empty emails to exempt.

The rule SHALL hold under concurrent creates and edits. Customer create and PATCH follow the shared rule for guarded changes in "SQLite stays the database": the transaction first takes SQLite's write lock with an update to the organization's row that leaves its values unchanged, then re-reads the caller's membership and, for PATCH, the customer, and makes the checks in the shared order, ending with the clash check, against that fresh read. A database constraint, `UniqueConstraint(Lower("email"), "organization")`, SHALL also hold the rule. A create or PATCH that loses a race with a concurrent clashing write, or whose clash is caught only by the database constraint, SHALL get the same 400 body and change nothing. It SHALL NOT get a 500. If the write lock still cannot be taken when SQLite's busy timeout expires, the create or PATCH SHALL be rolled back and SHALL get 409 with body `{"detail": "The organization is being changed by another request. Try again."}`, and it changes no customer.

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
- **WHEN** a test patches the serializer's email clash check to pass, `acme` has a customer `buyer@example.com`, and a member posts a customer with `Buyer@Example.com`
- **THEN** the response is 400 with body `{"email": ["A customer with this email already exists in this organization."]}`, not 500
- **AND** the organization still has one customer with that email

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the organization-row update inside customer create and PATCH to raise `django.db.OperationalError("database is locked")`, and a member posts a new customer and sends `PATCH` with `{"name": "New Name"}` to an existing one
- **THEN** each response is 409 with body `{"detail": "The organization is being changed by another request. Try again."}`, and neither is 500
- **AND** the customer count and the existing customer's fields match what the test read before the requests

### Requirement: Archive a customer
`POST /api/orgs/<slug>/customers/<id>/archive/` SHALL set `archived_at` to the current time for member and above. `archived_at` SHALL be read-only on create and PATCH. Archiving an already archived customer SHALL get 400 with body `{"detail": "Customer is already archived."}`. The archive request itself SHALL change only `archived_at`; it changes no existing invoice or subscription of the customer. Refusing new invoices and subscriptions for archived customers, including draft edits and finalize of drafts whose customer has since been archived, and what later billing does with subscriptions of archived customers, are specified by the components that add invoices and subscriptions.

Archive is a guarded change under the shared rule in "SQLite stays the database". Its transaction SHALL first take SQLite's write lock with an update to the customer's row that leaves its values unchanged, then re-read the caller's membership and the customer, and make the checks in the shared order, ending with the `archived_at` check, against that fresh read. Of two concurrent archives of the same customer, the loser gets 400 with body `{"detail": "Customer is already archived."}`, changes nothing and writes no audit row. If the write lock still cannot be taken when SQLite's busy timeout expires, the archive SHALL be rolled back and SHALL get 409 with body `{"detail": "The customer is being changed by another request. Try again."}`, leaving `archived_at` unchanged and writing no audit row.

#### Scenario: Member archives
- **WHEN** a member posts to the archive route of an active customer
- **THEN** the response is 200 with a non-null `archived_at`

#### Scenario: Archive twice
- **WHEN** a member posts to the archive route of an archived customer
- **THEN** the response is 400 with body `{"detail": "Customer is already archived."}` and `archived_at` is unchanged

#### Scenario: Viewer cannot archive
- **WHEN** a viewer posts to the archive route
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and `archived_at` stays null

#### Scenario: archived_at in PATCH is ignored
- **WHEN** a member sends `PATCH` with `{"archived_at": "2026-01-01T00:00:00Z"}` on an active customer
- **THEN** the response is 200 with `archived_at` null

#### Scenario: Two archives at the same time
- **WHEN** a customer on a file-based SQLite database is active, and a transactional test releases two threads together, each posting to its archive route as a member
- **THEN** one response is 200 and the other is 400 with body `{"detail": "Customer is already archived."}`, and neither is 500
- **AND** exactly one `customer.archived` AuditLog row exists for the customer

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the customer-row update inside archive to raise `django.db.OperationalError("database is locked")`, and a member posts to the archive route of an active customer
- **THEN** the response is 409 with body `{"detail": "The customer is being changed by another request. Try again."}`
- **AND** `archived_at` is still null and the AuditLog row count matches what the test counted before the request

### Requirement: Customer list hides archived customers and filters
The customer list SHALL leave out archived customers unless `?include_archived=true` is given. It SHALL filter by `?email=` (exact match, ignoring case) and by `?archived=true|false`. When `archived` is given, it alone decides which customers are listed. Retrieving an archived customer by id SHALL still return 200.

#### Scenario: Default list hides archived
- **WHEN** an organization has one active and one archived customer and a viewer lists customers
- **THEN** `count` is 1 and the result is the active customer

#### Scenario: include_archived shows both
- **WHEN** the viewer lists with `?include_archived=true`
- **THEN** `count` is 2

#### Scenario: archived=true lists only archived
- **WHEN** the viewer lists with `?archived=true`
- **THEN** `count` is 1 and the result is the archived customer

#### Scenario: Email filter ignores case
- **WHEN** the viewer lists with `?email=BUYER@EXAMPLE.COM` and the active customer's email is `buyer@example.com`
- **THEN** `count` is 1 and the result is that customer

#### Scenario: Archived customer is still retrievable
- **WHEN** the viewer sends `GET /customers/<archived id>/`
- **THEN** the response is 200 with a non-null `archived_at`
