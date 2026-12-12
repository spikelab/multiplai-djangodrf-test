## ADDED Requirements

### Requirement: Any member reads organization settings
`GET /api/orgs/<slug>/` SHALL return the organization's `name`, `slug` and `payment_terms_days` to any member of any role (R16 changes, Q4, Q10).

#### Scenario: Viewer reads settings
- **WHEN** a viewer of `acme` sends `GET /api/orgs/acme/`
- **THEN** the response is 200 with body keys `name`, `slug` and `payment_terms_days`, holding the stored values

#### Scenario: Default payment terms
- **WHEN** an organization is created without `payment_terms_days` and a member reads its settings
- **THEN** `payment_terms_days` is 30

### Requirement: Only the owner changes settings
`PATCH /api/orgs/<slug>/` SHALL change `name` and `payment_terms_days` for an owner only. Admin, member and viewer SHALL get 403.

Settings PATCH is a guarded change under the shared rule in "SQLite stays the database". Its transaction SHALL first take SQLite's write lock with an update to the organization's row that leaves its values unchanged. Only then SHALL it re-read the caller's membership and the organization, and make the checks in the shared order against that fresh read. The PATCH writes the `organization.updated` row only when it changes `name` or `payment_terms_days` from the values of that fresh read. Of two concurrent settings PATCHes, each gets the response it would get had it run after the other: each is applied in turn, each that changes a value writes one row, and one whose values equal the committed ones gets 200 and writes no row. If the write lock still cannot be taken when SQLite's busy timeout expires, the PATCH SHALL be rolled back and SHALL get 409 with body `{"detail": "The organization is being changed by another request. Try again."}`, changing nothing and writing no audit row.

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

#### Scenario: Two identical settings changes at the same time
- **WHEN** an organization on a file-based SQLite database has `payment_terms_days` 30, and a transactional test releases two threads together, each sending `PATCH` with `{"payment_terms_days": 14}` as an owner
- **THEN** both responses are 200 with `payment_terms_days` 14, and neither is 500
- **AND** exactly one new `organization.updated` AuditLog row exists

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the organization-row update inside settings PATCH to raise `django.db.OperationalError("database is locked")`, and an owner sends `PATCH` with `{"payment_terms_days": 14}`
- **THEN** the response is 409 with body `{"detail": "The organization is being changed by another request. Try again."}`
- **AND** the organization's `name` and `payment_terms_days` and the AuditLog row count match what the test read before the request

### Requirement: Slug cannot be changed through the API
`slug` SHALL be read-only on `PATCH /api/orgs/<slug>/`.

#### Scenario: Slug in body is ignored
- **WHEN** an owner sends `PATCH /api/orgs/acme/` with `{"slug": "other", "name": "Acme 2"}`
- **THEN** the response is 200 with `slug` "acme" and `name` "Acme 2", and `GET /api/orgs/other/` returns 404

### Requirement: No API endpoint creates, replaces or deletes an organization
Organizations SHALL be created only in Django admin. The API SHALL offer no create route, and PUT and DELETE on `/api/orgs/<slug>/` SHALL not be offered. Under the tenant-access rule for methods not offered (write minimum `owner`), an owner gets 405, and an admin, member or viewer gets 403. This is an inference, because the inputs name no such endpoint.

#### Scenario: No create route
- **WHEN** an authenticated user posts `{"name": "New"}` to `/api/orgs/`
- **THEN** the response is 404 and no Organization row is created

#### Scenario: Delete is not allowed
- **WHEN** an owner sends `DELETE /api/orgs/acme/`
- **THEN** the response is 405 with body `{"detail": "Method \"DELETE\" not allowed."}` and the organization still exists

#### Scenario: PUT is not allowed
- **WHEN** an owner sends `PUT /api/orgs/acme/` with all fields
- **THEN** the response is 405 with body `{"detail": "Method \"PUT\" not allowed."}`

#### Scenario: Admin delete is refused with 403
- **WHEN** an admin sends `DELETE /api/orgs/acme/`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and the organization still exists
